"""Secondary Tkinter dialogs for Task History and Custom Workflows."""
from __future__ import annotations

import datetime
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .custom_profiles import (
    add_custom_shortcut,
    add_custom_workflow,
    load_custom_profiles,
    remove_custom_shortcut,
    remove_custom_workflow,
)
from .tasks import TaskStore


def open_history_dialog(desk) -> None:
    """Display recorded SQLite tasks and let the user load one into Task."""
    db_path = Path.home() / ".freefall" / "tasks.sqlite"
    panel = tk.Toplevel(desk.root)
    panel.title("Task History")
    panel.configure(bg="#080f1d")
    panel.transient(desk.root)
    panel.geometry("620x420")
    frame = ttk.Frame(panel, padding=14)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="Recent session tasks", font=("Segoe UI", 13, "bold")).pack(anchor="w")
    ttk.Label(frame, text="Select an entry to load it back into the Task editor.", style="Note.TLabel").pack(
        anchor="w", pady=(2, 8)
    )

    cols = ("id", "status", "when", "title")
    tree = ttk.Treeview(frame, columns=cols, show="headings", height=11)
    tree.heading("id", text="#")
    tree.heading("status", text="Status")
    tree.heading("when", text="Updated")
    tree.heading("title", text="Task")
    tree.column("id", width=42, anchor="center")
    tree.column("status", width=80, anchor="center")
    tree.column("when", width=130, anchor="center")
    tree.column("title", width=330, anchor="w")
    tree.pack(fill="both", expand=True)

    notes_var = tk.StringVar(value="")
    ttk.Label(frame, textvariable=notes_var, style="Note.TLabel", wraplength=580, justify="left").pack(
        anchor="w", pady=(8, 6)
    )

    records: dict[str, dict] = {}

    def populate():
        records.clear()
        for item in tree.get_children():
            tree.delete(item)
        if not db_path.exists():
            notes_var.set("No task database recorded yet.")
            return
        store = TaskStore(db_path)
        try:
            rows = store.recent_runs(40)
        finally:
            store.close()
        for row in rows:
            when = datetime.datetime.fromtimestamp(row["updated"]).strftime("%Y-%m-%d %H:%M")
            iid = str(row["id"])
            records[iid] = row
            tree.insert("", "end", iid=iid, values=(row["id"], row["status"], when, row["title"]))
        if not rows:
            notes_var.set("No recorded tasks.")

    def on_select(_event):
        sel = tree.selection()
        if not sel:
            return
        row = records.get(sel[0])
        if not row:
            return
        notes = row.get("notes") or []
        notes_var.set(("Notes: " + " | ".join(notes)) if notes else "No notes for this task.")

    def load_selected():
        sel = tree.selection()
        if not sel:
            return
        row = records.get(sel[0])
        if not row:
            return
        if desk.provider() == "fake":
            desk.previous_task = row["title"]
            desk.append("Loaded into draft. Choose a real provider in Models to run it.\n")
        else:
            desk.set_task(row["title"])
            desk.show("Task")
        panel.destroy()

    def clear_db():
        if not db_path.exists():
            return
        if not messagebox.askyesno("Clear history", "Delete all tasks and notes from tasks.sqlite?",
                                   default="no", parent=panel):
            return
        store = TaskStore(db_path)
        try:
            store.clear_all()
        finally:
            store.close()
        populate()

    tree.bind("<<TreeviewSelect>>", on_select)
    tree.bind("<Double-1>", lambda _: load_selected())

    btns = ttk.Frame(frame)
    btns.pack(fill="x", pady=(8, 0))
    ttk.Button(btns, text="Clear database", command=clear_db).pack(side="left")
    ttk.Button(btns, text="Close", command=panel.destroy).pack(side="right")
    ttk.Button(btns, text="Load into Task", style="Primary.TButton", command=load_selected).pack(side="right", padx=8)

    populate()
    panel.bind("<Escape>", lambda _: panel.destroy())
    panel.grab_set()


