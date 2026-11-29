"""Slab engine service (Member 3): reads `appliances` (and `aggregate`), publishes `projection`, `alert`, `command`.

    python -m slab.runner                              # all houses, projection every 15 simulated minutes
    python -m slab.runner --units appliances           # count units from the appliance estimates only
    python -m slab.runner --no-commands                # no smart-plug commands
    python -m slab.runner --state-file results/slab_state.pkl   # keep the month's totals across restarts

Topics (docs/contracts.md):
    in   slabsense/+/appliances   watts per appliance, one message per simulated minute (Member 2)
         slabsense/+/aggregate    meter total, one per minute (only with --units auto, the default)
    out  slabsense/{house}/projection   every --window-min simulated minutes
         slabsense/{house}/alert        only when the warning level changes to warn or critical
         slabsense/{house}/command      limit an appliance when the level becomes critical (--limit-at),
                                        restore it when the warning clears or a new month starts. Only
                                        appliances in --limitable (default ac, water_pump) are limited,
                                        the one with the most energy this month; never the fridge.

Rules:
  - Time comes only from the message `ts`, never from the computer's clock.
  - Windows follow the clock like the edge summaries: readings stamped 14:00 to 14:14 give a projection
    stamped 14:15 (the end of the window), published when the first reading of the next window arrives
    (or at the end of a replay). A window with no readings gets no projection.
  - Units: with --units auto, a minute's energy comes from the meter (`aggregate`, p_w / 60 / 1000) when that
    minute's aggregate has arrived, and from the sum of the appliances otherwise. The appliances always give
    each appliance's share. The appliance estimates can add up to more than the meter (the model sets
    "other" to 0 when it over-estimates), so the meter total is preferred.
    The broker must allow the slab user to read slabsense/+/aggregate; if it does not, the runner simply
    never receives aggregate and works from the appliances.
  - Every message in and out is checked against schemas/; invalid input is logged and skipped.
  - A repeated or older ts is ignored (QoS 1 can deliver a message twice).
"""
import argparse
import json
import pickle
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from slab.api import SlabEngine, parse_ts
from slab.messages import errors
from slab.tariff import DEFAULT_TARIFF, Tariff

TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]


def topic(house, kind):
    return f"slabsense/{house}/{kind}"


def split_topic(name):
    parts = name.split("/")
    if len(parts) != 3 or parts[0] != "slabsense":
        raise ValueError(f"not a SlabSense topic: {name}")
    return parts[1], parts[2]


