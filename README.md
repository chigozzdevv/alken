# <img src="client/docs/public/favicon.svg" width="36" height="36" align="absmiddle" alt=""> Alken

A Bittensor subnet for electricity price forecasting and scheduling.

[Website](https://alken.web.app/) · [Dashboard](https://alken.web.app/dashboard) · [Documentation](https://alken.web.app/docs) · [Live network](https://alken.web.app/network)

## Overview

A data center can charge its battery during cheaper hours and use that energy when prices rise. The challenge is choosing those hours before tomorrow’s prices are known.

Alken turns forecasts into daily schedules for batteries, renewable power plants with storage and flexible loads. Operators set equipment limits, review the plan and decide whether to follow it.

## Demo

[![Watch the Alken demo on YouTube](.github/alken.jpg)](https://youtu.be/1n1BfGpfuRA)

[Watch on YouTube](https://youtu.be/1n1BfGpfuRA) · [View the Ontario benchmark](https://alken.web.app/network?scenario=2026-12-24/day-ahead-1/ieso/02)

Six miners submitted plans for a simulated 5 MW / 10 MWh battery. Validators replayed them at Ontario’s published prices for December 24, 2026. After battery wear, the best plan earned **CA$35.67 more** in modeled profit than the baseline.

| Historical baseline | Best submitted plan | Best possible in hindsight |
| ---: | ---: | ---: |
| CA$39.77 | CA$75.44 | CA$75.49 |

## How it works

**Miners** compete on the same public scenarios. They commit to schedules on Bittensor before prices are known, then reveal their plans. **Validators** check each plan against its commitment and the asset’s limits before scoring it at published prices.

![Miners commit to schedules on Bittensor. Validators use market data to score plans, publish results and submit weights.](.github/subnet.svg)

**Operators** request one-time or recurring schedules through the [dashboard](https://alken.web.app/dashboard) or [API](https://alken.web.app/docs/architecture/api). Requests are private by default. Alken can select an approved planner based on reliability, returns and risk of loss in similar cases. It sends no bids or equipment commands.

## Market coverage

Alken supports day-ahead and real-time scheduling in the United States (CAISO and MISO) and Canada (IESO). It also supports real-time scheduling in the United Kingdom (GB) and Australia (NEM and WEM).

All [six markets](https://alken.web.app/docs/solution/markets) support batteries and flexible loads. CAISO also supports solar and wind plants with storage.

## Incentive mechanism

Validators [score miners](alken.md#12-scoring) on the share of available profit they capture above a historical baseline. In the Ontario example, the best feasible plan in hindsight could improve on the baseline by CA$35.72. The top submission captured CA$35.67.

Losses count in full. Missed submissions carry a penalty and reduce reliability. Miners need at least 95% timely, valid submissions to qualify for [rewards](alken.md#13-weights-and-rewards). Day-ahead and real-time scheduling split miner rewards equally.

## Network

Alken runs on **Bittensor testnet, Subnet 713**. Four daily rounds cover 54 benchmark scenarios.

[Network activity](https://alken.web.app/network) · [Miner leaderboard](https://alken.web.app/network#leaderboard) · [Scenario results](https://alken.web.app/network#evaluations) · [Testnet data](https://alken.web.app/network/status.json)

## Getting started

Use Python 3.13, [uv](https://docs.astral.sh/uv/), Node.js 20.9+ and pnpm 12. Start the API from the repository root.

```sh
uv sync --all-packages --locked
pnpm install --frozen-lockfile
mkdir -p .alken
uv run alken-api --db .alken/customers.sqlite serve --archive .alken/prices.sqlite
```

In a second terminal, run `pnpm dev` from the same directory. [Create a local account](http://localhost:3000/signup) and register an asset.

A new installation has no price history or planners. [Collect market data](https://alken.web.app/docs/architecture/data#historical-replay) to replay a past day or [connect a planner](https://alken.web.app/docs/bittensor/operators#private-assignments) for private scheduling.

## Repository structure

| Directory | Contents |
| --- | --- |
| [client](client/) | Website, dashboard, shared UI and documentation |
| [server](server/) | Customer API, scheduling and settlement |
| [subnet](subnet/) | [Miner](subnet/miner/) and [validator](subnet/validator/) services |
| [sdk](sdk/) | Market adapters, simulation, scoring and Bittensor integration |
| [deploy](deploy/) | Local chain, testnet and website deployment |
| [tests](tests/) | Protocol, market and simulation tests |

## Development

Run `make test` for the Python test suite, including the [API tests](server/tests/). Use `make verify` to include linting, type checks and both site builds.

[Run a miner](https://alken.web.app/docs/bittensor/operators#run-a-miner) · [Run a validator](https://alken.web.app/docs/bittensor/operators#run-a-validator) · [Local chain](https://alken.web.app/docs/bittensor/operators#local-chain) · [Protocol and economics](alken.md)

## License

[MIT](LICENSE) © 2026 Ukpaa Chigozie
