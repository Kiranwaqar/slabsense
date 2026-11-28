"""Edge vs cloud-only experiment (Member 2) -> results/edge_vs_cloud.csv.

Runs the replayer and the edge service through the real MQTT broker, once in edge mode and once in cloud_only mode
for each emulated home -> cloud delay, and writes one row per run.

    docker compose up -d mosquitto
    python -m edge.compare                                    # real model, sample house, 1 day, delays 0 50 150 ms, 3 runs
    python -m edge.compare --model mock --days 1              # quick check without PyTorch

Every setting is run --repeats times (one CSV row per run, column `run`), because latency on a laptop has occasional
stalls from other programs; use the median over runs in the report.

What is measured (per run):
  bytes_sent       MQTT PUBLISH bytes that cross the home -> cloud link (topic + header + JSON payload,
                   without TCP/IP or TLS overhead). edge: the summary messages. cloud_only: every raw reading.
  raw_readings_up  how many raw minute readings leave the home (privacy): edge 0, cloud_only all of them.
  latency_ms       replayer send -> appliances estimate published, where the warning is decided.
                   In cloud_only mode it includes the emulated one-way delay --wan-delay-ms (not a real network).

The experiment publishes under house ids h901, h902, ... (one per source) so that it does not mix with a demo
that is running at the same time on h01. Stop other edge services before running it, or they will also process
the experiment's readings.
"""
import argparse
import csv
import sys
import time
from pathlib import Path

import numpy as np

from edge import mqttio
from edge.service import EdgeService, load_model
from replayer.replay import load_source, merge_sources, replay

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ["mode", "wan_delay_ms", "run", "houses", "simulated_days", "readings", "uplink_messages", "bytes_sent",
          "bytes_per_house_day", "raw_readings_up", "bytes_vs_cloud_only", "latency_ms_mean", "latency_ms_p50",
          "latency_ms_p95", "latency_ms_max", "replay_speed", "model", "qos"]


def run_once(args, model, frame, mode, wan_delay_ms):
    houses = sorted(frame["house"].unique())
    service = EdgeService(model, mode=mode, wan_delay_ms=wan_delay_ms, qos=args.qos, log=lambda s: None)
    service.start_worker()
    edge_client = mqttio.connect(args, client_id=f"slabsense-compare-edge-{mode}-{int(wan_delay_ms)}",
                                 on_message=service.on_mqtt_message,
                                 subscriptions=[mqttio.topic(h, "aggregate") for h in houses])
    service.publish = lambda name, payload: edge_client.publish(name, payload, qos=args.qos)
    meter_client = mqttio.connect(args, client_id=f"slabsense-compare-meter-{mode}-{int(wan_delay_ms)}")
    time.sleep(0.5)  # let the subscription settle

    def publish(name, payload):
        meter_client.publish(name, payload, qos=args.qos, properties=mqttio.properties_with_sent_time())

    sent = replay(frame, publish, speed=args.speed, log_every=0)
    if not service.wait_idle(sent, timeout_s=600):
        print(f"[compare] warning: only {service.processed} of {sent} readings arrived", file=sys.stderr)
    service.stop()
    for client in (meter_client, edge_client):
        client.disconnect()
        client.loop_stop()

    rows = service.metric_rows
    readings = sum(r["readings"] for r in rows)
    days = (frame["ts"].max() - frame["ts"].min()).total_seconds() / 86400 + 1 / 1440
    lat = np.array(service.all_latencies) if service.all_latencies else np.array([np.nan])
    bytes_sent = sum(r["bytes_sent"] for r in rows)
    return {
        "mode": mode, "wan_delay_ms": wan_delay_ms, "houses": len(houses), "simulated_days": round(days, 3),
        "readings": readings, "uplink_messages": sum(r["uplink_messages"] for r in rows), "bytes_sent": bytes_sent,
        "bytes_per_house_day": round(bytes_sent / len(houses) / days, 1),
        "raw_readings_up": readings if mode == "cloud_only" else 0,
        "latency_ms_mean": round(float(np.mean(lat)), 3), "latency_ms_p50": round(float(np.median(lat)), 3),
        "latency_ms_p95": round(float(np.percentile(lat, 95)), 3), "latency_ms_max": round(float(np.max(lat)), 3),
        "replay_speed": args.speed, "model": Path(args.model).name if args.model != "mock" else "mock",
        "qos": args.qos,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Measure what the edge design saves compared with cloud-only.")
    parser.add_argument("--source", nargs="+", default=[str(ROOT / "samples" / "h01_30days.csv")])
    parser.add_argument("--days", type=float, default=1.0)
    parser.add_argument("--repeats", type=int, default=3,
                        help="runs per setting; latency on a laptop has occasional stalls, so compare the runs")
    parser.add_argument("--speed", type=float, default=3600.0,
                        help="replay speed; keep it below what the model can process or latency includes queueing")
    parser.add_argument("--wan-delay-ms", type=float, nargs="+", default=[0.0, 50.0, 150.0])
    parser.add_argument("--model", default=str(ROOT / "models" / "cnn.pt"))
    parser.add_argument("--qos", type=int, choices=[0, 1], default=1)
    parser.add_argument("--out", default=str(ROOT / "results" / "edge_vs_cloud.csv"))
    mqttio.add_connection_args(parser)
    args = parser.parse_args(argv)

    frames = [load_source(f"{src}=h{901 + i}", days=args.days) for i, src in enumerate(args.source)]
    frame = merge_sources(frames)
    model = load_model(args.model)

    runs = [("edge", 0.0)] + [("cloud_only", d) for d in args.wan_delay_ms]
    results = []
    for run in range(1, args.repeats + 1):  # settings interleaved, so a slow moment does not hit one setting only
        for mode, delay in runs:
            print(f"[compare] run {run}: {mode}, wan delay {delay:g} ms, {len(frame)} readings ...", file=sys.stderr)
            results.append({"run": run, **run_once(args, model, frame, mode, delay)})

    cloud_bytes = next(r["bytes_sent"] for r in results if r["mode"] == "cloud_only")
    for r in results:
        r["bytes_vs_cloud_only"] = round(r["bytes_sent"] / cloud_bytes, 4) if cloud_bytes else ""

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(results)
    for r in results:
        print(f"[compare] run {r['run']} {r['mode']:10s} delay {r['wan_delay_ms']:>5g} ms: {r['bytes_sent']:>8d} B up "
              f"({r['bytes_vs_cloud_only']:.1%} of cloud-only), latency mean {r['latency_ms_mean']} ms, "
              f"p95 {r['latency_ms_p95']} ms", file=sys.stderr)
    print(f"[compare] wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
