"""MCP server for the private factory, as a JSON-RPC 2.0 message handler.

This module has no transport and no sign-in. The host authenticates the person,
passes one decoded JSON-RPC message and the resulting `Principal`, and sends
back whatever is returned. `None` means there is nothing to send.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import logging
import os
from pathlib import Path
from typing import Any
import uuid

from .skills import SkillsServer
from .store import (
    ACCESS_MODES,
    LIVE,
    AccessPolicy,
    FactoryError,
    FactoryLimits,
    FactoryStore,
    InvalidInputError,
    Overlap,
    OverlapError,
    Principal,
    TrialStatus,
)

logger = logging.getLogger(__name__)

# Newest first. 2025-03-26 is left out because it requires batch support.
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2024-11-05")
SERVER_INFO = {"name": "private-factory", "version": "1.0.0"}

INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
SIGN_IN_REQUIRED = -32001

_TYPES: dict[str, Callable[[Any], bool]] = {
    "string": lambda value: isinstance(value, str),
    "boolean": lambda value: isinstance(value, bool),
    "array": lambda value: isinstance(value, list),
    "object": lambda value: isinstance(value, dict),
}


class _RpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class _Reply:
    text: str
    data: dict[str, Any] | None = None
    parts: tuple[str, ...] = ()
    is_error: bool = False

    def to_result(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "content": [{"type": "text", "text": text} for text in (self.text, *self.parts)],
            "isError": self.is_error,
        }
        if self.data is not None:
            result["structuredContent"] = self.data
        return result


@dataclass(frozen=True)
class _Tool:
    name: str
    description: str
    properties: dict[str, Any]
    required: tuple[str, ...]
    run: Callable[[Principal, dict[str, Any]], _Reply]
    read_only: bool = False
    destructive: bool = False

    @property
    def schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": self.properties,
            "required": list(self.required),
            "additionalProperties": False,
        }

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.schema,
            "annotations": {
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "openWorldHint": False,
            },
        }


def _check(value: Any, schema: Mapping[str, Any], label: str) -> None:
    """Check a value against the parts of JSON Schema that the tools use."""
    if not _TYPES[schema["type"]](value):
        raise InvalidInputError(f"{label} must be of type {schema['type']}.")
    if "enum" in schema and value not in schema["enum"]:
        raise InvalidInputError(f"{label} must be one of: {', '.join(schema['enum'])}.")
    if schema["type"] == "array":
        for number, item in enumerate(value, start=1):
            _check(item, schema["items"], f"{label} item {number}")
    if schema["type"] == "object" and "properties" in schema:
        missing = [name for name in schema["required"] if name not in value]
        if missing:
            raise InvalidInputError(f"{label} is missing: {', '.join(missing)}.")
        unknown = sorted(set(value) - set(schema["properties"]))
        if unknown:
            raise InvalidInputError(f"{label} has unknown fields: {', '.join(unknown)}.")
        for name, item in value.items():
            _check(item, schema["properties"][name], f"'{name}'")


def _text(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _texts(description: str) -> dict[str, Any]:
    return {"type": "array", "items": {"type": "string"}, "description": description}


def _who(policy: AccessPolicy) -> str:
    owners = f"Owners: {', '.join(policy.owners)}."
    if policy.explicit_public_opt_in:
        return f"Public: anyone can open it without signing in. {owners}"
    if policy.mode == "private":
        return f"Private: only its owners can open it. {owners}"
    shared = [*policy.allowed_users, *(f"the group {group}" for group in policy.allowed_groups)]
    if policy.mode == "org":
        shared.insert(0, "everyone in the organization")
    return f"Shared with {', '.join(shared) or 'nobody else yet'}. {owners}"


def _overlap_lines(overlaps: tuple[Overlap, ...]) -> str:
    lines = [
        f"- {overlap.path}: the live version changed after you started"
        if overlap.other == LIVE else f"- {overlap.path}: {overlap.other} is changing it too"
        for overlap in overlaps
    ]
    return "\n".join(lines) + (
        "\nTo settle this, read your version, then use save_app_files with 'take_from' to bring in "
        "theirs. Include your combined version in 'files' to keep both sets of changes."
    )


def _overlap_data(overlaps: tuple[Overlap, ...]) -> list[dict[str, str]]:
    return [{"path": overlap.path, "other": overlap.other} for overlap in overlaps]


class FactoryMcpServer:
    """Connects MCP tools to one workspace."""

    def __init__(self, store: FactoryStore, skills: SkillsServer) -> None:
        self.store = store
        self.skills = skills
        self._tools = {tool.name: tool for tool in self._define_tools()}

    @classmethod
    def open(
        cls, root: str | Path, *, owners: list[str], limits: FactoryLimits = FactoryLimits(),
    ) -> FactoryMcpServer:
        """Open a workspace. `owners` own every skill that has no policy of its own."""
        return cls(FactoryStore(root, limits=limits), SkillsServer(root, owners=owners, limits=limits))

    @classmethod
    def from_environment(cls) -> FactoryMcpServer:
        """Read `FACTORY_ROOT` and comma-separated `FACTORY_OWNERS`. Both are required."""
        missing = [name for name in ("FACTORY_ROOT", "FACTORY_OWNERS") if not os.environ.get(name, "").strip()]
        if missing:
            raise RuntimeError(f"Set {' and '.join(missing)} before you start the factory server.")
        return cls.open(os.environ["FACTORY_ROOT"], owners=os.environ["FACTORY_OWNERS"].split(","))

    def handle(self, payload: Any, principal: Principal | None) -> dict[str, Any] | None:
        """Answer one JSON-RPC message for one signed-in person."""
        request_id = payload.get("id") if isinstance(payload, dict) else None
        if isinstance(request_id, bool) or not isinstance(request_id, (str, int)):
            request_id = None
        try:
            if (
                not isinstance(payload, dict)
                or payload.get("jsonrpc") != "2.0"
                or not isinstance(payload.get("method"), str)
                or ("id" in payload and request_id is None)
            ):
                raise _RpcError(INVALID_REQUEST, "Send one JSON-RPC 2.0 request with a method and a text or number ID.")
            if "id" not in payload:
                return None  # A notification. None of them change anything here.
            if not isinstance(principal, Principal):
                raise _RpcError(SIGN_IN_REQUIRED, "Sign in to use this workspace.")
            params = payload.get("params", {})
            if not isinstance(params, dict):
                raise _RpcError(INVALID_PARAMS, "'params' must be an object.")
            result = self._dispatch(payload["method"], params, principal)
        except _RpcError as exc:
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": exc.code, "message": str(exc)}}
        except Exception:
            # Keep paths and internals out of the reply; the log has the details.
            reference = uuid.uuid4().hex[:12]
            logger.exception("Factory request failed, reference %s", reference)
            message = f"Something went wrong on the server. Give your operator this reference: {reference}."
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": INTERNAL_ERROR, "message": message}}
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def _dispatch(self, method: str, params: dict[str, Any], principal: Principal) -> dict[str, Any]:
        if method == "initialize":
            requested = params.get("protocolVersion")
            return {
                "protocolVersion": requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": (
                    "Build small apps and run saved skills. New apps are private. Saved files go to the "
                    "person's own trial, and nobody else sees them until go_live. Ask the person before you "
                    "use go_live or set_app_access."
                ),
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [tool.definition() for tool in self._tools.values()]}
        if method == "tools/call":
            return self._call(params, principal)
        raise _RpcError(METHOD_NOT_FOUND, f"This server has no method named '{method}'.")

    def _call(self, params: dict[str, Any], principal: Principal) -> dict[str, Any]:
        name = params.get("name")
        tool = self._tools.get(name) if isinstance(name, str) else None
        if tool is None:
            raise _RpcError(INVALID_PARAMS, f"This server has no tool named {name!r}.")
        arguments = params.get("arguments", {})
        try:
            _check(arguments, tool.schema, "The request")
            reply = tool.run(principal, arguments)
        except OverlapError as exc:
            reply = _Reply(
                f"{exc}\n{_overlap_lines(exc.overlaps)}",
                {"overlaps": _overlap_data(exc.overlaps)},
                is_error=True,
            )
        except FactoryError as exc:
            reply = _Reply(str(exc), is_error=True)
        return reply.to_result()

    # Tools

    def _define_tools(self) -> list[_Tool]:
        app = _text("The app's name, such as 'team-lunch'.")
        limits = self.store.limits
        return [
            _Tool("list_apps", "List the apps you can open, and who can open each one.",
                  {}, (), self._list_apps, read_only=True),
            _Tool("list_skills", "List the saved skills you can use. A skill is a workflow to follow, not an app.",
                  {}, (), self._list_skills, read_only=True),
            _Tool("get_skill", "Get a skill's instructions and helper files, so you can follow them.",
                  {"name": _text("The skill's name, from list_skills.")}, ("name",), self._get_skill, read_only=True),
            _Tool(
                "save_app_files",
                "Save app files to your own trial. Nobody else sees them until go_live. A new name creates a "
                "private app that you own. To settle an overlap, use 'take_from' to bring in the other version; "
                "anything in 'files' is then saved on top. "
                f"Limits: {limits.max_files_per_save} files per save, {limits.max_file_bytes} bytes per file.",
                {
                    "app": app,
                    "files": {
                        "type": "array",
                        "description": "The files to save, each with its full content.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "path": _text("A relative path, such as 'pages/home.html'."),
                                "content": _text("The whole file as text."),
                            },
                            "required": ["path", "content"],
                            "additionalProperties": False,
                        },
                    },
                    "take_from": _text(
                        f"Whose version to bring in: a person's ID from trial_status, or '{LIVE}'. "
                        "It replaces your copy of those files."
                    ),
                    "take_paths": _texts("Which files to bring in. Without it, bring in everything relevant."),
                },
                ("app",), self._save_app_files, destructive=True,
            ),
            _Tool(
                "read_app_file", "Read one app file. You get your trial version if you changed it, else the live one.",
                {
                    "app": app,
                    "path": _text("The file's path, from trial_status."),
                    "live_only": {"type": "boolean", "description": "Read the live version even if you changed it."},
                },
                ("app", "path"), self._read_app_file, read_only=True,
            ),
            _Tool(
                "load_app_data",
                "Load data rows for an app you own. Rows are stored apart from the app's files and take effect "
                f"immediately. Limit: {limits.max_rows_per_load} rows per load.",
                {
                    "app": app,
                    "rows": {"type": "array", "items": {"type": "object"}, "description": "Rows of named values."},
                    "replace": {
                        "type": "boolean",
                        "description": "Delete the existing rows first. Without it, the rows are added.",
                    },
                },
                ("app", "rows"), self._load_app_data, destructive=True,
            ),
            _Tool("trial_status", "Show an app's files, your unpublished changes, and any overlap with other people.",
                  {"app": app}, ("app",), self._trial_status, read_only=True),
            _Tool("go_live", "Make your trial the live version for everyone who can open the app. Owners only.",
                  {"app": app}, ("app",), self._go_live, destructive=True),
            _Tool(
                "set_app_access",
                "Change who can open an app you own. 'private' is owners only, 'members' adds named people and "
                "groups, and 'org' adds everyone in the organization.",
                {
                    "app": app,
                    "mode": {"type": "string", "enum": list(ACCESS_MODES), "description": "Who can open the app."},
                    "owners": _texts("The full list of owners. Without it, owners stay the same."),
                    "allowed_users": _texts("The full list of people to allow. Without it, the list stays the same."),
                    "allowed_groups": _texts("The full list of groups to allow. Without it, the list stays the same."),
                    "explicit_public_opt_in": {
                        "type": "boolean",
                        "description": (
                            "Let anyone open the app without signing in. Set it only when an owner asks for "
                            "a public app in so many words. Requires mode 'org'. Without it, the app isn't public."
                        ),
                    },
                },
                ("app", "mode"), self._set_app_access, destructive=True,
            ),
        ]

    def _list_apps(self, principal: Principal, _: dict[str, Any]) -> _Reply:
        apps = self.store.list_apps(principal)
        lines = [
            f"- {app.name}: {'live' if app.is_live else 'not live yet'}"
            f"{', you have trial changes' if app.has_my_trial else ''}. {_who(app.policy)}"
            for app in apps
        ]
        return _Reply(
            "\n".join(["Apps you can open:", *lines]) if apps else "You have no apps yet. Save some files to start one.",
            {"apps": [{
                "name": app.name,
                "is_live": app.is_live,
                "last_live_at": app.last_live_at,
                "last_live_by": app.last_live_by,
                "has_my_trial": app.has_my_trial,
                "is_owner": app.is_owner,
                "access": app.policy.to_dict(),
            } for app in apps]},
        )

    def _list_skills(self, principal: Principal, _: dict[str, Any]) -> _Reply:
        skills = self.skills.list_skills(principal)
        lines = [
            f"- {skill.name}: {f'needs fixing. {skill.problem}' if skill.problem else skill.description}"
            for skill in skills
        ]
        return _Reply(
            "\n".join(["Skills you can use:", *lines]) if skills else "No skills are available to you yet.",
            {"skills": [
                {"name": skill.name, "description": skill.description, "problem": skill.problem} for skill in skills
            ]},
        )

    def _get_skill(self, principal: Principal, arguments: dict[str, Any]) -> _Reply:
        skill = self.skills.get_skill(arguments["name"], principal)
        helpers = tuple(
            f"Helper file {file.path}:\n{file.content}" if file.content is not None
            else f"Helper file {file.path} can't be shown. {file.note}"
            for file in skill.files
        )
        return _Reply(
            f"Here is the skill '{skill.name}', with {len(helpers)} helper file(s).",
            parts=(skill.instructions, *helpers),
        )

    def _save_app_files(self, principal: Principal, arguments: dict[str, Any]) -> _Reply:
        app, entries = arguments["app"], arguments.get("files", [])
        files = {entry["path"]: entry["content"] for entry in entries}
        if len(files) != len(entries):
            raise InvalidInputError("Each file can appear only once in a save.")
        if "take_paths" in arguments and "take_from" not in arguments:
            raise InvalidInputError("Say whose version to bring in with 'take_from'.")
        if not files and "take_from" not in arguments:
            raise InvalidInputError("Include at least one file to save.")
        messages = []
        if "take_from" in arguments:
            taken = self.store.take_from(principal, app, arguments["take_from"], arguments.get("take_paths"))
            messages.append(f"Brought these files from {arguments['take_from']} into your trial: {', '.join(taken)}.")
        if files:
            try:
                self.store.save_files(principal, app, files)
            except FactoryError as exc:
                if messages:
                    raise InvalidInputError(f"{messages[0]} Your own files weren't saved: {exc}") from exc
                raise
            messages.append(f"Saved to your trial: {', '.join(files)}.")
        status = self.store.trial_status(principal, app)
        return self._status_reply(" ".join(messages), status)

    def _read_app_file(self, principal: Principal, arguments: dict[str, Any]) -> _Reply:
        file = self.store.read_file(
            principal, arguments["app"], arguments["path"], live_only=arguments.get("live_only", False),
        )
        version = "your trial version" if file.version == "trial" else "the live version"
        return _Reply(f"This is {version} of {file.path}.", parts=(file.content,))

    def _load_app_data(self, principal: Principal, arguments: dict[str, Any]) -> _Reply:
        app = arguments["app"]
        load = self.store.load_data(principal, app, arguments["rows"], replace=arguments.get("replace", False))
        action = f"Replaced the data for '{app}' with" if load.replaced else f"Added to '{app}':"
        return _Reply(
            f"{action} {load.loaded} row(s). It now has {load.total} row(s), stored apart from its files.",
            {"loaded": load.loaded, "total": load.total, "replaced": load.replaced},
        )

    def _trial_status(self, principal: Principal, arguments: dict[str, Any]) -> _Reply:
        status = self.store.trial_status(principal, arguments["app"])
        return self._status_reply(
            f"Live files: {', '.join(status.live_files) or 'none'}.\n"
            f"Your trial changes: {', '.join(status.trial_files) or 'none'}.",
            status,
        )

    def _status_reply(self, message: str, status: TrialStatus) -> _Reply:
        if status.overlaps:
            message += f"\nSomeone else changed the same files:\n{_overlap_lines(status.overlaps)}"
        elif status.ready:
            message += "\nOnly you can see these changes. They're ready to go live when you are."
        elif status.trial_files:
            message += "\nOnly you can see these changes. An owner can bring them in and make them live."
        return _Reply(message, {
            "app": status.app,
            "trial_files": list(status.trial_files),
            "live_files": list(status.live_files),
            "overlaps": _overlap_data(status.overlaps),
            "ready_to_go_live": status.ready,
        })

    def _go_live(self, principal: Principal, arguments: dict[str, Any]) -> _Reply:
        app = arguments["app"]
        files = self.store.go_live(principal, app)
        policy = self.store.get_policy(principal, app)
        return _Reply(
            f"'{app}' is live with your changes to: {', '.join(files)}. {_who(policy)}",
            {"app": app, "files": list(files), "access": policy.to_dict()},
        )

    def _set_app_access(self, principal: Principal, arguments: dict[str, Any]) -> _Reply:
        changes = dict(arguments)
        app, mode = changes.pop("app"), changes.pop("mode")
        policy = self.store.set_access(principal, app, mode, **changes)
        return _Reply(f"Access to '{app}' is updated. {_who(policy)}", {"app": app, "access": policy.to_dict()})


def handle_mcp_request(
    payload: Any, principal: Principal | None, *, server: FactoryMcpServer | None = None,
) -> dict[str, Any] | None:
    """Answer one JSON-RPC message.

    Pass `server` to choose the workspace. Without it, the workspace comes from
    `FACTORY_ROOT` and `FACTORY_OWNERS`, and a missing setting raises an error.
    """
    return (server or FactoryMcpServer.from_environment()).handle(payload, principal)
