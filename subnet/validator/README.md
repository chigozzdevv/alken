# Continuous validator

Each validator needs its own permitted hotkey, state database, archive and journal. The customer API must serve owner-signed public lists for each seed, including empty lists. Both validators need a directory mapping their SS58 hotkeys to HTTPS origins. See the [miner configuration](../miner/README.md). Terminate HTTPS at the reverse proxy and forward the signed request path and body unchanged to the local listener.

Install the workspace with `uv sync --all-packages --frozen`. From the repository root, prefill the archive with completed operator days, including 30 days of California generation history. Use the most recent completed date for `THROUGH`.

```sh
uv run python -m alken.markets.collect --archive "$ARCHIVE" --through "$THROUGH" --days 3
uv run alken-validator run --network "$NETWORK" --netuid "$NETUID" \
  --wallet "$WALLET" --hotkey "$HOTKEY" --first-day "$FIRST_DAY" \
  --state "$STATE" --archive "$ARCHIVE" --journal "$JOURNAL" \
  --customer-api "$CUSTOMER_API" --validators validators.json --once
```

Without `--submit`, the command checks finalized seed permits for applicable rounds. It signs no votes and publishes no transactions. No groups appear before the first seed, which is two days before the first operating day.

To operate continuously, replace `--once` with `--submit`. That flag authorizes live evidence and weight transactions. The listener defaults to `127.0.0.1:8092`. Start both validators before the first seed and keep the coldkey off the hosts. The worker refreshes feeds every 15 minutes, checks deadlines every 12 seconds and uses one proof worker by default. Configure `--workers` and `--solver-seconds` after measuring the host.

- Both nodes independently sign the same report digests and receipt roots. The first permitted hotkey in public-key order submits those anchors. The 13:00 UTC commitment covers both simultaneous rounds.
- During recovery, a validator can retrieve a missing signed batch or a specific certified normalized report from a configured peer. It verifies the commitment, digest, interval grid and source coordinates locally. Limit peer access to authorized operators under the applicable data terms.
- Proofs run in separate processes with a wall-clock limit. A pending scenario can retry without holding up other certificates. A certified scenario that is missing locally blocks weight submission for its mechanism until the local journal matches the finalized window.
- Restart with the same paths. Preserve the journal, state and archive together. The worker persists votes and finalized submission references. A submitted weight still needs an on-chain reveal and a positive incentive before miner rewards are verified.

Use [trial verification](../../deploy/testnet/README.md) to compare the independent journal exports. The older `follow` command handles a single legacy group. Do not mix group and individual certificates for the same cohort.

## MISO recovery

Each validator saves the official five-minute Current report every 90 seconds. When yesterday’s full report fails validation, recovery uses the same Illinois hub and product, checks the Previous report against saved intervals and verifies the raw bytes of every replacement. Midnight can also come from Rolling. Conflicts, missing intervals and invalid timestamps fail closed. The latest four days are indexed for recovery. Publication still requires both signatures by the original cutoff.
