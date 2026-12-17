# Alken

Alken runs a competition to schedule batteries, renewable plants with batteries, and flexible loads. A miner submits a plan before prices are known. Validators check that it arrived on time, replay the executable plan against official market data and measure its improvement over a historical baseline. The result is a separate ranking for each market, asset type and mechanism. The [ranking rule](alken.md#12-scoring) counts every accepted plan’s full gain or loss. Missed submissions cost the available improvement and reduce reliability. A miner needs at least 95% timely valid submissions across a mechanism to receive weight in it.

[Private delivery](server/README.md#authorize-automatic-private-delivery) lets an operator approve planners once per asset and mechanism. The service checks public results and the organization’s private outcomes. It caps concurrent assignments and suspends a planner after repeated losses or missed deliveries. When none qualifies, the service prepares a feasible baseline or reports why delivery is unavailable. Public enrollment requires separate consent.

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

The replay compares a reference miner, a price-based planner, a copied commitment, a duplicate planner and a late reveal. Two local signing identities independently reconstruct results. Use `--days 4` on both commands for a rolling comparison. Add `--rank-only` with the same `--day` and `--days` to verify both journals and recalculate scores and weights from the original enrollment date. Use a fresh state directory if the archive or test window changes. Incomplete runs exit with status 1 and identify missing scenarios. Keep these records separate from chain data. See [validator operation](subnet/validator/README.md) for the network worker.

The December 9–12 rehearsal matched 201 of 216 scheduled scenarios across the two journals. On December 10, WEM returned 283 of 288 intervals, the MISO real-time report was unavailable and three NEM storage proofs exceeded the 25-second solve budget. The other three days each matched 54 of 54. The forecast and its duplicate split the day-ahead weight equally. The real-time mechanism assigned weight to the owner because no eligible strategy beat the baseline. This was an offline computation with no token transfers.

## Run a synthetic unit exercise

Install [uv](https://docs.astral.sh/uv/) and run these commands from the repository root. The workspace uses Python 3.13.

```sh
uv sync --locked
uv run alken replay --state .alken/rehearsal
```

The replay uses synthetic prices, two independently signing validators, and three miners. One miner follows the forecast, one submits an idle plan, and one misses the deadline. The validators retain their receipts, certified inputs and results in separate SQLite databases. After two operating days and ten battery cases, the resulting weights are 80%, 20% and 0%. Running the command again verifies the same records after restart. The [dispatch tests](tests/test_asset_engine.py) also check the 24-hour Texas battery schedule and its exact profit.

### Test a customer load against yesterday’s MISO prices

The [customer API](server/README.md#test-yesterdays-load) compares your usual load with a schedule planned using day-ahead prices. Both schedules use the same daily energy and are priced at yesterday’s five-minute wholesale prices. The server reads archived reports and keeps your readings out of the customer database.

To populate the server’s archive, set `DAY` to yesterday’s MISO operating date (UTC−05:00) and select the customer’s hub. To use [MISO Data Exchange](https://data-exchange.misoenergy.org/product#product=pricing-api), put `MISO_API_PRICING_SUBSCRIPTION_KEY` in the Git-ignored root `.env`. Omit `--env-file .env` to use public reports.

```sh
for product in day-ahead real-time; do
  uv run --env-file .env alken fetch --market miso --location ILLINOIS.HUB \
    --mechanism "$product" --day "$DAY" --archive markets.sqlite
done
```

Start the [customer service](server/README.md) with the same archive. Use an authenticated `GET /v1/replay` to check the date and hubs, then submit the load and limits to `POST /v1/replay`.

### Check one battery with two local validators

For an engineering check with a MISO API key in the root `.env`, run either command.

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

Run `make test` to check dispatch, settlement, validator recovery and the customer API. If a scenario exceeds the proof budget, settlement keeps that scenario pending and preserves completed results on retry.

Use `alken-validator run --help` for continuous operation with individual scenario certificates. The legacy `alken-validator follow` command handles a single settlement group. Point each validator at its own state and market archive, the frozen public asset list, and a shared or synchronized vote directory. After the checkpoint each node rebuilds the expected manifest, exchanges verifiable votes, anchors the proposal or certificate when due, and records the proven result. This command uses the configured validator wallet for on-chain anchors. Receipt and price snapshots must be collected by their earlier deadlines.

The customer service records the asset's starting state and the issued plan ID. It uses the same dispatch model for delivery and subsequent simulated cashflows. The public leaderboard and score window exclude private assignments. For public nodes, operators provide a Bittensor RPC endpoint, registered identities, seed-block validator permits and HTTPS for peer traffic.

## Local-chain verification

Two validators on a disposable local Subtensor independently verified a miner commitment, a timely reveal receipt, a market snapshot and a settlement certificate. A fresh payout run used synthetic scoring history and a miner registered with its own coldkey. All four encrypted weight submissions revealed at block 365. At finalized block 371 the miner’s staked balance had risen from zero to 41.000228800 local alpha. See the [local reward evidence](deploy/localnet/README.md).

Alken registered on **Bittensor public testnet as subnet 713** at finalized block 8,654,677 on December 13, 2026. Emissions began at block 8,656,729. Two validators and five miner identities share one host for the [14-day hackathon run](deploy/testnet/README.md). [Follow live testnet evaluations](https://alken.144-91-113-54.sslip.io/). Public payouts and the separate-host acceptance criterion still require verification.

## Project and checks

- [Protocol and economics](alken.md)
- [Shared simulator, scoring, market adapters and protocol](sdk/src/alken/)
- [Miner setup and continuous operation](subnet/miner/README.md) and [validator commands](subnet/validator/src/validator/)
- [Customer API](server/), [local-chain exercise](deploy/localnet/) and [public testnet trial](deploy/testnet/README.md)
- [Website, customer workspace and network dashboard](client/README.md)
- [Documentation site](client/docs/) and [published design](https://aiken-hq.web.app/docs)

Run `make test` for the Python suites. After `pnpm install --frozen-lockfile`, `make verify` also checks and builds both sites. Use `pnpm dev` for the web client and `pnpm dev:docs` for documentation. Keep credentials, private operating inputs and wallet files outside source control.
