# Alken

Alken runs a competition to schedule batteries, renewable plants with batteries, and flexible loads. A miner submits a plan before prices are known. Validators check that it arrived on time, replay the executable plan against official market data and measure its improvement over a historical baseline. The result is a separate ranking for each market, asset type and mechanism. Customers can request a private plan or explicitly enroll an asset in a public round.

## Run a round locally

Install [uv](https://docs.astral.sh/uv/) and run these commands from the repository root. The workspace uses Python 3.13.

```sh
uv sync --locked
uv run alken replay --state .alken/rehearsal
```

The replay uses synthetic prices, two independently signing validators, and three miners. One miner follows the forecast, one submits an idle plan, and one misses the deadline. The validators retain their receipts, certified inputs and results in separate SQLite databases. After two operating days and ten battery cases, the resulting weights are 80%, 20% and 0%. Running the command again verifies the same records after restart. The executable 24-hour Texas example can also be checked independently with `uv run examples/verify_storage_benchmark.py`.

## Work with market data

```sh
uv run alken fetch --market gb --mechanism real-time --day 2026-03-29
uv run alken fetch --market nem --location NSW1 --mechanism real-time --day 2026-06-30
uv run alken fetch --market caiso --series solar --mechanism day-ahead --day 2026-06-30
```

Each download records its source, original report digest and normalized interval digest in a local archive. The British example has 46 half-hours because the clocks moved forward that day. A late observation of an overwritten feed cannot establish an earlier price revision. Validators sign the observed digest and anchor it by the applicable cutoff. A missing local copy of an already certified digest keeps settlement pending until the validator recovers it.

The adapters cover ERCOT, CAISO, PJM, MISO, SPP, NYISO, ISO-NE, IESO, NEM, WEM and GB. Regional renewable data is supported for ERCOT and CAISO. PJM reads `PJM_API_KEY`. ERCOT's registered API reads `ERCOT_API_USERNAME`, `ERCOT_API_PASSWORD` and `ERCOT_PUBLIC_API_SUBSCRIPTION_KEY`. Some operators restrict the network location or limit historical availability. Original market reports remain in the validator's archive.

## Run the services

| Command | Purpose |
| --- | --- |
| `uv run alken scenarios --round YYYY-MM-DD/day-ahead-1 --seed HEX` | Derive the public scenarios from the finalized seed. Use `--public-assets FILE --owner SS58` to include the verified opt-in list. |
| `uv run alken plan --scenarios FILE --history FILE` | Build public reference schedules from prior market history. Each scenario ID maps to an object containing `start`, `available_at`, `prices` and, for producers, scaled `generation`. Both timestamps include UTC offsets. Use `--archive FILE` in place of `--history FILE` to select prior observations automatically. |
| `uv run alken-miner --help` | Run the reference miner continuously or prepare, commit, serve and transmit public reveals individually. |
| `uv run alken-validator --help` | Recover receipts, sign snapshots, certify inputs, settle public scenarios and compute mechanism weights. |
| `uv run alken-api --help` | Run the private customer service, manage customer and planner access, and publish verified rankings. |

To measure solver throughput on a reproducible five-minute market day, run `uv run examples/time_realtime_benchmarks.py --seconds 30`. In that 288-interval fixture the factory plans passed independent exact checks within 30 seconds. The storage and solar hybrid baseline and hindsight remained pending at both the 30-second and 90-second budgets. Settlement retains completed scenario replays and allows a larger proof budget on retry.

For a settlement group, `alken-validator follow --help` lists the options for a supervised validator. Point each validator at its own state and market archive, the frozen public asset list, and a shared or synchronized vote directory. After the checkpoint each node rebuilds the expected manifest, exchanges verifiable votes, anchors the proposal or certificate when due, and records the proven result. This command uses the configured validator wallet for on-chain anchors. Receipt and price snapshots must be collected by their earlier deadlines.

The customer service records the asset's starting state and the issued plan ID. It uses the same dispatch model for delivery and subsequent simulated cashflows. The public leaderboard and score window exclude private assignments. For public nodes, operators provide a Bittensor RPC endpoint, registered identities, seed-block validator permits and HTTPS for peer traffic.

## Local-chain verification

Two validators on a disposable local Subtensor independently verified a miner commitment, a timely reveal receipt, a market snapshot and a settlement certificate. Both submitted encrypted weights on both mechanisms. Their active weight rows remained empty after five local epochs while the node logged rate-limited drand requests. The measured flags, dates and finalized transactions are in the [local-chain runbook](deploy/localnet/README.md). The public testnet and mainnet have separate deployment requirements.

## Project and checks

- [Protocol and economics](alken.md)
- [Shared simulator, scoring, market adapters and protocol](packages/alken/src/alken/)
- [Miner setup and continuous operation](apps/miner/README.md) and [validator commands](apps/validator/src/validator/)
- [Customer API](apps/api/), [local-chain exercise](deploy/localnet/) and [public testnet trial](deploy/testnet/README.md)
- [Documentation site](apps/docs/) and [published design](https://aiken-hq.web.app/docs)

Run `make test` for the Python suites. With pnpm installed, `pnpm install --frozen-lockfile` and `make verify` also check and build the documentation site. `pnpm dev` starts the local site. Credentials, private operating inputs and wallet files belong outside source control.
