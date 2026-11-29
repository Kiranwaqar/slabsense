"""Slab engine (Member 3): month-to-date units, projected month-end units, cross date, top appliance, bill.

One SlabEngine per house. Call update() with every `appliances` reading, in time order:

    engine = SlabEngine("slab/tariff.yaml")
    p = engine.update("2026-06-14T09:00:00Z", {"ac": 0.025, "fridge": 0.0016, "other": 0.004})
    p.projected_kwh, p.cross_date, p.level
    p.to_message("h01")        # a `projection` message (docs/contracts.md, schemas/projection.schema.json)

Time: only the `ts` passed in is used, never the computer's clock. Months are calendar months of `ts`.
A reading stamped 14:03 stands for the minute 14:03-14:04 (interval_min minutes).

How the projection works:
  - mtd_kwh: energy of the readings received so far this month.
  - rate: mtd_kwh / minutes actually received. Minutes the meter missed are therefore counted at the
    average rate, not as zero (a real meter still bills them). With no gaps this is mtd / time elapsed.
  - projected_kwh = rate x minutes in the month  (= mtd + rate x every minute not yet received).
  - cross_date: the day the month total goes above the limit (200) at this rate; the day it actually
    happened once it has; None when the projection stays at or under 200.
  - top_appliance: the appliance with the most energy this month, not counting "other" (the leftover).
    top_share: its share of the month's energy.
  - est_bill_pkr: the bill for the projected month-end units (no taxes), see slab/tariff.py.
  - level: None, "warn" (projected above 200) or "critical" (cross date within critical_within_days,
    or already crossed). No warning until min_days days after the month's first reading; a warning
    clears only when the projection drops hysteresis_kwh below 200, so it does not flicker.
  - top_cut_needed: how much less the top appliance must be used for the rest of the month to end at
    200 (0.3 = 30% less); the alert text suggests it. what_if() tries any change, e.g. {"ac": -0.3}.
"""
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from slab.tariff import DEFAULT_TARIFF, Tariff

OTHER = "other"
DISPLAY_NAMES = {"ac": "AC", "fridge": "fridge", "water_pump": "water pump", "other": "other appliances"}


