"""Small companion setup window. Playnite provides the game library and launcher UI."""
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

if getattr(sys, "frozen", False):
    BASE = [str(Path(sys.executable).with_name("UnifiedLauncher.exe"))]
else:
    HERE = Path(__file__).resolve().parent
    BASE = [sys.executable, str(HERE / "unified.py")]
    if sys.platform == "win32":
        BASE[0] = str(Path(sys.executable).with_name("python.exe"))


class Setup(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Unified Launcher Setup")
        self.geometry("730x460")
        self.system = tk.StringVar(value="psx")
        self.region = tk.StringVar(value="EU")
        self.status = tk.StringVar()
        self.results = queue.Queue()
        self.pending = None

        controls = ttk.Frame(self, padding=12)
        controls.pack(fill="x")
        ttk.Label(controls, text="Firmware region").pack(side="left")
        ttk.Combobox(controls, textvariable=self.region, values=["EU", "NA", "JP"],
                     state="readonly", width=5).pack(side="left", padx=5)
        self.add_button(controls, "Review and download BIOS", self.review_bios)
        self.add_button(controls, "Hardware recommendations", lambda: self.run(["hardware"], self.show))
        self.add_button(controls, "Controllers", lambda: self.run(["controllers"], self.show))

        games = ttk.Frame(self, padding=(12, 0, 12, 8))
        games.pack(fill="x")
        ttk.Combobox(games, textvariable=self.system, values=["psx", "gc"],
                     state="readonly", width=6).pack(side="left")
        self.add_button(games, "List games", self.list_games)
        self.add_button(games, "Find cheats for selection", lambda: self.cheats(False))
        self.add_button(games, "Download cheats for selection", lambda: self.cheats(True))
        ttk.Label(self, textvariable=self.status, padding=(12, 4)).pack(fill="x")
        self.games = tk.Listbox(self, selectmode="extended")
        self.games.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.listed_system = None
        self.after(100, self.poll)

    def add_button(self, parent, label, action):
        ttk.Button(parent, text=label, command=action).pack(side="left", padx=3)

    def run(self, args, callback):
        if self.pending is not None:
            return
        self.pending = callback
        self.status.set("Working…")
        threading.Thread(target=self.worker, args=(args,), daemon=True).start()

    def worker(self, args):
        try:
            results = []
            for arg in args if isinstance(args[0], list) else [args]:
                flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                result = subprocess.run(BASE + arg, capture_output=True, encoding="utf-8",
                                        creationflags=flags, env={**os.environ, "PYTHONUTF8": "1",
                                                                  "PYGAME_HIDE_SUPPORT_PROMPT": "1"})
                if result.returncode:
                    results.append({"error": result.stderr.strip()})
                else:
                    results.append(json.loads(result.stdout))
            self.results.put((results, None))
        except (OSError, ValueError) as exc:
            self.results.put(([], str(exc)))

    def poll(self):
        try:
            results, error = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            callback, self.pending = self.pending, None
            self.status.set("")
            if error:
                messagebox.showerror("Unified Launcher", error)
            else:
                callback(results)
        self.after(100, self.poll)

    def show(self, results):
        window = tk.Toplevel(self)
        window.title("Unified Launcher Results")
        display = tk.Text(window, wrap="word")
        display.pack(fill="both", expand=True)
        display.insert("1.0", json.dumps(results, indent=2, ensure_ascii=False))
        display.config(state="disabled")

    def review_bios(self):
        region = self.region.get()

        def review(results):
            report = results[0]
            if "error" in report or not report["source"]:
                self.show(results)
                return
            entry = report["source"]
            if not entry.get("url") or not entry.get("rights"):
                self.show(results)
                return
            prompt = (f"Region: {region}\nSource: {entry['url']}\n\n{entry['rights']}\n\n"
                      "Confirm that you are entitled to obtain this exact firmware from this source.")
            if messagebox.askyesno("Confirm firmware download", prompt, default="no"):
                self.run(["bios", region, "--install", "--accept-rights",
                          "--review-token", report["review_token"]], self.show)

        self.run(["bios", region], review)

    def list_games(self):
        system = self.system.get()

        def show_list(results):
            if isinstance(results[0], dict):
                self.show(results)
                return
            self.games.delete(0, "end")
            self.games.insert("end", *results[0])
            self.listed_system = system

        self.run(["scan", system], show_list)

    def cheats(self, fetch):
        if self.listed_system != self.system.get():
            self.status.set("List games for the selected system first.")
            return
        paths = [self.games.get(i) for i in self.games.curselection()]
        if not paths:
            self.status.set("Select at least one game.")
            return
        self.run([["cheats", self.listed_system, path, *(["--fetch"] if fetch else [])]
                  for path in paths], self.show)


if __name__ == "__main__":
    Setup().mainloop()
