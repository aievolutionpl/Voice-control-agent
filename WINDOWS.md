# Voice-control-agent for Windows

Windows 10 (1607 or later) and Windows 11 x64. Use a normal, unlocked desktop session. You do not need administrator privileges.

## First launch

1. Download the artifact from a successful [Windows run on main](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml?query=branch%3Amain). GitHub requires sign-in. Extract the download, then extract `Voice-control-agent-Windows-x64.zip`. If you already have the portable ZIP, extract it once.
2. Keep **Voice-control-agent.exe**, **runtime** and the included files together. The launcher is unsigned. Verify the source before opening it. Follow your organization's application policies.
3. Open the EXE and choose **Run demo**. This reads one monitor locally and simulates a fixed plan. Try **Team plan** for a local example of a review by two specialists and a supervisor.
4. Configure a provider in **Models**. **Test vision** uses a generated image for one model request. The answer should identify the color of a rectangle. This checks access and basic image input. It cannot establish that the model will click accurately.
5. Open an empty document in Notepad. Under **Task**, select that display and type *Type “Hello” in the document and leave it unsaved*. Choose **Preview plan**. The window minimizes while the agent reads your selected screen.
6. For live input, enable **Allow input once** and click **Run once**. Read the confirmation. Each run starts from the current screen. Verify the target window and keep watching.

> Press **Esc twice within one second** to stop desktop actions. Physical mouse or keyboard input also interrupts live control outside approval dialogs. Decline any unexpected prompt. Approval expires after 60 seconds. Stopping cannot undo completed actions.

## Connections

### OpenRouter

