"""Facts about Prime's inward-facing outside."""

CODE = "outsides.prime"


def facts(cfg: dict) -> str:
    return (
        f"- Your outside, `{cfg['outside']}`, is Prime's inward-facing outside. "
        "It monitors child beings, spend, and approvals through the Zaum API, "
        "and carries out births, sleeps, and model or cadence updates."
    )
