"""Exact-state adversarial review binding contract (stolen cleanly from gemel/review.py)."""
from __future__ import annotations

import re
from dataclasses import dataclass

_COMMIT_RE = re.compile(r"^Reviewed-Commit: ([0-9a-f]{40})$", re.M)
_DIFF_RE = re.compile(r"^Reviewed-Diff-SHA256: ([0-9a-f]{64})$", re.M)
_REVIEWER_RE = re.compile(r"^Reviewer-ID: ([A-Za-z0-9._:-]+)$", re.M)
_VERDICT_RE = re.compile(r"^Verdict: (APPROVED|CHANGES_REQUESTED)$", re.M)


class ReviewError(PermissionError):
    """Raised when an adversarial review is missing, malformed, self-authored, or drifted."""


@dataclass(frozen=True)
class ReviewTrailers:
    commit: str
    diff_sha256: str
    reviewer_id: str
    verdict: str


def render_review_trailers(commit_sha: str, diff_sha256: str, reviewer_id: str, verdict: str = "APPROVED") -> str:
    if verdict not in ("APPROVED", "CHANGES_REQUESTED"):
        raise ValueError(f"Unsupported review verdict: {verdict!r}")
    return (
        f"Reviewed-Commit: {commit_sha}\n"
        f"Reviewed-Diff-SHA256: {diff_sha256}\n"
        f"Reviewer-ID: {reviewer_id}\n"
        f"Verdict: {verdict}\n"
    )


def parse_review_trailers(body: str) -> ReviewTrailers:
    commits = _COMMIT_RE.findall(body)
    diffs = _DIFF_RE.findall(body)
    reviewers = _REVIEWER_RE.findall(body)
    verdicts = _VERDICT_RE.findall(body)
    if len(commits) != 1 or len(diffs) != 1 or len(reviewers) != 1 or len(verdicts) != 1:
        raise ReviewError(
            "Review body must carry exactly one Reviewed-Commit, Reviewed-Diff-SHA256, Reviewer-ID, and Verdict"
        )
    return ReviewTrailers(
        commit=commits[0],
        diff_sha256=diffs[0],
        reviewer_id=reviewers[0],
        verdict=verdicts[0],
    )


def verify_review_binding(
    review_body: str,
    *,
    expected_commit: str,
    expected_diff_sha256: str,
    builder_id: str,
) -> ReviewTrailers:
    trailers = parse_review_trailers(review_body)
    if trailers.reviewer_id == builder_id:
        raise ReviewError(f"Self-review is forbidden: reviewer_id == builder_id ({builder_id!r})")
    if trailers.verdict != "APPROVED":
        raise ReviewError(f"Review verdict is {trailers.verdict}, not APPROVED")
    if trailers.commit != expected_commit:
        raise ReviewError(f"Review commit {trailers.commit} != expected {expected_commit}")
    if trailers.diff_sha256 != expected_diff_sha256:
        raise ReviewError(f"Review diff {trailers.diff_sha256} != expected {expected_diff_sha256}")
    return trailers
