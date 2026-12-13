"""Synthetic data only. Nothing here opens the kickoff SQLite files."""

from contextlib import closing
import sqlite3
import pytest
from cortex.engine import inventory, divisible_baseline, line
from cortex.store import Archive
from cortex.temporal import Policy
from cortex.metrics import pool

SCHEMA = {
    "ads": "ad_id,campaign_id,ad_copy,cta,media_path,ad_source,brand",
    "case_scopes": "scope_id,case_id,country,region,audience,platform,channel,device,os,language,age_band,eligible,max_spend_usd",
    "delivery_report": "delivery_id,scope_id,delivery_date,impressions,clicks,interactions,video_starts,spend_usd,ad_id",
    "outcome_reports": "report_id,delivery_id,event,stage,count,reported_on,settles_on,measurement_definition",
    "secondary_reports": "report_id,delivery_id,metric,numerator,denominator,window_days,reported_on,settles_on",
    "ad_limits": "limit_id,scope_id,ad_id,max_spend_usd,remaining_capacity,effective_on,reported_on,reason",
    "video_segment_metrics": "segment_report_id,delivery_id,segment_start_ms,segment_end_ms,playbacks_at_start,playbacks_at_end,cta_clicks,reported_on",
    "ab_tests": "comparison_id,arm_id,delivery_id,assignment_method,changed_element,held_fixed,reported_on",
}
OLD = "2026-01-01"
NOW = "2026-01-02"
LATE = "2026-01-03"


@pytest.fixture
def build(tmp_path):
    def create(*, mutate=lambda tables: None, reverse=False):
        root = tmp_path / str(len(list(tmp_path.iterdir())))
        (root / "campaign_briefs").mkdir(parents=True)
        (root / "campaign_briefs" / "b.md").write_text("campaign_999")
        (root / "media").mkdir()
        for name in ("one", "two"):
            (root / "media" / name).touch()
        header = "case_id,campaign_id,question,as_of,decision_deadline,budget_usd,objective,success_event,outcome_value_usd,incentive_cost_usd,secondary_metric,secondary_operator,secondary_limit_pct\n"
        (root / "marketing_requests.csv").write_text(
            header
            + "".join(
                f"{key},campaign_999,Same?,{NOW},{LATE},20,cost_per_outcome,sale,,,loss,<=,10\n"
                for key in ["alpha", "beta"]
            )
        )
        (root / "sample_marketing_requests.csv").write_text(header)
        data = {name: [] for name in SCHEMA}
        for scope, key, eligible, cap in [
            ("A", "alpha", 1, 12),
            ("B", "beta", 1, 10),
            ("P", None, None, None),
        ]:
            data["case_scopes"].append(
                (
                    scope,
                    key,
                    "US",
                    None,
                    "all",
                    "platform",
                    "channel",
                    None,
                    None,
                    None,
                    None,
                    eligible,
                    cap,
                )
            )
        for ad in ["one", "two", "peer"]:
            data["ads"].append(
                (
                    ad,
                    "campaign_999",
                    "real copy",
                    "CTA",
                    "media/one\nmedia/two",
                    "peer" if ad == "peer" else "campaign",
                    "brand",
                )
            )
        for delivery, scope, ad, n in [
            ("D", "A", "one", 10),
            ("E", "A", "two", 5),
            ("F", "B", "one", 3),
            ("G", "P", "peer", 50),
        ]:
            data["delivery_report"].append(
                (delivery, scope, OLD, 100, 25, None, None, 10, ad)
            )
            data["outcome_reports"].append(
                (delivery + "u", delivery, "sale", "outcome", n, NOW, None, "signed")
            )
            data["secondary_reports"].append(
                (delivery + "v", delivery, "loss", 1, 10, 7, NOW, None)
            )
        data["ad_limits"].append(("limit", "A", "one", 5, None, NOW, NOW, "signed"))
        data["outcome_reports"].extend(
            [
                ("prior", "D", "sale", "outcome", 20, OLD, None, None),
                ("start", "D", "start", "funnel", 20, OLD, None, None),
            ]
        )
        data["secondary_reports"].append(("old", "D", "loss", 5, 10, 7, OLD, None))
        data["video_segment_metrics"].append(("seg", "D", 0, 1000, 100, 80, 3, NOW))
        data["ab_tests"] = [
            ("trial", arm, d, "random", "copy", "offer", NOW)
            for arm, d in [("a", "D"), ("b", "E")]
        ]
        mutate(data)
        for table, fields in SCHEMA.items():
            with closing(sqlite3.connect(root / (table + ".sqlite"))) as db:
                db.execute(f"create table {table} ({fields})")
                marks = ",".join("?" for _ in fields.split(","))
                db.executemany(
                    f"insert into {table} values ({marks})",
                    reversed(data[table]) if reverse else data[table],
                )
                db.commit()
        return Archive(root)

    return create


