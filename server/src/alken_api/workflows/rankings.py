import json
from decimal import Decimal

from alken.chain.signing import public_key
from alken.rounds import ACTIVE_LOCATIONS, on

from ..errors import APIError
from ..selection import candidates
from ..store import digest, encode
from ..validation import num, risk_options


class Rankings:
    def publish_ranking(self, mechanism, market, template, rows, *, reference):
        """Called only by the operator's verified scoring pipeline. No HTTP ingestion route."""
        with self.store.connection(write=True) as db:
            self._write_rank(db, mechanism, market, template, rows, reference, self.now())

    @staticmethod
    def _write_rank(db, mechanism, market, template, rows, reference, at):
        if (
            mechanism not in {"day-ahead", "real-time"}
            or market not in ACTIVE_LOCATIONS
            or template not in {"storage", "producer", "consumer"}
            or not reference
        ):
            raise ValueError("invalid ranking group or revision")
        scores = []
        for row in rows:
            hotkey = row["hotkey"]
            public_key(hotkey)
            score = num(row["score"], high=1)
            if type(row["eligible"]) is not bool:
                raise ValueError("invalid eligibility flag")
            entry = {"hotkey": hotkey, "score": str(score), "eligible": row["eligible"]}
            if "metrics" in row:
                entry.update(metrics=row["metrics"], rule=row.get("rule"))
            scores.append(entry)
        if len({r["hotkey"] for r in scores}) != len(scores):
            raise ValueError("duplicate eligible hotkey")
        scores.sort(key=lambda r: (Decimal(r["score"]).copy_negate(), public_key(r["hotkey"])))
        data = encode(scores)
        group = (mechanism, market, template)
        last = db.execute(
            "SELECT reference,scores FROM rankings WHERE mechanism=? AND market=? AND template=? ORDER BY at DESC LIMIT 1",
            group,
        ).fetchone()
        db.execute(
            "INSERT OR IGNORE INTO ranking_checks VALUES(?,?,?,?,?)",
            (*group, reference, at),
        )
        if last and last["reference"] == reference:
            if last["scores"] != data:
                raise ValueError("conflicting ranking with same revision")
            return
        db.execute(
            """INSERT INTO rankings VALUES(?,?,?,?,?,?) ON CONFLICT(mechanism,market,template,at)
                      DO UPDATE SET scores=excluded.scores,reference=excluded.reference""",
            (*group, at, data, reference),
        )

    def publish_window(
        self, journal, registrations, *, as_of, mechanism, owner, genesis, netuid, certificates=None
    ):
        """One atomic publication from a locally verified certificate journal and chain membership."""
        ranked = journal.ranking(
            registrations,
            as_of=as_of,
            mechanism=mechanism,
            owner=owner,
            genesis=genesis,
            netuid=netuid,
            certificates=certificates,
        )
        buckets = {}
        for hotkey, groups in ranked["pairs"].items():
            for group, score in groups.items():
                buckets.setdefault(group, []).append(
                    {
                        "hotkey": hotkey,
                        "score": score,
                        "eligible": hotkey in ranked["eligible"],
                        "rule": ranked["rule"],
                        "metrics": ranked["metrics"][hotkey][group],
                    }
                )
        evidence = {
            "rule": ranked["rule"],
            "reliability": ranked["reliability"],
            "genesis": genesis,
            "netuid": netuid,
            "mechanism": mechanism,
            "through_day": str(as_of),
            "owner_hotkey": owner,
            "registrations": {key: v.isoformat() for key, v in registrations.items()},
            "certificates": ranked["certificates"],
            "unscored": [
                {"market": market, "template": kind, "hotkey": key, "metrics": metrics}
                for key, groups in sorted(ranked["metrics"].items())
                for (market, kind), metrics in sorted(groups.items())
                if (market, kind) not in ranked["pairs"][key]
            ],
            "scores": [
                [market, kind, sorted(rows, key=lambda row: row["hotkey"])]
                for (market, kind), rows in sorted(buckets.items())
            ],
        }
        reference = "window_" + digest(evidence)
        with self.store.connection(write=True) as db:
            db.execute(
                "INSERT OR IGNORE INTO window_evidence VALUES (?,?)", (reference, encode(evidence))
            )
            at = self.now()
            markets = {
                market for r in on(as_of) if r.mechanism == mechanism for market in r.markets
            }
            for market in sorted(markets):
                kinds = (
                    ("storage", "consumer", "producer")
                    if market in {"ercot", "caiso"}
                    else ("storage", "consumer")
                )
                for kind in kinds:
                    self._write_rank(
                        db, mechanism, market, kind, buckets.get((market, kind), []), reference, at
                    )
        return {
            "reference": reference,
            "eligible_pairs": sum(item["eligible"] for rows in buckets.values() for item in rows),
        }

    def leaderboard(self):
        with self.store.connection() as db:
            rows = db.execute("""SELECT r.* FROM rankings r WHERE at=(SELECT max(at) FROM rankings
                WHERE mechanism=r.mechanism AND market=r.market AND template=r.template)
                ORDER BY mechanism,market,template""")
            return [
                {
                    "mechanism": r["mechanism"],
                    "market": r["market"],
                    "template": r["template"],
                    "scores": json.loads(r["scores"]),
                    "reference": r["reference"],
                    **(
                        {
                            "attribution": "Contains BMRS data © Elexon Limited copyright and database right 2026."
                        }
                        if r["market"] == "gb"
                        else {}
                    ),
                }
                for r in rows
            ]

    def window_evidence(self, reference):
        with self.store.connection() as db:
            row = db.execute(
                "SELECT evidence FROM window_evidence WHERE reference=?", (reference,)
            ).fetchone()
        if row is None:
            raise APIError(404, "unknown public ranking revision")
        return json.loads(row["evidence"])

    def available_planners(self, risk_preference="balanced", max_loss_per_mw=None, *, owner=None):
        options = {"risk_preference": risk_preference}
        if max_loss_per_mw is not None:
            options["max_loss_per_mw"] = max_loss_per_mw
        risk_options(options)
        with self.store.connection() as db:
            db.execute("BEGIN")
            now = self.now()
            result = []
            for group in db.execute(
                "SELECT DISTINCT mechanism,market,template FROM rankings ORDER BY 1,2,3"
            ):
                rows, decision = candidates(
                    db, tuple(group), now, options, private=True, freeze=False, owner=owner
                )
                if rows:
                    entry = {**dict(group), "scores": rows, "reference": decision["reference"]}
                    if group["market"] == "gb":
                        entry["attribution"] = (
                            "Contains BMRS data © Elexon Limited copyright and database right 2026."
                        )
                    result.append(entry)
            return result
