"""Sends the voice key to the phone with nothing but the six digits that the phone shows.

Six digits cannot hold a key and would be guessed at once if they were a password for one. So the two
find each other in the same network and use the digits for a password-authenticated key exchange
(SPEKE: Diffie-Hellman whose generator comes from the digits). Somebody who listens learns nothing to
try the digits on later, and somebody who takes part gets one guess per connection, of which the phone
allows five. The other half is ShortPairing.kt. One JSON object per line:

    PC -> phone  {"v": 1, "a": A}          A = g^a, g = H(digits)^2
    phone -> PC  {"b": B, "id": text}      B = g^b; the id is new for every six digits
    PC -> phone  {"proof": HMAC}           the phone counts a wrong one
    phone -> PC  {"proof": HMAC}           or {"error": "code"}
    PC -> phone  {"key": nonce | AES-GCM}  only after the phone has proved that it knows the digits
    phone -> PC  {"ok": true}              saved
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .pairing import PairingError

PORT = 47821  # UDP to be found, TCP to talk
SIZE = 256
# RFC 3526, group 14: a safe prime, so the squares have no small subgroup.
P = int("""
FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DD
EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED
EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F
83655D23DCA3AD961C62F356208552BB9ED529077096966D670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B
E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF6955817183995497CEA956AE515D2261898FA0510
15728E5A8AACAA68FFFFFFFFFFFFFFFF
""".replace("\n", ""), 16)
ASK, ANSWER = b"HeliumDive phone?", b"HeliumDive phone 1"
SEARCH, LEAST, TALK, MOST = 6.0, 1.5, 5.0, 4  # seconds to look (at least), seconds per answer, phones
PATIENCE, KNOCK, KNOCKS = 1.0, 1.0, 100  # seconds before asking each address, seconds for each, at once

NOT_FOUND = (
    "폰을 찾지 못했습니다. PC와 폰이 같은 와이파이에 있는지, 폰에 번호가 떠 있는지 봐 주세요. "
    "그래도 안 되면 폰에서 '긴 코드로 하기'를 쓰세요."
)
WRONG = "번호가 맞지 않습니다. 폰에 떠 있는 번호를 다시 봐 주세요."


class _Wrong(Exception):
    pass


def read_digits(text: str) -> str | None:
    """The six digits, also when written as 123 456. None for anything else."""
    text = re.sub(r"[\s-]", "", text)
    return text if re.fullmatch(r"[0-9]{6}", text) else None


def split_address(text: str) -> tuple[str, str | None]:
    """Takes off the phone's address that may follow the digits, as in `123 456 192.168.0.12`."""
    digits, _, address = text.strip().rpartition(" ")
    try:
        return digits, str(ipaddress.IPv4Address(address))
    except ValueError:
        return text, None


def generator(code: str) -> int:
    wide = b"".join(hashlib.sha256(b"HeliumDive digits 1|" + code.encode() + bytes([i])).digest() for i in range(9))
    return pow(int.from_bytes(wide, "big") % P, 2, P)


def keys(shared: int, a: bytes, b: bytes) -> tuple[bytes, bytes, bytes]:
    """The PC's proof, the phone's proof and the key for the message."""
    made = HKDF(hashes.SHA256(), 96, salt=hashlib.sha256(a + b).digest(), info=b"HeliumDive digits 1").derive(
        shared.to_bytes(SIZE, "big")
    )
    return (
        hmac.digest(made[:32], b"PC" + a + b, "sha256"),
        hmac.digest(made[32:64], b"phone" + a + b, "sha256"),
        made[64:],
    )


def public(data: bytes) -> int:
    number = int.from_bytes(data, "big")
    if len(data) != SIZE or not 1 < number < P - 1:
        raise ValueError("not a public key")
    return number


async def _deliver(host: str, port: int, code: str, message: bytes, asked: set[str]) -> None:
    async with asyncio.timeout(TALK):
        reader, writer = await asyncio.open_connection(host, port, limit=8192)
    try:
        def tell(**fields: object) -> None:
            ready = {k: base64.b64encode(v).decode() if isinstance(v, bytes) else v for k, v in fields.items()}
            writer.write(json.dumps(ready).encode() + b"\n")

        async def hear(name: str) -> tuple[bytes, dict]:
            async with asyncio.timeout(TALK):
                answer = json.loads(await reader.readline())
            if answer.get("error") == "code":
                raise _Wrong
            return base64.b64decode(answer[name], validate=True), answer

        secret = secrets.randbits(256) | 1 << 255
        a = pow(generator(code), secret, P).to_bytes(SIZE, "big")
        tell(v=1, a=a)
        b, answer = await hear("b")
        # The same phone by another way, such as USB and Wi-Fi: a wrong proof would count twice there.
        if isinstance(phone := answer.get("id"), str):
            if phone in asked:
                raise OSError("asked already")
            asked.add(phone)
        ours, theirs, lock = keys(pow(public(b), secret, P), a, b)
        tell(proof=ours)
        if not hmac.compare_digest((await hear("proof"))[0], theirs):
            raise _Wrong
        nonce = os.urandom(12)
        tell(key=nonce + AESGCM(lock).encrypt(nonce, message, a + b))
        try:
            async with asyncio.timeout(TALK):
                saved = json.loads(await reader.readline())["ok"] is True
        except (OSError, ValueError, KeyError, TypeError):
            saved = False
        if not saved:
            raise PairingError("키를 보냈지만 폰의 답을 받지 못했습니다. 폰에 '완료'가 떴는지 봐 주세요.")
    finally:
        writer.close()


