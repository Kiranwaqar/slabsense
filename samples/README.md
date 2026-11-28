# samples/  (Member 1)

| File | What it is |
| --- | --- |
| `h01_30days.csv` | 30 days (1 to 30 June 2018), 1 reading per minute, of ONE real PRECON house, labelled `h01`. Columns: `ts, house, aggregate_w, ac_w, fridge_w, other_w`. |
| `h01_30days.source.txt` | Says which real house and channels it was cut from. |
| `h01_30days_estimated.csv` | The same file plus the real model's estimates: `ac_est_w, fridge_est_w, water_pump_est_w, other_est_w`. Use this when you cannot run PyTorch. |

`ts` is the house's local clock time with a trailing `Z` (simulated time), so month boundaries stay at local midnight.

How they are made:

```
python data/build_appliance_map.py --precon <precon houses> --rewdp <rewdp folder>
python samples/make_real_sample.py --precon <precon houses>
python models/export_estimates.py --input samples/h01_30days.csv --model models/cnn.pt --out samples/h01_30days_estimated.csv
```

`make_synthetic_sample.py` makes a made-up placeholder with the same columns. Use it only if the real file is missing. Never use it for evaluation or show it in the report as real data.
