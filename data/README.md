# data/  (Member 1)

Raw datasets are not committed to git (they are large). `data/raw/` and `data/processed/` are ignored by git.

## 1. Where the data comes from

| Dataset | Houses | Download page |
| --- | --- | --- |
| PRECON (Lahore), LUMS Energy Informatics Group | 42 (`h01` to `h42`) | https://web.lums.edu.pk/~eig/precon.html |
| REWDP, Residential Energy and Weather Data Pakistan, LUMS | 59 used (`h101` to `h159`) | https://lei.lums.edu.pk/datasets/residential-energy-and-weather-data-pakistan.html |

UK-DALE was not used.

## 2. The processed data (101 houses)

`data/preprocess.py` turns each house into one file with one row per minute (about one year per house). It is stored in the Drive folder `slabsense-outputs/processed`. Download it into `data/processed/` inside your clone. To read a house:

```python
from data.preprocess import load_house
df = load_house("data/processed", "h115")
```

Columns (all in watts, `ts` is the index):

| Column | Meaning |
| --- | --- |
| `aggregate_w` | whole-house power |
| `ac_w` | all metered AC channels added together |
| `fridge_w` | fridge channel |
| `water_pump_w` | water pump channel |
| `other_w` | everything else: aggregate minus the metered appliances, never below zero |

An appliance a house does not meter is NaN, not zero.

## 3. Target appliances

`ac`, `fridge`, `water_pump`, and `other` (the leftover). Other appliances were dropped because too few houses meter them on their own. `data/build_appliance_map.py` writes `data/appliance_map.csv` (which house has which channels). The on-threshold used for on/off scoring is: ac 150 W, fridge 50 W, water pump 100 W, other 100 W.

## 4. Train, validation and test split

`data/make_splits.py` writes `data/splits.json`: split by house (not by time), about 70/10/20 inside groups of houses that have the same appliances, seed 42. Result: 53 train, 7 validation, 16 test houses (76 labelled; 25 houses are not used for scoring). The test houses are used once, at the end, by `models/evaluate_test.py`.

## 5. Known problems in the labels

- In some houses the AC channel does not cover every AC (for example an AC with no meter of its own), so big loads appear in the total while the AC channel reads zero. 18 training houses and 5 test houses are affected.
- In 5 of the 76 labelled houses the AC channel is larger than the whole-house meter (h103, h115, h123, h134, h138), which cannot be right.
- Some fridge or pump channels are dead or inconsistent. `data/label_checks.py` writes `results/label_consistency.csv` and the training code skips such channels.

Use `results/` to see how this affects the scores.
