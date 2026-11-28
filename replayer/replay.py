"""Replayer (Member 2): plays recorded whole-house power back as a smart meter, one `aggregate` message per minute.

    python -m replayer.replay samples/h01_30days.csv                        # one house, 3600x (30 days in 12 min)
    python -m replayer.replay samples/h01_30days.csv --speed 0              # as fast as possible
    python -m replayer.replay samples/h01_30days.csv --days 3
    python -m replayer.replay samples/h01_30days.csv --shift-to 2026-06-01   # June 2018 data as June 2026
    python -m replayer.replay data/processed:h115 data/processed:h120       # processed houses (see data/README.md)
    python -m replayer.replay samples/h01_30days.csv samples/h01_30days.csv=h02   # the same file as a second house
    python -m replayer.replay samples/h01_30days.csv --dry-run | head       # print the messages, no broker

A source is one of:
  - a CSV with columns ts, aggregate_w and (optionally) house, like samples/h01_30days.csv
  - FOLDER:HOUSE, a processed house read with data.preprocess.load_house
Add "=NEWID" to publish a source under another house id.

Rules (docs/contracts.md):
  - `ts` comes from the data, never from the clock. The computer's clock is only used to pace the replay.
  - A minute with no reading (NaN) is not published, the way a real meter drops a reading. The edge service fills the gap.
  - Several houses are merged in time order (ties: house id order), so the same input always gives the same messages
    in the same order.
"""
import argparse
import re
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from edge import mqttio

HOUSE_ID = re.compile(r"^h[0-9]{2,3}$")
TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _check_house(house):
    if not HOUSE_ID.match(house):
        raise ValueError(f"house id must look like h01 or h115, got {house!r}")
    return house


def load_source(spec, days=None, start=None):
    """Read one source and return a DataFrame with columns ts (UTC, minute precision), house, p_w.

    Rows with no reading are dropped; negative readings become 0 (the schema does not allow negative power).
    """
    spec, _, rename = spec.partition("=")
    path = Path(spec)
    if path.suffix.lower() == ".csv" or path.is_file():
        frame = pd.read_csv(path)
        if "aggregate_w" not in frame or "ts" not in frame:
            raise ValueError(f"{path}: needs columns ts and aggregate_w")
        house = rename or (str(frame["house"].iloc[0]) if "house" in frame else None)
        if house is None:
            raise ValueError(f"{path}: no house column; give one with {spec}=h01")
        frame = frame[["ts", "aggregate_w"]]
    else:
        folder, sep, house_name = spec.rpartition(":")
        if not sep or not folder:
            raise ValueError(f"source {spec!r} is neither a CSV file nor FOLDER:HOUSE")
        from data.preprocess import load_house

        frame = load_house(folder, house_name)[["aggregate_w"]].reset_index()
        house = rename or house_name
    _check_house(house)

    ts = pd.to_datetime(frame["ts"], utc=True).dt.floor("min")
    out = pd.DataFrame({"ts": ts, "house": house, "p_w": frame["aggregate_w"].astype(float).to_numpy()})
    out = out.drop_duplicates("ts", keep="first").sort_values("ts", kind="stable")
    if start is not None:
        out = out[out["ts"] >= pd.Timestamp(start, tz="UTC")]
    if days is not None and len(out):
        out = out[out["ts"] < out["ts"].iloc[0] + pd.Timedelta(days=days)]
    out = out[np.isfinite(out["p_w"])]
    out["p_w"] = out["p_w"].clip(lower=0.0).round(1)
    return out.reset_index(drop=True)


def merge_sources(frames):
    """All houses in one time-ordered stream; ties are broken by house id so the order is repeatable."""
    houses = [f["house"].iloc[0] for f in frames if len(f)]
    if len(set(houses)) != len(houses):
        raise ValueError(f"two sources use the same house id: {houses}; rename one with FILE=hNN")
    frame = pd.concat(frames, ignore_index=True)
    return frame.sort_values(["ts", "house"], kind="stable").reset_index(drop=True)


def shift_to(frame, date):
    """Move all timestamps by the same amount so the replay starts on `date` (time of day is kept).
    Example: data from June 2018 replayed as June 2026, so it matches the current tariff year."""
    first_day = frame["ts"].min().floor("D")
    offset = pd.Timestamp(date, tz="UTC").floor("D") - first_day
    return frame.assign(ts=frame["ts"] + offset)


