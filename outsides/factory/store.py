"""Private-by-default workspace store for user-built apps.

Layout under one existing root directory:

    apps/<app>/...                live source files
    trials/<user_slug>/<app>/...  one person's unpublished changes
    data/<app>/rows.jsonl         data rows, never inside app source
    access/<app>.json             access policy and the last go-live
    trial_state/<user_slug>/<app>.json  what a trial started from and took in

Policies and trial state sit outside the source folders, so no saved file can
overwrite them. Every operation takes the signed-in person who asks for it.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
from typing import Any

ACCESS_MODES = ("private", "members", "org")
LIVE = "live"  # Names the live version where a person's ID could also appear.

_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_SLUG_MAX = 63
_PATH_PART = re.compile(r"[A-Za-z0-9_@+$()\[\]-][A-Za-z0-9_@+$()\[\] .-]{0,119}")
_PATH_MAX = 400
_ROW_SUFFIXES = frozenset({".csv", ".jsonl", ".ndjson", ".tsv"})


class FactoryError(Exception):
    """A refusal whose message is safe and useful to show to the person."""


class InvalidInputError(FactoryError):
    """The request names or contains something the store does not accept."""


class AccessDeniedError(FactoryError):
    """The person may not do this."""


class NotFoundError(FactoryError):
    """Nothing by that name is available to this person."""


class OverlapError(FactoryError):
    """Going live would overwrite someone else's work."""

    def __init__(self, message: str, overlaps: Sequence[Overlap]) -> None:
        super().__init__(message)
        self.overlaps = tuple(overlaps)


class WorkspaceDamagedError(Exception):
    """The files on disk break the store's own rules; an operator must look."""


@dataclass(frozen=True)
class FactoryLimits:
    """Limits the tools state to their callers.

    Source: defaults chosen for hand-written source files and one tool call's
    payload. Whoever runs the server can pass different values.
    """

    max_file_bytes: int = 1_000_000
    max_files_per_save: int = 200
    max_rows_per_load: int = 10_000


def normalize_user_id(user_id: str) -> str:
    """Trim an ID, and lowercase it only when it is an email address."""
    if not isinstance(user_id, str) or not user_id.strip():
        raise InvalidInputError("A person's ID can't be empty.")
    cleaned = user_id.strip()
    if "@" in cleaned:
        cleaned = cleaned.lower()
    if cleaned == LIVE:
        raise InvalidInputError(f"'{LIVE}' is reserved and can't be a person's ID.")
    return cleaned


@dataclass(frozen=True)
class Principal:
    """A signed-in person, as stated by the host that authenticated them.

    Set `is_org_member` only when the identity provider confirms membership;
    the default keeps guests out of apps shared with the organization.
    """

    user_id: str
    groups: frozenset[str] = frozenset()
    is_org_member: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.groups, str):
            raise InvalidInputError("Groups must be a collection of names, not one string.")
        object.__setattr__(self, "user_id", normalize_user_id(self.user_id))
        object.__setattr__(self, "groups", frozenset(self.groups))


def _names(values: Iterable[str], label: str, *, people: bool) -> tuple[str, ...]:
    if isinstance(values, str) or not isinstance(values, Iterable):
        raise InvalidInputError(f"{label} must be a list of names.")
    cleaned: list[str] = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise InvalidInputError(f"{label} can't contain an empty name.")
        cleaned.append(normalize_user_id(value) if people else value.strip())
    return tuple(dict.fromkeys(cleaned))


