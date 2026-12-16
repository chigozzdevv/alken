"""North American settlement prices and measured renewable production.

Public entry point returns a complete local operating day on the UTC grid.
The location for system-wide solar/wind generation is the market identifier.
"""

import csv
import io
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo

import gridstatus
import pandas as pd
import requests

from alken.rounds import MARKETS, intervals

NORTH_AMERICA = {"ercot", "caiso", "pjm", "miso", "spp", "nyiso", "iso-ne", "ieso"}
FIVE_MINUTES = timedelta(minutes=5)
ISONE_IDS = {".H.INTERNAL_HUB": gridstatus.ISONE.hubs["H.INTERNAL_HUB"], **gridstatus.ISONE.zones}
ERCOT_GENERATION = {
    "solar": "/np4-746-cd/spp_actual_5min_avg_values_geo",
    "wind": "/np4-743-cd/wpp_actual_5min_avg_values_geo",
}
ERCOT_CREDENTIALS = (
    "ERCOT_API_USERNAME",
    "ERCOT_API_PASSWORD",
    "ERCOT_PUBLIC_API_SUBSCRIPTION_KEY",
)


class Unavailable(ValueError):
    """The operator has not supplied verifiable values for every interval."""


def _number(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise Unavailable("invalid number in operator report") from None
    if not result.is_finite():
        raise Unavailable("missing or nonfinite number in operator report")
    return result


def _checked(frame, starts, step, column, location_column=None, location=None):
    if location_column:
        frame = frame.loc[frame[location_column] == location]
    values = {}
    end = starts[-1] + step
    for start, finish, value in frame[["Interval Start", "Interval End", column]].itertuples(
        index=False, name=None
    ):
        if pd.isna(start) or pd.isna(finish) or start.tzinfo is None or finish.tzinfo is None:
            raise Unavailable("missing time zone or timestamp in operator report")
        start, finish = start.astimezone(UTC), finish.astimezone(UTC)
        if not starts[0] <= start < end:
            continue
        if start in values or finish - start != step:
            raise Unavailable("duplicate interval or unexpected interval length")
        values[start] = _number(value)
    expected = set(starts)
    if values.keys() != expected:
        unexpected = values.keys() - expected
        detail = f", plus {len(unexpected)} unexpected timestamp" if unexpected else ""
        if len(unexpected) > 1:
            detail += "s"
        raise Unavailable(
            f"operator report covers {len(values.keys() & expected)} of {len(starts)} "
            f"expected intervals{detail}"
        )
    return [(t, values[t]) for t in starts]


def _caiso_fuel(day, series, starts):
    # The CSV's local clock repeats in file order on the autumn transition.
    url = f"https://www.caiso.com/outlook/history/{day:%Y%m%d}/fuelsource.csv"
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    return california_generation(response.content, series, starts)


def california_generation(content, series, starts):
    records = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
    tz = ZoneInfo(MARKETS["caiso"].timezone)
    output = []
    for record in records:
        clock = record["Time"].strip()
        # The report can leave empty placeholders for nonexistent spring slots.
        if not clock or not any(str(v or "").strip() for k, v in record.items() if k != "Time"):
            continue
        if len(output) == len(starts) and clock in ("0:00", "00:00", "24:00"):
            continue
        if len(output) == len(starts):
            raise Unavailable("unexpected trailing generation row")
        tick = starts[len(output)]
        if clock.zfill(5) != tick.astimezone(tz).strftime("%H:%M"):
            raise Unavailable("missing or out-of-order California generation interval")
        output.append((tick, _number(record[series.title()])))
    if len(output) != len(starts):
        raise Unavailable("incomplete California generation day")
    return output


def _ercot_api():
    from gridstatus.ercot_api.ercot_api import ErcotAPI

    missing = [name for name in ERCOT_CREDENTIALS if not os.getenv(name)]
    if missing:
        raise Unavailable(f"ERCOT registered API requires {', '.join(missing)}")
    return ErcotAPI()


def _ercot_fuel(day, series, starts):
    frame = _ercot_api().hit_ercot_api(
        ERCOT_GENERATION[series],
        intervalEndingFrom=datetime.combine(day, datetime.min.time()),
        intervalEndingTo=datetime.combine(day + timedelta(days=1), datetime.min.time()),
    )
    # Each five-minute report repeats an hour of observations. Use the latest
    # published observation for each ending interval. Never use forecast/HSL.
    cols = {str(c).replace("_", "").replace(" ", "").lower(): c for c in frame}
    required = ["intervalending", "dstflag", "posteddatetime", "gensystemwide"]
    if not set(required) <= cols.keys():
        raise Unavailable("ERCOT actual generation fields missing")
    observations = {}
    frame = frame.sort_values(cols["posteddatetime"], ascending=False)
    for ending, flag, posted, value in frame[[cols[k] for k in required]].itertuples(
        index=False, name=None
    ):
        flag = str(flag).casefold()
        if flag not in {"y", "n", "true", "false", "0", "1"}:
            raise Unavailable("unknown ERCOT repeated-hour flag")
        end = pd.Timestamp(ending)
        if end.tzinfo is None:
            end = end.tz_localize("America/Chicago", ambiguous=flag in {"false", "n", "0"})
        tick = end.tz_convert("UTC") - FIVE_MINUTES
        revision, value = pd.Timestamp(posted), _number(value)
        if pd.isna(revision):
            raise Unavailable("missing ERCOT publication time")
        if tick not in observations or revision > observations[tick][0]:
            observations[tick] = (revision, value)
        elif revision == observations[tick][0] and value != observations[tick][1]:
            raise Unavailable("conflicting ERCOT revisions for one interval")
    if any(t not in observations for t in starts):
        raise Unavailable("incomplete ERCOT generation day")
    return [(t, observations[t][1]) for t in starts]


def _generation(day, market, series, starts, step, *, fuel_report=None):
    source_starts = tuple(
        starts[0] + i * FIVE_MINUTES for i in range(len(starts) * (step // FIVE_MINUTES))
    )
    if fuel_report is None:
        source = (_caiso_fuel if market == "caiso" else _ercot_fuel)(day, series, source_starts)
    else:
        source = california_generation(fuel_report, series, source_starts)
    n = step // FIVE_MINUTES
    if [t for t, _ in source] != list(source_starts):
        raise Unavailable("invalid measured generation intervals")
    with localcontext() as ctx:
        ctx.prec = 50
        # A negative net reading represents station consumption, with no energy
        # available from the plant in that interval. Keep original bytes as published.
        return [
            (t, sum(max(v, Decimal(0)) for _, v in source[i * n : (i + 1) * n]) / n)
            for i, t in enumerate(starts)
        ]


def _nyiso(day, ahead, location):
    iso = gridstatus.NYISO()
    dataset = "damlbmp" if ahead else "realtime"

    # Daily zonal RT reports label interval ENDS. Fetch the next file if it
    # holds midnight, the final interval of the requested operating day.
    def read(which):
        frame = iso._download_nyiso_archive(
            date=which, dataset_name=dataset, filename=f"{dataset}_zone"
        )
        return frame.loc[frame["Name"] == location].rename(
            columns={"Name": "Location", "LBMP ($/MWHr)": "LMP"}
        )

    frame = read(day)
    if not ahead:
        next_day = day + timedelta(days=1)
        midnight = pd.Timestamp(next_day, tz=MARKETS["nyiso"].timezone)
        if not (frame["Interval End"] == midnight).any():
            last = read(next_day)
            frame = pd.concat([frame, last[last["Interval End"] == midnight]])
    return frame


def _miso_pricing(day, location, ahead, key):
    """One hub fits on one Data Exchange page. Use its current edition as a unit."""
    product = "day-ahead" if ahead else "real-time"
    params = {"node": location}
    if not ahead:
        # Filtering on Preliminary loses older operating days once MISO finalizes them.
        params["timeResolution"] = "5min"
    response = requests.get(
        f"https://apim.misoenergy.org/pricing/v1/{product}/{day}/lmp-expost",
        params=params,
        headers={"Ocp-Apim-Subscription-Key": key},
        allow_redirects=False,
        timeout=30,
    )
    if response.status_code in {401, 403}:
        return None
    if response.status_code != 200:
        raise Unavailable(f"miso price unavailable (operator HTTP {response.status_code})")
    body = response.json(parse_float=Decimal)
    page, records = body["page"], body["data"]
    if (
        page["pageNumber"] != 1
        or page["totalPages"] != 1
        or page["lastPage"] is not True
        or page["totalElements"] != len(records)
        or not records
    ):
        raise Unavailable("incomplete MISO pricing response")
    if not ahead:
        editions = {row["preliminaryFinal"] for row in records}
        if editions not in ({"Preliminary"}, {"Final"}):
            raise Unavailable("mixed or unknown MISO pricing edition")
    zone = ZoneInfo(MARKETS["miso"].timezone)
    prices = []
    for row in records:
        interval = row["timeInterval"]
        if row["node"] != location or interval["resolution"] != ("hourly" if ahead else "5min"):
            raise Unavailable("wrong MISO pricing location or resolution")
        # Unlike the rolling public report, Data Exchange gives both endpoints in EST.
        start = pd.Timestamp(interval["start"]).tz_localize(zone)
        finish = pd.Timestamp(interval["end"]).tz_localize(zone)
        if start.date() != day:
            raise Unavailable("wrong MISO pricing day")
        prices.append((start, finish, location, row["lmp"]))
    return pd.DataFrame(prices, columns=["Interval Start", "Interval End", "Location", "LMP"])


def _price(market, mechanism, day, location, starts, step):
    ahead = mechanism == "day-ahead"
    product = "DAY_AHEAD_HOURLY" if ahead else "REAL_TIME_5_MIN"
    start = pd.Timestamp(day, tz=MARKETS[market].timezone)
    end = start + pd.DateOffset(days=1)
    column, loc_col, actual_location = "LMP", "Location", location
    if market == "ercot":
        column = "SPP"
        if os.getenv("ERCOT_PUBLIC_API_SUBSCRIPTION_KEY"):
            api = _ercot_api()
            fetch = api.get_spp_day_ahead_hourly if ahead else api.get_spp_real_time_15_min
            frame = fetch(start, end=end)
        else:
            frame = gridstatus.Ercot().get_spp(
                start, market=product if ahead else "REAL_TIME_15_MIN", locations=[location]
            )
    elif market == "caiso":
        frame = gridstatus.CAISO().get_lmp(start, market=product, end=end, locations=[location])
    elif market == "pjm":
        # Alken's Western Hub is pricing node 51217. The dataset-wide methods
        # fetch every node, whereas this public interface filters at source.
        if not os.getenv("PJM_API_KEY"):
            raise Unavailable("PJM Data Miner requires PJM_API_KEY")
        frame = gridstatus.PJM().get_lmp(start, market=product, end=end, locations=[51217])
        loc_col = "Location Name"
    elif market == "miso":
        iso = gridstatus.MISO()
        today = datetime.now(ZoneInfo(MARKETS[market].timezone)).date()
        key = os.getenv("MISO_API_PRICING_SUBSCRIPTION_KEY")
        frame = _miso_pricing(day, location, ahead, key) if key and day < today else None
        if frame is None:
            if ahead:
                frame = iso.get_lmp_day_ahead_hourly(start)
            elif day >= today - timedelta(days=1):
                frame = iso.get_lmp_real_time_5_min(start)
                # Public reports group by interval END. Yesterday's last five minutes
                # can appear at 00:00 EST in today's rolling report.
                frame = frame.loc[frame["Location"] == location]
                if day < today and not (frame["Interval End"] == end).any():
                    rolling = iso.get_lmp_real_time_5_min(end)
                    midnight = rolling.loc[
                        (rolling["Location"] == location) & (rolling["Interval End"] == end)
                    ]
                    frame = pd.concat([frame, midnight])
            else:
                frame = iso.get_lmp_real_time_5_min_final(start)
    elif market == "spp":
        iso = gridstatus.SPP()
        frame = (
            iso.get_lmp_day_ahead_hourly(start)
            if ahead
            else iso.get_lmp_real_time_5_min_by_location(start, use_daily_files=True)
        )
    elif market == "nyiso":
        frame = _nyiso(day, ahead, location)
    elif market == "iso-ne":
        iso = gridstatus.ISONE()
        frame = iso.get_lmp(start, market=product, include_id=True)
        loc_col = "Location Id"
        frame[loc_col] = pd.to_numeric(frame[loc_col], errors="raise")
        actual_location = ISONE_IDS[location]
    else:
        iso = gridstatus.IESO()
        actual_location = "ONZP"
        frame = (
            iso.get_lmp_day_ahead_hourly_ontario_zonal(start)
            if ahead
            else iso.get_lmp_real_time_5_min_ontario_zonal(start, end=end, error="raise")
        )
    return _checked(frame, starts, step, column, loc_col, actual_location)


def rows(market, mechanism, day: date, series="price", location=None, *, archive=None):
    """Fetch one product/day; optionally archive each (official locator, bytes)."""
    if market not in NORTH_AMERICA or series not in {"price", "solar", "wind"}:
        raise ValueError("unsupported North American market or series")
    starts = intervals(day, market, mechanism)
    if series == "price":
        location = MARKETS[market].locations[0] if location is None else location
        if location not in MARKETS[market].locations:
            raise ValueError("unsupported price location")
    elif market not in {"ercot", "caiso"} or location not in (None, market):
        raise ValueError("unsupported generation region")
    # The PJM SDK logs request headers. An isolated reader also keeps that
    # logger away from application logs when the caller only needs the rows.
    if archive is not None or (market == "pjm" and os.getenv("PJM_API_KEY")):
        from ._gridstatus_archive import fetch

        return fetch(market, mechanism, day, series, location, archive)
    return _read(market, mechanism, day, series, location, starts)


def _read(market, mechanism, day, series, location, starts):
    step = starts[1] - starts[0]
    try:
        if series == "price":
            return _price(market, mechanism, day, location, starts, step)
        return _generation(day, market, series, starts, step)
    except Unavailable:
        raise
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else "unknown"
        raise Unavailable(f"{market} {series} unavailable (operator HTTP {code})") from None
    except HTTPError as exc:
        raise Unavailable(f"{market} {series} unavailable (operator HTTP {exc.code})") from None
    except URLError as exc:
        raise Unavailable(f"{market} {series} unavailable ({type(exc.reason).__name__})") from None
    except Exception as exc:  # noqa: BLE001 - upstream SDKs have no common exception class
        # A transport exception may include an authenticated URL.
        raise Unavailable(f"{market} {series} unavailable ({type(exc).__name__})") from None
