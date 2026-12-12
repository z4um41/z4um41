"""A being's private archive: text items into its store, media files into its folder of the shared archive bucket.

The bucket is reached with the being's archive service account, whose key systemd hands to this process alone
(LoadCredential=archive-sa-key). That account may create and read only under the being's folder, and cannot
overwrite or delete, so every object is created once.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional
from urllib.parse import quote

BUCKET = "zaum-agent-archives"


class StorageError(Exception):
    pass


class Bucket:
    """Create-only uploads and reads under one being's folder."""

    def __init__(self, being: str, key_info: dict) -> None:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_info(
            key_info, scopes=["https://www.googleapis.com/auth/devstorage.read_write"])
        self.session = AuthorizedSession(creds)
        self.prefix = f"{being}/"

    def create(self, name: str, data: bytes, content_type: str, sha256: str) -> None:
        if not name.startswith(self.prefix):
            raise StorageError(f"{name} is outside {self.prefix}")
        r = self.session.post(f"https://storage.googleapis.com/upload/storage/v1/b/{BUCKET}/o",
                              params={"uploadType": "media", "name": name, "ifGenerationMatch": "0"},
                              data=data, headers={"Content-Type": content_type, "x-goog-meta-sha256": sha256},
                              timeout=(30, 600))
        if r.status_code == 412:
            raise StorageError(f"{name} already exists")
        if r.status_code != 200:
            raise StorageError(f"upload of {name}: HTTP {r.status_code}: {r.text}")

    def read(self, name: str) -> bytes:
        r = self.session.get(f"https://storage.googleapis.com/storage/v1/b/{BUCKET}/o/{quote(name, safe='')}",
                             params={"alt": "media"}, timeout=(30, 600))
        if r.status_code != 200:
            raise StorageError(f"read of {name}: HTTP {r.status_code}: {r.text}")
        return r.content


def bucket_from_credentials(being: str) -> Optional[Bucket]:
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    path = Path(directory) / "archive-sa-key" if directory else None
    if path is None or not path.exists():
        return None
    return Bucket(being, json.loads(path.read_text()))


def object_name(being: str, captured_at, local_id: str) -> str:
    return f"{being}/{captured_at:%Y/%m/%d}/{local_id}"
