# HeliumDive

[한국어](README.md) | [English](README.en.md)

An app that operates your Windows PC for you. Tell it what to do by text or voice, and it looks at the screen and does it.

- Screen reading and actions: by default the free model `opencode/deepseek-v4.1-flash-free` from OpenCode (through the OpenCode CLI `opencode`). You can switch to Gemini Helium (through the Antigravity CLI `agy`) in settings. In either case the CLI sends the requests, and the app connects only through the official interfaces, ACP and MCP. If you add a TypeSafe key in settings, the obvious decisions are first handled by the faster Jev.
- Hearing and speaking: Gemini Live 1 or OpenAI GPT-Live-1.2 (optional)

## Setup

1. Windows 11, Python 3.12 or newer
2. A brain CLI, one of the two
   - OpenCode CLI 2.x (default): the free model can be used without signing in. There is a daily usage limit, and when it runs out the app tells you how long remains until you can use it again. The free model is available for a limited period, and if it disappears from the list the app tells you so. The app always chooses this free model instead of the default model set in OpenCode, and all of OpenCode's shell, file and web tools are blocked.
   - Antigravity CLI: install it, then run `agy` in a terminal and sign in with your Google account
     `irm https://antigravity.google/cli/install.ps1 | iex`
3. Only if you use voice, one of the two
   - Gemini API key (default): create one in [Google AI Studio](https://aistudio.google.com/api-keys). A key from a project with no billing attached works in the free tier.
   - OpenAI API key: billing must be set up, and it is separate from a ChatGPT subscription.

Run `run.bat`. The first time takes a few minutes because the libraries are installed into `%USERPROFILE%\.heliumdive`.

## How to use

| Action | How |
|---|---|
| Give a request | `Ctrl+Alt+Space` (if another program uses it, `Ctrl+Alt+H`) |
| Turn voice on, off | `Ctrl+Alt+V` (if that does not work, `Ctrl+Alt+J`) |
| Stop right away | press `Esc` twice, or say "멈춰" (stop) |
| Change the request mid-task | open the request window again and type, or speak |
| Settings, quit | the tray icon in the taskbar |

The shortcuts actually registered are shown in the tray menu.

API keys go in Settings in the tray menu. They are stored in the Windows Credential Manager and are never written to files or logs.

## Speed

The thing to press is looked for in the following order. When a step is sure, it does not move on to the next one.

1. **The window's button list** (Windows UI Automation): when what you asked for by name, such as "press Save", is exactly one item in the window, it presses it without asking anyone. It takes about 0.15 seconds.
2. **Jev and the local model** (only when present): Jev decides which item to pick from a list, while the local model on this PC looks for things in a screenshot of the screen, at the same time. The local model takes about 0.6 seconds, and the picture does not leave the PC.
3. **The AI brain**: when neither is sure, or the task has several steps, the AI brain does it.

- The local model starts and stops with the app when the folder `Documents\gui-grounding-qlora` exists (`.venv`, `infer_local.py`, `output\adapter`). For a different folder, set `local_vision_folder` in `%USERPROFILE%\.heliumdive\settings.json`. It takes 20–45 seconds to get ready and needs about 4 GB of graphics memory. If there is not enough, it does not start and the next step is used. It can be turned off in settings.
- The local model always points somewhere, even when asked for something that is not there. So it presses only when the confidence is 0.7 or higher. On test screens, all 43 answers above this threshold were right, and none of the 40 things that were not on the screen was pressed. In exchange, about two in three requests go on to the AI brain.
- The time each request took is written to `%USERPROFILE%\.heliumdive\speed.log` (model, action, confirmation window, time stopped because you took over by hand). At the end it adds a breakdown of the action time (reading the list, screen response and so on) and the reason the AI was asked again. The request text itself is not written.
- The AI writes each action as one short line such as `click 500 300`. After an action it gets only the buttons and text that changed instead of the whole window, or only the part of the picture that changed. Every sixth step, and whenever much has changed, the whole thing is sent again.
- Fewer questions to the AI. The AI first writes the full sequence of actions and the "text that will appear on screen when done" together, and when that text appears anew without errors the app finishes without asking again. A value to report back, as in "register and tell me the membership number", is also read by the app from the screen. When anything is ambiguous, the AI looks at the screen as before.
- When a site name is heard while you are still speaking, it opens right away. Saying as far as "on Daangn Market" opens Daangn Market, and once "find a bicycle" is heard it goes to the search results before you finish speaking, without asking the AI. If you correct yourself, it searches again with the corrected words. It knows Daangn Market, Coupang, Naver (Shopping, Map), Daum, Google, YouTube, Bunjang, Joonggonara, Gmarket, Auction, 11st, Musinsa, Danawa, Namuwiki and Wikipedia. Requests that cannot be done by search words alone, such as "the cheapest bicycle", are continued by the AI on the opened page. Turning off the start-while-speaking option in settings turns this off as well. When the site is named as a source, as in "an email from Coupang", it does not search and brings back the window you were looking at instead of the site that opened first.
- For requests like "open Calculator and work out 12 times 34", which open a program and use it or calculate right away, the AI is asked in advance while the program is starting. Text is typed only after the window has actually appeared, and if it does not appear, nothing is typed.
- Before typing, it checks that the caret is in the field. If the browser's suggestion list covers the field, it closes that first, and if it still cannot be sure, it does not type.
- "Move the Pickle window to the left monitor" and "maximize this window" are done directly without the AI. Even when given together with another task, moving a window is a single action.
- Requests that are one key, such as "press Enter", "go back", "scroll down", "go to the top", "open a new tab", "close the tab", "close the window", "copy", "paste", "undo" and "turn the volume up", are done directly without the AI. Ones that need confirmation, like Enter in a messenger, are still confirmed. Where it could mean something else, the request goes to the AI, for example "copy" in a terminal or "close the window" in a browser. In an editor such as VS Code, keys like copy are not pressed directly when the caret is in a terminal or its place cannot be known.
- Greetings and general knowledge are answered directly by Gemini. Questions that can be answered from the text in the front window, such as "summarize this" or "what does it say here", are answered by Gemini with the window's text and are not sent to the AI brain. In this case the front window's text (up to 6,000 characters) goes to Google. In the free tier, Google may use this content to improve its products or people may review it. Turn this off in settings if you do not want it. Questions about pictures, colors or other windows are seen by the AI brain.
- For a request handed over to a task, the result is spoken only once. What Gemini says on the side while handing over is not read aloud. The fact that work is in progress is shown on screen.
- When you change the request mid-task with "no, not that", the pre-planned remaining steps are not done, and the new words are looked at first.
- Digits spoken alone, such as a PIN or verification code, are kept in the task log only as "(번호)". Voice still goes to Google, so do not say them aloud; type them yourself.
- While waiting for the screen to settle, it reads the list ahead; if the screen changed in the meantime, the list is discarded and read again.
- When you start speaking or open the request window, the screen is read ahead. If it could not be read ahead, the screen changed, or it took longer than 1.4 seconds, it is not faster than the AI brain and is not used. After two slow answers in a row, it rests for 2 minutes.
- While it is running, other programs can also use `http://127.0.0.1:8000/v1/chat/completions` in OpenAI format (one image and text, model name `gui-grounding`). It is open only inside this PC and rejects requests from web pages.
- In voice, a plain phrase such as "press Settings" or "open Calculator" is done right away at a 0.35-second pause, before the voice service decides you have finished speaking. You can keep speaking during that time, and follow with "and press volume". Things already done are not done again. It may also react to surrounding sound or the TV; turn it off in settings in such places.
- Names with big consequences, such as "Exit", "Confirm" and "Quit", are not pressed right away; Jev or the AI brain looks first. Send and delete always bring up a confirmation window at every step.
- A request that opens an app first, such as "open Notepad and write 'hello'", opens the app right away and Jev or the AI brain continues with the rest. "Settings" and "Terminal" may mean something inside another program, so the AI decides.
- When you start speaking, it reads the active window's button list ahead and opens the Jev connection. The list stays on the PC, and the window is read again before a button is pressed. If Jev is on, an empty connection-only request goes to the Jev server.
- A request that only opens an app, such as "open Calculator", opens it directly without the AI. The app name must match the name in the Start menu. Camera, Photos and Mail may mean something on screen, so the AI decides.
- For other requests, it sends the window's buttons and text list to the AI instead of a picture. One decision takes about 2.5 seconds, or 3–4 seconds with a picture.
- The AI also pre-decides buttons for menus and windows that are not open yet. The app presses a button as soon as it appears, and when it is missing or the name is ambiguous it does not press and asks the AI again. Other programs' windows that come to the front in the meantime are not touched. So saves and settings that go through several menus usually finish in one or two decisions.
- With Jev on, Jev picks what to press next from the button list. It presses only when confident, and the rest goes to the AI brain. After one refusal at a confirmation window, Jev stays out until that request ends. Jev cannot make up text, so it types only text you gave in quotes. Typing, reading and answering are done by the AI brain.
- A request completed once is remembered by the names of the buttons pressed (inspired by the Experience Replay of [Echo](https://github.com/deegolol/echo), MIT license). Asking the same request again replays it without asking the AI. With a Jev key, Jev also checks that it finished, so the AI is not called even once; without one, the AI checks once. On replay it presses only one button with the same name and type, and does not press similar names. Dialog buttons are pressed only in a dialog with the same title, and text and keys are sent only when the same field as then is available. A checkbox already in the wanted state is left alone. If it does not match or completion cannot be confirmed, it stops there, hands the task to the AI and forgets that memory.
  - What is not remembered: requests that brought up a confirmation window, were touched by hand during the task, used watching, or were not confirmed finished; requests that ask or read something; requests whose meaning changes each time, such as "first", "today", "this", "this document", "selected" and "top"; tasks that pressed screen content such as mail subjects, files, recent documents or web page tabs (remembered when the name is in the request); tasks where text not in the request was typed; passwords or numbers of 6 or more digits; requests that contain an email address
  - It replays only in the same program (executable name) and with the same words. For a program with several sites inside it, like a browser, a button with the very same name on another site could be pressed
- When Google Sheets, Slides or Docs, PowerPoint or Excel is in front, the menu names and shortcuts are given to the AI once at the start. So several steps can be planned at once. The names come from the official Korean help. If a name on screen differs, it does not press something else and asks the AI again.
- A program that needed a screenshot twice because the list alone was not enough is remembered, and from then on the list and picture are sent together from the start. After 20 times it checks again whether it can do without pictures. Only the program name is stored in `%USERPROFILE%\.heliumdive\pictures.json`, and for web pages only the Google and Microsoft documents above are told apart.
- For windows whose list cannot be read, like games, requests about pictures or colors, and presses that change nothing, a screenshot is sent.
- When the screen changes after the last action, it finishes right away without checking again. Actions allowed in a confirmation window, actions that changed nothing on screen, and actions that opened a new window are reviewed again by the AI.

## Reading Chrome and Google Sheets as data

Say "connect Chrome", or press "Connect app" under "Chrome connection" in the tray menu, and the app opens a new Chrome window with its own mouse, turns on developer mode and installs the reading extension. This is needed only once; after that it reads content as text instead of a screenshot. How to do the same by hand in that window is also written there. Edge has to be done by hand.

- Web pages are read down to text off the screen, Google Sheets down to the exact value of each cell, and Google Docs and Slides as the whole text. When the front window is a Google Sheet or Doc, its content goes along with the request.
- The extension only reads. Clicking and typing are done by the app with the mouse and keyboard as before, and confirmation windows still appear. For this the clipboard is borrowed for a moment and put back.
- For changing several cells by the same rule, such as "add _ after the emails", only the rule is decided by the AI; the app works out the cells to change, pastes them all at once and reads the sheet again to check. When it would clear filled cells, it asks first.
- Only the tab in front is read, and only when the request needs it. Values in password, card number and verification code fields, and pages in incognito windows, are not read. However, when you give a task directly in an incognito window, the buttons and text list or the screenshot needed for that task go to the AI like in other windows. The app and the extension talk only inside this PC, verifying each other with a key made anew at every launch.
- Without the extension, the text of ordinary web pages is read as far as the browser exposes it to screen readers. Google Sheets cells need the extension.
- Values read from a sheet are results, not formulas. A value you just edited may show about 1 second later.

## Several tasks at once

When you give unrelated tasks at once, such as "write a shopping list in Notepad, work out 37 times 52 in Calculator, and look up tomorrow's weather in Edge", the AI splits them and runs them at the same time. Up to 4 mice appear, each with its own color and number. Even without saying so, the AI decides by itself to split tasks that can be split, such as "compare prices on Coupang and Naver".

- Mouse numbers are shown only when several work at the same time. When it works alone, there is no number.
- Each browser window has its own numbered mouse. It keeps the same number until the window is closed, and next time it works in that window it continues from where it left off.
- New browser windows that the app opened in order to split a task are placed side by side where they can be seen. Windows that were already open are not moved.
- Thinking happens at the same time, but pressing and typing take turns, because Windows has only one real cursor, keyboard and foreground window. So the window in front keeps changing during a task.
- Tasks that depend on an earlier result, or that are in the same window, are not split and are done in order.
- When a confirmation window appears, the other mice also wait until it is answered. `Esc` twice stops everything.
- The AI usage limit is used up at the same time by as many parts as the task was split into.

## Watching

Say something like "tell me when Kim Ji-su sends a message", "close the window when the download finishes" or "keep watching and tell me when there is news".

- Every 2 seconds it compares the screen, and only when something changed does it send a picture to the AI and ask. The AI only looks and cannot press anything. With a Jev key, Jev decides, and when the key or the limit has a problem the AI brain takes over.
- When something happens it notifies you with a Windows notification and an on-screen message, and speaks it if voice is on (Gemini Live only).
- If you said as far as "when X happens, do Y", it does that at that time. Actions such as send and delete still need an answer in the confirmation window.
- It watches one thing at a time. A new request replaces the previous one.
- To end: "Stop watching" in the tray menu, `Esc` twice (while working), or saying "stop watching". Stopping ends the task and the watch together.
- It knows only what is on screen. If the window is covered or minimized, or the PC is locked, it cannot see. When there is a continuously changing screen such as a video, it asks only once every 30 seconds, so a notification that appears and disappears quickly may be missed.
- The PC does not go to sleep by itself while watching. Quitting HeliumDive ends the watch too.

## Memory

- It remembers the last 30 requests and their results. Even after voice or the app is turned off and on again, it understands "that thing from earlier".
- Spoken conversation is kept only in part while the app is running and is not written to a file.
- The memory is in `%USERPROFILE%\.heliumdive\memory.json` on this PC and is passed to the AI with requests. Requests and button names remembered for replay are in `routines.json` and are sent nowhere. "Clear all memory so far" in the tray menu clears everything, including the memory of programs that needed pictures (`pictures.json`).

## The AI cursor and your mouse

The AI moves a yellow cursor drawn separately on the screen. Your mouse cursor stays where it is and can move freely during a task.

- Windows has only one real cursor, so only at the moment of pressing does it borrow the real cursor briefly (usually under 0.02 seconds) and put it back.
- Dragging and dropping borrows it for about 0.3 seconds.
- For menus that open on hover, the real cursor stays there until the AI next presses or types. Moving the mouse returns it right away.
- Tables and multiple cells are pasted at once, and shown as if the mouse were filling them by dragging (up to 0.9 seconds). Typing or pressing a shortcut also moves it there. This movement is only for show, and the task does not wait for it.
- The keyboard is shared. When you click or type, or scroll the working window, the AI waits a moment, then looks at the screen again and continues.

## Multiple monitors

- When a request starts, it looks first at the monitor that has the active window. Saying "the ○○ on the second monitor" or "the ○○ on the left screen" makes it look there.
- If a window opens on another monitor during a task, the AI follows it. It sees one monitor at a time.
- The progress indicator and confirmation windows always appear on the primary monitor. The yellow cursor is on the monitor being worked on.
- It does not drag across monitors. Copy and paste, or a shortcut to move the window, instead.

## Safety

- Actions such as send, delete, payment, consent and install run only when you allow them in a confirmation window. If there is no answer within 45 seconds, they are not done.
- With voice on, you can answer the confirmation window by voice too. Words like "실행해라", "그냥 실행해", "승인해", "진행시켜", "그렇게 해" and "해 줘" are approval, and even "시행해라" slightly misheard is allowed. Gemini Live also reports the meaning it heard directly. "하지 마", "취소" and "안 돼" are refusal. "네" or "응" alone does not run it. Only words spoken after the window appeared, and spoken on their own, are accepted. It cannot tell whose voice it is, so turn this off in settings when other people or a TV are nearby.
- Independently of the AI's judgment, the app reads the name of the button about to be pressed from Windows and checks it. On screens whose names cannot be read, like games, it may be missed.
- It also asks when pressing Enter in a messenger, mail or terminal, the mail send shortcut, the file delete key, and dragging to the Recycle Bin.
- When running a menu search (`Alt+/`, `Alt+Q`) with Enter, it reads the name of the item actually chosen. It asks when that item is something like delete or send, when the name cannot be read, or when the choice with the arrow keys is not the first item.
- If Windows does not say what is being pressed, it asks, and if an input field cannot be confirmed, it types nothing.
- It never types in password fields.
- If you click or use the keyboard, the task pauses briefly and continues when you let go. Only moving the mouse does not pause it.
- Windows blocks windows running with administrator rights, so they cannot be operated.

## Privacy

- During a task, the request, the text and button names of the window being worked on, titles of open windows, or a screenshot of the monitor being worked on are sent to the brain chosen in settings. With OpenCode (default) they go through OpenCode to the DeepSeek model. OpenCode's documentation states that the provider of this free model does not store what it receives and does not use it for training. Some other free models do store or train on what they receive, so check when you change models. With Antigravity, they go to Google. Password fields are not read. With Jev on, the request and the same list, and screenshots when checking completion or watching, are also sent to TypeSafe. With several monitors, the AI looks at other monitors too when the task needs it.
- With the Chrome extension installed, the content of the front web page, Google Sheet or Google Doc goes to the same brain, down to the parts not visible on screen.
- Usage on a personal Antigravity account may be used to improve Google products by default. Turn off Enable Telemetry under Account in Antigravity's settings.
- While watching, a picture is sent to the brain each time the screen changes until you end it. If you name a monitor, only that one is watched. End watching first when doing something that should not be seen.
- While voice is on, microphone sound is sent even when you are quiet. Voice also stays on during watching. The tray icon is green when voice is on or watching.
- `agy` keeps conversation history in `%USERPROFILE%\.gemini\antigravity-cli` and `opencode` in `%USERPROFILE%\.local\share\opencode`. Screenshots go into that history too.
- With voice on, the microphone sound and the result sentences are sent to the chosen service (Google or OpenAI).
- In Gemini's free tier that content is used to improve Google products and may be reviewed by people. Do not say sensitive things.

## Voice pricing

- **Gemini Live, free tier**: no charge. As of December 2026 there is a limit of 20 sessions a day and 5 a minute, and voice cuts off when it is exceeded. The daily limit restarts between 4 and 5 p.m. Korea time. Text requests keep working.
- **Gemini Live, project with billing attached**: $0.005 per minute for listening (including quiet time and working time while it is on) and $0.018 per minute for speaking, and more for longer continuous conversations. The app cannot tell which tier you are on.
- **GPT-Live**: $0.05 per minute while it is on, including quiet time. When you turn it off, it shows the approximate amount.

Gemini Live turns off after 90 seconds of quiet. While watching the screen it does not turn off even when quiet, and once watching ends the 90 seconds start again from then. If the connection drops while in use, it reconnects. The free tier allows up to 20 connections a day, so past the limit it turns off and a notification appears. GPT-Live, because of the cost, turns off after 45 seconds of quiet even while watching.

Listening on speakers without headphones makes the AI hear its own voice again. In that case turn on "listen on speakers without headphones" in settings.

## Android phone

An app that operates the phone itself. The APK is not in the repository, so you have to build it yourself. Building, installing and usage are in [android/README.md](android/README.md). Put the 6-digit number shown on the phone into "Send voice key to phone" in the PC tray menu, and the Gemini voice key goes to the phone.

## iOS (Coming Soon)

An iOS project (`ios/`) and a manual build workflow (`.github/workflows/build-ios-ipa.yml`) exist, but iOS support is still in preparation. It has not been verified on a real device and has not been distributed anywhere, including the App Store. Development notes such as the architecture and how to build are in [ios/README.md](ios/README.md).

## Troubleshooting

Run `run.bat --console` to see errors in the window.

## Development

```
%USERPROFILE%\.heliumdive\venv\Scripts\python -m pip install -r requirements-dev.txt
%USERPROFILE%\.heliumdive\venv\Scripts\python -m pytest
%USERPROFILE%\.heliumdive\venv\Scripts\python tests\live.py practice
%USERPROFILE%\.heliumdive\venv\Scripts\python tests\live.py apps 5
```

`pytest` uses a fake `agy` (it also imitates OpenCode) and a fake voice server, so it does not move the mouse. `live.py` uses the real mouse and keyboard, so keep your hands off while it runs. The screenshots the AI saw are left in `tests\live_results`; check them and delete them.

| File | Role |
|---|---|
| `heliumdive/brain_acp.py` | Talks to `opencode acp` and `agy acp`, and the instructions given to the AI |
| `heliumdive/mcp_server.py` | Tools the AI uses (`act`, `screenshot`, `watch`, `parallel`, `helper`) |
| `heliumdive/engine.py` | Runs actions, confirmation, pausing, sending new screens, and taking turns between several mice |
| `heliumdive/elements.py` | Reads a window's buttons and text as a list |
| `heliumdive/delta.py` | Picks only what changed between lists and pictures |
| `heliumdive/proof.py` | Checks from the screen alone whether the task is done |
| `heliumdive/placing.py` | Moves a window to a monitor or to one side of the screen |
| `heliumdive/headstart.py` | Opens sites and searches right away while you are still speaking |
| `heliumdive/appmaps.py` | Menu names and shortcuts for Sheets, Slides, PowerPoint and so on |
| `heliumdive/sights.py` | Remembers programs that needed screenshots |
| `heliumdive/helpers.py` | Helper mice working at the same time |
| `heliumdive/pilot.py`, `jev.py` | Jev's quick decisions, finding buttons by name |
| `heliumdive/safety.py` | Judges risky actions |
| `heliumdive/input_win.py`, `screen.py` | Mouse and keyboard, screen capture |
| `heliumdive/lookout.py` | Watching the screen |
| `heliumdive/memory.py` | Remembers requests and their results |
| `heliumdive/routines.py` | Remembers completed requests by button name and replays them |
| `heliumdive/voice.py` | Gemini Live and GPT-Live connection |
| `heliumdive/controller.py` | Connects the above together |
| `heliumdive/overlay.py`, `app.py` | Windows and tray, startup |
