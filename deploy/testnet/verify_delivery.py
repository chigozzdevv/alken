"""Read one private job and replay its delivery against the exact archived settlement revisions."""

import argparse
import hashlib
import json
import sqlite3
import zlib
from contextlib import closing
from datetime import datetime
from pathlib import Path

from alken.simulator import MODEL_VERSION, project, settle
from alken.simulator.model import fixed_context
from alken_api.access import approved_planners
from alken_api.markets import resolve
from alken_api.selection import candidates
from alken_api.store import digest
from alken_api.validation import operating_job


class Mismatch(ValueError):
    pass


def check(condition, field):
    if not condition:
        raise Mismatch(field)


def readonly(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return closing(db)


def registry_reader(path):
    path = Path(path)
    before = path.stat()
    wal = Path(str(path) + "-wal")
    if wal.exists() or before.st_size > 64 * 1024**2:
        return readonly(path)
    image = bytearray(path.read_bytes())
    after = path.stat()
    if wal.exists() or before.st_ino != after.st_ino or before.st_ctime_ns != after.st_ctime_ns:
        return readonly(path)
    if image[18:20] != b"\x02\x02":
        return readonly(path)
    # SQLite's in-memory reader needs rollback format on a fully checkpointed WAL image.
    image[18:20] = b"\x01\x01"
    db = sqlite3.connect(":memory:")
    db.deserialize(image)
    db.execute("PRAGMA query_only=ON")
    db.row_factory = sqlite3.Row
    return closing(db)


class Revisions:
    def __init__(self, db):
        self.db = db

    def read(self, key):
        row = self.db.execute("SELECT body FROM content WHERE digest=?", (key,)).fetchone()
        if not row:
            raise FileNotFoundError
        body = zlib.decompress(row["body"])
        check(hashlib.sha256(body).hexdigest() == key, "archive digest")
        return body

    def verify(self, scenario, mechanism, manifest):
        market, day = scenario["market"], scenario["day"]

        def observed(kind, date, key, timestamp=None):
            location = scenario["location"] if kind == "price" else market
            series = f"{market}/{mechanism}/{location}/{kind}/{date}"
            match = self.db.execute(
                """SELECT 1 FROM observations WHERE series=? AND digest=?
                   AND (? IS NULL OR observed=?) LIMIT 1""",
                (series, key, timestamp, timestamp),
            ).fetchone()
            check(match, "archive observation")

        price = manifest["price"]
        observed("price", day, price["digest"], price["observed_at"])
        if scenario["template"] == "producer":
            plant, generation = scenario["asset"]["plant"], manifest["generation"]
            observed(plant, day, generation["digest"], generation["observed_at"])
            for date, key in manifest["history"].items():
                observed(plant, date, key)
        return resolve(self, scenario, manifest)


def issued_plan(row, scenario, delivery):
    plan_id = "plan_" + digest({k: v for k, v in delivery.items() if k != "plan_id"})
    check(delivery["plan_id"] == plan_id, "plan ID")
    check(delivery["simulator_version"] == MODEL_VERSION, "simulator version")
    check(delivery["input_revision"] == row["revision"], "delivery revision")
    check(delivery["round"] == scenario["round"] == row["round"], "round")
    for field in ("template", "interval_minutes"):
        check(delivery[field] == scenario[field], "delivery parameters")
    for field in ("asset", "day", "mechanism"):
        check(delivery[field] == row[field], "delivery identity")
    if row["private_proposal"]:
        candidate = json.loads(row["private_proposal"])
        evidence = json.loads(row["evidence"])
        check(delivery["source"] == "miner" and delivery["planner"] == row["assigned"], "planner")
        check(evidence["planner"] == row["assigned"] and evidence["job"] == row["id"], "submission")
        check(evidence["input_revision"] == row["revision"], "submission revision")
        reference = "private_" + digest(
            [row["id"], row["revision"], row["assigned"], evidence["proposal"]]
        )
        plan = project(scenario, evidence["proposal"])
        check(candidate == {"plan": plan, "reference": reference}, "proposal")
    else:
        check(delivery["source"] == "baseline", "source")
        reference, plan = row["baseline_ref"], json.loads(row["baseline"])
        check(
            row["baseline_day"] < row["day"] and row["baseline_published"] < row["commit_at"],
            "baseline cutoff",
        )
    check(reference and reference == delivery["submission_ref"], "submission reference")
    columns = ("net_mw", "load_mw", "output_share", "battery_mw")
    actions = {k: delivery[k] for k in columns if k in delivery}
    check(plan == {"scenario": scenario["id"], **actions}, "delivered actions")
    return plan


def check_assignment(db, row, report, *, observed_at=None):
    inputs = json.loads(row["inputs"])
    automatic = inputs.get("planner_selection") == "automatic"
    allowed = (
        approved_planners(db, row["asset"], row["mechanism"], row["commit_at"])
        if automatic
        else set(inputs.get("authorized_planners", []))
    )
    report.update(
        selection="automatic" if automatic else "explicit" if allowed else "baseline",
        assigned=bool(row["assigned"]),
        submitted=bool(row["private_proposal"]),
    )
    if row["assigned"]:
        check(row["assigned"] in allowed, "planner authorization")
        ranking = json.loads(row["ranking"])
        check(ranking and ranking[0]["hotkey"] == row["assigned"], "frozen ranking")
    else:
        check(not row["private_proposal"], "unassigned submission")
    if not automatic or observed_at is None or row["ranking"] is None:
        return
    cutoff = row["commit_at"]
    scenario = json.loads(row["scenario"])
    group = row["mechanism"], scenario["market"], scenario["template"]
    ranking = json.loads(row["ranking"])
    decision = json.loads(row["selection"])
    check(all(item["hotkey"] in allowed for item in ranking), "ranking authorization")
    report["approval_count"] = len(allowed)
    report["candidate_count"] = len(ranking)
    report["decision_digest"] = digest(
        [row["id"], row["revision"], cutoff, sorted(allowed), decision, ranking, row["assigned"]]
    )
    check(observed_at >= cutoff, "premature selection")
    # Availability history is retained for one day after the cutoff.
    if observed_at - cutoff >= 86400:
        report["cutoff_replay"] = "expired"
        return
    ranked, evidence = candidates(
        db,
        group,
        cutoff,
        inputs,
        private=True,
        freeze=True,
        owner=row["owner"],
        before_job=row["id"],
    )
    eligible = [item for item in ranked if item["hotkey"] in allowed]
    check(digest(decision) == digest(evidence), "cutoff evidence")
    check(digest(ranking) == digest(eligible), "cutoff ranking")
    report["cutoff_replay"] = "verified"


def miner_issue(report, now):
    """Check a scheduled pilot against the stage that has actually fallen due."""
    status = report["status"]
    if status in ("unavailable", "mismatch"):
        return report.get("reason", status)
    if status == "pending":
        if now >= datetime.fromisoformat(report["delivery_at"]):
            return "delivery overdue"
        if now >= datetime.fromisoformat(report["cutoff"]) and not report["assigned"]:
            return "no planner assigned"
        return None
    if report.get("source") != "miner":
        return "baseline fallback"
    if status == "delivered" and now >= datetime.fromisoformat(report["checkpoint"]):
        return "settlement overdue"
    if status == "settled" and not report.get("replay_verified"):
        return "settlement unverified"
    return None


@fixed_context
def inspect(row, archive, report, *, economics=False):
    inputs = json.loads(row["inputs"])
    r, scenario = operating_job(
        json.loads(row["spec"]), row["day"], row["mechanism"], inputs, row["id"]
    )
    check(
        scenario["source"] == "private" and digest(scenario) == digest(json.loads(row["scenario"])),
        "starting inputs",
    )
    check(row["revision"] == "inputs_" + digest([scenario, inputs]), "input revision")
    checkpoint = r.checkpoint(scenario["template"])
    check(
        (row["commit_at"], row["close_at"], row["checkpoint"])
        == (r.commit_at.timestamp(), r.reveal_at.timestamp(), checkpoint.timestamp()),
        "schedule times",
    )
    report.update(
        day=str(r.day),
        cutoff=r.commit_at.isoformat(),
        delivery_at=r.reveal_at.isoformat(),
        checkpoint=checkpoint.isoformat(),
        baseline_prepared=bool(row["baseline"]),
    )
    if not row["delivery"]:
        check(not row["result"], "missing delivery")
        return "pending"
    delivery = json.loads(row["delivery"])
    if delivery["status"] == "unavailable" and not row["result"]:
        return "unavailable"
    check(delivery["status"] == "delivered", "delivery status")
    plan = issued_plan(row, scenario, delivery)
    report.update(source=delivery["source"], plan_fingerprint=delivery["plan_id"][5:21])
    if delivery.get("fallback_reason"):
        report["fallback_reason"] = delivery["fallback_reason"]
    if not row["result"]:
        return "delivered"
    result = json.loads(row["result"])
    check(result["status"] == "settled" and result["simulated"] is True, "settlement status")
    for field in ("plan_id", "input_revision", "asset", "day", "mechanism"):
        check(result[field] == delivery[field], "settlement identity")
    if "source_manifest" not in result:
        report["reason"] = "no archive manifest"
        return "unavailable"
    manifest = result["source_manifest"]
    reference = "archive_" + digest(manifest)
    check(reference == result["source_revision"], "source revision")
    with readonly(archive) as db:
        prices, generation = Revisions(db).verify(scenario, r.mechanism, manifest)
    check(row["result_ref"] == digest([reference, prices, generation]), "settlement inputs")
    keys = ("contracted_mwh", "contract_prices", "balancing_mwh")
    contract = {k: inputs[k] for k in keys if k in inputs}
    replay = settle(scenario, plan, prices, generation, **contract)
    fingerprint = digest(replay)
    check(digest(result["result"]) == fingerprint, "simulator replay")
    report.update(intervals=len(prices), result_fingerprint=fingerprint[:16], replay_verified=True)
    if row["baseline"]:
        check(
            row["baseline_day"] < row["day"] and row["baseline_published"] < row["commit_at"],
            "baseline cutoff",
        )
        comparison = settle(scenario, json.loads(row["baseline"]), prices, generation, **contract)
        if result["comparison_status"]["baseline"] == "ready":
            check(digest(result["baseline"]) == digest(comparison), "baseline replay")
        if economics:
            actual, base = replay["profit"], comparison["profit"]
            changed = sum(
                any(
                    channel[i] != comparison["actions"][name][i]
                    for name, channel in replay["actions"].items()
                )
                for i in range(len(prices))
            )
            report["modeled"] = {
                "currency": scenario["currency"],
                "delivered": str(actual) if actual is not None else None,
                "baseline": str(base) if base is not None else None,
                "change": str(actual - base) if None not in (actual, base) else None,
                "changed_intervals": changed,
                "same_plan": plan == json.loads(row["baseline"]),
                "baseline_status": result["comparison_status"]["baseline"],
            }
    return "settled"


def verify(db, job, archive=None, *, economics=False, observed_at=None, raise_read_errors=False):
    report = {}
    try:
        with registry_reader(db) as registry:
            registry.execute("BEGIN")
            row = registry.execute(
                """SELECT j.*, a.spec, a.owner, s.evidence FROM jobs j JOIN assets a ON a.id=j.asset
                   LEFT JOIN submissions s ON s.reference=json_extract(j.private_proposal,'$.reference')
                     AND json_extract(s.evidence,'$.job')=j.id
                   WHERE j.id=? AND j.visibility='private'""",
                (job,),
            ).fetchone()
            if row is None:
                return {"status": "unavailable", "reason": "private job not found"}
            check_assignment(registry, row, report, observed_at=observed_at)
        report["status"] = inspect(
            row, archive or Path(db).with_name("markets.sqlite"), report, economics=economics
        )
    except Mismatch as exc:
        report.update(status="mismatch", reason=str(exc))
    except (OSError, sqlite3.Error):
        if raise_read_errors:
            raise
        report.update(status="unavailable", reason="registry or archive unavailable")
    except (ArithmeticError, KeyError, TypeError, ValueError, AttributeError, zlib.error):
        report.update(status="mismatch", reason="invalid stored evidence")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--job", required=True)
    parser.add_argument(
        "--economics", action="store_true", help="Include private modeled values in local output"
    )
    parser.add_argument(
        "--archive", type=Path, help="Defaults to markets.sqlite alongside the registry"
    )
    args = parser.parse_args(argv)
    report = verify(args.db, args.job, args.archive, economics=args.economics)
    print(json.dumps(report, sort_keys=True))
    return {"settled": 0, "pending": 1, "delivered": 1}.get(report["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
