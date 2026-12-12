"""Signing with a device key held by Windows (e.g., in the TPM through the Platform Crypto Provider).

The key cannot be exported; Windows signs for us. Signing happens only when a session key is certified,
so starting PowerShell for each signature costs nothing that matters.
"""
from __future__ import annotations

import base64
import subprocess

PROVIDER = "Microsoft Platform Crypto Provider"

_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$prov = New-Object System.Security.Cryptography.CngProvider('{provider}')
$key = [System.Security.Cryptography.CngKey]::Open('{name}', $prov)
$ec = New-Object System.Security.Cryptography.ECDsaCng($key)
{body}
"""


def _powershell(name: str, body: str, stdin: str = "") -> str:
    script = _SCRIPT.format(provider=PROVIDER, name=name, body=body)
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                       input=stdin, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"device key {name}: PowerShell failed: {r.stderr.strip()}")
    return r.stdout.strip()


def device_signer(name: str):
    """A function that signs bytes with the named device key and returns r||s, as SessionCredential expects."""
    def sign(message: bytes) -> bytes:
        out = _powershell(name, r"""
$msg = [Convert]::FromBase64String([Console]::In.ReadToEnd().Trim())
[Convert]::ToBase64String($ec.SignData($msg, [System.Security.Cryptography.HashAlgorithmName]::SHA256))
""", stdin=base64.b64encode(message).decode())
        signature = base64.b64decode(out)
        if len(signature) != 64:
            raise RuntimeError(f"device key {name} returned a {len(signature)}-byte signature, not 64")
        return signature
    return sign
