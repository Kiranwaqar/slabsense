# 8. Slab engine and forecasting

My part of the project is the step that turns appliance energy into something a family can act on: how many
units the month will end at, whether that crosses the 200-unit line from Section 2, on which day, which appliance
is mostly responsible, and roughly what the bill will be. The code is in `slab/`.

## 8.1 What the slab engine receives and sends

The edge service (Section 7) publishes one `appliances` message per simulated minute with the estimated watts of
each appliance. The slab engine subscribes to these, and also to the meter's `aggregate` readings (Section 8.4
explains why). It publishes three kinds of messages, all defined in `docs/contracts.md`:

- `projection`, every 15 simulated minutes, for the dashboard:

  ```json
  {"ts": "2018-06-10T00:00:00Z", "house": "h01", "mtd_kwh": 94.61, "projected_kwh": 315.36, "margin_kwh": -115.36, "cross_date": "2018-06-20", "top_appliance": "fridge", "top_share": 0.152, "est_bill_pkr": 12737.0}
  ```

- `alert`, only when the warning level changes, with a message written for the family:
  "At this pace you cross 200 units on the 20th. The fridge is 15% of your usage."
- `command`, for the virtual smart plug from Section 7.3: `limit` an appliance when the warning becomes critical,
  and `restore` it when the warning clears or a new month starts.

(These examples are real output for our sample house after nine days of June.)

Like the rest of the system, the slab engine uses only the timestamp inside each message and never the
computer's clock, so a whole month can be replayed in minutes. Every message it receives or sends is checked
against our JSON schemas, and a repeated or older reading is ignored.

## 8.2 Projecting the month

I kept the forecast simple on purpose, so that it can be explained to a family and checked by hand:

- **Month to date:** the energy of all readings received so far this month (watts / 60 / 1000 per minute).
- **Rate:** month-to-date divided by the number of minutes that actually had a reading.
- **Projected month-end:** the rate times the number of minutes in the month.

With no gaps in the data this is exactly "units so far plus the daily average times the days left". The
difference is in how missing minutes are treated. A real meter keeps counting even when our data has a hole, so
dividing by the time elapsed would treat every missed minute as zero use and under-estimate the month. Dividing by
the minutes received instead counts missed minutes at the month's average rate.

The **cross date** is the day the total would pass 200 units at this rate (or the real day, once it has
happened); it is empty when the projection stays at or under 200. The **margin** is 200 minus the projection, so
a negative margin means the house is heading over the line. The **top appliance** is the one with the most energy
this month, leaving out `other`, because "other" is not something a family can act on. The **estimated bill** is
the bill for the projected month-end units, using the rules in Section 2.3, without taxes.

## 8.3 Warning levels

The engine gives each house one of three levels:

| Level | When |
| --- | --- |
| none | the projection is at or under 200 units |
| `warn` | the projection is above 200 units |
| `critical` | the cross date is three days away or less, or the house has already crossed 200 |

Three rules stop the warnings from being noisy:

1. **No warning in the first two days** after the month's first reading. On the first morning of a month the
   projection is based on a few hours, and one hot afternoon can push it far above 200. Counting from the first
   reading (not from the 1st) means a replay or restart in the middle of a month also waits.
2. **A warning clears only when the projection falls 5 units below 200.** Without this, a house hovering around
   200 would get a new alert every time the projection crossed the line.
3. **An alert is sent only when the level changes**, so the family gets at most a few messages a month.

All three numbers are settings in `slab/tariff.yaml`, and the backtest (Section 10.x) tries other values.

When a house is heading over the line, the engine also works out **how much less the top appliance would have to
be used for the rest of the month** to end at 200. If that is possible (95% or less), the alert says so, for
example "Using the AC 20% less for the rest of the month keeps you under 200 units." A small what-if function
tries any change, for example "the AC 30% less", and returns the new projection, protected status and bill.

## 8.4 A problem I found: the appliance estimates do not add up to the meter

My first plan was to count units by adding up the appliance estimates. When I checked this against the meter, the
numbers did not match. When the NILM model over-estimates the appliances, it cannot make "other" negative, so it
sets it to 0, and the appliances then add up to more than the house actually used. On our real sample house the
estimates added up to 326.6 kWh for June, while the meter measured 309.2 kWh, 6% too much. For a project whose
target is to be within 10%, that error is too big to ignore, and it would also move the cross date earlier.

So the slab engine counts units from the meter total and uses the appliance estimates only to tell which
appliance is responsible and by how much. This needed one change outside my folder: the broker's access list only
allowed the slab service to read `appliances`, and Member 4 added read access to `aggregate`. If the meter reading
for a minute is missing, the engine falls back to the sum of the appliances for that minute.

A live run showed a second side of this. When the replayer runs at full speed it sends a whole month in about
16 seconds, but the model needs a few minutes to process it, so the meter readings arrive long before their
appliance estimates. At first my service kept only the last few hours of meter readings waiting, so most of them
were thrown away and the month was counted from the estimates again. It now keeps up to a month of meter readings
waiting for their estimates.

## 8.5 Acting on the warning