def test_isolation_and_caps(build):
    with closing(build()) as a:
        t = a.case("alpha")
        inv = inventory(t)
        other = inventory(a.case("beta"))
        assert inv.request.question == other.request.question
        assert inv.candidates[0].metrics["max_confirmed_outcomes"].value == 10
        assert other.candidates[0].metrics["max_confirmed_outcomes"].value == 3
        assert divisible_baseline(inv) == {("A", "one"): 500, ("A", "two"): 700}
        assert all(not c.authorized and c.outstanding for c in inv.candidates)
        assert t.catalog("D").ad_copy == "real copy"
        assert [x.position for x in t.assets("D")] == [1, 2]
        assert set(t.comparisons()["trial"]) == {"a", "b"}
        assert t.peers()[0].ad.ad_source == "peer"
        for key in ("F", "G", "D' OR 1=1 --"):
            with pytest.raises(ValueError):
                t.history(key)
        with pytest.raises(ValueError):
            line(t.peers()[0], inv.request, Policy())
        with pytest.raises(sqlite3.OperationalError):
            a._db.execute("UPDATE ads SET brand='x'")


def test_future_invisible_and_order(build):
    def future(data):
        data["outcome_reports"].append(
            ("SECRET", "D", "sale", "outcome", 100, LATE, None, None)
        )
        data["secondary_reports"].append(("hidden", "D", "loss", 0, 10, 7, LATE, None))
        data["ad_limits"].extend(
            [
                ("soon", "A", "one", 0, None, LATE, NOW, "hidden"),
                ("late", "A", "one", 0, None, NOW, LATE, "hidden"),
            ]
        )
        data["ab_tests"].append(("hidden", "b", "E", "random", "copy", "offer", LATE))
        data["video_segment_metrics"].append(("hidden", "D", 0, 2000, 100, 80, 3, LATE))
        data["delivery_report"].append(
            ("later", "A", LATE, 10, 1, None, None, 1, "one")
        )

    with closing(build()) as a, closing(build(mutate=future, reverse=True)) as b:
        assert (
            inventory(a.case("alpha")).model_dump_json()
            == inventory(b.case("alpha")).model_dump_json()
        )


def test_no_fanout(build):
    with closing(build()) as a:
        c = inventory(a.case("alpha")).candidates[0]
        x = c.lines[0]
        assert x.funnel["start"].value == 50 and x.segments["seg"]["cta"].value == 3
        assert x.outcome.rejected["prior"] == "superseded"
        assert c.metrics["cost_per_outcome"].value == 100
        assert c.metrics["secondary"].value == 10
        with pytest.raises(ValueError):
            pool([x.cohort, x.cohort])


@pytest.mark.parametrize(
    "table,index,field,value",
    [("ads", 0, 1, "wrong"), ("ads", 0, 5, "peer"), ("case_scopes", 0, 1, "beta")],
)
def test_wrong_owner(build, table, index, field, value):
    def corrupt(data):
        row = list(data[table][index])
        row[field] = value
        data[table][index] = tuple(row)

    with closing(build(mutate=corrupt)) as a:
        with pytest.raises(ValueError):
            a.case("alpha").evidence("D")


def test_pending_overrides_numbers(build):
    def mutate(data):
        data["outcome_reports"][0] = (
            "open",
            "D",
            "sale",
            "outcome",
            None,
            NOW,
            LATE,
            None,
        )
        data["secondary_reports"][0] = ("review", "D", "loss", None, 10, 7, NOW, LATE)

    with closing(build(mutate=mutate)) as a:
        c = inventory(a.case("alpha")).candidates[0]
        assert (
            c.metrics["secondary"].status
            == c.metrics["cost_per_outcome"].status
            == "pending"
        )
        assert c.meets_limit is None and not c.quantitative
        assert c.lines[0].outcome.selected.report_id == "open"


