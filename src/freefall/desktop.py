"""Small Windows desktop client. Tk stays on the main thread, one task at a time."""
from __future__ import annotations

import asyncio
import queue
import sys
import threading
import time
import tkinter as tk
from contextlib import aclosing
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from .cli import _run_async, _vendor_has_key, build_parser
from .config import Config, split_spec
from .safety import KillSwitch

MODELS = {
    "Demo offline": "fake:demo",
    "OpenAI": "openai:gpt-4.1-mini",
    "OpenRouter": "openrouter:google/gemini-3.1-flash-lite",
    "Google Gemini": "gemini:gemini-3.1-flash-lite",
    "Anthropic": "anthropic:claude-haiku-4-5",
    "Ollama": "ollama:gemma3",
    "LM Studio": "lmstudio:local-model",
}


class DesktopConfig(Config):
    """The typed key is intentionally outside the dataclass fields and logs."""
    def __init__(self, spec: str, secret: str, display: int):
        super().__init__(provider=spec, decider="local", display=display,
                         runs_dir=str(Path.home() / ".freefall" / "runs"))
        self._secret = secret

    def api_key(self, vendor):
        if self._secret and vendor == split_spec(self.provider)[0]:
            return self._secret
        return super().api_key(vendor)


class Output:
    def __init__(self):
        self.events = queue.SimpleQueue()

    def write(self, text):
        # Keep the plan visible. Full diagnostics remain available in the CLI.
        line = text.partition("] ")[2] if text.startswith("[") else text
        if line.startswith(("  gate: allow", "  would post:", "  posted:", "step_done ", "turn ", "say: ")):
            return
        self.events.put(("log", line))

    def flush(self):
        pass


async def dictate(cfg: Config, stop: KillSwitch) -> str:
    """Capture a single utterance and let the user review it before running."""
    from .audio import make_stt, mic_chunks
    from .audio.vad import EnergyVAD
    from .providers._http import aclose_all

    vad = EnergyVAD()
    try:
        async with asyncio.timeout(30), aclosing(mic_chunks()) as chunks:
            async for data, rate in chunks:
                if stop.stopped:
                    return ""
                for event in vad.feed(data):
                    if event.kind == "end":
                        await chunks.aclose()
                        return await make_stt(cfg.stt, cfg).transcribe(event.pcm, rate)
    finally:
        await aclose_all()


