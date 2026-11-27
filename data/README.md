# data/

Raw data is not committed to git. It lives in the shared Drive folder slabsense-data (rewdp/, precon/).

## Datasets
- PRECON (LUMS, 42 Lahore homes, 1-minute): https://web.lums.edu.pk/~eig/precon.html (download needs a form)
- REWDP (LUMS, 59 homes in 6 cities, 1-minute): https://lei.lums.edu.pk/datasets/residential-energy-and-weather-data-pakistan.html
- REWDP lists Peshawar houses 21-30 twice; the copies without a city prefix are ignored.

## Target appliances: ac, fridge, water_pump, other
Rule: an appliance needs its own channel in at least 8 houses in total and at least 3 in each dataset.
Clean houses: ac 67 (33 PRECON, 34 REWDP), fridge 18 (7, 11), water_pump 19 (6, 13).
Washing machine (10 clean houses, only 2 in PRECON), geyser and iron are too rare, so they stay in "other".
A house whose appliance only appears inside a combined channel (for example "Fridge + Water Pump") is not used for that appliance.
Per-house details: data/appliance_map.csv. House ids: PRECON h01-h42, REWDP h101-h159.

## Pipeline
python data/build_appliance_map.py -> data/appliance_map.csv
python data/preprocess.py -> one clean file per house in Drive (slabsense-outputs/processed)
python data/make_splits.py -> data/splits.json (train / validation / test by whole house)
