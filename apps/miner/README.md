# Reference miner

The miner prepares public schedules from locally archived market history, commits the hashes using its registered Bittensor hotkey, and sends each opened bundle to its configured validators during the reveal window.

Install the workspace with `uv sync --frozen`. Prepare the market archive with the operator adapters, and provide a customer API that serves the subnet owner's signed public opt-in lists. A round with no customer opt-ins still requires a signed empty list. Configure the validators you authorize as recipients in a JSON file called `validators.json`.

```json
{
  "<validator-SS58-hotkey>": "https://validator.example"
}
```

Start the worker from the repository root. Choose a state file for this miner and subnet. A run against a live network can submit transactions using the configured wallet.

```sh
uv run alken-miner run \
  --network local --netuid "$NETUID" \
  --wallet "$WALLET" --hotkey "$HOTKEY" \
  --state miner.sqlite --archive markets.sqlite \
  --customer-api "$CUSTOMER_API" --validators validators.json
```

Use `--once` to check currently actionable deadlines and exit, for example under an existing supervisor. The continuous command checks every 12 seconds by default. Each cycle prints the round IDs and outcomes. Select HTTPS origins for remote services. Local development also accepts loopback HTTP.

The miner checks the public list against the subnet owner's hotkey at the finalized seed block. It combines opted-in public scenarios with the deterministic synthetic scenarios and uses complete historical observations available before the cutoff. Missing market history leaves the corresponding scenario without a proposal. If the entire deadline lacks usable history, the worker waits for the archive to fill.

The chain holds one commitment vector per hotkey. At the 13:00 UTC cutoff, the miner commits the day-ahead and real-time rounds for the following operating day together. It waits for the earlier deadline to pass finality before committing the next vector. It stores the chosen schedules and salts before submission so a restart can check the finalized chain and resume.

During the 30-minute reveal window, the miner checks each stored bundle against the final precommit chain value and sends it to configured hotkeys that held validator permits at the seed. It retains authenticated acknowledgements and retries other receivers. Public scoring requires a timely quorum receipt on chain. Keep the state database private because it contains unreleased plans and salts.

The `prepare`, `commit`, `reveal`, `push` and `serve` commands are also available individually. Use `uv run alken-miner --help` for their arguments.
