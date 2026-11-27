# samples/  (Member 1)

`h01_30days.csv` is a **synthetic placeholder**: 30 days of one made-up house, one row per minute, columns `ts, house, aggregate_w, ac_w, fridge_w, other_w`. It exists only so Members 2, 3 and 4 can build and test their parts before the real data is ready. Do not use it for evaluation and do not show it in the report as real data.

Re-create it with `python samples/make_synthetic_sample.py`.

When the dataset audit is done, Member 1 replaces it with a 30-day cut from real PRECON data using the same columns (rename the file `h01_30days.csv` and keep the appliance names agreed in `docs/contracts.md`), and tells the group.
