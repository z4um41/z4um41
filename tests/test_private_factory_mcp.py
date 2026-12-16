"""Tests for the private-by-default factory, skills server and MCP handler."""
from __future__ import annotations

import json
import re

import pytest

from outsides.factory import (
    LIVE,
    AccessDeniedError,
    AccessPolicy,
    FactoryLimits,
    FactoryMcpServer,
    FactoryStore,
    InvalidInputError,
    NotFoundError,
    Overlap,
    OverlapError,
    Principal,
    SkillsServer,
    WorkspaceDamagedError,
    handle_mcp_request,
)

OWNER = Principal("owner@example.com", is_org_member=True)
PEER = Principal("peer@example.com", groups=frozenset({"designers"}), is_org_member=True)
GUEST = Principal("guest@example.net")

TOOLS = {
    "list_apps", "list_skills", "get_skill", "save_app_files", "read_app_file",
    "load_app_data", "trial_status", "go_live", "set_app_access",
}


@pytest.fixture
def store(tmp_path):
    return FactoryStore(tmp_path)


@pytest.fixture
def server(tmp_path):
    return FactoryMcpServer.open(tmp_path, owners=[OWNER.user_id])


def publish(store, files=None, app="planner"):
    store.save_files(OWNER, app, files or {"main.py": "v1"})
    store.go_live(OWNER, app)


def co_own(store, app="planner"):
    store.set_access(OWNER, app, "members", owners=[OWNER.user_id, PEER.user_id])


def add_skill(root, name, text="---\nname: x\ndescription: Does a thing.\n---\n# Steps\n1. Go.\n", **files):
    folder = root / "skills" / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(text)
    for file_name, content in files.items():
        (folder / file_name.replace("__", ".")).write_text(content)
    return folder


def rpc(server, method, params=None, principal=OWNER, request_id=1):
    payload = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        payload["params"] = params
    return handle_mcp_request(payload, principal, server=server)


def call(server, tool, arguments=None, principal=OWNER):
    response = rpc(server, "tools/call", {"name": tool, "arguments": arguments or {}}, principal)
    assert "error" not in response, response
    return response["result"]


def text_of(result):
    return "\n".join(block["text"] for block in result["content"])


# Access


def test_new_app_is_private_to_its_creator(store):
    publish(store)
    policy = store.get_policy(OWNER, "planner")
    assert policy == AccessPolicy(mode="private", owners=[OWNER.user_id])
    assert policy.explicit_public_opt_in is False
    assert [app.name for app in store.list_apps(OWNER)] == ["planner"]
    for outsider in (PEER, GUEST):
        assert store.list_apps(outsider) == []
        assert not store.can_view(outsider, "planner")
    assert not store.can_view(None, "planner")


def test_hidden_app_is_indistinguishable_from_a_missing_one(store):
    publish(store, app="hidden")
    messages = []
    for app in ("hidden", "absent"):
        for operation in (
            lambda: store.read_file(PEER, app, "main.py"),
            lambda: store.trial_status(PEER, app),
            lambda: store.go_live(PEER, app),
            lambda: store.load_data(PEER, app, [{"a": 1}]),
            lambda: store.read_data(PEER, app),
            lambda: store.set_access(PEER, app, "org"),
            lambda: store.take_from(PEER, app, OWNER.user_id),
        ):
            with pytest.raises(NotFoundError) as refusal:
                operation()
            messages.append(str(refusal.value).replace(app, "APP"))
    assert len(set(messages)) == 1
    with pytest.raises(AccessDeniedError, match="Choose another name"):
        store.save_files(PEER, "hidden", {"main.py": "mine now"})


