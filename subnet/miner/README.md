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

## Custom planners

Pass `--planner my_package.strategy:plan` to load a trusted Python callable from the worker environment. It receives `(scenarios, archive)` for one round and returns a list of schedules. Each schedule must use a distinct scenario ID from that round. The miner checks each schedule with the simulator before saving the joint commitment. Missing schedules earn the normal omission penalty on positive-gap scenarios.

The continuous miner prepares its first draft 60 minutes before the deadline. Set `--lead-minutes` from 1 to 1440 to allow a different preparation budget. Existing commitments keep their original schedules, including across restarts.

The included `--planner alken.forecast:plan_from_archive` combines the newest complete price curve with the median for up to five comparable weekdays or weekend days. It considers at most ten historical days observed before commitment and aligns local clock intervals. Storage uses hourly decisions. Consumers and producers use market intervals, with the latest eligible generation profile scaled from 30 days for producers. The reference planner handles unavailable forecasts.

Use `--planner alken.reference:plan_from_archive` to explicitly select the default. Planners run inside the miner process and have access to its local environment. A restart reuses the saved schedules and salts for a prepared deadline.

## Private assignments

Run the private worker alongside the public miner. It uses a planner credential issued by the customer service for a verified hotkey. Keep it in a file readable only by the worker. This command needs the same pre-commit market history as the public miner and no wallet.

```sh
uv run alken-miner private --customer-api http://127.0.0.1:8080 \
  --archive markets.sqlite --key-file /run/secrets/alken-planner
```

The bundled worker polls every 15 seconds and requests a 180-second availability lease. A custom client may request 1–600 seconds. The API defaults to 300 seconds if omitted. Expired leases exclude the planner from new assignments. A poll may return no work. At the cutoff the service selects one available planner who passes the [customer qualification checks](../../server/README.md#qualification-and-delivery) and has approval for this job or automatic access to this asset and mechanism. Each organization starts a qualified planner at one outstanding assignment per market, template and mechanism. Consistent private results can raise that limit. Losses or missed deliveries on two of the last three rated dates suspend new assignments in that group for seven days. A successful proposal is omitted from subsequent polls. Once delivery closes, the server retains the original result.

Use `--once` for a single poll or `--planner module:function` for a trusted strategy accepting a list of private scenarios and the archive. The default planner reads only history observed before the commitment deadline. Each strategy call runs with a time budget capped at 90 seconds and the remaining delivery time. Return one executable schedule with its scenario ID or an empty list. Keep inputs, decisions and diagnostics private. Never pass these jobs to the public commitment and reveal flow.

Remote origins require HTTPS. Redirects are disabled. The public trial unit [alken-private@.service](../../deploy/testnet/systemd/alken-private@.service) is optional and uses a separate credential per participating miner.