@dataclass(frozen=True)
class AccessPolicy:
    """Who can open something. Nothing is public unless an owner opts in.

    - private: owners only.
    - members: owners, `allowed_users` and `allowed_groups`.
    - org: everyone in `members`, plus confirmed members of the organization.

    `explicit_public_opt_in` also admits people who aren't signed in, and is
    accepted only with mode `org`, so no narrower mode can be public.
    """

    mode: str = "private"
    owners: Sequence[str] = field(default_factory=tuple)
    allowed_users: Sequence[str] = field(default_factory=tuple)
    allowed_groups: Sequence[str] = field(default_factory=tuple)
    explicit_public_opt_in: bool = False

    def __post_init__(self) -> None:
        if self.mode not in ACCESS_MODES:
            raise InvalidInputError(f"Access must be one of: {', '.join(ACCESS_MODES)}.")
        object.__setattr__(self, "owners", _names(self.owners, "Owners", people=True))
        object.__setattr__(self, "allowed_users", _names(self.allowed_users, "Allowed people", people=True))
        object.__setattr__(self, "allowed_groups", _names(self.allowed_groups, "Allowed groups", people=False))
        if not self.owners:
            raise InvalidInputError("At least one owner is required.")
        if self.mode == "private" and (self.allowed_users or self.allowed_groups):
            raise InvalidInputError("Private means owners only. Use 'members' to share with named people or groups.")
        if not isinstance(self.explicit_public_opt_in, bool):
            raise InvalidInputError("The public opt-in must be true or false.")
        if self.explicit_public_opt_in and self.mode != "org":
            raise InvalidInputError("Making something public also requires access mode 'org'.")

    def is_owner(self, principal: Principal | None) -> bool:
        return principal is not None and principal.user_id in self.owners

    def allows(self, principal: Principal | None) -> bool:
        if self.explicit_public_opt_in:
            return True
        if principal is None:
            return False
        if self.is_owner(principal):
            return True
        if self.mode == "private":
            return False
        if principal.user_id in self.allowed_users or principal.groups.intersection(self.allowed_groups):
            return True
        return self.mode == "org" and principal.is_org_member

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "owners": list(self.owners),
            "allowed_users": list(self.allowed_users),
            "allowed_groups": list(self.allowed_groups),
            "explicit_public_opt_in": self.explicit_public_opt_in,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> AccessPolicy:
        """Read a stored policy; refuse one with unknown or missing fields."""
        expected = {"mode", "owners", "allowed_users", "allowed_groups", "explicit_public_opt_in"}
        if not isinstance(raw, Mapping) or set(raw) != expected:
            raise InvalidInputError(f"An access policy needs exactly these fields: {', '.join(sorted(expected))}.")
        return cls(**raw)


@dataclass(frozen=True)
class AppSummary:
    name: str
    policy: AccessPolicy
    is_owner: bool
    is_live: bool
    last_live_at: str | None
    last_live_by: str | None
    has_my_trial: bool


@dataclass(frozen=True)
class Overlap:
    """A file that this trial and someone else both changed."""

    path: str
    other: str  # A person's ID, or LIVE when the live file moved on.


@dataclass(frozen=True)
class TrialStatus:
    app: str
    trial_files: tuple[str, ...]
    live_files: tuple[str, ...]
    overlaps: tuple[Overlap, ...]
    is_owner: bool

    @property
    def ready(self) -> bool:
        return bool(self.trial_files) and not self.overlaps and self.is_owner


@dataclass(frozen=True)
class FileRead:
    path: str
    content: str
    version: str  # "trial" or "live"


@dataclass(frozen=True)
class DataLoad:
    loaded: int
    total: int
    replaced: bool


def validate_slug(name: str, kind: str = "app") -> str:
    if not isinstance(name, str) or len(name) > _SLUG_MAX or not _SLUG.fullmatch(name):
        raise InvalidInputError(
            f"That {kind} name won't work. Use lowercase letters, numbers and single hyphens, "
            f"up to {_SLUG_MAX} characters, like 'team-lunch'."
        )
    return name


def validate_file_path(path: str) -> str:
    """Accept only a plain relative path that stays inside its folder."""
    if (
        not isinstance(path, str)
        or len(path) > _PATH_MAX
        or not all(_PATH_PART.fullmatch(part) and not part.endswith((" ", ".")) for part in path.split("/"))
    ):
        raise InvalidInputError(
            f"The file path {path!r} won't work. Use a relative path like 'pages/home.html', "
            "with no '..', leading slash or names that start with a dot."
        )
    return path


