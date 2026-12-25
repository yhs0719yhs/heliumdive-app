"""The link to the browser extension: with a fake one, and with the real one in a headless Edge."""
import asyncio
import json
import ssl
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from heliumdive import browser_link
from heliumdive.browser_link import BrowserLink, Page, portion, prove

ORIGIN = "chrome-extension://abcdefghijklmnop"
EDGE = Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
OPENSSL = Path("C:/Program Files/Git/usr/bin/openssl.exe")


@pytest.fixture
async def link(tmp_path):
    link = BrowserLink(tmp_path / "browser")
    await link.start()
    yield link
    await link.close()


async def until(check, seconds=3.0):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "it did not happen in time"
        await asyncio.sleep(0.02)


def written(link):
    return json.loads((link.folder / "link.json").read_text(encoding="utf-8"))


def dial(link, origin=ORIGIN):
    return connect(f"ws://127.0.0.1:{written(link)['port']}", origin=origin)


async def shake(link, socket):
    token = written(link)["token"]
    await socket.send(json.dumps({"hello": "abc"}))
    answer = json.loads(await socket.recv())
    assert answer["proof"] == prove(token, "app:abc") and token not in json.dumps(answer)
    await socket.send(json.dumps({"proof": prove(token, "browser:" + answer["nonce"])}))


async def browser(link, *tabs, silent=()):
    """A fake browser with these tabs in front of its windows. Stopped with the link."""
    before = len(link._browsers)
    socket = await dial(link)
    await shake(link, socket)
    asked = []

    async def answer():
        async for message in socket:
            question = json.loads(message)
            asked.append(question)
            if question["op"] in silent:
                continue
            if question["op"] == "tabs":
                reply = {"tabs": [{"focused": False, "last": False, **tab} for tab in tabs]}
            else:
                reply = {"page": {"kind": "page", "title": "t", "url": "https://a.b/", "text": f"tab {question['tab']}"}}
            await socket.send(json.dumps({"id": question["id"], **reply}))

    await until(lambda: len(link._browsers) > before)
    return SimpleNamespace(socket=socket, asked=asked, task=asyncio.create_task(answer()))


async def test_start_copies_the_extension_and_writes_a_new_link(link):
    names = {path.name for path in link.folder.iterdir()}
    assert names == {"manifest.json", "background.js", "read_page.js", "link.json"}
    first, kept = written(link), (link.folder / "manifest.json").stat().st_mtime_ns
    (link.folder / "background.js").write_text("old", encoding="utf-8")
    await link.close()
    assert written(link) == {}
    await link.start()
    assert written(link)["token"] != first["token"]
    assert (link.folder / "manifest.json").stat().st_mtime_ns == kept
    assert "HeliumDive" in (link.folder / "background.js").read_text(encoding="utf-8")


async def test_closing_leaves_the_link_of_another_app(link):
    (link.folder / "link.json").write_text('{"port": 1, "token": "x"}', encoding="utf-8")
    await link.close()
    assert written(link) == {"port": 1, "token": "x"}


async def test_without_a_folder_there_is_just_no_link(tmp_path):
    (tmp_path / "file").write_text("")
    link = BrowserLink(tmp_path / "file" / "browser")
    await link.start()
    assert not link.connected and await link.read("x - Chrome") is None
    await link.close()


async def test_reads_the_tab_of_the_window(link):
    fake = await browser(link, {"tab": 1, "title": "뉴스"}, {"tab": 2, "title": "메일 (3)"})
    assert link.connected
    page = await link.read("메일 (3) - Chrome", sheet="표")
    assert page == Page("page", "t", "https://a.b/", "tab 2")
    assert fake.asked[-1]["sheet"] == "표" and 0 < fake.asked[-1]["ms"] < 4000
    assert await link.read("다른 것 - Chrome") is None
    await fake.socket.close()
    await until(lambda: not link.connected)
    assert await link.read("메일 (3) - Chrome") is None


