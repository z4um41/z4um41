"""Put a being on the mock chat host for a rehearsal, or take it off (#134). Prints SQL for psql as postgres:

    python tools/mock_rehearsal.py on skywatch --minutes 60 --attempts 300 | sudo -u postgres psql -X -d zaum_models
    python tools/mock_rehearsal.py on skywatch --script rehearsal/scripts/skywatch.json | sudo -u postgres psql ...
    python tools/mock_rehearsal.py off skywatch | sudo -u postgres psql -X -d zaum_models

--script (scripted-mock-tools): the pointers go to the script/ route that mirrors the model instead of mock/, and a
rehearsal is opened that pins the script by its SHA-256. The script is validated first (rehearsal/script.py): one
that names a tool without a fixture, or another being, prints nothing and exits non-zero.

on: each current chat and summary pointer of the being gets a newer pointer to the mock route that mirrors its
model (installation.json chat_hosts.mock), with no fallbacks; a model the mock host doesn't mirror goes to the
first mirrored one, since a mock answer doesn't depend on the model. The being's two sides, and memory-indexer's
service side, get a standing allowance of $0 with limits for owned routes and local tools if they have none. A new
installation envelope of $0 is opened: any paid route is refused, so nothing a rehearsal does can
spend. It refuses to start, changing nothing, if any envelope is open (a rehearsal always opens its own, so an
expired or larger one is never reused), if any open allowance of those three subjects has money in it, or if an
existing standing allowance of theirs has owned or tool limits above this rehearsal's. Durations and counts have hard
ceilings.
Other pointer kinds (image, look, transcript) are left on their real routes and fail loudly while unfunded.

off: each pointer the rehearsal set gets a newer copy of the pointer it replaced. Pointers are history (the newest
per being, side and kind is current), so both directions only add rows. Allowances and the envelope stay; the
owner stops them with tools/owner or ends them by time.
"""
import argparse
import json
import re
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rehearsal import script as scripts  # noqa: E402
CHAT_KINDS = ("chat", "summary")
LOCAL_TOOLS = ("sqlite_query", "receiver_read", "archive", "embedding", "lifecycle_read", "lifecycle_propose")
SET_BY = "owner: mock rehearsal (#134)"
CEILINGS = {"minutes": 120, "attempts": 300, "owned_calls_per_hour": 240, "owned_seconds_per_hour": 7200}


def q(s) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def on(being: str, minutes: int, attempts: int, owned_calls: int, owned_seconds: int,
       script: Optional[dict] = None) -> str:
    if script is None:
        host = "mock"
        import runtime_config
        served = list(runtime_config.installation()["chat_hosts"]["mock"]
                      ["served_as"])
    else:
        host = "script"
        served = [r.split("/", 1)[1] for r in json.loads((ROOT / "apis/model/fit_profiles.json")
                                                         .read_text(encoding="utf-8")) if r.startswith("script/")]
    mirrored = "ARRAY[" + ",".join(q(m) for m in served) + "]::text[]"
    subjects = ((being, "inside"), (being, "outside"), ("memory-indexer", "service"))
    funded = " OR ".join(f"(being = {q(b)} AND side = {q(s)})" for b, s in subjects)
    tools = json.dumps({k: {"calls_per_hour": owned_calls, "seconds_per_hour": owned_seconds} for k in LOCAL_TOOLS})
    opened = "" if script is None else (
        f"\nINSERT INTO models.rehearsals (being, script, script_sha256, opened_by) VALUES ({q(being)}, "
        f"{q(scripts.canonical(script).decode())}::jsonb, {q(scripts.sha256(script))}, {q(SET_BY)});\n"
        f"SELECT id, being, script_sha256, opened_at FROM models.rehearsals WHERE being = {q(being)} AND state = 'open';")
    allowances = "\n".join(
        f"INSERT INTO models.allowances (being, side, scope, budget_usd, set_by, reason, owned_calls_per_hour, "
        f"owned_seconds_per_hour, tool_limits) SELECT {q(b)}, {q(s)}, 'standing', 0, {q(SET_BY)}, "
        f"'rehearsal on the mock chat host: owned routes and local tools only, nothing paid', {owned_calls}, "
        f"{owned_seconds}, {q(tools)}::jsonb WHERE NOT EXISTS (SELECT 1 FROM models.allowances WHERE being = {q(b)} "
        f"AND side = {q(s)} AND scope = 'standing');"
        for b, s in subjects)
    return f"""\\set ON_ERROR_STOP 1
BEGIN;
SET ROLE zaum_models;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM models.current_pointers WHERE being = {q(being)} AND kind IN {CHAT_KINDS!r}) THEN
    RAISE EXCEPTION '{being} has no chat or summary pointer';
  END IF;
  IF EXISTS (SELECT 1 FROM models.rehearsals WHERE being = {q(being)} AND state = 'open') THEN
    RAISE EXCEPTION '{being} has an open scripted rehearsal; take it off first';
  END IF;
  IF EXISTS (SELECT 1 FROM models.envelopes WHERE state = 'open') THEN
    RAISE EXCEPTION 'an envelope is open; stop it before a rehearsal, which opens its own';
  END IF;
  IF EXISTS (SELECT 1 FROM models.allowances WHERE state = 'open' AND budget_usd > 0 AND ({funded})) THEN
    RAISE EXCEPTION 'an open allowance of a rehearsal subject has money in it; stop it before a rehearsal';
  END IF;
  IF EXISTS (SELECT 1 FROM models.allowances WHERE state = 'open' AND scope = 'standing' AND ({funded})
             AND (owned_calls_per_hour > {owned_calls} OR owned_seconds_per_hour > {owned_seconds}
                  OR EXISTS (SELECT 1 FROM jsonb_each(coalesce(tool_limits, '{{}}'::jsonb)) t
                             WHERE (t.value->>'calls_per_hour')::numeric > {owned_calls}
                                OR (t.value->>'seconds_per_hour')::numeric > {owned_seconds}))) THEN
    RAISE EXCEPTION 'an open standing allowance of a rehearsal subject has limits above this rehearsal''s; stop it first';
  END IF;
END $$;
INSERT INTO models.pointers (being, side, kind, route, fallbacks, set_by, reason, source)
SELECT being, side, kind,
       {q(host + '/')} || CASE WHEN split_part(route, '/', 2) || '/' || split_part(route, '/', 3) = ANY({mirrored})
                       THEN split_part(route, '/', 2) || '/' || split_part(route, '/', 3) ELSE {q(served[0])} END,
       '{{}}'::text[], {q(SET_BY)}, 'rehearsal: {host} answers, nothing paid; off restores ' || route,
       jsonb_build_object('rehearsal', {q(host)}, 'replaces', id)
FROM models.current_pointers
WHERE being = {q(being)} AND kind IN {CHAT_KINDS!r} AND route NOT LIKE 'mock/%' AND route NOT LIKE 'script/%';
{allowances}{opened}
INSERT INTO models.envelopes (max_usd, max_attempts, max_tool_executions, ends_at, set_by, reason)
SELECT 0, {attempts}, {attempts}, clock_timestamp() + make_interval(mins => {minutes}), {q(SET_BY)},
       'rehearsal on the mock chat host: $0, so any paid route is refused';
SELECT being, side, kind, route FROM models.current_pointers WHERE being = {q(being)} ORDER BY side, kind;
SELECT id, max_usd, max_attempts, attempts, ends_at FROM models.envelopes WHERE state = 'open';
COMMIT;
"""


