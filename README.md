# Alken

Alken runs a competition to schedule batteries, renewable plants with batteries, and flexible loads. A miner submits a plan before prices are known. Validators check that it arrived on time, replay the executable plan against official market data and measure its improvement over a historical baseline. The result is a separate ranking for each market, asset type and mechanism. Customers can request a private plan or explicitly enroll an asset in a public round.

[Live miner leaderboard](https://alken.144-91-113-54.sslip.io/#leaderboard) · [Finalized testnet snapshot](https://alken.144-91-113-54.sslip.io/status.json)

## Six-market hackathon competition

Each operating day has 54 generated scenarios and any public customer opt-ins. The four rounds share three UTC deadlines. The commitment times on the preceding day are 08:00 for IESO day-ahead, 13:00 for CAISO and MISO day-ahead, 13:00 for NEM and WEM real-time, and 22:00 for GB, CAISO, MISO and IESO real-time. The two 13:00 rounds share a commitment. The other five adapters remain available for independent feed checks.

### Replay real operator reports

```sh
uv sync --all-packages --frozen
uv run python -m alken.markets.collect --archive .alken/prices.sqlite --through "$DAY" --days 1
uv run python -m alken.competition --archive .alken/prices.sqlite --day "$DAY" --state ".alken/history/$DAY"
```

Use a completed ISO date for `DAY`. The collector saves full operator reports, their normalized rows and prior observations. Re-run it for missing days. Some providers only retain recent preliminary reports. Add `--miso-week YYYY-MM-DD` to import MISO’s weekly final report by publication date. The December 7 report covers November 23–29, 2026. A historical replay can use later revisions, so it cannot establish that data arrived on time.

The replay compares a reference miner, a price-based planner, a copied commitment, a duplicate planner and a late reveal. Two local signing identities independently reconstruct results. Use `--days 4` on both commands for a rolling comparison. Add `--rank-only` with the same `--day` and `--days` to verify both journals and recalculate scores and weights from the original enrollment date. Use a fresh state directory if the archive or test window changes. Incomplete runs exit with status 1 and identify missing scenarios. Keep these records separate from chain data. See [validator operation](apps/validator/README.md) for the network worker.

The December 9–12 rehearsal matched 201 of 216 scheduled scenarios across the two journals. On December 10, WEM returned 283 of 288 intervals, the MISO real-time report was unavailable and three NEM storage proofs exceeded the 25-second solve budget. The other three days each matched 54 of 54. The forecast and its duplicate split the day-ahead weight equally. The real-time mechanism assigned weight to the owner because no eligible strategy beat the baseline. This was an offline computation with no token transfers.

## Run a synthetic unit exercise

Install [uv](https://docs.astral.sh/uv/) and run these commands from the repository root. The workspace uses Python 3.13.

```sh
uv sync --locked
uv run alken replay --state .alken/rehearsal
```

The replay uses synthetic prices, two independently signing validators, and three miners. One miner follows the forecast, one submits an idle plan, and one misses the deadline. The validators retain their receipts, certified inputs and results in separate SQLite databases. After two operating days and ten battery cases, the resulting weights are 80%, 20% and 0%. Running the command again verifies the same records after restart. The executable 24-hour Texas example can also be checked independently with `uv run examples/verify_storage_benchmark.py`.

### Test a customer load against yesterday’s MISO prices

After `uv sync --locked`, put your [MISO Pricing API](https://data-exchange.misoenergy.org/product#product=pricing-api) key in the Git-ignored root `.env` as `MISO_API_PRICING_SUBSCRIPTION_KEY`. Use a connection that can reach MISO Data Exchange.

Start the local customer preview with `make preview` and open [Test your load](http://127.0.0.1:8796/). Choose your MISO hub, enter a steady load or paste meter readings in kW, set your operating limits and select **Run replay**. The chart and CSV compare the same daily energy under your usual schedule and a plan made with day-ahead prices. Both use yesterday’s five-minute wholesale prices for the cost calculation.

The preview runs on demand. It stores market reports locally and leaves your readings out of the customer database. See the [customer guide](apps/api/README.md#test-yesterdays-load) for assumptions and authenticated API access.

### Check one battery with two local validators

For an engineering check using the same MISO key, run either command.

```sh
make replay-yesterday
uv run --env-file .env alken replay --day 2026-12-11
```

The first command chooses yesterday in MISO's fixed Eastern Standard Time (UTC−05:00). The second selects a completed operating day. Both commands run a local battery backtest at `ILLINOIS.HUB` and stop if a required report is missing. The flags leave live validator journals and on-chain weights untouched.

The day-ahead strategy plans from 24 hourly prices. Two local validators score that plan and an idle battery against 288 five-minute prices. The baseline uses the complete operating day two days earlier because the preceding day is still in progress at the real-time commit deadline. The hindsight result is the best feasible profit with perfect information. Dollar amounts are rounded for display after scoring.

The reports are current historical editions. They may contain corrections made after the original deadline. The battery, miner submissions and validator signatures are local test inputs. Each run prints the price digests and saves a summary in `.alken/rehearsal/miso/<day>/<input-digest>/result.json`. New price revisions get separate evidence directories.

## Work with market data

```sh
uv run alken fetch --market gb --mechanism real-time --day 2026-03-29
uv run alken fetch --market nem --location NSW1 --mechanism real-time --day 2026-06-30
uv run alken fetch --market caiso --series solar --mechanism day-ahead --day 2026-06-30
```

Each download records its source, original report digest and normalized interval digest in a local archive. The British example has 46 half-hours because the clocks moved forward that day. A late observation of an overwritten feed cannot establish an earlier price revision. Validators sign the observed digest and anchor it by the applicable cutoff. A missing local copy of an already certified digest keeps settlement pending until the validator recovers it.

The adapters cover ERCOT, CAISO, PJM, MISO, SPP, NYISO, ISO-NE, IESO, NEM, WEM and GB. Regional renewable data is supported for ERCOT and CAISO. PJM reads `PJM_API_KEY`. ERCOT's registered API reads `ERCOT_API_USERNAME`, `ERCOT_API_PASSWORD` and `ERCOT_PUBLIC_API_SUBSCRIPTION_KEY`. When `MISO_API_PRICING_SUBSCRIPTION_KEY` is set, completed MISO days try Data Exchange first. An access denial falls back to complete public operator reports. Some operators restrict the network location or limit historical availability. Original market reports remain in the validator's archive.

## Run the services

| Command | Purpose |
| --- | --- |
| `uv run alken scenarios --round YYYY-MM-DD/day-ahead-1 --seed HEX` | Derive the public scenarios from the finalized seed. Use `--public-assets FILE --owner SS58` to include the verified opt-in list. |
| `uv run alken plan --scenarios FILE --history FILE` | Build public reference schedules from prior market history. Each scenario ID maps to an object containing `start`, `available_at`, `prices` and, for producers, scaled `generation`. Both timestamps include UTC offsets. Use `--archive FILE` in place of `--history FILE` to select prior observations automatically. |
| `uv run alken-miner --help` | Run the reference miner continuously or prepare, commit, serve and transmit public reveals individually. |
| `uv run alken-validator --help` | Recover receipts, sign snapshots, certify inputs, settle public scenarios and compute mechanism weights. |
| `uv run alken-api --help` | Run the private customer service, manage customer and planner access, and publish verified rankings. |

Run `uv run examples/time_realtime_benchmarks.py --seconds 90` to reproduce the synthetic 288-interval California test. In one local run, storage hindsight and baseline took 0.6 and 0.7 seconds, the solar hybrid took 1.0 and 1.4 seconds, and the factory took 0.9 and 2.8 seconds. Every result passed exact optimality and settlement replay checks. Settlement keeps a scenario pending if its proof exceeds the budget and preserves completed scenario replays on retry.

Use `alken-validator run --help` for continuous operation with individual scenario certificates. The legacy `alken-validator follow` command handles a single settlement group. Point each validator at its own state and market archive, the frozen public asset list, and a shared or synchronized vote directory. After the checkpoint each node rebuilds the expected manifest, exchanges verifiable votes, anchors the proposal or certificate when due, and records the proven result. This command uses the configured validator wallet for on-chain anchors. Receipt and price snapshots must be collected by their earlier deadlines.

The customer service records the asset's starting state and the issued plan ID. It uses the same dispatch model for delivery and subsequent simulated cashflows. The public leaderboard and score window exclude private assignments. For public nodes, operators provide a Bittensor RPC endpoint, registered identities, seed-block validator permits and HTTPS for peer traffic.

## Local-chain verification

Two validators on a disposable local Subtensor independently verified a miner commitment, a timely reveal receipt, a market snapshot and a settlement certificate. A fresh payout run used synthetic scoring history and a miner registered with its own coldkey. All four encrypted weight submissions revealed at block 365. At finalized block 371 the miner’s staked balance had risen from zero to 41.000228800 local alpha. See the [local reward evidence](deploy/localnet/README.md).

Alken registered on **Bittensor public testnet as subnet 713** at finalized block 8,654,677 on December 13, 2026. Emissions began at block 8,656,729. Two validators and five miner identities share one host for the [14-day hackathon run](deploy/testnet/README.md). [Follow live testnet evaluations](https://alken.144-91-113-54.sslip.io/). Public payouts and the separate-host acceptance criterion still require verification.

## Project and checks

- [Protocol and economics](alken.md)
- [Shared simulator, scoring, market adapters and protocol](packages/alken/src/alken/)
- [Miner setup and continuous operation](apps/miner/README.md) and [validator commands](apps/validator/src/validator/)
- [Customer API](apps/api/), [local-chain exercise](deploy/localnet/) and [public testnet trial](deploy/testnet/README.md)
- [Documentation site](apps/docs/) and [published design](https://aiken-hq.web.app/docs)

Run `make test` for the Python suites. With pnpm installed, `pnpm install --frozen-lockfile` and `make verify` also check and build the documentation site. `pnpm dev` starts the local site. Credentials, private operating inputs and wallet files belong outside source control.