class _Search(asyncio.DatagramProtocol):
    def __init__(self, found: asyncio.Queue[str]) -> None:
        self._found = found

    def datagram_received(self, data: bytes, address) -> None:
        if data == ANSWER:
            self._found.put_nowait(address[0])


def _own_addresses() -> set[str]:
    try:
        return {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        return {"0.0.0.0"}


async def _ask_around(found: asyncio.Queue[str], port: int) -> None:
    """Asks in every network of this PC. The phones answer, so no firewall has to be opened here."""
    loop = asyncio.get_running_loop()
    ways = []
    try:
        for address in _own_addresses():
            try:
                way, _ = await loop.create_datagram_endpoint(
                    lambda: _Search(found), local_addr=(address, 0), allow_broadcast=True
                )
                ways.append(way)
            except OSError:
                continue
        while True:
            for way in ways:
                way.sendto(ASK, ("255.255.255.255", port))
            await asyncio.sleep(0.7)
    finally:
        for way in ways:
            way.close()


def _neighbours(addresses: set[str]) -> list[str]:
    """Every address next to one of ours, the networks taking turns."""
    ours = [ipaddress.IPv4Address(text) for text in sorted(addresses)]
    networks = {ipaddress.IPv4Network((own, 24), strict=False) for own in ours
                if own.is_private and not own.is_loopback and not own.is_link_local}
    turns = zip(*(network.hosts() for network in sorted(networks)))
    return [str(host) for turn in turns for host in turn if host not in ours]


async def _knock(found: asyncio.Queue[str], port: int) -> None:
    """Tries each address around. An iPhone app may not receive what is sent to all at once."""
    await asyncio.sleep(PATIENCE)  # usually the phone has answered by now
    free = asyncio.Semaphore(KNOCKS)

    async def at(host: str) -> None:
        async with free:
            try:
                async with asyncio.timeout(KNOCK):
                    _, writer = await asyncio.open_connection(host, port)
            except OSError:  # also the timeout
                return
            writer.close()
            found.put_nowait(host)

    while True:
        async with asyncio.TaskGroup() as group:
            for host in _neighbours(_own_addresses()):
                group.create_task(at(host))
        await asyncio.sleep(0.5)


async def send(
    code: str, service: str, key: str, voice: str, port: int = PORT, cable: bool = True, address: str | None = None
) -> None:
    """Finds the phone that shows `code` and gives it the key. Raises PairingError with the reason.

    `cable` also looks at this PC itself, where `adb forward` puts a phone on USB or a virtual one.
    `address` is where the phone says it is.
    """
    message = json.dumps({"service": service, "key": key, "voice": voice}).encode()
    found: asyncio.Queue[str] = asyncio.Queue()
    if address:
        found.put_nowait(address)
    if cable:
        found.put_nowait("127.0.0.1")
    asking = asyncio.create_task(_ask_around(found, port))
    knocking = asyncio.create_task(_knock(found, port))
    waiting: asyncio.Task | None = None
    talks: set[asyncio.Task] = set()
    tried: set[str] = set()
    asked: set[str] = set()
    wrong = False
    loop = asyncio.get_running_loop()
    end = loop.time() + SEARCH
    try:
        while True:
            waiting = waiting or asyncio.create_task(found.get())
            # One phone said no, but another one may be the right one: look around for a moment.
            left = end - (SEARCH - LEAST if wrong else 0) - loop.time()
            if not talks and left <= 0:
                raise PairingError(WRONG if wrong else NOT_FOUND)
            done, _ = await asyncio.wait(
                talks | {waiting}, timeout=left if left > 0 else None, return_when=asyncio.FIRST_COMPLETED
            )
            if waiting in done:
                host, waiting = waiting.result(), None
                if host not in tried and len(tried) <= MOST and loop.time() < end:
                    tried.add(host)
                    talks.add(asyncio.create_task(_deliver(host, port, code, message, asked)))
            for talk in done & talks:
                talks.discard(talk)
                try:
                    talk.result()
                    return
                except _Wrong:
                    wrong = True
                except PairingError:
                    raise  # the key has left, so this was the right phone
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    pass  # no phone there, or something that does not speak this
    finally:
        rest = [task for task in (asking, knocking, waiting, *talks) if task]
        for task in rest:
            task.cancel()
        await asyncio.gather(*rest, return_exceptions=True)
