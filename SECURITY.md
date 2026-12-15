# Security

Voice-control-agent can see a monitor and send mouse and keyboard input to the foreground desktop. Use an ordinary, unlocked account and supervise live tasks.

## Reporting a vulnerability

Please contact the maintainers privately. Use [private vulnerability reporting](https://github.com/aievolutionpl/Voice-control-agent/security/advisories/new) if enabled. Keep keys, screenshots, logs and reproduction details out of public issues.

## Windows controls

- The first launch starts in offline demo mode. Saving preferences can change the provider on later launches. Live control is always off at startup. A preview with a real provider sends screen data but simulates input. Live control requires a separate selection and confirmation. The CLI uses dry-run unless explicitly started with `--live`. Its run command defaults to local checks unless configured otherwise.
- Press **Esc twice within one second** to stop a task. Live control requires the input monitor. Physical input interrupts it outside consent prompts. Stopping cannot undo completed actions or recall data already sent.
- Review confirmation dialogs. Approval expires after 60 seconds. Changing the active target while confirming can abort a run. Some high-risk actions are blocked or flagged by local rules. Assume that the agent can still click the wrong target or follow a malicious instruction displayed on screen.
- The display selector limits capture. Keyboard shortcuts can affect other apps and displays. Windows has no per-app capture exclusion here. Close sensitive windows first. Avoid elevated windows and the UAC desktop.
- The Windows MCP session simulates input. Only connect trusted clients. Observations return screenshots and clients may request model calls. Prefer stdio and a trusted working directory.

## Data flow

- Screen tasks send task text and selected-display images to your provider, even in preview. On Windows, optional native hints add control types and bounds. Screenshots can still contain passwords or private messages. TypeSafe Jev and agent-model action checks may share context and images. Local rules avoid a second model service.
- Exact shortcuts skip capture and model requests. **Suggest** can send non-exact text to Jev if enabled. **Team plan** sends text to the chosen provider for two reviews and a summary. Neither feature gives a model independent input privileges.
- **Check API** fetches OpenRouter metadata and validates a supplied key without a task or image. **Test vision** sends a generated sample to the selected provider. Model calls can incur charges. The OpenRouter threshold can stop later planner calls based on reported usage. It cannot cap total spending.
- **Dictate** and **Selected model** send audio to the configured transcription service. For local transcription choose whisper.cpp on a trusted loopback server. A remote chat model still receives the transcript. **OpenAI Realtime** streams audio directly to OpenAI, including for transcription. Conversation modes produce drafts for manual review and cannot run desktop tasks.
- Check `FREEFALL_*_BASE_URL` overrides, the CLI's `freefall.toml`, trusted executable paths and provider retention policies before using credentials. A custom endpoint receives screenshots and any dedicated key you enter. Keep secrets out of tasks and command lines.

## Local storage

- Keys entered in the UI stay in process memory. Environment keys are read at runtime. **Save settings** writes non-secret options to `%USERPROFILE%\.freefall\preferences.json`. Custom URLs, the dollar threshold and live permission are session-only.
- **ChatGPT via Codex** delegates sign-in to the official CLI. Protect its separate profile at `%USERPROFILE%\.voice-control-agent\codex`. The CLI manages account credentials and may write diagnostic data. Screen planning creates temporary JPEG files for the CLI and removes the temporary directory on normal exit. A crash can leave temporary files behind. [Sign out](WINDOWS.md#chatgpt-via-codex) before handing a machine to someone else.
- Opt-in task history stores up to 12 entries in `%USERPROFILE%\.freefall\recent-tasks.json`. The filter for obvious secrets is imperfect. **Clear history** only removes this list.
- Desktop logs in `%USERPROFILE%\.freefall\runs`, the task database in `%USERPROFILE%\.freefall\tasks.sqlite` and CLI logs under `runs/` can contain task text, typed input and provider output even with recent tasks disabled. Keep them private. The application adds no analytics service.

On macOS, grant Screen Recording, Accessibility and Input Monitoring only to the intended app or terminal. The Swift app and its operating modes are covered in the [upstream guide](https://github.com/walidboulanouar/freefall/tree/dc2e9f4).
