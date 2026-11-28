"""Edge service (Member 2): reads `aggregate`, runs the NILM model, publishes `appliances` and `summary`.

    python -m edge.service                                  # real model (models/cnn.pt), edge mode
    python -m edge.service --model mock                     # fixed-share mock model, no PyTorch needed
    python -m edge.service --mode cloud_only --wan-delay-ms 50 --metrics-out results/edge_metrics_cloud.csv

Topics (docs/contracts.md):  in  slabsense/+/aggregate
                             out slabsense/{house}/appliances  (every minute)
                                 slabsense/{house}/summary     (every --window-min simulated minutes)

Modes, used to measure what the edge design saves (results/edge_vs_cloud.csv, see edge/compare.py):
  edge        The model runs at the home. Only `summary` messages cross the home -> cloud link.
  cloud_only  The same program, imagined in the cloud: every raw `aggregate` reading must first cross the
              home -> cloud link. --wan-delay-ms makes each reading wait that long before it is processed,
              to emulate that one-way trip (it is an emulated delay, not a measured network).
Both modes publish the same messages, so the rest of the system works the same in either mode.

Latency: the replayer attaches its send time to every reading as an MQTT v5 user property ("sent_ns"; the JSON
payload is unchanged). latency_ms is the time from that send to the moment the appliances message is published,
i.e. when a per-appliance estimate exists where the warning is decided.

Readings are handled by one worker thread in arrival order, so the MQTT network thread is never blocked by the model.
"""
import argparse
import csv
import json
import queue
import signal
import sys
import threading
import time
from pathlib import Path

import numpy as np

from edge import mqttio
from edge.core import HouseEdge

ROOT = Path(__file__).resolve().parent.parent
METRIC_FIELDS = ["ts", "house", "mode", "wan_delay_ms", "readings", "uplink_messages", "bytes_sent",
                 "latency_ms", "latency_ms_p95", "latency_ms_max"]


def load_model(name):
    if name == "mock":
        from nilm.api import MockDisaggregator

        return MockDisaggregator()
    from nilm.cnn import CNNDisaggregator  # needs torch

    return CNNDisaggregator.load(name)


