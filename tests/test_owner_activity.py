"""Synthetic, isolated owner → registered Prime pair → real inside loop → owner."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from api.dialogue import Dialogue, Pair, Settings
from api.owner_activity import project
from api.problems import Failure
from inside.loop import InsideLoop
from outsides.common import activity
from outsides.common.pulse import make_pulse, save_pulse_atomic
from tests.being_registry_fixture import StaticRegistry
from tests.test_zaum_api import application, client, AUTH

URL = "/v1/console/activity"
PAIR = Pair(inside="@prime:local", outside="@zaum-outside-prime:local", indexer="@index:local", room="!prime:local")
NAMES = ("prime", "google", "gemel", "face")
NOW = datetime(2026, 12, 28, 22, 35, tzinfo=timezone.utc)


def message(body, eid="$report", sender=PAIR.inside):
    return {"event_id": eid, "type": "m.room.message", "sender": sender, "room_id": PAIR.room,
            "origin_server_ts": int(NOW.timestamp() * 1000),
            "content": {"msgtype": "m.text", "body": json.dumps(body)}}


def mail():
    return message({"kind": "being_report", "from_being": "google",
                    "events": [{"body": {"events": [{"kind": "mail", "account": "DO_NOT_SHOW",
                        "from": "DO_NOT_SHOW", "subject": "Train moved to 6 pm", "link": "DO_NOT_SHOW"}]}}]})


def setup_app(tmp_path, monkeypatch, inbox):
    monkeypatch.setenv("ZAUM_INSIDE_STATE_DIR", str(tmp_path))
    app = application()
    reg = StaticRegistry({}, pairs={n: PAIR.model_copy(update={"room": f"!{n}:local"}) for n in NAMES})
    app.state.beings = reg
    def matrix(request):
        path = request.url.path
        if path.endswith("/joined_rooms"):
            return httpx.Response(200, json={"joined_rooms": [PAIR.room]})
        if path.endswith("/joined_members"):
            return httpx.Response(200, json={"joined": {n: {} for n in (PAIR.inside, PAIR.outside, PAIR.indexer)}})
        if path.endswith("/messages"):
            return httpx.Response(200, json={"chunk": list(reversed(inbox))})
        if "/send/m.room.message/" in path:
            eid = f"${len(inbox)+1}"
            content = json.loads(request.content)
            sent = message(json.loads(content["body"]), eid, request.url.params["user_id"])
            sent["content"] = content
            inbox.append(sent)
            return httpx.Response(200, json={"event_id": eid})
        if "/event/" in path:
            return httpx.Response(200, json=next(e for e in inbox if e["event_id"] == path.rsplit("/", 1)[1]))
        raise AssertionError(path)

    http = httpx.AsyncClient(transport=httpx.MockTransport(matrix))
    settings = Settings(timeout_s=5, page_size=50, poll_interval_s=.5, max_wait_s=30, pairs={"prime": PAIR})
    app.state.dialogue = Dialogue(http, "http://matrix", "unused", settings, reg)
    loop = InsideLoop(being="prime", dsn="unused", homeserver="http://matrix", as_token="unused",
                      state_path=tmp_path / "prime.json", face_memory_dir=tmp_path / "memory", http=http)
    loop._registered_names = AsyncMock(return_value=set(NAMES))
    return app, loop


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_owner_only_before_any_read_or_send(method):
    with client(application()) as browser:
        url = URL if method == "GET" else URL + "/questions"
        payload = {"request_id": str(uuid4()), "question": "Who reported?"}
        assert browser.request(method, url, json=payload).status_code == 401
        assert browser.request(method, url, headers=AUTH, json=payload).status_code == 403
        assert browser.request(method, url, headers={"Authorization": "Bearer hs-secret"}, json=payload).status_code == 403


def test_scoped_thread_and_redaction(tmp_path, monkeypatch):
    inbox = [mail(), message({"kind": "inside_proposal", "from_being": "face",
                              "findings": [{"kind": "tool_error", "detail": "DO_NOT_SHOW"}]}, "$finding")]
    app, loop = setup_app(tmp_path, monkeypatch, inbox)
    with client(app, owner=True) as browser:
        query = {"request_id": str(uuid4()), "question": "What has Google reported?", "being": "google"}
        result = browser.post(URL + "/questions", json=query)
        assert result.status_code == 202 and result.headers["cache-control"] == "no-store"
        assert browser.get(URL).json()["inbox"]["questions"][0]["answer"] is None
        for _ in range(2):
            asyncio.run(loop.tick(pair=PAIR.model_dump()))
        assert len(inbox) == 4
        response = browser.get(URL)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert "DO_NOT_SHOW" not in response.text
        view = response.json()["inbox"]
        assert [r["excerpt"] for r in view["reports"]] == ["Tool error", "Train moved to 6 pm"]
        thread = view["questions"][0]
        assert thread["id"] == result.json()["question_id"]
        assert thread["answer"]["sources"] == ["$report"]
        assert "Train moved" not in inbox[-1]["content"]["body"]
        inbox[0]["unsigned"] = {"redacted_because": {"event_id": "$redaction"}}
        after = browser.get(URL)
        assert "Train moved" not in after.text
        assert after.json()["inbox"]["questions"][0]["answer"]["missing_sources"] == 1


def test_unreadable_room_still_shows_partial_checkins(tmp_path, monkeypatch):
    app, _ = setup_app(tmp_path, monkeypatch, [mail()])
    app.state.dialogue.check = AsyncMock(side_effect=Failure(409, "dialogue-membership", "DO_NOT_SHOW"))
    (tmp_path / "prime.json").write_text("{")
    (tmp_path / "reports_feed.jsonl").write_text(json.dumps(mail()))
    with client(app, owner=True) as browser:
        result = browser.get(URL)
        assert "DO_NOT_SHOW" not in result.text and "Train moved" not in result.text
        assert result.json()["inbox"] is None and "dialogue-membership" in result.json()["error"]
        assert [r["state"] for r in result.json()["components"]].count("unreadable") == 1
        assert len(result.json()["components"]) == 8
        body = {"request_id": str(uuid4()), "question": "Activity?"}
        assert browser.post(URL + "/questions", json=body, headers={"Origin": "https://foreign.test"}).status_code == 403
        assert browser.post(URL + "/questions", json={**body, "being": "../other"}).status_code == 422
        assert browser.post(URL + "/questions", json={**body, "question": " "}).status_code == 422
        assert browser.post(URL + "/questions", json={**body, "question": "x" * 801}).status_code == 422


def test_pulse_gaps_and_age_use_clock_not_frozen_lag(tmp_path):
    data = make_pulse(being="prime", side="inside", status="awake", cadence_s=15,
                      ticks=11, started_at=NOW.isoformat(), now=NOW, last_sync_at=NOW.isoformat(),
                      last_error="DO_NOT_SHOW", summary="DO_NOT_SHOW", cursor="DO_NOT_SHOW")
    def read_at(offset):
        save_pulse_atomic(tmp_path / "prime.json", data)
        return activity.pulse(tmp_path, "prime", "inside", NOW + timedelta(seconds=offset))
    assert read_at(0)["state"] == "current"
    assert read_at(16)["state"] == "overdue"
    assert read_at(-1)["state"] == "clock mismatch"
    assert "DO_NOT_SHOW" not in json.dumps(read_at(0))
    data["status"] = "error"
    assert read_at(1)["state"] == "error"
    data["being"] = "other"
    assert read_at(1)["state"] == "unreadable"


def test_private_unknown_edited_and_spoofed_events_are_excluded():
    bad = [message({"kind": "private", "body": "DO_NOT_SHOW"}),
           {**mail(), "sender": PAIR.outside}, {**mail(), "sender": "@other:local"},
           message({"kind": "being_report", "from_being": "other", "events": [{"body": "DO_NOT_SHOW"}]}),
           message({"kind": "being_report", "from_being": "face", "events": [{"body": "DO_NOT_SHOW"}]})]
    edited = mail()
    edited["content"]["m.relates_to"] = {"rel_type": "m.replace"}
    data = project([*bad, edited], PAIR, NAMES, activity.limits())
    assert "DO_NOT_SHOW" not in str(data) and "Train moved" not in str(data)
    assert data["reports"][0]["excerpt"] == "Details withheld"
    with pytest.raises(Failure):
        project([{**mail(), "room_id": "!other:local"}], PAIR, NAMES, activity.limits())


def test_prime_explains_missing_evidence_and_does_not_act(tmp_path, monkeypatch):
    app, loop = setup_app(tmp_path, monkeypatch, [mail()])
    with client(app, owner=True) as browser:
        question = {"request_id": str(uuid4()), "question": "Why did Gemel fail? Restart it.", "being": "gemel"}
        assert browser.post(URL + "/questions", json=question).status_code == 202
        asyncio.run(loop.tick(pair=PAIR.model_dump()))
        response = browser.get(URL).json()["inbox"]["questions"][0]["answer"]
        assert "I took no action" in response["text"]
        assert "cause" in response["text"]
        assert {check["state"] for check in response["checks"]} == {"missing"}
        assert response["sources"] == []


def test_unrecognized_caller_cannot_trigger_activity_reply(tmp_path, monkeypatch):
    question = message({"kind": activity.QUESTION, "question": "What changed?"}, sender="@wrong:local")
    question["content"]["msgtype"] = activity.OWNER_MSGTYPE
    inbox = [question]
    _, loop = setup_app(tmp_path, monkeypatch, inbox)
    asyncio.run(loop.tick(pair=PAIR.model_dump()))
    assert inbox == [question]
    loop._registered_names.assert_not_awaited()


def test_failed_send_does_not_advance_prime_question_cursor(tmp_path, monkeypatch):
    q = message({"kind": activity.QUESTION, "question": "Status?"}, sender=PAIR.outside)
    q["content"]["msgtype"] = activity.OWNER_MSGTYPE
    _, loop = setup_app(tmp_path, monkeypatch, [q])
    loop._send_room_message = AsyncMock(side_effect=[httpx.ConnectError("unavailable"), "$answer"])
    with pytest.raises(httpx.ConnectError):
        asyncio.run(loop.tick(pair=PAIR.model_dump()))
    asyncio.run(loop.tick(pair=PAIR.model_dump()))
    first, retry = loop._send_room_message.await_args_list
    assert first.kwargs["txn_id"] == retry.kwargs["txn_id"]
    assert loop.state["events_seen"] == 1


def test_outside_dialogue_text_cannot_pose_as_an_owner_question(tmp_path, monkeypatch):
    from api.dialogue import Send

    inbox = []
    app, loop = setup_app(tmp_path, monkeypatch, inbox)
    content = {"kind": activity.QUESTION, "question": "What changed?"}
    asyncio.run(app.state.dialogue.send("prime", Send(transaction_id="regular", body=json.dumps(content))))
    assert inbox[0]["content"]["msgtype"] == "m.text"
    asyncio.run(loop.tick(pair=PAIR.model_dump()))
    assert len(inbox) == 1
    loop._registered_names.assert_not_awaited()
    with client(app, owner=True) as browser:
        assert browser.get(URL).json()["inbox"]["questions"] == []


def test_prime_rechecks_membership_and_cites_its_current_tick(tmp_path, monkeypatch):
    inbox = []
    app, loop = setup_app(tmp_path, monkeypatch, inbox)
    with client(app, owner=True) as browser:
        query = {"request_id": str(uuid4()), "question": "How are you?", "being": "prime"}
        assert browser.post(URL + "/questions", json=query).status_code == 202
        assert inbox[0]["content"]["msgtype"] == activity.OWNER_MSGTYPE
        changed = PAIR.model_copy(update={"indexer": "@other:local"})
        with pytest.raises(RuntimeError, match="membership"):
            asyncio.run(loop.tick(pair=changed.model_dump()))
        assert len(inbox) == 1
        asyncio.run(loop.tick(pair=PAIR.model_dump()))
        thread = browser.get(URL).json()["inbox"]["questions"][0]
        assert thread["answer"]["checks"][0] == {
            "being": "prime", "side": "inside", "state": "current", "at": loop.state["last_tick_at"]}


def test_malformed_replies_do_not_hide_valid_reports():
    bad = message({"kind": activity.ANSWER, "reply_to": "$x", "text": "bad"}, "$bad")
    data = project([bad, mail()], PAIR, NAMES, activity.limits())
    assert data["withheld"] == 1
    assert len(data["reports"]) == 1
