# Security

Voice-control-agent can see a monitor and send mouse and keyboard input to the foreground desktop. Use an ordinary, unlocked account and supervise live tasks.

## Reporting a vulnerability

Please contact the maintainers privately. Use [private vulnerability reporting](https://github.com/aievolutionpl/Voice-control-agent/security/advisories/new) if enabled. Keep keys, screenshots, logs and reproduction details out of public issues.

## Windows controls

- The desktop starts in offline demo mode. A preview with a real provider sends screen data but simulates input. Live control requires a separate selection and confirmation. The CLI uses dry-run unless explicitly started with `--live`.
- Press **Esc twice within one second** to stop a task. Live control requires the input monitor. Physical input interrupts it outside consent prompts. Stopping cannot undo completed actions or recall data already sent.
- Review confirmation dialogs. Approval expires after 60 seconds. Changing the active target while confirming can abort a run. Some high-risk actions are blocked or flagged by local rules. Assume that the agent can still click the wrong target or follow a malicious instruction displayed on screen.
- The display selector limits capture. Keyboard shortcuts can affect other apps and displays. Windows has no per-app capture exclusion here. Close sensitive windows first. Avoid elevated windows and the UAC desktop.
- The Windows MCP session simulates input. Only connect trusted clients. Observations return screenshots and clients may request model calls. Prefer stdio and a trusted working directory.

## Data flow

- Model requests can include screenshots and task text even in dry-run. Remote decision checks can share additional context and screenshots with another provider. Dictation sends audio for transcription. Choose a local vision server, local decisions and typed input to keep model work on your PC.
- The OpenRouter connection test fetches model metadata and, if a key is present, validates it. It sends no task or image.
- Keys typed in the desktop app stay in process memory. Environment keys are read at runtime. Check `FREEFALL_*_BASE_URL` overrides and the CLI's `freefall.toml` before using a key. Only enter credentials for a server you trust. Keep secrets out of tasks, screenshots and command lines.
- Desktop run logs in `%USERPROFILE%\.freefall\runs`, the task database in `%USERPROFILE%\.freefall\tasks.sqlite` and CLI logs under `runs/` can contain task text, typed input and provider output. Keep these files private and review them before sharing. The application adds no analytics service.

On macOS, grant Screen Recording, Accessibility and Input Monitoring only to the intended app or terminal. The Swift app and its operating modes are covered in the [upstream guide](https://github.com/walidboulanouar/freefall/tree/dc2e9f4).