Choose **OpenRouter**, paste a [key](https://openrouter.ai/keys) into **Provider API key** or set `OPENROUTER_API_KEY` before launching the app. **Check API** fetches the public vision catalog and validates a supplied key via `/key`. It sends no prompt, audio or desktop image. A catalog entry alone does not guarantee access.

Choose **Auto** for task-based selection, **Balanced** for everyday computer use or **Custom** to pick an exact ID. A missing preset after a catalog refresh requires an explicit selection. The app never switches providers on your behalf. Dictation and selected-model conversation use `elevenlabs/scribe-v2` on the same account by default.

### ChatGPT via Codex

This option uses [official ChatGPT sign-in](https://developers.openai.com/codex/auth/) and the Codex allowance of an eligible plan. Check your plan's limits and organization policies. It does not provide an OpenAI API key or credits for audio services.

1. Install [Node.js](https://nodejs.org/) with npm if needed. Install the CLI version tested with this adapter in PowerShell.

   ```powershell
   npm.cmd install -g @openai/codex@0.177.4
   ```

2. Restart Voice-control-agent. In **Models**, choose **ChatGPT via Codex → Sign in with ChatGPT** and complete the official sign-in. Use **Check sign-in** to confirm the account type.
3. Leave **Model ID** at `default` to use the Codex default, or enter a supported Codex model name. Try **Test vision**. For screen tasks, keep **Action checks** on **Local rules** if you only want to use your Codex plan.
4. To speak with this model, choose **Talk → Selected model**. Configure local whisper.cpp or supply an OpenAI API key for transcription. Windows reads each answer aloud.

The app uses an isolated Codex profile. Signing in elsewhere may leave this profile signed out. Each planning turn starts an ephemeral, read-only CLI process with local tools disabled. The final answer is validated before desktop commands are parsed. Process startup can add latency, especially on multi-turn tasks.

To sign out of this app's profile, close the app, open a new PowerShell window and run the following commands. Close that PowerShell window afterwards.

```powershell
$env:CODEX_HOME = "$env:USERPROFILE\.voice-control-agent\codex"
codex.cmd logout
```

With a standalone native installation, use `codex.exe logout` instead.

### Direct APIs and local models

| Provider | Credentials or server |
| --- | --- |
| OpenAI | `OPENAI_API_KEY` or the key field in Models |
| Google Gemini | `GEMINI_API_KEY` or `GOOGLE_API_KEY` |
| Anthropic | `ANTHROPIC_API_KEY` or `CLAUDE_API_KEY` |
| Ollama | Start the local server on `http://localhost:11434/v1` and enter an installed vision model ID. |
| LM Studio | Load a vision model, start the local server on `http://localhost:1234/v1` and enter its model ID. |

For processing on your PC, use a locally hosted model with a loopback address, Local rules and typed input or local transcription. Check the model server's own network and storage settings.

### Custom agent

Choose **Custom agent**. Enter an exact model ID, a trusted API base URL such as `http://localhost:8000/v1` and a dedicated key if required. The app accepts HTTPS and loopback HTTP. It adds `/chat/completions` to your base URL. Enter the URL again each session.

Your server should accept OpenAI Chat Completions messages with text and JPEG data URLs, and return the requested command lines as text via SSE or a complete JSON response. Read the [command instructions](https://github.com/aievolutionpl/Voice-control-agent/blob/main/src/freefall/brain/prompt.py). The client also supports an independent [MCP dry-run session](https://github.com/aievolutionpl/Voice-control-agent#connect-an-agent-over-mcp) for external agents.

### Shortcuts and decision checks

Use **Shortcuts** for Win+D, Alt+Tab, Win+E, Ctrl+T, Ctrl+F or Ctrl+L. Preview shows the exact key combination. Shortcuts go to the foreground desktop. Some require a particular app, such as a browser. An exact phrase in Task also bypasses vision. Dictation may still use a remote speech service.

For optional Jev assistance, select a provider in **Models**, set **Action checks → TypeSafe Jev** and supply `TYPESAFE_API_KEY` or enter the Jev key. **Shortcuts → Suggest** can send the text to Jev. Nothing runs until you confirm the displayed shortcut. During screen tasks, remote checks may share screenshots. **Agent model** uses structured responses from your selected model. **Local rules** avoids an extra model call. All modes keep local restrictions.

## Voice

Allow desktop apps to use the microphone in Windows privacy settings. Select the desired input and output devices as system defaults. Use headphones to reduce echo.

- **Dictate** waits for one utterance and puts the transcription into the task editor. Review the wording before running.
- **OpenAI Realtime** streams microphone audio to OpenAI. Choose a voice and a Realtime model. With OpenAI as provider, enter the API key in **Models**. Otherwise use the **Talk** key field or `OPENAI_API_KEY`. Audio and transcription use separate API billing. You can interrupt a reply by speaking.
- **Selected model** transcribes one turn, sends the transcript to the selected model, then speaks its reply with Windows speech synthesis. The microphone pauses during playback. OpenRouter uses its own transcription endpoint. Other providers default to OpenAI transcription.
- **Mini** keeps the controls on top. **Mute** pauses microphone forwarding. **Stop** ends the conversation. Select **Use proposed task** or **Use last request** to review a draft. A conversation cannot see your screen or trigger desktop actions.

### Local transcription

Install [whisper.cpp](https://github.com/ggml-org/whisper.cpp) separately with the server executable and a compatible multilingual model. For example, from a folder containing the executable and model file, run the following command.

```powershell
.\whisper-server.exe -m .\ggml-base.bin --host 127.0.0.1 --port 8080
```

Enable **Use local whisper.cpp** in **Talk**. This applies to Dictate and Selected model. The app posts WAV audio to `http://127.0.0.1:8080/inference`. To change the port, set `FREEFALL_WHISPER_BASE_URL` to a loopback origin such as `http://127.0.0.1:9000`. Local transcription keeps recorded speech on the device. A remote chat model still receives the transcript. OpenAI Realtime always uses its own cloud audio connection.

## Controls and privacy

- Tune **Turns**, **Time limit**, **Capture fps** and **Max image edge** for screen tasks. Start with 6 turns, 120 seconds, 4 fps and 1,280 pixels. Small UI text may benefit from a larger edge. Higher resolution and more turns can increase latency and cost.
- **Use native Windows control positions** adds geometry and control types from supported foreground windows. Availability varies by application. The agent still uses screenshots. **Ask before every pointer or keyboard action** requires extra approvals during live tasks.
- The **OpenRouter planner stop** applies to one screen task. Zero disables it. With a positive threshold, the next call stops if reported costs reach it or the prior cost is unavailable. One call can exceed the threshold. It excludes other providers, decision checks, voice, team planning and connection tests.
- Click **Save settings** to retain preferences in `%USERPROFILE%\.freefall\preferences.json`. Keys entered in the UI, custom URLs, live permission and the dollar threshold are session-only. Codex stores its own login in a separate profile.
- Recent tasks are opt-in. Save the preference to enable it. **Clear history** removes the recent list only. Task text, commands and typed data may remain in `%USERPROFILE%\.freefall\runs` and `%USERPROFILE%\.freefall\tasks.sqlite`. Protect these files. See the [security guide](https://github.com/aievolutionpl/Voice-control-agent/blob/main/SECURITY.md).

## Command line

Run these commands in the folder containing the EXE. The first three need no paid model calls. The final two require the named service and share the selected display with it.

```powershell
.\runtime\python.exe -I -m freefall.cli doctor
.\runtime\python.exe -I -m freefall.cli doctor --openrouter
.\runtime\python.exe -I -m freefall.cli run --provider fake:demo --text demo
.\runtime\python.exe -I -m freefall.cli run --provider codex:default --decider local --dry-run --text "Describe this window"
.\runtime\python.exe -I -m freefall.cli run --provider openrouter:openai/gpt-6.1-terra --profile auto --decider local --windows-hints --text "Read the selected row"
```

`run` simulates input by default. Use `--live` for supervised control and `--confirm-every` for per-action confirmation. Use `--decider jf` to enable Jev. Without `--profile` the CLI keeps the configured model. For microphone input, replace the text argument with `--voice --stt openrouter:elevenlabs/scribe-v2` or `--voice --stt whisper:local`. The CLI can transcribe partial speech and route from the first recognized intent. Use `--voice-file sample.wav` for a 16-bit WAV.

CLI logs default to `runs` in the working directory. The CLI accepts settings from `freefall.toml` and environment variables. The desktop app has its own settings and reads provider keys and URL overrides at runtime. Check the [example environment](https://github.com/aievolutionpl/Voice-control-agent/blob/main/.env.example). Load variables through your shell or secret manager.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| No window opens | Extract the entire ZIP. Check that `runtime\pythonw.exe` exists beside the launcher folder's other runtime files. Run `.\runtime\python.exe -I -m freefall.desktop` in PowerShell to see errors. |
| HTTP 401, 402 or 429 | Check the key, available credit or rate limits respectively. Verify the exact model ID and access to image input. |
| ChatGPT sign-in unavailable | Check `where.exe codex`, restart the app and ensure the tested CLI version is on PATH. Use the sign-in button in this app even if another Codex client is signed in. |
| No voice or transcript | Review Windows microphone permissions and default devices. For local transcription, check that whisper-server is running. For Realtime, check OpenAI API billing and model access. |
| Wrong window or misplaced input | Stop, verify the foreground app and choose a specific monitor. Keep the display layout unchanged. UAC and elevated windows can block input. |
| Input monitoring unavailable | Live input requires a working monitor. Use previews until desktop access is restored. |

The Windows port uses MSS capture, Win32 input and Tk. The Swift overlay, macOS Background mode, per-app capture exclusions and the macOS push-to-talk shortcut remain platform-specific. Windows rejects `--exclude-app`.

## Build from source

Use Python 3.12 x64 with Tcl/Tk in the repository root.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[voice,dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m freefall.desktop
```

To build the portable ZIP, install the pinned tools. The build fetches standalone CPython and the locked Windows dependencies. It can also run from Linux with Python 3.12.

```powershell
.\.venv\Scripts\python.exe -m pip install uv==0.13.9 ziglang==0.14.1
$env:Path = "$PWD\.venv\Scripts;$env:Path"
.\.venv\Scripts\python.exe scripts\windows\build.py
```

Output lands in `dist\Voice-control-agent-Windows-x64.zip`. The project uses the MIT license. CPython and third-party licenses remain in the runtime folder.