def to_minute(ts):
    return int(parse_ts(ts).timestamp() // 60)


def minute_ts(minute):
    return datetime.fromtimestamp(minute * 60, tz=timezone.utc).strftime(TS_FORMAT)


def nice_date(iso):
    """'2026-06-24' -> '24 June'."""
    return f"{int(iso[8:10])} {MONTHS[int(iso[5:7]) - 1]}"


@dataclass
class HouseState:
    engine: SlabEngine
    window: int | None = None          # index (minute // window_min) of the window of the last reading
    emitted: int | None = None         # last window whose projection was published
    last: object = None                # Projection after the last reading
    told_level: str | None = None      # last warning level the house was told about
    limited: str | None = None         # appliance the smart plug was asked to limit
    aggregate: dict = field(default_factory=dict)   # minute -> meter watts, waiting for that minute's appliances
    readings: int = 0
    meter_minutes: int = 0             # minutes whose units came from the meter
    projections: int = 0
    alerts: int = 0
    commands: int = 0


class SlabService:
    """The slab service without MQTT: handle(topic, payload) returns the messages to publish."""

    # The edge can lag far behind the meter (a fast replay sends a month in seconds), so meter readings wait
    # up to a month for their appliances message.
    AGGREGATE_KEEP_MIN = 31 * 1440

    def __init__(self, tariff=DEFAULT_TARIFF, window_min=15, units="auto", commands=True, limit_at="critical",
                 limitable=("ac", "water_pump"), publish=None, log=None):
        if units not in ("auto", "appliances"):
            raise ValueError("units must be auto or appliances")
        if limit_at not in ("warn", "critical"):
            raise ValueError("limit_at must be warn or critical")
        self.tariff = tariff if isinstance(tariff, Tariff) else Tariff.load(tariff)
        self.window_min = int(window_min)
        self.units = units
        self.commands = commands
        self.limit_at = limit_at
        self.limitable = tuple(limitable)
        self.publish = publish
        self.log = log or (lambda s: print(s, file=sys.stderr, flush=True))
        self.houses = {}
        self.rejected = 0

    # ----- input -----
    def handle(self, topic_name, payload):
        """Handle one MQTT message. Publishes (via self.publish) and returns a list of (topic, message)."""
        try:
            house, kind = split_topic(topic_name)
            message = json.loads(payload)
        except (ValueError, UnicodeDecodeError) as exc:
            return self._reject(topic_name, str(exc))
        if kind not in ("appliances", "aggregate"):
            return self._reject(topic_name, f"unexpected topic kind {kind!r}")
        problems = errors(kind, message)
        if problems or message["house"] != house:
            return self._reject(topic_name, problems[0] if problems else "topic and house do not match")

        state = self.houses.get(house)
        if state is None:
            state = self.houses[house] = HouseState(SlabEngine(self.tariff))
            self.log(f"[slab] new house {house}")
        if kind == "aggregate":
            if self.units == "auto":
                minute = to_minute(message["ts"])
                state.aggregate[minute] = float(message["p_w"])
                if len(state.aggregate) > self.AGGREGATE_KEEP_MIN:   # appliances never came: forget the oldest
                    del state.aggregate[next(iter(state.aggregate))]   # dicts keep arrival (= time) order
            return []
        return self._appliances(house, state, message)

    def _reject(self, topic_name, reason):
        self.rejected += 1
        self.log(f"[slab] rejected message on {topic_name}: {reason}")
        return []

    def _appliances(self, house, state, message):
        minute = to_minute(message["ts"])
        engine = state.engine
        if engine.last_ts is not None and minute * 60 <= engine.last_ts.timestamp():
            engine.ignored += 1
            return []
        out = []
        window = minute // self.window_min
        if state.window is not None and window != state.window:
            out += self._emit(house, state)

        kwh = {name: watts / 60 / 1000 for name, watts in message["watts"].items()}
        meter_w = state.aggregate.pop(minute, None)
        while state.aggregate and next(iter(state.aggregate)) < minute:   # appliances message never came
            del state.aggregate[next(iter(state.aggregate))]
        if meter_w is not None:
            power_w, total_kwh = meter_w, meter_w / 60 / 1000
            state.meter_minutes += 1
        else:
            power_w, total_kwh = sum(message["watts"].values()), sum(kwh.values())
        state.last = engine.update(message["ts"], kwh, power_w=power_w, total_kwh=total_kwh)
        state.window = window
        state.readings += 1
        return out

    # ----- output -----
    def _send(self, house, kind, message):
        problems = errors(kind, message)
        if problems:  # a bug on our side: never publish a message that breaks the contract
            raise ValueError(f"{kind} message does not follow its schema: {problems[0]}")
        if self.publish is not None:
            self.publish(topic(house, kind), json.dumps(message, separators=(",", ":")).encode("utf-8"))
        return [(topic(house, kind), message)]

    def _emit(self, house, state):
        """Publish the projection of the finished window, and an alert/command if the level changed."""
        if state.last is None or state.emitted == state.window:
            return []
        state.emitted = state.window
        p = state.last
        ts = minute_ts((state.window + 1) * self.window_min)
        projection = p.to_message(house)
        projection["ts"] = ts
        out = self._send(house, "projection", projection)
        state.projections += 1

        if p.level != state.told_level:
            if p.level is not None:
                alert = p.alert_message(house)
                alert["ts"] = ts
                out += self._send(house, "alert", alert)
                state.alerts += 1
                self.log(f"[slab] {ts} {house} {p.level.upper()}: {alert['message']}")
            else:
                self.log(f"[slab] {ts} {house} warning cleared ({p.projected_kwh:.0f} kWh projected)")
            out += self._commands(house, state, p, ts)
            state.told_level = p.level
        return out

    def _commands(self, house, state, p, ts):
        if not self.commands:
            return []
        rank = {None: 0, "warn": 1, "critical": 2}
        candidates = {name: kwh for name, kwh in p.kwh_by_appliance.items() if name in self.limitable and kwh > 0}
        if rank[p.level] >= rank[self.limit_at] and state.limited is None and candidates:
            appliance = max(candidates, key=lambda name: (candidates[name], name))
            if p.crossed and p.cross_date:
                reason = f"crossed 200 units on {nice_date(p.cross_date)}"
            elif p.cross_date:
                reason = f"projected to cross 200 units on {nice_date(p.cross_date)}"
            else:
                reason = f"projected {p.projected_kwh:.0f} units this month"
            state.limited = appliance
            state.commands += 1
            return self._send(house, "command", {"ts": ts, "house": house, "appliance": appliance,
                                                  "action": "limit", "reason": reason})
        if p.level is None and state.limited is not None:
            appliance, state.limited = state.limited, None
            state.commands += 1
            return self._send(house, "command", {"ts": ts, "house": house, "appliance": appliance,
                                                  "action": "restore",
                                                  "reason": f"projected {p.projected_kwh:.0f} units, under 200"})
        return []

    def flush(self):
        """Publish the projection of every house's open window (at the end of a replay)."""
        out = []
        for house, state in self.houses.items():
            out += self._emit(house, state)
        return out

    # ----- restarts -----
    def save(self, path):
        """Keep the houses' month totals, so a restart does not start the month from zero."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "wb") as f:
            pickle.dump(self.houses, f)
        tmp.replace(path)

    def load(self, path):
        """Load houses saved by save(). Only load files this program wrote (pickle runs code)."""
        with open(path, "rb") as f:
            self.houses = pickle.load(f)
        for state in self.houses.values():
            state.engine.tariff = self.tariff

    def report(self):
        lines = []
        for house, s in sorted(self.houses.items()):
            p = s.last
            lines.append(f"[slab] {house}: {s.readings} readings ({s.meter_minutes} with the meter total), "
                         f"{s.projections} projections, {s.alerts} alerts, {s.commands} commands, "
                         f"{s.engine.ignored} ignored"
                         + (f"; last: {p.mtd_kwh:.1f} kWh so far, {p.projected_kwh:.1f} projected" if p else ""))
        if self.rejected:
            lines.append(f"[slab] rejected {self.rejected} invalid messages")
        return "\n".join(lines)


def build_parser():
    from edge import mqttio

    parser = argparse.ArgumentParser(description="SlabSense slab engine: appliances -> projection, alert, command.")
    parser.add_argument("--tariff", default=str(DEFAULT_TARIFF))
    parser.add_argument("--window-min", type=int, default=15, help="projection every N simulated minutes")
    parser.add_argument("--units", choices=["auto", "appliances"], default="auto",
                        help="auto: units from the meter (aggregate) when available; appliances: sum of the estimates")
    parser.add_argument("--no-commands", action="store_true", help="do not send smart-plug commands")
    parser.add_argument("--limit-at", choices=["warn", "critical"], default="critical",
                        help="warning level at which an appliance is limited")
    parser.add_argument("--limitable", nargs="+", default=["ac", "water_pump"],
                        help="appliances the smart plug may limit (the one with most energy is chosen)")
    parser.add_argument("--qos", type=int, choices=[0, 1], default=1)
    parser.add_argument("--session-expiry-s", type=int, default=3600,
                        help="broker keeps messages this long while the service is down (0 = off)")
    parser.add_argument("--client-id", default="slabsense-slab")
    parser.add_argument("--state-file", default=None, help="save/load the month's totals here across restarts")
    parser.add_argument("--exit-after-idle-s", type=float, default=0,
                        help="stop when no message has arrived for this long (end of a replay; 0 = never)")
    mqttio.add_connection_args(parser)
    return parser


def main(argv=None):
    from edge import mqttio

    args = build_parser().parse_args(argv)
    service = SlabService(args.tariff, window_min=args.window_min, units=args.units,
                          commands=not args.no_commands, limit_at=args.limit_at, limitable=args.limitable)
    if args.state_file and Path(args.state_file).exists():
        service.load(args.state_file)
        print(f"[slab] loaded {len(service.houses)} houses from {args.state_file}", file=sys.stderr)

    lock = threading.Lock()
    last_message = {"at": None}
    accepting = threading.Event()
    accepting.set()

    def on_message(client, userdata, msg):
        # Acknowledged only after it is handled: while stopping, messages stay with the broker for next time.
        if not accepting.is_set():
            return
        last_message["at"] = time.monotonic()
        with lock:
            try:
                service.handle(msg.topic, bytes(msg.payload))
            except Exception as exc:  # one bad message must not stop the service
                service.log(f"[slab] error on {msg.topic}: {exc!r}")
        if msg.qos > 0:
            client.ack(msg.mid, msg.qos)

    subscriptions = [topic("+", "appliances")] + ([topic("+", "aggregate")] if args.units == "auto" else [])
    client = mqttio.connect(args, client_id=args.client_id, on_message=on_message, subscriptions=subscriptions,
                            session_expiry_s=args.session_expiry_s, manual_ack=True)
    service.publish = lambda name, payload: client.publish(name, payload, qos=args.qos)
    print(f"[slab] listening on {args.host}:{args.port} for {', '.join(subscriptions)} (Ctrl+C to stop)",
          file=sys.stderr, flush=True)

    stopping = threading.Event()
    signal.signal(signal.SIGINT, lambda *a: stopping.set())
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *a: stopping.set())
    finished = False
    while not stopping.wait(0.5):
        idle = args.exit_after_idle_s
        if idle > 0 and last_message["at"] is not None and time.monotonic() - last_message["at"] > idle:
            print(f"[slab] no messages for {idle:g} s, stopping", file=sys.stderr, flush=True)
            finished = True
            break

    accepting.clear()
    with lock:
        # The open window is published only at the end of a replay; after Ctrl+C a restart continues it.
        if finished:
            service.flush()
        if args.state_file:
            service.save(args.state_file)
    time.sleep(0.5)  # let the last publishes leave
    client.disconnect()
    client.loop_stop()
    print(service.report(), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
