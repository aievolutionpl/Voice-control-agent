# Voice-control-agent for Windows

Windows 10 (1607 or later) and Windows 11 x64. Use a normal, unlocked desktop session. You do not need administrator privileges.

[Keys and billing](#keys-and-billing) · [Choose a model](#choose-a-desktop-model) · [Window workflows](#work-in-a-specific-window) · [Work during a call](#work-during-a-call) · [Troubleshooting](#troubleshooting)

## First launch

1. Download the artifact from a successful [Windows run on main](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml?query=branch%3Amain). GitHub requires sign-in. Extract the download, then extract `Voice-control-agent-Windows-x64.zip`. If you already have the portable ZIP, extract it once.
2. Keep **Voice-control-agent.exe**, **runtime** and the included files together. The launcher is unsigned. Verify the source before opening it. Follow your organization's application policies.
3. Open the EXE. In **Start**, preview Win+E with no screen capture, try a four-second microphone check and choose a connection. You can skip setup and reopen Start any time. For a local screen simulation, use **Task → Demo offline → Run demo**.
4. Configure a provider in **Models**. **Test vision** uses a generated image for one model request. The answer should identify the color of a rectangle. This checks access and basic image input. It cannot establish that the model will click accurately.
5. Open an empty document in Notepad. In **Task**, select the Notepad window and enter *Type “Hello” in the empty document and leave it unsaved*. Close other windows containing sensitive information on that monitor. Choose **Preview plan**. The app can focus Notepad and share the whole display with the model. Preview simulates the proposed mouse and keyboard input.
6. Review **Activity**. To let the agent act, enable **Allow input once** and click **Run once**. Read the confirmation. Each run starts from the current screen, so the new plan can differ from the preview. Verify the target window and keep watching.

> Press **Esc twice within one second** to stop desktop actions. Physical mouse or keyboard input also interrupts live control outside approval dialogs. Decline any unexpected prompt. Approval expires after 60 seconds. Stopping cannot undo completed actions.

## Connections

### Keys and billing

Choose the setup that matches what you want to try. OpenAI and OpenRouter have separate accounts, keys and usage records. A ChatGPT login through Codex can cover eligible planning calls. GPT-Live and OpenAI Realtime require an OpenAI API project with access to the selected voice model.

| Goal | Set up |
| --- | --- |
| Learn the controls offline | Run the demo, check the microphone locally or preview a shortcut. No key required. |
| Talk and operate Windows with one OpenAI key | In **Models**, choose **OpenAI**, enter the provider key and choose **Auto**. In **Talk**, choose GPT-Live or OpenAI Realtime. Both tabs use the same OpenAI key. |
| Talk with GPT-Live while OpenRouter handles the desktop | Enter your OpenRouter key in **Models** and your OpenAI key in **Talk**. Review usage in both accounts. |
| Use one OpenRouter key for speech and screen tasks | Choose **OpenRouter** in **Models** and **Selected model** in **Talk**. Speech is transcribed in turns and Windows reads the replies. |
| Use your ChatGPT plan and local transcription | Set up [ChatGPT via Codex](#chatgpt-via-codex), [local whisper.cpp](#local-transcription) and **Talk → Selected model**. Check your Codex allowance. |

For direct OpenAI access, open [API billing](https://platform.openai.com/settings/organization/billing/overview), verify the organization and available credit or payment method, then create a [project API key](https://platform.openai.com/api-keys). Copy the secret into the appropriate key field. You can also set `OPENAI_API_KEY` before launching the app. Check [API usage](https://platform.openai.com/usage) after a short trial.

**Save settings** leaves keys out of the preferences file. Re-enter them next session or use a trusted secret manager. Keep keys out of the task text, spoken requests, screenshots and shell history. Stop a paid voice call when you finish. GPT-Live charges for connected time, including time spent muted or reviewing a task.

### OpenRouter

1. Check [OpenRouter credits](https://openrouter.ai/settings/credits) and create a [dedicated API key](https://openrouter.ai/keys). Set a key limit in OpenRouter if you want an account-side spending limit for this key.
2. Choose **Models → OpenRouter**. Paste the key alone into **Provider API key** or set `OPENROUTER_API_KEY` before launching the app.
3. Choose **Check API**. This fetches the public vision catalog and validates a supplied key via `/key`. It sends no prompt, audio or desktop image. A public catalog result without a key only confirms connectivity.
4. Choose a profile and use **Test vision** to check model access with a generated image. This call can cost money. Review the response time in **Activity** and charges in [OpenRouter activity](https://openrouter.ai/activity).

OpenRouter dictation and selected-model chat use `elevenlabs/scribe-v2` for transcription by default. Select local whisper.cpp in Talk to keep the recording on your PC.

### Choose a desktop model

In **Models → Routing**, start with **Auto**. The app uses task wording to choose a model within your provider. The following presets apply to OpenAI and OpenRouter. OpenRouter prefixes each ID with `openai/`.

| Profile | Model | When to choose it |
| --- | --- | --- |
| Fast | `gpt-6-luna` | Short navigation requests. Limits the longest image edge to 1,024 pixels. |
| Balanced | `gpt-6.1-terra` | Everyday desktop work, forms and visible status messages. |
| Precision | `gpt-6.2-sol` | Multi-step tasks, comparisons and tasks flagged as sensitive. |
| Astra | `gpt-6.3-astra` | Manual option for difficult visual work such as checking a detailed timeline or layer stack. Review the [OpenAI](https://developers.openai.com/api/docs/models/gpt-6.3-astra/) or [OpenRouter](https://openrouter.ai/openai/gpt-6.3-astra) price first. |

**Auto never chooses Astra.** To try it, choose **OpenAI** or **OpenRouter**, then **Routing → Astra**. Check the displayed ID and use **Test vision** before a real task. The planner requests original detail for the image it receives. **Controls → Max image edge** still limits the captured resolution. If small labels are hard to read, try 1,600 pixels. Larger images can increase cost and delay.

Choose **Custom** to pin an exact model ID. If a preset is missing after a catalog refresh, select an available image-capable model. The app keeps your chosen provider.

### ChatGPT via Codex

This option uses [official ChatGPT sign-in](https://developers.openai.com/codex/auth/) and the Codex allowance of an eligible plan. Check your plan's limits and organization policies. Signing in here does not configure an OpenAI API key.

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

## Work in a specific window

1. Open the document or page you want to work on. In **Task**, open **Any app · foreground** to choose a window by app and title. Select the intended document if several windows belong to the same app. Leaving the foreground option selected allows tasks to move between apps.
2. Keep **Display → Under pointer** or choose the monitor containing the window. For a targeted screen task, **Under pointer** uses the selected window's monitor. If an explicit monitor does not match, the task stops.
3. Open **Workflows** for an editable starting point, or write your own task. Selecting a recognized app adds its shortcuts to the menu. Review names, numbers and any changes the agent should avoid. For creative work, make a copy of the project first.
4. Preview the task. Check **Activity**, then use **Run once** only when you are ready for real input. Windows can block a focus request. If another window takes focus, check the target before retrying.

> **Window selection controls the input target. Screen planning still uses the entire monitor.** Other windows, notifications and overlays can appear in screenshots. Close sensitive content before previewing or running a task.

| Target | Workflow to try | Local shortcut example |
| --- | --- | --- |
| CapCut | **Check the cut** asks the agent to inspect the playhead for a flash or gap. | *Next frame* sends Right. Focus the timeline outside text fields first. |
| Photoshop | **Review layers** asks for a review of masks, adjustment layers and locks. | *Fit on screen* sends Ctrl+0. Focus the document first. |
| Chrome, Edge, Firefox or Brave | **Summarize page** asks for a three-bullet summary of the visible article. | *First tab* sends Ctrl+1. Verify the active browser window. |
| Other eligible Windows apps | **Read the status** asks for a status summary and a suggested next step. | Use the general shortcuts below where appropriate. |

Workflows supply editable instructions. They do not install plugins or create a backup. The active document, selected controls and customized shortcuts can affect the result.

### Shortcuts

**Shortcuts** previews the exact key combination. Keys go to the foreground desktop. Some require a particular app, such as a browser. In **Task**, an exact supported shortcut also bypasses vision. With a specific window selected, the app checks whether that shortcut applies to the target. Dictation and live calls may still use a remote speech service.

| Say or type | Windows sends | Say or type | Windows sends |
| --- | --- | --- | --- |
| Show desktop | Win+D | Switch window | Alt+Tab |
| Open File Explorer | Win+E | Open Task View | Win+Tab |
| Open a new tab | Ctrl+T | Find on page | Ctrl+F |
| Focus address bar | Ctrl+L | Next tab | Ctrl+Tab |
| Previous tab | Ctrl+Shift+Tab | Maximize window | Win+Up |
| Snap window left | Win+Left | Snap window right | Win+Right |

English and Polish phrases are recognized locally, including common polite forms. Complex requests still require a model or manual selection. Check the app that will receive the shortcut before confirming.

### Optional Jev checks

**Local rules** is the default. To add a separate decision service, get a key from the [TypeSafe console](https://console.typesafe.ai/home). In **Models**, select your provider first, choose **Action checks → TypeSafe Jev** and enter the key under **TypeSafe Jev key**. Alternatively, set `TYPESAFE_API_KEY` before launch. TypeSafe usage may incur its own charges.

- **Shortcuts → Suggest** can send an unmatched phrase to Jev as text. Check the suggested shortcut before confirming it.
- With **Auto** routing, Jev can check whether an eligible Balanced request is a single reversible navigation step. This check uses task text only. A score of at least 95% can switch that task to Fast. The app keeps the local choice if the check times out, fails or remains uncertain. The check has a 650 ms deadline. It cannot upgrade a model or override a manual selection.
- During screen tasks, remote action checks can receive screenshots. Choose **Local rules** to avoid sending data to a second decision service. **Agent model** uses structured responses from your selected provider. All modes retain local restrictions.

## Voice

Allow desktop apps to use the microphone in Windows privacy settings. Select the desired input and output devices as system defaults. Use headphones to reduce echo. **Test mic** checks four seconds of input locally. It stores no recording and requires no key.

- **Dictate** waits for one utterance and puts the transcription into the task editor. Review the wording before running.
- **GPT-Live** uses `gpt-live-1.1`. You can speak during a reply or while a vision model describes a screenshot. Captions arrive as fragments and the app groups them by pauses. Review names, numbers and intended actions in the draft. OpenAI bills the session by duration including muted time.
- **OpenAI Realtime** streams microphone audio to OpenAI. Choose 2.1 or Mini and a voice. **Natural** uses speech context to detect when you finish a thought. **Fast** uses a 260 ms pause and **Patient** uses 850 ms. Network and model latency add to these pauses. Audio and transcription are billed separately.
- **Selected model** transcribes one turn, sends the transcript to the selected model, then speaks its reply with Windows speech synthesis. The microphone pauses during playback. OpenRouter uses its own transcription endpoint. Other providers default to OpenAI transcription.
- **Mini** keeps captions and controls on top. **Mute** pauses microphone forwarding. **Stop** ends the conversation. **End & review** moves the draft into Task after ending the call. You can also choose **Use proposed task** or **Use last request** after Stop.

For either OpenAI voice service, enter the API key in **Talk** or set `OPENAI_API_KEY`. An eligible ChatGPT plan can cover Codex planning. The voice APIs use separate billing. Choosing **OpenAI** as provider shares its key field between Models and Talk. From Demo mode, **Use OpenAI for screen tasks** also sets OpenAI as the vision provider. No screen is sent by that selection.

### Work during a call

1. Configure your desktop provider in **Models** before starting the call. Choose the display and, optionally, a specific target in **Task**. For a simple test, open a blank Notepad document.
2. In **Talk**, select the conversation mode and choose **Start conversation**. Say *Type “Meeting notes” in the open document and leave it unsaved*. Speaking creates a draft. You decide whether the app may act.
3. Choose **Work…** in Talk or Mini. Check the window, edit the proposed task or select **Workflows**. The editor takes a copy of the request when it opens. Later speech cannot rewrite the task you are reviewing.
4. **Preview** simulates input. **Run once** requires confirmation and can send real mouse and keyboard input. Check the window and provider shown before continuing. For a vision task, both choices can send full-monitor screenshots to the desktop model. Exact local shortcuts need no vision call.
5. The panel hides while the task runs. You can keep talking. The app runs one desktop task at a time. When the panel returns, read **Activity** and verify the result in the target app.

GPT-Live and Realtime receive short status updates such as *Preview ready* or *Desktop work stopped*. The app does not automatically forward desktop screenshots to the voice session. Use **Share screen…** separately when you want visual help during a conversation. A completion report alone cannot verify the result.

For a quick action, a recognized phrase such as *Next tab* can also show a **Send** button. This sends the confirmed key combination to the foreground desktop. Use **Work…** to choose a specific window.

**To interrupt live desktop work, move the mouse or press a key outside approval dialogs.** Press Esc twice within a second to stop desktop actions. With the microphone on, you can also say *stop working*, *stop*, *anuluj* or *przerwij* as a separate phrase. Speech recognition can lag or miss the request. Use physical input for an immediate interruption. Ending the call also cancels active work. Check for changes that may already have occurred.

### Share a single screen image

1. Choose **Talk → Share display** before the call. A screenshot uses that monitor even if you chose a target window elsewhere. With **Under pointer**, check which monitor contains the pointer. For GPT-Live, configure a vision provider in Models first. Auto uses the Balanced profile for a description. A custom vision server must accept image and text input.
2. During the call, choose **Share screen…**. The app hides its panel, captures the selected monitor once and shows a local preview. The microphone remains in its current state.
3. Choose **Discard** or press Esc to cancel. The preview also expires after 60 seconds. **Send once** sends the reviewed image to the named recipient. With GPT-Live the vision provider returns text for the conversation. Realtime receives the image directly when the current turn finishes. Selected-model chat has no image sharing.
4. Screen sharing does not grant mouse or keyboard control. These image requests are billed separately from desktop planning and are outside the OpenRouter planner stop.

### Keyboard controls

With the panel focused, Ctrl+1 through Ctrl+6 switch tabs, Ctrl+M mutes or unmutes, Ctrl+Shift+Space toggles Mini and double Esc ends a call. **Controls → Reduce motion** disables decorative movement while retaining level feedback.

### Local transcription

Install [whisper.cpp](https://github.com/ggml-org/whisper.cpp) separately with the server executable and a compatible multilingual model. For example, from a folder containing the executable and model file, run the following command.

```powershell
.\whisper-server.exe -m .\ggml-base.bin --host 127.0.0.1 --port 8080
```

Enable **Use local whisper.cpp** in **Talk**. This applies to Dictate and Selected model. The app posts WAV audio to `http://127.0.0.1:8080/inference`. To change the port, set `FREEFALL_WHISPER_BASE_URL` to a loopback origin such as `http://127.0.0.1:9000`. Local transcription keeps recorded speech on the device. A remote chat model still receives the transcript. GPT-Live and Realtime always use cloud audio.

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

`run` simulates input by default. Use `--live` for supervised control and `--confirm-every` for per-action confirmation. Without `--profile` the CLI keeps the configured model. In the last example, replace `--profile auto` with `--profile astra` for a billed Astra preview. For optional Jev routing and checks, use `--profile auto --decider jf` with `TYPESAFE_API_KEY` configured.

For microphone input, replace the text argument with `--voice --stt openrouter:elevenlabs/scribe-v2` or `--voice --stt whisper:local`. The CLI can transcribe partial speech and route from the first recognized intent. Use `--voice-file sample.wav` for a 16-bit WAV.

CLI logs default to `runs` in the working directory. The CLI accepts settings from `freefall.toml` and environment variables. The desktop app has its own settings and reads provider keys and URL overrides at runtime. Check the [example environment](https://github.com/aievolutionpl/Voice-control-agent/blob/main/.env.example). Load variables through your shell or secret manager.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| No window opens | Extract the entire ZIP. Check for `runtime\pythonw.exe` in the extracted folder. Run `.\runtime\python.exe -I -m freefall.desktop` in PowerShell to see errors. |
| HTTP 401 or 403 | Confirm the key belongs to the selected provider and the project has permission to use that model. Paste the key without a Bearer prefix. |
| HTTP 402 or 429 | Check the provider's available credit, usage limits and rate limits. Wait before retrying a rate-limited request. |
| Astra is missing | Choose OpenAI or OpenRouter. For OpenRouter, refresh **Check API** and verify that the current vision catalog includes `openai/gpt-6.3-astra`. |
| ChatGPT sign-in unavailable | Check `where.exe codex`, restart the app and ensure the tested CLI version is on PATH. Use the sign-in button in this app even if another Codex client is signed in. |
| No voice or transcript | Run **Test mic** and check Windows permissions and default devices. For local transcription, check that whisper-server is running. For GPT-Live or Realtime, check OpenAI API billing and model access. |
| Window missing or task stopped after switching apps | Return to the intended Windows desktop, reopen the selector and select the window again. Verify the display. UAC and elevated windows can block input. |
| Work is unavailable during a voice call | Finish any open review or active task first. Screen tasks require a desktop provider selected before the call. In Demo mode, try an exact shortcut. |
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
