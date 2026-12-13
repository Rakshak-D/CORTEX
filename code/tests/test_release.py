"""Source-selected integration controls. No saved allocations or case keys."""

import json
import hashlib
from pathlib import Path
from copy import deepcopy
from contextlib import closing
import pytest

from cortex.agent import run
from cortex.store import Archive
from evaluation.independent import Original, evaluate
from development import compatible_calls
from release import validate


class Neutral:
    """Answers every sentence as ordinary text, so only parsers set limits."""

    version = "schema-test"

    def call(self, prompt, schema, media):
        return json.dumps(
            {
                name: spec.get("enum", ["unknown"])[-1]
                for name, spec in schema["properties"].items()
            }
        ), dict(input=1, output=1, usd=0)


@pytest.fixture(scope="module")
def cases(tmp_path_factory, private_inputs):
    db = Original()
    root = Path(__file__).resolve().parents[2] / "dataset"
    folder = tmp_path_factory.mktemp("controls")
    with closing(Archive(root)) as archive:

        def get(predicate):
            for k, r in db.requests.items():
                if k not in db.scored or not predicate(r["question"], k, db):
                    continue
                trace = run(archive.case(k), Neutral(), root, folder)
                validate(trace["plan"], r)
                return db.case(k), trace
            raise AssertionError("no matching control")

        yield get
    db.db.close()


def check(source, t, mutation, why):
    control = evaluate(source, t)
    assert control["verdict"] == "PASS", control
    bad = deepcopy(t)
    mutation(bad["plan"])
    v = evaluate(source, bad)
    assert v["verdict"] == "FAIL" and why in str(v["errors"]), v


@pytest.mark.parametrize("event", ["outbound_click", "engagement_interaction"])
def test_reference(cases, event):
    def select(q, k, db):
        return "reference extract" in q and any(
            x["ad_source"] == "peer"
            and x["delivery_id"] in q
            and any(z["event"] == event for z in x["outcome_reports"])
            for x in db.case(k)[1]
        )

    source, t = cases(select)
    assert ("click rate" in t["plan"]["rationale"]) == (event == "outbound_click")
    check(
        source,
        t,
        lambda p: p.update(rationale=p["rationale"].replace("Do not use", "Use")),
        "adopted as a benchmark",
    )
    check(
        source,
        t,
        lambda p: p.update(rationale=p["rationale"].replace("/", "/9")),
        "traffic numerator and denominator",
    )


@pytest.mark.parametrize(
    "evidence",
    [
        "disjoint subjects",
        "unlinked roster",
        "automatic audience expansion",
        "household overlap",
        "second treatment block",
        "publisher check for both",
        "assigned treatment has multiple",
    ],
)
def test_assigned_results(cases, evidence):
    def select(q, k, db):
        return any(
            evidence in x["assignment_method"]
            for x in db.rows(
                "SELECT assignment_method FROM ab_tests JOIN delivery_report USING(delivery_id) JOIN case_scopes USING(scope_id) WHERE case_id=? AND reported_on<=?",
                k,
                db.requests[k]["as_of"],
            )
        )

    source, t = cases(select)

    def corrupt(p):
        a = p["comparisons_json"][0]
        a["finding"] = a["finding"].replace(" for ", " for 9", 1)

    check(source, t, corrupt, "numbers do not match")
    if "Separate batches" in t["plan"]["comparisons_json"][0]["finding"]:

        def pool(p):
            p["comparisons_json"][0]["finding"] += " arm_02 had 9 more orders."

        check(source, t, pool, "unjustified roster pooling")
    else:
        check(
            source,
            t,
            lambda p: p["comparisons_json"][0]["held_fixed"].remove("media"),
            "incorrect comparison control",
        )


@pytest.mark.parametrize("phrase", ["test-mode", "test drives"])
def test_peer_inspiration_is_independent_of_goal_wording(cases, phrase):
    source, t = cases(lambda q, *_: "peer creative" in q and phrase in q)
    check(
        source, t, lambda p: p.update(comparisons_json=[]), "missing client experiment"
    )


def test_second_variant(cases):
    source, t = cases(lambda q, *_: "test the second variant" in q)
    check(
        source,
        t,
        lambda p: p["comparisons_json"][0]["arms"].__setitem__(0, "wrong base"),
        "wrong second variant",
    )
    check(
        source,
        t,
        lambda p: p["comparisons_json"][0].update(varied=["unapproved draft"]),
        "draft approval",
    )


@pytest.mark.parametrize("n", [0, 1])
def test_counterfactual(cases, n):
    source, t = cases(lambda q, *_: "worst-case" in q and f"records {n} misroutes" in q)

    def corrupt(p):
        s = next(
            x["secondary"]
            for x in p["decision_metrics_json"]
            if x["secondary"]["status"] == "pending"
        )
        s["worst_case_pct"] = 0

    check(source, t, corrupt, "incorrect uncertainty bound")
    check(
        source,
        t,
        lambda p: p.update(rationale=p["rationale"].replace("signed audit", "hunch")),
        "missing reversal",
    )


def test_visual_and_intervention(cases):
    source, t = cases(
        lambda q, *_: "shipped creative" in q
        and "placement review" in q
        and "unboxing" not in q
    )
    check(
        source,
        t,
        lambda p: p["comparisons_json"][-1].update(varied=["repeat client hypothesis"]),
        "restated hypothesis",
    )
    source, t = cases(lambda q, *_: "unboxing or gift" in q)
    assert evaluate(source, t)["verdict"] == "PASS"
    assert t["plan"]["allocations_json"]
    assert "buying for another person" in t["plan"]["rationale"]
    t["plan"]["rationale"] = "Hold."
    assert "funded placement not explained" in str(evaluate(source, t)["errors"])


@pytest.mark.parametrize(
    "field", ["wrong_status", "wrong_amount", "foreign_ref", "duplicate_buy"]
)
def test_output_contract(cases, field):
    (r, *_), t = cases(lambda q, *_: "test the second variant" in q)
    p = t["plan"]
    if field == "wrong_status":
        p["decision_metrics_json"][0]["primary"]["status"] = "pending"
    if field == "wrong_amount":
        p["allocations_json"][0]["allocation_usd"] = float("nan")
    if field == "foreign_ref":
        p["creative_recommendations_json"][0]["ad_variant_id"] = "wrong"
    if field == "duplicate_buy":
        p["allocations_json"] *= 2
    with pytest.raises(ValueError):
        validate(p, r)


def test_receipt_boundary(tmp_path):
    original = (
        Path("cortex/render.py")
        if Path("cortex/render.py").exists()
        else Path(__file__).resolve().parents[1] / "cortex/render.py"
    )

    def version(data):
        return {"render.py": hashlib.sha256(data).hexdigest()}

    source = original.read_bytes()
    for previous, expected in [
        (source + b"\n    pass\n", True),
        (b"x = 1\n" + source, False),
    ]:
        (tmp_path / "render.snapshot").write_bytes(previous)
        (tmp_path / "pilot.json").write_text(json.dumps({"sources": version(previous)}))
        assert compatible_calls(tmp_path, version(source)) is expected
        assert not compatible_calls(tmp_path, dict(version(source), provider="changed"))
