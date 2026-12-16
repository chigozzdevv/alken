import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from deploy.testnet import register, status


class TestTestnetRegistration(unittest.IsolatedAsyncioTestCase):
    async def test_permit_does_not_imply_emissions_started(self):
        graph = SimpleNamespace(
            network_registered_at=100,
            tempo=360,
            num_uids=1,
            owner_hotkey="owner",
            validators=[SimpleNamespace(hotkey="owner")],
        )
        subnets = SimpleNamespace(
            metagraph=AsyncMock(return_value=graph),
            subnet_state=AsyncMock(return_value="registered"),
            mechanism_count=AsyncMock(return_value=1),
            mechanism_emission_split=AsyncMock(return_value=[]),
        )
        client = SimpleNamespace(subnets=subnets, query=AsyncMock(return_value=None))
        report = await status.subnet_status(client, 713, 111)
        self.assertTrue(report["owner_has_permit"])
        self.assertEqual(report["validator_permits"], 1)
        self.assertEqual(report["state"], "registered")
        self.assertIsNone(report["first_emission_block"])
        self.assertEqual(report["mechanisms"], 1)
        for read in (*vars(subnets).values(), client.query):
            self.assertEqual(read.await_args.kwargs["block"], 111)

    async def test_fallback_only_for_connection_errors(self):
        with patch.object(status, "_inspect", AsyncMock(side_effect=[OSError(), {}])) as inspect:
            self.assertEqual(await status.inspect("owner"), {})
            self.assertEqual(
                [c.args[1] for c in inspect.await_args_list], [status.TESTNET, status.TESTNET_ALIAS]
            )
        with patch.object(
            status, "_inspect", AsyncMock(side_effect=ValueError("wrong genesis"))
        ) as inspect:
            with self.assertRaisesRegex(ValueError, "genesis"):
                await status.inspect("owner")
            self.assertEqual(inspect.await_count, 1)

    async def test_registration_requires_expected_quote_and_unclaimed_subnet(self):
        good = dict(
            wallet_owned_subnets=[],
            alken_named_subnets=[],
            pending_registrations=0,
            active_non_root_subnets=10,
            pending_dissolutions=0,
            network_limit=100,
            registration_cost_test_tao="1",
            endpoint=status.TESTNET_ALIAS,
        )
        cases = [
            {"registration_cost_test_tao": "1.000000001"},
            {"wallet_owned_subnets": [7]},
            {"alken_named_subnets": [8]},
            {"pending_registrations": 1},
            {"network_limit": 10},
        ]
        with (
            patch("pathlib.Path.read_text", return_value='{"ss58Address":"owner"}'),
            patch.object(register.os, "execv") as run,
            redirect_stdout(io.StringIO()),
        ):
            for change in cases:
                with (
                    self.subTest(change=change),
                    patch.object(register, "inspect", AsyncMock(return_value=good | change)),
                ):
                    with self.assertRaises(SystemExit):
                        await register.main()
            run.assert_not_called()
            with patch.object(register, "inspect", AsyncMock(return_value=good)):
                await register.main()
            args = run.call_args.args[1]
            self.assertEqual(
                args[1:],
                [
                    "tx",
                    "register-subnet",
                    "--network",
                    status.TESTNET_ALIAS,
                    "--wallet",
                    "alken",
                    "--wallet-hotkey",
                    "validator1",
                ],
            )
