# Alken

Alken is a Bittensor subnet that turns electricity price forecasts into daily schedules. It helps data centers, battery operators and power producers decide when to use, store or sell electricity.

[Watch the demo](https://youtu.be/1n1BfGpfuRA) · [Open Alken](https://alken.web.app/) · [Live network](https://alken.web.app/network) · [Documentation](https://alken.web.app/docs)

[![Watch the Alken demo on YouTube](.github/alken.jpg)](https://youtu.be/1n1BfGpfuRA)

## From forecast to schedule

Register an asset in the [dashboard](https://alken.web.app/dashboard) or via the [API](https://alken.web.app/docs/architecture/api). Set its limits and request a one-time or recurring schedule. For a battery, the plan shows when to charge, discharge or hold.

Requests are private by default. Alken can choose an approved planner based on reliability, returns and risk of loss for similar assets in your market. You decide whether to follow the plan. Alken sends no bids or equipment commands.

### Ontario battery benchmark

In the [December 24, 2026 day-ahead round](https://alken.web.app/network?scenario=2026-12-24/day-ahead-1/ieso/02), six miners submitted plans for a simulated 5 MW / 10 MWh battery. Both validators replayed the plans at Ontario’s published prices. After battery wear, the best plan earned **CA$35.67 more** in modeled profit than the baseline.

| Historical baseline | Best submitted plan | Best possible in hindsight |
| ---: | ---: | ---: |
| CA$39.77 | CA$75.44 | CA$75.49 |

## How the subnet works

Miners commit to schedules on Bittensor before prices are known. Validators check each revealed plan against its commitment and the asset’s limits. They then replay it at published prices and [score its gain or loss](alken.md#12-scoring) against a historical baseline.

```mermaid
flowchart LR
    M[Miners] -->|Commitments| B[Bittensor]
    M -->|Schedules| V[Validators]
    P[Market operators] -->|Prices and generation| V
    V -->|Weights| B
    V -->|Scores| L[Leaderboard]
```

Public scores and reliability determine [miner weights](alken.md#13-weights-and-rewards). Day-ahead and real-time scheduling split rewards equally. Private results stay off the [leaderboard](https://alken.web.app/network#leaderboard).

### Market coverage

**Subnet 713** on Bittensor testnet schedules 54 benchmark scenarios across four daily rounds. It covers CAISO and MISO in the United States, IESO in Canada, GB in the United Kingdom, and NEM and WEM in Australia.

All [six markets](https://alken.web.app/docs/solution/markets) support batteries and flexible loads. CAISO also supports solar and wind plants with storage.

## Run locally

Use Python 3.13, [uv](https://docs.astral.sh/uv/), Node.js 20.9+ and pnpm 12. Start the API from the repository root.

```sh
uv sync --all-packages --locked
pnpm install --frozen-lockfile
mkdir -p .alken
uv run alken-api --db .alken/customers.sqlite serve --archive .alken/prices.sqlite
```

In a second terminal, run `pnpm dev` from the same directory. [Create a local account](http://localhost:3000/signup) and register an asset.

Local installations start without price history or planners. [Collect market data](https://alken.web.app/docs/architecture/data#historical-replay) to replay a past day, or [connect a planner](https://alken.web.app/docs/bittensor/operators#private-assignments) for private scheduling.

## Development

| Directory | Contents |
| --- | --- |
| [client](client/) | Website, dashboard, shared UI and documentation |
| [server](server/) | Customer API, scheduling and settlement |
| [subnet](subnet/) | [Miner](subnet/miner/) and [validator](subnet/validator/) services |
| [sdk](sdk/src/alken/) | Market adapters, simulation, scoring and Bittensor integration |
| [deploy](deploy/) | Local chain, testnet and website deployment |
| [tests](tests/) | Protocol, market and simulation tests |

Run `make test` for Python tests, including the [API tests](server/tests/). Use `make verify` to include linting, type checks and both site builds.

<details>
<summary>Compare miner performance on the public testnet</summary>

Compare the forecast miner (`m2`) with the baseline by currency, market and asset type using the [testnet snapshot](https://alken.web.app/network/status.json). Add miner IDs after `m2` to compare shared cases only.

```sh
curl -fsSL https://alken.web.app/network/status.json | \
  uv run python -m deploy.testnet.value - --miners m2 --breakdown
```

</details>

<details>
<summary>Preview the docs and build the website</summary>

Run `pnpm --filter @alken/docs dev --port 3001` alongside the dashboard. Use `pnpm build:hosting` to export the website, dashboard and docs to `.firebase/alken`.

</details>

Keep credentials, wallet keys and private asset data out of version control.

---

[Run a miner or validator](https://alken.web.app/docs/bittensor/operators) · [Protocol and economics](alken.md) · [MIT license](LICENSE)
