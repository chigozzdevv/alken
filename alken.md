# Alken

Alken is a Bittensor subnet where miners compete to write the daily operating plan for flexible energy assets: batteries, solar and wind plants with batteries, and flexible loads such as data centers. Miners commit public schedules before prices are known. Validators check timely reveals and compare feasible plans against a baseline and the best plan in hindsight. Customers can use the ranking to request a private plan. The customer service delivers the same feasible plan or conditional producer policy that it later evaluates.

This file explains all of Alken in one place: the background, how it works, who does what, the architecture and the code layout. The public docs are at [aiken-hq.web.app/docs](https://aiken-hq.web.app/docs). The repository includes the miner, validator, market adapters, customer service, and [live competition dashboard](https://alken.144-91-113-54.sslip.io/#leaderboard). The six-market trial runs on Bittensor testnet subnet 713. See [Roadmap](#27-roadmap) for where it stands.

## Contents

- **Part 1: Background:** [1. The problem](#1-the-problem) · [2. Electricity markets in plain words](#2-electricity-markets-in-plain-words) · [3. How a flexible asset makes money](#3-how-a-flexible-asset-makes-money)
- **Part 2: What Alken is:** [4. What Alken does](#4-what-alken-does) · [5. The three asset types](#5-the-three-asset-types) · [6. The 11 markets](#6-the-11-markets) · [7. Who is involved](#7-who-is-involved)
- **Part 3: How it works:** [8. One round, end to end](#8-one-round-end-to-end) · [9. Questions (scenarios)](#9-questions-scenarios) · [10. The miner's answer](#10-the-miners-answer-schedule-format) · [11. Price data](#11-price-data) · [12. Scoring](#12-scoring) · [13. Weights and rewards](#13-weights-and-rewards)
- **Part 4: User flows:** [14. Customer](#14-customer-flow) · [15. Miner](#15-miner-flow) · [16. Validator](#16-validator-flow) · [17. Owner](#17-owner-flow)
- **Part 5: Architecture:** [18. Components](#18-components) · [19. Information flow](#19-information-flow) · [20. Folder structure](#20-folder-structure) · [21. SDK shape](#21-sdk-shape) · [22. Code decisions and stack](#22-code-decisions-and-stack) · [23. Bittensor integration](#23-bittensor-integration) · [24. Customer API](#24-customer-api) · [25. Development workflow](#25-development-workflow)
- **Part 6: Safety and fairness:** [26. Threats and defences](#26-threats-and-defences)
- **Part 7: Plan:** [27. Roadmap](#27-roadmap)
- **Part 8: Reference:** [28. Parameters](#28-parameters) · [29. Glossary](#29-glossary) · [30. Sources](#30-sources)

---

## Part 1: Background

### 1. The problem

**Flexible assets earn from timing.** A battery buys energy when it's cheap and sells it when it's expensive. A solar plant with a battery stores its midday output instead of selling it at a negative price. A data center that can shift part of its load avoids the most expensive hours. In every case, the money depends on a plan made before the prices are known.

**Prices swing hard within a day.**
- California's day-ahead market had 516 hours of negative prices between January and May 2026.
- Australia's main market had negative prices in 31% of its five-minute intervals in the last quarter of 2025.
- Texas prices run from −$251/MWh to scarcity spikes in the thousands.

**The margin for error is shrinking.** As more batteries chase the same price swings, the swings get smaller. Texas battery revenue fell from $193 per kW-year in 2023 to $56 in 2024 and $29.4 in 2025. What a battery earns now depends more on how well it's scheduled than on simply being there. Results already differ widely: in Texas in 2025, operators' monthly averages ranged from 38% to 85% of the industry benchmark.

**The tools are closed.** Most owners hand scheduling to an optimizer company such as Tesla Autobidder, Fluence Mosaic, Ascend, Tyba or Habitat. They pay 3% to 10% of revenue, or a revenue floor plus an 80:20 or 85:15 split. Each optimizer runs its own models and reports its own results, so owners can't compare them fairly. There is no public leaderboard of battery scheduling skill for Texas or California.

**New loads need plans too.** Texas is studying about 474 GW of large-load connection requests, about 90% of them data centers. Most of these loads have no trading desk of their own.

Sources for every figure are on the [docs Sources page](https://aiken-hq.web.app/docs/reference/sources).

### 2. Electricity markets in plain words

**Why the price changes all day.** Electricity is hard to store, so on the grid the power produced must match the power used every second. Unlike petrol, its price changes through the day.

**How the price is set.** In Texas, a market operator called ERCOT runs the market as an auction:
1. Power plants offer to sell, each at its own price. Solar and wind are cheapest, because their fuel is free. Gas plants cost more.
2. ERCOT uses the cheapest plants first, until there's enough power for everyone.
3. The most expensive plant it had to switch on sets the price for that hour, and every seller gets that price.

Every other market works in a similar way, each run by its own operator.

**The daily pattern.**

| Time | What happens | Price |
|---|---|---|
| Night | People sleep; little power is needed | Low |
| Midday | Solar farms flood the grid | Very low, sometimes below zero (plants pay to get rid of power) |
| Evening | The sun sets as people get home and switch on cooling and cooking; expensive gas plants must run | Highest of the day |
| Heatwave or plant failure | Supply runs short | Can jump to thousands of dollars for a few hours |

**Two markets for the same electricity.**
- **Day-ahead:** an auction the day before. Sellers and buyers bid for every hour of tomorrow by a fixed deadline (10am Texas time for ERCOT). The results come out in the early afternoon: one price per hour.
- **Real-time:** during the day itself, a new price every 5 or 30 minutes depending on the market. It handles surprises such as a cloudy afternoon or a plant breaking down.

**Units.**
- **MW (megawatt)** is power, a rate: how much flows at once. 20 MW is roughly what a few thousand homes use at once.
- **MWh (megawatt-hour)** is energy, an amount: 20 MW flowing for 2 hours is 40 MWh. Prices are per MWh.

### 3. How a flexible asset makes money

A battery buys electricity when it's cheap (charging) and sells it back when it's expensive (discharging). Two numbers describe it:
- **Power (MW):** how fast it can charge or discharge. Think of it as the width of a door.
- **Energy (MWh):** how much it holds. Think of it as the size of the warehouse.

**A worked day.** A 20 MW / 40 MWh battery in North Texas, with these made-up but typical hourly prices ($ per MWh):

| Hour | 12am | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Price | 28 | 24 | 21 | 18 | 19 | 21 | 23 | 24 | 23 | 22 | 19 | 14 |

| Hour | 12pm | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Price | 8 | 5 | 9 | 20 | 40 | 90 | 140 | 160 | 85 | 55 | 40 | 32 |

For this worked example the battery must start and finish empty. Round-trip efficiency is 86%, split equally between charging and discharging, and wear costs $5 per MWh sold. Each hourly action is a multiple of 0.001 MW. A full-day mixed-integer solve gives the following optimal executable schedule. All other hours are idle.

| Local time | Action | Cash before wear |
|---|---|---:|
| 03:00 | Buy 0.018 MWh at $18 | −$0.324 |
| 07:00 | Sell 0.015 MWh at $24 | +$0.360 |
| 12:00–14:00 | Buy 20, 20 and 3.132 MWh at $8, $5 and $9 | −$288.188 |
| 18:00–19:00 | Sell 17.094 and 20 MWh at $140 and $160 | +$5,593.160 |
| Wear | 37.109 MWh sold at $5/MWh | −$185.545 |
| **Simulated profit** | | **$5,119.463 ($5,119.46 to the cent)** |

The solver's feasible objective and upper bound agree. Replaying all 24 actions checks the power limit, energy limit and empty endpoint. With continuously variable power the upper bound is $5,119.556004. Run `uv run examples/verify_storage_benchmark.py` from the repository root to reproduce this worked example. [Worked-example check](examples/verify_storage_benchmark.py)

**The catch is timing.** The plan has to be decided before the 10am auction closes, but the prices only come out in the afternoon. So whoever writes the plan is betting on a price forecast. A good forecast makes money and a bad one loses it. That skill, forecasting and planning, is exactly what Alken makes miners compete on.

It also helps the grid. The battery soaks up cheap solar at midday and gives it back in the evening, so fewer expensive gas plants have to run.

---

## Part 2: What Alken is

### 4. What Alken does

Alken ranks planners on a common set of public assets. Customers can request a private plan from a ranked planner or explicitly enroll an asset in the public competition.

- **The question (a scenario):** one asset, in one market, at one price location, for one day. Example: a 20 MW / 40 MWh battery at California’s NP15 hub for Wednesday.
- **The answer (a schedule):** one value per market interval. Example: 24 hourly MW values, positive to sell and negative to buy.
- **The grading:** once validators agree on the official prices and any required generation data, they replay the feasible plan and compare it with a baseline and a hindsight benchmark.
- **The product:** the customer receives a feasible plan for a specified market, operating day and mechanism. Planner selection uses the public ranking for that mechanism, market and asset type. The service records the asset’s starting state and the exact plan used for the later result.

Three choices keep it about skill, not luck:
- **Scored against a baseline.** A plan with no skill, replaying yesterday's best plan, already earns about 84% of the best possible (measured on two weeks of California prices). Alken pays only for the gap a miner closes beyond that.
- **Money-weighted over 14 days.** A quiet day with little money at stake can't swing a score.
- **Many price paths.** The trial covers nine price series across six markets.

**What Alken is not:**
- **A price forecast feed.** Miners can forecast however they like. Alken scores the decision, in money, and customers receive schedules, never raw prices.
- **A trading venue.** Alken never bids into a market. Customers decide whether to follow a schedule.
- **A controller.** Alken sends schedules. It never connects to a physical asset.
- **Paid for other grid services at launch.** Launch scoring covers energy prices only. Ancillary services, capacity and demand-response payments are on the roadmap.

### 5. The three asset types

Each type is called a template. All three run on one simulator, in both the day-ahead and real-time competitions.

| Template | Real-life example | Typical owner | What the schedule says, each interval |
|---|---|---|---|
| **Storage** | A 20 MW grid battery | Storage developers, utilities, optimizers | Net power in MW: positive = discharge (sell), negative = charge (buy), 0 = wait |
| **Producer** | A 100 MW solar farm with a battery behind one grid connection | Independent power producers | Share of available output to generate (0 to 1), and the battery's net power |
| **Flexible consumer** | A data center, factory or crypto miner | Data centers, factories, crypto miners | How much power to draw (MW), while still meeting the day's energy need |

The trial uses the CAISO solar and wind reports for producer scenarios.

### 6. The 11 markets

The hackathon schedule uses six of the eleven adapters. Active locations are IESO Ontario Zonal Price, CAISO TH_NP15_GEN-APND, MISO ILLINOIS.HUB, NEM NSW1, WEM and GB. Adding a market or location requires a coordinated schedule change. A local connection failure never changes the competition.

| Market | Where | Currency | Day-ahead | Real-time interval | Rounds |
|---|---|---|---|---|---|
| ERCOT | Texas | USD | Hourly | 15 min | Adapter only |
| CAISO | California | USD | Hourly | 5 min | Day-ahead 2, Real-time 2 |
| PJM | Mid-Atlantic US | USD | Hourly | 5 min | Adapter only |
| MISO | Midwest US | USD | Hourly | 5 min | Day-ahead 2, Real-time 2 |
| SPP | Central US | USD | Hourly | 5 min | Adapter only |
| NYISO | New York | USD | Hourly | 5 min | Adapter only |
| ISO-NE | New England | USD | Hourly | 5 min | Adapter only |
| IESO | Ontario, Canada | CAD | Hourly | 5 min | Day-ahead 1, Real-time 2 |
| NEM | Eastern Australia | AUD | None | 5 min | Real-time 1 |
| WEM | Western Australia | AUD | None | 5 min | Real-time 1 |
| GB | Great Britain | GBP | None | 30 min | Real-time 2 |

Together they hold about 59 GW of grid batteries.

**Why these eleven.** A market is covered only when it passes five tests:
1. Real spot prices, hourly or finer, set by a market.
2. Prices a script can fetch for free, reliably and soon after delivery.
3. Terms that let validators use the prices to score algorithms without anyone republishing them.
4. Enough flexible assets and paying buyers.
5. Timing that fits a mechanism.

GB uses Elexon’s system price on the difference between net delivery and the contracted position. Public scenarios assume a zero contract position. A private result needs the operator’s position and contract cashflows to estimate combined energy revenue. [Elexon’s imbalance pricing rules](https://www.elexon.co.uk/bsc/settlement/imbalance-pricing/)

GB and Australia join only the real-time competition: GB's day-ahead prices belong to private exchanges and need a licence, and Australia has no day-ahead auction.

**Later markets.**
- **Phase 2 (first half of 2027):** Japan and Alberta.
- **Phase 3:** markets that need a data licence: mainland Europe day-ahead, India, Chile, the Philippines, Singapore, South Korea, Mexico and Brazil.
- **Watch-list:** Nigeria, the West African Power Pool, South Africa, the Southern African Power Pool and Kenya. They join as soon as they publish hourly wholesale prices.

### 7. Who is involved

| Who | What they do | What they send | What they get |
|---|---|---|---|
| **Market operators** (ERCOT, CAISO and the rest) | Run the electricity markets and publish official prices. They don't know Alken exists. | Public price files | Nothing from Alken |
| **Owner (the Alken team)** | Writes the open software, sets the subnet's settings, publishes the signed list of opted-in public assets, runs the customer API, the leaderboard and a validator, buys alpha with customer fees | Subnet settings on chain; the signed opt-in list | 18% of the subnet's emissions; customer fees |
| **Miners** | Write schedules with their own methods | A hash on chain before each deadline; their schedules to validators after it | Alpha, according to their scores |
| **Validators** | Verify and receipt public reveals, certify settlement inputs, replay public plans and set weights | Receipt proofs, signed manifests and weights | Alpha dividends, for themselves and their stakers |
| **Customers** | Asset owners who want better schedules | Asset limits, dated starting inputs for each mechanism and a monthly fee | A feasible plan and its simulated result |
| **Bittensor chain** | Stores registrations, hashes, weights and stake; runs Yuma consensus; pays emissions | Block hashes (the random seed) | Fees for transactions |

---

## Part 3: How it works

### 8. One round, end to end

A round is one batch of scenarios with one deadline. There are four rounds a day: two for the day-ahead competition (mechanism 0) and two for the real-time competition (mechanism 1). Every round follows the same steps around its commit time T:

| When | What happens |
|---|---|
| T − 24 h | The scenarios are fixed from a block hash |
| Before T | Miners build schedules and post a hash of them on chain |
| T to T + 30 min | Validators verify and retain public reveals, then certify and anchor batch receipts |
| T + 30 min | Deliver the feasible plan available to the customer, or the marked baseline fallback |
| Later | The market publishes prices |
| Template settlement checkpoint | Validators certify the source revisions and receipt list, then score independently |
| Every tempo (~72 min) | Validators set weights; the chain pays out |

**The four daily rounds** (UTC; D is the operating day, in each market's own time):

| Round | Mechanism | Markets | Commit by | Reveal by | Settlement checkpoint |
|---|---|---|---|---|---|
| Day-ahead 1 | 0 | IESO | 08:00 on D − 1 | 08:30 on D − 1 | 00:00 on D |
| Day-ahead 2 | 0 | CAISO, MISO | 13:00 on D − 1 | 13:30 on D − 1 | Storage and consumers at 00:00 on D. CAISO producers at 08:00 on D + 2. |
| Real-time 1 | 1 | NEM, WEM | 13:00 on D − 1 | 13:30 on D − 1 | 16:00 on D + 1 |
| Real-time 2 | 1 | GB, CAISO, MISO, IESO | 22:00 on D − 1 | 22:30 on D − 1 | 08:00 on D + 2 |

Three rules fix every time:
1. **Commit before the market's own deadline.** A day-ahead schedule is useful only if the owner can still submit it to the auction. A real-time schedule must be set before its day starts.
2. **Reveal before any related price is published.** Otherwise a miner could see prices, then decide whether to reveal. This includes neighbouring markets: New York's day-ahead results say a lot about PJM's and New England's, so the two day-ahead reveals close early.
3. **Fixed UTC times that work in winter and summer,** because the US, Britain and Australia change their clocks on different dates.

**Timing illustration for the inactive ERCOT adapter in winter**

| Step | UTC | Lagos | Texas |
|---|---|---|---|
| Scenarios fixed from the block hash | Mon 13:00 | Mon 14:00 | Mon 07:00 |
| Commit deadline | Tue 13:00 | Tue 14:00 | Tue 07:00 |
| Reveal closes; customer receives the schedule | Tue 13:30 | Tue 14:30 | Tue 07:30 |
| ERCOT day-ahead offers close | Tue 16:00 | Tue 17:00 | Tue 10:00 |
| ERCOT publishes Wednesday's day-ahead prices | Tue afternoon | Tue evening | Tue early afternoon |
| Battery price and settlement checkpoint | Wed 00:00 | Wed 01:00 | Tue 18:00 |
| Wednesday is operated | Wed 06:00 to Thu 06:00 | Wed 07:00 to Thu 07:00 | All of Wednesday |

The day-ahead battery and consumer need only the day-ahead price snapshot to settle. At 00:00 UTC on D, pin the Day-ahead 2 price revision for every scenario location, including locations used only by its producers. A California solar or wind plant then needs all of day D’s actual regional generation. Its day-ahead producer checkpoint is 08:00 UTC on D + 2, Friday for a Wednesday plan. Both templates still deliver on Tuesday. Real-time checkpoints allow 24 hours after the last market day ends. Results finalize only once the [settlement manifest](#11-price-data) is certified.

**Checking the deadline.** A commitment counts if it's in a block whose timestamp is earlier than the commit time. Blocks come about every 12 seconds and each carries its timestamp, so every validator applies the same cut-off. Day-ahead 2 and Real-time 1 share the 13:00 deadline, so a miner posts three commitments a day, one per deadline. A public reveal requires a batch receipt anchored in a successful chain transaction inside the reveal window. Historical finalized block timestamps govern inclusion even if a proof arrives locally later. Section 16 specifies the quorum and recovery rules.

### 9. Questions (scenarios)

**What a scenario holds:**

| Field | Example |
|---|---|
| Round | `2026-12-23/day-ahead-2` |
| Market | `caiso` |
| Location | `TH_NP15_GEN-APND` |
| Template | `storage` |
| Asset | 20 MW, 40 MWh, 86% round-trip efficiency, $4/MWh wear, starts half full |
| Operating day | 23 December 2026, in California time |
| Source | `synthetic` (random) or `customer` (explicit public opt-in) |

**How many.** Each round has six scenarios per market, two per template. The hackathon schedule assigns producer scenarios to CAISO. Other markets split those two slots between storage and consumer.

| Round | Markets | Scenarios |
|---|---|---|
| Day-ahead 1 | 1 | 6 |
| Day-ahead 2 | 2 | 12 |
| Real-time 1 | 2 | 12 |
| Real-time 2 | 4 | 24 |
| **A day** | | **54**, plus public opt-in assets |

**Drawn from the chain.** A round's random scenarios come from a seed: the hash of the first block whose timestamp is at or after the round's commit time minus 24 hours. Nobody can know that hash in advance, and once the block exists, everyone can read it. Each random choice j in the round uses:

```text
u_j = int( SHA256(seed || round || j) ) / 2^256        a number between 0 and 1
```

Locations and template slots are fixed for the trial. Each u_j determines an asset parameter in a fixed order. SHA-256 works the same in every programming language, so every miner and validator derives exactly the same list.

**Public opt-in assets.** An operator can explicitly include an asset in the public round for a named day and mechanism. Consent and valid publishable inputs are due before the signed list freezes at T − 24 hours. Anyone can see which scenarios came from customers, their location, equipment and operating parameters, the miners' submissions and the scores. Names and account IDs are omitted, but equipment details may identify a site. Withdrawal before the freeze prevents publication. Published history remains available for replay. The default private service sends a job only to the customer service and the assigned planner authorized by the operator. Private jobs do not enter this list or the public scores.

**Adapter locations**

Only the trial locations listed in Section 6 are eligible for scheduling.

| Market | Locations |
|---|---|
| ERCOT | Hubs `HB_NORTH`, `HB_HOUSTON`, `HB_SOUTH`, `HB_WEST` |
| CAISO | Trading hubs `TH_NP15_GEN-APND`, `TH_SP15_GEN-APND`, `TH_ZP26_GEN-APND` |
| PJM | Hubs, starting with `WESTERN HUB` |
| MISO | Hubs `ILLINOIS.HUB`, `INDIANA.HUB`, `MICHIGAN.HUB`, `MINN.HUB`, `ARKANSAS.HUB`, `LOUISIANA.HUB`, `TEXAS.HUB`, `MS.HUB` |
| SPP | Hubs `SPPNORTH_HUB`, `SPPSOUTH_HUB` |
| NYISO | Zones, starting with `N.Y.C.`, `LONGIL`, `CAPITL`, `WEST` |
| ISO-NE | `.H.INTERNAL_HUB` and the load zones |
| IESO | Ontario Zonal Price |
| NEM | Regions `NSW1`, `QLD1`, `VIC1`, `SA1`, `TAS1` |
| WEM | The single market price |
| GB | The single system price |

**Asset ranges.** Money ranges are in US dollars and converted to each market's currency at a fixed rate (see [Parameters](#28-parameters)).

| Template | Parameter | Range |
|---|---|---|
| Storage | Power | 1, 2, 5, 10, 20, 50 or 100 MW |
| | Duration (energy ÷ power) | 1, 2, 4 or 8 hours |
| | Round-trip efficiency | 0.80 to 0.92 |
| | Wear cost | $2 to $10 per MWh discharged |
| | Starting charge | Synthetic assets start half full. Customer batteries use their declared starting energy. |
| Producer | Plant | Solar or wind, 20 to 300 MW |
| | Battery power | 25% to 100% of the plant's capacity |
| | Battery duration | 2 or 4 hours |
| | Grid connection limit | 80% to 100% of the plant's capacity |
| | May charge from the grid | Yes or no |
| | Production credit | $0 to $30 per MWh generated |
| Consumer: data center | Size; lowest load; daily need; ramp; value of energy | 10–300 MW; 75% of size; 95% of a full day; 100% of size per hour; $1,000/MWh |
| Consumer: factory | Same | 5–100 MW; 50%; 80%; 50% per hour; $300/MWh |
| Consumer: crypto miner | Same | 5–200 MW; 0; none; 100% per hour; $30–$80/MWh |

**Why random.** If the assets never changed, miners could tune their method to one battery at one hub. New assets every round reward methods that work for any asset, which is what customers need.

### 10. The miner's answer (schedule format)

All times are UTC (ISO 8601), all power values are MW, and money is in the market's currency.

**Interval count.** One value per market interval:
- Day-ahead: 24 hourly values (23 or 25 on days when the clocks change).
- Real-time: 96 values for ERCOT (15 min), 48 for GB (30 min), 288 for the 5-minute markets.

**What each template sends:**

| Template | Keys per schedule | Meaning |
|---|---|---|
| Storage | `net_mw` | Positive = discharge, negative = charge |
| Producer | `output_share`, `battery_mw` | Share of available output to generate (0 to 1); battery net power |
| Consumer | `load_mw` | Power drawn |

**A scenario, as miners receive it:**

```json
{
  "id": "2026-12-23/day-ahead-2/ercot/03",
  "round": "2026-12-23/day-ahead-2",
  "market": "ercot",
  "location": "HB_NORTH",
  "product": "da",
  "template": "storage",
  "day": "2026-12-23",
  "start": "2026-12-23T06:00:00Z",
  "interval_minutes": 60,
  "intervals": 24,
  "currency": "USD",
  "asset": {
    "power_mw": 20,
    "energy_mwh": 40,
    "round_trip_efficiency": 0.86,
    "wear_cost_per_mwh": 4.0,
    "start_energy_mwh": 20
  },
  "source": "synthetic"
}
```

**A public bundle** holds the proposed schedules in the scenario generator's order. Arrays below are abbreviated for display. Private jobs have their own authenticated records.

```json
{
  "round": "2026-12-23/day-ahead-2",
  "hotkey": "5F…",
  "schedules": [
    { "scenario": "2026-12-23/day-ahead-2/ercot/03", "net_mw": ["-20.000", "-20.000", "-12.500", "0.000", "…"] },
    { "scenario": "2026-12-23/day-ahead-2/caiso/05", "output_share": ["1.000", "1.000", "0.000", "…"], "battery_mw": ["0.000", "-15.000", "…"] },
    { "scenario": "2026-12-23/day-ahead-2/pjm/01", "load_mw": ["80.000", "80.000", "60.000", "…"] }
  ]
}
```

**Canonical form.** The hash is taken over exact bytes, so the bundle is always written the same way:
1. UTF-8 JSON, keys sorted, no whitespace.
2. Every number as a string with exactly three decimals: `"-12.500"`, `"0.000"`.
3. Schedules in the scenario generator's order.

**Commitment.** Posted on chain before the deadline:

```text
H = SHA256( "alken/round/v1" || round || hotkey || canonical(bundle) || salt )
```

- The prefix keeps Alken's hashes from ever matching another use of SHA-256.
- The hotkey ties the hash to this miner, so nobody can copy someone else's hash and claim their bundle.
- The salt is 32 fresh random bytes, so nobody can guess a bundle and check it against the hash.

**Reveal.** Sent after the deadline:

```json
{
  "round": "2026-12-23/day-ahead-2",
  "hotkey": "5F…",
  "salt": "9c1e…(64 hex characters)",
  "bundle": { "…": "the bundle above" }
}
```

Validators pull it from `GET /v1/reveal/{round}` on the miner's endpoint, or the miner pushes it to `POST /v1/reveal` on a validator's. Every request and response is signed with the sender's hotkey (`btauth/1`).

**Feasibility and provenance.** Hash verification uses the original submitted bytes. The shared asset model derives the plan that delivery and scoring use. For storage and consumers, project each request onto feasible three-decimal MW values, take the nearest (ties toward zero) and update state from the issued value. A producer plan carries its three-decimal output shares, signed battery requests and the versioned rule limiting actions to observed generation, connection capacity and available stored energy. It remains a conditional policy until actual generation is available. The issued plan retains the frozen inputs, model version and its source reference. Malformed or absent schedules follow the missed-submission rule in section 12 and are ineligible for delivery.

### 11. Price data

**Who fetches what.**
- **Miners** fetch whatever they like to make plans: past prices, weather, gas prices, demand forecasts. The SDK includes downloaders for each market's public price history.
- **Validators** each fetch the official prices themselves, straight from each market operator, using their own free credentials. No validator depends on another's copy.
- **Public verification.** The leaderboard publishes the certified input identifiers, digests and scores. Each validator keeps licensed raw market data locally.

**Sources:**

| Market | Format | Day-ahead | Real-time | Access |
|---|---|---|---|---|
| ERCOT | Zipped CSV reports; JSON API with free registration | Hourly | 15 min | Free; US connections only |
| CAISO | API returning zipped CSV | Hourly | 5 min | Free, no key |
| PJM | Data Miner 2 JSON API | Hourly | 5 min | Free key; 6 requests a minute |
| MISO | Daily CSV files | Hourly | 5 min | Free, no key |
| SPP | CSV through a file API | Hourly | 5 min | Free; US connections only |
| NYISO | Daily CSV files | Hourly | 5 min | Free, no key |
| ISO-NE | CSV files; REST API with a free account | Hourly | 5 min | Free, no key |
| IESO | XML and CSV report files | Hourly | 5 min | Free, no key |
| NEM | Zipped CSV every 5 minutes | None | 5 min | Free, no key |
| WEM | Yearly CSV file of clearing prices | None | 5 min | Free, no key |
| GB | Elexon Insights JSON API, system prices | None | 30 min | Free, no key; open licence |

In GB the public benchmark assumes zero contracted volume. Elexon’s system price applies to the imbalance between metered and contracted energy for a customer. See [the settlement assumptions](#12-scoring) and [Elexon’s imbalance pricing guidance](https://bscdocs.elexon.co.uk/bsc-module/guidance-notes/imbalance-pricing-guidance/v-15-0/id-639b4af73bed430c2ad79335).

Because ERCOT and SPP serve their files only to US connections, validators run on US-hosted servers.

**Normalising: one adapter per market.** Every market publishes in its own format. One small adapter per market converts its files into the same price row:

| Field | Example | Rule |
|---|---|---|
| `market` | `ercot` | |
| `location` | `HB_NORTH` | |
| `product` | `da` or `rt` | Day-ahead or real-time |
| `interval_start` | `2026-12-23T06:00:00Z` | Always UTC; days when clocks change have 23 or 25 hours |
| `minutes` | `60` | The market's own interval length: 5, 15, 30 or 60 |
| `price` | `31.42` | Per MWh |
| `currency` | `USD` | The market's own: USD, CAD, AUD or GBP. Never converted, because scores are ratios |
| `fetched_at` | `2026-12-23T23:41:07Z` | When the validator fetched it |

Storage and consumer settlement use price rows. Producers also need generation rows and their historical scaling series.

**Generation data.** Producer scenarios need each plant's available output per interval. It comes from the market's published solar or wind output for a region, with negative net renewable readings set to zero before interval averaging, divided by its highest value in the last 30 days and scaled to the plant's size. ERCOT and CAISO publish this data, so producer scenarios start there.

**Settlement manifest.** Each round, market, template and scheduled checkpoint has a single final manifest. It binds the chain, subnet, round, seed block, mechanism, market, template, operating day and checkpoint to every qualifying receipt batch in the finalized reveal window, the outcome of every expected public scenario for that market and template, adapter and scoring versions, and all input revisions. Duplicate receipts for the same reveal count once. Include settlement and baseline prices, operating-day and baseline generation, and the historical generation series used to scale the producer. A producer’s baseline uses the latest prior complete market day for which both prices and generation had been published before commit.

For each input record the operator, report or query, location, product, date, revision, expected interval keys and SHA-256 digest of normalized rows. Sort by series and UTC interval start, use exact decimal strings under the named adapter version and exclude `fetched_at`. Keep original responses, source locators and digests locally, respecting operator terms and rate limits. Select the latest official publication at or before the input cutoff and break equal publication timestamps using the operator’s edition sequence. A real conflict without an official ordering stays pending for authoritative evidence.

For an overwritten feed without recoverable, dated editions, validators independently fetch the rows and sign the chain, subnet, round seed block, source, series, operating day, completeness and digest. Batch the quorum-signed snapshot headers on chain via `System.remark_with_event`. Select the latest qualifying header at or before that input’s cutoff by finalized block number, transaction index and header index. An absence of a quorum snapshot by the cutoff is an objectively unverifiable input and gives a shared void. For a versioned report, a verifiable interval gap or operator notice confirming non-publication also supports a void for that scenario. A local timeout or unavailable eligible revision calls for retry or abstention. Later corrections do not revise certified inputs.

**Finalizing one manifest.** The voters are the permitted validator hotkeys at the finalized round seed block. A quorum is strictly more than two thirds by count (two of two on a two-validator testnet). Key the result by chain, subnet, round, market, template and scheduled checkpoint. Start attempt zero at the first finalized-chain block at or after the scheduled time. Each attempt lasts one tempo in blocks, using the tempo at the seed block. Validator hotkeys sorted by public-key bytes rotate as proposer, starting with the first. In the first half of its attempt the proposer serves the full manifest and anchors its key, attempt number and digest. Only its first well-formed proposal anchor in finalized transaction order qualifies.

Each validator independently verifies the full receipt list, source revisions, digests and completeness, then signs at most one vote in that attempt, binding the key, attempt, proposal block and transaction index, and manifest digest. Any payer can anchor the certificate including signer IDs and signatures through `System.remark_with_event`. The first valid quorum certificate included within its attempt and confirmed on the finalized chain fixes the only final result. If the attempt ends without a certificate, wait for its last block to finalize, expire its partial votes and retry with the next proposer. Earlier votes cannot finalize in a later attempt. With missing evidence or quorum, the result stays `pending`, excluded from window updates. Other markets and templates can settle independently.

**Licences.** ERCOT's terms allow use and redistribution of public data. Elexon's licence allows commercial use with this attribution, which the leaderboard carries: "Contains BMRS data © Elexon Limited copyright and database right 2026."

### 12. Scoring

**Profits per public scenario.** Use the executable asset model, frozen starting state and certified settlement inputs for the miner, baseline and hindsight plans.

| Profit | Source |
|---|---|
| π | The timely valid miner plan, projected into executable actions, or its delivered conditional policy for a producer |
| b | The historical baseline policy replayed on the operating day |
| h | The highest profit feasible in hindsight at the same precision and under the same conditions |

Calculate simulated profit only for a valid plan. An idle battery plan is an ordinary valid action. A missing, late or malformed plan has no physical cashflow and takes the scoring penalty below. Record the full simulated profit separately from the capped scoring contribution.

**Execution.** Storage and consumer schedules use feasible 0.001 MW actions. Project into the valid range, round boundaries inwards, advance state from each executable action and use that same schedule in delivery and settlement. A producer instead receives an immutable conditional policy for each interval, as future renewable output is unknown at delivery. The miner, baseline and benchmark share the same precision and settlement rules.

**Storage model.** Δ is the interval length in hours, λ_t the price, P the power rating, E the usable energy, η the round-trip efficiency, δ the wear cost, and s_t the stored energy. Start at the frozen `start_energy_mwh` (half full for ordinary synthetic storage). Half of the losses apply on each side:

```text
discharge  d_t = min( max(p_t, 0),  P,  √η · s_(t−1) / Δ )
charge     c_t = min( max(−p_t, 0), P,  (E − s_(t−1)) / (√η · Δ) )
stored     s_t = s_(t−1) + √η · c_t · Δ − d_t · Δ / √η

profit     π = Σ λ_t (d_t − c_t) Δ  −  δ Σ d_t Δ  +  V(s_T − s_0)
```

Floor the charge or discharge bound to the 0.001 MW grid before advancing stored energy. One net action per interval excludes simultaneous charging and discharging.

**End-of-day energy (V).** A schedule that ends the day emptier than it started has sold energy borrowed from tomorrow. V charges for that at the day's highest price (plus losses), and credits extra energy left over at the day's lowest price. Report V separately from energy cashflow. On an entirely negative-price day, the modeled replacement energy can have a negative cost. The worked example in section 3 enforces a hard empty endpoint.

**Producer model.** The delivered policy contains an output share in 0.001 increments and a signed battery request in 0.001 MW increments for each interval. At execution, use that interval's available generation and the current battery state. In the public simulator, regional output scales to plant capacity using the maximum over the last 30 complete historical days available at commit, capped at plant capacity. Without a positive reference the scenario cannot settle. Apply grid-charging and connection limits, spill generation before reducing discharge, round the final battery action inwards, then update the battery. The production credit applies to generation retained after spill. Day-ahead producer scoring uses observed generation at 08:00 UTC on D + 2. Delivery still follows the day-ahead reveal.

**Consumer model.** Load stays within its minimum, maximum and ramp limits from the frozen starting load (`start_load_mw`, full size for synthetic consumers). For a synthetic consumer, the shortfall adjustment values make-up energy at the day's highest price. Customer plans, including the baseline and benchmark for that job, must meet any hard daily minimum. A submission below that minimum counts as missed for an opted-in public customer scenario. Simulated profit measures the value of consumption less energy cost and any shortfall adjustment.

**Settlement basis.** Use the prices for the scenario's own product. In Great Britain the real-time energy component is the net export in MWh less the contracted net export and any applicable balancing adjustments, multiplied by the half-hour's imbalance price. Add contract cashflow once at the contract price when known. Public GB comparisons use a labeled zero-contract, zero-adjustment benchmark. A private operator with a known contracted volume but no contract price can see its modeled imbalance component only. With no position, show the labeled benchmark. Realized earnings require metering and the customer's settlement and contract records. [Elexon imbalance pricing](https://www.elexon.co.uk/bsc/settlement/imbalance-pricing/)

**What the simulator leaves out at launch:** ancillary services, capacity and demand-response payments (on the roadmap); battery ageing beyond the wear cost; grid charges and taxes (they differ by customer and mostly don't depend on timing); and the market's reaction to the schedule (scenario assets are small next to the market).

**The baseline.** Solve this asset on the latest historical operating day for which all required prices and generation inputs were complete and available before commit. The certified manifest identifies those historical inputs. Day-ahead storage often uses D − 1 and real-time storage D − 2. Producers may need an earlier day. For equal optima take the lexicographically smallest numeric action vector in interval order, with producer share before battery power. Replay the plan against the current scenario in local clock time. Match repeated clock intervals in order, repeating a single source occurrence if needed. If the source skipped a target clock interval, use the next available one.

**The best schedule in hindsight.** Optimize the same model with actual prices, observed generation, executable 0.001 action grids and the scenario's terminal rules. A battery's charge and discharge are mutually exclusive. Use pinned HiGHS settings on one thread. Accept the objective only after proving optimality and replaying the feasible solution. An unresolved benchmark stays pending. The historical 11–22 ms timings covered a 24-interval continuous linear model. The repository includes a reproducible five-minute benchmark in `examples/time_realtime_benchmarks.py`. In a local run with a 90-second budget, all six 288-interval California fixture solves proved and replayed successfully. Storage took 0.6 seconds in hindsight and 0.7 seconds for the historical baseline. The solar hybrid took 1.0 and 1.4 seconds, and the factory took 0.9 and 2.8 seconds. Long battery days can use a continuous relaxation to guide an exact integer inventory search. The worked 24-hour Texas battery passed a separate exhaustive integer-inventory check.

**The scoring rule.** Rank each miner separately for a mechanism q, market m and asset template a. Use public scenarios with operating days in the 14-day window and a commit deadline after the miner's registration. A certified scenario has an opportunity g = h − b. Omit a zero gap for everyone. If g is negative, flag the benchmark and withhold the scenario until resolved. A positive gap always stays in the denominator, even when a miner did nothing.

```text
e = max(π − b, −g)    for a timely valid schedule
e = −g                for a missing, late or malformed schedule
S(i,q,m,a) = sum(e) / sum(g)
```

**Example.** If the baseline loses $100 and hindsight earns $50, g is $150. An explicitly submitted idle battery plan earns $0 and contributes +$100. A missed submission contributes −$150. Withholding cannot improve on submitting the worst-scoring plan. When all valid gains stay above the floor, $5,520 in miner profit against $5,040 baseline and $6,000 hindsight gives a window score of 0.50.

**From groups to mechanism weights.** For each miner and group, require at least ten settled positive-gap scenarios, a strictly positive sum of gaps and a gap of at least 1% of the sum of absolute hindsight profits. Omit groups failing those checks. This covers flat prices and negative profits without dividing by zero. Average qualifying template scores within each market, then weight those markets equally within the mechanism. Omit a market with no qualifying template. With no qualifying market the miner has no mechanism score and receives zero weight.

**Reproducibility.** Each scenario certificate binds the frozen inputs, accepted reveals and hash of the independently computed result. A pending proof has no certificate. All finalized certificates for a mechanism must be reconciled before submitting its weights. An unavailable local file delays that validator's verification. It cannot change the manifest. Private jobs are excluded from public scores.

### 13. Weights and rewards

Each validator turns mechanism scores into one weight vector per mechanism.

1. **Eligibility.** Require at least one timely valid submission on a settled, positive-gap public scenario on each of two distinct operating days within the rolling window, in this mechanism. A miner also needs a qualifying mechanism score. Other miners receive zero weight.
2. **Positive weights.** If any eligible miner has a positive mechanism score, square the positive scores and divide by their total. Only eligible miners in that mechanism enter the denominator.
3. **Duplicate groups.** Eligible positive-weight miners linked as near-duplicates in the same mechanism share the weight of the group's best member equally. Normalize their weights again.
4. **No eligible positive score.** Assign the mechanism's weight to the owner's UID for on-chain alpha recycling, including when no group has a qualifying gap. This branch bypasses normalization.
5. **Set the weights.** Submit both vectors with commit-reveal every tempo, including when valid scores are unchanged.

**Why squared:**

| Miner | Score | Share if not squared | Share when squared |
|---|---|---|---|
| A | 0.50 | 56% | 71% |
| B | 0.30 | 33% | 26% |
| C | 0.10 | 11% | 3% |

Squaring pays the best miners more than in proportion, while still paying the runners-up. 2 is a starting value, to be tuned on testnet.

**Consensus.** Validators compute the same scores from the same data, so their weights should match closely. Yuma consensus combines them by stake. A validator whose weights stray from the consensus has them clipped and earns smaller dividends, so careless scoring costs it money.

**Where the money comes from.**
- Bittensor creates new TAO about every 12 seconds and shares it among subnets. A subnet's share depends on how much TAO people put into it (by buying its alpha) compared with how much they take out.
- Alken's rewards are paid in Alken's own token, alpha, which can be swapped for TAO through the subnet's pool.
- Each mechanism gets 50% of the subnet's emissions at launch. Within each: 41% to miners by weight, 41% to validators and their stakers, and 18% to the owner.
- Customer fees buy Alken's alpha on chain, where anyone can check it. More demand for alpha makes miners' rewards worth more, which attracts better miners, who make better schedules, which attract more customers.

---

## Part 4: User flows

### 14. Customer flow

Ada operates a 20 MW / 40 MWh battery in North Texas.

1. **Subscribe and register.** She receives an API key and registers her equipment limits once. Pricing is a monthly fee per registered MW, set with pilot customers.
2. **Supply operating inputs for each plan.** For the operating day and mechanism she reports measured or expected starting charge. A hybrid also supplies its battery's starting charge. A consumer supplies its starting load for ramp checks. A position-specific real-time result requires applicable contracted interval volumes and prices. The API validates the inputs and freezes their revision. Missing or invalid starting state makes the job unavailable.
3. **Choose visibility.** Her job is private by default. At T the service assigns the highest-ranked available authorized planner who accepts private jobs. The planner and service can see the planning inputs. Private jobs stay out of public bundles and scores. Ada may instead explicitly opt into the public benchmark for that day and mechanism and submit the publishable inputs before its signed list freezes at T − 24 hours. Anyone may then inspect the scenario and submitted schedules.
4. **Receive a feasible plan at T + 30 minutes.** The private planner has until delivery to return a valid proposal. Public jobs select the highest-ranked eligible miner with a verified timely reveal and a well-formed schedule for that asset. Both paths use the last published 14-day ranking available before T for that mechanism, market and template, breaking equal pair scores by ascending hotkey public-key bytes. Only proposals and public inclusion proofs verifiable by delivery time enter that decision. Later proof can establish public scoring eligibility without replacing the issued plan. A customer's required daily load must be satisfied by the issued plan, including a fallback. With no valid candidate the API issues its feasible baseline, or reports why no plan is available. The service records the chosen plan and its model version.
5. **Decide whether to act.** Ada can fetch her plan at `GET /v1/assets/{id}/schedules/{day}/{mechanism}` or receive a webhook. For an ERCOT day-ahead plan this is 13:30 UTC on the preceding day. She decides whether to bid, operate or compare it.
6. **Check the simulated result.** `GET /v1/assets/{id}/results/{day}/{mechanism}` replays the exact plan she received under its recorded inputs and model version. It reports its assumptions and compares the baseline and hindsight from the same starting state. Metered operations and her actual bill may differ.

**How we go to market:**
1. **The public leaderboard:** scores per market and asset type, updated daily, which anyone can recompute.
2. **Second-opinion schedules:** owners run Alken's schedule next to their current optimizer's and compare, with no change to operations.
3. **Pilots** with battery operators in the most volatile markets: ERCOT, CAISO, GB and the NEM.
4. **Then** hybrid plants and flexible loads, starting where data centers are growing fastest: PJM, MISO and ERCOT.

### 15. Miner flow

**Setup, once:**
1. Create a coldkey and hotkey, and register the hotkey on Alken by burning TAO. That gives it a UID.
2. Install the Alken software: the `alken` SDK and the reference miner.
3. Plug in a planner: one class with one method, `plan(scenario) -> schedule`. This is the miner's own method, and its edge.
4. Run the miner on any machine that stays online. The reference miner needs 2 CPU cores and 4 GB of memory; a GPU only if the miner's own method wants one.
5. Publish a public HTTPS endpoint on chain, or use only the push path.

**Every round, automatically:**

| Step | What the miner software does |
|---|---|
| 1. Get the scenarios | Reads the seed block hash and the signed opt-in list, and derives the round's scenarios with the SDK |
| 2. Gather data | The planner fetches whatever it wants: past prices (with the SDK's downloaders), weather, gas prices, demand forecasts |
| 3. Plan | Runs the planner on every scenario |
| 4. Commit | Writes the bundle in canonical form, picks a fresh salt, and posts the hash on chain before the deadline |
| 5. Reveal | Makes the full bundle and salt available early enough for validators to verify them and anchor a quorum receipt during the 30-minute window |
| 6. Get paid | Alpha arrives at its hotkey every tempo, according to its weights |

A miner publishes commitments and reveals for public scenarios. A planner that also accepts an authorized private assignment sends its response directly to the customer service. Private job data stays outside the public round.

**How it improves:** check scores on the leaderboard, recompute them locally with the SDK's simulator and scorer, replay past days with a new method, and switch only when it does better. Copying yesterday earns zero; beating it earns.

### 16. Validator flow

**Needs:**

| Item | Requirement |
|---|---|
| Machine | A US-hosted server with 2 CPU cores, 8 GB of memory and 50 GB of disk |
| Network | A public HTTPS endpoint, to receive pushed and relayed reveals |
| Wallet | A hotkey with enough stake to be among the 64 validators |
| Data keys | Free accounts for PJM Data Miner 2 and ERCOT's public API |
| Chain | Access to a subtensor node, and an archive node for catching up |

**Every round:**
1. At the finalized seed block, derive the synthetic and opted-in public scenarios and freeze the set of validator hotkeys holding permits. A quorum is strictly more than two thirds of this set by count.
2. At commit close, read each miner’s latest qualifying on-chain commitment and record its block.
3. During the reveal window, acquire the full public reveal before signing any receipt. Check the miner, round, salt and committed hash. Retain the canonical bytes and batch index. Validators co-sign a Merkle batch covering the chain, subnet, round, miner and full reveal digest. Any payer can publish the batch header, root and quorum signatures with `System.remark_with_event`. Count a successful anchor in a finalized block with a timestamp at or after commit and strictly before reveal close. Multiple batches may be anchored. The two 13:00 rounds may share a batch if their seed block and voter set match. A tagged, quorum-signed empty batch records a working round with zero submissions.
4. Recover each eligible bundle and inclusion proof from any signer or public mirror, even after the deadline. The list comes from finalized blocks and timeliness comes from the anchor. An unavailable anchored batch leaves settlement pending until recovery. With no qualifying batch for a round, certify a receipt-service outage and void the round for every miner. A missing miner in a working round receives the missing-submission treatment. Signers hold public reveals and indices for at least 14 days plus the last settlement delay, and the leaderboard archives the evidence with the results.
5. At each template checkpoint, verify the agreed source revisions, completeness and accepted reveal list. Vote only for the selected proposal in each attempt after matching the inputs. A quorum certificate anchored inside a successful attempt fixes the final manifest. Independently calculate scores using the certified manifest and update the 14-day window. Each tempo, submit weights for the two mechanisms derived from certified results.

The full receipt encoding and Merkle proof rules are in [Commit and reveal](apps/docs/content/docs/bittensor/commitments.mdx).

### 17. Owner flow

**Setup, once per network:**
1. Register the subnet (localnet first, then testnet, then mainnet).
2. Set the subnet's settings: two mechanisms, a 50/50 split, tempo, immunity period and commit-reveal on weights (see [Bittensor integration](#23-bittensor-integration)).
3. Run a validator and the reference miner, so the network works from day one.

**Every round:**
1. Publish the signed list of assets whose operators opted into this public round. Route private assignments only to the authorized planner.
2. At the delivery cutoff, store the feasible plan, its starting inputs and its mechanism. Return the plan or the documented fallback or unavailable status.
3. Publish scores and verification evidence for the public competition. Give each customer their own result, linked to the plan they received.

**Ongoing:**
- Use customer fees to buy Alken's alpha on chain.
- Recycle any burned weight's alpha with `recycle_alpha`.
- Release software updates. Scoring values change only in a versioned release, announced before it takes effect.

---

## Part 5: Architecture

### 18. Components

```mermaid
flowchart LR
  Customer -- inputs and consent --> API[Customer API]
  API -- private job --> Planner[Assigned planner]
  Planner -- private response --> API
  API -- opt-in list --> Miner
  API -- opt-in list --> Validator
  Chain[(Bittensor chain)] -- seed --> Miner
  Chain -- seed and receipt anchors --> Validator
  Miner -- commitment --> Chain
  Miner -- public reveal --> Validator
  Operators[Market operators] -- prices and generation --> Validator
  Validator -- receipts and weights --> Chain
  Validator -- certified public inputs --> API
  Validator -- public scores --> Board[Leaderboard]
  API -- feasible plan and result --> Customer
```

| Component | Responsibility |
|---|---|
| Miner | Builds and commits schedules for public scenarios and makes the full reveal available in time for a receipt. May separately accept private assignments. |
| Validator | Verifies public reveals, certifies market data, replays public plans, computes scores and sets weights. |
| Scenario generator | Derives public scenarios from the seed block and the signed opt-in list. |
| Simulator | Converts a proposal and starting inputs into feasible actions or a conditional producer policy. Replays that exact plan to calculate modeled profit. |
| Scoring | Computes the baseline, hindsight benchmark, 14-day scores per mechanism, market and template, duplicate groups and weights. |
| Market adapters | Fetch official price and generation revisions, normalize intervals and verify their contents against the settlement manifest. |
| Chain wrapper | Reads finalized blocks, commitments and receipt anchors, and submits chain transactions. |
| Customer API | Authorizes private assignments, publishes the opt-in list, freezes inputs and delivers the identified plan and result for each mechanism. |
| Leaderboard | Publishes public scores and the evidence needed to reproduce them. |
| Bittensor chain | Records registrations, commitments, receipt anchors and weights. Yuma consensus determines emissions. |

**Sources of truth**

| Record | Authoritative evidence |
|---|---|
| Public scenarios | Finalized seed block, signed opt-in list and frozen scenario inputs |
| Timely public submission | Original commitment, matching reveal and inclusion proof against a quorum receipt anchored inside the reveal window |
| Settlement inputs | Certified manifest naming the scenarios, source revisions, content digests and availability decisions for that checkpoint |
| Public score | Replay with the pinned rules, receipts, manifests and feasible actions or producer policy |
| Customer delivery | Immutable plan ID, mechanism, operating day and starting-input revision stored by the API |
| Weights, stake and emissions | Finalized Bittensor chain state |

### 19. Information flow

```mermaid
sequenceDiagram
  participant U as Customer
  participant A as Customer API
  participant M as Miner or planner
  participant V as Validators
  participant C as Chain
  U->>A: Asset, starting inputs and visibility
  opt Private assignment
    A->>M: Authorized private job
    M->>A: Private proposal
  end
  A->>M: Public opt-in list
  C->>M: Public scenario seed
  M->>C: Public commitment
  M->>V: Public reveal
  V->>C: Quorum receipt
  V->>A: Verified public candidates
  A->>U: Feasible plan before market deadline
  V->>V: Certify official data and replay public plans
  V->>C: Mechanism weights
  A->>U: Simulated result for the delivered plan
```

The public competition and private service follow the same market deadlines. Only the public competition sets miner weights.

| When | Public competition | Private customer job |
|---|---|---|
| Round opens | Everyone derives synthetic scenarios and reads the signed list and inputs for expressly opted-in assets. | The operator supplies the dated operating inputs through the authenticated API. |
| Commit deadline | Miners have committed their public bundles on chain. | The service freezes the job’s starting inputs and selects an authorized planner from the ranking for this mechanism, market and template. |
| Reveal and delivery | Validators verify full reveals and sign receipt batches. For an opted-in customer the API selects a qualifying, verifiable proposal or uses the delivery fallback. | The assigned planner responds privately. The service applies the asset limits, freezes the identified plan and delivers it or the fallback by the cutoff. |
| Settlement checkpoint | Validators certify the source revisions and applicable scenarios, replay them and update public rankings and weights. | The service uses the same settlement rules to replay the delivered plan from the frozen state. The authorized customer receives the result with its modeling assumptions. |

The customer API keeps private results in the customer record. Public rankings come from validator replay of public inputs.

### 20. Folder structure

The Python SDK and three services run in a uv workspace. The documentation site runs in the pnpm workspace. The [repository guide](README.md) lists the installed commands and source directories. The tree below describes the design, including planned deployment tooling and proposed module names.

```text
alken/
├── apps/                               Programs people run
│   ├── docs/                           Docs website (Next.js, Fumadocs), exported as static files
│   ├── miner/                          Reference miner, run as `alken-miner`
│   │   ├── pyproject.toml
│   │   ├── src/miner/
│   │   │   ├── main.py                 Command line: wallet, hotkey, network, planner, clock
│   │   │   ├── loop.py                 Each round: scenarios → plan → commit → reveal
│   │   │   ├── server.py               HTTPS endpoint validators pull reveals from
│   │   │   ├── push.py                 Pushes reveals to validators
│   │   │   └── planners/
│   │   │       ├── reference.py        Copies yesterday's best plan (the baseline)
│   │   │       ├── forecast.py         A simple forecast-then-optimise planner
│   │   │       ├── copier.py           Test miner: reuses other miners' revealed plans
│   │   │       └── late.py             Test miner: reveals after the window
│   │   └── tests/test.py
│   ├── validator/                      Validator, run as `alken-validator`
│   │   ├── pyproject.toml
│   │   ├── src/validator/
│   │   │   ├── main.py                 Command line: wallet, hotkey, network, clock
│   │   │   ├── loop.py                 Public receipts → certified inputs → scores → weights
│   │   │   ├── server.py               Receives pushed and relayed reveals
│   │   │   ├── collect.py              Pulls reveals from miners and checks them against hashes
│   │   │   ├── relay.py                Shares valid reveals with other validators
│   │   │   └── store.py                SQLite: commitments, receipt proofs, manifests, reveals and scores
│   │   └── tests/test.py
│   └── api/                            Owner service, run as `alken-api`
│       ├── pyproject.toml
│       ├── src/api/
│       │   ├── main.py
│       │   ├── routes/
│       │   │   ├── assets.py           Register, read and remove assets
│       │   │   ├── schedules.py        Delivered schedules
│       │   │   ├── results.py          Modeled result linked to its delivered plan
│       │   │   ├── webhooks.py         Tell customers when a schedule is ready
│       │   │   ├── customers.py        Public opt-in list for the round
│       │   │   └── leaderboard.py      Public scores
│       │   ├── delivery.py             Selects, projects and stores the delivered plan by asset, day and mechanism
│       │   └── store.py                SQLite: authorizations, frozen inputs, private jobs, plans and results
│       └── tests/test.py
├── packages/                           Libraries
│   ├── alken/                          The SDK, shared by the miner, validator and API
│   │   ├── pyproject.toml
│   │   ├── src/alken/
│   │   │   ├── protocol/               Data shapes and the wire format
│   │   │   │   ├── scenario.py         Scenario, and the Storage, Producer and Consumer assets
│   │   │   │   ├── schedule.py         Schedule, Bundle, Reveal
│   │   │   │   ├── price.py            PriceRow
│   │   │   │   ├── canonical.py        Canonical JSON
│   │   │   │   ├── commit.py           The commitment hash
│   │   │   │   └── planner.py          The Planner interface miners implement
│   │   │   ├── rounds/
│   │   │   │   ├── table.py            The four rounds: markets, commit, reveal and scoring times
│   │   │   │   ├── calendar.py         Each market's time zone and its 23-, 24- or 25-hour days
│   │   │   │   └── clock.py            The real clock, and a replay clock for past days
│   │   │   ├── scenarios/
│   │   │   │   ├── seed.py             The seed block and the u_j random numbers
│   │   │   │   ├── ranges.py           Asset ranges and locations
│   │   │   │   ├── derive.py           Public scenarios from the seed and the opt-in list
│   │   │   │   └── customers.py        Verifies the signed public opt-in list
│   │   │   ├── markets/
│   │   │   │   ├── base.py             The Adapter interface every market implements
│   │   │   │   ├── ercot.py  caiso.py  pjm.py  miso.py  spp.py  nyiso.py
│   │   │   │   ├── isone.py  ieso.py  nem.py  wem.py  gb.py
│   │   │   │   ├── generation.py       Solar and wind output for producer scenarios
│   │   │   │   └── cache.py            Local price cache in ~/.alken
│   │   │   ├── simulator/
│   │   │   │   ├── storage.py  producer.py  consumer.py
│   │   │   │   └── run.py              Project the plan, then settle it against certified inputs
│   │   │   ├── scoring/
│   │   │   │   ├── benchmark.py        Best plan in hindsight, with HiGHS
│   │   │   │   ├── baseline.py         Replays the most recent complete day's best plan
│   │   │   │   ├── score.py            Market/template scores within each mechanism
│   │   │   │   ├── window.py           The 14-day window and eligibility
│   │   │   │   ├── duplicates.py       Near-duplicate links and groups
│   │   │   │   └── weights.py          Squared weights, group sharing, burn
│   │   │   ├── chain/                  The only code that imports bittensor
│   │   │   │   ├── client.py           Connect, metagraph, block hashes and timestamps
│   │   │   │   ├── commitments.py      Post and read commitments
│   │   │   │   ├── weights.py          Set weights per mechanism, with commit-reveal
│   │   │   │   ├── serve.py            Publish an endpoint on chain
│   │   │   │   └── auth.py             Sign and verify HTTP requests with hotkeys
│   │   │   └── config.py               Settings from flags and environment variables
│   │   └── tests/                      One folder per module, each with a test.py
│   └── testkit/                        Fake chain, sample prices and scenarios for tests
│       ├── pyproject.toml
│       ├── src/testkit/
│       └── tests/test.py
├── tests/                              End-to-end: a full round on a local chain
├── deploy/
│   ├── localnet/                       Starts a local subtensor chain with Docker
│   ├── subnet/                         Owner scripts: create the subnet, set its settings, register hotkeys
│   └── docker/                         Images and compose files for the validator and the API
├── .github/workflows/verify.yaml       CI: lint, type check, tests, docs build
├── pyproject.toml                      uv workspace, plus ruff, mypy and pytest settings
├── uv.lock
├── .python-version                     3.13
├── Makefile                            sync, format, lint, type, test, verify, localnet
├── package.json                        Root scripts for the docs website
├── pnpm-workspace.yaml
├── pnpm-lock.yaml
├── firebase.json                       Hosting for the docs website
├── .firebaserc
├── .env.example                        Wallet names, network and endpoints; no secrets
├── .gitignore
├── alken.md                            This file
├── README.md
└── LICENSE                             MIT
```

**Where each component lives:**

| Component | Folder |
|---|---|
| Miner | `apps/miner` |
| Validator | `apps/validator` |
| Customer API and leaderboard | `apps/api` |
| Scenario generator | `packages/alken/src/alken/scenarios` and `rounds` |
| Simulator | `packages/alken/src/alken/simulator` |
| Scoring, baseline and benchmark | `packages/alken/src/alken/scoring` |
| Price adapters | `packages/alken/src/alken/markets` |
| Wire format and hashes | `packages/alken/src/alken/protocol` |
| Bittensor calls | `packages/alken/src/alken/chain` |
| Docs website | `apps/docs` |

**Dependency direction.** Apps depend on the SDK, never the other way round. Inside the SDK, `protocol` depends on nothing, and `chain` is the only module that imports bittensor:

```text
protocol  ←  rounds  ←  scenarios  ←  markets  ←  simulator  ←  scoring
                                                                ↑
apps/miner, apps/validator, apps/api  →  the SDK modules above, plus chain
```

### 21. SDK shape

The examples in this section describe the intended extension interfaces. The implemented public entry points include `alken.simulator.project`, `alken.simulator.settle`, `alken.scoring.best`, `alken.scoring.baseline` and `alken.evaluation.Journal`.


The `alken` package is what miners and validators import. This is the planned interface for the build.

| Module | Main contents |
|---|---|
| `alken.protocol` | `Scenario`, `Storage`, `Producer`, `Consumer`, `Schedule`, `Bundle`, `Reveal`, `Receipt`, `SettlementManifest`, `PriceRow`, `Settlement`; `canonical()`, `commit_hash()`; the `Planner` interface |
| `alken.rounds` | The four rounds and their times; `rounds.get(round_id)`, `rounds.on(day)`; market calendars; real and replay clocks |
| `alken.scenarios` | `derive(round, seed, public_assets)` returns the ordered public scenarios |
| `alken.markets` | `markets.get("ercot")` returns an adapter with `fetch(location, product, day)` and `history(location, product, days)`, and `load_verified_inputs(round, scenario)` to load and verify the certified revisions required for replay |
| `alken.simulator` | `project(scenario, proposal, starting_inputs)` creates the feasible plan or conditional producer policy. `settle(plan, inputs)` replays that plan and returns modeled profit and interval actions |
| `alken.scoring` | `baseline(...)`, `best(...)`, `evaluate(scenario, plan, settlement_inputs)`, window scores, duplicate groups and weights |
| `alken.chain` | `Client(network, wallet, hotkey)` with block hashes, metagraph, commitments, endpoint publishing, weights and request signing |

**A miner's planner.** One class with one method:

```python
from alken import markets
from alken.protocol import Scenario, Schedule


class MyPlanner:
    def plan(self, scenario: Scenario) -> Schedule:
        history = markets.get(scenario.market).history(
            scenario.location, scenario.product, days=30
        )
        net_mw = my_model(scenario.asset, history)   # the miner's own method
        return Schedule.storage(scenario, net_mw=net_mw)
```

Run it with the reference miner, which handles everything else: deriving the scenarios, building the bundle, the hash, the commitment, the endpoint and the push.

```bash
uv run alken-miner --wallet alken --hotkey miner1 --network test --planner mypackage.planner:MyPlanner
```

The continuous miner defaults to the reference planner. `--planner module:function` loads trusted operator code. The offline competition exercises five miner roles.

**Checking a plan locally, exactly as validators will score it:**

```python
from alken import markets, rounds, scenarios, scoring, simulator

round_ = rounds.get("2026-12-09/day-ahead-2")
items = scenarios.derive(round_, seed=round_.seed_hash(), public_assets=round_.public_assets())

asset = items[0]
plan = simulator.project(asset, MyPlanner().plan(asset), asset.starting_inputs)
inputs = markets.get(asset.market).load_verified_inputs(round_, asset)
report = scoring.evaluate(asset, plan, inputs)
print(report.miner, report.baseline, report.best, report.score)
```

**Rules every SDK function follows:**
- Data shapes are immutable and reject unknown fields.
- All times are UTC. Market time is used only to define a market's day.
- Money is in the market's own currency, never converted.
- The same inputs always give the same outputs: no hidden randomness, no network calls inside the simulator or scorer.

### 22. Code decisions and stack

| Area | Decision | Why |
|---|---|---|
| Language | Python 3.13 | Bittensor's SDK is Python. Our docs and environment use 3.13 |
| Workspace | A uv workspace (root `pyproject.toml` and `uv.lock`); each package in `src/<name>` with its own `pyproject.toml` | One lockfile and fast installs; the same setup as kinu |
| Layout | `apps/` for programs, `packages/` for libraries | Three Python programs plus the docs site share one repo |
| Shared code | One SDK package, `alken`, used by the miner, validator and API | Everyone runs identical scenario, simulator and scoring code, with one version number to match |
| Data models | pydantic v2, frozen, unknown fields rejected (kinu's pattern) | A strict wire format; bad input fails at the edge |
| Wire numbers | Strings with exactly three decimals, held as `Decimal` in schedules | Canonical bytes round-trip exactly, so hashes always match |
| Hashing | SHA-256 with a versioned prefix such as `alken/round/v1` | The same in every language; a format change gets a new prefix |
| Bittensor | `bittensor==11.3.8`, pinned, used only in `alken.chain` | SDK changes touch one folder |
| HTTP | Python HTTP servers, WSGI customer API and signed Bittensor peer requests | Peers authenticate the sender and bind replies to requests |
| Request signing | Every request and response signed with the sender's hotkey (`btauth/1`) | Proves who sent a reveal or a relay |
| Storage | SQLite for each validator and for the API | No database server to run; easy to back up and inspect |
| Solver | HiGHS through `highspy`, one thread, fixed options | An optimality check and deterministic tie-breaking make the reference results reproducible |
| Settings | Command-line flags and environment variables, read with pydantic-settings; `.env.example` lists them | One pattern for every program; secrets never in the repo |
| Price cache | `~/.alken/`, outside the repo | The repo never holds market data, which the licences forbid republishing |
| Time | UTC everywhere inside the code | Clock changes happen on different dates in different countries |
| Clock | A real clock, or a replay clock that runs a past day's rounds at speed | A full round can be tested and demonstrated in minutes |
| Lint and types | ruff (line length 100, kinu's rule set) and strict mypy | The same standard as kinu |
| Tests | pytest, one `test.py` per folder, shared fixtures in `testkit`, end-to-end tests on a local chain | The same pattern as kinu |
| Commands | A Makefile at the root | The same commands locally and in CI |
| Docs website | Next.js and Fumadocs, exported as static files, on Firebase Hosting, with pnpm | Already built and live |
| Licence | MIT | Miners and validators run our code; the usual choice for subnets |
| Versions | One version number for the SDK; scoring changes only in announced, versioned releases | Validators must agree on the rules |

### 23. Bittensor integration

**Networks:**

| Stage | Network | When |
|---|---|---|
| Prototype | Local chain (`subtensor` localnet) | To 21 December 2026 |
| Testnet | Bittensor testnet | From 22 December 2026 |
| Mainnet | Finney, Bittensor's main network | 2027, after the testnet campaign |

**Two mechanisms.** Each mechanism has its own weights and its own share of emissions, so day-ahead skill and real-time skill are paid separately.

| Mechanism | ID | Rounds | Markets | Interval |
|---|---|---|---|---|
| Day-ahead | 0 | Day-ahead 1 and 2 | IESO, CAISO and MISO | Hourly |
| Real-time | 1 | Real-time 1 and 2 | All six | 5 or 30 minutes |

Why two: they need different skills (forecasting tomorrow versus chasing five-minute swings); GB and Australia can only join real-time; a miner great at one isn't diluted by the other; and the owner can shift the split if customers value one more.

**Subnet settings:**

| Setting | Value | Why | Owner call |
|---|---|---|---|
| Mechanisms | 2 | Day-ahead and real-time | `sudo_set_mechanism_count` |
| Emission split | 50% / 50% | Equal until customer demand says otherwise | `sudo_set_mechanism_emission_split` |
| Tempo | 360 blocks (~72 min) | Submit weights derived from certified settlement inputs | `sudo_set_tempo` |
| Immunity period | 28,800 blocks (~4 days) | Allows time for valid participation on two operating days in a mechanism | `sudo_set_immunity_period` |
| Commit-reveal on weights | On | Stops validators copying each other's weights | `sudo_set_commit_reveal_weights_enabled` |
| Commit-reveal interval | 1 tempo | Weights open one tempo after they're set | `sudo_set_commit_reveal_weights_interval` |
| Registration | Burned TAO | Each hotkey costs something, which makes clones expensive | Network default |
| Weights rate limit | Network default | It's a root setting | Root only |

**What Alken uses on chain:**

| Operation | Who | When |
|---|---|---|
| Register a hotkey (burned registration) | Miners, validators | Once |
| Read block hashes and timestamps | Everyone | Every round (seed and deadlines) |
| Sync the metagraph (UIDs, hotkeys, stake, validator permits, endpoints) | Everyone | Continuously |
| `set_commitment` (Commitments pallet) | Miners | Before each of the three daily deadlines |
| Read commitments | Validators | At each deadline and during archive catch-up |
| Anchor a quorum-signed public receipt batch via `System.remark_with_event` | Any funded submitter | During the 30-minute reveal window, before the finalized inclusion cutoff |
| Anchor a quorum-signed snapshot of a mutable market feed | Any funded submitter | By that input’s cutoff so later readers can verify which revision was eligible |
| Anchor the settlement proposal and its quorum certificate | The designated proposer, then any certificate submitter | During the applicable attempt for the round, market, template and checkpoint |
| `serve_axon` to publish an HTTPS endpoint | Miners, validators | Once, and when the address changes |
| Set weights per mechanism, with commit-reveal | Validators | Every tempo |
| `recycle_alpha` | Owner | When weight was burned |
| Buy alpha with customer fees | Owner | Ongoing |
| The settings calls above | Owner | Once per network, then rarely |

A miner submits three schedule commitments a day, carrying four 32-byte hashes across the three deadlines. Validator receipt anchors are separate transactions. The local-chain integration must measure their encoded size, fees and inclusion latency under round load.

**How nodes talk.** Over HTTPS, with every request and response signed by the sender's hotkey:

| Endpoint | On | Used for |
|---|---|---|
| `GET /v1/reveal/{round}` | Miner | Validators pull a miner's reveal |
| `POST /v1/reveal` | Validator | Miners push reveals; validators relay them to each other |

**Roles on chain:**

| Role | Who | Does |
|---|---|---|
| Miner | Anyone who registers a hotkey | Commits and reveals schedules each round |
| Validator | Hotkeys holding validator permits at the round’s seed block | Certify reveals and inputs, replay scores and set weights for both mechanisms |
| Owner | The Alken team | Sets the settings, publishes the signed list of opted-in public assets, runs the customer API and leaderboard, buys alpha with customer fees |

### 24. Customer API

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/assets` | Register equipment limits and supported location |
| GET | `/v1/assets/{id}` | Read the asset and its status |
| DELETE | `/v1/assets/{id}` | Stop future scheduling |
| PUT | `/v1/assets/{id}/inputs/{day}/{mechanism}` | Supply or replace operating inputs and visibility before the applicable cutoff |
| GET | `/v1/assets/{id}/schedules/{day}/{mechanism}` | Read the issued plan or its status |
| GET | `/v1/assets/{id}/results/{day}/{mechanism}` | Read settlement status and simulated results for that plan ID |
| POST | `/v1/webhooks` | Subscribe to notifications carrying asset, day, mechanism and plan ID |
| GET | `/v1/customers/{round}` | Read the owner's signed public opt-in list |
| GET | `/v1/leaderboard` | Read public scores by mechanism, market and template |

Each supported market has one round per mechanism per operating day. The path takes `day-ahead` or `real-time`. The round and the immutable `plan_id` identify the delivery. The customer's API key protects their asset, operating inputs, private plans and results. The owner-signed opt-in scenario list, public bundles and public scores are openly readable.

**Example delivery.** The excerpt shows the first three hourly intervals. Full responses include one value per interval. A 40 MWh battery starting at 20 MWh with 86% round-trip efficiency can accept 1.56655 MWh of grid energy in the second hour after charging 20 MWh in the first. The shared projection issues 1.566 MW in that hour, rounding inside the feasible limit.

```json
{
  "asset": "ast_7h2k",
  "day": "2026-12-23",
  "mechanism": "day-ahead",
  "round": "2026-12-23/day-ahead-2",
  "plan_id": "plan_834",
  "input_revision": "inputs_42",
  "template": "storage",
  "interval_minutes": 60,
  "net_mw": ["-20.000", "-1.566", "0.000"],
  "source": "miner"
}
```

Storage returns signed `net_mw`, consumers return `load_mw`, and producers receive both `output_share` and `battery_mw` as a conditional policy with the asset model's version. The immutable delivery record binds the plan to the operating inputs, versioned projection rule and source (public commitment and scenario, private proposal reference or baseline revision). Settlement replays these actions or that exact policy. Results explicitly label simulated earnings, including any zero-contract GB benchmark assumption. Customer-specific GB cashflow requires the operator's contract volumes and prices. See section 14 for assignment, opt-in and fallback.

**Payment.** A monthly fee per registered MW, set with pilot customers. The owner uses the fees to buy Alken's alpha on chain.

### 25. Development workflow

Install uv and run `uv sync --locked` from the repository root. Install the documentation dependencies with `pnpm install --frozen-lockfile`. The local-chain exercise also uses Docker.

| Command | Operation |
| --- | --- |
| `uv run alken replay --state .alken/rehearsal` | Run a repeatable two-validator exercise with synthetic prices and separate SQLite stores. |
| `uv run alken-validator --help` | Inspect the commands for live receipts, market snapshots, certificates, settlement and weights. |
| `uv run alken-api --help` | Run the customer service and its operator commands. |
| `make test` | Run public protocol, simulator, market and customer integration tests. |
| `make verify` | Run Python checks and tests, check documentation types and export the static site. |
| `pnpm dev` | Run the documentation site locally. |

The [local-chain exercise](deploy/localnet/) uses a disposable development subnet. The [customer service guide](apps/api/README.md) covers registration, private delivery, optional public enrollment and verified results. Checks cover signed receipts, independent replay, feasible operating plans, separate products, missed and idle schedules, daylight-saving changes, market revisions, delayed producer inputs, private authorization, restart recovery and GB contracted settlement.

**Planned CI.** Every push and pull request will run `make verify`.

**Wallet safety.** Wallets live in `~/.bittensor/wallets/`, outside the repo. Key files, mnemonics and `.env` files are never committed; `.gitignore` blocks them.

---

## Part 6: Safety and fairness

### 26. Threats and defences

Alken pays for skill. Every attack below is a way to get paid without it.

**Miners:**

| Attack | How it would work | Defence |
|---|---|---|
| Copying | Wait for a strong miner's schedules and submit them too | Commit and reveal: hashes are on chain before anyone reveals |
| Replaying another's hash | Post a strong miner's hash, then reveal its schedules once they're public | The hash includes the miner's own hotkey, so a copied hash never matches |
| Selective reveal | Commit, wait for prices, reveal only if the schedule did well | The reveal window closes before any price for the round, or a linked market, is published. A missing reveal contributes a negative score when the hindsight gap is positive |
| Skipping hard rounds | Take part only on days that look easy | Every round after registration counts. A skipped round receives the missing-submission penalty on each scored scenario |
| Clones | Run one strategy on many hotkeys to multiply its weight | Near-duplicate miners share one miner's weight; each hotkey costs a registration |
| Tuning to one asset | Overfit to a fixed battery at a fixed hub | New random assets every round, drawn from a block hash |
| Gaming the baseline | Submit the baseline itself, or something close | Scores 0, so earns nothing |
| Winning on noise | A lucky day in one small market | The 14-day money-weighted window, qualifying markets weighted equally, pair scores clipped to −1 to 1 |
| Breaking the simulator | Charge and discharge at once, or exceed limits | One net value per interval; values clipped to what the asset can do; the benchmark uses the same rules |
| Treating customer assets differently | Spot real customers and give them worse schedules | Public customer scenarios are visibly labeled and require opt-in. Private jobs are delivered separately and earn no public weight |

**Near-duplicates.** Two miners are near-duplicates in a round if their schedules differ by less than 1% on average, measured against each asset's size:

```text
d(i,j) = average over scenarios k of:  Σ_t |x_i,k,t − x_j,k,t| Δ  ÷  ( 2 · C_k · Σ_t Δ )
```

For storage, x is executed net battery power and C_k is battery power. For consumers, x is executed load and C_k is maximum load. For a producer, calculate two mean absolute differences over the intervals: executed battery MW divided by twice the battery power rating, and retained generation MW divided by plant capacity. Use the larger difference for that asset. Output-share or battery requests that produce the same physical actions have zero distance. If two miners are near-duplicates in more than half of the window's rounds that both took part in, they're linked. Linked miners form groups, and each group shares its best member's weight equally. One strategy on ten hotkeys earns what it would on one. The 1% threshold and the "more than half" rule are tuned on testnet so that honest miners using similar methods are rarely linked.

**Validators:**

| Attack | Defence |
|---|---|
| Copying other validators' weights | Commit-reveal on weights: they stay hidden until the chain opens them |
| Lazy or wrong scoring | Scores are reproducible from public inputs. Yuma consensus clips weights that stray from consensus, and the validator's dividends fall |
| Ignoring a miner's reveal | A quorum verifies and retains each batch, and a chain-anchored receipt establishes timeliness. Any signer can supply the bundle and inclusion proof later |
| Using different prices | A quorum certifies the operator revisions, content digests and completeness decision. Validators who cannot reproduce the inputs abstain |

**Outsiders and the owner:**

| Risk | Defence |
|---|---|
| Steering the scenario seed | The seed is the hash of a block 24 hours before the deadline. Producing a block with a chosen hash isn't practical |
| Attacking a miner's endpoint during the reveal | A miner can push its reveal to several validators, and validators relay what they receive |
| A market's data feed goes down | Affected results stay pending until validators can certify the inputs or a common source gap. A certified gap voids only the affected scenarios |
| The owner adding fake customer assets | The public list is signed before the round, contains only opt-in assets, and is auditable. Private jobs are excluded from public scores |
| No miner beats the baseline | That weight goes to the owner's UID, and the owner recycles the alpha on chain, where anyone can check it |

---

## Part 7: Plan

### 27. Roadmap

Dates are 2026 to 2027. Hackathon deadlines are at 08:59 UTC.

| When | Milestone | What it includes |
|---|---|---|
| Done | Design and evidence | Subnet design (rounds, three templates, scoring, commit and reveal, weights); coverage study of eleven markets; a scoring test on two weeks of California prices (reported baseline at 84% of hindsight and 11 to 22 ms per 24-hour linear solve); the docs website |
| To 21 December 2026 | Localnet prototype | Price adapters for all eleven markets; the simulator for all three templates; benchmark, baseline and scorer; the reference miner and the full validator loop on a local chain; test miners that copy, clone and withhold reveals |
| 22 December 2026 | Checkpoint 2: working prototype | A full round, from scenarios to weights, on a local chain |
| 22 December 2026 to 11 January 2027 | Testnet | Register the subnet with two mechanisms and its settings; validators on separate hosts; four rounds a day; the public leaderboard and a customer API preview |
| 12 January 2027 | Final submission | Testnet NetUID, the repository with docs, a demo video and the pitch |
| First quarter of 2027 | Acceptance and pilots | The 14-day acceptance campaign; customer API beta; pilots with battery operators in ERCOT, CAISO, GB and the NEM; written confirmation of data terms from AEMO and CAISO; tuning the weight exponent, duplicate threshold and scenario ranges |
| First half of 2027 | Mainnet and Phase 2 | Mainnet registration; Japan and Alberta; the producer template in every launch market; two-settlement scoring for producers; intraday real-time rounds |
| Phase 3 | More markets and revenue | Licence-gated markets (mainland Europe day-ahead, India, Chile, the Philippines, Singapore, South Korea, Mexico, Brazil); ancillary services, capacity and demand-response payments; African markets once they publish hourly prices |

**Build order for Checkpoint 2.** Each step depends on the ones before it:
1. `alken.protocol` and `alken.rounds`: the data shapes, canonical form, hashes and round table.
2. `alken.markets`: the eleven adapters and the price cache.
3. `alken.simulator`: storage, producer and consumer.
4. `alken.scoring`: benchmark, baseline, scores, window, duplicates and weights.
5. `alken.scenarios` and `alken.chain`.
6. `apps/miner` and `apps/validator`, then a full round on a local chain.
7. `apps/api`: the opt-in public list, private assignments, feasible plan delivery and public rankings.

**Test miners.** Our own hotkeys, each proving one part of the design:

| Hotkey | Planner | Proves | Expected result |
|---|---|---|---|
| `miner1` | `reference` | The full loop works end to end | Scores 0, earns nothing |
| `miner2` | `forecast` | Skill earns | Scores above 0, earns weight |
| `miner3` | `copier` | Copying doesn't pay | Scores about 0 |
| `miner4` | `forecast`, same as `miner2` | Clones share one payout | Linked with `miner2`; the two share one weight |
| `miner5` | `late` | Late reveals are rejected | A missed submission loses the available gap on each positive-gap scenario and cannot establish eligibility |
| `validator1`, `validator2` | — | Validators agree independently | Matching scores and weights |

**Testnet acceptance criteria.** Alken is ready for mainnet when all of these hold on testnet:

| Criterion | Target |
|---|---|
| Uptime | 14 consecutive days with all four rounds held every day |
| Coverage | At least 95% of scenarios scored |
| Independence | At least 2 validators on separate hosts produce matching scores from the certified inputs |
| Delivery | Replaying each delivered plan ID from its frozen starting inputs reproduces the reported modeled result. Private jobs stay outside public records. |
| Defences | Copying, cloning and withheld reveals earn nothing beyond what the rules allow |
| Reproducibility | An outsider recomputes the published scores from public data |
| Speed | Each due settlement cohort reaches a certified decision and updates weights within one tempo of its scheduled checkpoint. Report pending cohorts and delays. |

**Risks we're watching:**

| Risk | Plan |
|---|---|
| A market changes its files or terms | One adapter per market; the other ten carry on |
| ERCOT and SPP refuse non-US connections | Keep these feeds outside the active schedule |
| Few miners at first | The reference miner and the open simulator make the first steps easy |
| Customers are slow to trust schedules | Public scores, and second-opinion use with no change to operations |

---

## Part 8: Reference

### 28. Parameters

Starting values are set for testnet and tuned before mainnet. Subnet settings change on chain. Scoring values change only in a versioned release, announced before it takes effect.

| Group | Parameter | Starting value | Set by |
|---|---|---|---|
| Rounds | Rounds a day | 4 | Validator code |
| | Commit times | 08:00, 13:00, 13:00, 22:00 UTC | Validator code |
| | Reveal window | 30 minutes | Validator code |
| | Scenario seed | First block at or after commit time − 24 h | Validator code |
| | Synthetic scenarios per market per round | 6, with producer slots reassigned where generation is unsupported | Validator code |
| | Receipt and settlement quorum | Strictly more than two thirds of the validator hotkeys at the finalized seed block | Validator code |
| Scoring | Window | 14 days | Validator code |
| | Score contribution on a miss | Minus the full positive gap. Valid contributions have the same lower bound. | Validator code |
| | Minimum scenarios per group | 10 settled positive-gap scenarios in the mechanism, market and template | Validator code |
| | Minimum gap per pair | Positive gap and at least 1% of the sum of absolute hindsight profits | Validator code |
| | Eligibility | A timely valid scored submission on each of two distinct operating days within the mechanism’s window | Validator code |
| | Weight exponent | 2 | Validator code |
| | Duplicate threshold | Average difference under 1%, in over half of the shared rounds | Validator code |
| | Benchmark solver | HiGHS, one thread, proven optimal | Validator code |
| | Score rounding | 6 decimal places | Validator code |
| Currency | CAD per US dollar | 1.35 (reviewed each quarter) | Validator code |
| | AUD per US dollar | 1.50 | Validator code |
| | GBP per US dollar | 0.75 | Validator code |
| Subnet | Mechanisms | 2 | Owner, on chain |
| | Emission split | 50% / 50% | Owner, on chain |
| | Tempo | 360 blocks | Owner, on chain |
| | Immunity period | 28,800 blocks | Owner, on chain |
| | Commit-reveal on weights | On, interval 1 tempo | Owner, on chain |
| | Weights rate limit | Network default | Root only |

The currency rates only convert the asset ranges (such as wear cost) into each market's currency. Prices and profits are never converted.

### 29. Glossary

| Term | Meaning |
|---|---|
| Alpha | A subnet's own token. Alken pays its rewards in Alken alpha, which can be swapped for TAO |
| Archive node | A chain node that keeps all past blocks, used to catch up on missed commitments |
| Baseline | The no-skill plan: replay the best plan of the most recent complete day. Matching it scores 0 |
| Benchmark (best in hindsight) | The highest profit any schedule could have earned, solved with the real prices. Matching it scores 1 |
| Block hash | A block's unique fingerprint. Unknowable in advance, so it's used as the random seed |
| Bundle | All of a miner's schedules for one round |
| Canonical form | The one exact way to write a bundle as bytes, so its hash is always the same |
| Coldkey | The wallet key that holds funds. Kept offline by its owner |
| Commit-reveal | Post a hash first, show the data later. Used for schedules (by miners) and weights (by validators) |
| Commitment | The 32-byte hash a miner posts on chain before a deadline |
| Day-ahead market | An auction the day before delivery, with one price per hour |
| Emissions | New TAO and alpha that Bittensor pays out to subnets and their participants |
| Hotkey | The working key a miner or validator signs with. Each registered hotkey gets a UID |
| Immunity period | The time a new hotkey can't be pruned from the subnet |
| Interval | One step of a schedule: 5, 15, 30 or 60 minutes, depending on the market |
| Localnet | A Bittensor chain running on our own machine, for development |
| Mainnet (Finney) | Bittensor's main network, with real TAO |
| Mechanism | A separate competition inside a subnet with its own weights and emission share. Alken has two: day-ahead (0) and real-time (1) |
| Metagraph | The subnet's current state: UIDs, hotkeys, stake, weights and endpoints |
| MW, MWh | Power (a rate) and energy (an amount). Prices are per MWh |
| Near-duplicate | Two miners whose schedules differ by less than 1% on average |
| Missed submission | A missing, late or malformed public answer. It loses the available gap on positive-gap scenarios |
| Operating day (D) | The day a schedule is for, in the market's own time |
| Owner | The team that created the subnet and sets its settings |
| Price row | The single format every market's prices are converted into |
| Real-time market | Prices set during the day itself, every 5 or 30 minutes |
| Reveal | A miner's bundle and salt, sent after the deadline |
| Round | One batch of scenarios with one deadline. Four a day |
| Round-trip efficiency | The share of energy that comes back out of a battery after charging and discharging |
| Salt | 32 random bytes added to the hash, so nobody can guess a bundle from it |
| Scenario | One question: one asset, one market, one location, one day, in one round |
| Schedule | A miner’s interval proposals for an asset, projected into a feasible plan or a producer policy |
| SDK | The `alken` Python package that miners and validators share |
| Seed | The block hash a round's random scenarios are drawn from |
| Subnet | One competition on Bittensor, with its own miners, validators and token |
| Subtensor | The software that runs the Bittensor chain |
| TAO | Bittensor's main token |
| Template | An asset type: storage, producer or consumer |
| Tempo | How often a subnet pays out: 360 blocks, about 72 minutes |
| Testnet | Bittensor's test network, with free test TAO |
| UID | A hotkey's slot number on a subnet |
| Validator permit | The permission recorded on chain to participate as a validator |
| Void | A scenario excluded for everyone by a certified settlement decision |
| Wear cost | A charge per MWh discharged, standing in for battery ageing |
| Weights | A validator's scores for every miner, which decide how rewards are split |
| Yuma consensus | Bittensor's method for combining validators' weights by stake and paying out |

### 30. Sources

- **Alken docs:** [aiken-hq.web.app/docs](https://aiken-hq.web.app/docs). Every figure in this file is sourced on the [Sources page](https://aiken-hq.web.app/docs/reference/sources).
- **Market data:** [ERCOT](https://www.ercot.com), [CAISO](https://www.caiso.com), [PJM Data Miner 2](https://dataminer2.pjm.com), [MISO](https://www.misoenergy.org), [SPP](https://www.spp.org), [NYISO](https://www.nyiso.com), [ISO-NE](https://www.iso-ne.com), [IESO](https://www.ieso.ca), [AEMO (NEM and WEM)](https://www.aemo.com.au), [Elexon BMRS (GB)](https://bmrs.elexon.co.uk)
- **Bittensor:** [Bittensor documentation](https://docs.learnbittensor.org)
- **Tools:** [HiGHS](https://highs.dev), [uv](https://docs.astral.sh/uv/), [Fumadocs](https://fumadocs.dev)