@pytest.mark.parametrize("origin", [None, "https://evil.example", "http://127.0.0.1"])
async def test_a_web_page_gets_no_connection(link, origin):
    with pytest.raises(InvalidStatus):
        async with dial(link, origin):
            pass


@pytest.mark.parametrize("second", ['{"proof": "00"}', '{"proof": "é"}', '{"proof": 5}', "[]", "no json", None])
async def test_a_wrong_or_missing_proof_is_closed(link, monkeypatch, second):
    monkeypatch.setattr(browser_link, "PROOF_SECONDS", 0.3)
    async with dial(link) as socket:
        await socket.send('{"hello": "abc"}')
        await socket.recv()
        if second:
            await socket.send(second)
        with pytest.raises(ConnectionClosed):
            async with asyncio.timeout(2):
                await socket.recv()
    assert not link.connected


async def test_a_silent_browser_does_not_hold_up_for_longer_than_asked(link):
    await browser(link, {"tab": 1, "title": "A"}, silent=("read",))
    began = time.monotonic()
    assert await link.read("A - Chrome", timeout=0.3) is None
    assert time.monotonic() - began < 0.6


async def test_the_other_browser_is_read_when_one_hangs(link):
    await browser(link, {"tab": 1, "title": "A"}, silent=("tabs",))
    await browser(link, {"tab": 2, "title": "A"})
    assert (await link.read("A - Chrome", timeout=0.6)).text == "tab 2"


def choose(title, *tabs):
    tabs = [{"tab": at, "title": tab, "focused": False, "last": False} if isinstance(tab, str) else tab
            for at, tab in enumerate(tabs)]
    found = browser_link._choose(title, [(None, tab) for tab in tabs])
    return found and found[1]["title"]


@pytest.mark.parametrize("window, tab", [
    ("뉴스 - Chrome", "뉴스"),
    ("뉴스 - Google Chrome", "뉴스"),
    ("뉴스 - Google Chrome - 회사", "뉴스"),
    ("뉴스 - 개인 - Microsoft\u200b Edge", "뉴스"),
    ("뉴스 외 페이지 3개 - 개인 - Microsoft\u200b Edge", "뉴스"),
    ("a\u00a0 b\u200e - Chrome", "a b "),
    ("How to use Chrome - Chrome - Help - Google Chrome", "How to use Chrome - Chrome - Help"),
    ("A very long title that… - Chrome", "A very long title that goes on and on"),
    ("(2) A long enough title - Chrome", "A long enough title"),
    ("뉴스", "뉴스"),
])
def test_titles_that_fit(window, tab):
    assert choose(window, "other", tab) == tab


@pytest.mark.parametrize("window, tab", [
    ("뉴스 - 메모장", "뉴스"),
    ("뉴스 - Google Chrome (Incognito)", "뉴스"),
    ("뉴스 - [InPrivate] - Microsoft\u200b Edge", "뉴스"),
    ("뉴스레터 - Chrome", "뉴스"),
    ("뉴스 - Chrome", ""),
    ("", ""),
])
def test_titles_that_do_not_fit(window, tab):
    assert choose(window, tab) is None


def test_of_several_the_closest_then_the_last_used():
    assert choose("Report - 2024 - Chrome", "Report", "Report - 2024") == "Report - 2024"
    assert choose("Report - 2024 - Work - Microsoft Edge", "Report", "Report - 2024") == "Report - 2024"
    same = [{"tab": at, "title": "A", "focused": False, "last": at == 1} for at in range(3)]
    assert browser_link._choose("A - Chrome", [(None, tab) for tab in same])[1]["tab"] == 1
    same[2].update(last=True)  # the last one of another browser
    assert choose("A - Chrome", *same) is None
    same[2].update(focused=True)
    assert browser_link._choose("A - Chrome", [(None, tab) for tab in same])[1]["tab"] == 2


