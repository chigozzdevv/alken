"""Public real-time prices from Elexon and AEMO. All returned times mark interval starts."""

import csv
import io
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from errno import EHOSTUNREACH, ENETUNREACH
from socket import gaierror
from urllib.error import URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


def download(url):
    request = Request(url, headers={"User-Agent": "Alken market adapter", "Accept": "*/*"})
    with urlopen(request, timeout=60) as response:
        return response.read()


def fetch_report(url):
    """Return the report locator and bytes, trying AEMO's other NEM hostname on connection failure."""
    try:
        return url, download(url)
    except OSError as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        failed_connection = isinstance(reason, (gaierror, TimeoutError, ConnectionError)) or (
            getattr(reason, "errno", None) in {EHOSTUNREACH, ENETUNREACH}
        )
        if not failed_connection or not url.startswith(
            "https://www.aemo.com.au/aemo/data/nem/priceanddemand/"
        ):
            raise
    alternate = url.replace("https://www.aemo.com.au/", "https://aemo.com.au/", 1)
    return alternate, download(alternate)


def reports(market, day, location):
    if market == "gb":
        return [f"https://data.elexon.co.uk/bmrs/api/v1/balancing/settlement/system-prices/{day}"]
    if market == "nem":
        month = day.strftime("%Y%m")
        return [
            f"https://www.aemo.com.au/aemo/data/nem/priceanddemand/PRICE_AND_DEMAND_{month}_{location}.csv"
        ]
    # WEM's annual files roll at 08:00 AWST on New Year's Day.
    years = [day.year - 1, day.year] if (day.month, day.day) == (1, 1) else [day.year]
    return [
        f"https://data.wa.aemo.com.au/datafiles/market-clearing-prices-csv/MarketClearingPrices-{y}.csv"
        for y in years
    ]


def parse(market, day, location, content):
    if market == "gb":
        rows = json.loads(content, parse_float=Decimal)["data"]
        for row in rows:
            if row["settlementDate"] != day.isoformat():
                continue
            if row["systemBuyPrice"] != row["systemSellPrice"]:
                raise ValueError(
                    "two different imbalance prices require a different GB settlement model"
                )
            yield datetime.fromisoformat(row["startTime"]).astimezone(UTC), row["systemSellPrice"]
        return
    nem = market == "nem"
    zone = ZoneInfo("Australia/Brisbane" if nem else "Australia/Perth")
    rows = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""))
    for row in rows:
        if nem:
            if row["REGION"] != location or row["PERIODTYPE"] != "TRADE":
                continue
            end = datetime.strptime(row["SETTLEMENTDATE"], "%Y/%m/%d %H:%M:%S")
            start = end - timedelta(minutes=5)
            value = row["RRP"]
        else:
            start = datetime.strptime(row["Dispatch Interval"], "%d/%m/%Y %H:%M:%S")
            value = row["Energy Clearing Price"]
        if start.date() == day:
            yield start.replace(tzinfo=zone).astimezone(UTC), value
