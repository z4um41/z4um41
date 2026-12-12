"""The setup contract binding the installation's owner to an authenticated Matrix account (#97).

Setup writes the binding file on the host; nothing at runtime writes it. It names the owner's Matrix account,
which must be the installation's center (installation.json center.matrix_id), the homeserver, the private control
room owner commands are read from, and each owned side's self file (where its dialogue stop record lives). A
missing, malformed or inconsistent binding means no owner command is accepted: there is no default owner.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

FIELDS = {"installation", "owner_matrix_id", "homeserver", "control_room_id", "self_files", "bound_at", "bound_by"}
OPTIONAL = {"being_stores", "memory_store"}  # owner-only read connection to the shared memory DB


@dataclass(frozen=True)
class Binding:
    installation: str
    owner_matrix_id: str
    homeserver: str
    control_room_id: str
    self_files: dict
    bound_at: str
    bound_by: str
    being_stores: dict = None
    memory_store: str = None

    def being_store(self, being: str) -> str:
        """The DSN for `being`'s store, or PermissionError when this binding names none."""
        dsn = (self.being_stores or {}).get(being)
        if dsn is None:
            raise PermissionError(f"the owner binding names no store for {being}; work and grant verbs can't reach it")
        return dsn

    def memory_store_dsn(self) -> str:
        """The installation's read-only memory-owner DSN, or PermissionError when it is not configured."""
        if self.memory_store is None:
            raise PermissionError("the owner binding names no read-only memory store")
        return self.memory_store

    def self_file(self, being: str, side: str) -> Path:
        key = f"{being}/{side}"
        if key not in self.self_files:
            raise PermissionError(f"{key} is not an owned side in the owner binding")
        return Path(self.self_files[key])


def load(path, installation: dict) -> Binding:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not FIELDS <= set(data) or set(data) - FIELDS - OPTIONAL:
        raise ValueError(f"owner binding must have exactly {sorted(FIELDS)}, plus optionally {sorted(OPTIONAL)}")
    if "being_stores" in data:
        stores = data["being_stores"]
        if (not isinstance(stores, dict) or not stores
                or any(not isinstance(b, str) or not isinstance(d, str) or not d.startswith("postgresql")
                       for b, d in stores.items())):
            raise ValueError("being_stores maps a being to a postgresql DSN for its store")
        if isinstance(data.get("self_files"), dict) and set(stores) - {k.split("/")[0] for k in data["self_files"]}:
            raise ValueError("being_stores names a being with no owned side in self_files")
    if "memory_store" in data and (not isinstance(data["memory_store"], str)
                                    or not data["memory_store"].startswith("postgresql://")):
        raise ValueError("memory_store is a PostgreSQL DSN for the read-only owner role")
    if any(not isinstance(data[k], str) or not data[k].strip() for k in FIELDS - {"self_files"}):
        raise ValueError("owner binding fields other than self_files are nonempty strings")
    center = (installation.get("center") or {}).get("matrix_id")
    if data["owner_matrix_id"] != center or not center.startswith("@"):
        raise ValueError("the bound owner is not the installation's center (installation.json center.matrix_id)")
    if data["installation"] != installation.get("name"):
        raise ValueError("the owner binding names another installation")
    if not data["control_room_id"].startswith("!"):
        raise ValueError("control_room_id must be a Matrix room id")
    files = data["self_files"]
    if (not isinstance(files, dict) or not files
            or any(not isinstance(k, str) or k.count("/") != 1 or k.split("/")[1] not in ("inside", "outside")
                   or not isinstance(v, str) or not Path(v).is_absolute() for k, v in files.items())):
        raise ValueError("self_files maps '<being>/<inside|outside>' to absolute self file paths")
    return Binding(**data)
