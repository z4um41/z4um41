"""HTTPS request helper for Google APIs preserving exact error classes."""
from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener


class Refused(PermissionError):
    """Google refused the credential or scope; owner action required."""


class Expired(LookupError):
    """History/sync cursor expired at Google."""


class Missing(LookupError):
    """Named resource does not exist."""


def request(
    method: str,
    url: str,
    *,
    token: str | None = None,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    form: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    if params:
        url += "?" + urlencode(params, doseq=True)
    headers: dict[str, str] = {}
    data: bytes | None = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"], data = "application/json", json.dumps(body).encode("utf-8")
    if form is not None:
        headers["Content-Type"], data = "application/x-www-form-urlencoded", urlencode(form).encode("utf-8")
    try:
        with build_opener().open(Request(url, method=method, data=data, headers=headers), timeout=timeout) as response:
            text = response.read()
            return json.loads(text) if text else {}
    except HTTPError as error:
        detail = f'{method} {url.split("?")[0]}: HTTP {error.code}: {error.read()[:300].decode("utf-8", "replace")}'
        if error.code in (401, 403) or (error.code == 400 and "invalid_grant" in detail):
            raise Refused(detail) from None
        if error.code == 410:
            raise Expired(detail) from None
        if error.code == 404:
            raise Missing(detail) from None
        raise RuntimeError(detail) from None
