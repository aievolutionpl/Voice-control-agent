# Security

Voice-control-agent can see a monitor and send mouse and keyboard input to the foreground desktop. Use an ordinary, unlocked account and supervise live tasks.

## Reporting a vulnerability

Please contact the maintainers privately. Use [private vulnerability reporting](https://github.com/aievolutionpl/Voice-control-agent/security/advisories/new) if enabled. Keep keys, screenshots, logs and reproduction details out of public issues.

## Windows controls

- The first launch starts in offline demo mode. Saving preferences can change the provider on later launches. Live control is always off at startup. A preview with a real provider sends screen data but simulates input. Live control requires a separate selection and confirmation. The CLI uses dry-run unless explicitly started with `--live`. Its run command defaults to local checks unless configured otherwise.
- Press **Esc twice within one second** to stop a task. Live control requires the input monitor. Physical input interrupts it outside consent prompts. Stopping cannot undo completed actions or recall data already sent.
- Review confirmation dialogs. Approval expires after 60 seconds. Changing the active target while confirming can abort a run. Some high-risk actions are blocked or flagged by local rules. Assume that the agent can still click the wrong target or follow a malicious instruction displayed on screen.
- A Windows screen task captures the whole selected monitor. With automatic display selection and a pinned window, that window determines the monitor. Close sensitive windows first. Avoid elevated windows and the UAC desktop.
- The optional Windows target guard checks the foreground window handle and process ID before input and checks pointer targets. A focus change, including a separate app dialog, can stop work. This is a best-effort input guard. It cannot isolate documents, fields, browser tabs or the effects of an action within the app. Foreground mode and general shortcuts can affect other apps and displays.
- The Windows MCP session simulates input. Only connect trusted clients. Observations return screenshots and clients may request model calls. Prefer stdio and a trusted working directory.

## Data flow

- Screen tasks send task text and selected-display images to your provider, even in preview. On Windows, optional native hints add control types and bounds. Screenshots can still contain passwords or private messages. TypeSafe Jev and agent-model action checks may share context and images. Local rules avoid a second model service.
- Exact shortcuts skip capture and planner requests. **Suggest** can send non-exact text to Jev if enabled. With **Auto** and Jev enabled, eligible navigation requests can go to Jev for a routing decision before capture. **Team plan** sends text to the chosen provider for two reviews and a summary. Neither feature gives a model independent input privileges.
- **Check API** fetches OpenRouter metadata and validates a supplied key without a task or image. **Test vision** sends a generated sample to the selected provider. Model calls can incur charges. The OpenRouter threshold can stop later planner calls based on reported usage. It cannot cap total spending.
- **Test mic** computes levels locally. **Dictate** and **Selected model** send audio to the configured transcription service. For local transcription choose whisper.cpp on a trusted loopback server. A remote chat model still receives the transcript. **GPT-Live** and **OpenAI Realtime** stream audio to OpenAI. Muting stops mic forwarding. End the session to stop time-based billing.
- Windows calls start without screen sharing. **Share screen…** captures a single local preview. Only **Send once** submits that JPEG. Realtime receives it directly. For GPT-Live the named vision provider receives the image and OpenAI receives a descriptive summary, which may itself include private details. This can happen even with a local vision model. The planner spending threshold excludes these requests.
- Windows voice proposals are drafts. **Work…** allows one separately reviewed desktop job while the call continues. A screen task sends the request and full monitor images to the selected planner, including in preview. Live input requires a separate confirmation. GPT-Live and Realtime can receive fixed status reports and approved shortcut details. Never rely on voice recognition as the only stop mechanism.
- On macOS, GPT-Live is voice-only. Realtime and Gemini Live can see screen content and act under the chosen mode. **Use desktop model for complex tasks** allows that session to delegate work, including screen context, to the selected planner. Its provider may differ from the voice service. A selected app can have multiple windows containing sensitive content.
- Check `FREEFALL_*_BASE_URL` overrides, the CLI's `freefall.toml`, trusted executable paths and provider retention policies before using credentials. A custom endpoint receives screenshots and any dedicated key you enter. Keep secrets out of tasks and command lines.

## Local storage

- Keys entered in the UI stay in process memory. Environment keys are read at runtime. **Save settings** writes non-secret options to `%USERPROFILE%\.freefall\preferences.json`. Custom URLs, the dollar threshold and live permission are session-only.
- **ChatGPT via Codex** delegates sign-in to the official CLI. Protect its separate profile at `%USERPROFILE%\.voice-control-agent\codex`. The CLI manages account credentials and may write diagnostic data. Screen planning creates temporary JPEG files for the CLI and removes the temporary directory on normal exit. A crash can leave temporary files behind. [Sign out](WINDOWS.md#chatgpt-via-codex) before handing a machine to someone else.
- Opt-in task history stores up to 12 entries in `%USERPROFILE%\.freefall\recent-tasks.json`. The filter for obvious secrets is imperfect. **Clear history** only removes this list.
- Desktop logs in `%USERPROFILE%\.freefall\runs`, the task database in `%USERPROFILE%\.freefall\tasks.sqlite` and CLI logs under `runs/` can contain task text, typed input and provider output even with recent tasks disabled. Keep them private. The application adds no analytics service.

## macOS

Grant permissions only to the intended app or terminal. GPT-Live 1.1 uses a microphone-only session with manual draft review. Screen-aware Realtime and Gemini Live can send ongoing screen imagery, audio and context during an approved session, including in Dry-run. Start with Dry-run and supervise any live input. Double Esc requires Input Monitoring. Stop is also available from the menu bar.

The Swift client stores saved API keys in the login Keychain and passes them to the local server it starts. A separately running server has its own credentials and configuration. Keep server logs and task history private. See [macOS setup](README.md#macos-setup).
