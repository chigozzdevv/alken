# Public Bittensor testnet trial

Alken owns **NetUID 713** on Bittensor public testnet. Registration finalized on December 13, 2026 at 22:18:12 UTC in transaction `8654677-0007`. Registration cost 1 test TAO plus a 0.001731779 test TAO fee.

[Follow live evaluations on subnet 713](https://alken.144-91-113-54.sslip.io/). The two mechanisms use the chain's default equal split. The owner started the subnet in transaction `8656728-0008`. The first emission block is 8,656,729. After validator 2 received 0.1 test TAO of root stake, the chain showed both permits at the epoch boundary in block 8,656,845. Check the [finalized snapshot](https://alken.144-91-113-54.sslip.io/status.json) for permits, commitment blocks, scoring deadlines and both active weight matrices.

## First public round

The IESO day-ahead round for December 16 opened at finalized block 8,657,586. Both validators signed the same Ontario historical price snapshot at block 8,657,590. The forecast miner committed at block 8,657,589, the baseline, clone and withholding miners at 8,657,590, and the copier at 8,657,592. These commitments establish timing. The reveal and settlement checks determine which plans qualify.

At finalized block 8,657,934 both validators had active weight rows on both mechanisms. All four rows assigned 100% to the owner, UID 0, under the fallback rule. No miner had received alpha at that block. The first scoring checkpoint was December 16 at 00:00 UTC. The dashboard counts commitments for the earliest upcoming deadline and excludes stale vectors from prior rounds. Two rounds sharing a deadline require one commitment vector per miner with two hashes.

## Co-hosted hackathon run

A single testnet host runs validators at UIDs 0 and 1 and miners at UIDs 2 through 6. The miner roles in order are baseline, forecast, copier, clone and withheld reveal. Each miner has a separate registered coldkey. Both validators and all five miners have the same operator and share a single failure domain. The separate-host acceptance criterion remains open.

| Milestone | UTC |
| --- | --- |
| First seed and automatic permit check | December 14, 2026 at 08:00 |
| First commit deadline | December 15 at 08:00 |
| Operating days | December 16–29 inclusive |
| Last settlement checkpoint | December 31 at 08:00 |
| Worker shutdown after certification time | January 1, 2027 at 08:00 |

The [worker](runtime.py) uses the frozen seed state. An absent permit or unexpected configuration at the first seed leaves the run pending. Do not backdate enrollment. The four daily rounds cover CAISO, MISO, IESO, GB, NEM and WEM. Two historical downloads on that host reproduced 54 matching scenario certificates and profits for December 12 after both archives obtained the same Ontario history and the MISO weekly report. This is separate from the public score count.

The [systemd units](systemd/) run from `/opt/alken/current`. Node IDs are `v1`, `v2` and `m1` through `m5`. Each has a separate account, hotkey and state directory in `/var/lib/alken-<node>`. Coldkeys stay off the server. The two validators collect operator reports separately. Miners use local copies of validator 1's price archive. The owner registry and signed peer exchange listen on loopback ports 8780–8782. The public website has read-only access to the site directory. It has no wallet or RPC signing endpoint.

```sh
systemctl status alken-node@v1 alken-node@v2 alken-registry alken-dashboard.timer
journalctl -u alken-node@v1 -u alken-node@v2 --since today
```

The [dashboard exporter](dashboard.py) reads finalized chain state roughly every minute. It compares certified scenario digests from both journals. A credit observation requires matching scores, stake growth for the same registered miner, a positive incentive and emission, and positive active weights from both validators on a common mechanism. Inspect the reported block range for unrelated stake transfers before attributing growth to a payout. The complete coverage audit below also reconstructs each expected scenario from the chain.

## Public evaluations and private testing

The public site reads only the finalized network snapshot and results from the current testnet journals. Each read-only [result exporter](results.py) runs without network or wallet access. The dashboard derives competition assets from finalized round seeds. A result becomes visible after the checkpoint once both journal extracts and the two workers’ digests agree on the same scenario, plans, profits and certificate. Pending cases have no profit value.

Customers can use the [authenticated replay API](../../server/README.md#test-yesterdays-load) to test a flexible load using yesterday’s MISO prices. The private test calculates a schedule from day-ahead prices and compares it with usual consumption at real-time prices. It requires complete reports for the chosen hub. The customer test never publishes commitments, changes weights or supplies competition results.

## Preflight

Run these commands from the repository root using the locked Python environment.

```sh
uv sync --all-packages --frozen
uv run python -m deploy.testnet.preflight --day 2026-12-16
uv run python -m deploy.testnet.status
uv run python -m deploy.testnet.trial --first-day 2026-12-16 schedule
```

Run `preflight` on each candidate host with a date that has ended in all six markets. It checks the testnet genesis, subnet registration and recent finalized block, the latest MISO interval, all nine daily price series and CAISO wind and solar generation. It uses a temporary archive and public feeds without a wallet or MISO subscription key. Each failed check appears separately in the JSON output and any failure returns a nonzero exit code. Compare the reported digests across hosts. A successful historical check still requires a live rehearsal to establish timely publication.

The status command reads only the public wallet file and finalized state at the public testnet endpoint. Check `wallet_owned_subnets` for 713. The public display name was unset at registration, so a name search alone can miss it. The `owned_subnet_status` entries show the lifecycle state, first emission block, mechanism count and split, tempo, hotkey count and validator permits.

Before each new campaign, check the [subnet settings](../../client/docs/content/docs/bittensor/subnet.mdx), confirm emissions have started and verify permits for both validator hotkeys. Use an independently owned miner to measure rewards.

The schedule command produces 56 rounds over 14 days. The first seed is two days before the first operating day and the last settlement checkpoint is two days after the last operating day. Allow time for finality, certification and the weight update after the last checkpoint. The schedule includes 756 synthetic scenarios. The published customer opt-ins increase that total.

## Separate-host acceptance campaign

Use two independent hosts with verified access to the six active feeds. Each runs its own validator hotkey, market archive, evidence database and scoring journal. Keep the coldkey on the owner's machine. Provide a reachable HTTPS endpoint for each validator and publish the round registry through the customer API. Verify official market access on each server before choosing the first day. Run the reference miner against the two endpoints.

Rehearse on the available hardware first. Start with one proof worker per validator and measure peak memory, storage, market access and time to settle on each machine. Keep each validator’s database and signing key separate.

Check the [feed verification results](../../client/docs/content/docs/architecture/data.mdx#live-feed-checks) before scheduling the trial. Confirm full interval coverage and source revisions by the applicable cutoff on each validator host. A complete historical download alone cannot establish timely publication.

- Save the owner-signed public registry returned by `GET /v1/customers/<day>/<round>` as `registries/<day>/<round>.json` for each round, including empty opt-in lists.
- On each validator collect and sign reveals during the 30-minute reveal window. Finalize the matching receipt and market snapshots by the respective cutoffs. Use the [continuous validator](../../subnet/validator/README.md) to prove and certify individual scenarios. The validators exchange signed artifacts and each writes its own journal. See the [validator operations](../localnet/README.md) and [miner setup](../../subnet/miner/README.md).
- Submit each mechanism's weights and retain finalized block numbers for proposals, certificates, active weight rows and miner emissions. Record any missing input, pending score and missed deadline. Retain the operator revisions and public reveal proofs needed for an independent replay.
- Export consistent SQLite snapshots of the two scoring journals after the final settlement, for example with SQLite's `.backup` command on each server. Keep the server identity and validator hotkey with each export.

## Compare coverage

```sh
FIRST_DAY=2026-12-16
uv run python -m deploy.testnet.trial --first-day "$FIRST_DAY" coverage \
  --netuid 713 --registries registries \
  --journal-a validator-a-journal.sqlite --journal-b validator-b-journal.sqlite
```

The coverage report reads the public testnet's historical round seeds and owner hotkeys. It validates the signed registries, rebuilds the expected scenarios, and compares the two journals' certificates, scores and plans. If the public endpoint has pruned a seed block, pass a historical testnet endpoint with `--archive-endpoint wss://…`. The reporter checks its genesis and a common finalized block against the official testnet. A historical RPC failure leaves coverage unverified. The command fails on a missing registry. Missing journal groups, void scenarios and scenarios without a miner score remain in the denominator. Groups with differing certificates or scores count zero and cause an unsuccessful exit. With synthetic scenarios alone, at least 719 must match across the two journals.

This report measures coverage and journal agreement. The campaign also requires evidence of four rounds held daily, the physical independence of the two hosts, timing within one tempo, anti-copying behavior, customer delivery and independent replay. Keep those observations alongside the report. See the [acceptance criteria](../../client/docs/content/docs/roadmap.mdx).

## December 16 release

Both validators matched all 16 day-ahead cases due at the opening checkpoint. Nine had room to improve on the reference. The [leaderboard](https://alken.144-91-113-54.sslip.io/#leaderboard) uses the same rolling ranking function as the validators, restricted to paired public benchmark records. The chain incentive column shows actual network observations. An empty rank means no qualifying score yet.

The miner freezes new plans 60 minutes before commitment. The December 17 Ontario commitment was already on chain before the change. Historical comparisons stay outside the journals.

After the last checkpoint and recovery day, each result exporter saves its public journal and signed registries under its own reports directory. The campaign-specific `alken-audit.timer` starts the coverage check on January 1, 2027 at 08:15 UTC. It requires historical RPC access and publishes aggregate results at `/trial.json`. Check `journalctl -u alken-audit.service` for missing evidence. Coverage alone cannot certify host independence, customer delivery or payout attribution.

## Checking a reliability score

The dashboard marks standings with `scope: matched-benchmarks`. It reports `valid`, `due` and `reliability` for the exported benchmark cases that both validators matched. Validator weight calculations also include certified public customer cases and certified cases where every miner missed. Compare the full `reliability` record in `GET /v1/leaderboard/{reference}` with the validator journals when the sets differ. The trial’s 95% scenario coverage target and the miner’s 95% timely submission threshold use different denominators.

## Customer workers

Use the same ranking rule on both validators, the dashboard and the customer worker. The `rule` field identifies the calculation for each leaderboard and published window. Version `alken/ranking/full-loss/2` can recompute scores from existing settlement journals. A change to the calculation can change weights even with identical certificates. Historical chain weights and frozen customer assignments remain unchanged. After upgrading, publish a verified window and renew private availability leases before checking planner discovery.

The loopback registry uses validator 1's market archive to prepare fallback schedules. Three separate `alken-customers@` services run without wallet access. The `rank` worker reconciles finalized certificates with the journal every 15 minutes. The `observe` worker checks signed receipts for enrolled public rounds during each reveal window. The `settle` worker checks delivered public schedules after their individual deadlines, retries missing evidence and allows longer for unresolved comparisons. Completed results do not re-enter the queue. Each worker stops after the final recovery day.

```sh
systemctl status alken-registry alken-customers@rank alken-customers@observe alken-customers@settle
```

Private schedules stay out of the public receipt and settlement queues. The registry process with `serve --archive markets.sqlite` runs its own private settlement and comparison workers. See [private settlement](../../server/README.md#automatic-private-settlement) for report requirements, retries and manual imports. The public dashboard never reads the registry database.

## Enabling private planning on a trial host

Back up the existing SQLite registry with the SQLite backup API before switching releases. Run `uv sync --locked` in the new checkout. Restart the registry with its existing database, market archive and owner signer. Schema changes run on startup. Keep the registry bound to loopback.

For each participating planner, verify its hotkey against the testnet participant list. Issue a distinct planner credential with `alken-api --db registry.sqlite issue-key planner HOTKEY` as the registry user. Transfer the output directly to a root-only file at `/etc/alken/private/INSTANCE.key`. Never reuse the signing wallet as a planner credential. The optional [private planner unit](systemd/alken-private@.service) uses systemd credentials and the miner’s local copy of the market archive. Use the same strategy that produced the planner’s public track record.

Install the unit, reload systemd and start the selected instance only after its market archive is populated. Check `GET /v1/planners` from an authenticated customer account. A planner needs a current lease and [qualifying evidence](../../server/README.md#qualification-and-delivery). The customer must authorize the planner for the job or approve it for automatic selection before the commit cutoff. Verify delivery source, plan ID and settled result under the same account. Stopping the private unit leaves the public miner running and its private lease expires automatically.