def sheet(text, **more):
    url = "https://docs.google.com/spreadsheets/d/ID/edit?usp=sharing#gid=7"
    return Page("sheet", "예산 - Google Sheets", url, text, "1월", ["1월", "2월"], **more)


def test_a_sheet_has_letters_and_real_row_numbers():
    text = '이름,금액,"메모, 긴",\r\n,,,\r\n김,"1,000","첫 줄\n둘째 ""줄""",\r\n,,,\r\n'
    assert portion(sheet(text)).split("\n") == [
        '예산 - Google Sheets | https://docs.google.com/spreadsheets/d/ID/edit#gid=7 | sheet "1월" (other sheets: 2월)',
        "\tA\tB\tC",
        "1\t이름\t금액\t메모, 긴",
        "2\t",
        '3\t김\t1,000\t첫 줄⏎둘째 "줄"',
    ]


def test_a_sheet_in_portions():
    page = sheet("\n".join(f"name {n},{n * 10}" for n in range(1, 901)))
    first = portion(page, limit=1000)
    assert len(first) < 1100
    last = first.splitlines()[-1]
    start = int(last.split("start=")[1])
    assert last == f"Rows {start} to 900 are not shown: read_page with start={start}"
    assert f"{start - 1}\tname {start - 1}\t" in first and f"{start}\tname" not in first
    assert portion(page, start=start).splitlines()[2] == f"{start}\tname {start}\t{start * 10}"
    assert portion(page, start=899).splitlines()[2:] == ["899\tname 899\t8990", "900\tname 900\t9000"]
    assert portion(page, start=901).endswith("There are only 900 rows.")


def test_finding_in_a_sheet():
    page = sheet("Kim,1\nLee,2\nKIM,3\n")
    assert portion(page, find="kim").splitlines()[1:] == ["\tA\tB", "1\tKim\t1", "3\tKIM\t3"]
    assert portion(page, find="박").endswith("No row contains '박'.")
    many = portion(sheet("Kim,1\n" * 900), find="Kim", limit=1000).splitlines()[-1]
    assert many.startswith("More that contain 'Kim' from row ") and many.endswith("and find='Kim'")


def test_wide_sheets_and_long_rows():
    assert portion(sheet("," * 27 + "x")).splitlines()[1].endswith("\tZ\tAA\tAB")
    text = portion(sheet("x" * 50000 + "\nnext"), limit=1000)
    assert len(text) < 1200 and "(row 1 is cut)" in text and "start=2" in text


def test_an_ordinary_page():
    page = Page("page", "제목\n둘", "https://me:pw@a.b:8080/c?token=secret#part", "# One\ntwo\n\nThree two")
    assert portion(page) == "제목 둘 | https://a.b:8080/c\n# One\ntwo\n\nThree two"
    assert portion(page, start=4).splitlines()[1:] == ["Three two"]
    assert portion(page, find="TWO").splitlines()[1:] == ["2\ttwo", "4\tThree two"]
    page.text = "x" * 5000
    first = portion(page, limit=2500)
    assert first.endswith("Lines 2 to 3 are not shown: read_page with start=2")
    assert portion(page, start=3).endswith("\n" + "x" * 1000)


def test_problems_are_told():
    assert portion(sheet("", problem="Sign in.")).splitlines()[1:] == ["Note: Sign in."]
    assert portion(sheet("")).endswith("It is empty.")


# ---------------------------------------------------------------- the real extension

