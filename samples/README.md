# samples/  (Member 1)

`h01_30days.csv` is a 30-day, 1-minute sample of ONE house with columns `ts, house, aggregate_w, ac_w, fridge_w, other_w`. It exists so Members 2, 3 and 4 can build and test their parts.

- If `h01_30days.source.txt` exists, the file is a **real cut from PRECON** (the note says which house and which columns). Made by `python samples/make_real_sample.py --precon <folder>`.
- If that note does not exist, the file is the **synthetic placeholder** made by `python samples/make_synthetic_sample.py`. Do not use it for evaluation and do not show it in the report as real data.

The house is always labelled `h01` and `ts` is local clock time written with a trailing `Z` (simulated time). The final appliance list may add more appliances (water pump and so on) as extra keys in `watts`; the message formats in `docs/contracts.md` do not change.
