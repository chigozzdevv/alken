# Customer service

Alken issues an operating schedule for each asset, operating day and mechanism. It calculates modeled results from the issued plan and observed prices. The local HTTP service uses SQLite to persist operating inputs, assignments, delivery decisions and settlement results. Customer assets are private by default.

Run from the repository root. Install the workspace with `uv sync --locked`. The web client is independent of these commands. The [customer endpoints](#customer-accounts-and-teams) support self-service access. For operator-issued access, use the following commands. Keep the credential returned by the first command with the customer. Each planner receives a separate credential after the operator verifies ownership of the planner's hotkey.

```sh
uv run alken-api --db customers.sqlite issue-key customer example-operator
uv run alken-api --db customers.sqlite serve --archive markets.sqlite
```

The server listens on `127.0.0.1:8080`. Supply the customer credential in `Authorization: Bearer <key>` or `X-API-Key`. Use a TLS reverse proxy for remote access. Protect the database and its WAL files as customer data.

## Test yesterday’s load

Configure `serve --archive FILE` with complete MISO day-ahead and real-time reports for the requested hub. See [collecting MISO prices](../README.md#test-a-customer-load-against-yesterdays-miso-prices). Customers only need their Alken credentials.

Use one steady kW value, 24 hourly values or 288 five-minute values in order from midnight MISO time (fixed UTC−05:00). Enter whole kW, including any inflexible load in the minimum. The first and last readings stay fixed. The planner can shift all other work across the day within the power limits and maximum change per five minutes. Hourly readings represent flat steps, so their jumps must also fit that limit.

The planner uses 24 historical day-ahead prices and holds total energy constant, even at negative prices. Only after planning does Alken apply the 288 real-time prices to both schedules. Savings are the difference between the two daily wholesale charges rounded to cents. They may be negative. The trial excludes contract terms, retail charges, taxes, equipment control and bids. Archived prices can include subsequent corrections.

For authenticated customers, `GET /v1/replay` returns yesterday’s market date and supported locations. Use that date in `POST /v1/replay` with a JSON body like the following.

```json
{
  "day": "2026-12-11",
  "location": "ILLINOIS.HUB",
  "usual_kw": [1000],
  "min_kw": 500,
  "max_kw": 1500,
  "step_kw": 100
}
```

The response includes both 288-point schedules, daily energy, shifted energy, costs, model version and report digests. The service reads the latest archived edition for each series and returns HTTP 503 if either is incomplete or unavailable. Replays leave the job database unchanged and do not contact miners or validators. To replay an already issued schedule, use the asset results endpoint below.

## Register equipment and request a schedule

Send the following JSON to `POST /v1/assets` using `Content-Type: application/json`. Save the returned asset ID.

```json
{
  "market": "caiso",
  "location": "TH_NP15_GEN-APND",
  "template": "storage",
  "asset": {
    "power_mw": 20,
    "energy_mwh": 40,
    "round_trip_efficiency": "0.86",
    "wear_cost_per_mwh": 4
  }
}
```

### Authorize automatic private delivery

1. Request `GET /v1/planners?risk_preference=balanced`. Find the group for the asset’s market, template and mechanism. Each `scores` entry includes the planner’s `hotkey` and `adjusted_per_mw`. Discovery only shows planners currently qualified and available.
2. Send `PUT /v1/assets/{id}/planner-access/{mechanism}` with `{"planners":["<approved-hotkey>"]}`, substituting actual hotkeys. The array replaces the entire approved set. If a new planner is no longer available, refresh discovery and review the changes before retrying. Use `GET` on the same path to inspect the set or `DELETE` to clear it.
3. Send `PUT /v1/assets/{id}/inputs/{YYYY-MM-DD}/{mechanism}` before the commit deadline T. Use `day-ahead` or `real-time` for a product the market supports.

```json
{
  "state_basis": "expected",
  "start_energy_mwh": 20,
  "planner_selection": "automatic",
  "risk_preference": "balanced"
}
```

Automatic requests use the approved set in force immediately before T. Changes apply to all automatic jobs that have yet to commit, including recurrences. Newly qualified planners need explicit approval. Alternatively, omit `planner_selection` and provide `authorized_planners` for a job-specific list independent of saved approvals. Empty permissions or omitting both selection fields allows only the baseline. Public jobs reject private planner settings.

### Qualification and delivery

Policy `alken/selection/2` first checks the verified 14-day public record. A planner needs [mechanism eligibility](../alken.md#13-weights-and-rewards), a positive score in the specific market, template and mechanism, at least 95% valid coverage in that group including zero-gap cases, and seven valid dates. Total improvement and the sum of daily means per MW must each stay positive after removing their own best day. The ranking must be verified within an hour before T, and the latest valid case’s settlement checkpoint must be less than 48 hours old.

For automatic and explicit private assignments the service also checks the organization’s 30-day record for that planner, mechanism, market and template. A loss against the job’s baseline or a missed delivery marks an operating date adverse. Two adverse dates among the last three rated dates suspend new assignments for seven days. On return, only new assignments count toward daily means and promotion. The risk calculation retains the worst loss per MW over the full 30 days.

Each planner starts with one outstanding job in that group. A positive sum of private daily means per MW and no adverse dates among the last three raise the limit to three after three distinct dates with baseline comparisons and ten after seven dates. A slot becomes available on an outcome or 48 hours after the scheduled settlement checkpoint, whichever comes first. Baseline fallbacks and missing comparisons give no credit. An undelivered plan has no modeled profit.

Use `risk_preference` and optional `max_loss_per_mw` on private inputs and as discovery query parameters. Add the sums of public and private daily means per MW. Subtract twice the worst single loss per MW across both records for `conservative`, once for `balanced` (default) or zero for `aggressive`. Divide by the combined number of public and private dates and select the highest positive value among approved planners with capacity. The optional nonnegative loss limit filters historical losses in market currency per MW. A private worker can use a different strategy from the public miner. Future losses can exceed the limit. [Scoring and qualification](../alken.md#14-customer-flow)

Use an authorized customer session or API key for `GET /v1/assets/{id}/planner-performance/{mechanism}`. The asset identifies the market and template. The `planners` array summarizes each `hotkey` in that group within your organization.

| Field | Meaning |
| --- | --- |
| `compared_days`, `missed` | Distinct dates with baseline comparisons and number of assigned jobs without a timely valid proposal |
| `net`, `sum_daily_per_mw` | Total change from baseline in market currency and sum of daily mean changes per MW |
| `worst_loss_per_mw` | Magnitude of the largest individual loss per MW in the 30-day window |
| `adverse_days_last_three` | Number of distinct dates with a loss or missed delivery among the last three rated dates |
| `outstanding`, `limit` | Reserved slots and current maximum, with a limit of zero during suspension |
| `suspended_until` | Unix time in seconds when the suspension ends, or `null` |

This information stays outside public rankings.

The [private worker](../subnet/miner/README.md#private-assignments) renews availability, polls for work and submits proposals. A planner uses `PUT /v1/planner/availability` with `{"available":true,"lease_seconds":180}`. The API permits 1–600 seconds and defaults to 300 when omitted. The bundled worker requests 180 seconds. It reads `GET /v1/planner/jobs` after T, then returns the matching `input_revision` and `proposal` at `PUT /v1/planner/jobs/{job}/proposal`. Proposals use three-decimal strings and one value per interval. Without a qualified proposal, the service uses a feasible baseline from historical data available before T. Without either, delivery reports `unavailable` with a reason.

Read the issued actions at `GET /v1/assets/{id}/schedules/{day}/{mechanism}` from T + 30 minutes. Read the simulated result at `GET /v1/assets/{id}/results/{day}/{mechanism}` after market settlement. Both carry the same `plan_id`. The schedule’s `selection` record identifies the policy, risk settings and applicable ranking evidence. For a miner delivery it includes `adjusted_per_mw`, public `metrics` and any `private_history` used at the cutoff. Private baseline deliveries include `fallback_reason`. `DELETE /v1/assets/{id}` stops future jobs. Previous published rounds and committed jobs remain available.

## Use public benchmarks and scores

Public enrollment requires the subnet owner's configured signing wallet. Add `--owner-wallet NAME --owner-hotkey NAME` to `serve`. Before T − 24 hours, explicitly set `visibility` to `public` and `consent` to `publish-equipment-starting-state-submissions-and-scores` on those dated inputs. Each accepted update stages a replacement signed list in the same database transaction. The service releases it at the cutoff, including after a restart. Anyone can retrieve the signed public list at `GET /v1/customers/{day}/{round-name}`. Equipment and location may identify a site. The public leaderboard at `GET /v1/leaderboard` shows pair scores and reward eligibility. Public delivery uses the balanced qualification policy and verified timely proposals.

The operator commands below read finalized chain data. Use the same subnet, validator evidence store, market archive and verified scoring journal used by the validators. The round determines the mechanism for the published ranking. Use the latest eligible completed window before the commit cutoff.

```sh
uv run alken-api --db customers.sqlite publish-window --network "$NETWORK" --netuid "$NETUID" --round "$ROUND" --state validator.sqlite --journal scores.sqlite --as-of "$WINDOW_END"
uv run alken-api --db customers.sqlite observe-public --follow --network "$NETWORK" --netuid "$NETUID" --round "$ROUND" --state validator.sqlite
uv run alken-api --db customers.sqlite settle-public --network "$NETWORK" --netuid "$NETUID" --round "$ROUND" --state validator.sqlite --archive markets.sqlite --asset "$ASSET"
```

Run the observer during the reveal window. It uses the last timely commitment and quorum-signed receipts already available to the operator. The validator recovery command can repopulate missing batch data in its evidence store. Once delivery closes, newly recovered evidence can affect public scores while the issued customer plan stays fixed. Public settlement reconstructs market revisions from archived operator rows and finalized snapshots, then verifies the validator certificate.

## Operator market inputs

With `serve --archive markets.sqlite`, the service prepares fallback schedules from complete historical days observed before T. For a producer, it also needs thirty complete prior regional generation days. The market archive is populated by the market adapters or validator. Each customer result is labeled simulated. The service sends no asset controls or bids.

For locally verified input supplied by an operator, use the commands below. A private settlement file contains a `reference`, an array of interval `prices`, and, for a producer, an array of available `generation` in MW. A historical input file also needs `source_day` and a timezone-aware ISO `published_at`. Arrays follow the product's local operating day in UTC interval order, including daylight-saving transitions.

```sh
uv run alken-api --db customers.sqlite prepare-baseline --asset "$ASSET" --day "$DAY" --mechanism day-ahead --inputs history.json
uv run alken-api --db customers.sqlite settle-private --asset "$ASSET" --day "$DAY" --mechanism day-ahead --inputs settlement.json
```

The results endpoint exposes the delivered plan’s cashflow once its inputs are verified. `comparison_status` reports `ready`, `pending` or `unavailable` separately for the historical baseline and hindsight. A private job with no eligible historical baseline has an unavailable baseline. A comparison that exhausts its optimization time stays pending. Rerun the same settlement command and source revision with a longer per-comparison allowance, for example `--solver-seconds 300`. Completed comparisons and the issued plan’s cashflow stay fixed. For a GB position with contracted volumes but missing contract prices, the result reports the imbalance component and leaves total profit null.

### Public settlement verification

The public operator checks the signed opt-in list, the frozen asset and the finalized proof for that scenario. It replays the submission and verifies the result digest before applying prices to the delivered plan. Older group certificates remain readable. Conflicting formats or missing quorum keep the job pending. The private path stays separate.

## Delivery notifications

Poll `GET /v1/events?after={sequence}` with the customer credential. To enable push delivery, supply `serve --webhook-allowlist callbacks.json` with a local JSON map of customer account IDs to permitted HTTPS URLs. The customer subscribes using `POST /v1/webhooks` with `{"url":"https://receiver.example/schedules"}` and saves the signing secret returned once. Verify `X-Alken-Signature` as the hex-encoded HMAC-SHA256 of the ASCII timestamp in `X-Alken-Timestamp`, a period and the raw request body. Check timestamp freshness and deduplicate on `event_id`. Events and retries survive restarts.

Read `GET /v1/leaderboard` for public pair scores and reward eligibility. For a published score window, `GET /v1/leaderboard/{reference}` returns its operating date, chain, subnet, public registrations and certified manifest digests. A published score does not confer reward eligibility or customer access. Confirm the [qualification checks](#qualification-and-delivery) separately.

## Customer accounts and teams

All paths below are under `/v1`. Send JSON bodies and put the session token in the `Authorization: Bearer` header. Store secrets outside the repository. Login uses email as an identifier. The server does not send email or verify mailbox ownership.

| Method and path | Purpose |
| --- | --- |
| POST /auth/signup | Send `email`, `password` (12–256 characters) and `organization` (display name) to create an owner and a 12-hour session |
| POST /auth/login | Send email and password. The default membership prioritizes organizations you own. API clients can optionally specify a membership ID in `organization` |
| GET /auth/session | Inspect current user, role and memberships |
| POST /auth/switch | Send `organization` using the selected membership’s `org` from the session response. Replace the current bearer token with the returned `token`. The original expiry and other sessions are unchanged |
| POST /auth/logout | Revoke the current bearer session |
| PUT /organization | Owner updates the organization with `name` |
| GET /team | List the active organization’s members |
| POST /team/invitations | Owner chooses `role` of `viewer` or `editor`. Deliver the returned one-time token privately. It expires in 24 hours |
| GET /team/invitations | Owner lists invitation IDs and expiration times |
| DELETE /team/invitations/{id} | Owner cancels an invitation |
| POST /team/accept | A signed-in user supplies `token` and receives a session for the inviting organization |
| DELETE /team/{user} | Owner removes a member and revokes that member’s sessions in this organization |
| POST /keys | Owner supplies `name`. Save the returned integration key immediately |
| GET /keys | Owner lists key IDs and names |
| DELETE /keys/{id} | Owner revokes a self-service key |

Viewers can read customer data. Editors and organization API keys can submit jobs, change schedules, register and stop assets, and use replay. Keep organization keys with trusted integrations. Session-only operations cannot be invoked by API keys. Existing operator-issued credentials retain their original customer or planner scope.

## Assets, job history and recurring inputs

| Method and path | Purpose |
| --- | --- |
| GET /assets | Active and stopped assets, optionally filtered by `status`. Registration also accepts a private display `name` |
| GET /jobs | Job summaries with delivery, source, deadlines, settlement and comparison status. Optional `asset`, `mechanism`, `from` and `to` filters |
| GET /assets/{id}/jobs | History for a single asset |
| GET /jobs/{job} | Summary and the original operating inputs |
| PUT /assets/{id}/recurrences/{mechanism} | Set one recurring private rule per asset and product |
| DELETE /assets/{id}/recurrences/{mechanism} | Remove a rule and its uncommitted generated jobs |
| GET /recurrences | Organization rules and their effective date ranges |
| GET /billing/usage | Free pilot, active asset count, registered MW by template and zero amount due |

Assets and job lists accept `limit` (1–100, default 50) and `offset` (default 0). History dates are inclusive. Fetch the individual schedule and result by asset, day and mechanism. Use the plan ID to match the two. Capacity counts battery power, a hybrid plant’s grid connection or a flexible consumer’s maximum load. The pilot has no invoice, payment processing or automatic charges.

Example weekday rule, using a start date for the desired operating period.

```json
{
  "start": "2026-12-23",
  "weekdays": [1, 2, 3, 4, 5],
  "inputs": {"state_basis": "expected", "start_energy_mwh": 20, "planner_selection": "automatic"}
}
```

Use `inputs.planner_selection` set to `automatic` for saved approvals, or provide `inputs.authorized_planners` for an explicit list. Omitting both permits only the baseline. Weekdays use ISO numbers, Monday 1 through Sunday 7. Omitting weekdays selects all days. An optional `end` is inclusive. The server checks the next three operating dates every 30 seconds, skips closed deadlines and never replaces a manually submitted job. A manual submission takes ownership of that date even when it repeats the same starting inputs. Rules accept reusable expected starting states only. Submit measurements, GB contract positions and public consent individually for each date.

## Market data and historical tests

| Method and path | Purpose |
| --- | --- |
| GET /markets | Active locations, products, intervals, timezone, currency and supported asset types |
| GET /markets/{market}/calendar/{day} | Public and private cutoffs, delivery, interval count and settlement checkpoints by template, in UTC |
| GET /markets/{market}/prices/{day}/{mechanism} | Complete archived interval prices, minimum, average, maximum, negative intervals and source revision |
| GET /markets/{market}/history/{mechanism}?from=YYYY-MM-DD&to=YYYY-MM-DD | Daily summaries for up to 31 dates. Missing days are explicitly unavailable |
| POST /replay/assets | Test a battery, flexible consumer or supported hybrid plant on a completed operating date |

For asset replay, provide the full registration object under `spec`, plus `day`, `mechanism` and the dated `inputs`. Omit visibility, consent and planner selection. Optionally supply a feasible schedule under `usual` using the same three-decimal interval strings as a delivered plan. For a supplied load profile the comparison preserves total energy and boundary loads. Otherwise the comparison uses the latest eligible prior operating profile.

Forecasts blend up to ten archived price days ending at least two operating dates before the target date. Historical corrections can be included. A replay cannot establish what a miner knew at the time. Target prices and generation are applied after planning. Reports identify source revisions, assumptions and modeled cashflows. No job, assignment, public score or customer event is created.

To check every supported market, mechanism and asset type against a populated archive, run the integration test from the repository root. Choose a completed day with enough prior history. The test runs the authenticated endpoints on a temporary copy of the archive and checks the original price reports, revision digests and schedule lengths.

```sh
ALKEN_REPLAY_ARCHIVE=markets.sqlite ALKEN_REPLAY_DAY=2026-12-12 \
  uv run python -m unittest discover -s server/tests -k archived_customer_replays -v
```

## Automatic private settlement

With `serve --archive FILE`, independent workers prepare historical fallbacks, settle delivered private schedules and retry unfinished comparisons. Supply the archive collected by the market workers. The server reads complete reports and verifies the content digest, market, location, units and intervals. It does not fetch site data, guess a missing price or publish a private plan. A producer requires a generation report and 30 complete prior generation days.

The first successful evaluation saves the plan ID, modeled cashflow and report revisions. A later report revision does not change those inputs. Baseline and hindsight results may complete later. Private forecast plans are feasible recommendations. Only the verified optimizer can supply a hindsight benchmark. A manual import with `settle-private` remains available for externally verified inputs. Retry such an import with exactly the same source data. Public enrollment still requires an owner signer and certified public settlement.
