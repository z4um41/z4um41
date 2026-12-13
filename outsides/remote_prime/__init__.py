"""Severable remote-prime outside: operate another install's Prime strictly as an outside."""
from .bridge import (
    RemotePrimeBridge,
    RemotePrimeError,
    RemotePrimeRevokedError,
    SignInReceipt,
)

__all__ = [
    "RemotePrimeBridge",
    "RemotePrimeError",
    "RemotePrimeRevokedError",
    "SignInReceipt",
]
