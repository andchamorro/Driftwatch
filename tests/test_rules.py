from driftwatch.config import Rules
from driftwatch.engine.rules import evaluate
from driftwatch.engine.tree import ChangeEntry, ChangePlan


def _plan(*entries):
    return ChangePlan(entries=list(entries))


def test_auto_approves_small_plan():
    plan = _plan(ChangeEntry(path="a", op="add", size=100))
    decision = evaluate(plan, Rules(threshold_bytes=1_000_000))
    assert decision.auto_approve
    assert decision.reasons == []


def test_threshold_triggers_approval():
    plan = _plan(ChangeEntry(path="big.iso", op="add", size=2_000_000_000))
    decision = evaluate(plan, Rules(threshold_bytes=1_000_000_000))
    assert decision.needs_approval
    assert "exceeds threshold" in decision.reasons[0]


def test_max_deletes_triggers_approval():
    plan = _plan(*[ChangeEntry(path=f"d{i}", op="delete") for i in range(10)])
    decision = evaluate(plan, Rules(max_deletes=5))
    assert decision.needs_approval


def test_glob_match_triggers_approval():
    plan = _plan(
        ChangeEntry(path="docs/Secrets/token.txt", op="modify", size=10),
        ChangeEntry(path="docs/ok.txt", op="add", size=10),
    )
    decision = evaluate(plan, Rules(require_approval_globs=["**/Secrets/*"]))
    assert decision.needs_approval
    assert "require approval" in decision.reasons[0]
