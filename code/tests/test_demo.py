"""Offline checks of the participant interface."""

import sys
from types import SimpleNamespace
import pytest
import demo


def test_browser_and_preview_do_not_call_models(monkeypatch, capsys, private_inputs):
    monkeypatch.setattr(demo, "Local", lambda *_: pytest.fail("unexpected inference"))
    monkeypatch.setattr(sys, "argv", ["demo.py", "--samples", "--list"])
    demo.main()
    output = capsys.readouterr().out
    assert "37 matches" in output
    key = output.split()[0]
    answers = iter(["no-such-request", key, "n", "q"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(sys, "argv", ["demo.py"])
    demo.main()
    text = capsys.readouterr().out
    assert "0 matches" in text and "Budget USD" in text


def test_zero_and_unknown():
    assert demo.display(dict(value=None, status="pending")) == "pending"
    assert (
        demo.display(dict(value=0, status="confirmed", unit="count"))
        == "0 count (confirmed)"
    )


def test_search_order_and_filter():
    db = SimpleNamespace(
        requests={
            k: SimpleNamespace(
                campaign_id="campaign", question="Shop now", success_event="buy"
            )
            for k in ("alpha", "beta")
        },
        samples=["beta"],
    )
    assert list(demo.matches(db, "NOW shop")) == ["alpha", "beta"]
    assert list(demo.matches(db, "buy", True)) == ["beta"]


def test_targeted_frame_when_regular_samples_shift(monkeypatch, tmp_path):
    from PIL import Image

    def decode(path, spans, *, at=None):
        return "asset", [(at if at is not None else 400, Image.new("RGB", (5, 5)))]

    monkeypatch.setattr(demo, "extract", decode)
    tools = SimpleNamespace(
        deliveries=lambda: [SimpleNamespace(scope_id="S", ad_id="A", delivery_id="D")],
        assets=lambda _: [SimpleNamespace(path="clip.mp4")],
        history=lambda _: SimpleNamespace(
            segments=[SimpleNamespace(segment_start_ms=300, segment_end_ms=2500)]
        ),
    )
    trace = {
        "observations": [
            {
                "placement": ["S", "A"],
                "items": [{"hash": "asset", "review": {"ms": 1450}}],
            }
        ]
    }
    demo.frames(tools, trace, tmp_path)
    assert (tmp_path / "A-D-1450ms.png").exists()
    monkeypatch.setattr(demo, "extract", lambda path, spans, **kw: decode(path, spans))
    with pytest.raises(ValueError, match="timestamp"):
        demo.frames(tools, trace, tmp_path)