@pytest.mark.parametrize(("policy", "admitted"), [
    (AccessPolicy(owners=["owner@example.com"]), {"owner"}),
    (AccessPolicy("members", ["owner@example.com"]), {"owner"}),
    (AccessPolicy("members", ["owner@example.com"], ["guest@example.net"]), {"owner", "guest"}),
    (AccessPolicy("members", ["owner@example.com"], [], ["designers"]), {"owner", "peer"}),
    (AccessPolicy("org", ["owner@example.com"]), {"owner", "peer"}),
    (AccessPolicy("org", ["owner@example.com"], ["guest@example.net"]), {"owner", "peer", "guest"}),
    (AccessPolicy("org", ["owner@example.com"], explicit_public_opt_in=True), {"owner", "peer", "guest", "anonymous"}),
])
def test_policy_admits_exactly_the_stated_people(policy, admitted):
    people = {"owner": OWNER, "peer": PEER, "guest": GUEST, "anonymous": None}
    assert {name for name, person in people.items() if policy.allows(person)} == admitted


@pytest.mark.parametrize("fields", [
    {"mode": "public", "owners": ["a"]},
    {"owners": []},
    {"owners": "abc"},
    {"owners": ["a"], "allowed_users": ["b"]},
    {"owners": ["a"], "explicit_public_opt_in": True},
    {"mode": "members", "owners": ["a"], "explicit_public_opt_in": True},
    {"mode": "org", "owners": ["a"], "explicit_public_opt_in": "false"},
])
def test_contradictory_policies_are_refused(fields):
    with pytest.raises(InvalidInputError):
        AccessPolicy(**fields)


def test_only_owners_change_access_load_data_or_go_live(store):
    publish(store)
    store.set_access(OWNER, "planner", "org")
    store.save_files(PEER, "planner", {"main.py": "peer"})
    for operation in (
        lambda: store.set_access(PEER, "planner", "org", owners=[PEER.user_id]),
        lambda: store.load_data(PEER, "planner", [{"a": 1}]),
        lambda: store.go_live(PEER, "planner"),
        lambda: store.take_from(PEER, "planner", OWNER.user_id),
    ):
        with pytest.raises(AccessDeniedError):
            operation()
    assert store.read_file(OWNER, "planner", "main.py").content == "v1"


def test_public_opt_in_never_carries_over_and_private_clears_sharing(store):
    publish(store)
    store.set_access(OWNER, "planner", "org", allowed_users=[GUEST.user_id], explicit_public_opt_in=True)
    assert store.can_view(None, "planner")
    store.set_access(OWNER, "planner", "org")
    assert not store.can_view(None, "planner")
    assert store.can_view(GUEST, "planner")
    store.set_access(OWNER, "planner", "private")
    store.set_access(OWNER, "planner", "members")
    assert not store.can_view(GUEST, "planner")


def test_principal_needs_an_identity():
    for bad in ("", "  ", None, LIVE):
        with pytest.raises(InvalidInputError):
            Principal(bad)
    assert Principal(" Owner@Example.com ").user_id == OWNER.user_id


# Names and paths


@pytest.mark.parametrize("name", ["", "Planner", "../x", "a/b", "a--b", "-a", "a-", "a\n", ".", "a" * 64, None])
def test_bad_app_names_are_refused(store, name):
    with pytest.raises(InvalidInputError):
        store.save_files(OWNER, name, {"main.py": "x"})


@pytest.mark.parametrize("path", [
    "", "/etc/passwd", "../x", "a/../../x", "a//b", "./a", "a\\b", "a\x00b", "a\n", ".env", "a/.git/config", "a/", "a.",
])
def test_paths_cannot_leave_the_app(store, path):
    publish(store)
    with pytest.raises(InvalidInputError):
        store.save_files(OWNER, "planner", {path: "x"})
    with pytest.raises(InvalidInputError):
        store.read_file(OWNER, "planner", path)
    with pytest.raises(InvalidInputError):
        store.take_from(OWNER, "planner", LIVE, [path])


