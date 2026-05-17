"""Rule evaluation.

Given a scouted change plan and a watch's Rules, decide whether the run
should proceed automatically or wait for a human approval.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Iterable
from dataclasses import dataclass

from ..config import Rules
from .tree import ChangePlan


@dataclass
class RuleDecision:
    auto_approve: bool
    reasons: list[str]  # why we did NOT auto-approve (empty iff auto_approve)

    @property
    def needs_approval(self) -> bool:
        return not self.auto_approve


def evaluate(plan: ChangePlan, rules: Rules) -> RuleDecision:
    reasons: list[str] = []

    if rules.threshold_bytes is not None and plan.transfer_bytes > rules.threshold_bytes:
        reasons.append(
            f"transfer size {plan.transfer_bytes} exceeds threshold {rules.threshold_bytes}"
        )

    if rules.max_deletes is not None and plan.files_deleted > rules.max_deletes:
        reasons.append(
            f"{plan.files_deleted} deletions exceeds max_deletes={rules.max_deletes}"
        )

    if rules.require_approval_globs:
        matches = _matching_paths(plan.changed_paths(), rules.require_approval_globs)
        if matches:
            shown = ", ".join(matches[:3])
            more = f" (+{len(matches) - 3} more)" if len(matches) > 3 else ""
            reasons.append(f"paths require approval: {shown}{more}")

    return RuleDecision(auto_approve=not reasons, reasons=reasons)


def _matching_paths(paths: Iterable[str], globs: list[str]) -> list[str]:
    out = []
    for p in paths:
        if any(fnmatch.fnmatch(p, g) for g in globs):
            out.append(p)
    return out