def aggregate_validator():
    from jsonschema import Draft202012Validator

    schema = json.loads((ROOT / "schemas" / "aggregate.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


class _Meter:
    """Traffic and latency counters for one house, reset after every summary window."""

    def __init__(self):
        self.readings = 0
        self.uplink_messages = 0
        self.bytes_sent = 0
        self.latencies = []

    def row(self, ts, house, mode, wan_delay_ms):
        lat = np.array(self.latencies) if self.latencies else None
        return {
            "ts": ts, "house": house, "mode": mode, "wan_delay_ms": wan_delay_ms,
            "readings": self.readings, "uplink_messages": self.uplink_messages, "bytes_sent": self.bytes_sent,
            "latency_ms": round(float(lat.mean()), 3) if lat is not None else "",
            "latency_ms_p95": round(float(np.percentile(lat, 95)), 3) if lat is not None else "",
            "latency_ms_max": round(float(lat.max()), 3) if lat is not None else "",
        }


class EdgeService:
    """The edge service. `publish(topic, payload_bytes)` sends a message; MQTT is connected by run()/start()."""

    def __init__(self, model, mode="edge", window_min=15, max_gap_min=30, wan_delay_ms=0.0, qos=1,
                 metrics_out=None, publish=None, log=None):
        if mode not in ("edge", "cloud_only"):
            raise ValueError("mode must be edge or cloud_only")
        self.model = model
        self.mode = mode
        self.window_min = window_min
        self.max_gap_min = max_gap_min
        self.wan_delay_s = max(0.0, wan_delay_ms) / 1000.0
        self.wan_delay_ms = wan_delay_ms
        self.qos = qos
        self.publish = publish
        self.log = log or (lambda s: print(s, file=sys.stderr, flush=True))
        self.validator = aggregate_validator()
        self.houses = {}
        self.meters = {}
        self.metric_rows = []
        self.all_latencies = []
        self.last_message_at = None  # time.monotonic() of the last received message
        self.accepting = True        # False while shutting down: new messages are left unacknowledged
        self.ack = None              # ack(mid, qos) when the MQTT client uses manual acknowledgements
        self.processed = 0      # readings fully handled (used or ignored), for tests and edge/compare.py
        self.rejected = 0       # messages that were not valid aggregate messages
        self._queue = queue.Queue()
        self._worker = None
        self._metrics_file = None
        self._metrics_writer = None
        if metrics_out:
            path = Path(metrics_out)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._metrics_file = path.open("w", newline="", encoding="utf-8")
            self._metrics_writer = csv.DictWriter(self._metrics_file, fieldnames=METRIC_FIELDS)
            self._metrics_writer.writeheader()

    # ----- input -----
    def on_mqtt_message(self, client, userdata, msg):
        """MQTT callback: only queue the reading; the worker thread does the work."""
        if not self.accepting:
            return
        self.last_message_at = time.monotonic()
        self._queue.put((time.monotonic(), (msg.mid, msg.qos), msg.topic, bytes(msg.payload), mqttio.sent_ns_of(msg)))

    def start_worker(self):
        self._worker = threading.Thread(target=self._work, name="edge-worker", daemon=True)
        self._worker.start()

    def _work(self):
        while True:
            item = self._queue.get()
            if item is None:
                return
            arrived, (mid, qos), topic_name, payload, sent_ns = item
            if self.mode == "cloud_only" and self.wan_delay_s > 0:
                wait = arrived + self.wan_delay_s - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
            try:
                self.handle(topic_name, payload, sent_ns)
            except Exception as exc:  # one bad message must not stop the service
                self.log(f"[edge] error on {topic_name}: {exc!r}")
            finally:
                self.processed += 1
                if self.ack is not None and qos > 0:
                    self.ack(mid, qos)  # only now may the broker forget the reading

    def handle(self, topic_name, payload, sent_ns=None):
        try:
            house, kind = mqttio.split_topic(topic_name)
            message = json.loads(payload)
        except (ValueError, UnicodeDecodeError) as exc:
            self.rejected += 1
            self.log(f"[edge] rejected message on {topic_name}: {exc}")
            return
        errors = list(self.validator.iter_errors(message))
        if kind != "aggregate" or errors or message["house"] != house:
            self.rejected += 1
            reason = errors[0].message if errors else "topic and house do not match"
            self.log(f"[edge] rejected message on {topic_name}: {reason}")
            return

        edge = self.houses.get(house)
        if edge is None:
            edge = self.houses[house] = HouseEdge(house, self.model, self.window_min, self.max_gap_min)
            self.meters[house] = _Meter()
            self.log(f"[edge] new house {house} ({self.mode} mode)")
        outputs = edge.handle(message["ts"], message["p_w"])
        if not outputs:  # repeated or old reading: nothing to count
            return
        for kind_out, out in outputs:
            self._send(house, kind_out, out)  # a summary here closes the old window and its meter
            if kind_out == "appliances":
                meter = self.meters[house]    # the meter of the window this reading belongs to
                meter.readings += 1
                if self.mode == "cloud_only":  # the raw reading had to travel home -> cloud
                    meter.uplink_messages += 1
                    meter.bytes_sent += mqttio.publish_size(topic_name, payload, self.qos)
                if sent_ns is not None:
                    latency = (time.time_ns() - sent_ns) / 1e6
                    meter.latencies.append(latency)
                    self.all_latencies.append(latency)

    # ----- output -----
    def _send(self, house, kind, message):
        name = mqttio.topic(house, kind)
        payload = mqttio.encode(message)
        if self.publish is not None:
            self.publish(name, payload)
        if kind == "summary":
            meter = self.meters[house]
            if self.mode == "edge":  # only summaries leave the home
                meter.uplink_messages += 1
                meter.bytes_sent += mqttio.publish_size(name, payload, self.qos)
            self._write_metrics(meter.row(message["ts"], house, self.mode, self.wan_delay_ms))
            self.meters[house] = _Meter()

    def _write_metrics(self, row):
        self.metric_rows.append(row)
        if self._metrics_writer is not None:
            self._metrics_writer.writerow(row)
            self._metrics_file.flush()

    def wait_idle(self, expected, timeout_s=600):
        """Block until `expected` readings have been processed (or the timeout passes). Returns True if reached."""
        deadline = time.monotonic() + timeout_s
        while self.processed < expected and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.processed >= expected

    def stop(self, flush=True):
        """Stop the worker after the queued readings, publish the open windows' summaries (if flush), close the CSV."""
        if self._worker is not None:
            self._queue.put(None)
            self._worker.join(timeout=60)
            self._worker = None
        for house, edge in self.houses.items():
            for kind, message in (edge.flush() if flush else []):
                self._send(house, kind, message)
        if self._metrics_file is not None:
            self._metrics_file.close()
            self._metrics_file = None

    def report(self):
        lines = []
        for house, edge in sorted(self.houses.items()):
            s = edge.stats
            lines.append(f"[edge] {house}: {s.readings} readings, {s.summaries} summaries, {s.missing_min} missing min, "
                         f"{s.resets} resets, {s.ignored} ignored, {s.cold_readings} before warm-up")
        if self.all_latencies:
            lat = np.array(self.all_latencies)
            lines.append(f"[edge] latency ms: mean {lat.mean():.2f}, p95 {np.percentile(lat, 95):.2f}, max {lat.max():.2f}")
        if self.rejected:
            lines.append(f"[edge] rejected {self.rejected} invalid messages")
        return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(description="SlabSense edge service: aggregate -> appliances + summary.")
    parser.add_argument("--model", default=str(ROOT / "models" / "cnn.pt"), help='path to the model, or "mock"')
    parser.add_argument("--mode", choices=["edge", "cloud_only"], default="edge")
    parser.add_argument("--window-min", type=int, default=15, help="summary window in simulated minutes")
    parser.add_argument("--max-gap-min", type=int, default=30, help="longer gaps reset the model history")
    parser.add_argument("--wan-delay-ms", type=float, default=0.0, help="cloud_only: emulated home -> cloud delay")
    parser.add_argument("--qos", type=int, choices=[0, 1], default=1)
    parser.add_argument("--session-expiry-s", type=int, default=3600,
                        help="broker keeps queued readings this long while the service is down (0 = off)")
    parser.add_argument("--client-id", default=None,
                        help="MQTT client id (default slabsense-edge-MODE); two services must not share one")
    parser.add_argument("--exit-after-idle-s", type=float, default=0,
                        help="stop by itself when no reading has arrived for this long (for scripts and tests; 0 = never)")
    parser.add_argument("--metrics-out", default=None, help="CSV with traffic and latency per house per window")
    mqttio.add_connection_args(parser)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    model = load_model(args.model)
    service = EdgeService(model, mode=args.mode, window_min=args.window_min, max_gap_min=args.max_gap_min,
                          wan_delay_ms=args.wan_delay_ms, qos=args.qos, metrics_out=args.metrics_out)
    service.start_worker()
    client = mqttio.connect(args, client_id=args.client_id or f"slabsense-edge-{args.mode}",
                            on_message=service.on_mqtt_message,
                            subscriptions=[mqttio.topic("+", "aggregate")],
                            session_expiry_s=args.session_expiry_s, manual_ack=True)
    service.publish = lambda name, payload: client.publish(name, payload, qos=args.qos)
    service.ack = client.ack
    print(f"[edge] {args.mode} mode, model {args.model}, appliances {model.appliances}; listening on "
          f"{args.host}:{args.port} (Ctrl+C to stop)", file=sys.stderr, flush=True)

    stopping = threading.Event()
    signal.signal(signal.SIGINT, lambda *a: stopping.set())
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *a: stopping.set())
    finished = False  # True when the replay is over (idle exit), False when stopped by a signal
    while not stopping.wait(0.5):
        idle = args.exit_after_idle_s
        if (idle > 0 and service.last_message_at is not None and service._queue.empty()
                and time.monotonic() - service.last_message_at > idle):
            print(f"[edge] no readings for {idle:g} s, stopping", file=sys.stderr, flush=True)
            finished = True
            break

    # The subscription is kept: with a persistent session the broker queues new readings until the next start.
    # Readings that arrive from now on are not acknowledged, so the broker delivers them again next time.
    service.accepting = False
    # The open (partly filled) summary window is published only at the end of a replay. On Ctrl+C it is dropped,
    # because after a restart the same window would get a second, partial summary with the same ts, and a database
    # keyed by ts would keep only one of them. The appliances messages of those minutes were already sent.
    service.stop(flush=finished)
    time.sleep(0.5)  # let the last publishes leave
    client.disconnect()
    client.loop_stop()
    print(service.report(), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