def test_links_on_disk_cannot_lead_out(store, tmp_path, tmp_path_factory):
    publish(store)
    secret = tmp_path_factory.mktemp("elsewhere") / "secret.txt"
    secret.write_text("secret")
    (tmp_path / "apps" / "planner" / "link.txt").symlink_to(secret)
    with pytest.raises(WorkspaceDamagedError):
        store.read_file(OWNER, "planner", "link.txt")
    with pytest.raises(WorkspaceDamagedError):
        store.trial_status(OWNER, "planner")


def test_files_that_would_collide_on_disk_are_refused(store):
    publish(store, {"src/main.py": "v1"})
    for path in ("src/Main.py", "Src/other.py", "src", "src/main.py/inner.py"):
        with pytest.raises(InvalidInputError, match="clashes"):
            store.save_files(OWNER, "planner", {path: "x"})


def test_unowned_files_are_never_handed_to_the_first_caller(store, tmp_path):
    (tmp_path / "apps" / "stray").mkdir()
    with pytest.raises(WorkspaceDamagedError):
        store.save_files(GUEST, "stray", {"main.py": "x"})


def test_missing_root_and_damaged_policy_fail_loudly(store, tmp_path):
    with pytest.raises(FileNotFoundError):
        FactoryStore(tmp_path / "unmounted")
    publish(store)
    (tmp_path / "access" / "planner.json").write_text('{"policy": {"mode": "org"}, "live": null}')
    with pytest.raises(WorkspaceDamagedError):
        store.can_view(OWNER, "planner")


def test_limits_are_enforced(tmp_path):
    store = FactoryStore(tmp_path, limits=FactoryLimits(max_file_bytes=3, max_files_per_save=1, max_rows_per_load=1))
    with pytest.raises(InvalidInputError, match="3 bytes"):
        store.save_files(OWNER, "planner", {"a.py": "four"})
    with pytest.raises(InvalidInputError, match="1 files"):
        store.save_files(OWNER, "planner", {"a.py": "", "b.py": ""})
    store.save_files(OWNER, "planner", {"a.py": "ok"})
    with pytest.raises(InvalidInputError, match="1 rows"):
        store.load_data(OWNER, "planner", [{}, {}])


# Trials


def test_trials_are_isolated_until_go_live(store, tmp_path):
    publish(store)
    co_own(store)
    store.save_files(PEER, "planner", {"main.py": "peer", "extra.py": "new"})
    assert store.read_file(PEER, "planner", "main.py").version == "trial"
    assert store.read_file(PEER, "planner", "main.py", live_only=True).content == "v1"
    assert store.read_file(OWNER, "planner", "main.py").content == "v1"
    with pytest.raises(NotFoundError):
        store.read_file(OWNER, "planner", "extra.py")

    assert store.go_live(PEER, "planner") == ("extra.py", "main.py")
    assert store.read_file(OWNER, "planner", "main.py").content == "peer"
    assert (tmp_path / "apps" / "planner" / "extra.py").read_text() == "new"
    assert store.trial_status(PEER, "planner").trial_files == ()
    assert store.list_apps(OWNER)[0].last_live_by == PEER.user_id
    with pytest.raises(NotFoundError, match="no trial changes"):
        store.go_live(PEER, "planner")


def test_similar_ids_get_separate_trials(store):
    dotted, dashed = Principal("a.b@example.com"), Principal("a-b@example.com")
    store.save_files(dotted, "planner", {"main.py": "dotted"})
    store.set_access(dotted, "planner", "members", allowed_users=[dashed.user_id])
    assert store.trial_status(dashed, "planner").trial_files == ()


