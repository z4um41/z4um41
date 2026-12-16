"""Skills server: workflows an assistant can run without a deployed app.

A skill is a folder, `<root>/skills/<name>/`, that holds `SKILL.md` and any
helper files. An optional `access.json` in the folder holds an `AccessPolicy`.
Without one, only the workspace owners can see the skill. Names that start with
a dot are ignored.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re

from .store import (
    AccessPolicy,
    FactoryLimits,
    InvalidInputError,
    NotFoundError,
    Principal,
    WorkspaceDamagedError,
    validate_slug,
)

INSTRUCTIONS_FILE = "SKILL.md"
ACCESS_FILE = "access.json"

_FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_BLOCK_MARKERS = frozenset({"", ">", ">-", "|", "|-"})


@dataclass(frozen=True)
class SkillSummary:
    name: str
    description: str
    problem: str | None = None  # Why the skill can't be used, if it can't.


@dataclass(frozen=True)
class SkillFile:
    path: str
    content: str | None
    note: str | None = None  # Why the content is missing, if it is.


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    instructions: str
    files: tuple[SkillFile, ...]


def describe(instructions: str) -> str:
    """Return the front matter's description, else the first line of prose."""
    front = _FRONT_MATTER.match(instructions)
    if front:
        lines = front.group(1).splitlines()
        for index, line in enumerate(lines):
            key, colon, value = line.partition(":")
            if not colon or key != "description":
                continue
            value = value.strip()
            parts = [] if value in _BLOCK_MARKERS else [value]
            for following in lines[index + 1:]:
                if following.strip() and not following[0].isspace():
                    break
                parts.append(following.strip())
            text = " ".join(part for part in parts if part)
            if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'":
                text = text[1:-1]
            if text:
                return text
    body = instructions[front.end():] if front else instructions
    for line in body.splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            return line.strip()
    raise InvalidInputError(f"{INSTRUCTIONS_FILE} has no description.")


class SkillsServer:
    """Reads skills from disk on every call, so edits show up immediately."""

    def __init__(
        self, root: str | Path, *, owners: Sequence[str], limits: FactoryLimits = FactoryLimits(),
    ) -> None:
        self.root = Path(root).resolve(strict=True) / "skills"
        self.root.mkdir(mode=0o700, exist_ok=True)
        if self.root.resolve() != self.root:
            raise WorkspaceDamagedError(f"{self.root} leads outside the workspace")
        self._default_policy = AccessPolicy(owners=owners)
        self.limits = limits

    def list_skills(self, principal: Principal) -> list[SkillSummary]:
        """List the skills this person can use, including any that are broken."""
        summaries = []
        for folder in sorted(self.root.iterdir()):
            if folder.name.startswith(".") or not folder.is_dir():
                continue
            if not self._policy(folder).allows(principal):
                continue
            try:
                validate_slug(folder.name, "skill")
                summaries.append(SkillSummary(folder.name, describe(self._instructions(folder))))
            except InvalidInputError as exc:
                summaries.append(SkillSummary(folder.name, "", problem=str(exc)))
        return summaries

    def get_skill(self, name: str, principal: Principal) -> Skill:
        """Return a skill's instructions and helper files."""
        validate_slug(name, "skill")
        folder = self.root / name
        # A hidden skill gets the same answer as a missing one.
        if not folder.is_dir() or not self._policy(folder).allows(principal):
            raise NotFoundError(f"No skill named '{name}' is available to you.")
        instructions = self._instructions(folder)
        return Skill(name, describe(instructions), instructions, tuple(self._helpers(folder)))

    def _policy(self, folder: Path) -> AccessPolicy:
        if folder.is_symlink():
            raise WorkspaceDamagedError(f"{folder} is a link")
        path = folder / ACCESS_FILE
        if path.is_symlink():
            raise WorkspaceDamagedError(f"{path} is a link")
        if not path.exists():
            return self._default_policy
        try:
            return AccessPolicy.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (ValueError, InvalidInputError) as exc:
            raise WorkspaceDamagedError(f"{path} isn't a valid access policy: {exc}") from exc

    def _instructions(self, folder: Path) -> str:
        path = folder / INSTRUCTIONS_FILE
        if path.is_symlink():
            raise WorkspaceDamagedError(f"{path} is a link")
        if not path.is_file():
            raise InvalidInputError(f"The skill '{folder.name}' has no {INSTRUCTIONS_FILE}.")
        text = self._text(path)
        if text.content is None:
            raise InvalidInputError(f"The {INSTRUCTIONS_FILE} of '{folder.name}' can't be used: {text.note}")
        return text.content

    def _helpers(self, folder: Path) -> list[SkillFile]:
        def fail(error: OSError) -> None:
            raise error

        helpers = []
        for current, folders, names in os.walk(folder, onerror=fail):
            folders[:] = sorted(name for name in folders if not name.startswith("."))
            for name in folders:
                if Path(current, name).is_symlink():
                    raise WorkspaceDamagedError(f"{Path(current, name)} is a link")
            for name in sorted(names):
                path = Path(current, name)
                if name.startswith(".") or path in (folder / INSTRUCTIONS_FILE, folder / ACCESS_FILE):
                    continue
                if path.is_symlink():
                    raise WorkspaceDamagedError(f"{path} is a link")
                helpers.append(self._text(path, path.relative_to(folder).as_posix()))
        return helpers

    def _text(self, path: Path, shown_as: str = INSTRUCTIONS_FILE) -> SkillFile:
        if path.stat().st_size > self.limits.max_file_bytes:
            return SkillFile(shown_as, None, f"The file is larger than {self.limits.max_file_bytes} bytes.")
        try:
            return SkillFile(shown_as, path.read_bytes().decode("utf-8"))
        except UnicodeDecodeError:
            return SkillFile(shown_as, None, "The file isn't text.")
