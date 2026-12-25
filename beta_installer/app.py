"""PortalGSI's guided Windows beta UI."""

import json
import os
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from beta_installer import VERSION
from beta_installer.backend import Installer, Cancelled, VARIANTS


BG = "#111827"
PANEL = "#192436"
TEXT = "#F1F5F9"
MUTED = "#A5B5CB"
ACCENT = "#68D7CF"


def bundle_dir():
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else (
        Path(__file__).resolve().parents[1] / "artifacts/releases" / ("PortalGSI-" + VERSION))


class Wizard:
    def __init__(self, root):
        self.root = root
        self.bundle = bundle_dir()
        self.data = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PortalGSI"
        self.cache = self.data / "cache"
        self.backup = tk.StringVar(value=str(self.data / "backups"))
        self.archive = tk.StringVar(value="")
        self.variant = tk.StringVar(value=VARIANTS[3])
        self.landscape = tk.BooleanVar(value=False)
        self.daijisho = tk.BooleanVar(value=False)
        self.daijisho_home = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="Connect your Portal to get started")
        self.device = tk.StringVar(value="No device checked")
        self.busy = False
        self.events = queue.Queue()
        self.actions = []
        self.last_feedback = {}
        self._layout()
        self.root.after(70, self._drain)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

    def _layout(self):
        root = self.root
        root.title(f"PortalGSI {VERSION} · Android 14")
        root.geometry("1080x850")
        root.minsize(910, 690)
        root.configure(bg=BG)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Card.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 10))
        style.configure("CardMuted.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("TCheckbutton", background=PANEL, foreground=TEXT, font=("Segoe UI", 10))
        style.map("TCheckbutton", background=[("active", PANEL)], foreground=[("disabled", "#627087")])
        style.configure("TButton", padding=(13, 9), font=("Segoe UI Semibold", 10), background="#304157", foreground=TEXT, borderwidth=0)
        style.map("TButton", background=[("active", "#405675"), ("disabled", "#233247")], foreground=[("disabled", "#718197")])
        style.configure("Primary.TButton", background=ACCENT, foreground="#102425", padding=(15, 11))
        style.map("Primary.TButton", background=[("active", "#91E5DE"), ("disabled", "#314B50")])
        style.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=TEXT, arrowcolor=TEXT, padding=6)
        style.map("TCombobox", fieldbackground=[("readonly", "#25364B")], foreground=[("readonly", TEXT)])
        style.configure("TEntry", fieldbackground="#25364B", foreground=TEXT, insertcolor=TEXT, padding=6)

        frame = ttk.Frame(root, padding=24)
        frame.pack(fill="both", expand=True)
        header = ttk.Frame(frame)
        header.pack(fill="x", pady=(0, 17))
        tk.Label(header, text="PortalGSI", bg=BG, fg=TEXT, font=("Segoe UI Semibold", 27)).pack(side="left")
        tk.Label(header, text=f"ANDROID 14  /  {VERSION.upper()}", bg="#25364B", fg=ACCENT,
                 padx=12, pady=5, font=("Segoe UI Semibold", 10)).pack(side="right", anchor="n")
        ttk.Label(frame, text="crDroid 10.13 · Pimax Portal", style="Muted.TLabel").pack(anchor="w", pady=(0, 14))

        body = ttk.Frame(frame)
        body.pack(fill="both", expand=True)
        left_container = ttk.Frame(body)
        left_container.pack(side="left", fill="both", expand=True, padx=(0, 15))
        footer = ttk.Frame(left_container)
        footer.pack(side="bottom", fill="x", pady=(6, 0))
        canvas = tk.Canvas(left_container, bg=BG, highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(left_container, orient="vertical", command=canvas.yview)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=scrollbar.set)
        left = ttk.Frame(canvas)
        canvas_window = canvas.create_window((0, 0), window=left, anchor="nw")
        left.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(canvas_window, width=event.width))
        canvas.bind("<MouseWheel>", lambda event: canvas.yview_scroll(-int(event.delta / 120), "units"))
        right = ttk.Frame(body, style="Card.TFrame", padding=16, width=318)
        right.pack(side="right", fill="y")

        self._heading(left, "1   Connect and check")
        connection = ttk.Frame(left, style="Card.TFrame", padding=15)
        connection.pack(fill="x", pady=(8, 15))
        ttk.Label(connection, text="Which Portal do you own?", style="Card.TLabel").pack(anchor="w")
        ttk.Combobox(connection, textvariable=self.variant, values=VARIANTS, state="readonly").pack(fill="x", pady=(6, 8))
        ttk.Label(connection, text="QLED with April 2024 firmware is the tested reference. Other Portal variants can opt in to an experimental install.", style="CardMuted.TLabel", wraplength=480).pack(anchor="w", pady=(0, 8))
        self._button(connection, "Check connected Portal", self.check, primary=True).pack(anchor="w")
        ttk.Label(connection, textvariable=self.device, style="CardMuted.TLabel", wraplength=480).pack(anchor="w", pady=(9, 0))

        self._heading(left, "2   Installation choices")
        options = ttk.Frame(left, style="Card.TFrame", padding=15)
        options.pack(fill="x", pady=(8, 15))
        ttk.Label(options, text="Included: Android 14, automatic cooling, boot clock sync, Google sign-in compatibility, Magisk manager and hardware test app", style="Card.TLabel", wraplength=480).pack(anchor="w")
        ttk.Checkbutton(options, text="Force landscape orientation (optional)", variable=self.landscape).pack(anchor="w", pady=(12, 3))
        ttk.Checkbutton(options, text="Install Daijishō frontend (optional)", variable=self.daijisho, command=self._frontend_toggle).pack(anchor="w", pady=3)
        self.home_check = ttk.Checkbutton(options, text="Make Daijishō the default Home app", variable=self.daijisho_home, state="disabled")
        self.home_check.pack(anchor="w", padx=19, pady=3)
        self._path_row(options, "Stock recovery backup folder", self.backup, self._select_backup)
        self._path_row(options, "Local GSI archive (optional, otherwise downloaded)", self.archive, self._select_archive)

        self._heading(footer, "3   Choose an action")
        choices = ttk.Frame(footer)
        choices.pack(fill="x", pady=(8, 15))
        self._button(choices, "Try Android 14 (DSU)", self.trial).pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._button(choices, "Install Android 14", self.permanent, primary=True).pack(side="left", fill="x", expand=True)
        ttk.Label(footer, text="DSU uses separate guest data. Permanent installation erases internal data and creates a verified stock system backup first.", style="Muted.TLabel", wraplength=540).pack(anchor="w")

        self._heading(right, "Setup and recovery", background=PANEL)
        ttk.Label(right, text="Stuck on the first setup screen? Connect USB for offline setup help.", style="CardMuted.TLabel", wraplength=280).pack(anchor="w", pady=(8, 10))
        self._button(right, "Help with offline setup", self.offline_help).pack(fill="x", pady=3)
        self._button(right, "Finish Android 14 setup", self.finish).pack(fill="x", pady=3)
        self._button(right, "Register Google device", self.register).pack(fill="x", pady=3)
        self._button(right, "Return to stock (DSU)", self.return_stock).pack(fill="x", pady=3)
        self._button(right, "Restore stock backup (beta)", self.restore).pack(fill="x", pady=3)
        self._button(right, "Export compatibility feedback", self.export).pack(fill="x", pady=(3, 10))
        self._heading(right, "Activity", background=PANEL)
        self.log_box = tk.Text(right, height=13, width=33, bg="#0E1725", fg=MUTED, insertbackground=TEXT,
                              relief="flat", font=("Consolas", 9), padx=8, pady=8, wrap="word", state="disabled")
        self.log_box.pack(fill="both", expand=True, pady=(8, 8))
        ttk.Label(right, text="Experimental beta. Stock restore has not yet been end-to-end tested. Keep your own personal-file backup.", style="CardMuted.TLabel", wraplength=275).pack(anchor="w")

        status_bar = ttk.Frame(frame)
        status_bar.pack(fill="x", pady=(8, 0))
        self.progress = ttk.Progressbar(status_bar, mode="indeterminate", length=130)
        self.progress.pack(side="right")
        ttk.Label(status_bar, textvariable=self.status, style="Muted.TLabel", wraplength=730).pack(side="left")

    def _heading(self, parent, text, background=BG):
        tk.Label(parent, text=text, bg=background, fg=TEXT, font=("Segoe UI Semibold", 13)).pack(anchor="w")

    def _button(self, parent, text, command, primary=False):
        b = ttk.Button(parent, text=text, command=command, style="Primary.TButton" if primary else "TButton")
        self.actions.append(b)
        return b

    def _path_row(self, parent, label, var, command):
        ttk.Label(parent, text=label, style="CardMuted.TLabel").pack(anchor="w", pady=(9, 3))
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Browse", command=command).pack(side="right", padx=(6, 0))

    def _select_backup(self):
        selected = filedialog.askdirectory(title="Where should verified stock backups be saved?")
        if selected:
            self.backup.set(selected)

    def _select_archive(self):
        selected = filedialog.askopenfilename(title="Select the pinned crDroid release archive", filetypes=[("XZ image archive", "*.img.xz"), ("All files", "*")])
        if selected:
            self.archive.set(selected)

    def _frontend_toggle(self):
        if self.daijisho.get():
            self.home_check.configure(state="normal")
        else:
            self.daijisho_home.set(False)
            self.home_check.configure(state="disabled")

    def _options(self):
        return {"landscape": self.landscape.get(), "daijisho": self.daijisho.get(),
                "daijisho_home": self.daijisho.get() and self.daijisho_home.get()}

    def log(self, text):
        self.events.put(("log", str(text)))

    def confirm(self, title, text):
        event = threading.Event()
        answer = []
        self.events.put(("confirm", (title, text, event, answer)))
        event.wait()
        return answer[0]

    def _drain(self):
        try:
            while True:
                event, value = self.events.get_nowait()
                if event == "log":
                    self.log_box.configure(state="normal")
                    self.log_box.insert("end", value + "\n")
                    self.log_box.see("end")
                    self.log_box.configure(state="disabled")
                elif event == "confirm":
                    title, text, ready, answer = value
                    answer.append(messagebox.askyesno(title, text, parent=self.root))
                    ready.set()
                elif event == "check":
                    self.last_feedback = value
                    props = value["properties"]
                    status = "Check complete" if not value["blockers"] else "Prerequisites need attention"
                    battery = value["battery"]
                    level = f"{battery}%" if battery is not None else "unknown"
                    power = ", ".join(value["power_sources"]) or "external charging not reported"
                    self.device.set(f"{props.get('model', 'Portal')} · Android {props.get('release', '?')} · {props.get('slot', '?')} · battery {level}\n{power}\n{status}")
                    for line in value["blockers"] + value["warnings"]:
                        self.log(line)
                elif event == "feedback":
                    self.last_feedback = value
                elif event == "gsf":
                    self.root.clipboard_clear()
                    self.root.clipboard_append(value)
                    if messagebox.askyesno("Google device registration", "Your private GSF ID has been copied to the clipboard. "
                                           "Open Google's official registration page, sign into your own Google account and paste this ID. Open the page now?", parent=self.root):
                        webbrowser.open("https://www.google.com/android/uncertified/")
                elif event == "error":
                    self.status.set("Stopped. See the activity log.")
                    self.log(value)
                    messagebox.showwarning("PortalGSI stopped", value, parent=self.root)
                elif event == "done":
                    self.busy = False
                    self.progress.stop()
                    for button in self.actions:
                        button.configure(state="normal")
                    if value:
                        self.status.set(value)
        except queue.Empty:
            pass
        self.root.after(70, self._drain)

    def _work(self, label, callback):
        if self.busy:
            return
        self.busy = True
        for button in self.actions:
            button.configure(state="disabled")
        self.progress.start(12)
        self.status.set(label)
        variant, options = self.variant.get(), self._options()
        archive = self.archive.get().strip() or None
        backup = Path(self.backup.get()).resolve()

        def execute():
            complete = None
            worker = None
            try:
                worker = Installer(self.bundle, self.cache, backup, self.log, self.confirm)
                callback(worker, variant, options, archive)
                complete = "Finished. Review the activity log for results."
            except Cancelled as exc:
                self.log(exc)
                complete = "Stopped by owner."
            except Exception as exc:
                details = str(exc)
                if worker and worker.serial:
                    details = details.replace(worker.serial, "[Portal]")
                self.events.put(("error", details))
                if worker and worker.journal:
                    self.log(f"Saved operation checkpoint: {worker.journal}")
            finally:
                if worker and worker.feedback:
                    self.events.put(("feedback", worker.feedback))
                self.events.put(("done", complete))

        threading.Thread(target=execute, daemon=True).start()

    def check(self):
        self._work("Checking the connected Portal...", lambda w, v, o, a: self.events.put(("check", w.detect(v))))

    def permanent(self):
        self._work("Preparing permanent Android 14 installation...", lambda w, v, o, a: w.permanent(v, o, a))

    def trial(self):
        self._work("Preparing one-shot DSU trial...", lambda w, v, o, a: w.trial(v, o, a))

    def finish(self):
        self._work("Finishing Android 14 configuration...", lambda w, v, o, a: w.finish(o))

    def offline_help(self):
        self._work("Preparing offline Android setup...", lambda w, v, o, a: w.offline_setup_help())

    def register(self):
        self._work("Retrieving your Google registration ID privately...", lambda w, v, o, a: self.events.put(("gsf", w.registration_id())))

    def return_stock(self):
        self._work("Returning from the temporary guest...", lambda w, v, o, a: w.return_stock())

    def restore(self):
        file = filedialog.askopenfilename(title="Select this Portal's verified stock backup manifest", filetypes=[("Stock backup manifest", "stock-backup.json"), ("JSON", "*.json")])
        if file:
            self._work("Verifying original stock recovery files...", lambda w, v, o, a: w.restore(Path(file).parent))

    def export(self):
        if not self.last_feedback:
            messagebox.showinfo("Compatibility feedback", "Run Check connected Portal first.", parent=self.root)
            return
        from tkinter import simpledialog
        notes = simpledialog.askstring("Compatibility feedback", "Describe your results, including controllers, sound, cooling, Wi-Fi and display. Do not include personal or account information.", parent=self.root)
        if notes is None:
            return
        path = filedialog.asksaveasfilename(title="Save compatibility feedback", defaultextension=".json", initialfile="portal-feedback.json", filetypes=[("JSON", "*.json")])
        if path:
            report = dict(self.last_feedback, installer_version=VERSION, owner_notes=notes, options=self._options())
            Path(path).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            self.log("Feedback saved. Review it before sharing.")

    def _close(self):
        if self.busy:
            messagebox.showinfo("Operation in progress", "Wait for the current operation to finish or answer its prompt before closing the wizard.", parent=self.root)
            return
        self.root.destroy()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        destination = Path(sys.argv[2])
        try:
            bundle = bundle_dir()
            installer = Installer(bundle, bundle, bundle, lambda _: None, lambda *_: False)
            installer.check_payload()
            from beta_installer.assets import verify
            record = installer.profile["delta"]
            verify(bundle / "payload" / record["filename"], record)
            destination.write_text("PASS: package, compatibility modules, platform tools and audio patch verified.\n", encoding="utf-8")
        except Exception as exc:
            destination.write_text("FAIL: " + str(exc), encoding="utf-8")
            raise SystemExit(1)
    else:
        root = tk.Tk()
        Wizard(root)
        root.mainloop()