The `command` message is the "actuation" step of the project. When a house's warning becomes critical, the slab
service asks the virtual smart plug to limit one appliance, and asks it to restore that appliance when the warning
clears or the month ends. In the first live run the service chose the top appliance, which for our sample house
was the fridge. Switching off a fridge to save units is clearly wrong, so the service now only limits appliances
on a list that can safely be limited (by default the AC and the water pump), choosing the one that used the most
energy this month.

## 8.6 Reliability

- The service subscribes with an MQTT persistent session and acknowledges each message only after handling it,
  so messages sent while it is down are delivered when it comes back.
- With `--state-file`, it saves each house's month-to-date on exit and loads it on start, so a restart in the
  middle of a month does not start counting from zero.
- Projections follow the same 15-minute windows as the edge summaries: readings stamped 14:00 to 14:14 give a
  projection stamped 14:15.
- The engine, the service and the backtest are covered by 49 automated tests, including a test that sends the real
  sample house through Member 2's edge code into the slab service without a broker.

---

# 10.x Evaluation: slab engine

The project proposal set two targets for my part: month-end units within 10% of the real value, and warnings that
come early with few false alarms. I measured them in two ways: a backtest that replays real meter data through the
engine, and a live run of the whole system.

## 10.x.1 Backtest method

`slab/backtest.py` feeds a house's real meter readings, month by month, through the same engine the live service
uses, and checks the warning level every 15 simulated minutes, as the live service does. Only months with at least
90% of their minutes are scored, so a month where the meter was dead does not count. For each month it records:

- **Lead time:** days between the first warning and the moment the running total actually passed 200.
- **Missed warning:** the house crossed 200 without a warning before it.
- **False alarm:** the house was warned but the month ended at or under 200. I report the false-alarm rate as
  false alarms divided by all months that got a warning.
- **Month-end error:** how far the projection at the end of day 5, 10, 15 and 20 was from the real month total.
- **Alerts per month**, to check that the warnings do not flicker.

The results are written to `results/slab_backtest.csv` (one row per house-month) and
`results/slab_backtest_summary.csv`. With `--sweep` it also tries other warning settings and writes
`results/slab_backtest_sweep.csv`.

## 10.x.2 Results on the real sample house

The real sample house (PRECON, June 2018, labelled h01) used 309.2 units in June, so it crossed the line. It
passed 200 units on 19 June at about 10:00.

| Measure | Result |
| --- | --- |
| First warning | 3 June (the earliest the two-day rule allows) |
| Lead time | **16.4 days** before the house crossed 200 |
| First critical warning | 15 June, four days before the crossing |
| Alerts in the month | 2 (warn, then critical), no flickering |
| Projection error at the end of day 5 / 10 / 15 / 20 | +8.1% / +6.8% / +8.6% / +4.8% |

Every projection checked was **within the 10% target**, already from day 5. All of them were slightly too high,
because this house used a little more energy early in the month than later.

Changing when warnings may start moves the lead time one day per day of waiting (17.4 days with a one-day wait,
13.4 days with a five-day wait). Changing how far under 200 a warning must fall before it clears made no
difference for this house, because its projection never came close to 200 again.

This is **one house-month**, so it cannot give a false-alarm rate: a false alarm needs a month that ends under 200.
The same script runs on all 101 cleaned houses in `data/processed/` (`python -m slab.backtest data/processed
--sweep`), and those results replace this table once the data is downloaded.

## 10.x.3 Live run of the whole system

I ran the full chain on Member 4's secured deployment (TLS, a separate login for each part): the replayer
played the real sample house's 30 days, Member 2's edge service ran the real CNN model, my slab service produced
projections and alerts, Member 2's virtual smart plug received the commands, and Member 4's writer stored
everything in InfluxDB.

| Check | Result |
| --- | --- |
| Readings handled by the slab service | 43,200 of 43,200, none ignored or rejected |
| Readings whose units came from the meter total | 43,200 (100%) |
| Month total | 309.2 kWh, the same as the meter |
| Projections published and stored in InfluxDB | 2,880 (one every 15 simulated minutes) |
| Alerts | 2: warn on 3 June, critical on 15 June |
| Smart plug | AC limited on 15 June, "projected to cross 200 units on 18 June" |

The first live run is worth mentioning, because it found two bugs that the unit tests had not. Only 416 of the
43,200 minutes had used the meter total, because the meter readings were thrown away while the edge was still
catching up (Section 8.4), and the plug was told to limit the fridge (Section 8.5). Both were fixed and the second
run above is the result.

## 10.x.4 Units from the appliance estimates

Counting units from the appliance estimates instead of the meter gives 326.6 kWh for the same month, 6% too high.
That is still inside the 10% target on its own, but it adds to the forecasting error, and it moved the predicted
cross date two days earlier. This is why the live service counts units from the meter (Section 8.4).

## 10.x.5 Limits of this evaluation

- The projection assumes the rest of the month looks like the month so far. A heat wave in the last week can still
  push a house over the line with little warning; the backtest's "missed" column measures how often that happens.
- The bill estimate leaves out taxes and adjustments, and uses the month's peak power in place of the sanctioned
  load, so it shows the size of the jump at 200 units rather than an exact bill.
- Rates above 300 units come from a blurry scan and are marked unverified; they only affect houses far above the
  line, where the warning matters more than the exact rupee amount.