class Desktop:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("Freefall  •  Windows")
        root.configure(background="#f3f5fa")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.output = Output()
        self.stop: KillSwitch | None = None
        self.closing = False
        self.status = tk.StringVar(value="Gotowy")
        self.vendor = tk.StringVar(value=next(iter(MODELS)))
        self.model = tk.StringVar()
        self.key = tk.StringVar()
        self.display = tk.StringVar()
        self.live = tk.BooleanVar()

        style = ttk.Style(root)
        style.theme_use("clam")
        ink, accent, bg = "#142442", "#2856cc", "#f3f5fa"
        style.configure(".", font=("Segoe UI", 10), background=bg, foreground=ink)
        style.configure("Title.TLabel", font=("Segoe UI", 20, "bold"))
        style.configure("Info.TLabel", foreground="#485e80", font=("Segoe UI", 9))
        style.configure("Status.TLabel", foreground=accent, font=("Segoe UI", 10, "bold"))
        style.configure("TButton", padding=(10, 7), borderwidth=0, background="#e1e7f2")
        style.configure("Run.TButton", background=accent, foreground="white", font=("Segoe UI", 10, "bold"))
        style.map("Run.TButton", background=[("disabled", "#cad3e5"), ("active", "#183c9b")])
        style.configure("TEntry", padding=6)
        style.configure("TCombobox", padding=6)
        style.map("TCombobox", fieldbackground=[("readonly", "white")])
        body = ttk.Frame(root, padding=(22, 14, 22, 18))
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(9, weight=1)
        ttk.Label(body, text="Freefall", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(body, textvariable=self.status, style="Status.TLabel").grid(row=0, column=1, columnspan=2, sticky="e")
        for col, label in enumerate(("Dostawca", "Model", "Ekran")):
            ttk.Label(body, text=label).grid(row=1, column=col, sticky="w", pady=(12, 4))
        self.choices = ttk.Combobox(body, state="readonly", values=list(MODELS), textvariable=self.vendor, width=15)
        self.choices.grid(row=2, column=0, sticky="ew", padx=(0, 10))
        self.choices.bind("<<ComboboxSelected>>", self.select)
        self.model_box = ttk.Entry(body, textvariable=self.model, width=31)
        self.model_box.grid(row=2, column=1, sticky="ew", padx=(0, 10))
        self.screens = ttk.Combobox(body, textvariable=self.display, state="readonly", width=16,
                                    values=self.screen_names())
        self.screens.current(0)
        self.screens.grid(row=2, column=2, sticky="ew")
        ttk.Label(body, text="Klucz API", style="Info.TLabel").grid(row=3, column=0, sticky="w", pady=9)
        self.key_box = ttk.Entry(body, textvariable=self.key, show="•")
        self.key_box.grid(row=3, column=1, sticky="ew", padx=(0, 10), pady=9)
        ttk.Label(body, text="Tylko w pamięci", style="Info.TLabel").grid(row=3, column=2, sticky="w")
        ttk.Label(body, text="Zadanie").grid(row=4, column=0, sticky="w")
        self.mic = ttk.Button(body, text="Dyktuj · OpenAI", command=lambda: self.start(voice=True))
        self.mic.grid(row=4, column=1, columnspan=2, sticky="e")
        self.task = tk.Text(body, height=3, width=50, font=("Segoe UI", 11), wrap="word", padx=10, pady=8,
                            foreground=ink, relief="flat", highlightthickness=1, highlightbackground="#becae0")
        self.task.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(6, 8))
        self.notice = ttk.Label(body, style="Info.TLabel", wraplength=560)
        self.notice.grid(row=6, column=0, columnspan=3, sticky="w")
        actions = ttk.Frame(body)
        actions.grid(row=7, column=0, columnspan=3, sticky="ew", pady=14)
        self.control = ttk.Checkbutton(actions, text="Steruj myszą i klawiaturą", variable=self.live,
                                       command=self.update_mode)
        self.control.pack(side="left")
        self.run = ttk.Button(actions, command=self.start, style="Run.TButton")
        self.run.pack(side="right")
        self.cancel = ttk.Button(actions, text="Zatrzymaj", command=self.cancel_task, state="disabled")
        self.cancel.pack(side="right", padx=8)
        ttk.Label(body, text="Przebieg").grid(row=8, column=0, sticky="w")
        ttk.Label(body, text="Esc × 2 zatrzymuje zadanie", style="Info.TLabel").grid(
            row=8, column=1, columnspan=2, sticky="e")
        self.log = ScrolledText(body, font=("Consolas", 9), width=65, height=8, wrap="word", relief="flat",
                                padx=10, pady=8, bg="#132039", fg="#d5e5ff", state="disabled")
        self.log.grid(row=9, column=0, columnspan=3, sticky="nsew", pady=(6, 0))
        self.task.insert("1.0", "Przesuń kursor, kliknij i wpisz tekst w symulacji.")
        self.select()
        self.append("Wybierz „Uruchom demo”, aby zobaczyć symulację bez klucza API.\n")
        root.after(60, self.poll)

    @staticmethod
    def screen_names():
        from .capture.displays import list_displays

        values = ["Pod kursorem"]
        try:
            values += [f"{i} · {d.width_pt:.0f}×{d.height_pt:.0f}" for i, d in enumerate(list_displays(), 1)]
        except Exception:
            pass  # The session reports the capture error if the screen stays unavailable.
        return values

    def update_mode(self):
        demo = self.vendor.get() == "Demo offline"
        self.run.configure(text="Uruchom demo" if demo else "Wykonaj" if self.live.get() else "Pokaż plan")

    def select(self, event=None):
        self.key.set("")
        if event is not None:
            self.task.configure(state="normal")
            if self.model.get() == "demo":
                self.task.delete("1.0", "end")
                self.task.insert("1.0", getattr(self, "previous_task", ""))
            elif self.vendor.get() == "Demo offline":
                self.previous_task = self.task.get("1.0", "end-1c")
                self.task.delete("1.0", "end")
                self.task.insert("1.0", "Przesuń kursor, kliknij i wpisz tekst w symulacji.")
        self.model.set(split_spec(MODELS[self.vendor.get()])[1])
        self.live.set(False)
        self.refresh()

    def refresh(self):
        vendor = split_spec(MODELS[self.vendor.get()])[0]
        demo, busy = vendor == "fake", self.stop is not None
        for widget in (self.choices, self.screens):
            widget.configure(state="disabled" if busy else "readonly")
        for widget in (self.model_box, self.control, self.task):
            widget.configure(state="disabled" if busy or demo else "normal")
        self.key_box.configure(state="disabled" if busy or demo or vendor in {"ollama", "lmstudio"} else "normal")
        self.mic.configure(state="disabled" if busy or demo else "normal")
        self.run.configure(state="disabled" if busy else "normal")
        self.cancel.configure(state="normal" if busy else "disabled")
        self.notice.configure(text="Demo symuluje kliknięcia i pisanie. Obraz ekranu zostaje na komputerze."
                              if demo else "Wybrany model otrzyma obraz całego ekranu i treść zadania także w trybie planowania.")
        self.update_mode()

    def append(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def start(self, voice=False):
        if self.stop:
            return
        vendor = split_spec(MODELS[self.vendor.get()])[0]
        spec = vendor + ":" + self.model.get().strip()
        cfg = DesktopConfig(spec, self.key.get().strip(), self.screens.current())
        task = "demo" if vendor == "fake" else self.task.get("1.0", "end").strip()
        live = self.live.get() and not voice
        if voice:
            if not cfg.api_key("openai"):
                messagebox.showinfo("Dyktowanie", "Podaj klucz w sekcji OpenAI lub ustaw OPENAI_API_KEY.")
                return
            if not messagebox.askokcancel("Dyktowanie", "Wysłać jedną wypowiedź do OpenAI? Po pauzie zobaczysz tekst zadania."):
                return
        else:
            if not task or not self.model.get().strip() or not _vendor_has_key(cfg, spec):
                messagebox.showinfo("Freefall", "Sprawdź nazwę modelu, treść zadania i klucz API dostawcy.")
                return
            if live and (vendor == "fake" or not messagebox.askyesno(
                "Freefall", "Zezwolić na sterowanie komputerem? Ruch myszy lub klawisz przerwie zadanie. "
                "Po zminimalizowaniu okna odczekaj chwilę.", default="no"
            )):
                return
        self.stop = KillSwitch()
        self.status.set("Słucham…" if voice else "Wykonywanie…" if live else "Symulacja…")
        self.live.set(False)
        self.refresh()
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        if not voice and vendor != "fake":
            self.root.iconify()
        threading.Thread(target=self.worker, args=(cfg, task, voice, live, self.stop), daemon=False).start()

    def worker(self, cfg, task, voice, live, stop):
        state = "Zakończono"
        try:
            if voice:
                text = asyncio.run(dictate(cfg, stop))
                if text and not stop.stopped:
                    self.output.events.put(("task", text))
                    state = "Sprawdź tekst"
                else:
                    state = "Brak tekstu"
            else:
                args = build_parser().parse_args(["run", "--live" if live else "--dry-run"])
                args.text = task
                cfg.dry_run = not live
                # Allow time for the desktop to restore focus after minimization.
                if cfg.provider != "fake:demo":
                    time.sleep(0.7)
                if not stop.stopped:
                    code = asyncio.run(_run_async(args, cfg, output=self.output, stop=stop))
                    if code:
                        state = "Sprawdź przebieg"
                    elif cfg.provider == "fake:demo":
                        self.output.write("Demo zakończone. Nie wysłano kliknięć ani tekstu do aplikacji.\n")
        except TimeoutError:
            state = "Przekroczono czas"
        except Exception as exc:
            self.output.write(f"{type(exc).__name__}: {exc}\n")
            state = "Błąd"
        finally:
            self.output.events.put(("end", "Zatrzymano" if stop.stopped else state))

    def poll(self):
        while not self.output.events.empty():
            kind, value = self.output.events.get()
            if kind == "end":
                self.stop = None
                if self.closing:
                    self.root.destroy()
                    return
                self.status.set(value)
                self.refresh()
                self.root.deiconify()
            elif kind == "task":
                self.task.configure(state="normal")
                self.task.delete("1.0", "end")
                self.task.insert("1.0", value)
            else:
                self.append(value)
        self.root.after(60, self.poll)

    def cancel_task(self):
        if self.stop:
            self.stop.trigger("Stop")
            self.status.set("Zatrzymywanie…")

    def close(self):
        if self.stop:
            self.closing = True
            self.cancel_task()
        else:
            self.root.destroy()


def main():
    if sys.platform == "win32":
        from .capture.windows import ensure_dpi_awareness
        ensure_dpi_awareness()
    root = tk.Tk()
    Desktop(root)
    root.mainloop()


if __name__ == "__main__":
    main()
