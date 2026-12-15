![Voice-control-agent surrounded by a team of little cursor agents](assets/voice-control-agent.png)

[![Windows build and tests](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml/badge.svg?branch=main)](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml)
[![License MIT](https://img.shields.io/badge/license-MIT-3264de)](LICENSE)
**[Instrukcja po polsku](WINDOWS.md)** · [Connect an agent](#connect-an-agent-over-mcp) · [Safety](SECURITY.md)

# Voice-control-agent

Tell your Windows PC what to do, by voice or text. A vision model reads the selected monitor and proposes mouse and keyboard actions. Preview them first. When you're ready, you can give the app control for one task.

**Windows 10 and 11 x64** · Portable ZIP · Polish desktop interface · English command log

## Try it in a minute

1. Open [Windows builds](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml?query=branch%3Amain). Choose a successful **main** run and download **Voice-control-agent-Windows-x64** under **Artifacts**. GitHub requires sign-in.
2. Extract the download and the ZIP inside. Keep `runtime` next to **Voice-control-agent.exe**. This preview is unsigned. No Python installation or admin rights are required.
3. Launch the EXE and click **Uruchom demo**. It captures your screen locally, then simulates a fixed sequence of actions. No API key, network call or real input is involved.
4. To try a model, open a blank Notepad window, choose a provider and enter *Type “Hello” in Notepad without saving.* Click **Pokaż plan**. The app minimizes while the model works.

> **Screen privacy** — Outside the offline demo, even a preview sends the task and the entire selected monitor to your configured model. Close private windows first. Remote providers may charge for requests.

<details>
<summary>Desktop preview · completed offline demo</summary>

![Polish desktop interface showing the simulated move, click and typing commands](assets/windows-demo.png)

</details>

## Choose a model

| Desktop option | How to connect |
| --- | --- |
| **OpenRouter** | Enter an [OpenRouter key](https://openrouter.ai/keys) or set `OPENROUTER_API_KEY`. Click **Sprawdź API** and choose a vision model. The starting model is `google/gemini-3.1-flash-lite`. |
| **OpenAI**, **Google Gemini**, **Anthropic** | Enter a provider key and the ID of an image-capable model available to your account. |
| **Ollama**, **LM Studio** | Start the local server, load a vision model and enter its exact ID. For example, use `gemma3` with Ollama. |
| **Własny agent** | Use a trusted OpenAI-compatible Chat Completions server. Enter the model ID, the API base URL such as `http://localhost:8000/v1` and an optional dedicated key. Remote URLs require HTTPS. |

**Sprawdź API** checks the OpenRouter key, when supplied, and lists models accepting images and text. It sends no prompt or screenshot. A listed model may still require credits or additional access. Use **Pokaż plan** to test a real request.

**Dictation** transcribes one utterance after confirmation. Review the text before starting. With OpenRouter, **Dyktuj · OpenRouter** uses the same key and [Scribe v2](https://openrouter.ai/elevenlabs/scribe-v2) for speech. Other providers show **Dyktuj · OpenAI**, which requires an OpenAI key. Transcription can incur a separate charge. For local-only use, type your task, choose a local model and leave decision checks on **Lokalnie**.

A custom server receives the system instructions, task and a JPEG through `POST /chat/completions`. It must accept image data URLs and return the requested command lines as text. Both streamed SSE and complete Chat Completions JSON responses are supported. See the [command format](src/freefall/brain/prompt.py).

## Decide how much control to give

In **Ocena decyzji**, choose how to assess actions. Local rules run first. **Lokalnie** is the desktop default and needs no extra API. **JF · TypeSafe Jev** uses a separate key (`TYPESAFE_API_KEY`) and can send images to TypeSafe. **Model agenta** asks the selected model for a structured decision and may incur extra charges.

To let the agent act, select **Steruj myszą i klawiaturą**, click **Wykonaj** and confirm. One task controls the foreground desktop at a time. Live control resets after each start. The model plans again for the current screen, so actions may differ from the preview.

**Press Esc twice within one second to stop.** Moving the mouse or pressing a key also interrupts live control outside confirmation dialogs. Review each prompt carefully. Automated checks can miss mistakes and malicious instructions on screen.

## Connect an agent over MCP

The bundled [MCP server](src/freefall/mcp/__init__.py) works over stdio. On Windows it runs an independent **dry-run** session. Your agent can inspect a screen and test plans. Live mouse and keyboard control stays in the desktop app and CLI.

For Codex, add this block to `~/.codex/config.toml`. Adjust both paths to the extracted folder containing the EXE. Provide the key in the parent environment and restart the client.

```toml
[mcp_servers.voice-control-agent]
command = 'C:\Voice-control-agent\runtime\python.exe'
args = ['-I', '-m', 'freefall.cli', 'mcp']
cwd = 'C:\Voice-control-agent'
env_vars = ['OPENROUTER_API_KEY']
env = { FREEFALL_PROVIDER = 'openrouter:google/gemini-3.1-flash-lite', FREEFALL_DECIDER = 'local' }
```

Try `freefall_tasks` first to check the connection. Only authorize `freefall_observe` if you want to share a screenshot with the calling client. Call `freefall_run_task` with `mode="dry-run"`, then poll `freefall_task_status` with the returned ID. The nine tool names retain the upstream prefix for compatibility.

## PowerShell

Run these commands from the extracted directory. The first two diagnose the desktop and OpenRouter. The last sends the selected screen to a model if your key is set.

```powershell
.\runtime\python.exe -I -m freefall.cli doctor
.\runtime\python.exe -I -m freefall.cli doctor --openrouter
.\runtime\python.exe -I -m freefall.cli run --provider openrouter:google/gemini-3.1-flash-lite --decider local --dry-run --text "Describe the active window"
```

For OpenRouter microphone input, replace `--text "Describe the active window"` with `--voice --stt openrouter:elevenlabs/scribe-v2`. CLI voice mode can transcribe partial speech while you talk. Use `run --help` for `--display`, `--decider jf` and `--live`. The CLI keeps the `freefall` module, tool names and `FREEFALL_*` environment settings for compatibility.

## What changed in screen capture

The capture loop reads fresh pixels, reuses work for identical screens and wakes the waiting agent as soon as a frame is available. The Windows desktop app can request an extra frame after an action so it sees the result sooner.

| Median frame processing time | Initial Windows port | Optimized |
| --- | ---: | ---: |
| 1080p, unchanged | 45.2 ms | 4.6 ms |
| 1080p, alternating | 47.8 ms | 37.0 ms |
| 4K, unchanged | 120.0 ms | 9.8 ms |
| 4K, alternating | 133.2 ms | 74.8 ms |

These are synthetic measurements on Linux with Python 3.12, 25 samples per case after three warm-ups. They cover processing an MSS-style buffer at a 1280 px maximum edge and encoding retained frames. Windows screen acquisition, network latency and model inference are excluded. [Run the benchmark](scripts/bench_capture.py) with `python scripts/bench_capture.py` in an installed checkout.

## Build and contribute

[Windows setup and build instructions](WINDOWS.md) · [Contributing](CONTRIBUTING.md) · [Security and data storage](SECURITY.md)

Windows CI runs offline tests, builds the portable package, exercises the extracted demo with a synthetic screen and opens and closes the EXE. It never drives a real user's desktop or makes paid model requests.

This is a Windows-focused fork of [Freefall](https://github.com/walidboulanouar/freefall) by Walid Boulanouar and contributors, distributed under the [MIT license](LICENSE). The original Swift app retains its Freefall name. See the [upstream macOS guide](https://github.com/walidboulanouar/freefall/tree/dc2e9f4) for its overlay, Background mode and continuous voice sessions.
