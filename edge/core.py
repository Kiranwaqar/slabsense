"""The edge logic for one house (Member 2), kept free of MQTT so it can be tested on its own.

For each `aggregate` reading, HouseEdge:
  1. feeds the reading to the NILM model, one minute at a time (nilm.stream.StreamingDisaggregator),
  2. returns an `appliances` message (watts per appliance for that minute),
  3. adds that minute's energy to the current summary window and, when a reading arrives in the next window,
     returns a `summary` message (kWh per appliance in the finished window).

Time rules:
  - Only the message `ts` is used, never the computer's clock (docs/contracts.md).
  - Summary windows are aligned to the clock: with window_min=15 they are 00:00-00:15, 00:15-00:30, ...
    A summary's `ts` is the END of its window, e.g. readings stamped 14:00 to 14:14 give a summary at 14:15.
  - A reading stamped 14:03 stands for the minute 14:03-14:04, so its energy is watts / 60 / 1000 kWh.
  - A repeated or older `ts` (for example a QoS 1 re-delivery) is ignored.
  - Missing minutes: up to `max_gap_min` missing minutes are passed to the model as missing (update(None)) so its
    history stays aligned in time; after a longer gap the model history is reset. Missing minutes add no energy
    and get no appliances message (the edge does not invent readings).
  - A window with no readings at all gets no summary.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import math

from nilm.stream import StreamingDisaggregator

TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def parse_minute(ts):
    """'2026-06-01T14:03:00Z' -> minutes since 1970-01-01 UTC (seconds are dropped)."""
    moment = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp() // 60)


def format_minute(minute):
    return datetime.fromtimestamp(minute * 60, tz=timezone.utc).strftime(TS_FORMAT)


@dataclass
class HouseStats:
    readings: int = 0          # aggregate messages used
    ignored: int = 0           # repeated or out-of-order ts
    missing_min: int = 0       # minutes passed to the model as missing
    resets: int = 0            # model history resets after a long gap
    summaries: int = 0
    cold_readings: int = 0     # readings before the model's history was full (less accurate)


@dataclass
class _Window:
    start: int
    minutes: int = 0
    kwh: dict = field(default_factory=dict)


class HouseEdge:
    def __init__(self, house, model, window_min=15, max_gap_min=30, watts_decimals=1, kwh_decimals=5):
        if window_min < 1:
            raise ValueError("window_min must be at least 1")
        self.house = house
        self.stream = StreamingDisaggregator(model)
        self.appliances = list(self.stream.appliances)
        if "other" not in self.appliances:
            raise ValueError('the model must estimate "other"')
        self.window_min = int(window_min)
        self.max_gap_min = int(max_gap_min)
        self.watts_decimals = watts_decimals
        self.kwh_decimals = kwh_decimals
        self.last_minute = None
        self.window = None
        self.stats = HouseStats()

    def handle(self, ts, p_w):
        """Process one reading. Returns a list of (kind, message) to publish, kind is 'summary' or 'appliances'.
        A summary of the previous window, when one is due, comes before the new minute's appliances message."""
        minute = parse_minute(ts)
        if self.last_minute is not None and minute <= self.last_minute:
            self.stats.ignored += 1
            return []

        out = []
        if self.window is not None and minute >= self.window.start + self.window_min:
            out += self.flush()
        if self.window is None:
            self.window = _Window(start=minute - minute % self.window_min)

        if self.last_minute is not None:
            gap = minute - self.last_minute - 1
            if gap > self.max_gap_min:
                self.stream.reset()
                self.stats.resets += 1
            else:
                for _ in range(gap):
                    self.stream.update(None)
                self.stats.missing_min += gap
        self.last_minute = minute

        if not self.stream.is_warm:
            self.stats.cold_readings += 1
        raw = self.stream.update(p_w)
        self.stats.readings += 1
        watts = {}
        for name in self.appliances:
            value = raw.get(name, 0.0)
            value = 0.0 if value is None or not math.isfinite(value) else max(0.0, float(value))
            watts[name] = round(value, self.watts_decimals)
            self.window.kwh[name] = self.window.kwh.get(name, 0.0) + value / 60.0 / 1000.0
        self.window.minutes += 1
        out.append(("appliances", {"ts": format_minute(minute), "house": self.house, "watts": watts}))
        return out

    def flush(self):
        """Close the open window and return its summary (or nothing if it has no readings)."""
        window, self.window = self.window, None
        if window is None or window.minutes == 0:
            return []
        self.stats.summaries += 1
        kwh = {name: round(window.kwh.get(name, 0.0), self.kwh_decimals) for name in self.appliances}
        message = {
            "ts": format_minute(window.start + self.window_min),
            "house": self.house,
            "window_min": self.window_min,
            "kwh": kwh,
        }
        return [("summary", message)]
