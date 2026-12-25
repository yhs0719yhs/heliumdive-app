"""Sends the voice key to the Android app as an encrypted token, for a phone that is not in the same
network. Otherwise six digits are enough: see shortpairing.py.

The phone makes a key pair for one use and shows its public half as a code. Only that phone can open
the token made for the code, and it throws its private half away after three minutes. So neither the
code nor the token is worth anything to somebody who reads them in a messenger, then or later.

Code:  HD1R. + base64url(time made, 4 bytes | public key, compressed P-256, 33 bytes)
Token: HD1T. + base64url(our public key for this token, uncompressed, 65 | nonce, 12 | AES-256-GCM)
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SECONDS = 180
SKEW = 60  # the clocks of the two may differ a little
CODE, TOKEN = "HD1R.", "HD1T."
INFO = b"HeliumDive voice key 1"


class PairingError(ValueError):
    pass


def read_code(text: str, now: float | None = None) -> tuple[bytes, float]:
    """The phone's public key and how many seconds are left. Finds the code in a longer message."""
    found = re.search(re.escape(CODE) + r"([A-Za-z0-9_-]{50})(?![A-Za-z0-9_-])", text)
    if not found:
        raise PairingError("폰에 나온 6자리 번호를 넣어 주세요. 긴 코드라면 HD1R.로 시작합니다.")
    raw = base64.urlsafe_b64decode(found[1] + "==")
    left = int.from_bytes(raw[:4], "big") + SECONDS - (time.time() if now is None else now)
    if left <= 0:
        raise PairingError("3분이 지난 코드입니다. 폰에서 새 코드를 만들어 주세요.")
    if left > SECONDS + SKEW:
        raise PairingError("폰과 PC의 시계가 다릅니다. 두 기기의 시간을 자동으로 맞춰 주세요.")
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw[4:])
    except ValueError:
        raise PairingError("코드가 손상되었습니다. 다시 복사해 주세요.") from None
    return raw, min(left, SECONDS)


def check_number(raw: bytes) -> str:
    """Shown on both. The same number means that nobody has put another code in between."""
    number = int.from_bytes(hashlib.sha256(b"HeliumDive check" + raw).digest()[:8], "big") % 10**9
    return f"{number:09d}"[:3] + " " + f"{number:09d}"[3:6] + " " + f"{number:09d}"[6:]


def make_token(raw: bytes, service: str, key: str, voice: str) -> str:
    phone = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw[4:])
    ours = ec.generate_private_key(ec.SECP256R1())
    public = ours.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    secret = HKDF(hashes.SHA256(), 32, salt=raw + public, info=INFO).derive(ours.exchange(ec.ECDH(), phone))
    nonce = os.urandom(12)
    message = json.dumps({"service": service, "key": key, "voice": voice}).encode()
    sealed = AESGCM(secret).encrypt(nonce, message, raw + public)
    return TOKEN + base64.urlsafe_b64encode(public + nonce + sealed).decode().rstrip("=")
