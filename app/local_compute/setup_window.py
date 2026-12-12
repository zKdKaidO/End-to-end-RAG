"""The small first-run window: models, then connecting to a ZKD account."""

from __future__ import annotations

import os
import queue
import threading
import time
import webbrowser
from pathlib import Path
from typing import Callable

from . import model_setup as models


WAITING, RUNNING, DONE, FAILED, ACTION = "waiting", "running", "done", "failed", "action"
_MARK = {WAITING: "○", RUNNING: "●", DONE: "✓", FAILED: "!", ACTION: "→"}
_COLOR = {WAITING: "#9a9a9a", RUNNING: "#2563eb", DONE: "#15803d", FAILED: "#b91c1c", ACTION: "#b45309"}
_ROWS = (
    ("ollama", "Ollama (runs Qwen on your GPU)"),
    ("search", "Document search model"),
    ("qwen", "Qwen 3.5 9B"),
    ("account", "Your ZKD account"),
)


def _size(value: int) -> str:
    return f"{value / 1e9:.1f} GB" if value >= 1e9 else f"{value / 1e6:.0f} MB"


class SetupWorker(threading.Thread):
    """Runs every step in order and reports (step, state, text, fraction)."""

    def __init__(
        self,
        cache_dir: Path,
        is_paired: Callable[[], bool],
        report: Callable[[str, str, str, float | None], None],
        poll_seconds: float = 2.0,
    ) -> None:
        super().__init__(name="zkd-setup", daemon=True)
        self.cache_dir, self.is_paired, self.report, self.poll = cache_dir, is_paired, report, poll_seconds
        self.cancel = threading.Event()
        self.retry = threading.Event()

    def _wait(self, seconds: float) -> None:
        if self.cancel.wait(seconds):
            raise models.SetupCancelled()

    def _progress(self, step: str) -> models.Progress:
        last = 0.0

        def update(done: int, total: int) -> None:
            nonlocal last
            now = time.monotonic()
            if done < total and now - last < 0.2:
                return
            last = now
            self.report(step, RUNNING, f"{_size(done)} of {_size(total)}", done / total if total else None)

        return update

    def _ollama(self) -> None:
        self.report("ollama", RUNNING, "Checking", None)
        if not models.ollama_running() and models.start_ollama():
            self.report("ollama", RUNNING, "Starting", None)
            deadline = time.monotonic() + 30
            while not models.ollama_running() and time.monotonic() < deadline:
                self._wait(self.poll)
        while not models.ollama_running():
            self.report("ollama", ACTION, "Install Ollama, then come back here. Setup continues by itself.", None)
            self._wait(self.poll)
        self.report("ollama", DONE, "Running", 1.0)

    def _search(self) -> None:
        self.report("search", RUNNING, "Checking", None)
        models.require_disk_space(self.cache_dir)
        for repository in (models.GENERATION_TOKENIZER, models.EMBEDDING_REPOSITORY):
            models.install_repository(repository, self.cache_dir, self._progress("search"), self.cancel.is_set)
        self.report("search", DONE, "Ready", 1.0)

    def _qwen(self) -> None:
        self.report("qwen", RUNNING, "Checking", None)
        models.pull_generation_model(self._progress("qwen"), self.cancel.is_set)
        self.report("qwen", DONE, "Ready", 1.0)

    def _account(self) -> None:
        while not self.is_paired():
            self.report("account", ACTION, "Sign in on the website, then choose “Connect this computer”.", None)
            self._wait(self.poll)
        self.report("account", DONE, "Connected", 1.0)

    def run(self) -> None:
        steps = (("ollama", self._ollama), ("search", self._search), ("qwen", self._qwen), ("account", self._account))
        try:
            for step, action in steps:
                while True:
                    try:
                        action()
                        break
                    except models.SetupError as exc:
                        message = str(exc)
                    except OSError:
                        message = "Could not write the files. Check free disk space and try again."
                    self.retry.clear()
                    self.report(step, FAILED, message, None)
                    while not self.retry.wait(0.2):
                        if self.cancel.is_set():
                            return
            self.report("finished", DONE, "", 1.0)
        except models.SetupCancelled:
            return


