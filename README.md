# Alken

Alken is a Bittensor subnet for electricity scheduling. Miners commit schedules for batteries, renewable plants with storage and flexible loads before market prices are known. Validators check operating limits and use published prices to [score each plan’s gain or loss](alken.md#12-scoring) against a historical baseline.

[Website](https://alken.web.app/) · [Customer workspace](https://alken.web.app/dashboard) · [Documentation](https://alken.web.app/docs) · [Protocol and economics](alken.md) · [Live leaderboard](https://alken.web.app/network#leaderboard) · [Testnet data](https://alken.web.app/network/status.json)

## Run locally

Install [uv](https://docs.astral.sh/uv/), Python 3.13, Node.js and pnpm 12. From the repository root, start the customer API.

```sh
uv sync --all-packages --locked
pnpm install --frozen-lockfile
mkdir -p .alken
uv run alken-api --db .alken/customers.sqlite serve --archive .alken/prices.sqlite
```

In a second terminal, run `pnpm dev` and [create an account](http://localhost:3000/signup). Register an asset, choose its market and set its operating limits. Schedules are private by default.

A fresh installation has no assigned planners or price history. Follow the [customer API guide](client/docs/content/docs/architecture/api.mdx) to connect planners or [collect market data](client/docs/content/docs/architecture/data.mdx#historical-replay) to test a past day. Alken sends no market bids or equipment commands.

## Testnet

Subnet **713** runs 54 benchmark scenarios per day across four rounds in CAISO, MISO, IESO, GB, NEM and WEM. Day-ahead and real-time competitions each receive half the miner incentives. The [testnet trial](client/docs/content/docs/roadmap.mdx) measures agreement across 14 operating days. [Voter enrollment](sdk/src/alken/chain/committee.py) determines who can certify each round. See [network activity](https://alken.web.app/network) for current participation and coverage.

Compare the forecast miner with the baseline by currency, market and asset type. Add miner IDs after `m2` to compare only shared cases after registration.

```sh
curl -fsSL https://alken.web.app/network/status.json | uv run python -m deploy.testnet.value - --miners m2 --breakdown
```

## Development

| Task | Where to start |
| --- | --- |
| Run a miner or validator | [Node setup and local chain](client/docs/content/docs/bittensor/operators.mdx) |
| Find the SDK, services and client | [Repository layout](alken.md#20-folder-structure) |
| Run checks | `make test` for Python tests or `make verify` to include lint, type checks and both site builds |
| Build the public website and docs together | `pnpm build:hosting` exports the Firebase site to `.firebase/alken` |
| Preview the docs alongside the app | `pnpm --filter @alken/docs dev --port 3001` |

Keep credentials, wallet keys and private asset data out of version control.