def open_workflows_dialog(desk) -> None:
    """Manage user-defined app workflows and safe local voice shortcuts."""
    panel = tk.Toplevel(desk.root)
    panel.title("Custom Workflows & Shortcuts")
    panel.configure(bg="#080f1d")
    panel.transient(desk.root)
    panel.geometry("660x500")
    frame = ttk.Frame(panel, padding=14)
    frame.pack(fill="both", expand=True)

    ttk.Label(frame, text="Custom Workflows & Shortcuts", font=("Segoe UI", 13, "bold")).pack(anchor="w")
    ttk.Label(
        frame,
        text="Bind workflows or safe voice shortcuts to an .exe (e.g. code.exe) or * for any window.",
        style="Note.TLabel",
    ).pack(anchor="w", pady=(2, 8))

    default_exe = desk.workspace.target.exe if desk.workspace.target else "*"
    top = ttk.Frame(frame)
    top.pack(fill="x", pady=(0, 6))
    ttk.Label(top, text="App (.exe or *):").pack(side="left")
    exe_var = tk.StringVar(value=default_exe)
    ttk.Entry(top, textvariable=exe_var, width=22).pack(side="left", padx=(6, 12))
    ttk.Label(top, text="Display name:").pack(side="left")
    name_var = tk.StringVar(value="")
    ttk.Entry(top, textvariable=name_var, width=18).pack(side="left", padx=(6, 0))

    nb = ttk.Notebook(frame)
    nb.pack(fill="x", pady=6)

    # Tab 1: Add Workflow
    wf_tab = ttk.Frame(nb, padding=8)
    nb.add(wf_tab, text="Add Workflow")
    wf_row = ttk.Frame(wf_tab)
    wf_row.pack(fill="x", pady=(0, 4))
    ttk.Label(wf_row, text="Title:").pack(side="left")
    wf_title = tk.StringVar()
    ttk.Entry(wf_row, textvariable=wf_title, width=32).pack(side="left", padx=6, fill="x", expand=True)
    ttk.Label(wf_tab, text="Prompt template:").pack(anchor="w")
    wf_prompt = tk.Text(wf_tab, height=3, width=60, wrap="word", font=("Segoe UI", 10),
                        bg="#101d32", fg="#eef5ff", insertbackground="#60ebdd",
                        relief="flat", highlightthickness=1, highlightbackground="#294469")
    wf_prompt.pack(fill="x", pady=4)

    # Tab 2: Add Shortcut
    sc_tab = ttk.Frame(nb, padding=8)
    nb.add(sc_tab, text="Add Shortcut")
    sc_row1 = ttk.Frame(sc_tab)
    sc_row1.pack(fill="x", pady=2)
    ttk.Label(sc_row1, text="Key chord (e.g. ctrl+shift+p):").pack(side="left")
    sc_chord = tk.StringVar()
    ttk.Entry(sc_row1, textvariable=sc_chord, width=22).pack(side="left", padx=6)
    sc_row2 = ttk.Frame(sc_tab)
    sc_row2.pack(fill="x", pady=4)
    ttk.Label(sc_row2, text="Spoken phrases (comma-separated):").pack(side="left")
    sc_phrases = tk.StringVar()
    ttk.Entry(sc_row2, textvariable=sc_phrases, width=36).pack(side="left", padx=6, fill="x", expand=True)

    # Existing list
    ttk.Label(frame, text="Saved custom entries:", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(6, 2))
    listbox = tk.Listbox(frame, height=8, font=("Consolas", 9), bg="#101d32", fg="#eef5ff",
                         selectbackground="#294469", selectforeground="#60ebdd", relief="flat",
                         highlightthickness=1, highlightbackground="#294469")
    listbox.pack(fill="both", expand=True)
    items_meta: list[tuple[str, str, str]] = []

    def refresh_list():
        listbox.delete(0, "end")
        items_meta.clear()
        data = load_custom_profiles()
        for exe, entry in sorted(data.items()):
            for title, _prompt in entry.get("templates", {}).items():
                items_meta.append(("workflow", exe, title))
                listbox.insert("end", f"[workflow] {exe:<18} | {title}")
            for chord, phrases in entry.get("shortcuts", {}).items():
                items_meta.append(("shortcut", exe, chord))
                listbox.insert("end", f"[shortcut] {exe:<18} | {chord:<14} -> {', '.join(phrases)}")

    def save_entry():
        tab_idx = nb.index(nb.select())
        try:
            if tab_idx == 0:
                add_custom_workflow(
                    exe_var.get(),
                    wf_title.get(),
                    wf_prompt.get("1.0", "end-1c"),
                    name=name_var.get(),
                )
                wf_title.set("")
                wf_prompt.delete("1.0", "end")
            else:
                phrases = [p.strip() for p in sc_phrases.get().split(",") if p.strip()]
                add_custom_shortcut(exe_var.get(), sc_chord.get(), phrases, name=name_var.get())
                sc_chord.set("")
                sc_phrases.set("")
        except ValueError as exc:
            messagebox.showerror("Invalid entry", str(exc), parent=panel)
            return
        refresh_list()
        desk.update_mode()

    def delete_selected():
        sel = listbox.curselection()
        if not sel:
            return
        kind, exe, key = items_meta[sel[0]]
        if kind == "workflow":
            remove_custom_workflow(exe, key)
        else:
            remove_custom_shortcut(exe, key)
        refresh_list()
        desk.update_mode()

    ttk.Button(wf_tab, text="Add workflow", style="Primary.TButton", command=save_entry).pack(anchor="e")
    ttk.Button(sc_tab, text="Add shortcut", style="Primary.TButton", command=save_entry).pack(anchor="e")

    btns = ttk.Frame(frame)
    btns.pack(fill="x", pady=(8, 0))
    ttk.Button(btns, text="Remove selected", command=delete_selected).pack(side="left")
    ttk.Button(btns, text="Done", style="Primary.TButton", command=panel.destroy).pack(side="right")

    refresh_list()
    panel.bind("<Escape>", lambda _: panel.destroy())
    panel.grab_set()