def off(being: str) -> str:
    return f"""\\set ON_ERROR_STOP 1
BEGIN;
SET ROLE zaum_models;
INSERT INTO models.pointers (being, side, kind, route, fallbacks, set_by, reason, source)
SELECT p.being, p.side, p.kind, p.route, p.fallbacks, {q(SET_BY)}, 'rehearsal over: restores pointer ' || p.id,
       jsonb_build_object('rehearsal', 'restored', 'restores', p.id)
FROM models.current_pointers c JOIN models.pointers p ON p.id = (c.source->>'replaces')::bigint
WHERE c.being = {q(being)} AND c.source->>'rehearsal' IN ('mock', 'script');
UPDATE models.rehearsals SET state = 'stopped', ended_at = clock_timestamp(), end_reason = 'taken off by the owner'
WHERE being = {q(being)} AND state = 'open';
SELECT being, side, kind, route FROM models.current_pointers WHERE being = {q(being)} ORDER BY side, kind;
COMMIT;
"""


def main(argv) -> str:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("direction", choices=("on", "off"))
    parser.add_argument("being")
    parser.add_argument("--minutes", type=int, default=30)
    parser.add_argument("--attempts", type=int, default=60)
    parser.add_argument("--owned-calls-per-hour", type=int, default=120)
    parser.add_argument("--owned-seconds-per-hour", type=int, default=3600)
    parser.add_argument("--script", type=Path, help="a rehearsal script (JSON); answers come from it, in order")
    a = parser.parse_args(argv)
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", a.being):
        parser.error("a being is named by lowercase letters, digits and hyphens")
    if a.direction == "off":
        if a.script is not None:
            parser.error("--script goes with on")
        return off(a.being)
    for name in ("minutes", "attempts", "owned_calls_per_hour", "owned_seconds_per_hour"):
        if not 1 <= getattr(a, name) <= CEILINGS[name]:
            parser.error(f"--{name.replace('_', '-')} must be between 1 and {CEILINGS[name]}")
    script = None
    if a.script is not None:
        try:
            script = scripts.validate(json.loads(a.script.read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:  # ScriptError and JSONDecodeError are ValueErrors
            parser.error(f"{a.script}: {e}")
        if script["being"] != a.being:
            parser.error(f"{a.script} is a script for {script['being']}, not {a.being}")
    return on(a.being, a.minutes, a.attempts, a.owned_calls_per_hour, a.owned_seconds_per_hour, script)


if __name__ == "__main__":
    sys.stdout.write(main(sys.argv[1:]))