def test_overlap_blocks_go_live_until_the_other_version_is_taken(store):
    publish(store)
    co_own(store)
    store.save_files(OWNER, "planner", {"main.py": "owner", "only-mine.py": "x"})
    store.save_files(PEER, "planner", {"main.py": "peer"})
    with pytest.raises(OverlapError) as blocked:
        store.go_live(OWNER, "planner")
    assert blocked.value.overlaps == (Overlap("main.py", PEER.user_id),)
    assert store.read_file(PEER, "planner", "main.py", live_only=True).content == "v1"

    assert store.take_from(OWNER, "planner", PEER.user_id) == ("main.py",)
    assert store.read_file(OWNER, "planner", "main.py").content == "peer"
    store.save_files(OWNER, "planner", {"main.py": "owner and peer"})
    assert store.trial_status(OWNER, "planner").ready

    store.save_files(PEER, "planner", {"main.py": "peer again"})
    assert store.trial_status(OWNER, "planner").overlaps == (Overlap("main.py", PEER.user_id),)
    store.take_from(OWNER, "planner", PEER.user_id, ["main.py"])
    store.go_live(OWNER, "planner")
    assert store.read_file(PEER, "planner", "main.py", live_only=True).content == "peer again"


def test_a_trial_cannot_overwrite_newer_live_work(store):
    publish(store)
    co_own(store)
    store.save_files(PEER, "planner", {"main.py": "peer"})
    store.save_files(OWNER, "planner", {"main.py": "owner"})
    store.take_from(OWNER, "planner", PEER.user_id)
    store.save_files(OWNER, "planner", {"main.py": "combined"})
    store.go_live(OWNER, "planner")

    store.save_files(PEER, "planner", {"main.py": "peer v2"})
    with pytest.raises(OverlapError) as blocked:
        store.go_live(PEER, "planner")
    assert blocked.value.overlaps == (Overlap("main.py", LIVE),)
    assert store.take_from(PEER, "planner", LIVE) == ("main.py",)
    store.save_files(PEER, "planner", {"main.py": "combined v2"})
    store.go_live(PEER, "planner")
    assert store.read_file(OWNER, "planner", "main.py").content == "combined v2"


def test_taking_an_outdated_trial_still_shows_the_live_overlap(store):
    publish(store)
    co_own(store)
    store.save_files(PEER, "planner", {"main.py": "based on v1"})
    (store.root / "apps" / "planner" / "main.py").write_text("v2")
    store.take_from(OWNER, "planner", PEER.user_id)
    assert store.trial_status(OWNER, "planner").overlaps == (Overlap("main.py", LIVE),)


def test_identical_or_separate_changes_do_not_overlap(store):
    publish(store)
    co_own(store)
    store.save_files(OWNER, "planner", {"main.py": "same", "a.py": "a"})
    store.save_files(PEER, "planner", {"main.py": "same", "b.py": "b"})
    store.go_live(OWNER, "planner")
    store.go_live(PEER, "planner")
    assert store.trial_status(OWNER, "planner").live_files == ("a.py", "b.py", "main.py")


def test_take_from_refuses_itself_and_missing_files(store):
    publish(store)
    co_own(store)
    with pytest.raises(InvalidInputError):
        store.take_from(OWNER, "planner", OWNER.user_id)
    with pytest.raises(NotFoundError):
        store.take_from(OWNER, "planner", PEER.user_id)
    with pytest.raises(NotFoundError, match="nope.py"):
        store.take_from(OWNER, "planner", LIVE, ["nope.py"])


# Data


def test_data_lives_apart_from_source(store, tmp_path):
    publish(store)
    first = store.load_data(OWNER, "planner", [{"day": "Mon", "note": "line\nbreak"}])
    second = store.load_data(OWNER, "planner", [{"day": "Tue"}])
    assert (first.total, second.loaded, second.total) == (1, 1, 2)
    rows_path = tmp_path / "data" / "planner" / "rows.jsonl"
    assert [json.loads(line) for line in rows_path.read_text().splitlines()] == store.read_data(OWNER, "planner")
    assert store.trial_status(OWNER, "planner").live_files == ("main.py",)
    assert store.load_data(OWNER, "planner", [{"day": "Wed"}], replace=True).total == 1
    assert store.read_data(OWNER, "planner") == [{"day": "Wed"}]


