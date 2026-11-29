# 2. Tariff background

## 2.1 The 200-unit line

In Pakistan, household electricity is billed in "units" (1 unit = 1 kWh) and the price per unit depends on how
many units the house uses in the month. Households are split into two groups. **Protected** households use 200
units a month or less and pay much lower rates. **Non-protected** households pay the higher rates. The problem is
that the line is a cliff, not a slope: one unit too many can make the whole month far more expensive, and the
family only finds out when the bill arrives after the month has ended. SlabSense exists to warn them before that
happens.

## 2.2 Where our numbers come from

All rates in the project come from one official source: **S.R.O. 279(I)/2026, dated 12 February 2026**, the
Ministry of Energy (Power Division) notification of NEPRA's uniform tariff, **Annex A-1 "General supply tariff -
Residential"**, for houses with a sanctioned load under 5 kW. The annex has two rate columns. Column C is NEPRA's
cost-based rate; column D, "GOP applicable variable charges", is what households actually pay after the
government's adjustment, so I used column D. Column B gives the fixed charges.

The only copy we had was a low-resolution scan, so I read the numbers by eye and wrote them, with their source, in
`slab/tariff.yaml`. The rows up to 300 units are clear. The rows above 300 are blurry; I entered my best reading
and marked them `verified: false`.

| Units in the month | Protected (Rs/unit) | Non-protected (Rs/unit) | Fixed charge (Rs per kW per month) |
| --- | --- | --- | --- |
| 1 - 100 | 10.54 | 22.44 | 200 protected, 275 non-protected |
| 101 - 200 | 13.01 | 28.91 | 300 protected, 300 non-protected |
| 201 - 300 | not protected | 33.10 | 350 |
| 301 - 400 | | 36.46 (blurry) | 400 |
| 401 - 500 | | 38.95 (blurry) | 500 |
| 501 - 600 | | 40.22 (blurry) | 675 |
| 601 - 700 | | 41.85 (blurry) | 675 |
| above 700 | | 47.20 (blurry) | 675 |

The annex also has two "life line" rows (up to 50 units at Rs 3.95 and 51 to 100 units at Rs 7.74, with no fixed
charge). These are for a special category of very small consumers and do not apply to the houses in our data.

## 2.3 The rules under the table, and how I applied them

**Slab benefit.** A footnote says "only protected residential consumers will be given the benefit of one
previous slab". I applied it like this:

- A **protected** month is charged slab by slab: 150 units cost 100 x 10.54 + 50 x 13.01 = Rs 1,704.50.
- A **non-protected** month gets no benefit, so every unit is charged at the rate of the slab the total falls
  in: 250 units cost 250 x 33.10 = Rs 8,275.

**Fixed charges** are not a flat amount: they are rupees per kW of load per month, at the rate of the slab the
month falls in. The notice says that for ordinary (non time-of-use) homes they are based on the **sanctioned
load**, the load the house is registered for. (The rule "50% of the sanctioned load or the maximum demand,
whichever is higher" is for time-of-use homes of 5 kW and above.) Our datasets do not include sanctioned loads,
so I used the highest power the house has drawn so far in the month as a stand-in, because a house's sanctioned
load must be at least what it actually draws. A fixed sanctioned load can be set in `tariff.yaml` instead.

**Who is protected.** The notice does not define "protected". As reported in 2026, a household that goes above
200 units loses protected status for the following six months. I implemented this as `rule_mode:
six_month_memory`, with `single_month` (only the month that crosses pays more) as a switch. Either way, a month
that itself goes above 200 is billed at non-protected rates.

**What the estimate leaves out.** Taxes, fuel and quarterly adjustments and the TV fee are not included, so our
bill estimate is lower than a real bill. It is meant to show the size of the jump, not to reproduce a bill to the
rupee.

## 2.4 How steep the cliff is

With a 2 kW load, these are the estimated bills (energy plus fixed charge, no taxes) from our tariff code:

| Month | Category | Estimated bill |
| --- | --- | --- |
| 150 units | protected | Rs 2,305 |
| 200 units | protected | Rs 2,955 |
| 201 units | non-protected (the month crossed 200) | Rs 7,353 |
| 150 units | non-protected (a house that crossed in an earlier month) | Rs 4,937 |

One extra unit, from 200 to 201, multiplies the bill by about **2.5**. And with the six-month rule, the house
keeps paying non-protected rates for months afterwards: the same 150 units then cost Rs 4,937 instead of
Rs 2,305. This is why a warning a few days early is worth more than an exact bill after the month is over.
