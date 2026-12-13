"""Case-bound queries. No public query accepts a caller-supplied date or SQL."""

import csv
import re
import sqlite3
from pathlib import Path
from .models import (
    Request,
    Brief,
    Scope,
    Ad,
    Asset,
    Delivery,
    Outcome,
    Secondary,
    Assignment,
    Segment,
    Limit,
    History,
    Evidence,
)

TABLES = (
    "case_scopes",
    "ads",
    "delivery_report",
    "outcome_reports",
    "secondary_reports",
    "ab_tests",
    "video_segment_metrics",
    "ad_limits",
)


class Archive:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.requests = {}
        self.samples = []
        for split in ("marketing_requests", "sample_marketing_requests"):
            with (root / f"{split}.csv").open(encoding="utf8", newline="") as f:
                for row in csv.DictReader(f):
                    req = Request.model_validate({k: v or None for k, v in row.items()})
                    if req.case_id in self.requests:
                        raise ValueError("duplicate case")
                    self.requests[req.case_id] = req
                    if split.startswith("sample"):
                        self.samples.append(req.case_id)
        self.briefs = {}
        for p in sorted((root / "campaign_briefs").glob("*.md")):
            text = p.read_text(encoding="utf8")
            (campaign,) = set(re.findall(r"campaign_\d+", text))
            if campaign in self.briefs:
                raise ValueError("ambiguous brief")
            self.briefs[campaign] = Brief(
                campaign_id=campaign, path=p.relative_to(root).as_posix(), text=text
            )
        self._db = sqlite3.connect(":memory:", uri=True)
        self._db.row_factory = sqlite3.Row
        for table in TABLES:
            path = self.root / f"{table}.sqlite"
            self._db.execute(
                "ATTACH ? AS ?", (path.as_uri() + "?mode=ro&immutable=1", "db_" + table)
            )
        self._db.execute("PRAGMA query_only=ON")

    def close(self):
        self._db.close()

    def case(self, key: str):
        return Tools(self, key)


class Tools:
    def __init__(self, archive: Archive, key: str):
        self._archive = archive
        self.request = archive.requests[key]
        self._cut = self.request.as_of.isoformat()

    def _rows(self, model, sql, *args):
        return tuple(
            model.model_validate(dict(row))
            for row in self._archive._db.execute(sql, args)
        )

    def brief(self) -> Brief:
        return self._archive.briefs[self.request.campaign_id]

    def scopes(self) -> tuple[Scope, ...]:
        return self._rows(
            Scope,
            "SELECT * FROM case_scopes WHERE case_id=? ORDER BY scope_id",
            self.request.case_id,
        )

    def deliveries(self, *, peers=False) -> tuple[Delivery, ...]:
        if peers:
            return self._rows(
                Delivery,
                """SELECT d.* FROM delivery_report d JOIN case_scopes USING(scope_id)
    JOIN ads USING(ad_id) WHERE case_id IS NULL AND eligible IS NULL AND ad_source='peer'
    AND campaign_id=? AND delivery_date<=? ORDER BY delivery_id""",
                self.request.campaign_id,
                self._cut,
            )
        return self._rows(
            Delivery,
            """SELECT d.* FROM delivery_report d JOIN case_scopes USING(scope_id)
   WHERE case_id=? AND delivery_date<=? ORDER BY delivery_id""",
            self.request.case_id,
            self._cut,
        )

    def _resolve(self, key: str, peer: bool):
        (d,) = (d for d in self.deliveries(peers=peer) if d.delivery_id == key)
        (s,) = self._rows(
            Scope, "SELECT * FROM case_scopes WHERE scope_id=?", d.scope_id
        )
        (a,) = self._rows(
            Ad,
            "SELECT * FROM ads WHERE ad_id=? AND campaign_id=? AND ad_source=?",
            d.ad_id,
            self.request.campaign_id,
            "peer" if peer else "campaign",
        )
        return d, s, a

    def catalog(self, key: str, *, peer=False) -> Ad:
        return self._resolve(key, peer)[2]

    def assets(self, key: str, *, peer=False) -> tuple[Asset, ...]:
        ad = self.catalog(key, peer=peer)
        refs = []
        for i, path in enumerate(ad.media_path.splitlines(), 1):
            p = (self._archive.root / path).resolve()
            if not p.is_relative_to(self._archive.root / "media") or not p.is_file():
                raise ValueError("invalid asset")
            refs.append(Asset(ad_id=ad.ad_id, path=path, position=i))
        return tuple(refs)

    def history(self, key: str, *, peer=False) -> History:
        d, _, _ = self._resolve(key, peer)

        def visible(model, table, order):
            return self._rows(
                model,
                f"SELECT * FROM {table} WHERE delivery_id=? AND reported_on<=? ORDER BY reported_on,{order}",
                key,
                self._cut,
            )

        return History(
            delivery=d,
            outcomes=visible(Outcome, "outcome_reports", "report_id"),
            secondary=visible(Secondary, "secondary_reports", "report_id"),
            assignments=visible(Assignment, "ab_tests", "comparison_id,arm_id"),
            segments=visible(
                Segment, "video_segment_metrics", "segment_start_ms,segment_report_id"
            ),
        )

    def limits(self, key: str) -> tuple[Limit, ...]:
        d, _, _ = self._resolve(key, False)
        return self._rows(
            Limit,
            """SELECT * FROM ad_limits WHERE scope_id=? AND ad_id=? AND reported_on<=?
   AND effective_on<=? ORDER BY effective_on,reported_on,limit_id""",
            d.scope_id,
            d.ad_id,
            self._cut,
            self._cut,
        )

    def evidence(self, key: str, *, peer=False) -> Evidence:
        _, scope, ad = self._resolve(key, peer)
        return Evidence(
            scope=scope,
            ad=ad,
            assets=self.assets(key, peer=peer),
            history=self.history(key, peer=peer),
            limits=() if peer else self.limits(key),
        )

    def peers(self) -> tuple[Evidence, ...]:
        return tuple(
            self.evidence(d.delivery_id, peer=True) for d in self.deliveries(peers=True)
        )

    def comparisons(self) -> dict[str, dict[str, list[Assignment]]]:
        groups = {}
        for d in self.deliveries():
            for a in self.history(d.delivery_id).assignments:
                groups.setdefault(a.comparison_id, {}).setdefault(a.arm_id, []).append(
                    a
                )
        return groups
