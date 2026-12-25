"""Private content-addressed SHA-256 commit store with constant-size salted slots and Ed25519 signatures."""
from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def leaf_hash(salt_hex: str, entry: dict[str, Any]) -> str:
    return sha256_hex(f"{salt_hex}:{canonical_json(entry)}")


def build_merkle_tree(leaves: list[str]) -> tuple[str, list[list[dict[str, str]]]]:
    """Build a binary SHA-256 Merkle tree (power-of-two or padded) returning (root, per_leaf_proof_paths)."""
    if not leaves:
        raise ValueError("leaves must be non-empty")
    n = len(leaves)
    # Pad to power of two if needed by duplicating last hash deterministically
    level = list(leaves)
    indices = list(range(n))
    paths: list[list[dict[str, str]]] = [[] for _ in range(n)]
    pos_map = {i: i for i in range(n)}
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        next_level: list[str] = []
        new_pos: dict[int, int] = {}
        for i in range(0, len(level), 2):
            left, right = level[i], level[i + 1]
            parent = sha256_hex(f"node:{left}:{right}")
            parent_idx = len(next_level)
            next_level.append(parent)
            for orig_idx, cur_pos in pos_map.items():
                if cur_pos == i:
                    paths[orig_idx].append({"side": "right", "hash": right})
                    new_pos[orig_idx] = parent_idx
                elif cur_pos == i + 1:
                    paths[orig_idx].append({"side": "left", "hash": left})
                    new_pos[orig_idx] = parent_idx
        level = next_level
        pos_map = new_pos
    return level[0], paths


def verify_merkle_path(leaf: str, tree_path: list[dict[str, str]], expected_root: str) -> bool:
    cur = leaf
    for step in tree_path:
        side, sibling = step["side"], step["hash"]
        if side == "right":
            cur = sha256_hex(f"node:{cur}:{sibling}")
        elif side == "left":
            cur = sha256_hex(f"node:{sibling}:{cur}")
        else:
            return False
    return cur == expected_root


def mmr_append(peaks: list[dict[str, Any]], leaf_root: str) -> list[dict[str, Any]]:
    """Append a commit merkle_root to a Merkle Mountain Range peak list."""
    new_peaks = list(peaks)
    cur_hash = leaf_root
    cur_height = 0
    while new_peaks and new_peaks[-1]["height"] == cur_height:
        prev = new_peaks.pop()
        cur_hash = sha256_hex(f"mmr:{prev['hash']}:{cur_hash}")
        cur_height += 1
    new_peaks.append({"height": cur_height, "hash": cur_hash})
    return new_peaks


def atomic_write(path: Path, data: bytes, *, mode: int = 0o666) -> None:
    """Replace `path` so that a reader or a crash sees the old bytes or the new bytes, never a mixture.

    `mode` is subject to the process umask, as for any newly created file.
    """
    tmp = path.parent / f".{os.urandom(12).hex()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    dir_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


