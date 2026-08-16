# JARVIS OS — Windows Desktop Agent

A local-first Windows desktop agent inspired by the JARVIS OS 4-step concept.

## Features

- Browser control and web search
- Windows application/file launching
- File listing, reading, writing, moving and deleting
- Terminal command execution
- Screenshots
- Keyboard and mouse automation
- Local TTS with pyttsx3
- Optional local STT with faster-whisper
- Markdown memory vault
- System vitals
- Capability-based Allow / Deny permissions
- Optional remembered permission grants
- No network API is required for basic desktop control

## Install

Use Windows PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python app.py
```

Then open http://127.0.0.1:5050 in your browser.

## First test

Type:

```text
open chatgpt on the browser
```

JARVIS should show an Allow / Deny dialog before opening the browser.

## Examples

```text
open google
search web for Python Flask tutorials
launch notepad
screenshot
list files C:\\Users\\YourName\\Desktop
read file C:\\Users\\YourName\\Desktop\\notes.txt
terminal whoami
press enter
hotkey ctrl+c
mouse click 500 300
remember build the portfolio dashboard
```

## Security model

JARVIS is a local desktop agent, so an allowed terminal command can execute with the same Windows privileges as the account running JARVIS. Keep Terminal, Delete, Keyboard and Mouse permissions locked unless you actually need them.

Do not expose port 5050 to the internet. The Flask server binds to 127.0.0.1 only.

The permission dialog is an authorization layer, not a Windows security boundary. A user who grants a capability is granting the agent that capability.