def parse_ts(ts):
    """'2026-06-01T14:03:00Z' (or a datetime) -> aware UTC datetime."""
    if isinstance(ts, datetime):
        moment = ts
    else:
        moment = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def format_ts(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def month_bounds(moment):
    """(start of the month, start of the next month) of `moment`, both UTC."""
    start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start, end


def ordinal(day):
    suffix = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


@dataclass
class Projection:
    # Fields of the `projection` message
    ts: str
    mtd_kwh: float
    projected_kwh: float
    margin_kwh: float
    cross_date: str | None
    top_appliance: str
    top_share: float
    est_bill_pkr: float
    # Extra information, not part of the message
    level: str | None = None              # None, "warn" or "critical"
    crossed: bool = False                 # the month total is already above the limit
    protected: bool = True                # is the month billed at protected rates
    load_kw: float = 0.0                  # load used for the fixed charge
    days_elapsed: float = 0.0             # days since the start of the month
    covered_days: float = 0.0             # days of readings actually received
    top_cut_needed: float | None = None   # cut of the top appliance's remaining use that keeps the month at 200
    kwh_by_appliance: dict = field(default_factory=dict)

    def to_message(self, house):
        """The `projection` message for this house (schemas/projection.schema.json)."""
        return {
            "ts": self.ts,
            "house": house,
            "mtd_kwh": round(self.mtd_kwh, 2),
            "projected_kwh": round(self.projected_kwh, 2),
            "margin_kwh": round(self.margin_kwh, 2),
            "cross_date": self.cross_date,
            "top_appliance": self.top_appliance,
            "top_share": round(min(1.0, max(0.0, self.top_share)), 3),
            "est_bill_pkr": round(self.est_bill_pkr, 0),
        }

    def alert_message(self, house):
        """The `alert` message for this house, or None when there is no warning (schemas/alert.schema.json)."""
        if self.level is None:
            return None
        name = DISPLAY_NAMES.get(self.top_appliance, self.top_appliance)
        share = f"The {name} is {round(self.top_share * 100):.0f}% of your usage."
        if self.crossed and self.cross_date is not None:
            text = f"You crossed 200 units on the {ordinal(int(self.cross_date[8:10]))}. {share}"
        elif self.cross_date is not None:
            text = f"At this pace you cross 200 units on the {ordinal(int(self.cross_date[8:10]))}. {share}"
        else:
            text = f"You are close to 200 units this month ({self.projected_kwh:.0f} projected). {share}"
        if not self.crossed and self.top_cut_needed is not None and 0 < self.top_cut_needed <= 0.95:
            percent = max(5, math.ceil(self.top_cut_needed * 100 / 5) * 5)
            text += f" Using the {name} {percent}% less for the rest of the month keeps you under 200 units."
        return {
            "ts": self.ts,
            "house": house,
            "level": self.level,
            "cross_date": self.cross_date,
            "top_appliance": self.top_appliance,
            "top_share": round(min(1.0, max(0.0, self.top_share)), 3),
            "message": text,
        }


class SlabEngine:
    """Slab engine for ONE house. See the module docstring for the rules."""

    def __init__(self, tariff_path=DEFAULT_TARIFF, interval_min=1, previous_months_kwh=()):
        """tariff_path: slab/tariff.yaml (or a Tariff object).
        interval_min: minutes each reading stands for (1 for the `appliances` messages).
        previous_months_kwh: totals of earlier months, oldest first, for the six-month protected rule."""
        self.tariff = tariff_path if isinstance(tariff_path, Tariff) else Tariff.load(tariff_path)
        self.interval_min = float(interval_min)
        self.history = [float(x) for x in previous_months_kwh]   # completed months, oldest first
        self.last_ts = None
        self.last_minutes = self.interval_min
        self.ignored = 0
        self._start_month(None)

    # ----- state -----
    def _start_month(self, moment):
        self.month_start, self.month_end = month_bounds(moment) if moment else (None, None)
        self.kwh = {}                 # appliance -> kWh this month (from the appliances estimates)
        self.meter_kwh = None         # kWh this month from the meter total, when update() gets total_kwh
        self.covered_min = 0.0        # minutes with a reading this month
        self.first_ts = None          # first reading of this month
        self.peak_w = 0.0
        self.crossed_on = None        # date the month total went above the limit
        self.level = None
        self.protected_at_start = self.tariff.is_protected(self.history)

    def _close_month(self):
        if self.month_start is not None and self.covered_min > 0:
            self.history.append(self._projected())

    # ----- input -----
    def update(self, ts, kwh_by_appliance, power_w=None, total_kwh=None, minutes=None):
        """Add one reading and return the new Projection (or None if ts is not newer than the last one).

        kwh_by_appliance: {appliance: kWh in this reading}; for an appliances message, watts / 60 / 1000.
        power_w (optional): total power of this minute, for the peak load used in the fixed charge.
            Default: the sum of kwh_by_appliance turned back into watts.
        total_kwh (optional): the meter's total kWh for this reading. When given, units come from the
            meter and the appliances only give the shares (the appliance estimates do not always add up
            to the meter total).
        minutes (optional): minutes of readings this update stands for (default interval_min). The backtest
            uses it to feed 15-minute blocks: ts = block start, minutes = readings in the block.
        """
        moment = parse_ts(ts)
        if self.last_ts is not None and moment <= self.last_ts:
            self.ignored += 1
            return None
        if self.month_start is None or moment >= self.month_end:
            self._close_month()
            self._start_month(moment)
        self.last_ts = moment
        if self.first_ts is None:
            self.first_ts = moment
        self.last_minutes = minutes = self.interval_min if minutes is None else float(minutes)

        for name, value in kwh_by_appliance.items():
            self.kwh[name] = self.kwh.get(name, 0.0) + max(0.0, float(value))
        reading_kwh = sum(max(0.0, float(v)) for v in kwh_by_appliance.values())
        if total_kwh is not None:
            self.meter_kwh = (self.meter_kwh or 0.0) + max(0.0, float(total_kwh))
        if power_w is None:
            power_w = (total_kwh if total_kwh is not None else reading_kwh) * 1000 * 60 / max(minutes, 1e-9)
        self.peak_w = max(self.peak_w, float(power_w))
        self.covered_min += minutes

        mtd = self._mtd()
        if self.crossed_on is None and mtd > self.tariff.limit:
            self.crossed_on = moment.date()
        return self.projection()

    # ----- output -----
    def _mtd(self):
        return self.meter_kwh if self.meter_kwh is not None else sum(self.kwh.values())

    def _remaining_min(self):
        """Minutes of the month with no reading yet (the future, plus any missed minutes)."""
        minutes_in_month = (self.month_end - self.month_start).total_seconds() / 60
        return max(0.0, minutes_in_month - self.covered_min)

    def _projected(self):
        if self.covered_min <= 0:
            return 0.0
        mtd = self._mtd()
        return mtd + mtd / self.covered_min * self._remaining_min()

    def _future_kwh_by_appliance(self):
        """kWh each appliance is expected to add in the minutes not yet received, at its rate so far.
        When units come from the meter, the appliance amounts are scaled so they add up to the meter total."""
        total = sum(self.kwh.values())
        if self.covered_min <= 0 or total <= 0:
            return {}
        scale = self._mtd() / total
        factor = scale / self.covered_min * self._remaining_min()
        return {name: kwh * factor for name, kwh in self.kwh.items()}

    def what_if(self, changes):
        """What if some appliances are used more or less for the rest of the month?

        changes: {appliance: fraction}, e.g. {"ac": -0.3} = the AC uses 30% less from now on.
        Returns a dict with the new projected_kwh, margin_kwh, protected, est_bill_pkr and the
        saving_pkr compared with no change. Uses the same rules as projection().
        """
        if self.last_ts is None:
            raise ValueError("no reading yet")
        unknown = set(changes) - set(self.kwh)
        if unknown:
            raise ValueError(f"unknown appliance(s): {sorted(unknown)}")
        limit, load_kw = self.tariff.limit, self.peak_w / 1000.0
        mtd, base = self._mtd(), self._projected()
        future = self._future_kwh_by_appliance()
        projected = mtd + sum(kwh * max(0.0, 1.0 + changes.get(name, 0.0)) for name, kwh in future.items())
        protected = self.protected_at_start and projected <= limit
        base_bill = self.tariff.bill(base, self.protected_at_start and base <= limit, load_kw)
        bill = self.tariff.bill(projected, protected, load_kw)
        return {"projected_kwh": projected, "margin_kwh": limit - projected, "protected": protected,
                "est_bill_pkr": bill, "saving_pkr": base_bill - bill}

    def projection(self):
        """The Projection at the last reading."""
        if self.last_ts is None:
            raise ValueError("no reading yet")
        limit = self.tariff.limit
        mtd = self._mtd()
        projected = self._projected()
        reading_end = self.last_ts + timedelta(minutes=self.last_minutes)

        if self.crossed_on is not None:
            cross = self.crossed_on
        elif projected > limit and mtd > 0:
            rate_per_min = mtd / self.covered_min
            cross_moment = reading_end + timedelta(minutes=(limit - mtd) / rate_per_min)
            last_day = (self.month_end - timedelta(days=1)).date()
            cross = min(cross_moment.date(), last_day)
        else:
            cross = None

        estimated = {k: v for k, v in self.kwh.items() if k != OTHER}
        estimated_total = sum(self.kwh.values())
        if estimated:
            top = max(estimated, key=lambda k: (estimated[k], k))
        else:
            top = OTHER
        share = self.kwh.get(top, 0.0) / estimated_total if estimated_total > 0 else 0.0

        protected = self.protected_at_start and projected <= limit
        load_kw = self.peak_w / 1000.0
        bill = self.tariff.bill(projected, protected, load_kw)

        cut = None
        top_future = self._future_kwh_by_appliance().get(top, 0.0)
        if projected > limit and mtd <= limit and top_future > 0:
            cut = (projected - limit) / top_future

        days_elapsed = (reading_end - self.month_start).total_seconds() / 86400
        data_days = (reading_end - self.first_ts).total_seconds() / 86400
        self.level = self._next_level(mtd, projected, cross, data_days)
        return Projection(
            ts=format_ts(self.last_ts), mtd_kwh=mtd, projected_kwh=projected, margin_kwh=limit - projected,
            cross_date=cross.isoformat() if cross else None, top_appliance=top, top_share=share,
            est_bill_pkr=bill, level=self.level, crossed=mtd > limit, protected=protected, load_kw=load_kw,
            days_elapsed=days_elapsed, covered_days=self.covered_min / 1440, kwh_by_appliance=dict(self.kwh),
            top_cut_needed=cut,
        )

    def _next_level(self, mtd, projected, cross, data_days):
        t = self.tariff
        if mtd > t.limit:
            return "critical"
        if data_days < t.min_days:   # days since the month's first reading, so a mid-month start also waits
            return None
        days_to_cross = (cross - self.last_ts.date()).days if cross is not None else None
        if projected > t.limit:
            if days_to_cross is not None and days_to_cross <= t.critical_within_days:
                return "critical"
            if self.level == "critical" and days_to_cross is not None and days_to_cross <= t.critical_within_days + 1:
                return "critical"   # hysteresis: do not drop to warn because the date moved by a day
            return "warn"
        if self.level is not None and projected > t.limit - t.hysteresis_kwh:
            return "warn"           # hysteresis: stay warned until clearly under the limit
        return None
