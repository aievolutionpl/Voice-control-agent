![Voice-control-agent with a team of cursor agents](assets/voice-control-agent.png)

[![Windows build and tests](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml/badge.svg?branch=main)](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-3264de)](LICENSE)
[**Get the Windows build**](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml?query=branch%3Amain) · [Windows setup](WINDOWS.md) · [macOS setup](#macos-setup) · [Connect an agent](#connect-an-agent-over-mcp) · [Privacy](SECURITY.md)

# Voice-control-agent

**One voice. Many agents. One desktop.**

Talk to GPT-Live while you work. Say *Open File Explorer*, review Win+E and send it without leaving the call. For a longer request, turn your words into an editable task and preview the plan before giving the agent control.

**0.4.0** · Windows 10 and 11 x64 · macOS 14+ from source · English interface · English and Polish Windows shortcuts

## Try it in a minute

1. Sign in to GitHub, open the latest successful [Windows build on main](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml?query=branch%3Amain) and download **Voice-control-agent-Windows-x64** under **Artifacts**.
2. Extract the artifact and the ZIP inside. Open **Voice-control-agent.exe** with the `runtime` folder beside it. This preview is unsigned. Python is bundled.
3. In **Start**, try **Preview Win+E**. It sends no keys and takes no screenshot. Choose **Next → Test microphone** for a four-second local level check. Both work without an account.
4. Choose **Set up Talk** for speech or **Choose model** for desktop tasks. To see a simulated desktop task, select **Task → Demo offline → Run demo**. This example reads one display locally and never sends input.

<p align="center">
  <img src="assets/windows-start.png" width="48%" alt="The Windows setup guide with an animated waveform and three steps">
  <img src="assets/windows-live.png" width="48%" alt="Simulated GPT-Live conversation with captions and an explicit Win+E approval button">
</p>

*Windows setup and a simulated GPT-Live call. Choose Controls → Reduce motion to disable decorative animation.*

## macOS setup

With macOS 14 or later, Swift 6 Command Line Tools and Python 3.11+ or uv, run the following from a checkout. The installer builds the native menu bar client at `app/build/Freefall.app` and configures its local Python server.

```sh
scripts/install.sh --open
```

- **Set up voice only** starts the setup for GPT-Live 1.1. Grant microphone access and save your OpenAI API key in Keychain. Choose **Start conversation** in the menu bar. **Review draft** ends the conversation and copies the request into a dry-run task. This mode sends no screen images.
- For screen control, choose **GPT Realtime 2.1**, **Realtime 2.1 Mini** or **Gemini 4 Live** under **Settings → Voice**. Start in **Dry-run**. These sessions share audio and screen images after confirmation. Review Screen Recording, Accessibility and Input Monitoring permissions before enabling input.
- Use **Mute** to pause the mic or **Stop** to end the session. Double Esc needs Input Monitoring. The speed setting adjusts capture frequency on the next connection. Fast and Live skip the cursor animation before acting.

The remaining examples use the Windows panel. The Windows and macOS clients have separate controls and storage.

## Connect your first model

Open **Models** and pick one connection. Start with **Local rules** for action checks.

| Connection | What you need |
| --- | --- |
| **OpenRouter** | Enter an [OpenRouter key](https://openrouter.ai/keys) and choose **Check API**. Leave routing on **Auto** or choose **Custom** to pick a vision model from the catalog. The same key works for dictation. |
| **ChatGPT via Codex** | Install the [official Codex CLI](https://developers.openai.com/codex/cli/), then use **Sign in with ChatGPT** and **Check sign-in**. Requires a plan with Codex access. Leave the model at `default` to use your account's default. [Setup and sign-out](WINDOWS.md#chatgpt-via-codex). |
| **OpenAI**, **Google Gemini**, **Anthropic** | Enter a key from that provider. Choose a profile or specify an image-capable model ID available to your account. |
| **Ollama**, **LM Studio** | Start the local server with a vision model. Enter the loaded model ID, such as `gemma3` for Ollama. |
| **Custom agent** | Enter a trusted Chat Completions base URL such as `http://localhost:8000/v1`, a model ID and an optional dedicated key. Remote servers require HTTPS. [Protocol](WINDOWS.md#custom-agent). |

**Check API** fetches OpenRouter metadata and validates a supplied key. **Test vision** sends a generated color sample to your selected model and reports the response time. It uses one model call and can incur a charge. Neither check captures your desktop.

> [!IMPORTANT]
> **Preview plan** with a vision model shares the entire selected display and task with that model. Close private windows first. **Allow input once** grants control for one new run. The agent reads the current screen again, so its actions may differ from a preview.

Try opening a blank Notepad window. In **Task**, choose its display, type *Type “Hello” in the empty document and leave it unsaved*, then select **Preview plan**. Review **Activity** before enabling input.

## How the app picks a model

Exact shortcuts run locally. For other desktop requests, **Auto** uses the task wording to select one model before screen analysis. The choice appears below your task and stays within your provider. Use a fixed profile for predictable behavior or **Custom** to pin an exact ID.

| Profile | Typical request | OpenAI and OpenRouter default |
| --- | --- | --- |
| **Fast** | “Scroll down.” Short navigation, image edge up to 1,024 px. | `gpt-6-luna` |
| **Balanced** | “Read the status message in this window.” Everyday desktop work. | `gpt-6.1-terra` |
| **Precision** | “Compare the last two columns in this spreadsheet.” Multi-step or sensitive tasks. | `gpt-6.2-sol` |

OpenRouter uses the `openai/` prefix. [See the routing rules and Gemini and Anthropic presets](src/freefall/routing.py). These are recommendations based on the task, with no claim of a benchmark winner. Availability and price depend on your account.

The Windows client skips unchanged frames, briefly increases capture frequency after input and can include native control positions to guide the model. **Controls** lets you tune capture rate, image size, time and turn limits. For small labels, try a larger image before switching models.

### Quick actions and Jev

**Shortcuts** gives you 12 actions for browser tabs, search, File Explorer, Task View and arranging windows. An exact request like *Open a new tab* also takes this path in **Task** with a connected provider. It needs no screenshot or planning request.

- **Local rules** is the default. Exact matches and basic checks stay on the device.
- **TypeSafe Jev** uses `TYPESAFE_API_KEY` or the Jev field in **Models**. Under **Shortcuts → Suggest**, an ambiguous request can be sent as text for a choice among the 12 shortcuts. Review the selection before running it. During vision tasks, Jev checks can receive screenshots.
- **Agent model** asks your selected provider for structured decisions. It can add latency and cost.

**Team plan** selects two roles from Research, Browser, Office and Developer. They review the task in parallel. A supervisor merges their suggestions. All three calls use the selected model and text only. The team has no screen access or input control. Try the offline sample in Demo mode.

## Talk and stay in control

<p align="center">
  <img src="assets/windows-talk.png" width="48%" alt="Talk panel with GPT-Live, a microphone check and optional local transcription">
  <img src="assets/windows-shortcuts.png" width="48%" alt="Twelve Windows shortcuts with a local preview">
</p>

Open **Talk**, pick a mode and choose **Start conversation**. Both OpenAI voice modes require an OpenAI API key and separate API billing even if you use a ChatGPT subscription for Codex.

| Mode | How it works |
| --- | --- |
| **Dictate** | Speak once and edit the resulting task before starting. |
| **Talk → [GPT-Live 1.1](https://developers.openai.com/api/docs/guides/live/)** | Speak and listen at the same time. A separate vision model can describe a reviewed screenshot while you keep talking. Billed by session duration, including muted time. |
| **Talk → [OpenAI Realtime](https://developers.openai.com/api/docs/guides/realtime/)** | Choose 2.1 or Mini. Interrupt by speaking. Use Natural, Fast or Patient turn detection. Audio and transcription use API billing. |
| **Talk → Selected model** | Speak in turns with your chosen provider. Windows reads replies aloud. The microphone pauses during playback. Use OpenRouter transcription, an OpenAI API key or [local whisper.cpp](WINDOWS.md#local-transcription). |

**Share screen…** previews a single image locally. Review it before clicking **Send once**. GPT-Live uses the vision provider from Models and receives a text description. Realtime receives the approved image directly. Each image analysis may incur a separate charge. Selecting a monitor never starts continuous sharing on Windows.

<img src="assets/windows-mini.png" width="390" alt="Mini panel during a simulated call showing a caption and a shortcut to approve">

**Mini** keeps captions and call controls above other windows. When a phrase matches a supported shortcut, review the exact keys and confirm before sending them. **End & review** stops the mic and opens an editable draft for longer tasks. In the focused panel, Ctrl+M toggles mute and Ctrl+Shift+Space toggles Mini.

**Press Esc twice within one second to stop desktop actions.** During live control, moving the mouse or pressing a key also interrupts input outside confirmation dialogs. Enable **Ask before every pointer or keyboard action** for closer supervision. A display selection limits capture. Keyboard shortcuts can still affect any foreground window.

For OpenRouter, set a planner spending threshold in **Controls**. The app stops before the next planner request when reported cost reaches the threshold or cost data is missing. A single call can exceed it. Other services, speech, team planning and decision checks are billed separately.

**Save settings** keeps preferences on this PC. Keys entered in the app, custom URLs, live consent and the spending threshold stay session-only. Optional recent tasks are separate from local run logs. See [data storage and security](SECURITY.md) before working with private information.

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
