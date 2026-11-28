"""Virtual smart plug (Member 2, optional actuation step).

A software stand-in for a smart plug with a relay. It subscribes to slabsense/+/command (sent by the slab engine,
Member 3, when the warning level changes), keeps the state of each plug, and logs every change to the screen and
to a CSV file.

    python -m edge.plug                                   # log to results/plug_log.csv
    python -m edge.plug --log results/plug_demo.csv

Command (docs/contracts.md):
    {"ts": "2026-06-14T09:00:00Z", "house": "h01", "appliance": "ac", "action": "limit",
     "reason": "projected to cross 200 units on 24 June"}

"limit" means the plug would cap or switch off the appliance; "restore" gives it full power again.
A repeated command (same state) is logged as "unchanged". Commands that do not follow the schema are rejected.
"""
import argparse
import csv
import json
import signal
import sys
import threading
from pathlib import Path

from edge import mqttio

ROOT = Path(__file__).resolve().parent.parent
LOG_FIELDS = ["ts", "house", "appliance", "action", "state_before", "state_after", "changed", "reason"]


class VirtualPlugs:
    """State of every (house, appliance) plug. All plugs start in the "normal" state."""

    def __init__(self, log_path=None, echo=print):
        from jsonschema import Draft202012Validator

        schema = json.loads((ROOT / "schemas" / "command.schema.json").read_text(encoding="utf-8"))
        self.validator = Draft202012Validator(schema)
        self.state = {}
        self.history = []
        self.rejected = 0
        self.echo = echo
        self._file = None
        self._writer = None
        if log_path:
            path = Path(log_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._file = path.open("w", newline="", encoding="utf-8")
            self._writer = csv.DictWriter(self._file, fieldnames=LOG_FIELDS)
            self._writer.writeheader()

    def handle(self, topic_name, payload):
        """Apply one command. Returns the log row, or None if the command was rejected."""
        try:
            house, kind = mqttio.split_topic(topic_name)
            command = json.loads(payload)
        except (ValueError, UnicodeDecodeError) as exc:
            return self._reject(topic_name, str(exc))
        errors = list(self.validator.iter_errors(command))
        if errors:
            return self._reject(topic_name, errors[0].message)
        if kind != "command" or command["house"] != house:
            return self._reject(topic_name, "topic and house do not match")

        key = (house, command["appliance"])
        before = self.state.get(key, "normal")
        after = "limited" if command["action"] == "limit" else "normal"
        self.state[key] = after
        row = {
            "ts": command["ts"], "house": house, "appliance": command["appliance"], "action": command["action"],
            "state_before": before, "state_after": after, "changed": before != after, "reason": command["reason"],
        }
        self.history.append(row)
        if self._writer is not None:
            self._writer.writerow(row)
            self._file.flush()
        change = f"{before} -> {after}" if before != after else f"unchanged ({after})"
        self.echo(f"[plug] {row['ts']} {house} {command['appliance']}: {change}. Reason: {command['reason']}")
        return row

    def _reject(self, topic_name, reason):
        self.rejected += 1
        self.echo(f"[plug] rejected command on {topic_name}: {reason}")
        return None

    def close(self):
        if self._file is not None:
            self._file.close()
            self._file = None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Virtual smart plug: logs limit/restore commands.")
    parser.add_argument("--log", default=str(ROOT / "results" / "plug_log.csv"))
    mqttio.add_connection_args(parser)
    args = parser.parse_args(argv)

    plugs = VirtualPlugs(args.log, echo=lambda s: print(s, flush=True))
    client = mqttio.connect(args, client_id="slabsense-plug",
                            on_message=lambda c, u, msg: plugs.handle(msg.topic, bytes(msg.payload)),
                            subscriptions=[mqttio.topic("+", "command")])
    print(f"[plug] listening for commands on {args.host}:{args.port} (Ctrl+C to stop)", flush=True)
    stopping = threading.Event()
    signal.signal(signal.SIGINT, lambda *a: stopping.set())
    while not stopping.wait(0.5):
        pass
    client.disconnect()
    client.loop_stop()
    plugs.close()
    limited = [f"{h}/{a}" for (h, a), s in sorted(plugs.state.items()) if s == "limited"]
    print(f"[plug] {len(plugs.history)} commands, limited now: {', '.join(limited) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