def iter_messages(frame):
    """Yield (topic, message dict, simulated time in seconds) for each row."""
    stamps = frame["ts"].dt.strftime(TS_FORMAT).to_numpy()
    seconds = (frame["ts"].astype("int64") // 10**9).to_numpy()
    for ts, house, p_w, sim_s in zip(stamps, frame["house"].to_numpy(), frame["p_w"].to_numpy(), seconds):
        yield mqttio.topic(house, "aggregate"), {"ts": ts, "house": house, "p_w": float(p_w)}, int(sim_s)


class Pacer:
    """Sleeps so that `speed` simulated seconds pass per real second. speed 0 means no sleeping."""

    def __init__(self, speed):
        self.speed = float(speed)
        self.start_real = None
        self.start_sim = None

    def wait(self, sim_s):
        if self.speed <= 0:
            return
        now = time.monotonic()
        if self.start_real is None:
            self.start_real, self.start_sim = now, sim_s
            return
        due = self.start_real + (sim_s - self.start_sim) / self.speed
        if due > now:
            time.sleep(due - now)


def replay(frame, publish, speed=3600.0, log_every=1440, log=print):
    """Publish every row through publish(topic, payload_bytes). Returns the number of messages sent."""
    pacer = Pacer(speed)
    sent = 0
    for name, message, sim_s in iter_messages(frame):
        pacer.wait(sim_s)
        publish(name, mqttio.encode(message))
        sent += 1
        if log_every and sent % log_every == 0:
            log(f"[replayer] {sent} messages, simulated time {message['ts']}")
    return sent


def main(argv=None):
    parser = argparse.ArgumentParser(description="Replay recorded house power as aggregate MQTT messages.")
    parser.add_argument("sources", nargs="+", help="CSV file or FOLDER:HOUSE, optionally followed by =NEWID")
    parser.add_argument("--speed", type=float, default=3600.0,
                        help="simulated seconds per real second (default 3600: one day in 24 s); 0 = as fast as possible")
    parser.add_argument("--days", type=float, default=None, help="replay only the first N days of each source")
    parser.add_argument("--start", default=None, help="skip readings before this time, e.g. 2026-06-10")
    parser.add_argument("--shift-to", default=None,
                        help="move all timestamps so the replay starts on this date, e.g. 2026-06-01")
    parser.add_argument("--qos", type=int, choices=[0, 1], default=1)
    parser.add_argument("--dry-run", action="store_true", help="print the messages instead of publishing them")
    mqttio.add_connection_args(parser)
    args = parser.parse_args(argv)

    frame = merge_sources([load_source(s, days=args.days, start=args.start) for s in args.sources])
    if args.shift_to:
        frame = shift_to(frame, args.shift_to)
    houses = sorted(frame["house"].unique())
    print(f"[replayer] {len(frame)} readings for {', '.join(houses)}", file=sys.stderr)

    if args.dry_run:
        try:
            for name, message, _ in iter_messages(frame):
                print(name, mqttio.encode(message).decode())
        except BrokenPipeError:  # e.g. piped into `head`
            pass
        return 0

    client = mqttio.connect(args, client_id=f"slabsense-replayer-{'-'.join(houses)}")

    last = {"info": None}

    def publish(name, payload):
        info = client.publish(name, payload, qos=args.qos, properties=mqttio.properties_with_sent_time())
        if info.rc != 0:
            raise RuntimeError(f"publish failed with code {info.rc}")
        last["info"] = info

    started = time.monotonic()
    sent = 0
    try:
        sent = replay(frame, publish, speed=args.speed, log=lambda s: print(s, file=sys.stderr))
    except KeyboardInterrupt:
        print("[replayer] stopped", file=sys.stderr)
        return 130
    finally:
        # Wait until the broker has the last message before disconnecting (QoS 1 keeps messages in order).
        if last["info"] is not None:
            last["info"].wait_for_publish(timeout=30)
        client.disconnect()
        client.loop_stop()
    print(f"[replayer] done: {sent} messages in {time.monotonic() - started:.1f} s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