def user_slug(user_id: str) -> str:
    """Name a person's folder. The digest keeps similar-looking IDs apart."""
    normalized = normalize_user_id(user_id)
    readable = re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")[:40].strip("-") or "person"
    return f"{readable}-{hashlib.sha256(normalized.encode()).hexdigest()[:16]}"


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _refuse_clashing_paths(paths: Iterable[str]) -> None:
    """Refuse names that collide on a case-insensitive disk, and file/folder pairs."""
    seen: dict[str, tuple[str, str]] = {}
    for path in sorted(paths):
        parts = path.split("/")
        for depth in range(1, len(parts) + 1):
            entry = ("/".join(parts[:depth]), "file" if depth == len(parts) else "folder")
            earlier = seen.setdefault(entry[0].casefold(), entry)
            if earlier != entry:
                raise InvalidInputError(
                    f"The {entry[1]} '{entry[0]}' clashes with the {earlier[1]} '{earlier[0]}'. Rename one of them."
                )


class FactoryStore:
    """File-backed apps, trials, data and access policies under one root."""

    def __init__(self, root: str | Path, *, limits: FactoryLimits = FactoryLimits()) -> None:
        # A missing root is usually an unmounted volume; don't create an empty one.
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise NotADirectoryError(str(self.root))
        self.limits = limits
        for area in ("apps", "trials", "data", "access", "trial_state", "tmp"):
            self._area(area).mkdir(mode=0o700, exist_ok=True)

    # Reading

    def list_apps(self, principal: Principal) -> list[AppSummary]:
        with self._locked():
            summaries = []
            for record_path in sorted(self._area("access").glob("*.json")):
                app = record_path.stem
                policy, live = self._record(app)
                if not policy.allows(principal):
                    continue
                summaries.append(AppSummary(
                    name=app,
                    policy=policy,
                    is_owner=policy.is_owner(principal),
                    is_live=live is not None,
                    last_live_at=live["at"] if live else None,
                    last_live_by=live["by"] if live else None,
                    has_my_trial=bool(self._files(self._trial_dir(principal.user_id, app))),
                ))
            return summaries

    def can_view(self, principal: Principal | None, app: str) -> bool:
        """Answer a web server's question; `None` is someone not signed in."""
        validate_slug(app)
        with self._locked():
            return self._record_path(app).exists() and self._record(app)[0].allows(principal)

    def get_policy(self, principal: Principal, app: str) -> AccessPolicy:
        with self._locked():
            return self._open(principal, app)

    def read_file(self, principal: Principal, app: str, path: str, *, live_only: bool = False) -> FileRead:
        """Read the person's trial version if they changed the file, else live."""
        validate_file_path(path)
        with self._locked():
            self._open(principal, app)
            places = [("live", self._area("apps", app))]
            if not live_only:
                places.insert(0, ("trial", self._trial_dir(principal.user_id, app)))
            for version, area in places:
                target = self._file_in(area, path)
                if target.is_file():
                    try:
                        return FileRead(path, target.read_bytes().decode("utf-8"), version)
                    except UnicodeDecodeError as exc:
                        raise InvalidInputError(f"'{path}' isn't a text file, so it can't be shown here.") from exc
            raise NotFoundError(f"'{app}' has no file named '{path}'.")

    def trial_status(self, principal: Principal, app: str) -> TrialStatus:
        with self._locked():
            return self._status(principal, app, self._open(principal, app))

    def read_data(self, principal: Principal, app: str) -> list[dict[str, Any]]:
        with self._locked():
            self._open(principal, app)
            rows_path = self._file_in(self._area("data", app), "rows.jsonl")
            if not rows_path.exists():
                return []
            with rows_path.open(encoding="utf-8") as rows:
                return [json.loads(line) for line in rows]

    # Changing

    def save_files(self, principal: Principal, app: str, files: Mapping[str, str]) -> TrialStatus:
        """Save files to the person's own trial. The first save of a new name creates a private app."""
        validate_slug(app)
        encoded = self._check_files(files)
        with self._locked():
            if self._record_path(app).exists():
                policy, _ = self._record(app)
                if not policy.allows(principal):
                    raise AccessDeniedError(f"You can't use the name '{app}'. Choose another name.")
                self._write_trial(principal.user_id, app, encoded)
            else:
                # Adopting unowned files would hand them to whoever asks first.
                for area in ("apps", "data"):
                    if self._area(area, app).exists():
                        raise WorkspaceDamagedError(f"{area}/{app} exists without access/{app}.json")
                _refuse_clashing_paths(encoded)
                policy = AccessPolicy(owners=[principal.user_id])
                self._write_record(app, policy, None)
                self._write_trial(principal.user_id, app, encoded)
            return self._status(principal, app, policy)

    def take_from(
        self, principal: Principal, app: str, source: str, paths: Sequence[str] | None = None,
    ) -> tuple[str, ...]:
        """Copy another trial's files, or the live files, into the person's own trial.

        This settles the overlap for the version taken. The person can then save
        their own edits on top. If the other side changes the file again, the
        overlap comes back. Without `paths`, take every file from a person's
        trial, or from `LIVE` the files that moved on since this trial began.
        """
        for path in paths or ():
            validate_file_path(path)
        with self._locked():
            policy = self._open(principal, app)
            mine = principal.user_id
            live_files = self._files(self._area("apps", app))
            if source == LIVE:
                area, available, source_bases = self._area("apps", app), live_files, live_files
                default = [o.path for o in self._overlaps(mine, app) if o.other == LIVE]
            else:
                source = normalize_user_id(source)
                if not policy.is_owner(principal):
                    raise AccessDeniedError(f"Only an owner of '{app}' can take files from someone else's trial.")
                if source == mine:
                    raise InvalidInputError("That's your own trial. Name the other person.")
                area = self._trial_dir(source, app)
                available = self._files(area)
                source_bases = self._trial_state(source, app)["bases"]
                default = sorted(available)
            chosen = list(dict.fromkeys(paths)) if paths is not None else default
            missing = [path for path in chosen if path not in available]
            if missing:
                raise NotFoundError(f"The version from {source} doesn't have: {', '.join(missing)}.")
            if not chosen:
                raise NotFoundError(f"There's nothing to take from {source}.")

            contents = {path: self._file_in(area, path).read_bytes() for path in chosen}
            self._write_trial(mine, app, contents)
            state = self._trial_state(mine, app)
            for path in chosen:
                state["bases"][path] = source_bases.get(path)
                if source != LIVE:
                    state["taken"].setdefault(source, {})[path] = available[path]
            self._write_json(self._trial_state_path(mine, app), state)
            return tuple(chosen)

    def go_live(self, principal: Principal, app: str) -> tuple[str, ...]:
        """Make the person's trial live, unless it overlaps with someone's work."""
        with self._locked():
            policy = self._open(principal, app)
            if not policy.is_owner(principal):
                raise AccessDeniedError(
                    f"Only an owner can make changes to '{app}' live. Ask {' or '.join(policy.owners)}."
                )
            status = self._status(principal, app, policy)
            if not status.trial_files:
                raise NotFoundError(f"You have no trial changes for '{app}' yet.")
            if status.overlaps:
                raise OverlapError(
                    f"'{app}' isn't live yet, because someone else changed the same files.", status.overlaps,
                )
            _refuse_clashing_paths({*status.trial_files, *status.live_files})
            trial, live = self._trial_dir(principal.user_id, app), self._area("apps", app)
            # The trial is removed last, so an interrupted run can be repeated.
            for path in status.trial_files:
                self._write(self._file_in(live, path), self._file_in(trial, path).read_bytes())
            self._write_record(app, policy, {
                "at": datetime.now(timezone.utc).isoformat(), "by": principal.user_id,
            })
            shutil.rmtree(trial)
            self._trial_state_path(principal.user_id, app).unlink(missing_ok=True)
            return status.trial_files

    def load_data(
        self, principal: Principal, app: str, rows: Sequence[Mapping[str, Any]], *, replace: bool = False,
    ) -> DataLoad:
        """Add rows to the app's data, or replace all of it. Owners only."""
        if isinstance(rows, (str, bytes, Mapping)) or not isinstance(rows, Sequence):
            raise InvalidInputError("Rows must be a list.")
        if len(rows) > self.limits.max_rows_per_load:
            raise InvalidInputError(f"Load at most {self.limits.max_rows_per_load} rows at a time.")
        lines = []
        for number, row in enumerate(rows, start=1):
            if not isinstance(row, Mapping):
                raise InvalidInputError(f"Row {number} must be a set of named values.")
            try:
                lines.append(json.dumps(dict(row), allow_nan=False).encode() + b"\n")
            except (TypeError, ValueError) as exc:
                raise InvalidInputError(f"Row {number} has a value that can't be stored: {exc}.") from exc
        with self._locked():
            if not self._open(principal, app).is_owner(principal):
                raise AccessDeniedError(f"Only an owner of '{app}' can load its data.")
            rows_path = self._file_in(self._area("data", app), "rows.jsonl")
            existing = b"" if replace or not rows_path.exists() else rows_path.read_bytes()
            self._write(rows_path, existing + b"".join(lines))
            return DataLoad(loaded=len(lines), total=existing.count(b"\n") + len(lines), replaced=replace)

    def set_access(
        self,
        principal: Principal,
        app: str,
        mode: str,
        *,
        owners: Sequence[str] | None = None,
        allowed_users: Sequence[str] | None = None,
        allowed_groups: Sequence[str] | None = None,
        explicit_public_opt_in: bool = False,
    ) -> AccessPolicy:
        """Change who can open an app. Owners only.

        Omitted lists keep their value, except that `private` clears the
        allowed people and groups. Omitting the public opt-in turns it off.
        """
        with self._locked():
            current = self._open(principal, app)
            if not current.is_owner(principal):
                raise AccessDeniedError(f"Only an owner of '{app}' can change who can open it.")
            kept_users = () if mode == "private" else current.allowed_users
            kept_groups = () if mode == "private" else current.allowed_groups
            policy = AccessPolicy(
                mode=mode,
                owners=current.owners if owners is None else owners,
                allowed_users=kept_users if allowed_users is None else allowed_users,
                allowed_groups=kept_groups if allowed_groups is None else allowed_groups,
                explicit_public_opt_in=explicit_public_opt_in,
            )
            self._write_record(app, policy, self._record(app)[1])
            return policy

    # Internals. Callers hold the lock.

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Serialize operations across threads and processes."""
        with (self.root / "tmp" / "lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def _area(self, *parts: str) -> Path:
        path = self.root.joinpath(*parts)
        if path.resolve() != path:
            raise WorkspaceDamagedError(f"{path} leads outside its folder")
        return path

    def _file_in(self, area: Path, path: str) -> Path:
        target = area.joinpath(*PurePosixPath(path).parts)
        if target.resolve() != target or not target.is_relative_to(area):
            raise WorkspaceDamagedError(f"{target} leads outside its folder")
        return target

    def _files(self, area: Path) -> dict[str, str]:
        """Map each file under a folder to its content digest."""
        found: dict[str, str] = {}
        if not area.exists():
            return found

        def fail(error: OSError) -> None:
            raise error

        for folder, folders, names in os.walk(area, onerror=fail):
            for name in (*folders, *names):
                if Path(folder, name).is_symlink():
                    raise WorkspaceDamagedError(f"{Path(folder, name)} is a link")
            for name in names:
                file = Path(folder, name)
                found[file.relative_to(area).as_posix()] = _digest(file.read_bytes())
        return found

    def _trial_dir(self, user_id: str, app: str) -> Path:
        return self._area("trials", user_slug(user_id), app)

    def _trial_state_path(self, user_id: str, app: str) -> Path:
        return self._area("trial_state", user_slug(user_id), f"{app}.json")

    def _record_path(self, app: str) -> Path:
        return self._area("access", f"{app}.json")

    def _read_json(self, path: Path) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise WorkspaceDamagedError(f"{path} isn't valid JSON") from exc

    def _record(self, app: str) -> tuple[AccessPolicy, dict[str, str] | None]:
        path = self._record_path(app)
        raw = self._read_json(path)
        try:
            return AccessPolicy.from_dict(raw["policy"]), raw["live"]
        except (InvalidInputError, KeyError, TypeError) as exc:
            raise WorkspaceDamagedError(f"{path} isn't a valid access record: {exc}") from exc

    def _write_record(self, app: str, policy: AccessPolicy, live: dict[str, str] | None) -> None:
        self._write_json(self._record_path(app), {"policy": policy.to_dict(), "live": live})

    def _trial_state(self, user_id: str, app: str) -> dict[str, Any]:
        """Read what each trial file started from, and which versions were taken in."""
        path = self._trial_state_path(user_id, app)
        if not path.exists():
            return {"user_id": user_id, "bases": {}, "taken": {}}
        return self._read_json(path)

    def _open(self, principal: Principal, app: str) -> AccessPolicy:
        """Return the policy, or the same answer for a hidden app as for a missing one."""
        validate_slug(app)
        if self._record_path(app).exists():
            policy, _ = self._record(app)
            if policy.allows(principal):
                return policy
        raise NotFoundError(f"No app named '{app}' is available to you.")

    def _status(self, principal: Principal, app: str, policy: AccessPolicy) -> TrialStatus:
        return TrialStatus(
            app=app,
            trial_files=tuple(sorted(self._files(self._trial_dir(principal.user_id, app)))),
            live_files=tuple(sorted(self._files(self._area("apps", app)))),
            overlaps=self._overlaps(principal.user_id, app),
            is_owner=policy.is_owner(principal),
        )

    def _overlaps(self, user_id: str, app: str) -> tuple[Overlap, ...]:
        mine = self._files(self._trial_dir(user_id, app))
        if not mine:
            return ()
        live = self._files(self._area("apps", app))
        state = self._trial_state(user_id, app)
        overlaps = [
            Overlap(path, LIVE)
            for path, digest in mine.items()
            if live.get(path) not in (digest, state["bases"].get(path))
        ]
        for state_path in sorted(self._area("trial_state").glob(f"*/{app}.json")):
            other = self._read_json(state_path)["user_id"]
            if other == user_id:
                continue
            taken = state["taken"].get(other, {})
            for path, digest in self._files(self._trial_dir(other, app)).items():
                if path in mine and digest not in (mine[path], live.get(path), taken.get(path)):
                    overlaps.append(Overlap(path, other))
        return tuple(sorted(overlaps, key=lambda overlap: (overlap.path, overlap.other)))

    def _check_files(self, files: Mapping[str, str]) -> dict[str, bytes]:
        if not isinstance(files, Mapping) or not files:
            raise InvalidInputError("Include at least one file to save.")
        if len(files) > self.limits.max_files_per_save:
            raise InvalidInputError(f"Save at most {self.limits.max_files_per_save} files at a time.")
        encoded: dict[str, bytes] = {}
        for path, content in files.items():
            validate_file_path(path)
            if PurePosixPath(path).suffix.lower() in _ROW_SUFFIXES:
                raise InvalidInputError(f"'{path}' looks like data rows. Load rows as app data, not as an app file.")
            if not isinstance(content, str):
                raise InvalidInputError(f"The content of '{path}' must be text.")
            try:
                encoded[path] = content.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise InvalidInputError(f"'{path}' contains text that can't be stored.") from exc
            if len(encoded[path]) > self.limits.max_file_bytes:
                raise InvalidInputError(f"'{path}' is larger than {self.limits.max_file_bytes} bytes.")
        return encoded

    def _write_trial(self, user_id: str, app: str, contents: Mapping[str, bytes]) -> None:
        trial = self._trial_dir(user_id, app)
        before, live = self._files(trial), self._files(self._area("apps", app))
        _refuse_clashing_paths({*before, *live, *contents})
        state = self._trial_state(user_id, app)
        for path, content in contents.items():
            if path not in before:
                state["bases"][path] = live.get(path)
            self._write(self._file_in(trial, path), content)
        self._write_json(self._trial_state_path(user_id, app), state)

    def _write_json(self, path: Path, value: Any) -> None:
        self._write(path, json.dumps(value, indent=2, sort_keys=True).encode() + b"\n")

    def _write(self, path: Path, content: bytes) -> None:
        """Replace a file in one step, so no reader sees half of it."""
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=self.root / "tmp")
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
