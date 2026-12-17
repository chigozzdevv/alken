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

Create an account, register an asset and request a schedule. Public participation requires explicit consent. The customer service processes recurring rules and can prepare and settle plans from its archive. A new database has no assigned planners. The public results feed supplies network data only.

Sign in with your email and password. If you belong to multiple organizations, select the organization name in the dashboard header to switch workspaces. The dashboard opens the new organization’s overview and applies your role there. Other open dashboard tabs in the same browser follow the switch.

For a private schedule, **Automatic** applies the approved planners for that asset and product at each cutoff, including recurring schedules. **Choose planners** sets an explicit list for that request. **Baseline only** keeps planning inputs within the customer service. [Qualification](../server/README.md#qualification-and-delivery) checks recent coverage, consistency and losses before selecting one planner. A qualified planner still needs customer approval.

For market prices and **Test a past day**, point `--archive` at a local copy of a populated operator archive. The requested operating day and sufficient prior history must be available. A replay creates no scheduling job.

## Configuration

| Variable | When | Default |
| --- | --- | --- |
| `ALKEN_API_ORIGIN` | Server runtime | `http://127.0.0.1:8080` |
| `ALKEN_WEB_ORIGIN` | Build and runtime | Request origin for writes and `http://localhost:3000` for metadata |
| `ALKEN_NETWORK_ORIGIN` | Build | `https://alken.144-91-113-54.sslip.io` |
| `NEXT_PUBLIC_DOCS_URL` | Build | `https://aiken-hq.web.app/docs` |

Set the web origin to the exact public HTTPS origin without a trailing slash when using a reverse proxy. The web server forwards requests under `/customer` to the Python service under `/v1`. Session tokens stay in an HTTP-only cookie scoped to `/customer`. The network page reads `/network/status.json` from the configured public feed.

## Network performance

The homepage uses certified results from both validators on testnet subnet 713. Each mark represents one schedule from the forecast miner. The percentage counts schedules whose modeled profit exceeded the historical baseline. Ties stay in the denominator. A certified scenario without a forecast counts toward validator coverage only. The chart compares each schedule in its market currency.

The server includes a snapshot when the feed is reachable during rendering. The browser refreshes it every minute and shows the last observation time if a refresh fails or the data falls behind.

## Verification

Run `pnpm typecheck` and `pnpm build` from the root. Use `pnpm start` to serve the built web client. The static docs build goes to `client/docs/out`.

Run `pnpm --filter @alken/web test:customer` from the root with Chrome installed. Playwright starts a local API and web app with a temporary database and two test planner records. It exercises approvals, revocation, risk settings and recurring schedules. To include the market replay test, set `ALKEN_REPLAY_ARCHIVE` to the absolute path of a populated archive and `ALKEN_REPLAY_DAY` to a completed CAISO day with prior history. The test uses a copy of the archive.

Run browser tests against an isolated local service. They create accounts, assets and jobs. With Chrome installed, set the port to match the running web client and use a CAISO day-ahead date in your archive.

```sh
ALKEN_TEST_PORT=3000 ALKEN_REPLAY_DAY=2026-12-12 pnpm --filter @alken/web test
```

Omit `ALKEN_REPLAY_DAY` to skip the archive-dependent test. Set `ALKEN_VERIFY_NETWORK=1` to check the charts against the published testnet results. The mobile recovery check needs a build made while the public feed was reachable.

The globe uses [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/) land and country outlines from [World Atlas](https://github.com/topojson/world-atlas) and [regional boundaries](https://github.com/nvkelso/natural-earth-vector/tree/master/geojson). Highlights locate the participating price hubs and zones within geographic regions. They do not describe the full service territory of each grid operator. Country flags come from [flag-icons](https://github.com/lipis/flag-icons) under the [MIT license](web/public/coverage/flags-license.txt).
