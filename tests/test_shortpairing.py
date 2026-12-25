"""The PC's half of the six digits. Checks.kt tests it against the phone's real half."""
import asyncio
import base64
import json

import pytest

from heliumdive import shortpairing as short
from heliumdive.pairing import PairingError


KNOCK = short._knock


def run(code, port, **more):
    asyncio.run(short.send(code, "gemini", "secret-key", "Kore", port, **more))


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    async def nowhere(found, port):
        await asyncio.sleep(99)

    monkeypatch.setattr(short, "_ask_around", nowhere)
    monkeypatch.setattr(short, "_knock", nowhere)
    monkeypatch.setattr(short, "SEARCH", 1.0)
    monkeypatch.setattr(short, "LEAST", 0.1)
    monkeypatch.setattr(short, "TALK", 2.0)


def test_six_digits_are_read_however_they_are_written():
    for text in ("482913", " 482 913\n", "482-913"):
        assert short.read_digits(text) == "482913"
    for text in ("", "48291", "4829131", "48291a", "４８２９１３", "HD1R.482913"):
        assert short.read_digits(text) is None


def test_the_address_after_the_digits():
    assert short.split_address("482913 192.168.0.12") == ("482913", "192.168.0.12")
    assert short.split_address(" 482 913  192.168.0.12\n") == ("482 913 ", "192.168.0.12")
    for text in ("482913", "482 913", "482913 192.168.0.300", "HD1R.abc"):
        assert short.split_address(text) == (text, None)


def test_addresses_next_to_ours():
    hosts = short._neighbours({"192.168.0.5", "10.1.2.3", "127.0.0.1", "169.254.1.1", "8.8.8.8"})
    assert len(hosts) == len(set(hosts)) == 2 * 253
    assert {host.rpartition(".")[0] for host in hosts} == {"192.168.0", "10.1.2"}
    assert "192.168.0.5" not in hosts and "192.168.0.254" in hosts
    assert short._neighbours({"127.0.0.1"}) == []


def test_a_phone_that_does_not_hear_the_question_is_found_by_knocking(monkeypatch):
    """As on an iPhone: nothing answers the broadcast, only the door is open."""
    monkeypatch.setattr(short, "_knock", KNOCK)
    monkeypatch.setattr(short, "PATIENCE", 0)
    monkeypatch.setattr(short, "_neighbours", lambda _: ["127.0.0.1"])

    async def both():
        visits = []

        async def serve(reader, writer):
            visits.append(await reader.readline())
            writer.write(b'{"error": "code"}\n')
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        try:
            await short.send("123456", "gemini", "secret-key", "Kore", server.sockets[0].getsockname()[1], cable=False)
        finally:
            server.close()
            assert any(b'"a"' in visit for visit in visits)

    with pytest.raises(PairingError, match="맞지 않습니다"):
        asyncio.run(both())


def test_no_phone():
    with pytest.raises(PairingError, match="같은 와이파이"):
        run("123456", 1, cable=False)


def false_phone(talk):
    """Runs `send` against a phone that does what `talk(reader, writer)` does. Returns what it heard."""
    heard = []

    async def both():
        async def serve(reader, writer):
            try:
                await talk(lambda: _hear(reader, heard), lambda **f: writer.write(json.dumps(f).encode() + b"\n"))
                heard.append(await reader.read())
            finally:
                writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        try:
            await short.send("123456", "gemini", "secret-key", "Kore", server.sockets[0].getsockname()[1])
        finally:
            server.close()

    async def _hear(reader, heard):
        line = await reader.readline()
        heard.append(line)
        return json.loads(line)

    with pytest.raises(PairingError) as problem:
        asyncio.run(both())
    return heard, str(problem.value)


def b64(data):
    return base64.b64encode(data).decode()


def test_a_phone_that_does_not_know_the_digits_gets_no_key():
    async def talk(hear, tell):
        a = base64.b64decode((await hear())["a"])
        b = pow(short.generator("654321"), 12345, short.P).to_bytes(256, "big")
        tell(b=b64(b))
        await hear()
        tell(proof=b64(short.keys(pow(int.from_bytes(a, "big"), 12345, short.P), a, b)[1]))

    heard, problem = false_phone(talk)
    assert "맞지 않습니다" in problem
    assert len(heard) == 3 and heard[2] == b""  # its two messages, then nothing


def test_a_phone_that_takes_the_key_and_is_silent_is_not_called_missing():
    async def talk(hear, tell):
        a = base64.b64decode((await hear())["a"])
        b = pow(short.generator("123456"), 12345, short.P).to_bytes(256, "big")
        tell(b=b64(b))
        await hear()
        tell(proof=b64(short.keys(pow(int.from_bytes(a, "big"), 12345, short.P), a, b)[1]))
        assert "key" in await hear()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(short, "TALK", 0.5)
        assert "키를 보냈지만" in false_phone(talk)[1]


def test_public_keys_that_give_the_secret_away_are_refused():
    for number in (0, 1, short.P - 1, short.P, short.P + 1):
        async def talk(hear, tell):
            await hear()
            tell(b=b64(number.to_bytes(256, "big")))

        heard, problem = false_phone(talk)
        assert "찾지 못했습니다" in problem and heard[1:] == [b""]


def test_nonsense_from_something_else_is_no_phone():
    for answer in ({"b": 5}, {"b": "x"}, {}, {"error": "busy"}):
        async def talk(hear, tell):
            await hear()
            tell(**answer)

        assert "찾지 못했습니다" in false_phone(talk)[1]
