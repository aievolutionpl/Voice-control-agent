![Voice-control-agent with a team of cursor agents](assets/voice-control-agent.png)

[![Windows build and tests](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml/badge.svg?branch=main)](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-3264de)](LICENSE)
**v0.5.0** · Windows 10/11 x64 · macOS 14+

# Voice-control-agent

**Keep talking while your desktop agent works.**

Ask for a closer look at a Photoshop layer, step through a cut in CapCut, or compare two plans in your browser. Choose the window, review the request, then give the agent permission to act. You can keep talking, interrupt the task or just preview the plan.

[**Get the Windows build**](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml?query=branch%3Amain) · [How it works](#how-it-works) · [Install on macOS](#macos-setup) · [Which API keys do I need?](#which-api-keys-do-i-need) · [Connect an agent](#connect-an-agent-over-mcp) · [Security](SECURITY.md)

## How it works

On Windows, **Talk** handles the conversation. Click **Work…** to copy the latest request into an editable draft. Pick a window and check the wording. You can keep talking without changing that draft.

<p align="center">
  <a href="assets/how-it-works.png"><img src="assets/how-it-works.png" width="780" alt="Windows workflow from Talk to Work. An exact shortcut uses local keys. A screen task uses monitor images. Preview simulates input, Run once requires confirmation, and pressing Esc twice stops the task."></a>
</p>

The app checks the complete request against its [supported shortcuts](#workflows-and-shortcuts) before asking a desktop model to plan anything.

| What you ask | How the app handles it |
| --- | --- |
| “Next frame” with CapCut selected | The app matches the phrase locally and shows the Right Arrow key. No screenshot or planner call is needed. The voice service still processes speech during a call. |
| “Compare these plans” on a pricing page | The [desktop model](#how-the-agent-decides) reads the request and the visible page. It can propose actions such as scrolling to see more prices. The app checks each action before sending input and can use fresh screen images to plan the next step. |

**Preview** can bring the selected window to the front, but it simulates clicks and typing. For a screen task, even a preview sends images of the **whole monitor** to your chosen model. Selecting a window limits where the agent can click or type. Close sensitive windows first.

**Run once** asks for confirmation before allowing real input. Check the result in the app, especially after a shortcut. Sending a key successfully doesn't tell you whether CapCut advanced a frame. Press **Esc twice within one second** to interrupt desktop work.

[Try a task during a call](#try-a-task-during-a-call) · [See how voice control works on macOS](#macos-setup)

## Start on Windows

**Option A — Portable ZIP (no Python install needed):**
1. Sign in to GitHub and open the latest successful [Windows build on main](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml?query=branch%3Amain). Download **Voice-control-agent-Windows-x64** under **Artifacts**.
2. Extract the download and run **Voice-control-agent.exe** with the **runtime** folder beside it.

**Option B — One-command install from source (Windows, macOS, or Linux):**
```powershell
# Windows (PowerShell) — installs .venv, voice support, Desktop shortcut, and launches UI:
powershell -ExecutionPolicy Bypass -File scripts/install.ps1 -Voice -Shortcut -Launch
```
```sh
# macOS / Linux (or cross-platform via setup.py):
scripts/install.sh --open
python3 scripts/setup.py --voice --doctor --launch
```

**First-run setup in the app:**
1. Check **Start → System readiness** to verify your displays, Chrome/Edge/Brave browser detection, and loaded API credentials at a glance.
2. Try **Start → Preview Win+E** and **Test microphone** locally with no account required, or click **AI Browser** to launch an isolated Chromium window for fast DOM-based web automation (`web inspect`, `web click`, `web fill`).
3. In **Models**, use **Load env keys** (reads keys from `$OPENAI_API_KEY` / `~/.freefall/.env`) or **Detect local AI** (auto-connects Ollama/LM Studio). Keys can optionally be stored encrypted in Windows Credential Manager.
4. Click **Skydive HUD** in the header for the draggable floating command bar with **live mid-flight steering**, **Guide only (Tutor)** visual highlights/arrows, and **Action speed** (`Deliberate` / `Balanced` / `Fast`).

<p align="center">
  <img src="assets/windows-start.png" width="48%" alt="First-run guide for shortcuts, sound and connecting a provider">
  <img src="assets/windows-models.png" width="48%" alt="OpenRouter in Models with Astra routing, local action checks, Check API and Test vision">
</p>

## Which API keys do I need?

You can use one provider for speech and another for desktop work. Start with **Local rules** for action checks. The following setup paths use the Windows interface.

| What you want | What you need | Where to set it up |
| --- | --- | --- |
| Local shortcuts, demo or mic check | No key | **Start** or **Shortcuts** |
| Live conversation and desktop tasks with one account | [OpenAI API key](https://platform.openai.com/api-keys) with billing and access to both models | **Models → OpenAI** shares the key with **Talk → GPT-Live** or **OpenAI Realtime** |
| Desktop work and turn-by-turn chat with one OpenRouter key | [OpenRouter key](https://openrouter.ai/keys) and credits | **Models → OpenRouter → Check API**, then **Talk → Selected model**. Windows reads replies aloud and pauses the mic during playback. |
| GPT-Live or Realtime with an OpenRouter planner | Both keys | Enter OpenRouter in **Models** and OpenAI in **Talk** |
| Use a ChatGPT subscription for desktop planning | Eligible plan and [Codex CLI](https://developers.openai.com/codex/cli/) | **Models → ChatGPT via Codex → Sign in with ChatGPT → Check sign-in**. Leave the ID at `default`. [Guide](WINDOWS.md#chatgpt-via-codex) |
| Gemini or Claude for screen tasks | [Google](https://aistudio.google.com/apikey) or [Anthropic](https://console.anthropic.com/settings/keys) API key | Choose that provider in **Models** and select a vision model |
| Local or self-hosted desktop planning | An image-capable model running locally, or a dedicated server key if required | Choose **Ollama**, **LM Studio** or [Custom agent](WINDOWS.md#custom-agent). Enter the loaded model ID and, for Custom, a trusted Chat Completions base URL. |
| Optional Jev decisions | `TYPESAFE_API_KEY` | **Models → Action checks → TypeSafe Jev** |

**ChatGPT subscriptions and OpenAI API billing are separate.** Check [OpenAI billing](https://platform.openai.com/settings/organization/billing/overview) before starting a voice session. GPT-Live bills for connected time, including time spent muted or reviewing a task. Realtime bills for audio and transcription. Stop the call when you finish.

**Check API** validates a supplied OpenRouter key and lists vision models. **Test vision** makes one potentially billable request with a generated color sample. It leaves your desktop private. If the model is unavailable, check your account access or choose **Custom** and an available vision model. **Save settings** leaves keys out of the preferences file. See [keys and billing](WINDOWS.md#keys-and-billing) for environment variables and [local transcription](WINDOWS.md#local-transcription) for whisper.cpp.

## Try a task during a call

<p align="center">
  <img src="assets/windows-live.png" width="48%" alt="Talk shows a live caption, microphone controls and a proposed CapCut task">
  <img src="assets/windows-work.png" width="47%" alt="Work during a call opens an editable task with a window selector, Workflows menu, Astra model and separate Preview and Run once buttons">
</p>

*A simulated Windows call shows the same CapCut request in Talk and in the editable Work panel.*

1. Choose your desktop model in **Models** before starting the call. Settings lock during a conversation. Open a blank Notepad document. In **Talk**, choose **GPT-Live** or **OpenAI Realtime** and press **Start conversation**.
2. Say *“Type Hello in the blank document and leave it unsaved.”* Choose **Work…**, select the Notepad window and check the wording. You can also type a request here.
3. Choose **Preview** to see proposed actions in **Activity**. The app sends the task and monitor images to the desktop model while simulating input. For the real edit, reopen **Work…**, verify the window and request, then choose **Run once** and confirm. The model plans again from the current screen.
4. The panel hides so it stays out of the capture. The microphone keeps its current setting. GPT-Live and Realtime can announce short status updates while the desktop worker runs. These updates exclude screenshots and task output. Read **Activity** for details when the panel returns.
5. Check the document. **Move the mouse, press a key or double-tap Esc** to interrupt live work outside an approval dialog. You can also say *“stop working”* or *“przerwij”*. Recognition can lag or miss speech, especially with a muted mic. Stopping cannot undo earlier inputs.

<img src="assets/windows-mini.png" width="390" alt="Mini panel with waveform, caption, Work, Mute and Stop">

**Mini** keeps the controls compact. In the focused panel, Ctrl+M toggles mute and Ctrl+Shift+Space toggles Mini. **End & review** closes the call and moves the latest request to **Task**. **Share screen…** is separate from desktop work. It lets you review one image and click **Send once**. Realtime gets the image directly. GPT-Live receives a description from your vision provider.

## Workflows and shortcuts

<p align="center">
  <img src="assets/windows-task.png" width="48%" alt="Task with a window picker, editable Photoshop request and Allow input once turned off">
  <img src="assets/windows-shortcuts.png" width="48%" alt="Twelve local Windows shortcuts with a preview option">
</p>

Open the app and select its window in **Task** or **Work…**. **Workflows** offers editable drafts and app-specific shortcuts. In **Task**, choose **Preview plan** first. Enable **Allow input once** only when ready. For an exact shortcut, the app shows the key combination and skips screen capture and planner calls. A connected voice service still processes speech.

| Window | Example workflow | Local shortcut in English / Polish |
| --- | --- | --- |
| CapCut | **Prepare captions** sets Polish and stops before generation. **Trim the intro** asks for a project copy. | *Next frame* / *Następna klatka* → Right |
| Photoshop | **Lift brightness** requests a +10 adjustment layer and leaves the document unsaved. | *Fit on screen* / *Dopasuj do ekranu* → Ctrl+0 |
| Chrome, Edge, Firefox or Brave | **Compare plans** asks for visible prices, billing intervals and limits. | *Reset zoom* / *Przywróć domyślne powiększenie* → Ctrl+0 |
| Other windows | **Explain this view**, **Find a setting** or **Read the status** | Use the **Shortcuts** tab for general Windows actions such as *Open File Explorer* → Win+E. |

These examples use the visible interface and default keyboard mappings. App versions, custom keymaps and the active tool or text field can change the result. Start with a project copy. The workflows need no Adobe or CapCut API keys. See [all 15 drafts and 11 app-specific shortcuts](src/freefall/app_profiles.py).

**On Windows, selecting a window limits input. A screen task still shares the full monitor.** Close sensitive windows first. With the default display setting, a selected window determines the monitor. The agent checks its handle and process, rejects out-of-window pointer targets and stops when focus moves away. A new dialog may therefore stop a task. With **Any app · foreground**, keyboard commands can affect other windows.

## How the agent decides

- **Desktop model.** The planner receives a request and current screen images, proposes actions and observes the screen as it works. Windows skips unchanged frames and briefly increases capture after live input. For small labels, increase the image size in **Controls**.
- **Model choice.** **Auto** routes short navigation to Fast, everyday work to Balanced and complex or sensitive requests to Precision. The choice stays within your provider. Use **Custom** for an exact ID. [Routing rules](src/freefall/routing.py)
- **Action checks.** Local rules are the default. Optional **TypeSafe Jev** can suggest a shortcut, assess actions and see task text or images. With Auto it gets up to 650 ms to identify a simple navigation request that can use Fast instead of Balanced. **Agent model** uses your planner for structured checks.
- **Team plan.** Two reviewers work in parallel and a third call combines their suggestions. All three use text only. They cannot click or type.

### Use GPT-6.3 Astra

In **Models**, choose **OpenAI** or **OpenRouter**, then set **Routing → Astra**. Choose **Test vision** before sharing your screen. [GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra/) is an explicit choice for desktop planning. **Auto never selects it.** Your voice model stays separate.

| Profile | OpenAI | OpenRouter |
| --- | --- | --- |
| Fast | `gpt-6-luna` | `openai/gpt-6-luna` |
| Balanced | `gpt-6.1-terra` | `openai/gpt-6.1-terra` |
| Precision | `gpt-6.2-sol` | `openai/gpt-6.2-sol` |
| Astra | `gpt-6.3-astra` | `openai/gpt-6.3-astra` |

In **Controls**, set a time limit, turn limit, per-action confirmation or an OpenRouter planner spending threshold. The cost check runs between requests. A single request can exceed the threshold. Audio, decisions and team planning have separate costs. [Read the Windows guide](WINDOWS.md) for troubleshooting and [Security](SECURITY.md) for local logs and data sharing.

## macOS setup

Install Swift 6 Command Line Tools and Python 3.11+ or uv on macOS 14 or later. In Terminal, run

```sh
git clone https://github.com/aievolutionpl/Voice-control-agent.git
cd Voice-control-agent
scripts/install.sh --open
```

The installer builds the native menu bar client at `app/build/Freefall.app` and configures the local Python server.

- Choose **Settings → Models → Presets** for OpenAI or OpenRouter, including Astra. Choose a running app from **Main display** and an editable draft under **Workflows**. Both choices reset to **Dry-run**.
- **GPT-Live 1.1** on Mac supports voice and **Review draft**. The call ends before the draft becomes a desktop task. Save an OpenAI API key in Keychain and grant microphone access.
- For simultaneous voice and screen control, select **GPT Realtime 2.1**, **Realtime 2.1 Mini** or **Gemini 4 Live**. Review screen and microphone sharing before connecting. **Use desktop model for complex tasks** is optional for each session and can involve a second provider.
- Review Screen Recording, Accessibility and Input Monitoring permissions before enabling control. Double Esc requires Input Monitoring. Choose **Stop** to end the session.

## Connect an agent over MCP

The bundled [MCP server](src/freefall/mcp/__init__.py) uses stdio. On Windows it runs an independent dry-run session. An external client can request observations and simulate tasks. Live input remains in the desktop app and CLI.

For Codex as an external client, add the following to `~/.codex/config.toml`. Adjust both paths to your extracted folder, set `OPENROUTER_API_KEY` in the parent environment and restart the client.

```toml
[mcp_servers.voice-control-agent]
command = 'C:\Voice-control-agent\runtime\python.exe'
args = ['-I', '-m', 'freefall.cli', 'mcp']
cwd = 'C:\Voice-control-agent'
env_vars = ['OPENROUTER_API_KEY']
env = { FREEFALL_PROVIDER = 'openrouter:openai/gpt-6.1-terra', FREEFALL_DECIDER = 'local' }
```

Try `freefall_tasks` first. Only authorize `freefall_observe` if you want to share a screenshot with that client. Call `freefall_run_task` with `mode="dry-run"`, then poll `freefall_task_status` using the returned ID. The nine tool names keep their upstream prefix for compatibility.

## PowerShell

From the extracted directory, run the first two commands for diagnostics. The last sends a desktop preview to OpenRouter and requires a funded account with model access.

```powershell
.\runtime\python.exe -I -m freefall.cli doctor
.\runtime\python.exe -I -m freefall.cli doctor --openrouter
.\runtime\python.exe -I -m freefall.cli run --provider openrouter:openai/gpt-6.1-terra --profile auto --decider local --windows-hints --dry-run --text "Describe the active window"
```

[More CLI examples](WINDOWS.md#command-line) · [Build from source](WINDOWS.md#build-from-source) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

Windows CI runs offline tests, builds the portable ZIP, exercises the extracted app with synthetic inputs and opens and closes the launcher. Tests use simulated providers and audio. You can also [benchmark local frame processing](scripts/bench_capture.py) with `python scripts/bench_capture.py` in an installed checkout.

Voice-control-agent is a fork of [Freefall](https://github.com/walidboulanouar/freefall) by Walid Boulanouar and contributors, distributed under the [MIT license](LICENSE). The Python module and Swift bundle filename retain their upstream names for compatibility.