def test_bad_rows_change_nothing_and_rows_are_not_source(store):
    publish(store)
    store.load_data(OWNER, "planner", [{"a": 1}])
    for rows in ([{"a": 2}, "text"], [{"a": float("nan")}], [{"a": object()}], {"a": 1}):
        with pytest.raises(InvalidInputError):
            store.load_data(OWNER, "planner", rows)
    assert store.read_data(OWNER, "planner") == [{"a": 1}]
    with pytest.raises(InvalidInputError, match="data rows"):
        store.save_files(OWNER, "planner", {"seed/rows.jsonl": "{}"})


# Skills


def test_skills_list_and_read_with_helpers(tmp_path):
    folder = add_skill(tmp_path, "weekly-review", template__md="Template")
    (folder / "lib").mkdir()
    (folder / "lib" / "image.bin").write_bytes(b"\xff\xfe")
    (folder / ".hidden").write_text("no")
    skills = SkillsServer(tmp_path, owners=[OWNER.user_id])
    assert [(s.name, s.description) for s in skills.list_skills(OWNER)] == [("weekly-review", "Does a thing.")]
    skill = skills.get_skill("weekly-review", OWNER)
    assert "1. Go." in skill.instructions
    assert [(f.path, f.content) for f in skill.files] == [("template.md", "Template"), ("lib/image.bin", None)]
    assert "isn't text" in skill.files[1].note


def test_skills_are_private_until_shared(tmp_path):
    folder = add_skill(tmp_path, "personal")
    skills = SkillsServer(tmp_path, owners=[OWNER.user_id])
    assert skills.list_skills(PEER) == []
    with pytest.raises(NotFoundError) as hidden:
        skills.get_skill("personal", PEER)
    with pytest.raises(NotFoundError) as absent:
        skills.get_skill("absent", PEER)
    assert str(hidden.value).replace("personal", "absent") == str(absent.value)

    policy = AccessPolicy("members", [OWNER.user_id], [], ["designers"])
    (folder / "access.json").write_text(json.dumps(policy.to_dict()))
    assert skills.get_skill("personal", PEER).files == ()
    assert skills.list_skills(GUEST) == []


def test_broken_skills_are_reported_not_hidden(tmp_path):
    add_skill(tmp_path, "good", "# Title\n\nFirst line of prose.\n")
    (tmp_path / "skills" / "empty").mkdir()
    skills = SkillsServer(tmp_path, owners=[OWNER.user_id]).list_skills(OWNER)
    assert [(s.name, s.description, bool(s.problem)) for s in skills] == [
        ("empty", "", True), ("good", "First line of prose.", False),
    ]


@pytest.mark.parametrize("front", [
    "description: One two.", 'description: "One two."', "description: >-\n  One\n  two.\nname: x",
])
def test_skill_descriptions_parse(tmp_path, front):
    add_skill(tmp_path, "s", f"---\n{front}\n---\nBody")
    assert SkillsServer(tmp_path, owners=["o"]).get_skill("s", Principal("o")).description == "One two."


def test_skill_names_and_links_cannot_lead_out(tmp_path, tmp_path_factory):
    skills = SkillsServer(tmp_path, owners=[OWNER.user_id])
    with pytest.raises(InvalidInputError):
        skills.get_skill("../apps", OWNER)
    outside = tmp_path_factory.mktemp("elsewhere")
    (outside / "SKILL.md").write_text("secret")
    (tmp_path / "skills" / "linked").symlink_to(outside)
    with pytest.raises(WorkspaceDamagedError):
        skills.get_skill("linked", OWNER)


# MCP


