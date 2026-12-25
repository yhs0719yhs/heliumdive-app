"""The PC's half of sending the voice key to the phone, against a phone written here in Python."""
import base64
import json
import time

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from heliumdive import pairing


class Phone:
    def __init__(self, made=None):
        self.private = ec.generate_private_key(ec.SECP256R1())
        point = self.private.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint
        )
        self.raw = int(time.time() if made is None else made).to_bytes(4, "big") + point
        self.code = pairing.CODE + base64.urlsafe_b64encode(self.raw).decode().rstrip("=")

    def open(self, token):
        data = base64.urlsafe_b64decode(token.removeprefix(pairing.TOKEN) + "==")
        public, nonce, sealed = data[:65], data[65:77], data[77:]
        shared = self.private.exchange(
            ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public)
        )
        secret = HKDF(hashes.SHA256(), 32, salt=self.raw + public, info=pairing.INFO).derive(shared)
        return json.loads(AESGCM(secret).decrypt(nonce, sealed, self.raw + public))


def test_only_the_phone_that_asked_can_open_the_token():
    phone, other = Phone(), Phone()
    raw, left = pairing.read_code(f"[나] 코드예요\n{phone.code}\n")
    token = pairing.make_token(raw, "gemini", "test-key-123", "Puck")
    assert raw == phone.raw and 170 < left <= 180
    assert phone.open(token) == {"service": "gemini", "key": "test-key-123", "voice": "Puck"}
    assert "test-key-123" not in token and token != pairing.make_token(raw, "gemini", "test-key-123", "Puck")
    with pytest.raises(InvalidTag):
        other.open(token)


def test_old_damaged_and_foreign_codes_are_refused():
    now = time.time()
    for code, told in (
        (Phone(now - 181).code, "3분"), (Phone(now + 300).code, "시계"), ("안녕", "HD1R"),
        (Phone().code[:-3], "HD1R"), (pairing.CODE + "A" * 50, "3분"),
    ):
        with pytest.raises(pairing.PairingError, match=told):
            pairing.read_code(code)
    raw = int(now).to_bytes(4, "big") + b"\x05" + b"\x01" * 32
    with pytest.raises(pairing.PairingError, match="손상"):
        pairing.read_code(pairing.CODE + base64.urlsafe_b64encode(raw).decode().rstrip("="))


def test_another_code_shows_another_number():
    one, two = Phone(), Phone()
    assert pairing.check_number(one.raw) == pairing.check_number(one.raw) != pairing.check_number(two.raw)
    assert len(pairing.check_number(one.raw)) == 11


def test_the_window_copies_the_token_and_takes_it_back(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    script = f"""
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, {str(Path(__file__).parent.parent)!r})
from PySide6.QtWidgets import QApplication
from heliumdive import overlay
app = QApplication([])
def make(code):
    if code != "good": raise ValueError("bad code")
    return "TOKEN", "123 456 789", 2.5
asked = []
def send(text):
    if text.isdigit(): asked.append(text)
    return text.isdigit()
window = overlay.Pairing(send, make)
window.show()
board = app.clipboard()
window.code.setText("x"); window.go.click()
assert window.told.text() == "bad code" and board.text() != "TOKEN"
window.code.setText("good"); window.go.click()
assert board.text() == "TOKEN" and "123 456 789" in window.told.text()
window._tick(); assert board.text() == "TOKEN"
window._tick(); assert board.text() != "TOKEN" and "3분" in window.told.text()
window.code.setText("482913"); window.go.click(); window._create()
assert asked == ["482913"] and not window.go.isEnabled() and "보내는 중" in window.told.text()
window.sent("wrong digits")
assert window.go.isEnabled() and window.told.text() == "wrong digits" and window.code.text() == "482913"
window.go.click(); window.sent("")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
for text, told in (("123456", "보내는 중"), ("x", "bad code"), ("good", "123 456 789")):
    before = len(asked)
    window.code.setText(text); QTest.keyClick(window.code, Qt.Key.Key_Return)
    assert window.isVisible() and told in window.told.text(), (text, window.told.text())
    assert len(asked) == before + text.isdigit()
    if text.isdigit(): window.sent("")
assert board.text() == "TOKEN"
window.code.setText("1"); window.go.click(); window.sent("")
assert len(asked) == 4 and "보냈습니다" in window.told.text() and window.code.text() == ""
"""
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", script], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
