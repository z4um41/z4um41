"""Prime bootstrap then Skywatch rebirth through one lifecycle path (#97), on disposable real PostgreSQL with a fake
provider: owner-confirmed exact plans, one receipt per step, resume after a crash at any step with no repeated
effect, and one Prime per installation under races. Nothing touches a real system."""
import asyncio
import json
from collections import Counter
from pathlib import Path

from lifecycle import provisioning as pv
from tests.test_model_allowances import Database

REPO = Path(__file__).resolve().parents[1]
# Prime's reference pair (examples/reference/prime-*.json, #97). Provisioning receipts for it are not by themselves
# a running Prime; tests/test_prime_reference.py runs these configurations through the shared runtime.
PRIME = json.loads((REPO / "examples/reference/prime-inside.json").read_text())
PRIME_OUTSIDE = json.loads((REPO / "examples/reference/prime-outside.json").read_text())


class World:
    """The external system a provider acts on; it outlives any one provider adapter."""

    def __init__(self):
        self.effects, self.done = Counter(), {}


class FakeProvider:
    """Idempotent by operation identity like a real adapter: the same operation again returns its first receipt
    without a second effect. Can fail once, before or after carrying out a chosen step (after = the effect happened
    but its receipt was never recorded)."""

    def __init__(self, world=None, fail_at=None, when="before"):
        self.world, self.fail_at, self.when = world or World(), fail_at, when

    @property
    def calls(self):
        return self.world.effects

    def apply(self, step, *, operation):
        if step["key"] == self.fail_at and self.when == "before":
            self.fail_at = None
            raise ConnectionError(f"provider lost before {step['key']}")
        if operation not in self.world.done:
            self.world.effects[step["key"]] += 1
            self.world.done[operation] = {"did": step["do"], "key": step["key"], "operation": operation}
        if step["key"] == self.fail_at:
            self.fail_at = None
            raise ConnectionError(f"provider lost after {step['key']}, before its receipt")
        return self.world.done[operation]


