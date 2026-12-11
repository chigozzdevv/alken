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

At finalized block 2674, both mechanism queues had cleared and both active weight maps were empty. The node logged repeated HTTP 429 responses while fetching drand pulses. The run verified all four encrypted submissions. Automatic activation remains unverified.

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
