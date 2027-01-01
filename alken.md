# Alken

Alken is a Bittensor subnet where miners compete to write the daily operating plan for flexible energy assets: batteries, solar and wind plants with batteries, and flexible loads such as data centers. Miners commit public schedules before prices are known. Validators check timely reveals and compare feasible plans against a baseline and the best plan in hindsight. Customers can authorize automatic private selection using separate checks for reliability and downside. The customer service delivers the same feasible plan or conditional producer policy that it later evaluates.

Read the documentation at [alken.web.app/docs](https://alken.web.app/docs). The repository includes the miner, validator, market adapters, customer service, and [live competition dashboard](https://alken.web.app/network#leaderboard). The six-market trial runs on Bittensor testnet subnet 713. See [Roadmap](#27-roadmap) for where it stands.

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

**Plans need a common benchmark.** Comparing schedules fairly means holding the starting charge, equipment limits, prices and wear costs constant. A customer can then see how much of the difference came from scheduling decisions.

**New loads need plans too.** Texas is studying about 474 GW of large-load connection requests, about 90% of them data centers. Most of these loads have no trading desk of their own.

Sources for every figure are on the [docs Sources page](https://alken.web.app/docs/reference/sources).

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

The solver's feasible objective and upper bound agree. Replaying all 24 actions checks the power limit, energy limit and empty endpoint. With continuously variable power the upper bound is $5,119.556004. The [storage regression test](tests/test_asset_engine.py) checks the full schedule and its profit with the SDK solver.

**The catch is timing.** The plan has to be decided before the 10am auction closes, but the prices only come out in the afternoon. So whoever writes the plan is betting on a price forecast. A good forecast makes money and a bad one loses it. That skill, forecasting and planning, is exactly what Alken makes miners compete on.

It also helps the grid. The battery soaks up cheap solar at midday and gives it back in the evening, so fewer expensive gas plants have to run.

---

## Part 2: What Alken is

### 4. What Alken does

Alken ranks planners on a common set of public assets. Customers can request a private plan from a ranked planner or explicitly enroll an asset in the public competition.

- **The question (a scenario):** one asset, in one market, at one price location, for one day. Example: a 20 MW / 40 MWh battery at California’s NP15 hub for Wednesday.
- **The answer (a schedule):** one value per market interval. Example: 24 hourly MW values, positive to sell and negative to buy.
- **The grading:** once validators agree on the official prices and any required generation data, they replay the feasible plan and compare it with a baseline and a hindsight benchmark.
- **The product:** the customer receives a feasible plan for a specified market, operating day and mechanism. A separate check of reliability, consistency and downside on comparable public jobs determines who qualifies for delivery. The service records the asset’s starting state and the exact plan used for the later result.

The competition compares public decisions against the latest eligible historical plan and the best feasible schedule with hindsight. It covers nine price series across six markets. Several assets can share one price series on the same date, so performance over multiple operating days matters for selection.

The operator decides whether to follow a schedule. Alken sends no market bids or equipment commands. The simulator covers energy prices, modeled asset economics and operational constraints. Ancillary services, capacity and demand-response payments are outside the current model.

### 5. The three asset types

Each type is called a template. All three run on one simulator, in both the day-ahead and real-time competitions.

| Template | Real-life example | Typical owner | What the schedule says, each interval |
|---|---|---|---|
| **Storage** | A 20 MW grid battery | Storage developers, utilities, optimizers | Net power in MW: positive = discharge (sell), negative = charge (buy), 0 = wait |
| **Producer** | A 100 MW solar farm with a battery behind one grid connection | Independent power producers | Share of available output to generate (0 to 1), and the battery's net power |
| **Flexible consumer** | A data center, factory or crypto miner | Data centers, factories, crypto miners | How much power to draw (MW), while still meeting the day's energy need |

The trial uses the CAISO solar and wind reports for producer scenarios.

### 6. The 11 markets

Alken schedules assets in six markets. Five other adapters support data checks. Active locations are IESO Ontario Zonal Price, CAISO TH_NP15_GEN-APND, MISO ILLINOIS.HUB, NEM NSW1, WEM and GB. Adding a market or location requires a coordinated schedule change. A local connection failure cannot change the schedule.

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

**Market selection.** The eleven adapters support feed evaluation. Before activating a market, assess these five criteria.
1. Real spot prices, hourly or finer, set by a market.
2. Prices a script can fetch for free, reliably and soon after delivery.
3. Terms that let validators use the prices to score algorithms without anyone republishing them.
4. Enough flexible assets and paying buyers.
5. Timing that fits a mechanism.

GB uses Elexon’s system price on the difference between net delivery and the contracted position. Public scenarios assume a zero contract position. A private result needs the operator’s position and contract cashflows to estimate combined energy revenue. [Elexon’s imbalance pricing rules](https://www.elexon.co.uk/bsc/settlement/imbalance-pricing/)

GB and Australia join only the real-time competition: GB's day-ahead prices belong to private exchanges and need a licence, and Australia has no day-ahead auction.

Japan and Alberta are candidates for future evaluation. Expansion depends on access, licensing and settlement deadlines.

### 7. Who is involved

| Who | What they do | What they send | What they get |
|---|---|---|---|
| **Market operators** (ERCOT, CAISO and the rest) | Run the electricity markets and publish official prices. | Public price files | Nothing from Alken |
| **Subnet owner** | Configures the subnet, publishes the signed opt-in list and operates the customer API and leaderboard | Subnet settings and signed opt-in lists | The configured owner share of emissions |
| **Miners** | Write schedules with their own methods | A hash on chain before each deadline; their schedules to validators after it | Eligibility for miner incentives after ranking and consensus |
| **Validators** | Verify and receipt public reveals, certify settlement inputs, replay public plans and set weights | Receipt proofs, signed manifests and weights | Alpha dividends, for themselves and their stakers |
| **Customers** | Asset owners who want better schedules | Asset limits, dated starting inputs and access permissions for each mechanism | A feasible plan and its simulated result |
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
| Each weight cycle | Validators submit weights. Consensus and any subsequent miner incentives can be checked on chain. |

**The four daily rounds** (UTC; D is the operating day, in each market's own time):

| Round | Mechanism | Markets | Commit by | Reveal by | Settlement checkpoint |
|---|---|---|---|---|---|
| Day-ahead 1 | 0 | IESO | 08:00 on D − 1 | 08:30 on D − 1 | 00:00 on D |
| Day-ahead 2 | 0 | CAISO, MISO | 13:00 on D − 1 | 13:30 on D − 1 | Storage and consumers at 00:00 on D. CAISO producers at 08:00 on D + 2. |
| Real-time 1 | 1 | NEM, WEM | 13:00 on D − 1 | 13:30 on D − 1 | 16:00 on D + 1 |
| Real-time 2 | 1 | GB, CAISO, MISO, IESO | 22:00 on D − 1 | 22:30 on D − 1 | 08:00 on D + 2 |

Three rules fix every time:
1. **Commit before the market's own deadline.** A day-ahead schedule is useful only if the owner can still submit it to the auction. A real-time schedule must be set before its day starts.
2. **Reveal before any related price is published.** Otherwise a miner could see prices, then decide whether to reveal. An early publication in a nearby market can also reveal information about the target market.
3. **Fixed UTC times that work in winter and summer,** because the US, Britain and Australia change their clocks on different dates.

**Example for a Wednesday in California.** For a day-ahead schedule, inputs to the public round freeze on Monday at 13:00 UTC. Miners commit by Tuesday at 13:00 UTC and the customer can retrieve the delivery decision at 13:30 UTC. Price revisions for all locations are fixed at Wednesday 00:00 UTC, including those used by producers. Batteries and flexible loads can settle then. A solar or wind plant also needs the actual generation report for Wednesday, so its checkpoint is Friday at 08:00 UTC. Results finalize once validators certify the [settlement manifest](#11-price-data).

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

**How many.** Each market has six generated scenarios per round. CAISO has two per template. Each other market has three storage and three consumer scenarios.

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
- On a 24-hour day, real-time schedules contain 48 values for GB (30 minutes) or 288 values for the five-minute markets.

**What each template sends:**

| Template | Keys per schedule | Meaning |
|---|---|---|
| Storage | `net_mw` | Positive = discharge, negative = charge |
| Producer | `output_share`, `battery_mw` | Share of available output to generate (0 to 1); battery net power |
| Consumer | `load_mw` | Power drawn |

**A scenario, as miners receive it:**

```json
{
  "id": "2026-12-23/day-ahead-2/caiso/00",
  "round": "2026-12-23/day-ahead-2",
  "market": "caiso",
  "location": "TH_NP15_GEN-APND",
  "product": "da",
  "template": "storage",
  "day": "2026-12-23",
  "start": "2026-12-23T08:00:00Z",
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
    { "scenario": "2026-12-23/day-ahead-2/caiso/00", "net_mw": ["-20.000", "-20.000", "-12.500", "0.000", "…"] },
    { "scenario": "2026-12-23/day-ahead-2/caiso/02", "output_share": ["1.000", "1.000", "0.000", "…"], "battery_mw": ["0.000", "-15.000", "…"] },
    { "scenario": "2026-12-23/day-ahead-2/miso/03", "load_mw": ["80.000", "80.000", "60.000", "…"] }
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

The continuous miner pushes the reveal directly to `POST /v1/reveal` on each configured voting validator. Every request and response is signed with the sender's hotkey (`btauth/1`).

**Feasibility and provenance.** Hash verification uses the original submitted bytes. The shared asset model derives the plan that delivery and scoring use. For storage and consumers, project each request onto feasible three-decimal MW values, take the nearest (ties toward zero) and update state from the issued value. A producer plan carries its three-decimal output shares, signed battery requests and the versioned rule limiting actions to observed generation, connection capacity and available stored energy. It remains a conditional policy until actual generation is available. The issued plan retains the frozen inputs, model version and its source reference. Malformed or absent schedules follow the missed-submission rule in section 12 and are ineligible for delivery.

### 11. Price data

**Who fetches what.**
- **Miners** fetch whatever they like to make plans: past prices, weather, gas prices, demand forecasts. The SDK includes downloaders for each market's public price history.
- **Validators** each fetch the official prices themselves, straight from each market operator, using their own free credentials. No validator depends on another's copy.
- **Public verification.** The leaderboard publishes scores and certificate references. Reproducing a score also requires the signed receipts, revealed plans, settlement manifest and matching market reports. Validators keep licensed market data locally.

**Sources:**

| Market | Format | Day-ahead | Real-time | Access |
|---|---|---|---|---|
| ERCOT | Zipped CSV reports; JSON API with free registration | Hourly | 15 min | Access varies by network |
| CAISO | API returning zipped CSV | Hourly | 5 min | Free, no key |
| PJM | Data Miner 2 JSON API | Hourly | 5 min | Free key; 6 requests a minute |
| MISO | CSV, public JSON and Data Exchange | Hourly | 5 min | Public reports or a Pricing API subscription key |
| SPP | CSV through a file API | Hourly | 5 min | Access varies by network |
| NYISO | Daily CSV files | Hourly | 5 min | Free, no key |
| ISO-NE | CSV files; REST API with a free account | Hourly | 5 min | Free, no key |
| IESO | XML and CSV report files | Hourly | 5 min | Free, no key |
| NEM | Zipped CSV every 5 minutes | None | 5 min | Free, no key |
| WEM | Yearly CSV file of clearing prices | None | 5 min | Free, no key |
| GB | Elexon Insights JSON API, system prices | None | 30 min | Free, no key; open licence |

In GB the public benchmark assumes zero contracted volume. Elexon’s system price applies to the imbalance between metered and contracted energy for a customer. See [the settlement assumptions](#12-scoring) and [Elexon’s imbalance pricing guidance](https://bscdocs.elexon.co.uk/bsc-module/guidance-notes/imbalance-pricing-guidance/v-15-0/id-639b4af73bed430c2ad79335).

Verify access to all six scheduled feeds from each validator host with the [preflight command](client/docs/content/docs/bittensor/operators.mdx#verify-trial-coverage). Choose a recent, completed operating day. ERCOT and SPP are outside the trial. [Live feed checks](client/docs/content/docs/architecture/data.mdx#live-feed-checks) cover access, timeliness and report completeness.

For MISO real-time prices, each validator retains five-minute observations and saves verified repairs from the rolling and previous-day reports. A complete Data Exchange edition can supply the entire day. Validators never combine its prices with public intervals. All 288 intervals must be present for the same hub. If no complete snapshot is certified by the cutoff, the affected scenarios are void. Later corrections can inform historical analysis without rewriting a settled round.

**Normalising: one adapter per market.** Every market publishes in its own format. One small adapter per market converts its files into the same price row:

| Field | Example | Rule |
|---|---|---|
| `market` | `caiso` | |
| `location` | `TH_NP15_GEN-APND` | |
| `product` | `da` or `rt` | Day-ahead or real-time |
| `interval_start` | `2026-12-23T06:00:00Z` | Always UTC; days when clocks change have 23 or 25 hours |
| `minutes` | `60` | The market's own interval length: 5, 15, 30 or 60 |
| `price` | `31.42` | Per MWh |
| `currency` | `USD` | The market's own: USD, CAD, AUD or GBP. Never converted, because scores are ratios |

The archive records `observed_at` with the source references and digest for each revision, separately from the normalized interval rows.

Storage and consumer settlement use price rows. Producers also need generation rows and their historical scaling series.

**Generation data.** Producer scenarios need each plant's available output per interval. It comes from the market's published solar or wind output for a region, with negative net renewable readings set to zero before interval averaging, divided by its highest value in the last 30 days and scaled to the plant's size. Only CAISO supports producer schedules. The ERCOT adapter can check generation data separately.

**Settlement manifest.** Each public scenario has its own manifest. It binds the chain, subnet, round, seed block, mechanism, market, template, operating day and checkpoint to every qualifying receipt batch in the finalized reveal window, the scenario outcome and result digest, adapter and scoring versions, and all input revisions. Duplicate receipts for the same reveal count once. Include settlement and baseline prices, operating-day and baseline generation, and the historical generation series used to scale the producer. A producer’s baseline uses the latest prior complete market day for which both prices and generation had been published before commit.

For each input record the operator, report or query, location, product, date, revision, expected interval keys and SHA-256 digest of normalized rows. Sort by series and UTC interval start, use exact decimal strings under the named adapter version and exclude local observation times. Keep original responses, source locators and digests locally, respecting operator terms and rate limits. Select the latest official publication at or before the input cutoff and break equal publication timestamps using the operator’s edition sequence. A real conflict without an official ordering stays pending for authoritative evidence.

For an overwritten feed without recoverable, dated editions, validators independently fetch the rows and sign the chain, subnet, round seed block, source, series, operating day, completeness and digest. Batch the quorum-signed snapshot headers on chain via `System.remark_with_event`. Select the latest qualifying header at or before that input’s cutoff by finalized block number, transaction index and header index. An absence of a quorum snapshot by the cutoff is an objectively unverifiable input and gives a shared void. For a versioned report, a verifiable interval gap or operator notice confirming non-publication also supports a void for that scenario. A local timeout or unavailable eligible revision calls for retry or abstention. Later corrections do not revise certified inputs.

**Finalizing one manifest.** The finalized seed block fixes the voting set. Voters need a chain permit and, where the subnet has a published enrollment list, a place on that list. A quorum is strictly more than two thirds by count (two of two on a two-validator testnet). Key each result by chain, subnet, round, market, template, scheduled checkpoint and scenario ID. Start attempt zero at the first finalized-chain block at or after the scheduled time. Each attempt lasts one tempo in blocks, using the tempo at the seed block. Validator hotkeys sorted by public-key bytes rotate as proposer, starting with the first. In the first half of its attempt the proposer serves the full manifest and anchors its key, attempt number and digest. Only its first well-formed proposal per key in finalized transaction order qualifies.

Each validator independently verifies the full receipt list, source revisions, digests and completeness, then signs at most one vote per key in that attempt, binding the key, attempt, proposal block and transaction index, and manifest digest. Any payer can anchor the certificate including signer IDs and signatures through `System.remark_with_event`. The first valid quorum certificate included within its attempt and confirmed on the finalized chain fixes the only final result. If the attempt ends without a certificate, wait for its last block to finalize, expire its partial votes and retry with the next proposer. Earlier votes cannot finalize in a later attempt. With missing evidence or quorum, the result stays `pending`, excluded from window updates. Other markets and templates can settle independently.

**Settlement packets.** A `System.remark_with_event` call can carry one proposal or certificate, or 2–12 items of the same kind with distinct settlement keys. The full remark is limited to 8,192 bytes. Items share the block and transaction index. Each requires its own vote checks, quorum and deadline. Upgrade readers before sending [batched settlement remarks](client/docs/content/docs/architecture/data.mdx#settlement-packets).

**Source attribution.** Check each operator’s terms before sharing market data. GB uses Elexon’s system prices.

> Contains BMRS data © Elexon Limited copyright and database right 2026.

### 12. Scoring

**Profits per public scenario.** Use the executable asset model, frozen starting state and certified settlement inputs for the miner, baseline and hindsight plans.

| Profit | Source |
|---|---|
| π | The timely valid miner plan, projected into executable actions, or its delivered conditional policy for a producer |
| b | The historical baseline policy replayed on the operating day |
| h | The highest profit feasible in hindsight at the same precision and under the same conditions |

Calculate simulated profit only for a valid plan. An idle battery plan is an ordinary valid action. A missing, late or malformed plan has no physical cashflow and takes the scoring penalty below. Keep missed opportunities separate from the gains and losses of accepted plans.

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

A private load can set an exact daily total with `target_energy_mwh`. The planner, baseline and hindsight benchmark must all meet that total within the asset limits. Consumption value then cancels out of the comparison. Any improvement comes from paying less for the same amount of energy. Without a target, the planner may exceed the daily minimum when extra consumption is valuable.

**Settlement basis.** Use the prices for the scenario's own product. In Great Britain the real-time energy component is the net export in MWh less the contracted net export and any applicable balancing adjustments, multiplied by the half-hour's imbalance price. Add contract cashflow once at the contract price when known. Public GB comparisons use a labeled zero-contract, zero-adjustment benchmark. A private operator with a known contracted volume but no contract price can see its modeled imbalance component only. With no position, show the labeled benchmark. Realized earnings require metering and the customer's settlement and contract records. [Elexon imbalance pricing](https://www.elexon.co.uk/bsc/settlement/imbalance-pricing/)

**What the simulator leaves out at launch:** ancillary services, capacity and demand-response payments (on the roadmap); battery ageing beyond the wear cost; grid charges and taxes (they differ by customer and mostly don't depend on timing); and the market's reaction to the schedule (scenario assets are small next to the market).

**The baseline.** Solve this asset on the latest historical operating day for which all required prices and generation inputs were complete and available before commit. The certified manifest identifies those historical inputs. Day-ahead storage often uses D − 1 and real-time storage D − 2. Producers may need an earlier day. For equal optima take the lexicographically smallest numeric action vector in interval order, with producer share before battery power. Replay the plan against the current scenario in local clock time. Match repeated clock intervals in order, repeating a single source occurrence if needed. If the source skipped a target clock interval, use the next available one.

**The best schedule in hindsight.** Optimize the same model with actual prices, observed generation, executable 0.001 action grids and the scenario's terminal rules. A battery's charge and discharge are mutually exclusive. Use pinned HiGHS settings on one thread. Accept the objective only after proving optimality and replaying the feasible solution. An unresolved benchmark stays pending. Long battery days can use a continuous relaxation to guide an exact integer inventory search. The [scoring guide](client/docs/content/docs/architecture/scoring.mdx#long-battery-schedules) explains proof verification and recovery.

**The scoring rule.** Rule `alken/ranking/full-loss/2` scores each mechanism, market and asset template separately over 14 operating days. Include each certified public scenario with a commit deadline after the miner registered. Let b be baseline profit, h the proven hindsight profit and π the accepted plan’s simulated profit, all in the same currency.

```text
g = h − b
e = π − b   for a timely valid plan
e = −g      for a missing, late or invalid plan
pair score = sum(e) / sum(g)
```

A valid plan counts in full even when g is zero. A missed plan contributes a ranking penalty and has no simulated cashflow. If h is below b or an accepted plan beats h, the benchmark needs verification before the scenario can count.

**Example.** With a $1,000 baseline and $1,250 hindsight profit, earning $700 contributes −$300. Losing $4,000 contributes −$5,000. Missing that scenario contributes −$250. Even if hindsight also earned $1,000, earning $700 would still contribute −$300. The pair score can fall below −1.

**From groups to mechanism weights.** A group needs at least ten positive-gap scenarios. Their total gap must reach 1% of the sum of their absolute hindsight profits. Zero-gap scenarios cannot satisfy this minimum or enlarge the denominator. Average qualifying template scores within each market, then average the qualifying markets equally within the mechanism. A miner without a qualifying market has no mechanism score.

**Reproducibility.** Each scenario certificate binds the frozen inputs, accepted reveals and hash of the independently computed result. A pending proof has no certificate. All finalized certificates for a mechanism must be reconciled before submitting its weights. An unavailable local file delays that validator's verification. It cannot change the manifest. The public window evidence retains the economics of groups below the scoring threshold in `unscored`. Private jobs are excluded from public scores.

The [operator checks](client/docs/content/docs/bittensor/operators.mdx#compare-strategies) compare the selection policy with fixed strategies and the baseline on matching scenarios, separately by currency. Only results recorded before commitment can inform a selection. Replays report missing evidence, fallback use and the effect of removing the strongest fixed miner.

### 13. Weights and rewards

Each validator turns mechanism scores into one weight vector per mechanism.

1. **Eligibility.** A miner needs a qualifying mechanism score, at least one timely valid plan on a positive-gap public scenario on each of two distinct operating days, and at least 95% reliability in that mechanism. Compute reliability as timely valid plans divided by all certified cases due in the 14-day window with commit deadlines after registration. Count public benchmarks and public customer cases, including zero-gap cases and groups with too little evidence for a score. Exclude private jobs, voids and pending cases. A miner with no cases due or below the threshold receives zero weight.
2. **Positive weights.** For each eligible miner with a positive mechanism score, multiply the squared score by its reliability. A score of 0.50 and 19 valid plans out of 20 give an initial weight of 0.25 × 0.95 = 0.2375. At 18 out of 20, the miner receives zero.
3. **Duplicate groups.** Linked miners split the highest initial weight in their group equally. Divide every resulting weight by the total across that mechanism to get each miner’s share.
4. **No eligible positive score.** The validator assigns the mechanism’s weight to the owner UID. The chain burns or recycles the corresponding miner incentive according to [the subnet setting](https://www.bittensor.com/docs/guides/mining).
5. **Set the weights.** Target one commit-reveal submission per mechanism per tempo, even if scores are unchanged. A validator without the required certificates must recover them before submitting.

**How squaring changes the shares**

| Miner | Score | Share if not squared | Share when squared |
|---|---|---|---|
| A | 0.50 | 56% | 71% |
| B | 0.30 | 33% | 26% |
| C | 0.10 | 11% | 3% |

Squaring increases the relative weight of higher positive scores. The illustrative shares above assume eligible miners with equal reliability in distinct duplicate groups. A proposed weight alone does not establish a payout.

**Offline comparisons.** The [incentive audit](client/docs/content/docs/bittensor/operators.mdx#audit-reward-incentives) compares pooled scoring with [per-market rewards](client/docs/content/docs/bittensor/weights.mdx#offline-reward-comparisons). The per-market rule requires a positive overall score and checks all contributions separately by currency. A delayed schedule verified against its timely commitment and a quorum receipt retains its losses, forfeits any gain and counts as late. The audit does not change validator weights, live deadlines or customer qualification.

**Consensus and incentives.** [Yuma consensus](https://www.bittensor.com/docs/internals/consensus) combines validator weights. The [mechanism split](https://www.bittensor.com/docs/guides/mechanisms) targets equal shares of the miner incentive pool for day-ahead and real-time. Confirm [actual emissions](https://www.bittensor.com/docs/concepts/emission-weights) separately from proposed weights. The pilot collects no customer fees.

---

## Part 4: User flows

### 14. Customer flow

Ada operates a 20 MW / 40 MWh battery at the California NP15 hub.

1. **Register the asset.** Ada records the market, price location and equipment limits once. The pilot is free.
2. **Approve private access.** She can authorize a set of planners for the asset and mechanism once, then request automatic selection for individual or recurring jobs. The service chooses a single planner within those permissions. New planners need explicit approval. Ada can instead name a list for a specific job. If no planners qualify and she has no saved approvals, Ada can choose **Use historical prices** or **Check again**. The historical option requests a baseline schedule.
3. **Supply the operating state.** Ada gives her measured or expected starting charge before commit time T. Consumers supply starting load for ramp checks. The service freezes the inputs and checks public results and the organization’s private delivery history available before T. A private planner receives the planning inputs only when assigned. Private jobs never enter public rankings.
4. **Receive one plan.** By T + 30 minutes, the service checks the proposal against her constraints. If the planner is unavailable, unqualified or fails to supply a feasible plan, the service uses its feasible baseline or reports why delivery is unavailable. The API records the issued plan and model version.
5. **Decide whether to act.** For CAISO day-ahead, delivery is due at 13:30 UTC on the preceding day. Ada can view the schedule and receive updates by email or webhook. Only she decides whether to operate or bid.
6. **Check the result.** After settlement, the service replays the issued plan, baseline and hindsight from the same starting state. Actual operations and bills may differ from these modeled results.

**Public opt-in.** Ada can publish a scenario for a particular day and mechanism before T − 24 hours. Anyone can then inspect the scenario and submitted schedules. The service uses the balanced policy and considers only timely, verified proposals for that asset. A proof recovered later can affect public scoring without changing the issued plan.

**Customer qualification.** A miner can earn weight without qualifying for delivery. For the same mechanism, market and asset template, require mechanism eligibility, a positive pair score and valid plans on at least 95% of all certified scenarios due after registration within the window, including zero-gap cases. Require at least seven operating dates with valid plans. At T the ranking must have been verified within the preceding hour, and the scheduled settlement checkpoint of the latest accepted case must be less than 48 hours old. Private planners also need an active availability lease of 1–600 seconds. The API defaults to 300 seconds and the bundled worker requests 180.

The service recomputes the pair score from the published evidence before assigning work. For each accepted plan, divide its improvement over baseline by rated MW. Use battery power, maximum consumer load or generator capacity. Take the mean per MW within each date so several scenarios on one day cannot give that day extra weight. Both the total improvement in market currency and the sum of daily means per MW must remain positive after removing their respective best dates.

**Private history.** Policy `alken/selection/2` checks both automatic and explicitly authorized assignments. Each organization has a separate record for each planner hotkey, mechanism, market and template. The record spans assets in that group. Use only private outcomes recorded in the 30 days before T. Private jobs never affect public weights or another organization’s record.

Compare each planner’s issued plan with the baseline for that job using the same prices, operating state and constraints. A loss or missed delivery marks the operating date adverse. A miss has no simulated profit. Baseline deliveries and unavailable comparisons cannot improve a planner’s record. Two adverse dates among the last three rated dates trigger a seven-day suspension. Once it ends, the planner starts again with a limit of one outstanding job. Only assignments committed from that point forward contribute to the new daily means and promotion history. The worst loss per MW remains in the risk calculation for its original 30-day window.

**Assignment limits.** Start with one outstanding job per private record. Allow three after three distinct dates with baseline comparisons and ten after seven. A higher limit requires a positive sum of daily private means per MW and no adverse dates among the last three rated dates. An assignment reserves a slot until the service records an outcome or 48 hours after the scheduled settlement checkpoint, whichever comes first. When a planner has no slot, consider the next qualifying approved planner.

**Selection value.** Public delivery uses the public figures alone. For private assignments compute daily means separately for each record. Add the public and private sums and date counts. A date with both kinds of evidence contributes one mean to each record.

```text
L = largest single loss relative to baseline per MW across the applicable records, or zero
value = (sum of daily means per MW − penalty × L) / combined date count
```

The penalty is 2 for conservative, 1 for balanced (default) and 0 for aggressive. Rank only positive values, highest first. Break ties by ascending hotkey public-key bytes. A private job may also exclude planners whose observed L exceeds `max_loss_per_mw`. This limit applies to past results in the market currency per MW. A private worker can use a different strategy from the public miner, and future losses can exceed the historical limit. Alken selects one feasible schedule and never averages competing equipment commands.

### 15. Miner flow

The forecast miner combines the latest complete price profile with a typical weekday or weekend profile. For flexible loads, three consecutive days of lower median prices can reduce the influence of older peaks. This adjustment reduces only positive historical prices, by at most half.

**Setup, once:**
1. Create a coldkey and hotkey, and register the hotkey on Alken by burning TAO. That gives it a UID.
2. Install the Alken software: the `alken` SDK and the reference miner.
3. Choose the reference planner or pass a trusted callable with `--planner module:function`. It receives the round’s scenarios and the market archive, and returns schedules.
4. Run the miner on any machine that stays online. The reference miner needs 2 CPU cores and 4 GB of memory; a GPU only if the miner's own method wants one.
5. Configure the validator endpoints in `validators.json`. The continuous miner pushes its signed reveal directly to each configured voter.

**Every round, automatically:**

| Step | What the miner software does |
|---|---|
| 1. Get the scenarios | Reads the seed block hash and the signed opt-in list, and derives the round's scenarios with the SDK |
| 2. Gather data | The planner fetches whatever it wants: past prices (with the SDK's downloaders), weather, gas prices, demand forecasts |
| 3. Plan | Runs the planner on every scenario |
| 4. Commit | Writes the bundle in canonical form, picks a fresh salt, and posts the hash on chain before the deadline |
| 5. Reveal | Makes the full bundle and salt available early enough for validators to verify them and anchor a quorum receipt during the 30-minute window |
| 6. Check the outcome | Inspect the public score and verify any incentive against finalized chain records |

A miner publishes commitments and reveals for public scenarios. A planner that also accepts an authorized private assignment sends its response directly to the customer service. Private job data stays outside the public round.

Compare new methods on matched scenarios with the same data cutoff and starting state. Reproduce the delivered actions before comparing their modeled profit against the baseline.

### 16. Validator flow

Live submissions take priority. The validator batches settlement proposals and certificates by deadline, deferring new settlement transactions within 90 seconds of the next commit and weight updates within 180 seconds. If configured peers cannot reach the quorum for a round, the validator can recover existing certificates but skips new proposals for the affected cases.

Across restarts, the validator verifies saved results against retained proofs. It can restore a missing journal entry or repair its outcome when replay matches the certified digest. Conflicting certificates block reuse. A missing certified result blocks the affected mechanism’s weight update until recovery. See [Settlement and recovery](client/docs/content/docs/bittensor/operators.mdx#settlement-and-recovery).

**Needs:**

| Item | Requirement |
|---|---|
| Machine | A host that can access all six scheduled feeds and finish verification by the settlement deadlines |
| Network | An HTTPS endpoint for signed miner submissions and validator evidence requests |
| Wallet | A hotkey with an active validator permit at the seed block |
| Data keys | PJM and ERCOT generation credentials apply only to those additional adapters |
| Chain | Access to a subtensor node, and an archive node for catching up |

**Every round:**
1. At the finalized seed block, derive the synthetic and opted-in public scenarios and freeze the eligible validator set under the rule for that seed. A quorum is strictly more than two thirds of this set by count.
2. At commit close, read each miner’s latest qualifying on-chain commitment and record its block.
3. During the reveal window, acquire the full public reveal before signing any receipt. Check the miner, round, salt and committed hash. Retain the canonical bytes and batch index. Validators co-sign a Merkle batch covering the chain, subnet, round, miner and full reveal digest. Any payer can publish the batch header, root and quorum signatures with `System.remark_with_event`. Count a successful anchor in a finalized block with a timestamp at or after commit and strictly before reveal close. Multiple batches may be anchored. The two 13:00 rounds may share a batch if their seed block and voter set match. A tagged, quorum-signed empty batch records a working round with zero submissions.
4. Recover each eligible bundle and inclusion proof from a signer, even after the deadline. The list comes from finalized blocks and timeliness comes from the anchor. An unavailable anchored batch leaves settlement pending until recovery. With no qualifying batch for a round, certify a receipt-service outage and void the round for every miner. A missing miner in a working round receives the missing-submission treatment. Keep public reveals and indices for the 14-day scoring window plus the last settlement delay. Independent replay requires these files in addition to the published scores.
5. At each template checkpoint, verify the agreed source revisions, completeness and accepted reveal list. Vote only for the selected proposal in each attempt after matching the inputs. A quorum certificate anchored inside a successful attempt fixes the final manifest. Independently calculate scores using the certified manifest and update the 14-day window. For each mechanism, submit the weights derived from certified results after reconciling the journal.

The full receipt encoding and Merkle proof rules are in [Commit and reveal](client/docs/content/docs/bittensor/commitments.mdx).

### 17. Owner flow

**Setup, once per network:**
1. Register the subnet (localnet first, then testnet, then mainnet).
2. Set the subnet's settings: two mechanisms, a 50/50 split, tempo, immunity period and commit-reveal on weights (see [Bittensor integration](#23-bittensor-integration)).
3. Run a validator and the reference miner, so the network works from day one.

**Every round:**
1. Publish the signed list of assets whose operators opted into this public round. Route private assignments only to the authorized planner.
2. At the delivery cutoff, store the feasible plan, its starting inputs and its mechanism. Return the plan or the documented fallback or unavailable status.
3. Publish public scores with certificate references. Give each customer their own result, linked to the plan they received.

**Ongoing:**
- Check public weights, incentives and the chain’s owner fallback setting at finalized blocks.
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
| Leaderboard | Publishes matched scores and certificate references. A full replay requires additional evidence from validators and market operators. |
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
| Commit deadline | Miners have committed their public bundles on chain. | The service freezes the job’s starting inputs and checks the permissions in force before the deadline and selects one qualified, available planner. |
| Reveal and delivery | Validators verify full reveals and sign receipt batches. For an opted-in customer the API selects a qualifying, verifiable proposal or uses the delivery fallback. | The assigned planner responds privately. The service applies the asset limits, freezes the identified plan and delivers it or the fallback by the cutoff. |
| Settlement checkpoint | Validators certify the source revisions and applicable scenarios, replay them and update public rankings and weights. | The service uses the same settlement rules to replay the delivered plan from the frozen state. The authorized customer receives the result with its modeling assumptions. |

The customer API keeps private results in the customer record. Public rankings come from validator replay of public inputs.

### 20. Folder structure

The Python SDK and three services run in a uv workspace. The web client, documentation and shared UI use the pnpm workspace. The [quick start](README.md#getting-started) covers installation and local startup.

| Directory | Contents |
| --- | --- |
| [client](client/) | [Website and customer workspace](client/web/), [network dashboard](client/web/app/network/), [shared UI](client/ui/) and [docs](client/docs/) |
| [server](server/) | [Customer API](server/src/alken_api/) and [delivery, ranking and settlement workflows](server/src/alken_api/workflows/) |
| [subnet](subnet/) | [Miner](subnet/miner/) and [validator](subnet/validator/) services |
| [sdk](sdk/src/alken/) | [Rounds](sdk/src/alken/rounds.py), [scenarios](sdk/src/alken/scenarios.py), [market adapters](sdk/src/alken/markets/), [simulator](sdk/src/alken/simulator/), [scoring](sdk/src/alken/scoring/), [wire format](sdk/src/alken/protocol.py) and [Bittensor calls](sdk/src/alken/chain/) |
| [deploy](deploy/) | [Local chain exercise](deploy/localnet/exercise.py) and [public testnet operations](deploy/testnet/) |
| [tests](tests/) | Protocol, market and simulation tests. [Customer tests](server/tests/) live alongside the API. |

The web client calls the customer API and reads published testnet results. The API, miner and validator depend on the SDK. Inside the SDK, `protocol` has no internal dependencies and `chain` handles Bittensor access.

```text
protocol  ←  rounds  ←  scenarios  ←  markets  ←  simulator  ←  scoring
                                                                ↑
subnet/miner, subnet/validator, server  →  the SDK modules above, plus chain
```

### 21. SDK shape

The shared Python package provides the following entry points.

| Module | Purpose |
|---|---|
| `alken.rounds.for_market` | Resolve the round for an operating day, market and mechanism |
| `alken.scenarios.derive` | Derive the ordered public scenarios from a round, seed and public opt-ins |
| `alken.simulator.project` and `settle` | Produce the feasible plan and replay it against the settlement inputs |
| `alken.scoring.baseline` and `best` | Compute the historical plan and the hindsight benchmark |
| `alken.evaluation.Journal.ranking` | Rank a verified settlement journal using `alken.scoring.rank` |

The [continuous miner](client/docs/content/docs/bittensor/operators.mdx) loads trusted planner code with `--planner module:function`. A planner receives the round’s scenarios and market archive. This minimal example delegates to the reference strategy.

```python
from alken.reference import plan_from_archive


def plan(scenarios, archive):
    return plan_from_archive(scenarios, archive)
```

### 22. Code decisions and stack

| Area | Decision | Why |
|---|---|---|
| Language | Python 3.13 | Bittensor's SDK is Python. Our docs and environment use 3.13 |
| Workspace | A uv workspace with one lockfile and a project file for each Python package | Reproducible installs across the services |
| Layout | `server/` for the API, `subnet/` for miners and validators, `sdk/` for shared code, and `client/` for the dashboard and docs | Each service has its own entry point |
| Shared code | One SDK package, `alken`, used by the miner, validator and API | Everyone runs identical scenario, simulator and scoring code, with one version number to match |
| Data models | Frozen dataclasses and explicit request validation | Reject invalid inputs before running the solver |
| Wire numbers | Strings with exactly three decimals, held as `Decimal` in schedules | Canonical bytes round-trip exactly, so hashes always match |
| Hashing | SHA-256 with a versioned prefix such as `alken/round/v1` | The same in every language; a format change gets a new prefix |
| Bittensor | `bittensor==11.3.8`, pinned, used only in `alken.chain` | SDK changes touch one folder |
| HTTP | Python HTTP servers, WSGI customer API and signed Bittensor peer requests | Peers authenticate the sender and bind replies to requests |
| Request signing | Every request and response signed with the sender's hotkey (`btauth/1`) | Authenticates the miner or validator exchanging evidence |
| Storage | SQLite for each validator and for the API | No database server to run; easy to back up and inspect |
| Solver | HiGHS through `highspy`, one thread, fixed options | An optimality check and deterministic tie-breaking make the reference results reproducible |
| Settings | Command-line options and environment variables | Keep credentials out of version control |
| Price cache | Local SQLite archives, typically under the Git-ignored `.alken/` directory | Keep operator reports out of the repository |
| Time | UTC everywhere inside the code | Clock changes happen on different dates in different countries |
| Clock | A real clock, or a replay clock that runs a past day's rounds at speed | A full round can be tested and demonstrated in minutes |
| Lint and formatting | Ruff with a 100-character line length | Run `make lint` and `make format` from the root |
| Tests | Python unittest suites in `tests/` and `server/tests/` | Run both with `make test` |
| Commands | A Makefile at the root | The same commands locally and in CI |
| Docs website | Next.js and Fumadocs, exported as static files, on Firebase Hosting, with pnpm | Already built and live |
| Versions | One version number for the SDK; scoring changes only in announced, versioned releases | Validators must agree on the rules |

### 23. Bittensor integration

**Networks:**

| Stage | Network | When |
|---|---|---|
| Prototype | Local chain (`subtensor` localnet) | Reproducible local tests |
| Testnet | Bittensor testnet | Subnet 713 registered on 13 December 2026 |
| Mainnet | Finney, Bittensor's main network | Subject to testnet acceptance |

**Two mechanisms.** Each mechanism has its own weight vector and share of miner incentives.

| Mechanism | ID | Rounds | Markets | Interval |
|---|---|---|---|---|
| Day-ahead | 0 | Day-ahead 1 and 2 | IESO, CAISO and MISO | Hourly |
| Real-time | 1 | Real-time 1 and 2 | All six | 5 or 30 minutes |

Both schedules are committed on the preceding day. Real-time schedules are evaluated at 5- or 30-minute prices. Alken does not redispatch them as prices arrive. Day-ahead schedules use hourly prices.

**Subnet settings:**

| Setting | Value | Why | Owner call |
|---|---|---|---|
| Mechanisms | 2 | Day-ahead and real-time | `sudo_set_mechanism_count` |
| Miner incentive split | 50% / 50% | Equal shares for the two mechanisms | `sudo_set_mechanism_emission_split` |
| Tempo | 360 blocks (~72 min) | Submit weights derived from certified settlement inputs | `sudo_set_tempo` |
| Immunity period | 28,800 blocks (~4 days) | Allows time for valid participation on two operating days in a mechanism | `sudo_set_immunity_period` |
| Commit-reveal on weights | On | Keeps new weights hidden until reveal | `sudo_set_commit_reveal_weights_enabled` |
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
| The settings calls above | Owner | Once per network, then rarely |

A miner submits three schedule commitments a day, carrying four 32-byte hashes across the three deadlines. Validator receipt anchors are separate transactions. Receipt anchors must be included before the reveal cutoff.

**Peer requests.** The continuous miner and validators sign requests and responses with their hotkeys over HTTPS. These paths are served by validators.

| Endpoint | Purpose |
|---|---|
| `POST /v1/reveal` | Accept a timely reveal signed by the miner named in the bundle |
| `POST /v1/signatures` | Return signatures for approved payloads to configured peers |
| `GET /v1/batch/{digest}` | Recover a retained receipt batch |
| `GET /v1/manifest/{digest}` | Read a published settlement manifest |
| `GET /v1/source/{digest}` | Supply an available input revision to an authorized peer |

**Roles on chain:**

| Role | Who | Does |
|---|---|---|
| Miner | Anyone who registers a hotkey | Commits and reveals schedules each round |
| Validator | Enrolled validators with a permit at the seed block | Certify reveals and inputs, replay scores and set weights for both mechanisms |
| Owner | The Alken team | Sets the settings, publishes the signed list of opted-in public assets, runs the customer API and leaderboard |

### 24. Customer API

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/auth/signup` | Create an owner account with `email`, `password`, `organization` and optional `display_name` |
| POST | `/v1/auth/profile` | Update the signed-in user’s `display_name` |
| POST | `/v1/auth/forgot-password` | Request a single-use reset link by `email` |
| POST | `/v1/auth/reset-password` | Set a new `password` using the reset link’s `token` |
| POST | `/v1/assets` | Register equipment limits and supported location |
| GET, PUT | `/v1/assets/{id}` | Read the asset or update its limits with the current revision |
| DELETE | `/v1/assets/{id}` | Stop future scheduling and clear rules and approvals |
| POST | `/v1/assets/{id}/resume` | Resume registration without restoring cancelled requests |
| GET | `/v1/jobs/next` | Read the current or next scheduled operating day |
| GET | `/v1/jobs/summary` | Aggregate comparisons over the full selection by currency |
| GET | `/v1/planners` | Discover qualified private planners for a risk policy |
| GET, PUT, DELETE | `/v1/assets/{id}/planner-access/{mechanism}` | Read, replace or clear the approved set for automatic selection |
| GET | `/v1/assets/{id}/planner-performance/{mechanism}` | Review the organization’s private planner history for this market, asset template and mechanism |
| PUT, DELETE | `/v1/assets/{id}/recurrences/{mechanism}` | Configure or cancel recurring private jobs |
| GET, PUT | `/v1/assets/{id}/inputs/{day}/{mechanism}` | Preview a request or submit inputs before cutoff. Replacements require the current revision |
| GET | `/v1/assets/{id}/schedules/{day}/{mechanism}` | Read the issued plan or its status |
| GET | `/v1/assets/{id}/results/{day}/{mechanism}` | Read settlement status and simulated results for that plan ID |
| GET | `/v1/notifications/recent` | Read recent deliveries by asset, newest first |
| GET, PUT | `/v1/notifications/email` | Read or update email alerts for the current membership |
| POST | `/v1/notifications/confirm` | Confirm a subscription with a single-use token |
| GET, POST, DELETE | `/v1/webhooks/approval` | Check, request or withdraw endpoint approval |
| GET, POST | `/v1/webhooks` | List or register approved HTTPS endpoints for signed delivery events |
| DELETE | `/v1/webhooks/{id}` | Remove a webhook and cancel queued requests |
| GET | `/v1/customers/{round}` | Read the owner's signed public opt-in list |
| GET | `/v1/leaderboard` | Read public scores by mechanism, market and template |
| GET | `/v1/leaderboard/{reference}` | Verify public ranking evidence and submission reliability for that window |

For private jobs, set `planner_selection` to `automatic` to use the approvals in force immediately before T. The approval body includes a `planners` array of hotkeys. Alternatively, supply `authorized_planners` on the job itself. Use one method per job. The optional `risk_preference` and nonnegative `max_loss_per_mw` also work as query parameters on `GET /v1/planners`. Private controls are excluded from public inputs.

Each supported market has one round per supported mechanism per operating day. The path takes `day-ahead` or `real-time`. The round and the immutable `plan_id` identify the delivery. The customer’s session or API key protects their asset, operating inputs, private plans and results. The owner-signed opt-in scenario list, public bundles and public scores are openly readable.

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

The `selection` record identifies the applied policy and risk settings. For a selected planner it includes the adjusted value and the historical evidence used. Storage returns signed `net_mw`, consumers return `load_mw`, and producers receive both `output_share` and `battery_mw` as a conditional policy with the asset model's version. The immutable delivery record binds the plan to the operating inputs, versioned projection rule and source (public commitment and scenario, private proposal reference or baseline revision). Settlement replays these actions or that exact policy. Results explicitly label simulated earnings, including any zero-contract GB benchmark assumption. Customer-specific GB cashflow requires the operator's contract volumes and prices. See section 14 for assignment, opt-in and fallback.

**Pilot usage.** The free pilot tracks active registered MW by asset type. Monthly fees per registered MW and alpha purchases are proposed commercial steps. No payment, invoice or token purchase runs in this service.

The [customer workspace](https://alken.web.app/dashboard) shows published prices, registered capacity and recent schedules. Schedule intervals use market time and include UTC offsets so repeated hours remain distinct. Results show modeled gains and losses against the historical baseline. Totals cover all pages in the selected period. Each currency is reported separately alongside counts of pending and unavailable comparisons. Loads show estimated electricity costs and savings. Producers can compare the requested and modeled battery actions. The CSV contains interval boundaries in UTC.

Only an owner signed in to the workspace can consent to publication. Viewers can inspect schedules and results without receiving private operating inputs. A one-day request overrides a recurring rule for that date. Editing, pausing or removing a rule preserves manual overrides and schedules past their deadline. The server rejects stale replacements so concurrent edits require a fresh review.

In **Notifications**, each member can enable email alerts for new schedules that are ready or unavailable. Confirm the link sent to your account within 30 minutes. Under **Integrations**, owners and editors can request endpoint approval and register an approved webhook. Owners can issue expiring API keys for reading, scheduling or management. Keys cannot publish schedules. Each organization has separate preferences. Switch organizations in **Settings → Organization**.

Owners invite members by email under **Settings → Team**. A single-use invitation joins the named workspace with the assigned role. In **Settings → Profile**, you can edit your full name or request a password reset email. If you’re signed out, choose **Forgot password?** on the login page. Open the most recent link within 30 minutes and set a new password. This signs you out on every device and invalidates all outstanding reset links. The [customer API guide](client/docs/content/docs/architecture/api.mdx) covers sessions, team permissions, API keys, recurring schedules, historical comparisons and private settlement.

### 25. Development workflow

Follow the [quick start](README.md#getting-started) from the repository root. The [node guide](client/docs/content/docs/bittensor/operators.mdx) covers continuous operation and the disposable local chain, which also requires Docker.

| Command | Operation |
| --- | --- |
| `uv run alken replay --state .alken/rehearsal` | Run a repeatable two-validator exercise with synthetic prices and separate SQLite stores. |
| `uv run alken-miner run --help` | Inspect continuous miner options, including custom planners. |
| `uv run alken-validator run --help` | Inspect the options for receipts, market snapshots, certificates, settlement and weights. |
| `uv run alken-api --help` | Inspect customer service and operator commands. |
| `make test` | Run protocol, simulator, market and customer tests. |
| `make verify` | Run Python lint and tests, type-check the client workspace and build both sites. |
| `pnpm --filter @alken/docs dev --port 3001` | Preview the documentation alongside the dashboard. |
| `pnpm build:hosting` | Export the website, dashboard and documentation to `.firebase/alken`. |
| `pnpm --filter @alken/web test:customer` | Run the customer browser tests with Chrome, a temporary database and an isolated API. |
| `pnpm test:hosting` | Test sign-in, private schedules and saved links on separate sites using Chrome and the Firebase CLI. |
| `pnpm start` | Serve the built web app. The static documentation is in `client/docs/out`. |

**Compare public results.** Compare the forecast miner (`m2`) with the historical baseline by currency, market and asset type. Add miner IDs after `m2` to restrict the comparison to shared cases.

```sh
curl -fsSL https://alken.web.app/network/status.json | \
  uv run python -m deploy.testnet.value - --miners m2 --breakdown
```

For a [historical replay](client/docs/content/docs/architecture/data.mdx#historical-replay), collect complete operator reports first. To include replay in the customer browser tests, set `ALKEN_REPLAY_ARCHIVE` to an absolute archive path and `ALKEN_REPLAY_DAY` to a completed CAISO day with prior history. The test uses a copy.

**Web configuration.** Firebase Hosting serves the website, sign-in pages, dashboard and documentation at `https://alken.web.app`. The dashboard requests customer data from `https://alken.trydepth.xyz/customer`. The gateway forwards approved requests to the private `/v1` service. The public network snapshot is available separately at `/network/status.json`.

Set `NEXT_PUBLIC_CUSTOMER_ORIGIN` to the gateway origin when building a separately hosted client. For cross-site sessions, set `ALKEN_CROSS_SITE=1` on the gateway and `ALKEN_WEB_ORIGIN` to the exact frontend HTTPS origin without a trailing slash. The browser must accept secure, partitioned HTTP-only cookies. Local development uses a same-origin cookie scoped to `/customer` and forwards requests to `ALKEN_API_ORIGIN` (default `http://127.0.0.1:8080`).

**Password resets and schedule emails.** Set the same `ALKEN_WEB_ORIGIN` on the customer API. Configure `ALKEN_SMTP_HOST`, `ALKEN_SMTP_FROM` (a verified sender address), `ALKEN_SMTP_USER` and `ALKEN_SMTP_PASSWORD` before starting `alken-api serve`. The default `ALKEN_SMTP_PORT` is `587` with STARTTLS. Port `465` uses implicit TLS. Keep credentials in the API service’s secret store.

For [Resend over SMTP](https://resend.com/docs/send-with-smtp), set `ALKEN_SMTP_HOST=smtp.resend.com`, `ALKEN_SMTP_USER=resend` and `ALKEN_SMTP_PASSWORD` to a sending API key. Use an address on your verified domain for `ALKEN_SMTP_FROM`.

The [container deployment](deploy/web/compose.yaml) uses a private Docker network shared with the HTTPS proxy and public results service. `ALKEN_API_SOCKET` selects a Unix socket connected to the registry on loopback. The proxy overwrites `X-Real-IP` before the web server forwards the address for authentication limits. Keep the registry and socket private.

**Private delivery verification.** Run `python -m deploy.testnet.verify_delivery --db /path/to/registry.sqlite --job JOB_ID` on the registry host. The verifier checks the recorded inputs and delivered plan, then recalculates the modeled result using the exact market revisions in the settlement. It reads the adjacent `markets.sqlite` by default. Exit codes are 0 for a verified settlement, 1 while waiting for delivery or settlement, and 2 for an unavailable or inconsistent record.

**Homepage performance chart.** Each point represents one forecast schedule certified by both validators. The win rate counts schedules that beat the historical baseline in their market currency. Ties count in the denominator. A certified scenario without a forecast counts toward coverage only. The browser refreshes the snapshot every minute and shows the last observation time if the feed falls behind.

**Wallet safety.** Wallets live in `~/.bittensor/wallets/`, outside the repo. Keep key files, recovery phrases and local `.env` files out of version control.

---

## Part 6: Safety and fairness

### 26. Threats and defences

Public scoring and customer selection use complementary checks. These controls reduce specific risks and leave some unresolved.

**Miners:**

| Attack | How it would work | Defence |
|---|---|---|
| Copying | Wait for a strong miner's schedules and submit them too | Commit and reveal: hashes are on chain before anyone reveals |
| Replaying another's hash | Post a strong miner's hash, then reveal its schedules once they're public | The hash includes the miner's own hotkey, so a copied hash never matches |
| Selective reveal | Commit, wait for prices, reveal only if the schedule did well | The reveal window closes before any price for the round, or a linked market, is published. A missing reveal contributes a negative score when the hindsight gap is positive |
| Skipping hard rounds | Take part only on days that look easy | A miss costs the available gap and reduces mechanism reliability, even if the gap is zero. Below 95% a miner earns no weight. At or above that threshold, skipping can still cost less than a large loss. |
| Clones | Run one strategy on many hotkeys to multiply its weight | Near-duplicate miners share one miner's weight; each hotkey costs a registration |
| Tuning to one asset | Overfit to a fixed battery at a fixed hub | New random assets every round, drawn from a block hash |
| Gaming the baseline | Submit the baseline or a close variant | Matching baseline profit contributes zero. Small gains and losses count at their full value. |
| Winning on noise | A lucky day in one small market | Public scores aggregate 14 days. Customer selection separately requires sustained improvement after dropping the best day. |
| Breaking the simulator | Charge and discharge at once, or exceed limits | One net value per interval; values clipped to what the asset can do; the benchmark uses the same rules |
| Treating customer assets differently | Spot real customers and give them worse schedules | Public opt-in cases are identifiable. Private records restrict assignments after losses or misses. A public score cannot establish that a worker uses the same strategy in private |
| Repeated assets | Enroll similar public equipment multiple times to influence weights | The signed list establishes inclusion. It cannot prove independent ownership. Each certified scenario affects the public ranking. |

**Near-duplicates.** Two miners are near-duplicates in a round if their schedules differ by less than 1% on average, measured against each asset's size:

```text
d(i,j) = average over scenarios k of:  Σ_t |x_i,k,t − x_j,k,t| Δ  ÷  ( 2 · C_k · Σ_t Δ )
```

For storage, x is executed net battery power and C_k is battery power. For consumers, x is executed load and C_k is maximum load. For a producer, calculate two mean absolute differences over the intervals: executed battery MW divided by twice the battery power rating, and retained generation MW divided by plant capacity. Use the larger difference for that asset. Output-share or battery requests that produce the same physical actions have zero distance. If two miners are near-duplicates in more than half of the window's rounds that both took part in, they're linked. Linked miners form groups, and each group shares its best member's weight equally. Links are transitive. Similar honest strategies may be grouped, and strategies with little overlap can escape detection. The rule limits rewards for similar actions without proving common ownership.

**Validators:**

| Attack | Defence |
|---|---|
| Copying other validators' weights | Commit-reveal on weights: they stay hidden until the chain opens them |
| Lazy or wrong scoring | Replaying verified input revisions and retained submissions allows other validators to check scores. Yuma consensus can clip weights above consensus. |
| Ignoring a miner's reveal | A quorum verifies and retains each batch, and a chain-anchored receipt establishes timeliness. Any signer can supply the bundle and inclusion proof later |
| Using different prices | A quorum certifies the operator revisions, content digests and completeness decision. Validators who cannot reproduce the inputs abstain |

**Outsiders and the owner:**

| Risk | Defence |
|---|---|
| Steering the scenario seed | The seed is the hash of a block 24 hours before the deadline. Producing a block with a chosen hash isn't practical |
| Interrupting reveal delivery | Miners send signed reveals directly to the voting validators. After receipt anchoring, peers can recover the batch from a signer. |
| A market's data feed goes down | Affected results stay pending until validators can certify the inputs or a common source gap. A certified gap voids only the affected scenarios |
| The owner adding fake customer assets | The public list is signed before the round, contains only opt-in assets, and is auditable. Private jobs are excluded from public scores |
| No eligible miner has a positive score | The validator assigns the mechanism’s weight to the owner UID. The chain burns or recycles the corresponding miner incentive according to [the subnet setting](https://www.bittensor.com/docs/guides/mining). |

---

## Part 7: Plan

### 27. Roadmap

[Testnet subnet 713](https://alken.web.app/network) runs day-ahead and real-time scheduling. Each 14-day trial covers 56 rounds and 756 benchmark scenarios across six markets. Check [network activity](https://alken.web.app/network) for participation, matched scores and miner credits. The two validators share a host, so agreement alone cannot establish independent operation.

**Trial voter enrollment.** For subnet 713 registered at block 8,654,677, [the published roster](sdk/src/alken/chain/committee.py) applies to seeds from December 19, 2026 at 22:00 UTC through January 10, 2027 at 22:00 UTC, inclusive. Both enrolled validator hotkeys must hold a permit at the seed. Both must sign. Neither may compete as a miner in these rounds. Other participants remain eligible to mine even if rewards give them a permit. Loss of either designated permit leaves the round pending. Outside this interval the voter set includes all seed-block permits.

The December 16–29 and December 30–January 12 operating windows have separate coverage reports. The same workers continue collecting prices and serving miners during settlement. Each round keeps its original voting set and counts toward its own trial even when quorum is unavailable.

**Measuring improvement.** Compare a miner against the baseline on the same certified cases. Report missing submissions, wins, ties, losses, the median change and the total change after removing the best operating date. Keep currencies separate. Comparing several miners uses their shared cases after the last registration. Benchmark totals cover assets of different sizes and cannot establish savings on a customer’s bill.

**Testnet acceptance criteria.** Mainnet readiness requires all of these checks on testnet.

| Criterion | Target |
|---|---|
| Uptime | 14 consecutive days with all four rounds held every day |
| Coverage | At least 95% of scenarios scored with matching results (719 of 756 for this campaign) |
| Independence | At least 2 validators on separate hosts produce matching scores from the certified inputs |
| Delivery | Replaying each delivered plan ID from its frozen starting inputs reproduces the reported modeled result. Private jobs stay outside public records. |
| Defences | Verify commitment binding, duplicate sharing and penalties for missed reveals against the certified journal |
| Reproducibility | An outsider recomputes the published scores from public data |
| Speed | Each due settlement cohort reaches a certified decision and updates weights within one tempo of its scheduled checkpoint. Report pending cohorts and delays. |

Further work includes comparing delivered schedules with standalone strategies on the same operating days, measuring losses and fallback frequency, and verifying miner credits on chain. Additional markets need complete, repeatable data access.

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
| | Receipt and settlement quorum | Strictly more than two thirds of the voting set fixed at the finalized seed block | Validator code |
| Scoring | Window | 14 days | Validator code |
| | Score contribution on a miss | Minus the gap. Valid plans count their full improvement or loss, including on zero-gap days. | Validator code |
| | Minimum scenarios per group | 10 settled positive-gap scenarios in the mechanism, market and template | Validator code |
| | Minimum gap per pair | At least 1% of the sum of absolute hindsight profits on positive-gap cases | Validator code |
| | Eligibility | A qualifying score, timely valid positive-gap submissions on two distinct operating days and at least 95% reliability within the mechanism | Validator code |
| | Reliability multiplier | Timely valid plans divided by certified cases due across the mechanism in the window | Validator code |
| | Weight exponent | 2 | Validator code |
| | Duplicate threshold | Average difference under 1%, in over half of the shared rounds | Validator code |
| | Benchmark solver | HiGHS, one thread, proven optimal | Validator code |
| | Score rounding | 6 decimal places | Validator code |
| Customer selection | Minimum evidence per group | 95% valid cases and seven valid dates in the 14-day window | Customer service |
| | Ranking verification age at commit | At most one hour | Customer service |
| | Latest valid case’s settlement checkpoint | Less than 48 hours old | Customer service |
| | Downside multiplier | Conservative 2, balanced 1, aggressive 0 | Customer preference |
| | Private history | 30 days per organization, planner hotkey, mechanism, market and template | Customer service |
| | Suspension | Seven days after losses or missed deliveries on two of the last three rated dates | Customer service |
| | Private assignment limits | One outstanding job initially, up to three after three compared dates and ten after seven, subject to performance | Customer service |
| | Reservation expiry | An outcome or 48 hours after the scheduled settlement checkpoint, whichever comes first | Customer service |
| Currency | CAD per US dollar | 1.35 (reviewed each quarter) | Validator code |
| | AUD per US dollar | 1.50 | Validator code |
| | GBP per US dollar | 0.75 | Validator code |
| Subnet | Mechanisms | 2 | Owner, on chain |
| | Miner incentive split | 50% / 50% | Owner, on chain |
| | Tempo | 360 blocks | Owner, on chain |
| | Immunity period | 28,800 blocks | Owner, on chain |
| | Commit-reveal on weights | On, interval 1 tempo | Owner, on chain |
| | Weights rate limit | Network default | Root only |

The currency rates only convert the asset ranges (such as wear cost) into each market's currency. Prices and profits are never converted.

### 29. Glossary

| Term | Meaning |
|---|---|
| Alpha | A subnet’s token. Testnet credits demonstrate the reward process. |
| Archive node | A chain node that keeps all past blocks, used to catch up on missed commitments |
| Baseline | The best plan on the latest complete historical inputs available before commit, replayed on the target day |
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
| Localnet | An isolated Bittensor development chain |
| Mainnet (Finney) | Bittensor's main network, with real TAO |
| Mechanism | A separate competition inside a subnet with its own weights and emission share. Alken has two: day-ahead (0) and real-time (1) |
| Metagraph | The subnet's current state: UIDs, hotkeys, stake, weights and endpoints |
| MW, MWh | Power (a rate) and energy (an amount). Prices are per MWh |
| Near-duplicate | Two miners whose schedules differ by less than 1% on average |
| Missed submission | A missing, late or malformed public answer. It costs the available gap and reduces mechanism reliability |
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
| Tempo | A subnet epoch measured in blocks. Alken targets 360 blocks, about 72 minutes. |
| Testnet | Bittensor's test network, with free test TAO |
| UID | A hotkey's slot number on a subnet |
| Validator permit | The permission recorded on chain to participate as a validator |
| Void | A scenario excluded for everyone by a certified settlement decision |
| Wear cost | A charge per MWh discharged, standing in for battery ageing |
| Weights | A validator's scores for every miner, which decide how rewards are split |
| Yuma consensus | Bittensor's method for combining validators' weights by stake and paying out |

### 30. Sources

- **Alken docs:** [alken.web.app/docs](https://alken.web.app/docs). Every figure in this file is sourced on the [Sources page](https://alken.web.app/docs/reference/sources).
- **Market data:** [ERCOT](https://www.ercot.com), [CAISO](https://www.caiso.com), [PJM Data Miner 2](https://dataminer2.pjm.com), [MISO](https://www.misoenergy.org), [SPP](https://www.spp.org), [NYISO](https://www.nyiso.com), [ISO-NE](https://www.iso-ne.com), [IESO](https://www.ieso.ca), [AEMO (NEM and WEM)](https://www.aemo.com.au), [Elexon BMRS (GB)](https://bmrs.elexon.co.uk)
- **Bittensor:** [Bittensor documentation](https://docs.learnbittensor.org)
- **Tools:** [HiGHS](https://highs.dev), [uv](https://docs.astral.sh/uv/), [Fumadocs](https://fumadocs.dev)

The market map uses [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/) outlines from [World Atlas](https://github.com/topojson/world-atlas) and [regional boundaries](https://github.com/nvkelso/natural-earth-vector/tree/master/geojson). Highlights locate participating price hubs and zones within geographic regions. They do not trace each operator’s full service territory. Flags come from [flag-icons](https://github.com/lipis/flag-icons) under the [MIT license](client/web/public/coverage/flags-license.txt).