def test_initialize_and_tools_list(server):
    result = rpc(server, "initialize", {"protocolVersion": "2025-06-18"})["result"]
    assert result["protocolVersion"] == "2025-06-18"
    assert "tools" in result["capabilities"]
    assert rpc(server, "initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"] == "2025-11-25"
    assert rpc(server, "ping")["result"] == {}
    tools = rpc(server, "tools/list")["result"]["tools"]
    assert {tool["name"] for tool in tools} == TOOLS
    assert all(tool["description"] and tool["inputSchema"]["type"] == "object" for tool in tools)
    assert "10000 rows" in next(t for t in tools if t["name"] == "load_app_data")["description"]


@pytest.mark.parametrize("principal", [None, "owner@example.com", {"user_id": "owner@example.com"}])
def test_every_request_needs_a_signed_in_person(server, principal):
    requests = [("initialize", {}), ("ping", {}), ("tools/list", {}), ("unknown", {})]
    requests += [("tools/call", {"name": name, "arguments": {}}) for name in TOOLS]
    for method, params in requests:
        response = rpc(server, method, params, principal)
        assert response["error"]["code"] == -32001
        assert "result" not in response


def test_a_public_app_still_needs_sign_in_over_mcp(server):
    publish(server.store)
    server.store.set_access(OWNER, "planner", "org", explicit_public_opt_in=True)
    response = rpc(server, "tools/call", {
        "name": "read_app_file", "arguments": {"app": "planner", "path": "main.py"},
    }, principal=None)
    assert response["error"]["code"] == -32001


