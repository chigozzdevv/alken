# Alken client

| Folder | Purpose |
| --- | --- |
| [web](web/) | Public website, market coverage and authenticated customer workspace |
| [web/public/network](web/public/network/) | Testnet results, evidence and leaderboard. Can also be served as a static site alongside `status.json`. |
| [docs](docs/) | Documentation and its static search index |
| [ui](ui/) | Shared Alken logo |

## Run locally

From the repository root, start a separate customer database and market archive.

```sh
pnpm install --frozen-lockfile
uv sync --locked
mkdir -p .alken
uv run alken-api --db .alken/customers.sqlite serve --archive .alken/prices.sqlite
```

In another terminal run `pnpm dev` and open [Alken](http://localhost:3000). Use `pnpm dev:docs` for documentation, or `pnpm --filter @alken/docs dev --port 3001` to run both at once.

Create an account, register an asset and request a schedule. Public participation requires explicit consent. The customer service processes recurring rules and can prepare and settle plans from its archive. A new database has no assigned planners. Connecting to the public results feed does not route customer jobs to testnet miners.

For market prices and **Test a past day**, point `--archive` at a local copy of a populated operator archive. The requested operating day and sufficient prior history must be available. A replay creates no scheduling job.

## Configuration

| Variable | When | Default |
| --- | --- | --- |
| `ALKEN_API_ORIGIN` | Server runtime | `http://127.0.0.1:8080` |
| `ALKEN_WEB_ORIGIN` | Build and runtime | Request origin for writes and `http://localhost:3000` for metadata |
| `ALKEN_NETWORK_ORIGIN` | Build | `https://alken.144-91-113-54.sslip.io` |
| `NEXT_PUBLIC_DOCS_URL` | Build | `https://aiken-hq.web.app/docs` |

Set the web origin to the exact public HTTPS origin without a trailing slash when using a reverse proxy. The web server forwards requests under `/customer` to the Python service under `/v1`. Session tokens stay in an HTTP-only cookie scoped to `/customer`. The network page reads `/network/status.json` from the configured public feed.

## Verification

Run `pnpm typecheck` and `pnpm build` from the root. Use `pnpm start` to serve the built web client. The static docs build goes to `client/docs/out`.

Run browser tests against an isolated local service. They create accounts, assets and jobs. With Chrome installed, set the port to match the running web client and use a CAISO day-ahead date in your archive.

```sh
ALKEN_TEST_PORT=3000 ALKEN_REPLAY_DAY=2026-12-12 pnpm --filter @alken/web test
```

Omit `ALKEN_REPLAY_DAY` to skip the archive-dependent test.

The globe uses [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/) land and country outlines from [World Atlas](https://github.com/topojson/world-atlas) and [regional boundaries](https://github.com/nvkelso/natural-earth-vector/tree/master/geojson). Highlights locate the participating price hubs and zones within geographic regions. They do not describe the full service territory of each grid operator. Country flags come from [flag-icons](https://github.com/lipis/flag-icons) under the [MIT license](web/public/coverage/flags-license.txt).