def run_setup_window(cache_dir: Path, is_paired: Callable[[], bool], site_url: str) -> int:
    import tkinter as tk
    from tkinter import ttk

    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass

    root = tk.Tk()
    root.title("ZKD Compute setup")
    root.configure(bg="white")
    root.resizable(False, False)
    scale = root.winfo_fpixels("1i") / 96.0

    def px(value: float) -> int:
        return int(value * scale)

    frame = tk.Frame(root, bg="white", padx=px(28), pady=px(24))
    frame.pack()
    tk.Label(frame, text="Set up ZKD Compute", font=("Segoe UI Semibold", 16), bg="white", fg="#171717").pack(anchor="w")
    tk.Label(
        frame,
        text="Qwen runs on this computer, so questions cost no API tokens and your documents stay here. The first download is about 8 GB.",
        font=("Segoe UI", 10), bg="white", fg="#525252", wraplength=px(430), justify="left",
    ).pack(anchor="w", pady=(px(4), px(16)))

    rows: dict[str, tuple] = {}
    for key, title in _ROWS:
        row = tk.Frame(frame, bg="white")
        row.pack(fill="x", pady=px(6))
        mark = tk.Label(row, text=_MARK[WAITING], fg=_COLOR[WAITING], bg="white", font=("Segoe UI Symbol", 12), width=2)
        mark.pack(side="left", anchor="n")
        text = tk.Frame(row, bg="white")
        text.pack(side="left", fill="x", expand=True)
        tk.Label(text, text=title, font=("Segoe UI Semibold", 10), bg="white", fg="#171717").pack(anchor="w")
        detail = tk.Label(text, text="Waiting", font=("Segoe UI", 9), bg="white", fg="#666666", wraplength=px(400), justify="left")
        detail.pack(anchor="w")
        rows[key] = (mark, detail)
    bar = ttk.Progressbar(frame, length=px(430), maximum=1000)
    bar.pack(fill="x", pady=(px(14), px(14)))
    button = ttk.Button(frame, text="Please wait", state="disabled")
    button.pack(anchor="e")

    events: queue.Queue = queue.Queue()
    worker = SetupWorker(cache_dir, is_paired, lambda *event: events.put(event))

    def set_button(text: str, command: Callable[[], object] | None) -> None:
        if str(button["text"]) != text:
            button.configure(text=text, command=command or (lambda: None), state="normal" if command else "disabled")

    def close() -> None:
        worker.cancel.set()
        root.destroy()

    def retry() -> None:
        set_button("Please wait", None)
        worker.retry.set()

    def finish() -> None:
        webbrowser.open(site_url)
        close()

    def show(step: str, state: str, text: str, fraction: float | None) -> None:
        if step == "finished":
            set_button("Open ZKD", finish)
            return
        mark, detail = rows[step]
        mark.configure(text=_MARK[state], fg=_COLOR[state])
        detail.configure(text=text, fg=_COLOR[FAILED] if state == FAILED else "#666666")
        bar["value"] = 0 if fraction is None else int(fraction * 1000)
        if state == FAILED:
            set_button("Try again", retry)
        elif state == ACTION and step == "ollama":
            set_button("Get Ollama", lambda: webbrowser.open(models.OLLAMA_DOWNLOAD_PAGE))
        elif state == ACTION:
            set_button("Open ZKD website", lambda: webbrowser.open(site_url))
        else:
            set_button("Please wait", None)

    def drain() -> None:
        while True:
            try:
                show(*events.get_nowait())
            except queue.Empty:
                break
        root.after(150, drain)

    root.protocol("WM_DELETE_WINDOW", close)
    worker.start()
    drain()
    root.mainloop()
    return 0
