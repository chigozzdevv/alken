"""Run the customer browser tests against an isolated instance of the API."""

import json
import os
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from alken.chain.signing import ReplayKey
from alken_api import CustomerService
from alken_api.cli import main
from alken_api.reset_mail import mail_path
from ranking_helpers import qualified


def serve(directory, port):
    database = directory / "customer.sqlite"
    service = CustomerService(database)
    rows = [
        qualified(ReplayKey().ss58_address, service.now(), worst_loss_per_mw=loss)
        for loss in ("0", "5")
    ]
    service.publish_ranking("day-ahead", "caiso", "storage", rows, reference="browser-test")
    for row in rows:
        service.set_available(row["hotkey"], True, lease_seconds=600)
    args = ["--db", str(database), "serve", "--port", port]
    if os.environ.get("ALKEN_REPLAY_DAY"):
        source = Path(os.environ["ALKEN_REPLAY_ARCHIVE"]).resolve().as_uri()
        archive = directory / "markets.sqlite"
        with sqlite3.connect(source + "?mode=ro", uri=True) as src, sqlite3.connect(archive) as dst:
            src.backup(dst)
        args.extend(["--archive", str(archive)])
    mailbox = os.getenv("ALKEN_TEST_MAILBOX")
    origin = os.getenv("ALKEN_WEB_ORIGIN", "http://127.0.0.1:3328")

    def capture(email, token, *, kind="reset", message_id=None):
        fd = os.open(mailbox, os.O_APPEND | os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a", encoding="utf8") as out:
            out.write(json.dumps({"to": email, "url": origin + mail_path(kind, token)}) + "\n")

    main(args, sender_factory=lambda: capture if mailbox else None)


if __name__ == "__main__":
    with TemporaryDirectory() as root:
        serve(Path(root), sys.argv[1])
