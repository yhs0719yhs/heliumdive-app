// Answers the HeliumDive app on this PC: which tabs are in front, and what one of them contains.
// It only reads. Nothing is sent before the app has proved that it knows the token in link.json.
"use strict";

const RETRY_MS = 3000;
const PROOF_MS = 3000;
const ALIVE_MS = 20000; // a message at least every 30 s keeps this worker from being stopped
const MOST_CHARACTERS = 8000000; // stays below the 32 MiB that the app takes, whatever the script

let socket = null;
let trying = false;
let retry = 0;

function hex(bytes) {
  return Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function proof(token, text) {
  const encoder = new TextEncoder();
  const how = { name: "HMAC", hash: "SHA-256" };
  const key = await crypto.subtle.importKey("raw", encoder.encode(token), how, false, ["sign"]);
  return hex(await crypto.subtle.sign("HMAC", key, encoder.encode(text)));
}

async function connect() {
  if (socket || trying) return;
  trying = true;
  try {
    // The app writes a new port and token each time it starts.
    const link = await (await fetch(chrome.runtime.getURL("link.json"), { cache: "no-store" })).json();
    if (link.port && link.token) open(link);
  } catch {
    // The app has never run, or is writing the file just now.
  }
  trying = false;
  if (!socket) tryLater();
}

function tryLater() {
  clearTimeout(retry);
  retry = setTimeout(connect, RETRY_MS);
}

function open(link) {
  const mine = new WebSocket(`ws://127.0.0.1:${link.port}`);
  const nonce = hex(crypto.getRandomValues(new Uint8Array(32)));
  let proved = false;
  socket = mine;
  const tooLate = setTimeout(() => proved || mine.close(), PROOF_MS);
  const alive = setInterval(() => proved && mine.send("{}"), ALIVE_MS);
  mine.onopen = () => mine.send(JSON.stringify({ hello: nonce }));
  mine.onclose = () => {
    clearTimeout(tooLate);
    clearInterval(alive);
    if (socket === mine) socket = null;
    tryLater();
  };
  mine.onmessage = async (event) => {
    let question = {};
    try {
      question = JSON.parse(event.data);
      if (!proved) {
        // Another program may have the port now: it gets no answer and no proof.
        if (question.proof !== (await proof(link.token, "app:" + nonce))) return mine.close();
        const answer = await proof(link.token, "browser:" + question.nonce);
        proved = true;
        return mine.send(JSON.stringify({ proof: answer }));
      }
      const does = { tabs: async () => ({ tabs: await frontTabs() }), read, place };
      const answer = await does[question.op](question);
      mine.send(JSON.stringify({ id: question.id, ...answer }));
    } catch {
      if (!proved) mine.close();
      else if (mine.readyState === WebSocket.OPEN) mine.send(JSON.stringify({ id: question.id }));
    }
  };
}

async function frontTabs() {
  const last = await chrome.windows.getLastFocused().catch(() => null);
  const tabs = await chrome.tabs.query({ active: true });
  return tabs.map((tab) => ({
    tab: tab.id,
    title: tab.title || "",
    last: tab.windowId === last?.id,
    focused: tab.windowId === last?.id && last.focused,
  }));
}

// ---------------------------------------------------------------- reading

async function read({ tab: id, sheet, ms }) {
  const tab = await chrome.tabs.get(id);
  const page = { kind: "page", title: tab.title || "", url: tab.url || "", text: "", sheet: "", sheets: [], problem: "" };
  const end = Date.now() + ms;
  try {
    const url = new URL(page.url);
    const google = url.hostname === "docs.google.com" && googleFile(url);
    if (!google) Object.assign(page, await inTime(readTab(id), end));
    else if (google.kind === "spreadsheets") await readSheet(page, id, google.base, url, sheet, end);
    else {
      page.kind = "document";
      const way = google.kind === "document" ? "/export?format=txt" : "/export/txt";
      await download(page, google.base + way, end);
    }
  } catch (error) {
    page.problem = error.name === "TimeoutError"
      ? "The page did not answer in time."
      : "The browser does not let extensions read this page.";
  }
  return { page };
}

// Where the next words would go in Google Sheets: the selected cells, and whether the box with their name has the focus.
async function place({ tab: id }) {
  const target = { tabId: id };
  const [answer] = await chrome.scripting.executeScript({
    target,
    injectImmediately: true,
    func: () => {
      const box = document.querySelector("#t-name-box, input.waffle-name-box");
      return { cells: box?.value || "", naming: Boolean(box) && document.activeElement === box };
    },
  });
  return { place: answer.result };
}

// The address of the file without what follows its id. Published files are ordinary pages.
function googleFile(url) {
  const found = /^(.*\/(spreadsheets|document|presentation)\/(?:u\/\d+\/)?d\/([^/]+))(?:\/([^/]*))?/.exec(url.pathname);
  if (!found || found[3] === "e" || /^(pub|htmlview)/.test(found[4] || "")) return null;
  return { base: url.origin + found[1], kind: found[2] };
}

function inTime(promise, end) {
  return Promise.race([
    promise,
    new Promise((_, fail) => {
      setTimeout(() => fail(new DOMException("", "TimeoutError")), Math.max(0, end - Date.now()));
    }),
  ]);
}

async function readTab(id) {
  const target = { tabId: id };
  const [answer] = await chrome.scripting.executeScript({ target, files: ["read_page.js"], injectImmediately: true });
  return answer.result;
}

async function readSheet(page, id, base, url, wanted, end) {
  page.kind = "sheet";
  const target = { tabId: id };
  const [answer] = await inTime(
    chrome.scripting.executeScript({ target, func: sheetTabs, injectImmediately: true }), end);
  const tabs = answer.result;
  page.sheets = tabs.map((tab) => tab.name);
  // The address follows the tab that is open; its query may still name the first one.
  const open = /gid=(\d+)/.exec(url.hash)?.[1];
  const active = tabs.find((tab) => tab.active) || tabs.find((tab) => open && tab.gid === open);
  let chosen = active;
  if (wanted) {
    const plain = (name) => name.normalize("NFC").replace(/\s+/g, " ").trim().toLowerCase();
    chosen = tabs.find((tab) => plain(tab.name) === plain(wanted));
    if (!chosen) {
      page.sheet = wanted;
      page.problem = "There is no sheet with this name in the file.";
      return;
    }
  }
  page.sheet = chosen?.name || "";
  let gid = chosen?.gid || "";
  if (chosen === active) gid = open || gid || /gid=(\d+)/.exec(url.search)?.[1] || "";
  else if (gid) page.url = `${base}/edit#gid=${gid}`;
  if (gid) return download(page, `${base}/export?format=csv&gid=${gid}`, end);
  if (chosen) {
    await download(page, `${base}/gviz/tq?tqx=out:csv&headers=0&sheet=${encodeURIComponent(chosen.name)}`, end);
    page.problem ||= "Read in a less exact way: blank cells may be missing values, and row numbers may be off.";
    return;
  }
  await download(page, `${base}/export?format=csv`, end);
  page.problem ||= "It is not known which sheet is open; this is the first one.";
}

async function download(page, address, end) {
  try {
    const signal = AbortSignal.timeout(Math.max(0, end - Date.now()));
    const answer = await fetch(address, { credentials: "include", signal });
    if (!answer.ok) {
      page.problem = `Google did not give the content (error ${answer.status}). The owner may not allow downloads.`;
    } else if ((answer.headers.get("content-type") || "").includes("html")) {
      page.problem = "Google gave a web page instead of the content. The user may have to sign in.";
    } else {
      page.text = await answer.text();
    }
  } catch (error) {
    page.problem = error.name === "TimeoutError"
      ? "Google did not give the content in time. The file may be big; try again with more time."
      : "The content could not be fetched from Google.";
  }
  if (page.text.length > MOST_CHARACTERS) {
    page.text = page.text.slice(0, MOST_CHARACTERS);
    page.problem = "The content is very long; its end is missing.";
  }
}

// Runs in the page of Google Sheets. The numbers of the sheets (gid) are in the ids of the tabs, or in
// the data that the page started with.
function sheetTabs() {
  let started = null;
  const fromData = (name) => {
    if (!started) {
      started = new Map();
      for (const script of document.scripts) {
        const text = script.textContent;
        if (!text.includes("bootstrapData")) continue;
        for (const found of text.matchAll(/\\"(\d+)\\",\[\{\\"1\\":\[\[0,0,\\"(.*?)\\"/g)) started.set(found[2], found[1]);
      }
    }
    return started.get(name) || "";
  };
  return Array.from(document.querySelectorAll(".docs-sheet-tab-name"), (label) => {
    const tab = label.closest(".docs-sheet-tab");
    const name = label.textContent.trim();
    return {
      name,
      gid: /^sheet-button-(\d+)$/.exec(tab?.id || "")?.[1] || fromData(name),
      active: Boolean(tab?.classList.contains("docs-sheet-active-tab")),
    };
  });
}

// ---------------------------------------------------------------- being there

chrome.runtime.onInstalled.addListener(connect);
chrome.runtime.onStartup.addListener(connect);
chrome.alarms.onAlarm.addListener(connect); // wakes the worker when it was stopped
chrome.alarms.get("link").then((there) => there || chrome.alarms.create("link", { periodInMinutes: 0.5 }));
connect();
