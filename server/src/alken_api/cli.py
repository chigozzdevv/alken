"""Run Alken's customer service and its trusted operator commands."""

import argparse
import asyncio
import json
import logging
import threading
from datetime import datetime
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, make_server

from alken.chain.evidence import Pending
from alken.markets import Archive

from . import operator
from .archive import prepare_pending, retry_comparisons, settle_pending
from .http import application, preview_application
from .recurrence import schedule_pending
from .replay import LoadReplay
from .service import APIError, CustomerService
from .store import encode
from .webhooks import send_next


class ConcurrentServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def periodic(stop, seconds, task, *args):
    while not stop.is_set():
        try:
            task(*args)
        except Exception:
            logging.getLogger(__name__).exception("%s cycle failed", task.__name__)
        stop.wait(seconds)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="alken-customer.sqlite", help="customer database path")
    sub = parser.add_subparsers(dest="command", required=True)
    preview = sub.add_parser("preview", help="open the private load replay on this computer")
    preview.add_argument("--port", default=8796, type=int)
    preview.add_argument("--archive", default=".alken/rehearsal/miso/reports.sqlite")
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8080, type=int)
    serve.add_argument(
        "--webhook-allowlist",
        type=Path,
        help="trusted local JSON mapping customer IDs to HTTPS callbacks",
    )
    serve.add_argument("--archive", help="local operator market archive used to prepare fallbacks")
    serve.add_argument(
        "--owner-wallet", help="Bittensor wallet name for signing public opt-in lists"
    )
    serve.add_argument("--owner-hotkey", default="default")
    key = sub.add_parser(
        "issue-key", help="provision a customer account or verified planner hotkey"
    )
    key.add_argument("role", choices=("customer", "planner"))
    key.add_argument("subject", help="customer account ID or operator-verified planner SS58 hotkey")
    for action in ("prepare-baseline", "settle-private"):
        p = sub.add_parser(
            action, help="import operator-verified market inputs from a local JSON file"
        )
        p.add_argument("--asset", required=True)
        if action == "settle-private":
            p.add_argument(
                "--solver-seconds",
                type=int,
                default=90,
                help="time limit per comparative optimization",
            )
        p.add_argument("--day", required=True)
        p.add_argument("--mechanism", choices=("day-ahead", "real-time"), required=True)
        p.add_argument("--inputs", required=True, type=Path)
    operator.add_commands(sub)
    args = parser.parse_args(argv)
    if args.command == "preview":
        app = preview_application(Archive(args.archive))
        with make_server("127.0.0.1", args.port, app, server_class=ConcurrentServer) as server:
            print(f"Load replay at http://127.0.0.1:{server.server_port}/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
        return
    signer = None
    if getattr(args, "owner_wallet", None):
        from alken.chain.signing import sign
        from bittensor import Wallet, WalletSigner

        hot = WalletSigner(Wallet(args.owner_wallet, args.owner_hotkey), "hotkey")
        signer = (hot.ss58_address, lambda msg: bytes.fromhex(sign(hot, msg)))
    allow = getattr(args, "webhook_allowlist", None)
    service = CustomerService(
        args.db, signer=signer, webhook_urls=json.loads(allow.read_text()) if allow else {}
    )
    try:
        if args.command == "issue-key":
            print(service.issue_key(args.role, args.subject))
            return
        if args.command in ("prepare-baseline", "settle-private"):
            inputs = json.loads(args.inputs.read_text())
            method = service.settle_plan
            if args.command == "prepare-baseline":
                method = service.prepare_baseline
                inputs["published_at"] = datetime.fromisoformat(inputs["published_at"])
            else:
                inputs["solver_seconds"] = args.solver_seconds
            out = method(args.asset, args.day, args.mechanism, **inputs)
            print(encode(out))
            return
        if args.command != "serve":
            print(encode(asyncio.run(operator.run(service, args))))
            return
    except (APIError, Pending, OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, str(error) + "\n")
    stop = threading.Event()
    archive = Archive(args.archive) if args.archive else None
    app = application(service, replay=LoadReplay(archive) if archive else None)
    with make_server(args.host, args.port, app, server_class=ConcurrentServer) as server:
        tasks = [(1, service.advance), (1, send_next, service), (30, schedule_pending, service)]
        if archive:
            tasks.extend(
                [
                    (30, prepare_pending, service, archive),
                    (30, settle_pending, service, archive),
                    (30, retry_comparisons, service, archive),
                ]
            )
        workers = [
            threading.Thread(target=periodic, args=(stop, *task), daemon=True) for task in tasks
        ]
        for thread in workers:
            thread.start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            for thread in workers:
                thread.join(timeout=1)


if __name__ == "__main__":
    main()
