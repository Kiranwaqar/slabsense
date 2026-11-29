"""Tariff rules for the slab engine (Member 3): which slab applies, and the estimated bill.

The numbers live in slab/tariff.yaml (S.R.O. 279(I)/2026, Annex A-1). This file only applies them:

    tariff = Tariff.load("slab/tariff.yaml")
    tariff.bill(150, protected=True, load_kw=2.0)    # -> 1 x energy + fixed charge, in PKR, no taxes

Rules (see the comments in tariff.yaml for the reasons):
  - A month is protected if the household is protected (see is_protected) AND the month's units are
    at most protected_limit_units (200). A month above 200 is always billed as non-protected.
  - Protected: benefit of the previous slab, so 150 units = 100 x rate(1-100) + 50 x rate(101-200).
  - Non-protected: no slab benefit, so all units are charged at the rate of the slab the total falls in.
  - Fixed charge = Rs/kW/month of the slab the total falls in x load in kW.
  - Taxes and other surcharges are not included.
"""
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TARIFF = ROOT / "slab" / "tariff.yaml"


@dataclass(frozen=True)
class Slab:
    up_to: float | None      # upper limit in units, None = no limit
    rate: float              # Rs per unit
    fixed_per_kw: float      # Rs per kW per month


class Tariff:
    def __init__(self, config):
        self.config = config
        self.limit = float(config["protected_limit_units"])
        self.rule_mode = config["rule_mode"]
        if self.rule_mode not in ("six_month_memory", "single_month"):
            raise ValueError(f"unknown rule_mode {self.rule_mode!r}")
        self.memory_months = int(config.get("memory_months", 6))
        self.assume_protected_at_start = bool(config.get("assume_protected_at_start", True))
        self.sanctioned_load_kw = config.get("sanctioned_load_kw")
        fixed = config["fixed_charges_pkr_per_kw_month"]
        self.protected = self._slabs(config["protected"], fixed, "protected")
        self.non_protected = self._slabs(config["non_protected"], fixed, "non_protected")
        if self.protected[-1].up_to != self.limit:
            raise ValueError("the last protected slab must end at protected_limit_units")
        warnings = config.get("warnings", {})
        self.critical_within_days = float(warnings.get("critical_within_days", 3))
        self.min_days = float(warnings.get("min_days", 2))
        self.hysteresis_kwh = float(warnings.get("hysteresis_kwh", 5))

    @classmethod
    def load(cls, path=DEFAULT_TARIFF):
        with open(path, encoding="utf-8") as f:
            return cls(yaml.safe_load(f))

    @staticmethod
    def _slabs(rows, fixed, prefix):
        slabs = []
        for row in rows:
            up_to = row["up_to_units"]
            rate = row["rate_pkr_per_unit"]
            if rate is None:
                raise ValueError(f"{prefix} slab up to {up_to}: rate_pkr_per_unit is null")
            key = f"{prefix}_up_to_{up_to}" if up_to is not None else f"{prefix}_above_{slabs[-1].up_to:g}"
            if key not in fixed:
                raise ValueError(f"fixed_charges_pkr_per_kw_month has no {key}")
            slabs.append(Slab(None if up_to is None else float(up_to), float(rate), float(fixed[key])))
        limits = [s.up_to for s in slabs]
        if any(u is None for u in limits[:-1]) or limits[:-1] != sorted(limits[:-1]):
            raise ValueError(f"{prefix} slabs must be in increasing order, with only the last one open")
        return slabs

    # ----- protected status -----
    def is_protected(self, previous_months_kwh):
        """Is the household protected at the start of this month?

        previous_months_kwh: totals of the earlier completed months, oldest first (may be empty).
        six_month_memory: protected only if none of the last `memory_months` months went above the limit.
        single_month: always protected at the start (only the current month's units decide).
        Months without data count as `assume_protected_at_start`.
        """
        if self.rule_mode == "single_month":
            return True
        recent = list(previous_months_kwh)[-self.memory_months:]
        if any(units > self.limit for units in recent):
            return False
        if len(recent) < self.memory_months and not self.assume_protected_at_start:
            return False
        return True

    # ----- bill -----
    def slab_for(self, units, protected):
        """The slab the month's total falls in (protected only if units <= limit)."""
        slabs = self.protected if protected and units <= self.limit else self.non_protected
        for slab in slabs:
            if slab.up_to is None or units <= slab.up_to:
                return slab
        raise ValueError(f"{units} units is above the last slab and no open slab is defined")

    def energy_charge(self, units, protected):
        units = max(0.0, float(units))
        if protected and units <= self.limit:
            # Benefit of the previous slab: each protected slab's units at that slab's rate.
            charge, lower = 0.0, 0.0
            for slab in self.protected:
                if units <= lower:
                    break
                charge += (min(units, slab.up_to) - lower) * slab.rate
                lower = slab.up_to
            return charge
        return units * self.slab_for(units, protected=False).rate

    def fixed_charge(self, units, protected, load_kw):
        load = self.sanctioned_load_kw if self.sanctioned_load_kw is not None else load_kw
        return self.slab_for(max(0.0, float(units)), protected).fixed_per_kw * max(0.0, float(load))

    def bill(self, units, protected, load_kw):
        """Estimated bill in PKR for `units` in one month (no taxes)."""
        return self.energy_charge(units, protected) + self.fixed_charge(units, protected, load_kw)