class WitnessStore:
    """The commit chain on disk.

    Every write that reads earlier state first (the key, the chain, the OTS proof map) holds an exclusive
    `flock` on `.lock`, so several processes or threads can share one directory. Readers take no lock:
    files are replaced whole, and HEAD moves only after everything it refers to is on disk.
    """

    def __init__(self, root: Path | str, *, slots_per_tick: int = 16):
        if slots_per_tick < 1 or (slots_per_tick & (slots_per_tick - 1)) != 0:
            raise ValueError("slots_per_tick must be a positive power of two")
        self.root = Path(root)
        self.slots_per_tick = slots_per_tick
        self.objects_dir = self.root / "objects"
        self.keys_dir = self.root / "keys"
        self.records_dir = self.root / "private_records"
        self.head_file = self.root / "HEAD"
        self.ots_file = self.root / "ots_proofs.json"
        self._lock_path = self.root / ".lock"
        self.objects_dir.mkdir(parents=True, exist_ok=True)
        self.keys_dir.mkdir(parents=True, exist_ok=True)
        self.records_dir.mkdir(parents=True, exist_ok=True)
        self._priv_path = self.keys_dir / "witness.key"
        self._pub_path = self.keys_dir / "witness.pub"
        self._private_key = self._load_or_create_key()

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        """Hold the store's write lock. Not reentrant: each call opens its own file description, so a
        second call in the same thread waits forever."""
        fd = os.open(self._lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)  # closing the description releases the lock

    def _load_or_create_key(self) -> Ed25519PrivateKey:
        if not self._priv_path.is_file():
            with self._exclusive():
                # Another process can create the key while this one waits for the lock.
                if not self._priv_path.is_file():
                    self._create_key()
        priv = serialization.load_pem_private_key(self._priv_path.read_bytes(), password=None)
        if not isinstance(priv, Ed25519PrivateKey):
            raise ValueError("witness.key must be Ed25519")
        return priv

    def _create_key(self) -> None:
        priv = Ed25519PrivateKey.generate()
        # The private key goes last: once it exists, its public half does too.
        atomic_write(self._pub_path, priv.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ))
        atomic_write(self._priv_path, priv.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ), mode=0o600)

    @property
    def public_key_pem(self) -> str:
        return self._pub_path.read_text(encoding="ascii")

    def head(self) -> str | None:
        if not self.head_file.is_file():
            return None
        val = self.head_file.read_text(encoding="ascii").strip()
        return val or None

    def read_commit(self, commit_hash: str) -> dict[str, Any]:
        path = self.objects_dir / f"{commit_hash}.json"
        if not path.is_file():
            raise FileNotFoundError(f"Missing commit object {commit_hash}")
        return json.loads(path.read_text(encoding="utf-8"))

    def list_commits(self) -> list[dict[str, Any]]:
        commits = []
        cur = self.head()
        while cur is not None:
            c = self.read_commit(cur)
            commits.append(c)
            cur = c["commit_body"]["prev_commit"]
        commits.reverse()
        return commits

    def _record_path(self, kind: str, record_id: str) -> Path | None:
        name = f"{kind}__{record_id}".replace("/", "_") + ".json"
        # 255 bytes is the file name limit on ext4, XFS and APFS; no longer name can have been committed.
        return None if len(name.encode("utf-8")) > 255 else self.records_dir / name

    def read_private_record(self, kind: str, record_id: str) -> dict[str, Any] | None:
        """Return one record's entry, salt and path, or None if this exact kind and ID was never committed."""
        path = self._record_path(kind, record_id)
        if path is None or not path.is_file():
            return None
        meta = json.loads(path.read_text(encoding="utf-8"))
        # Distinct IDs can share a file name ("a/b" and "a_b"), so check whose record this is.
        if meta["entry"]["kind"] != kind or str(meta["entry"]["id"]) != record_id:
            return None
        return meta

    def list_private_records(
        self,
        *,
        kind: str | None = None,
        artifact_type: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> list[dict[str, str]]:
        """Return the kind, ID and commit of matching records available to disclose, without salts or bodies."""
        listed = []
        for path in self.records_dir.glob("*.json"):
            meta = json.loads(path.read_text(encoding="utf-8"))
            entry = meta["entry"]
            entry_kind = str(entry["kind"])
            if kind and entry_kind != kind:
                continue
            if artifact_type and str(entry.get("artifact_type") or "") != artifact_type:
                continue
            ts = str(entry.get("captured_at") or entry.get("occurred_at") or entry.get("recorded_at") or "")
            if since and (not ts or ts < since):
                continue
            if until and (not ts or ts > until):
                continue
            listed.append({
                "kind": entry_kind,
                "record_id": str(entry["id"]),
                "commit_hash": meta["commit_hash"],
            })
        return sorted(listed, key=lambda r: (r["kind"], r["record_id"]))

    def chained_commit_for(self, kind: str, record_id: str) -> str | None:
        """Return the commit that holds this record if that commit is on the chain under HEAD.

        A crash after the record files are written but before HEAD moves leaves a record that points to an
        unchained commit. Such a record is not committed.
        """
        meta = self.read_private_record(kind, record_id)
        if meta is None:
            return None
        cur = self.head()
        while cur is not None:
            if cur == meta["commit_hash"]:
                return cur
            cur = self.read_commit(cur)["commit_body"]["prev_commit"]
        return None

    def commit_tick(
        self,
        records: list[dict[str, Any]],
        *,
        prev_btc_hash: str | None = None,
        timestamp: datetime | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Commit up to `slots_per_tick` records with salted SHA-256 slots padded with indistinguishable fillers."""
        batch = list(records[:self.slots_per_tick])
        overflow = list(records[self.slots_per_tick:])
        with self._exclusive():
            return self._append_commit(batch, prev_btc_hash, timestamp), overflow

    def _append_commit(
        self, batch: list[dict[str, Any]], prev_btc_hash: str | None, timestamp: datetime | None
    ) -> dict[str, Any]:
        """Extend the chain by one commit. The caller holds the write lock."""
        prev_hash = self.head()
        if prev_hash is not None:
            prev_commit = self.read_commit(prev_hash)["commit_body"]
            seq = prev_commit["seq"] + 1
            prev_peaks = prev_commit["mmr_peaks"]
        else:
            seq = 1
            prev_peaks = []

        salts: list[str] = []
        slots: list[str] = []
        for rec in batch:
            salt = os.urandom(32).hex()
            salts.append(salt)
            slots.append(leaf_hash(salt, rec))
        while len(slots) < self.slots_per_tick:
            filler_salt = os.urandom(32).hex()
            filler_noise = os.urandom(32).hex()
            slots.append(sha256_hex(f"{filler_salt}:filler:{filler_noise}"))

        merkle_root, paths = build_merkle_tree(slots)
        mmr_peaks = mmr_append(prev_peaks, merkle_root)
        ts = (timestamp or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        commit_body = {
            "version": 1,
            "seq": seq,
            "timestamp_utc": ts,
            "prev_commit": prev_hash,
            "prev_btc_hash": prev_btc_hash,
            "merkle_root": merkle_root,
            "mmr_peaks": mmr_peaks,
            "slot_count": self.slots_per_tick,
            "slots": slots,
        }
        canon_body = canonical_json(commit_body)
        commit_hash = sha256_hex(canon_body)
        sig = self._private_key.sign(canon_body.encode("utf-8"))
        envelope = {
            "commit_hash": commit_hash,
            "commit_body": commit_body,
            "signature_b64": base64.b64encode(sig).decode("ascii"),
            "witness_pubkey_pem": self.public_key_pem,
        }
        atomic_write(self.objects_dir / f"{commit_hash}.json", canonical_json(envelope).encode("utf-8"))

        # Save private salts and paths keyed by record kind + id for later selective disclosure
        for idx, rec in enumerate(batch):
            path = self._record_path(rec["kind"], str(rec["id"]))
            if path is None:
                raise ValueError("Record kind and id are too long to store")
            private_meta = {
                "entry": rec,
                "salt": salts[idx],
                "slot_index": idx,
                "tree_path": paths[idx],
                "commit_hash": commit_hash,
            }
            atomic_write(path, canonical_json(private_meta).encode("utf-8"))

        # HEAD moves last. A crash before this line leaves the chain as it was; moving HEAD any earlier
        # could commit entries whose salts were never saved, which nobody could then disclose.
        atomic_write(self.head_file, commit_hash.encode("ascii"))
        return envelope

    def load_ots_proofs(self) -> dict[str, list[dict[str, Any]]]:
        if not self.ots_file.is_file():
            return {}
        return json.loads(self.ots_file.read_text(encoding="utf-8"))

    def save_ots_proofs(self, commit_hash: str, proofs: list[dict[str, Any]]) -> None:
        with self._exclusive():
            all_proofs = self.load_ots_proofs()
            all_proofs[commit_hash] = proofs
            atomic_write(self.ots_file, canonical_json(all_proofs).encode("utf-8"))

    def pending_ots_commits(self) -> dict[str, list[dict[str, Any]]]:
        """Return commits that have at least one non-confirmed OTS proof."""
        pending: dict[str, list[dict[str, Any]]] = {}
        for commit_hash, proofs in self.load_ots_proofs().items():
            if any(p.get("status") != "confirmed" for p in proofs):
                pending[commit_hash] = proofs
        return pending
