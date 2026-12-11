"""Optional Gemel-Lite coding-harness outside with adversarial review-by-execution."""
from .review import ReviewError, ReviewTrailers, parse_review_trailers, render_review_trailers, verify_review_binding
from .run import HarnessOutside, Workpack
from .runners import HarnessFailedError, MockRunner, Runner, SubprocessRunner, build_runner, scrubbed_env
from .worktree import PROTECTED_PATHS, ScopeViolationError

__all__ = [
    "HarnessFailedError",
    "HarnessOutside",
    "MockRunner",
    "PROTECTED_PATHS",
    "ReviewError",
    "ReviewTrailers",
    "Runner",
    "ScopeViolationError",
    "SubprocessRunner",
    "Workpack",
    "build_runner",
    "parse_review_trailers",
    "render_review_trailers",
    "scrubbed_env",
    "verify_review_binding",
]
