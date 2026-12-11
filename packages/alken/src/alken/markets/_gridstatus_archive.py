"""Record gridstatus downloads in an isolated reader, including pandas' urllib calls."""

import hashlib
import io
import json
import subprocess
import sys
import tempfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib import request, response
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import requests

# Keep official public report parameters; discard access keys, signatures,
# auth/identity responses, third-party services and request headers.
OPERATORS = (
    "ercot.com",
    "caiso.com",
    "pjm.com",
    "misoenergy.org",
    "spp.org",
    "nyiso.com",
    "nysdi.com",
    "iso-ne.com",
    "ieso.ca",
)
PUBLIC_QUERY = {
    "path",
    "reporttypeid",
    "doclookupid",
    "docid",
    "docids",
    "queryname",
    "startdatetime",
    "enddatetime",
    "version",
    "market_run_id",
    "node",
    "resultformat",
    "pnode_id",
    "datetime_beginning_ept",
    "datetime_beginning_utc",
    "pagenum",
    "rowcount",
    "startrow",
    "page",
    "size",
    "sort",
    "dir",
    "filter",
    "type",
    "market",
    "interval",
    "timeresolution",
    "preliminaryfinal",
    "intervalendingfrom",
    "intervalendingto",
    "posteddatetimefrom",
    "posteddatetimeto",
    "fields",
    "isactive",
    "row_is_current",
    "postdatetimefrom",
    "postdatetimeto",
}


def _locator(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if not any(host == d or host.endswith("." + d) for d in OPERATORS):
        return None
    if parts.scheme not in ("http", "https") or any(
        key in parts.path.lower() for key in ("oauth", "token", "/login", "/identity", "/authorize")
    ):
        return None
    query = [(k, v) for k, v in parse_qsl(parts.query) if k.lower() in PUBLIC_QUERY]
    return urlunsplit((parts.scheme, host, parts.path, urlencode(sorted(query)), ""))


def _report_locator(method, url, content_type, body=None):
    locator = _locator(url)
    if not locator or "text/html" in content_type.lower():
        return None
    if method == "GET":
        return locator
    # ERCOT returns the original archive ZIP via a read-only POST. Preserve the
    # public document IDs required to retrieve that exact package.
    parts = urlsplit(locator)
    if (
        method == "POST"
        and parts.hostname == "api.ercot.com"
        and "/archive/" in parts.path
        and parts.path.endswith("/download")
    ):
        try:
            ids = json.loads(body)["docIds"]
        except (TypeError, KeyError, ValueError):
            return None
        if (
            isinstance(ids, list)
            and ids
            and all(str(i).isascii() and str(i).isdecimal() for i in ids)
        ):
            return "POST " + locator + " docIds=" + ",".join(str(i) for i in ids)
    return None


def _capture(directory):
    def save(locator, data):
        if not locator:
            return
        digest = hashlib.sha256(data).hexdigest()
        # Multiple sources may serve identical bytes at different locators.
        (directory / (digest + ".bin")).write_bytes(data)
        (directory / (uuid4().hex + ".json")).write_text(json.dumps([locator, digest]))

    send = requests.Session.send

    def recording_send(session, prepared, **kwargs):
        result = send(session, prepared, **kwargs)
        if result.status_code == 200:
            locator = _report_locator(
                prepared.method, result.url, result.headers.get("Content-Type", ""), prepared.body
            )
            if locator:
                save(locator, result.content)
        return result

    original_open = request.OpenerDirector.open

    def recording_open(opener, *args, **kwargs):
        original = original_open(opener, *args, **kwargs)
        locator = _report_locator("GET", original.url, original.headers.get("Content-Type", ""))
        if original.status != 200 or not locator:
            return original
        with original:
            data = original.read()
            save(locator, data)
            return response.addinfourl(
                io.BytesIO(data), original.headers, original.url, original.status
            )

    # These are process-local hooks: gridstatus has no common transport API.
    requests.Session.send = recording_send
    request.OpenerDirector.open = recording_open


def fetch(market, mechanism, day, series, location, archive):
    from .north_america import Unavailable

    with tempfile.TemporaryDirectory(prefix="alken-source-") as dirname:
        folder = Path(dirname)
        args = [
            sys.executable,
            "-m",
            __name__,
            dirname,
            market,
            mechanism,
            day.isoformat(),
            series,
            location or "",
            "archive" if archive is not None else "rows",
        ]
        try:
            completed = subprocess.run(
                args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600, check=False
            )
        except subprocess.TimeoutExpired:
            raise Unavailable("operator archive download timed out") from None
        if completed.returncode:
            error = folder / "error"
            raise Unavailable(
                error.read_text() if error.exists() else "operator archive download failed"
            )
        sources = {tuple(json.loads(path.read_text())) for path in folder.glob("*.json")}
        if archive is not None and not sources:
            raise Unavailable("no original operator report captured")
        for locator, digest in sorted(sources):
            data = (folder / (digest + ".bin")).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise Unavailable("captured source digest mismatch")
            archive(locator, data)
        return [
            (datetime.fromisoformat(t), Decimal(v))
            for t, v in json.loads((folder / "rows").read_text())
        ]


if __name__ == "__main__":
    from alken.rounds import intervals

    from .north_america import Unavailable, _read

    _, tmp, market, mechanism, operating_day, series, location, mode = sys.argv
    folder = Path(tmp)
    if mode == "archive":
        _capture(folder)
    try:
        day = date.fromisoformat(operating_day)
        data = _read(
            market, mechanism, day, series, location or None, intervals(day, market, mechanism)
        )
    except Unavailable as exc:
        (folder / "error").write_text(str(exc))
        sys.exit(1)
    (folder / "rows").write_text(json.dumps([(t.isoformat(), str(v)) for t, v in data]))