PAGE = """<!doctype html><meta charset=utf-8><title>시험 쪽</title><style>.no{display:none}</style>
<h1>큰 <b>제목</b></h1><p>Hello <a href=/x>link</a>, wor<b>ld</b></p><script>var hidden_script = 1</script>
<div class=no>invisible one</div><div style="visibility:hidden">invisible two<i style="visibility:visible">seen</i></div>
<table><tr><th>이름<th>값<tr><td>a<td><td>3<tr><td><p>b<p>c<td>4</table>
<form autocomplete=off><label for=n>Name</label><input id=n value=Bob>
<label>Key <input type=password value=topsecret1></label>
<input aria-label=Card autocomplete="billing cc-number" value=topsecret2>
<input name=code autocomplete=one-time-code value=topsecret3><input type=hidden value=topsecret4>
<input type=checkbox aria-label=Agree checked>
<select aria-label=Color><option>red<option selected>blue</select><textarea aria-label=Memo>l1
l2</textarea></form>
<pre>  code
    more</pre><div id=host><span slot=s>slotted</span></div>
<iframe srcdoc="<p>in the frame</p>"></iframe><iframe id=other style="width:400px;height:300px"></iframe>
<details><summary>more</summary>closed text</details><div style="margin-top:9000px">far below</div>
<script>document.getElementById("host").attachShadow({mode: "open"}).innerHTML = "<p>shadow <slot name=s></slot></p>";
document.getElementById("other").src = "http://localhost:" + location.port + "/frame"</script>"""

READ = """# 큰 제목
Hello link, world
seen
이름\t값
a\t\t3
b c\t4
Name [Name: Bob] Key [Key: (hidden)] [Card: (hidden)] [code: (hidden)] [Agree: checked] [Color: blue] [Memo: l1 ⏎ l2]
  code
    more
shadow slotted
in the frame
[a frame from another site is here; its text is not included]
more
far below"""

SHEETS = """<!doctype html><meta charset=utf-8><title>예산 - Google Sheets</title><canvas></canvas>
<div class="docs-sheet-tab docs-sheet-active-tab" id=sheet-button-0><span class=docs-sheet-tab-name>1월</span></div>
<div class=docs-sheet-tab id=sheet-button-77><span class=docs-sheet-tab-name>2월</span></div>
<div class=docs-sheet-tab id=x1><span class=docs-sheet-tab-name>3월</span></div>
<div class=docs-sheet-tab id=x2><span class=docs-sheet-tab-name>4월</span></div>
<script>var bootstrapData = {"a": "[0,0,\\"88\\",[{\\"1\\":[[0,0,\\"3월\\"]"}</script>"""