def test_definition_and_window(build):
    def mutate(data):
        data["outcome_reports"][0] = (
            "bad",
            "D",
            "sale",
            "outcome",
            99,
            NOW,
            None,
            "Operational dashboard export",
        )
        data["secondary_reports"][0] = ("short", "D", "loss", 0, 100, 2, NOW, None)

    with closing(build(mutate=mutate)) as a:
        t = a.case("alpha")
        assert inventory(t).candidates[0].metrics["secondary"].status == "unavailable"
        c = inventory(t, Policy(window_days=7)).candidates[0]
        assert c.lines[0].outcome.selected.report_id == "prior"
        assert c.meets_limit is False
        partial = inventory(t, Policy(window_days=8)).candidates[0]
        assert (
            partial.metrics["secondary"].status == "partial_window"
            and partial.meets_limit is None
        )


def test_conflicting_limit(build):
    def mutate(data):
        data["ad_limits"].append(
            ("competing", "A", "one", 8, None, NOW, NOW, "alternative")
        )

    with closing(build(mutate=mutate)) as a:
        c = inventory(a.case("alpha")).candidates[0]
        assert not c.quantitative and "conflicting limits" in c.exclusions


def test_roundtrip_and_authority(build):
    def mutate(data):
        data["outcome_reports"].append(
            (
                "priorSigned",
                "E",
                "sale",
                "outcome",
                7,
                OLD,
                None,
                "Signed reconciliation",
            )
        )
        data["outcome_reports"][1] = (
            "refresh",
            "E",
            "sale",
            "outcome",
            100,
            NOW,
            None,
            "dashboard refresh",
        )

    with closing(build(mutate=mutate)) as a:
        inv = inventory(a.case("alpha"))
        assert type(inv).model_validate_json(inv.model_dump_json()) == inv
        x = inv.candidates[1].lines[0]
        assert x.outcome.selected.report_id == "priorSigned"
        assert "authority" in x.outcome.rejected["refresh"]


def test_zero_capacity(build):
    def mutate(data):
        data["ad_limits"].append(("stop", "A", "two", 10, 0, NOW, NOW, "closed"))

    with closing(build(mutate=mutate)) as a:
        inv = inventory(a.case("alpha"))
        assert divisible_baseline(inv) == {("A", "one"): 500}
        assert "no capacity" in inv.candidates[1].exclusions


def test_missing_then_zero(build):
    def mutate(data):
        data["outcome_reports"][0] = (
            "zero",
            "D",
            "sale",
            "outcome",
            0,
            NOW,
            None,
            None,
        )
        data["secondary_reports"].pop(1)

    with closing(build(mutate=mutate)) as a:
        one, two = inventory(a.case("alpha")).candidates
        assert one.metrics["max_confirmed_outcomes"].value == 0
        assert (
            two.meets_limit is None and two.metrics["secondary"].status == "unavailable"
        )
        assert not one.quantitative and not two.quantitative


def test_inventory_release_and_offer(build):
    from cortex.optimizer import Leg, Option, Review, solve
    from cortex.planning import Release, from_inventory

    with closing(build()) as db:
        inv = inventory(db.case("alpha"))
        key = ("A", "one")
        c = inv.candidates[0]
        proof = Release(
            case_id=inv.request.case_id,
            placement=key,
            resolved=c.outstanding,
            refs=("review",),
        )
        assert solve(from_inventory(inv)).spent_cents == 0
        for change in [
            dict(placement=("A", "two")),
            dict(case_id="beta"),
            dict(resolved=c.outstanding[:-1]),
        ]:
            assert not solve(
                from_inventory(inv, releases={key: proof.model_copy(update=change)})
            ).spent_cents
        assert solve(from_inventory(inv, releases={key: proof})).spent_cents == 500
        term = Leg(
            key=key,
            cents=501,
            outcomes=20,
            evidence_count=999,
            review=Review(numerator=1, total=10, refs=("signed",)),
        )

        def book(leg, minimum=0):
            offer = Option(
                name="fixed", legs=(leg,), refs=("signed",), clearance=("offer",)
            )
            return solve(
                from_inventory(
                    inv, offers=(offer,), releases={key: proof}, minimum=minimum
                )
            )

        assert not book(term).spent_cents
        exact = term.model_copy(update=dict(cents=500))
        assert book(exact, 10).spent_cents == 500
        assert not book(exact, 11).spent_cents
        with pytest.raises(ValueError):
            book(term.model_copy(update=dict(key=("P", "peer"))))
