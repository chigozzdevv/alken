# Run two validators on a local Subtensor

From the repository root, install the locked environment and start the pinned development image. It runs three Substrate consensus authorities. The exercise separately registers the two Alken validators and a miner on a local subnet. It uses public development keys in memory and binds the RPC to the loopback interface.

```sh
uv sync --all-packages --frozen
docker run --rm -d --name alken-local-verification \
  -p 127.0.0.1:19944:9944 \
  ghcr.io/raofoundation/subtensor-localnet@sha256:6199daa887c28a3fcbc6524ba4e34a714ab9c0c9e181d1da90eca97c2f27cd9e
uv run python deploy/localnet/exercise.py --inspect
uv run python deploy/localnet/exercise.py
uv run python deploy/localnet/exercise.py --weights-status
```

The first inspection needs the node to finish initialization. The exercise creates subnet 2, configures two mechanisms and commit–reveal weights, registers the miner and validator, and waits for both validator permits on a finalized block. It uses the seed block’s real permit set, compressed deadlines, one synthetic observation, one miner bundle and two separate SQLite stores. Each validator checks the same finalized submissions and independently verifies the source snapshot and settlement. With one synthetic observation the ranking uses the documented insufficient-history fallback. Each validator submits an encrypted weight vector to both mechanisms. A second run on the same node can start with `--round-only`.

The script prints each transaction’s finalized block/index, SCALE-encoded byte length, local fee and elapsed time. The state query reports active weight rows, outstanding ciphertexts and the latest stored drand round. The runtime reads public drand beacons to decrypt weights. Check active rows separately from transaction inclusion.

On December 11, 2026, a run with the pinned image produced the following measurements. These timings reflect one development node on the local workstation.

| Operation | Finalized block/index | Encoded bytes | Local TAO fee | Seconds to finality |
| --- | --- | ---: | ---: | ---: |
| Commitment | 2012-2 | 144 | 0 | 2.70 |
| Two-signature reveal receipt | 2056-2 | 802 | 0.000064514 | 3.01 |
| Two-signature source snapshot | 2063-2 | 712 | 0.000064190 | 2.43 |
| Settlement proposal | 2098-2 | 377 | 0.000062985 | 2.45 |
| Settlement certificate | 2107-2 | 707 | 0.000064172 | 2.50 |
| Timelocked weights, two validators and two mechanisms | 2115-2, 2122-2, 2130-2, 2137-2 | 414 each | 0 | 2.46–3.82 |

In that first run, both queues had cleared and both active weight maps were empty at finalized block 2674. The node logged HTTP 429 responses while fetching drand pulses. A finalized submission by itself proves only that the encrypted transaction was included.

## Verify a miner payout

Start the pinned image above with a fresh database. Once the container is healthy, run these commands on the new chain in place of the compressed calendar exercise.

```sh
uv run python deploy/localnet/exercise.py --setup-only
uv run python deploy/localnet/exercise.py --verify-rewards
```

Bob and Charlie each sign their own registration. The earlier setup registered Charlie under the subnet owner's coldkey. In a control run on that setup, all four weights revealed at block 831 and both mechanisms assigned their full miner incentive to Charlie. The metagraph showed 41.000228800 local alpha in emission while Charlie's stake stayed at zero. The pinned runtime withholds mining incentives for the subnet owner's immune hotkeys. [Runtime payout logic](https://github.com/RaoFoundation/subtensor/blob/91ecc5cc1ee943ff2c783c0cca64ef49795f0ad8/pallets/subtensor/src/coinbase/run_coinbase.rs#L820-L855)

The payout exercise uses ten synthetic outcomes across two operating days per mechanism. The production ranking function selects Charlie for each product. Alice and Bob submit the resulting weights through Alken's normal encrypted submission path. The check requires four fresh finalized reveal events, four active rows pointing to Charlie, a positive incentive event on each mechanism, and an increase in Charlie's staked subnet alpha. Expired ciphertexts, previously active rows and a displayed emission without a credit all fail the check.

On December 11, 2026, the independent miner (UID 2) held zero subnet alpha at finalized block 278. Subtensor automatically decrypted the following submissions at block 365.

| Mechanism | Validator UIDs | Finalized submissions | drand reveal rounds | Miner incentive at block 365 |
| --- | --- | --- | --- | ---: |
| Day-ahead (0) | 0, 1 | 289-0002, 297-0002 | 34724653, 34724654 | 20.500114400 local alpha |
| Real-time (1) | 0, 1 | 306-0002, 315-0002 | 34724654, 34724655 | 20.500114400 local alpha |

At finalized block 371, all four active rows allocated 100% to UID 2, both encrypted queues were empty, and the miner's staked balance was **41.000228800 local alpha**. This run used the local development token and synthetic scoring history.

Stop the disposable chain when finished. Its database lives in the container.

```sh
docker stop alken-local-verification
```

The official image and development account configuration are described in the [Subtensor local development guide](https://preview.bittensor.com/docs/guides/local-development).

## Operating calendar rounds

For the published UTC calendar, run against a registered subnet with historical state and archive RPC access covering the seed, commitment window, settlement and 14-day score window. Each participant keeps its own state database. An operator can use `alken-miner --help` and `alken-validator --help` for the installed commands. Live node commands use SR25519 HTTP peer and validator hotkeys.

- Before the deadline, the miner prepares its public schedules in round order and persists the bundle and salt. A retry with identical input reuses the salt. At 13:00 UTC, prepare both the day-ahead-2 and real-time-1 bundles before calling `commit`. The command places both hashes in a single commitment.
- During the 30-minute reveal window, validators collect a miner’s signed push through `serve` or use `pull` against the miner’s HTTPS endpoint. Both independently run `receipt` over the same complete reveal list. Collect the resulting signature files and call `anchor-receipt` with both files. Check `observe --headers-only` for timely finalized anchors and their signers. A node missing a signed batch can fetch its complete index and reveals with `recover --endpoint … --peer … --header-digest …`. The full batch lets it reconstruct every Merkle path.
- For mutable inputs each validator calls `snapshot` for its local archive, including the precommit baseline history. Each signs the independently normalized rows. Collect matching signatures with `anchor-snapshot` before that series’ cutoff. Validators retain licensed source data in their own archives.
- At a market/template checkpoint, each validator reconstructs the public registry from the owner-signed opt-in list and the chain seed. Run `propose` with the designated signer, `vote` independently with each validator and `certify` with their signatures. An unfinished attempt expires after one seed-block tempo. Each retry calculates the current attempt from finalized blocks and rotates the designated proposer. Use `settle` on each node to record the certified group in its scoring journal.
- Run `weights` for each mechanism. It first checks the local journal against every finalized certificate for the target window. `--submit` sends the calculated vector to the subnet using its timelocked protocol. Confirm activation with a finalized chain read.

Keep the validator HTTP server behind an HTTPS reverse proxy. The local exercise uses the SDK’s pinned development-chain paths and shortened windows. Independent servers, sustained arrival rates, full-size payloads and public testnet operation require separate measurements.