class ProvisioningTest(Database):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        import asyncpg
        admin = await asyncpg.connect(host=self.sock, user="postgres", database="postgres")
        await admin.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zaum_prime_outside') "
                            "THEN CREATE ROLE zaum_prime_outside LOGIN; END IF; END $$")
        await admin.close()
        await self.owner.execute((REPO / "lifecycle/provisioning.sql").read_text())
        self.sky_evidence = await self.admitted_evidence("skywatch")

    async def recorded_evidence(self, being, installation="zaum"):
        """Record complete fixture probe evidence without making the owner's trust decision."""
        from lifecycle import admission
        out, inn, room = f"@{being}-outside:example.invalid", f"@{being}:example.invalid", f"!{being}:example.invalid"
        suffix = installation.replace(":", "-")
        ask_event, answer_event = f"$ask-{suffix}", f"$answer-{suffix}"
        events = [{"type": "m.room.message", "room_id": room, "event_id": ask_event, "sender": inn,
                   "origin_server_ts": 10, "content": {}},
                  {"type": "m.room.message", "room_id": room, "event_id": answer_event, "sender": out,
                   "origin_server_ts": 20,
                   "content": {"m.relates_to": {"m.in_reply_to": {"event_id": ask_event}}}}]
        expect = {"outside_id": out, "verified_user_id": out, "inside_id": inn, "dialogue_room": room,
                  "joined_rooms": [room], "window": [0, 100],
                  "coverage": {"complete": True, "rooms": [room], "basis": "fixture",
                               "timelines": [{"room": room, "from": 0, "to": 100, "complete": True,
                                              "basis": "fixture"}]}}
        got = await admission.record_evidence(self.owner, installation=installation, being=being, events=events,
                                              expect=expect, recorded_by="fixture")
        return got["sha256"]

    async def admitted_evidence(self, being, installation="zaum"):
        from lifecycle import admission
        evidence = await self.recorded_evidence(being, installation)
        await admission.admit(self.owner, installation=installation, being=being,
                              evidence_sha256=evidence, operation=f"fixture:admit:{installation}:{being}",
                              actor="@owner:example.invalid", surface="fixture", reason="fixture probe")
        return evidence

    def skywatch(self, installation="zaum", evidence_sha256=None):
        inside = json.loads((REPO / "examples/reference/skywatch-inside.json").read_text())
        outside = json.loads((REPO / "examples/reference/skywatch-outside.json").read_text())
        return pv.being_plan("rebirth", installation, inside, outside,
                             admission_evidence=evidence_sha256 or self.sky_evidence)

    async def confirmed(self, plan, operation, installation="zaum"):
        sha = await pv.propose(self.owner, plan, "@prime:example.invalid")
        await pv.confirm(self.owner, plan_sha256=sha, installation=installation, operation=operation,
                         actor="@owner:example.invalid", surface=operation, reason="as planned")
        return sha

    async def test_nothing_is_applied_without_the_owners_confirmation_of_the_exact_plan(self):
        plan = pv.being_plan("bootstrap_prime", "zaum", PRIME, PRIME_OUTSIDE)
        sha = await pv.propose(self.owner, plan, "@prime:example.invalid")  # Prime's own proposal
        provider = FakeProvider()
        with self.assertRaisesRegex(pv.Refused, "not confirmed by the owner"):
            await pv.apply(self.owner, sha, provider)
        altered = json.loads(json.dumps(plan))
        altered["steps"][0]["matrix_id"] = "@mallory:example.invalid"
        self.assertNotEqual(pv.plan_sha256(altered), sha)
        await self.confirmed(plan, "matrix:$c1")
        altered_sha = await pv.propose(self.owner, altered, "@prime:example.invalid")
        with self.assertRaisesRegex(pv.Refused, "not confirmed"):
            await pv.apply(self.owner, altered_sha, provider)  # confirming one plan never covers another
        self.assertEqual(provider.calls, Counter())
        with self.assertRaisesRegex(pv.Refused, "is for installation zaum, not elsewhere"):
            await pv.confirm(self.owner, plan_sha256=sha, installation="elsewhere", operation="matrix:$c2",
                             actor="@owner:example.invalid", surface="x", reason="x")

    async def test_prime_first_then_skywatch_through_the_same_path(self):
        installation = "zaum-prime-first"
        provider = FakeProvider()
        sky_evidence = await self.recorded_evidence("skywatch", installation)
        prime_plan = pv.being_plan("bootstrap_prime", installation, PRIME, PRIME_OUTSIDE)
        prime = await pv.apply(self.owner, await self.confirmed(prime_plan, "matrix:$p", installation), provider)
        self.assertIsNone(await self.owner.fetchval(
            "SELECT operation FROM lifecycle.admission_decisions WHERE evidence_sha256 = $1", sky_evidence))
        from lifecycle import admission
        await admission.admit(self.owner, installation=installation, being="skywatch",
                              evidence_sha256=sky_evidence, operation="matrix:$admit-skywatch",
                              actor="@owner:example.invalid", surface="matrix:$admit-skywatch",
                              reason="fixture probe passed")
        sky_plan = self.skywatch(installation, sky_evidence)
        sky = await pv.apply(self.owner, await self.confirmed(sky_plan, "matrix:$s", installation), provider)
        self.assertEqual((prime["state"], sky["state"]), ("done", "done"))
        expected = [s["key"] for s in prime_plan["steps"]] + [s["key"] for s in sky_plan["steps"]]
        self.assertEqual(sorted(provider.calls), sorted(expected))  # exactly the authorized effects
        self.assertTrue(all(n == 1 for n in provider.calls.values()))
        self.assertIn("matrix-account:@skywatch-outside:example.invalid", sky["steps"])
        again = await pv.apply(self.owner, pv.plan_sha256(sky_plan), provider)  # a finished plan changes nothing
        self.assertEqual(again["steps"], sky["steps"])
        self.assertTrue(all(n == 1 for n in provider.calls.values()))
        roles = {r["being"]: r["role"] for r in await self.owner.fetch(
            "SELECT being, role FROM lifecycle.beings WHERE installation = $1", installation)}
        self.assertEqual(roles, {"prime": "prime", "skywatch": "being"})

    async def prime(self, provider):
        plan = pv.being_plan("bootstrap_prime", "zaum", PRIME, PRIME_OUTSIDE)
        return await pv.apply(self.owner, await self.confirmed(plan, "matrix:$prime"), provider)

    async def test_a_crash_at_any_step_resumes_without_repeating_an_effect(self):
        await self.prime(FakeProvider())
        plan = self.skywatch()
        for when in ("before", "after"):
            for index, step in enumerate(plan["steps"]):
                with self.subTest(when=when, fail_at=step["key"]):
                    variant_plan = json.loads(json.dumps(plan))
                    variant_plan["steps"].append({"key": f"marker:{when}{index}", "do": "marker"})
                    sha = await self.confirmed(variant_plan, f"matrix:$crash-{when}{index}")
                    world = World()
                    with self.assertRaises(ConnectionError):
                        await pv.apply(self.owner, sha, FakeProvider(world, fail_at=step["key"], when=when))
                    result = await pv.apply(self.owner, sha, FakeProvider(world))  # a recreated adapter
                    self.assertEqual(result["state"], "done")
                    self.assertEqual(sorted(world.effects), sorted(s["key"] for s in variant_plan["steps"]))
                    self.assertTrue(all(n == 1 for n in world.effects.values()), world.effects)

    async def test_a_changed_plan_for_the_same_resource_is_a_new_provider_operation(self):
        await self.prime(FakeProvider())
        world = World()
        first = self.skywatch()
        await pv.apply(self.owner, await self.confirmed(first, "matrix:$v1"), FakeProvider(world))
        second = json.loads(json.dumps(first))
        side = next(s for s in second["steps"] if s["key"].startswith("side-config:skywatch/outside"))
        side["config_sha256"] = "0" * 64  # same resource key, different approved content
        await pv.apply(self.owner, await self.confirmed(second, "matrix:$v2"), FakeProvider(world))
        self.assertEqual(world.effects[side["key"]], 2)  # the new content was applied, not aliased to the old receipt

    async def test_an_older_unfinished_plan_never_runs_after_a_newer_one(self):
        await self.prime(FakeProvider())
        old = self.skywatch()
        old["steps"].append({"key": "marker:old", "do": "marker"})
        old_sha = await self.confirmed(old, "matrix:$old")
        world = World()
        with self.assertRaises(ConnectionError):
            await pv.apply(self.owner, old_sha, FakeProvider(world, fail_at=old["steps"][2]["key"]))
        new = self.skywatch()
        new_sha = await self.confirmed(new, "matrix:$new")
        with self.assertRaisesRegex(pv.Refused, "unfinished operation"):
            await pv.apply(self.owner, new_sha, FakeProvider(world))
        op_id = await self.owner.fetchval("SELECT id FROM lifecycle.operations WHERE plan_sha256 = $1", old_sha)
        with self.assertRaisesRegex(pv.Refused, "no operation"):
            await pv.supersede(self.owner, operation_id=op_id, installation="elsewhere", operation="matrix:$sup",
                               actor="@owner:example.invalid", surface="matrix:$sup", reason="newer plan")
        await pv.supersede(self.owner, operation_id=op_id, installation="zaum", operation="matrix:$sup",
                           actor="@owner:example.invalid", surface="matrix:$sup", reason="newer plan")
        done = await pv.apply(self.owner, new_sha, FakeProvider(world))
        self.assertEqual(done["state"], "done")
        before = Counter(world.effects)
        with self.assertRaisesRegex(pv.Refused, "superseded or replaced"):
            await pv.apply(self.owner, old_sha, FakeProvider(world))
        self.assertEqual(world.effects, before)  # the retired plan carried out nothing more

    async def test_no_being_is_provisioned_before_a_completed_prime(self):
        provider = FakeProvider()
        with self.assertRaisesRegex(pv.Refused, "no completed Prime"):
            await pv.apply(self.owner, await self.confirmed(self.skywatch(), "matrix:$early"), provider)
        prime_plan = pv.being_plan("bootstrap_prime", "zaum", PRIME, PRIME_OUTSIDE)
        prime_sha = await self.confirmed(prime_plan, "matrix:$p")
        with self.assertRaises(ConnectionError):
            await pv.apply(self.owner, prime_sha, FakeProvider(provider.world, fail_at=prime_plan["steps"][1]["key"]))
        with self.assertRaisesRegex(pv.Refused, "no completed Prime"):  # an unfinished Prime is not enough
            await pv.apply(self.owner, pv.plan_sha256(self.skywatch()), provider)
        self.assertFalse([k for k in provider.calls if "skywatch" in k])

    async def test_one_prime_per_installation_under_concurrent_bootstraps(self):
        first = pv.being_plan("bootstrap_prime", "zaum", PRIME, PRIME_OUTSIDE)
        second = pv.being_plan("bootstrap_prime", "zaum", {**PRIME, "being": "prime2",
                                                             "matrix_id": "@prime2:example.invalid"},
                               {**PRIME_OUTSIDE, "being": "prime2"})
        shas = [await self.confirmed(first, "matrix:$b1"), await self.confirmed(second, "matrix:$b2")]
        import asyncpg
        conns = [await asyncpg.connect(host=self.sock, user="zaum_models", database=self.db) for _ in shas]
        providers = [FakeProvider(), FakeProvider()]
        try:
            got = await asyncio.gather(*[pv.apply(c, s, p) for c, s, p in zip(conns, shas, providers)],
                                       return_exceptions=True)
        finally:
            for c in conns:
                await c.close()
        done = [g for g in got if isinstance(g, dict)]
        refused = [g for g in got if isinstance(g, pv.Refused)]
        self.assertEqual((len(done), len(refused)), (1, 1), got)
        self.assertIn("already has a Prime", str(refused[0]))
        loser = providers[got.index(refused[0])]
        self.assertEqual(loser.calls, Counter())  # refused before any effect
        self.assertEqual(await self.owner.fetchval("SELECT count(*) FROM lifecycle.beings WHERE role = 'prime'"), 1)

    def test_every_plan_is_for_a_pair(self):
        with self.assertRaisesRegex(ValueError, "needs both side configurations"):
            pv.being_plan("bootstrap_prime", "zaum", PRIME, None)

    async def test_confirmation_replays_and_refuses_reuse(self):
        plan = pv.being_plan("bootstrap_prime", "zaum", PRIME, PRIME_OUTSIDE)
        sha = await self.confirmed(plan, "matrix:$r")
        again = await pv.confirm(self.owner, plan_sha256=sha, installation="zaum", operation="matrix:$r",
                                 actor="@owner:example.invalid", surface="matrix:$r", reason="as planned")
        self.assertEqual(again["plan_sha256"], sha)
        other = await pv.propose(self.owner, self.skywatch(), "@prime:example.invalid")
        with self.assertRaisesRegex(pv.Refused, "already confirmed a different command"):
            await pv.confirm(self.owner, plan_sha256=other, installation="zaum", operation="matrix:$r",
                             actor="@owner:example.invalid", surface="x", reason="x")
        with self.assertRaisesRegex(pv.Refused, "already confirmed a different command"):
            await pv.confirm(self.owner, plan_sha256=sha, installation="zaum", operation="matrix:$r",
                             actor="@mallory:example.invalid", surface="matrix:$r", reason="as planned")
        with self.assertRaisesRegex(pv.Refused, "is for installation zaum, not elsewhere"):  # on the replay path too
            await pv.confirm(self.owner, plan_sha256=sha, installation="elsewhere", operation="matrix:$r",
                             actor="@owner:example.invalid", surface="matrix:$r", reason="as planned")

    async def test_a_second_confirmation_of_a_confirmed_plan_is_refused_and_reserves_nothing(self):
        plan = pv.being_plan("bootstrap_prime", "zaum", PRIME, PRIME_OUTSIDE)
        sha = await self.confirmed(plan, "matrix:$x")
        with self.assertRaisesRegex(pv.Refused, "already confirmed by operation matrix:\\$x"):
            await pv.confirm(self.owner, plan_sha256=sha, installation="zaum", operation="matrix:$y",
                             actor="@owner:example.invalid", surface="matrix:$y", reason="as planned")
        other = await pv.propose(self.owner, self.skywatch(), "@prime:example.invalid")
        got = await pv.confirm(self.owner, plan_sha256=other, installation="zaum", operation="matrix:$y",
                               actor="@owner:example.invalid", surface="matrix:$y", reason="rebirth")
        self.assertEqual(got["plan_sha256"], other)  # $y was never acknowledged, so it is free for this command

    async def test_a_supersession_is_kept_whole_and_replays_only_unchanged(self):
        await self.prime(FakeProvider())
        plan = self.skywatch()
        sha = await self.confirmed(plan, "matrix:$old")
        with self.assertRaises(ConnectionError):
            await pv.apply(self.owner, sha, FakeProvider(fail_at=plan["steps"][1]["key"]))
        op_id = await self.owner.fetchval("SELECT id FROM lifecycle.operations WHERE plan_sha256 = $1", sha)
        command = dict(operation_id=op_id, installation="zaum", operation="matrix:$sup",
                       actor="@owner:example.invalid", surface="matrix:$sup", reason="newer plan")
        first = await pv.supersede(self.owner, **command)
        self.assertEqual((first["actor"], first["surface"], first["reason"]),
                         ("@owner:example.invalid", "matrix:$sup", "newer plan"))
        self.assertEqual(await pv.supersede(self.owner, **command), first)
        for change in ({"actor": "@mallory:example.invalid"}, {"reason": "other"}, {"surface": "x"}):
            with self.subTest(change=change), self.assertRaisesRegex(pv.Refused, "different supersession"):
                await pv.supersede(self.owner, **{**command, **change})
        fresh = json.loads(json.dumps(plan))
        fresh["steps"].append({"key": "marker:fresh", "do": "marker"})
        fresh_sha = await pv.propose(self.owner, fresh, "@prime:example.invalid")
        with self.assertRaisesRegex(pv.Refused, "already a supersession command"):
            await pv.confirm(self.owner, plan_sha256=fresh_sha, installation="zaum",
                             operation="matrix:$sup", actor="@owner:example.invalid", surface="x", reason="x")
        with self.assertRaisesRegex(pv.Refused, "already a confirmation command"):
            await pv.supersede(self.owner, **{**command, "operation": "matrix:$old"})
        new = json.loads(json.dumps(plan))
        new["steps"].append({"key": "marker:new", "do": "marker"})
        await pv.apply(self.owner, await self.confirmed(new, "matrix:$new"), FakeProvider())
        kept = await self.owner.fetchrow("SELECT * FROM lifecycle.supersessions WHERE operation = 'matrix:$sup'")
        self.assertEqual((kept["operation_id"], kept["reason"]), (op_id, "newer plan"))  # kept after the being moved on