class Fake(BaseHTTPRequestHandler):
    """Local pages, and those of docs.google.com for somebody who is signed in."""

    def do_GET(self):
        base = "/spreadsheets/u/1/d/ID"
        signed_in = "SID=1" in self.headers.get("Cookie", "")
        kind = "text/html; charset=utf-8"
        if self.path in ("/page", "/big"):
            text = PAGE if self.path == "/page" else "<title>big</title>" + "<div><p>row <b>x</b></p></div>" * 20000
        elif self.path.startswith(base + "/edit"):
            text = SHEETS
        elif self.path.startswith("/document/d/DOC/edit"):
            text = "<title>글 - Google Docs</title>menu"
        elif self.path == "/document/d/OUT/edit":
            text = "<title>out</title>"
        elif self.path == "/document/d/DOC/export?format=txt":
            kind, text = "text/plain; charset=utf-8", "\ufeff첫 줄\r\n둘째 줄"
        elif signed_in and self.path.startswith((base + "/export?format=csv&gid=", base + "/gviz/tq?tqx=out:csv")):
            kind, text = "text/csv; charset=utf-8", f'이름,"어디\n서"\r\n{self.path.split("=")[-1]},"1,5"'
        else:
            text = "<title>sign in</title>"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        if self.path.startswith(base + "/edit"):
            self.send_header("Set-Cookie", "SID=1; Path=/; Secure; HttpOnly; SameSite=Lax")
        self.end_headers()
        self.wfile.write(text.encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def web(tmp_path):
    """The ports of a plain server and of one with a certificate."""
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run([OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", key,
                    "-out", cert, "-subj", "/CN=docs.google.com"], check=True, capture_output=True)
    plain, secure = (ThreadingHTTPServer(("127.0.0.1", 0), Fake) for _ in range(2))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    secure.socket = context.wrap_socket(secure.socket, server_side=True, do_handshake_on_connect=False)
    for server in (plain, secure):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    yield plain.server_port, secure.server_port
    for server in (plain, secure):
        server.shutdown()
        server.server_close()


@pytest.fixture
def edge(tmp_path, link, web):
    """Opens an address in front, in an Edge without windows that reaches only the servers of this test."""
    profile = tmp_path / "profile"
    process = subprocess.Popen([
        EDGE, "--headless=new", "--no-first-run", "--disable-background-networking", "--disable-component-update",
        "--disable-sync", f"--load-extension={link.folder}", f"--user-data-dir={profile}", "--remote-debugging-port=0",
        "--ignore-certificate-errors", "--host-resolver-rules="
        f"MAP docs.google.com 127.0.0.1:{web[1]}, MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def show(address):
        port = (profile / "DevToolsActivePort").read_text().split()[0]
        request = urllib.request.Request(f"http://127.0.0.1:{port}/json/new?{quote(address)}", method="PUT")
        urllib.request.urlopen(request, timeout=5).close()

    yield show
    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
    process.wait(10)


async def read_when_there(link, title, sheet="", ready=lambda page: True):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        page = await link.read(title, sheet)
        if page and ready(page):
            return page
        await asyncio.sleep(0.1)
    pytest.fail(f"no page with the title {title}")


@pytest.mark.skipif(not EDGE.exists() or not OPENSSL.exists(), reason="needs Microsoft Edge and openssl")
async def test_the_extension_in_edge(link, web, edge):
    await until(lambda: link.connected, 15)

    edge(f"http://127.0.0.1:{web[0]}/page")
    page = await read_when_there(link, "시험 쪽", ready=lambda page: page.text.count("frame") == 2 and "far" in page.text)
    assert page.text == READ and page.kind == "page" and not page.problem

    edge(f"http://127.0.0.1:{web[0]}/big")
    await read_when_there(link, "big", ready=lambda page: page.text.count("row x") == 20000)
    began = time.monotonic()
    await link.read("big")
    assert time.monotonic() - began < 1.5

    sheets = "https://docs.google.com/spreadsheets/u/1/d/ID"
    edge(sheets + "/edit?gid=5#gid=0")
    title = "예산 - Google Sheets"
    page = await read_when_there(link, title, ready=lambda page: len(page.sheets) == 4)
    assert portion(page).splitlines() == [
        f'{title} | {sheets}/edit#gid=0 | sheet "1월" (other sheets: 2월, 3월, 4월)', "\tA\tB", "1\t이름\t어디⏎서", "2\t0\t1,5"]
    assert "\n2\t77\t" in portion(await link.read(title, sheet="2월"))
    assert "\n2\t88\t" in portion(await link.read(title, sheet="3월"))
    page = await link.read(title, sheet="4월")
    assert "%EC%9B%94" in page.text and "blank cells" in page.problem
    page = await link.read(title, sheet="5월")
    assert not page.text and "no sheet" in page.problem

    edge("https://docs.google.com/document/d/DOC/edit")
    page = await read_when_there(link, "글 - Google Docs")
    assert (page.kind, portion(page).splitlines()[1:]) == ("document", ["첫 줄", "둘째 줄"])
    edge("https://docs.google.com/document/d/OUT/edit")
    page = await read_when_there(link, "out")
    assert not page.text and "sign in" in page.problem

    edge("edge://version")
    title = "out"
    while title in ("out", "", "about:blank") or "version" in title:  # its title is in the language of Windows
        await asyncio.sleep(0.1)
        [there] = link._browsers
        title = (await there.ask(2, op="tabs"))["tabs"][0]["title"]
    page = await link.read(title)
    assert not page.text and "does not let" in page.problem

    await link.close()
    assert not link.connected
    await link.start()
    await until(lambda: link.connected, 10)
    assert (await link.read(title)).problem
