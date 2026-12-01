"""Web Push for reminders: the subscriptions, the once-a-minute scheduler and its routes."""

import base64

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _public_key(vapid: Vapid) -> str:
    """What the browser wants as ``applicationServerKey``."""
    return _b64(
        vapid.public_key.public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
    )


def generate_keys() -> tuple[str, str]:
    """A new VAPID pair as ``(public, private)``, both base64url."""
    vapid = Vapid()
    vapid.generate_keys()
    secret = vapid.private_key.private_numbers().private_value.to_bytes(32, "big")
    return _public_key(vapid), _b64(secret)
