"""Eligible pre-commit observations for the reference miner and customer fallback."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from alken.chain.evidence import digest
from alken.evaluation import read_series
from alken.simulator import available_generation


def editions(archive, scenario, mechanism, location, kind, before):
    prefix = "/".join([scenario["market"], mechanism, location, kind, ""])
    # The archive records UTC publication observations. Select the newest archived
    # edition per historical day using the observation time and insertion order.
    with closing(sqlite3.connect(archive.path)) as db:
        records = db.execute(
            """SELECT series,observed,digest FROM observations
               WHERE substr(series,1,?)=? ORDER BY id DESC""",
            (len(prefix), prefix),
        ).fetchall()
    result = {}
    for series, observed, revision in records:
        day = series[len(prefix) :]
        when = datetime.fromisoformat(observed)
        if when < before and day < scenario["day"] and (day not in result or when > result[day][0]):
            result[day] = (when, revision)
    return result


def historical_inputs(archive, scenario, mechanism, before):
    prices = editions(archive, scenario, mechanism, scenario["location"], "price", before)
    if not prices:
        return None
    data = {}
    sources = []
    observed = []

    def read(meta):
        when, revision = meta
        observed.append(when)
        sources.append(revision)
        return json.loads(archive.read(revision))

    if scenario["template"] == "producer":
        equipment = scenario["asset"]
        gen = editions(
            archive, scenario, mechanism, equipment["generation_region"], equipment["plant"], before
        )
        overlap = prices.keys() & gen.keys()
        if len(gen) < 30 or not overlap:
            return None
        day = max(overlap)
        days = sorted(gen, reverse=True)[:30]
        history = [
            v for hd in days for v in read_series(scenario, read(gen[hd]), hd, generation=True)
        ]
        previous = read_series(scenario, read(gen[day]), day, generation=True)
        data["generation"] = available_generation(
            dict(scenario, intervals=len(previous)), previous, history
        )
    else:
        day = max(prices)
    data["prices"] = read_series(scenario, read(prices[day]), day)
    data.update(source_day=day, published_at=max(observed), reference="archive_" + digest(sources))
    return data
