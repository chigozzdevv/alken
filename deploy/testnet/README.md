# Public Bittensor testnet trial

On 11 December 2026 at 08:26 UTC, finalized public testnet block 8,636,256 showed no subnet owned by the Alken wallet and no subnet identity named Alken. The wallet had 3 test TAO free and registration was quoted at 1 test TAO. There were 701 active non-root subnets against a limit of 1,024 and no queued registrations or dissolutions. The network allowed two mechanisms. The start-call delay and minimum validator stake threshold were both zero. These settings and the quote can change. There was no Alken public testnet NetUID or campaign start at that check.

## Preflight

Run these commands from the repository root using the locked Python environment.

```sh
uv sync --all-packages --frozen
uv run python -m deploy.testnet.status
uv run python -m deploy.testnet.trial --first-day 2026-12-23 schedule
```

The status command reads only the public wallet file and finalized state at the public testnet endpoint. It reports owner matches, exact name matches, the free balance, the registration quote and network settings. Recheck before registration and record the finalized registration transaction and assigned NetUID. Confirm emissions have started, both incentive mechanisms exist and both validator hotkeys have permits before the first seed. Use an independently owned miner to measure rewards.

The owner can open the interactive wallet review with `uv run python -m deploy.testnet.register`. It checks the public testnet genesis, the current wallet and subnet names, queue and capacity, and a finalized quote of 1 test TAO before opening Bittensor's CLI with wallet `alken` and hotkey `validator1`. Review the CLI quote again. The chain charges the price at inclusion and provides no maximum-price parameter for creating a subnet. Enter the coldkey password in the owner's private terminal.

The date in the schedule command is an example operating day. It produces 56 rounds over 14 days. The first seed is two days before the first operating day and the last settlement checkpoint is two days after the last operating day. Allow time for finality, certification and the weight update after the last checkpoint. The schedule includes 1,596 synthetic scenarios. The published customer opt-ins increase that total.

## Collect evidence

Use two independently operated US servers. Each runs its own validator hotkey, market archive, evidence database and scoring journal. Keep the coldkey on the owner's machine. Provide a reachable HTTPS endpoint for each validator and publish the round registry through the customer API. Verify official market access on each server before choosing the first day. Run the reference miner against the two endpoints.

For the trial, start each Linux server at 4 vCPUs, 16 GB RAM and 100 GB of persistent SSD, using a normal US outbound connection. Alken uses CPU-based optimization. One full-day NSW1 battery solve peaked at 1.03 GiB resident memory on the development Mac. The proposed VPS size allows for concurrent work and retained market reports; validate it against a full round on both hosts. These estimates assume the validators use a remote testnet RPC. A self-hosted chain node needs its own capacity.

On December 11 a Nigerian connection with no configured proxy fetched complete products from seven operators. CAISO, ISO New England and Ontario IESO each supplied day-ahead and real-time prices. CAISO also supplied solar and wind. MISO supplied day-ahead prices; the recent real-time report contained 287 of 288 expected intervals. Great Britain, Australia's NEM (NSW1) and WEM supplied complete real-time days. Both official NEM hostnames yielded identical report bytes after a transient DNS failure. The four outstanding markets and their observed access errors are in the [market checks](../../apps/docs/content/docs/architecture/data.mdx).

- Save the owner-signed public registry returned by `GET /v1/customers/<day>/<round>` as `registries/<day>/<round>.json` for each round, including empty opt-in lists.
- On each validator collect and sign reveals during the 30-minute reveal window. Finalize the matching receipt and market snapshots by the respective cutoffs. Run the settlement follower per market and asset template at its scheduled checkpoint. The validators exchange signed artifacts and each writes its own journal. See the [validator operations](../localnet/README.md) and [miner setup](../../apps/miner/README.md).
- Submit each mechanism's weights and retain finalized block numbers for proposals, certificates, active weight rows and miner emissions. Record any missing input, pending score and missed deadline. Retain the operator revisions and public reveal proofs needed for an independent replay.
- Export consistent SQLite snapshots of the two scoring journals after the final settlement, for example with SQLite's `.backup` command on each server. Keep the server identity and validator hotkey with each export.

## Compare coverage

```sh
uv run python -m deploy.testnet.trial --first-day "$FIRST_DAY" coverage \
  --netuid "$NETUID" --registries registries \
  --journal-a validator-a-journal.sqlite --journal-b validator-b-journal.sqlite
```

The coverage report reads the public testnet's historical round seeds and owner hotkeys. It validates the signed registries, rebuilds the expected scenarios, and compares the two journals' certificates, scores and plans. If the public endpoint has pruned a seed block, pass a historical testnet endpoint with `--archive-endpoint wss://…`. The reporter checks its genesis and a common finalized block against the official testnet. A historical RPC failure leaves coverage unverified. The command fails on a missing registry. Missing journal groups, void scenarios and scenarios without a miner score remain in the denominator. Groups with differing certificates or scores count zero and cause an unsuccessful exit. With synthetic scenarios alone, at least 1,517 must match across the two journals.

This report measures coverage and journal agreement. The campaign also requires evidence of four rounds held daily, the physical independence of the two hosts, timing within one tempo, anti-copying behavior, customer delivery and independent replay. Keep those observations alongside the report. See the [acceptance criteria](../../apps/docs/content/docs/roadmap.mdx).
