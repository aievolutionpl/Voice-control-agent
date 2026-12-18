![Voice-control-agent with a team of cursor agents](assets/voice-control-agent.png)

[![Windows build and tests](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml/badge.svg?branch=main)](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-3264de)](LICENSE)
**v0.5.0** · Windows 10/11 x64 · macOS 14+

# Voice-control-agent

**Keep talking while your desktop agent works.**

Ask for a closer look at a Photoshop layer, step through a cut in CapCut, or compare two plans in your browser. Choose the window, review the request, then give the agent permission to act. You can keep talking, interrupt the task or just preview the plan.

[**Get the Windows build**](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml?query=branch%3Amain) · [How it works](#how-it-works) · [Skydive & AI Browser](#skydive-mode--ai-browser) · [Install](#start-on-windows) · [API Keys](#which-api-keys-do-i-need) · [MCP](#connect-an-agent-over-mcp) · [🇵🇱 Wersja polska](#wersja-polska) · [Security](SECURITY.md)

## How it works

Voice-control-agent pairs **live voice / text commands** with a **vision-guided desktop & browser loop** protected by local and model-assisted safety gates:

1. **Local Fast-Path First.** Before taking a screenshot or calling an AI model, the app matches your phrase against built-in and [custom workflows/shortcuts](#workflows-and-shortcuts) (both English and Polish). Exact shortcuts execute locally with zero vision API cost.
2. **Privacy-Masked Capture.** When a specific target window is chosen, **Controls → Mask other windows** (on by default) blacks out all pixels outside that window and its owned dialogs before encoding the frame.
3. **Streaming Planner (`Brain`) & Safety Gate.** The vision planner streams canonical commands (`click`, `double`, `drag`, `type`, `press`, `scroll`, `inspect`, Skydive overlay marks, and `web` browser ops). Every mutating action passes through `SafetyGate` (denying dangerous shell payloads, requiring approval for high-risk or `confirm_every` actions) before dispatch.
4. **Skydive Overlay, Live Steering & Browser Bridge.** You can watch click previews, see on-screen arrows/highlights in **Guide only (Tutor)** mode, steer the running agent mid-flight via **Skydive HUD**, or let the agent drive Chromium directly over loopback CDP.

<p align="center">
  <a href="assets/how-it-works.png"><img src="assets/how-it-works.png" width="780" alt="Windows workflow from Talk to Work. An exact shortcut uses local keys. A screen task uses monitor images. Preview simulates input, Run once requires confirmation, and pressing Esc twice stops the task."></a>
</p>

| What you ask | How the app handles it |
| --- | --- |
| “Next frame” with CapCut selected | Matched locally (`Right` arrow key). No screenshot or planner call is needed. |
| “Compare these plans” on a pricing page | Uses **AI Browser (CDP)** (`web inspect`, `web extract`, `web scroll_to`) or screen vision to read prices without brittle blind clicking. |
| “Show me where to export” (**Guide only**) | Draws click-through arrows, highlights, and labels directly on screen without clicking or typing. |

**Preview** simulates OS/browser mutations safely (while still letting read-only `web inspect`/`extract` inspect open CDP tabs if enabled). **Run once** asks for confirmation before allowing real input. Press **Esc twice within one second**, move the mouse, or press a key to interrupt live desktop work.

[Try a task during a call](#try-a-task-during-a-call) · [See how voice control works on macOS](#macos-setup)

## Skydive Mode & AI Browser

- **Skydive HUD (top-center floating pill):** Click **Skydive HUD** in the header (drag by its top bar, `Esc` to close). Issue a new task, **steer the running agent mid-flight** without stopping it, toggle **Guide only (Tutor)** or **Cursor spotlight**, trigger the **3-Agent Swarm** overlay, or switch **Action speed** (`Deliberate`, `Balanced`, `Fast`).
- **Always-Visible Cursor Spotlight & 3-Agent Swarm Cursors:** Tracks your live OS mouse cursor with a non-obstructive luminous Liquid Glass ring, coordinate badge, and animated click ripples (**Controls → Always show live mouse cursor spotlight**), alongside distinct animated cursors (`Planner`, `Browser`, `Verifier`) during agent actions.
- **Hands-Free Voice & Direct OS App Launcher:** Enable **Talk → Hands-free: auto-run task right after voice dictation** to speak and dispatch immediately. Built-in allowlisted `launch "app"` opens Chrome, Edge, Explorer, Notepad, Calculator, Settings, or VS Code cleanly (EN/PL voice phrases included) under `SafetyGate`.
- **Curated OpenRouter Computer-Use Catalog:** Pre-populated OpenRouter GUI models (`anthropic/claude-sonnet-5`, `anthropic/claude-opus-5`, `openai/gpt-5.4`, `bytedance/ui-tars-1.5-7b`, `qwen/qwen3-vl-32b-instruct`, and `:free` VL tiers) with crisp high-detail screenshot framing.
- **Native AI Browser (Chrome DevTools Protocol):** Click **AI Browser** to launch an isolated Chrome/Edge/Brave profile on loopback `127.0.0.1:9222` (configurable in **Controls**). The agent can list/switch/open/close tabs, navigate (`open`, `search`, `back`, `forward`, `reload`), read structured DOM elements/text (`web inspect`, `web extract`), and click/fill/scroll elements (`web click`, `web fill`, `web scroll_to`).
  - *Security:* Loopback-only (`127.0.0.1`/`localhost`), rejects `javascript:`/`file:`/`data:`, link-local/metadata IPs, and URL credentials, never reads or auto-fills `password` inputs, and gates mutating `web` commands through `SafetyGate`.
- **Productivity & Privacy Extras:** Optional encrypted key storage in **Windows Credential Manager**, global hotkeys (`Ctrl+Alt+D` dictate, `Ctrl+Alt+M` mute, `Ctrl+Alt+Space` mini), **Custom Workflows & Shortcuts** editor, SQLite **Task History** browser, live **Session token/cost summary**, and **EN / PL** UI translation.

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
# macOS (builds Freefall.app + .venv):
scripts/install.sh --open

# Linux / cross-platform zero-dep bootstrapper:
python3 scripts/setup.py --voice --doctor --launch
```

**First-run setup in the app:**
1. Check **Start → System readiness** to verify your displays, Chrome/Edge/Brave browser detection, and loaded API credentials at a glance.
2. Try **Start → Preview Win+E** and **Test microphone** locally with no account required, or click **AI Browser** to launch an isolated Chromium window for fast DOM-based web automation.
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
| Desktop work and turn-by-turn chat with one OpenRouter key | [OpenRouter key](https://openrouter.ai/keys) and credits | Paste `sk-or-…` under **Models → OpenRouter**: auto-verifies key, loads & filters 260+ vision/Computer-Use models (`Claude 5.5/Fable`, `GPT-5.4/6`, `Gemini 4`, `Grok 4.7`, `UI-TARS`, `Qwen3-VL`), and sets **Talk → Selected model** automatically. |
| GPT-Live or Realtime with an OpenRouter planner | Both keys | Enter OpenRouter in **Models** and OpenAI in **Talk** |
| Use a ChatGPT subscription for desktop planning | Eligible plan and [Codex CLI](https://developers.openai.com/codex/cli/) | **Models → ChatGPT via Codex → Sign in with ChatGPT → Check sign-in**. Leave the ID at `default`. [Guide](WINDOWS.md#chatgpt-via-codex) |
| Use a Claude Pro / Max subscription for desktop planning | Claude Pro/Max and [Claude Code CLI](https://code.claude.com/) | **Models → Claude via Claude Code → Sign in with Claude → Check sign-in** (uses `sonnet`/`opus`/`haiku` without API billing). |
| Gemini or Claude for screen tasks | [Google](https://aistudio.google.com/apikey) or [Anthropic](https://console.anthropic.com/settings/keys) API key | Choose that provider in **Models** and select a vision model |
| Local or self-hosted desktop planning | An image-capable model running locally, or a dedicated server key if required | Choose **Ollama**, **LM Studio** or [Custom agent](WINDOWS.md#custom-agent), or click **Detect local AI**. |
| Optional Jev decisions | `TYPESAFE_API_KEY` | **Models → Action checks → TypeSafe Jev** |

**ChatGPT subscriptions and OpenAI API billing are separate.** Check [OpenAI billing](https://platform.openai.com/settings/organization/billing/overview) before starting a voice session. GPT-Live bills for connected time, including time spent muted or reviewing a task. Realtime bills for audio and transcription. Stop the call when you finish.

**Check API** validates a supplied OpenRouter key and lists vision models. **Test vision** makes one potentially billable request with a generated color sample. It leaves your desktop private. If the model is unavailable, check your account access or choose **Custom** and an available vision model. **Save settings** leaves keys out of the preferences file unless Windows Credential Manager is explicitly enabled. See [keys and billing](WINDOWS.md#keys-and-billing) for environment variables and [local transcription](WINDOWS.md#local-transcription) for whisper.cpp.

## Try a task during a call

<p align="center">
  <img src="assets/windows-live.png" width="48%" alt="Talk shows a live caption, microphone controls and a proposed CapCut task">
  <img src="assets/windows-work.png" width="47%" alt="Work during a call opens an editable task with a window selector, Workflows menu, Astra model and separate Preview and Run once buttons">
</p>

*A simulated Windows call shows the same CapCut request in Talk and in the editable Work panel.*

1. Choose your desktop model in **Models** before starting the call. Settings lock during a conversation. Open a blank Notepad document. In **Talk**, choose **GPT-Live** or **OpenAI Realtime** and press **Start conversation**.
2. Say *“Type Hello in the blank document and leave it unsaved.”* Choose **Work…**, select the Notepad window and check the wording. You can also type a request here.
3. Choose **Preview** to see proposed actions in **Activity**. For the real edit, reopen **Work…**, verify the window and request, then choose **Run once** and confirm. The model plans again from the current screen.
4. The panel hides so it stays out of the capture. The microphone keeps its current setting. GPT-Live and Realtime can announce short status updates while the desktop worker runs. These updates exclude screenshots and task output. Read **Activity** for details when the panel returns.
5. Check the document. **Move the mouse, press a key or double-tap Esc** to interrupt live work outside an approval dialog. You can also say *“stop working”* or *“przerwij”*. Recognition can lag or miss speech, especially with a muted mic. Stopping cannot undo earlier inputs.

<img src="assets/windows-mini.png" width="390" alt="Mini panel with waveform, caption, Work, Mute and Stop">

**Mini** keeps the controls compact. In the focused panel, `Ctrl+M` toggles mute and `Ctrl+Shift+Space` toggles Mini. **End & review** closes the call and moves the latest request to **Task**. **Share screen…** is separate from desktop work: it lets you review one image and click **Send once**.

## Workflows and shortcuts

<p align="center">
  <img src="assets/windows-task.png" width="48%" alt="Task with a window picker, editable Photoshop request and Allow input once turned off">
  <img src="assets/windows-shortcuts.png" width="48%" alt="Twelve local Windows shortcuts with a preview option">
</p>

Open the app and select its window in **Task** or **Work…**. **Workflows** offers editable drafts, app-specific shortcuts, and custom user-defined workflows/shortcuts (**Manage workflows…**). In **Task**, choose **Preview plan** first. Enable **Allow input once** only when ready. For an exact shortcut, the app shows the key combination and skips screen capture and planner calls.

| Window | Example workflow | Local shortcut in English / Polish |
| --- | --- | --- |
| CapCut | **Prepare captions** sets Polish and stops before generation. **Trim the intro** asks for a project copy. | *Next frame* / *Następna klatka* → Right |
| Photoshop | **Lift brightness** requests a +10 adjustment layer and leaves the document unsaved. | *Fit on screen* / *Dopasuj do ekranu* → Ctrl+0 |
| Chrome, Edge, Firefox or Brave | **Compare plans** asks for visible prices, billing intervals and limits. | *Reset zoom* / *Przywróć domyślne powiększenie* → Ctrl+0 |
| Other windows | **Explain this view**, **Find a setting** or **Read the status** | Use **Shortcuts** or **Manage workflows…** to bind custom app prompts/chords. |

These examples use the visible interface and default keyboard mappings. Start with a project copy. See [all built-in drafts and app-specific shortcuts](src/freefall/app_profiles.py) and [custom profile rules](src/freefall/custom_profiles.py).

**On Windows, selecting a window limits input and masks the rest of the monitor by default.** With the default display setting, a selected window determines the monitor, its handle and process are checked before every input, and **Controls → Mask other windows** blacks out other applications. With **Any app · foreground**, the full monitor is shared and keyboard commands can affect other windows.

## How the agent decides

- **Desktop model.** The planner receives a request and current screen images (plus active CDP browser tab state when connected), proposes actions, and detects stalls if repeated inputs produce no visual change. Increase image resolution in **Controls** for small UI labels.
- **Model choice.** **Auto** routes short navigation to Fast, everyday work to Balanced, and complex, creative-editor (`CapCut`/`Photoshop`), or sensitive requests to Precision. Use **Custom** for an exact ID. [Routing rules](src/freefall/routing.py)
- **Action checks.** Local rules are the default. Optional **TypeSafe Jev** can suggest a shortcut, assess actions and see task text or images. **Agent model** uses your planner for structured checks.
- **Team plan.** Two reviewers work in parallel and a third call combines their suggestions. All three use text only. They cannot click or type.

### Use GPT-6.3 Astra

In **Models**, choose **OpenAI** or **OpenRouter**, then set **Routing → Astra**. Choose **Test vision** before sharing your screen. [GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra/) is an explicit choice for desktop planning. **Auto never selects it.** Your voice model stays separate.

| Profile | OpenAI | OpenRouter |
| --- | --- | --- |
| Fast | `gpt-6-luna` | `openai/gpt-6-luna` |
| Balanced | `gpt-6.1-terra` | `openai/gpt-6.1-terra` |
| Precision | `gpt-6.2-sol` | `openai/gpt-6.2-sol` |
| Astra | `gpt-6.3-astra` | `openai/gpt-6.3-astra` |

In **Controls**, set a time limit, turn limit, **Action speed**, **Browser CDP port**, per-action confirmation, or an OpenRouter planner spending threshold. [Read the Windows guide](WINDOWS.md) for troubleshooting and [Security](SECURITY.md) for local logs and data sharing.

## macOS setup

Install Swift 6 Command Line Tools and Python 3.11+ or uv on macOS 14 or later. In Terminal, run:

```sh
git clone https://github.com/aievolutionpl/Voice-control-agent.git
cd Voice-control-agent
scripts/install.sh --open
```

The installer builds the native menu bar client at `app/build/Freefall.app` and configures the local Python server. Review Screen Recording, Accessibility, and Input Monitoring permissions before enabling control.

## Connect an agent over MCP

The bundled [MCP server](src/freefall/mcp/__init__.py) uses stdio. On Windows it runs an independent dry-run session. An external client can request observations and simulate tasks. Live input remains in the desktop app and CLI.

```toml
[mcp_servers.voice-control-agent]
command = 'C:\Voice-control-agent\runtime\python.exe'
args = ['-I', '-m', 'freefall.cli', 'mcp']
cwd = 'C:\Voice-control-agent'
env_vars = ['OPENROUTER_API_KEY']
env = { FREEFALL_PROVIDER = 'openrouter:openai/gpt-6.1-terra', FREEFALL_DECIDER = 'local' }
```

## PowerShell / CLI

```powershell
.\runtime\python.exe -I -m freefall.cli doctor
.\runtime\python.exe -I -m freefall.cli doctor --openrouter
.\runtime\python.exe -I -m freefall.cli run --provider openrouter:openai/gpt-6.1-terra --profile auto --decider local --windows-hints --dry-run --text "Describe the active window"
.\runtime\python.exe -I -m freefall.cli run --provider openai:gpt-6.1-terra --guide-only --speed deliberate --cdp-port 9222 --live --text "Show me where to export"
```

---

<a id="wersja-polska"></a>
## 🇵🇱 Wersja polska — Działanie i instalacja agenta

### Jak działa agent (`Voice-control-agent`)
Agent łączy **sterowanie głosowe i tekstowe** z **pętlą wizyjną pulpitu (w stylu OpenAI Skydive)** oraz **natywną obsługą przeglądarki przez Chrome DevTools Protocol (CDP)**:

1. **Lokalne skróty bez kosztów API:** zanim aplikacja wykona zrzut ekranu lub wyśle zapytanie do modelu AI, sprawdza pełną frazę w bazie wbudowanych i własnych skrótów (EN/PL). Zgodne komendy (np. *„Następna klatka”*, *„Otwórz Eksplorator”*) działają lokalnie.
2. **Prywatność i maskowanie okien (Windows):** po wybraniu konkretnego okna docelowego aplikacja domyślnie **zamalowuje na czarno wszystko poza wybranym oknem i jego oknami dialogowymi** (opcja w *Opcje → Maskuj inne okna*), zanim obraz trafi do modelu.
3. **Pętla planisty (`Brain`) i bramka bezpieczeństwa (`SafetyGate`):**
   - Model strumieniuje atomowe polecenia: `click`, `double`, `drag`, `type`, `press`, `scroll`, `inspect`, polecenia nakładki Skydive (`highlight`, `arrow`, `annotate`, `clear_marks`) oraz polecenia przeglądarkowe `web`.
   - `SafetyGate` blokuje niebezpieczne komendy powłoki, wymaga potwierdzenia dla ryzykownych akcji (np. zamykanie kart, akcje wrażliwe) oraz zatrzymuje pracę po podwójnym naciśnięciu `Esc`, ruchu myszą lub komendzie głosowej *„przerwij”* / *„stop working”*.
4. **Tryb Skydive (nakładka, HUD, sterowanie w locie i tryb Tutor):**
   - **Skydive HUD:** pływający pasek u góry ekranu (można go przeciągać za górną belkę i zamknąć `Esc`), który pozwala **korygować agenta na żywo w trakcie pracy** (`Go / Steer`), bez przerywania sesji.
   - **Tylko wskazówki (`Guide only / Tutor`):** agent rysuje na przezroczystej, przepuszczającej kliknięcia nakładce ramki, strzałki i etykiety, blokując jednocześnie wszelkie kliknięcia i wpisywanie na OS i w przeglądarce.
   - **Tempo akcji (`Deliberate` / `Balanced` / `Fast`):** reguluje szybkość przeciągania, opóźnienia kliknięć i wyświetla bursztynowy podgląd celu kliknięcia (`click_preview`) w trybie podglądu i `Deliberate`.
5. **Podświetlenie kursora na żywo i Rój 3 agentów:** Opcja **Zawsze pokazuj podświetlenie myszki** w **Opcjach** i **Skydive HUD** otacza prawdziwy kursor subtelnym pierścieniem ze współrzędnymi i falą kliknięcia, a w trakcie pracy agenta pokazuje 3 animowane kursory (`Planner`, `Browser`, `Verifier`) oraz pływającą ikonkę statusu w tle.
6. **Tryb głośnomówiący (*Hands-free*) i szybkie uruchamianie aplikacji:** W zakładce **Rozmowa** można włączyć automatyczne uruchamianie zadania zaraz po dyktowaniu głosowym, a polecenie `launch "app"` (oraz frazy typu *„otwórz Chrome”*, *„uruchom notatnik”*) otwiera dozwolone aplikacje pod kontrolą `SafetyGate`.
7. **Gotowe modele Computer Use w OpenRouter:** Domyślna lista modeli obejmuje m.in. `anthropic/claude-sonnet-5`, `anthropic/claude-opus-5`, `openai/gpt-5.4`, `bytedance/ui-tars-1.5-7b`, `qwen/qwen3-vl-32b-instruct` oraz darmowe modele `:free` z wysoką rozdzielczością zrzutów ekranu.
8. **Super obsługa przeglądarki (`AI Browser` + CDP):**
   - Przycisk **Przeglądarka AI (`AI Browser`)** uruchamia izolowany profil Chrome/Edge/Brave z debugowaniem na lokalnym porcie `127.0.0.1:9222`.
   - Agent może zarządzać kartami (`tabs`, `new_tab`, `tab`, `close_tab`), nawigować (`open`, `search`, `back`, `forward`, `reload`), odczytywać strukturę DOM (`inspect`, `extract`) oraz klikać, wypełniać pola i przewijać po nazwie elementu (`click`, `fill`, `scroll_to`).
   - Ze względów bezpieczeństwa połączenia CDP działają wyłącznie na `localhost`/`127.0.0.1`, blokowane są schematy `javascript:`/`file:`/`data:`, adresy metadanych/link-local i poświadczenia w URL, a pola `password` nie są nigdy odczytywane ani automatycznie wypełniane.

### Instalacja krok po kroku

#### Metoda 1 — Gotowa paczka Windows ZIP (bez instalowania Pythona)
1. Pobierz najnowszy artefakt **`Voice-control-agent-Windows-x64`** z [zakładki Actions (Windows CI)](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml?query=branch%3Amain).
2. Rozpakuj archiwum i uruchom **`Voice-control-agent.exe`** (folder `runtime` musi pozostać obok pliku `.exe`).

#### Metoda 2 — Instalacja ze źródeł jednym poleceniem
Wymagany jest Python 3.11+ (lub menedżer `uv`). Wszystkie zależności instalują się lokalnie w `.venv`:

- **Windows (PowerShell):**
  ```powershell
  git clone https://github.com/aievolutionpl/Voice-control-agent.git
  cd Voice-control-agent
  powershell -ExecutionPolicy Bypass -File scripts/install.ps1 -Voice -Shortcut -Launch
  ```
  *(Flagi: `-Voice` instaluje obsługę mikrofonu, `-Shortcut` tworzy skrót na Pulpicie, `-Doctor` uruchamia diagnostykę, `-Launch` od razu otwiera aplikację.)*

- **macOS:**
  ```sh
  git clone https://github.com/aievolutionpl/Voice-control-agent.git
  cd Voice-control-agent
  scripts/install.sh --open
  ```

- **Linux lub uniwersalny instalator Pythona (`setup.py`):**
  ```sh
  git clone https://github.com/aievolutionpl/Voice-control-agent.git
  cd Voice-control-agent
  python3 scripts/setup.py --voice --doctor --launch
  ```

### Pierwsza konfiguracja i start
1. Uruchom diagnostykę z terminala (opcjonalnie): `.venv/bin/python -m freefall.cli doctor` (na Windows `.venv\Scripts\python.exe -m freefall.cli doctor`). Sprawdzi ekrany, Tkinter, klucze, lokalne serwery AI i obecność Chrome/Edge/Brave.
2. W aplikacji przejdź na zakładkę **Start** → sprawdź kartę **Gotowość systemu (`System readiness`)**, przetestuj lokalnie **Preview Win+E** oraz **Test mikrofonu** (nie wymaga kluczy API).
3. W zakładce **Modele**:
   - Wybierz dostawcę (`OpenAI`, `OpenRouter`, `Google Gemini`, `Anthropic`, `ChatGPT via Codex`, `Ollama`, `LM Studio` lub własny serwer).
   - Kliknij **Wczytaj klucze env** (`Load env keys`), jeśli masz klucze w zmiennych środowiskowych lub `~/.freefall/.env`, albo **Wykryj lokalne AI** (`Detect local AI`), aby automatycznie podpiąć Ollama / LM Studio.
   - Opcjonalnie włącz zapis kluczy w szyfrowanym **Menedżerze poświadczeń Windows**.
4. W zakładce **Opcje (`Controls`)** możesz przełączyć język interfejsu (**English / Polski**), włączyć **globalne skróty** (`Ctrl+Alt+D` dyktowanie, `Ctrl+Alt+M` wyciszenie, `Ctrl+Alt+Spacja` tryb Mini), ustawić port CDP, limity kosztów OpenRouter oraz przeglądać **Historię zadań** i **Własne akcje/skróty**.

---

[More CLI examples](WINDOWS.md#command-line) · [Build from source](WINDOWS.md#build-from-source) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

Windows CI runs offline tests, builds the portable ZIP, exercises the extracted app with synthetic inputs and opens and closes the launcher. Tests use simulated providers and audio. You can also [benchmark local frame processing](scripts/bench_capture.py) with `python scripts/bench_capture.py` in an installed checkout.

Voice-control-agent is a fork of [Freefall](https://github.com/walidboulanouar/freefall) by Walid Boulanouar and contributors, distributed under the [MIT license](LICENSE). The Python module and Swift bundle filename retain their upstream names for compatibility.