def test_protocol_errors(server):
    def send(payload):
        return handle_mcp_request(payload, OWNER, server=server)

    for bad in ([], "x", None, {"id": 1, "method": "ping"}, {"jsonrpc": "2.0", "id": 1},
                {"jsonrpc": "2.0", "id": None, "method": "ping"}, {"jsonrpc": "2.0", "id": True, "method": "ping"}):
        assert send(bad)["error"]["code"] == -32600
    assert send({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert send({"jsonrpc": "2.0", "id": "q", "method": "nope"}) == {
        "jsonrpc": "2.0", "id": "q", "error": {"code": -32601, "message": "This server has no method named 'nope'."},
    }
    assert rpc(server, "tools/call", {"name": "delete_everything"})["error"]["code"] == -32602
    assert rpc(server, "tools/list", [])["error"]["code"] == -32602


@pytest.mark.parametrize(("tool", "arguments"), [
    ("go_live", {}),
    ("go_live", {"app": 3}),
    ("go_live", {"app": "planner", "force": True}),
    ("save_app_files", {"app": "planner"}),
    ("save_app_files", {"app": "planner", "files": [{"path": "a.py"}]}),
    ("save_app_files", {"app": "planner", "files": [{"path": "a.py", "content": ""}] * 2}),
    ("save_app_files", {"app": "planner", "take_paths": ["a.py"]}),
    ("set_app_access", {"app": "planner", "mode": "public"}),
    ("set_app_access", {"app": "planner", "mode": "org", "explicit_public_opt_in": "yes"}),
    ("load_app_data", {"app": "planner", "rows": ["text"]}),
])
def test_bad_arguments_get_a_readable_refusal(server, tool, arguments):
    publish(server.store)
    result = call(server, tool, arguments)
    assert result["isError"] is True
    assert text_of(result)


def test_full_app_flow_over_mcp(server):
    seen = []

    def use(tool, arguments=None, principal=OWNER, error=False):
        result = call(server, tool, arguments, principal)
        assert result["isError"] is error, result
        seen.append(text_of(result))
        return result

    def file(content):
        return [{"path": "main.py", "content": content}]

    use("list_apps")
    saved = use("save_app_files", {"app": "planner", "files": file("v1")})
    assert saved["structuredContent"]["ready_to_go_live"] is True
    assert "Private: only its owners" in text_of(use("go_live", {"app": "planner"}))
    assert use("list_apps", principal=PEER)["structuredContent"] == {"apps": []}
    use("read_app_file", {"app": "planner", "path": "main.py"}, PEER, error=True)

    use("set_app_access", {"app": "planner", "mode": "members", "owners": [OWNER.user_id, PEER.user_id]})
    use("save_app_files", {"app": "planner", "files": file("peer")}, PEER)
    overlapped = use("save_app_files", {"app": "planner", "files": file("owner")})
    assert overlapped["structuredContent"]["overlaps"] == [{"path": "main.py", "other": PEER.user_id}]
    blocked = use("go_live", {"app": "planner"}, error=True)
    assert PEER.user_id in text_of(blocked) and "take_from" in text_of(blocked)

    use("save_app_files", {"app": "planner", "take_from": PEER.user_id, "files": file("both")})
    use("go_live", {"app": "planner"})
    read = use("read_app_file", {"app": "planner", "path": "main.py", "live_only": True}, PEER)
    assert read["content"][1]["text"] == "both"
    status = use("trial_status", {"app": "planner"}, PEER)
    assert status["structuredContent"]["overlaps"] == [{"path": "main.py", "other": "live"}]

    loaded = use("load_app_data", {"app": "planner", "rows": [{"a": 1}, {"a": 2}]})
    assert loaded["structuredContent"] == {"loaded": 2, "total": 2, "replaced": False}
    assert "Public" in text_of(use("set_app_access", {
        "app": "planner", "mode": "org", "explicit_public_opt_in": True,
    }))

    definitions = json.dumps(rpc(server, "tools/list")["result"])
    jargon = re.compile(r"\b(git|commit|branch|merge|push|pull request|rebase|repo)\b", re.IGNORECASE)
    assert not jargon.search("\n".join([*seen, definitions]))


def test_partial_save_says_what_happened(server):
    publish(server.store)
    co_own(server.store)
    server.store.save_files(PEER, "planner", {"main.py": "peer"})
    result = call(server, "save_app_files", {
        "app": "planner", "take_from": PEER.user_id, "files": [{"path": "../x", "content": ""}],
    })
    assert result["isError"] is True
    assert "Brought these files" in text_of(result) and "weren't saved" in text_of(result)


def test_skills_over_mcp(server, tmp_path):
    add_skill(tmp_path, "weekly-review", helper__txt="Helper text")
    assert "weekly-review: Does a thing." in text_of(call(server, "list_skills"))
    result = call(server, "get_skill", {"name": "weekly-review"})
    assert "1. Go." in result["content"][1]["text"]
    assert result["content"][2]["text"] == "Helper file helper.txt:\nHelper text"
    assert call(server, "list_skills", principal=PEER)["structuredContent"] == {"skills": []}
    assert call(server, "get_skill", {"name": "weekly-review"}, PEER)["isError"] is True


def test_internal_failures_are_logged_without_leaking_paths(server, tmp_path, caplog):
    publish(server.store)
    (tmp_path / "access" / "planner.json").write_text("not json")
    response = rpc(server, "tools/call", {"name": "list_apps"})
    assert response["error"]["code"] == -32603
    assert str(tmp_path) not in json.dumps(response)
    reference = re.search(r"[0-9a-f]{12}", response["error"]["message"]).group()
    assert reference in caplog.text and "planner.json" in caplog.text


def test_workspace_from_environment_is_explicit(tmp_path, monkeypatch):
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_skills"}}
    monkeypatch.delenv("FACTORY_ROOT", raising=False)
    monkeypatch.delenv("FACTORY_OWNERS", raising=False)
    with pytest.raises(RuntimeError, match="FACTORY_ROOT and FACTORY_OWNERS"):
        handle_mcp_request(request, OWNER)
    add_skill(tmp_path, "mine")
    monkeypatch.setenv("FACTORY_ROOT", str(tmp_path))
    monkeypatch.setenv("FACTORY_OWNERS", f"{OWNER.user_id},{PEER.user_id}")
    assert "mine" in text_of(handle_mcp_request(request, PEER)["result"])
