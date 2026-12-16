"""Windows call controls. Desktop operations always originate in a user click."""
from __future__ import annotations

import asyncio
import io
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from .quick_actions import ACTIONS, exact_action
from .voice_desktop import capture_once, send_shortcut, submit_image

CHAT = ("gpt_live", "realtime", "turn")


class CallControls:
    def __init__(self, desk):
        self.desk = desk
        self.active = None
        self.review = None
        self.hidden = False
        self.draft = ""

    def current(self, job):
        return self.desk.job is job and self.desk.stop is not None and not self.desk.stop.stopped

    def reset(self):
        if self.active is not None:
            self.active.work.cancel("Work panel closed")
        if self.review is not None:
            self.review.destroy()
            self.review = None
        self.active = None
        if self.hidden:
            self.desk.root.deiconify()
            self.hidden = False

    def work(self):
        from .workspace_ui import review_work
        job = self.desk.job
        if not job or job.kind not in CHAT or self.active or not self.current(job):
            return
        self.active = job
        self.desk.refresh()
        review_work(self, job)

    def _background(self, job, work, event):
        def worker():
            try:
                payload = work()
            except Exception:
                payload = None
            self.desk.output.events.put((event, (job, payload)))
        threading.Thread(target=worker, daemon=True).start()

    def _hide(self, job, work, event):
        desk = self.desk
        self.active = job
        self.hidden = True
        desk.refresh()
        desk.root.iconify()
        deadline = time.monotonic() + 2

        def wait():
            if not self.current(job) or job is not self.active:
                return
            if time.monotonic() > deadline:
                self.receive("side_done", job, "Could not hide the panel. Nothing was sent.")
            elif desk.root.winfo_viewable():
                desk.root.after(25, wait)
            else:
                self._background(job, work, event)

        desk.root.after(100, wait)

    def shortcut(self):
        desk = self.desk
        job, stop = desk.job, desk.stop
        action = exact_action(desk.last_proposal or desk.last_phrase)
        if not action or self.active or not job or job.kind not in CHAT or not self.current(job):
            return
        item = ACTIONS[action]
        ok = messagebox.askyesno("Allow one shortcut",
            f"{item.label}   ·   {item.shortcut}\n\nSend these keys once to the foreground desktop? "
            "Your microphone will stay in its current mode.", default="no")
        if not ok or not self.current(job) or action != exact_action(desk.last_proposal or desk.last_phrase):
            return
        self._hide(job, lambda: asyncio.run(send_shortcut(job, action, stop)), "side_done")

    def snapshot(self):
        desk = self.desk
        job = desk.job
        if not job or job.kind not in ("gpt_live", "realtime") or self.active or not self.current(job):
            return
        if job.share.full():
            desk.append("Please wait for the pending screen update.\n")
            return
        cfg = None
        if job.kind == "gpt_live":
            try:
                if desk.provider() == "fake":
                    raise ValueError("Select a vision provider in Models before starting a GPT-Live screen session.")
                cfg = desk.make_job("vision").cfg
            except ValueError as exc:
                messagebox.showinfo("Vision model required", str(exc))
                return
        target = getattr(desk.workspace, "target", None)
        mask = bool(getattr(desk, "mask_windows", None) and desk.mask_windows.get())
        self._hide(job, lambda: (capture_once(job.cfg.display, job.cfg.max_edge, target=target, mask=mask), cfg), "snapshot")

    def receive(self, event, job, payload):
        if job is not self.active or not self.current(job):
            return
        desk = self.desk
        if self.hidden:
            self.hidden = False
            desk.root.deiconify()
        if event == "snapshot" and payload:
            self._review(job, *payload)
            return
        self.reset()
        desk.append((payload or "Could not complete the request. Check the display and connection.") + "\n")
        desk.refresh()

    def _review(self, job, frame, cfg):
        desk = self.desk
        stop = desk.stop
        panel = self.review = tk.Toplevel(desk.root)
        panel.title("Share one screenshot")
        panel.transient(desk.root)
        frame_box = ttk.Frame(panel, padding=14)
        frame_box.pack(fill="both", expand=True)
        image = Image.open(io.BytesIO(frame.jpeg))
        image.thumbnail((min(704, int(panel.winfo_screenwidth() * .8)), int(panel.winfo_screenheight() * .54)))
        photo = ImageTk.PhotoImage(image)
        preview = ttk.Label(frame_box, image=photo)
        preview.image = photo
        preview.pack()
        recipient = (f"Send one screenshot to {cfg.provider} for description. GPT-Live receives the description."
                     if cfg else f"Send one screenshot to OpenAI {job.model}.")
        ttk.Label(frame_box, text=f"Display {frame.display}   ·   {frame.width} × {frame.height} px\n"
                  + recipient + " Provider charges may apply. No automatic actions.",
                  wraplength=max(320, min(600, image.width)), justify="left").pack(anchor="w", pady=12)

        def finish(send=False):
            if self.review is not panel:
                return
            self.review = None
            panel.destroy()
            if send and self.current(job):
                desk.append("Sending the reviewed image…\n")
                self._background(job, lambda: asyncio.run(submit_image(job, frame, cfg, stop)), "side_done")
            else:
                self.receive("side_done", job, "Screenshot discarded. Nothing sent.")

        cancel = ttk.Button(frame_box, text="Discard", command=finish)
        cancel.pack(side="left")
        ttk.Button(frame_box, text="Send once", style="Primary.TButton",
                   command=lambda: finish(True)).pack(side="right")
        panel.protocol("WM_DELETE_WINDOW", finish)
        panel.bind("<Escape>", lambda _: finish())
        panel.after(60000, finish)
        cancel.focus_set()
        panel.grab_set()
