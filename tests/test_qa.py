import pytest

from speedcut.qa import Blocked, Check, Gate, Measurement, Verdict


def test_gate_fixes_only_in_stage_and_includes_pending_catalog(tmp_path):
    gate = Gate(tmp_path)
    value = []
    gate.add(Check(21, lambda: Measurement(len(value) == 2, len(value)), 2,
                   fix=lambda _: value.append("retry")))
    gate.run("design")
    assert not value
    gate.run("subtitles")
    report, _ = gate.report()
    check = report["checks"][0]
    assert check["verdict"] == Verdict.AUTO_FIX
    assert check["before_fixes"] == [0, 1]
    assert report["passed"] == report["total"] == 1
    assert next(row for row in report["checks"] if row["id"] == "QG-03")["skipped"] == "pending: M3"


def test_gate_blocks_immediately_and_review_prioritizes_block(tmp_path):
    gate = Gate(tmp_path)

    def must_not_run():
        pytest.fail("검사는 차단 후 실행하면 안 됩니다.")

    gate.add(
        Check(2, lambda: Measurement(False), "ASCII", Verdict.ESCALATE),
        Check(36, lambda: Measurement(False, timecode=1.2), "직전 버전"),
        Check(34, must_not_run, 0),
    )
    with pytest.raises(Blocked):
        gate.run("prepare")
    report, review = gate.report()
    assert report["passed"] == 0 and report["total"] == 2
    assert review.index("BLOCK") < review.index("ESCALATE")
    assert "00:00:01.200" in review
