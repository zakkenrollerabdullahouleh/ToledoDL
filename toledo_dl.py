#!/usr/bin/env python3
"""
Toledo recording downloader (personal use, for courses you are enrolled in).

Setup (once):
    pip install playwright requests
    python -m playwright install firefox   (only needed if you use Firefox; Edge needs nothing)
Run:
    python toledo_dl.py

How it works:
 1. Pick Edge or Firefox, press "Open browser" and log in to Toledo (session is remembered).
 2. Paste a link (course / recording page) and press Open, or just navigate yourself.
 3. Play the recording in the browser. The app watches the network traffic, finds the
    'seg-...' requests with 'sfc/hls/p', rewrites them to 'pd/p' and lists them.
 4. Pick one in the list and press Download.
"""
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
import tkinter as tk
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import requests
from playwright.sync_api import sync_playwright

APP_VERSION = "1.0.0"                    # bump this for every release
GITHUB_REPO = "zakkenrollerabdullahouleh/ToledoDL"   # public repo that hosts the releases

START_URL = "https://toledo.kuleuven.be"
PROFILE = Path.home() / ".toledo_dl_profile"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def to_pd_url(url: str):
    """seg-URL (HLS) -> progressive download URL."""
    low = url.lower()
    if "seg-" not in low.split("?")[0]:
        return None
    # Kaltura uses .../scf/hls/p/... (accept the sfc spelling too). Only that part changes,
    # exactly like editing the URL by hand: everything else, including seg-...ts, stays.
    new, n = re.subn(r"/s(?:cf|fc)/hls/p/", "/pd/p/", url, count=1, flags=re.I)
    return new if n else None


def video_key(url: str):
    """Same video + quality, whichever segment was seen: everything up to name/a.mp4."""
    path = url.split("?")[0]
    m = re.match(r"^(.*?\.mp4)", path, re.I)
    return m.group(1) if m else path


def entry_id(url: str):
    m = re.search(r"/entryId/([^/]+)/", url)
    return m.group(1) if m else "video"


def looks_like_media(url: str):
    path = url.split("?")[0].lower()
    return (path.endswith((".ts", ".m3u8", ".mp4", ".m4s", ".mpd", ".webm"))
            or "seg-" in path or "/hls/" in path or "/pd/p" in path)


def safe_name(name: str):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not name:
        name = "video"
    return name if name.lower().endswith(".mp4") else name + ".mp4"


def unique_path(path: Path):
    if not path.exists():
        return path
    i = 1
    while True:
        p = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not p.exists():
            return p
        i += 1


def parse_version(tag: str):
    nums = re.findall(r"\d+", tag or "")
    return tuple(int(n) for n in nums[:4]) or (0,)


def prepare_update(zip_path: Path, work_dir: Path, exe_name: str):
    """Extract the update zip and return the folder that contains the new exe."""
    import zipfile
    out = work_dir / "extracted"
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(out)
    if (out / exe_name).exists():
        return out
    for sub in out.iterdir():
        if sub.is_dir() and (sub / exe_name).exists():
            return sub
    raise RuntimeError(f"The update zip does not contain {exe_name}")


def cleanup_old_updates():
    for p in Path(tempfile.gettempdir()).glob("toledodl_update_*"):
        shutil.rmtree(p, ignore_errors=True)


class BrowserWorker(threading.Thread):
    """Owns Playwright (must stay in one thread). The GUI talks to it via queues."""

    def __init__(self, out: queue.Queue):
        super().__init__(daemon=True)
        self.cmds = queue.Queue()
        self.out = out
        self.seen = set()
        self.logged = set()
        self.channel = "?"
        self.which = "edge"
        self.ctx = None

    def say(self, kind, data=None):
        self.out.put((kind, data))

    def cookies(self):
        try:
            return {c["name"]: c["value"] for c in (self.ctx.cookies() if self.ctx else [])}
        except Exception:
            return {}

    def on_request(self, req):
        try:
            url = req.url
            if req.resource_type == "media" or looks_like_media(url):
                line = f"{req.resource_type:8} {url.split('?')[0][:170]}"
                if line not in self.logged and len(self.logged) < 300:
                    self.logged.add(line)
                    self.say("log", line)
        except Exception:
            pass
        pd = to_pd_url(req.url)
        if not pd:
            return
        key = video_key(pd)
        if key in self.seen:
            return
        self.seen.add(key)
        threading.Thread(target=self.probe, args=(pd, self.cookies(), self.find_title()),
                         daemon=True).start()

    def find_title(self):
        """Recording name: the toolTitle=... parameter of the player page / frame URL."""
        try:
            for p in reversed(self.ctx.pages):
                for u in [p.url] + [f.url for f in p.frames]:
                    t = parse_qs(urlsplit(u).query).get("toolTitle")
                    if t and t[0].strip():
                        return t[0].strip()
        except Exception:
            pass
        return None

    def probe(self, url, cookies, title=None):
        """Find out the file size so you can tell the qualities apart."""
        size = None
        try:
            r = requests.head(url, cookies=cookies, headers={"User-Agent": UA},
                              allow_redirects=True, timeout=10)
            size = int(r.headers.get("content-length", 0)) or None
            if size is None:
                with requests.get(url, cookies=cookies, stream=True, timeout=10,
                                  headers={"User-Agent": UA, "Range": "bytes=0-0"}) as g:
                    cr = g.headers.get("content-range", "")
                    if "/" in cr:
                        size = int(cr.split("/")[-1])
        except Exception:
            pass
        self.say("captured", (url, size, title))

    def ensure_ctx(self, pw, which=None):
        """Edge or Firefox only: Chrome/Brave-style browsers don't show the seg- requests."""
        which = which or self.which
        if self.ctx is not None and which != self.which:   # switched browser: restart
            try:
                self.ctx.close()
            except Exception:
                pass
            self.ctx = None
        if self.ctx is None:
            def launch():
                if which == "firefox":
                    return pw.firefox.launch_persistent_context(
                        str(PROFILE / "firefox"), headless=False, no_viewport=True)
                return pw.chromium.launch_persistent_context(
                    str(PROFILE / "edge"), channel="msedge", headless=False, no_viewport=True)
            try:
                try:
                    self.ctx = launch()
                except Exception as e:
                    if which == "firefox" and "xecutable" in str(e) and not getattr(sys, "frozen", False):
                        # first use of Firefox: download it automatically (one time)
                        self.say("status", "Downloading Firefox for this tool (one time, about a minute)...")
                        subprocess.run([sys.executable, "-m", "playwright", "install", "firefox"],
                                       check=True)
                        self.ctx = launch()
                    else:
                        raise
            except Exception as e:
                hint = " Install Microsoft Edge, or switch to Firefox." if which == "edge" else ""
                raise RuntimeError(f"Could not start {which.capitalize()}: "
                                   f"{str(e).splitlines()[0]}.{hint}")
            self.which = which
            self.channel = which.capitalize()
            self.ctx.on("request", self.on_request)   # all tabs and iframes
        if not self.ctx.pages:
            self.ctx.new_page()
        return self.ctx.pages[-1]

    def run(self):
        with sync_playwright() as pw:
            while True:
                try:
                    cmd, arg = self.cmds.get(timeout=0.1)
                except queue.Empty:
                    # let Playwright process events so the request listener fires
                    try:
                        if self.ctx and self.ctx.pages:
                            self.ctx.pages[-1].wait_for_timeout(100)
                    except Exception:
                        self.ctx = None   # browser was closed
                        self.say("browser_closed")
                    continue
                try:
                    if cmd == "quit":
                        break
                    elif cmd == "browser":
                        self.ensure_ctx(pw, arg)
                        if not any("kuleuven" in p.url for p in self.ctx.pages):
                            self.ctx.pages[-1].goto(START_URL)
                        self.say("status", f"Browser ({self.channel}) is open. Log in there if needed "
                                           "(first time with this version), then paste a link or "
                                           "navigate to a recording.")
                    elif cmd == "open":
                        self.ensure_ctx(pw).goto(arg)
                        self.say("status", "Opened. Play the recording in the browser and wait a few seconds.")
                    elif cmd == "clear":
                        self.seen.clear()
                    elif cmd == "download":
                        url, path = arg
                        threading.Thread(target=self.download,
                                         args=(url, path, self.cookies()), daemon=True).start()
                except Exception as e:
                    self.say("error", f"{cmd}: {e}")
            if self.ctx:
                try:
                    self.ctx.close()
                except Exception:
                    pass

    def download(self, url, path, cookies):
        part = Path(str(path) + ".part")
        try:
            with requests.get(url, stream=True, cookies=cookies, timeout=30,
                              headers={"User-Agent": UA}) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length", 0))
                done = 0
                with open(part, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                        done += len(chunk)
                        self.say("progress", (done, total))
            part.replace(path)
            self.say("done", str(path))
        except Exception as e:
            self.say("error", f"Download failed: {e}")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Toledo recording downloader  v{APP_VERSION}")
        self.geometry("780x800")
        self.minsize(640, 700)

        style = ttk.Style(self)
        for theme in ("vista", "clam"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        style.configure("Title.TLabel", font=("Segoe UI", 15, "bold"))
        style.configure("Hint.TLabel", foreground="#666666")
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"))
        style.configure("Done.TLabel", foreground="#1a7f37", font=("Segoe UI", 10, "bold"))
        style.configure("Treeview", rowheight=26)

        self.out = queue.Queue()
        self.worker = BrowserWorker(self.out)
        self.worker.start()
        self.urls = {}            # tree item id -> pd url
        self.titles = {}          # tree item id -> recording title (or None)
        self.last_file = None
        self.url_var = tk.StringVar()
        self.dir_var = tk.StringVar(value=str(Path.home() / "Downloads"))
        self.name_var = tk.StringVar()
        self.status = tk.StringVar(value="Click 'Open browser' to begin.")

        root = ttk.Frame(self, padding=16)
        root.pack(fill="both", expand=True)

        ttk.Label(root, text="Toledo recording downloader", style="Title.TLabel").pack(anchor="w")
        ttk.Label(root, text="The browser does the browsing, this window collects and downloads the videos.",
                  style="Hint.TLabel").pack(anchor="w", pady=(0, 12))

        # Step 1: browser + mode
        s1 = ttk.LabelFrame(root, text="1  Browser", padding=10)
        s1.pack(fill="x")
        self.started = False
        self.browser_var = tk.StringVar(value="Edge")
        top = ttk.Frame(s1)
        top.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="Browser:").pack(side="left")
        ttk.Combobox(top, textvariable=self.browser_var, values=(("Edge",) if getattr(sys, "frozen", False) else ("Edge", "Firefox")),
                     state="readonly", width=9).pack(side="left", padx=6)
        ttk.Button(top, text="Open browser", command=self.start_browser).pack(side="left")
        ttk.Label(top, text="Only Edge and Firefox expose the video segments (Chrome/Brave don't).",
                  style="Hint.TLabel").pack(side="left", padx=10)

        modes = ttk.Notebook(s1)
        modes.pack(fill="x")

        auto = ttk.Frame(modes, padding=10)
        modes.add(auto, text="  Auto  ")
        ttk.Label(auto, text="Log in once, then just click around in the browser. Videos are captured "
                             "automatically as soon as you play a recording.",
                  style="Hint.TLabel", wraplength=700).pack(anchor="w")

        manual = ttk.Frame(modes, padding=10)
        modes.add(manual, text="  Manual  ")
        ttk.Label(manual, text="Link").grid(row=0, column=0, padx=(0, 8))
        entry = ttk.Entry(manual, textvariable=self.url_var)
        entry.grid(row=0, column=1, sticky="ew")
        entry.bind("<Return>", lambda e: self.open_url())
        ttk.Button(manual, text="Paste", width=7, command=self.paste).grid(row=0, column=2, padx=6)
        ttk.Button(manual, text="Open", width=7, command=self.open_url).grid(row=0, column=3)
        ttk.Label(manual, text="Paste a course or recording link and press Open, then press play in the browser.",
                  style="Hint.TLabel", wraplength=700).grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))
        manual.columnconfigure(1, weight=1)

        # Step 3
        s2 = ttk.LabelFrame(root, text="2  Captured videos  (play a recording in the browser)", padding=10)
        s2.pack(fill="both", expand=True, pady=12)
        cols = ("size", "id")
        self.tree = ttk.Treeview(s2, columns=cols, show="headings", selectmode="browse", height=6)
        self.tree.heading("size", text="Size")
        self.tree.heading("id", text="Recording / quality")
        self.tree.column("size", width=90, anchor="e", stretch=False)
        self.tree.column("id", width=560)
        self.tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(s2, orient="vertical", command=self.tree.yview)
        sb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.empty_hint = ttk.Label(s2, text="Nothing yet. Start playing a recording and wait a few seconds.",
                                    style="Hint.TLabel")

        btns = ttk.Frame(root)
        btns.pack(fill="x")
        ttk.Button(btns, text="Clear list", command=self.clear).pack(side="left")
        ttk.Button(btns, text="Copy URL", command=self.copy_url).pack(side="left", padx=6)

        # Step 4
        s3 = ttk.LabelFrame(root, text="3  Download", padding=10)
        s3.pack(fill="x", pady=12)
        ttk.Label(s3, text="Folder").grid(row=0, column=0, sticky="w")
        ttk.Entry(s3, textvariable=self.dir_var).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(s3, text="Browse...", command=self.pick_dir).grid(row=0, column=2)
        ttk.Label(s3, text="File name").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(s3, textvariable=self.name_var).grid(row=1, column=1, sticky="ew", padx=6, pady=(8, 0))
        self.dl_btn = ttk.Button(s3, text="Download", style="Accent.TButton", command=self.download)
        self.dl_btn.grid(row=1, column=2, pady=(8, 0))
        self.bar = ttk.Progressbar(s3, maximum=100)
        self.bar.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.bar_label = ttk.Label(s3, text="")
        self.bar_label.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.open_btn = ttk.Button(s3, text="Show in folder", command=self.show_file)
        s3.columnconfigure(1, weight=1)

        s4 = ttk.LabelFrame(root, text="Network log (for troubleshooting)", padding=6)
        s4.pack(fill="x", pady=(0, 8))
        self.log = tk.Text(s4, height=4, wrap="none", font=("Consolas", 8))
        self.log.pack(side="left", fill="x", expand=True)
        ttk.Button(s4, text="Copy log", command=self.copy_log).pack(side="right", padx=(8, 0))

        ttk.Label(root, textvariable=self.status, style="Hint.TLabel", wraplength=740).pack(anchor="w")

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self.poll)
        self.after(1500, self.check_update)

    # ---- actions
    def cmd(self, name, arg=None):
        self.worker.cmds.put((name, arg))

    def start_browser(self):
        self.started = True
        self.status.set(f"Starting {self.browser_var.get()}...")
        self.cmd("browser", self.browser_var.get().lower())

    def paste(self):
        try:
            self.url_var.set(self.clipboard_get().strip())
        except tk.TclError:
            pass

    def open_url(self):
        url = self.url_var.get().strip()
        if not url:
            return
        if not re.match(r"https?://", url):
            url = "https://" + url
        if not self.started:
            self.start_browser()
        self.cmd("open", url)

    def pick_dir(self):
        d = filedialog.askdirectory(initialdir=self.dir_var.get())
        if d:
            self.dir_var.set(d)

    def clear(self):
        self.tree.delete(*self.tree.get_children())
        self.urls.clear()
        self.titles.clear()
        self.cmd("clear")

    def selected_url(self):
        sel = self.tree.selection()
        return self.urls.get(sel[0]) if sel else None

    def copy_url(self):
        url = self.selected_url()
        if url:
            self.clipboard_clear()
            self.clipboard_append(url)
            self.status.set("URL copied to clipboard.")

    def copy_log(self):
        self.clipboard_clear()
        self.clipboard_append(self.log.get("1.0", "end").strip())
        self.status.set("Log copied to clipboard. Paste it in the chat.")

    def on_select(self, _):
        sel = self.tree.selection()
        if sel:
            # default name: recording title from the URL, else the video id
            base = self.titles.get(sel[0]) or entry_id(self.urls[sel[0]])
            self.name_var.set(safe_name(base))

    def download(self):
        url = self.selected_url()
        if not url:
            return messagebox.showinfo("Pick a video", "Select a captured video in the list first.")
        folder = Path(self.dir_var.get())
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return messagebox.showerror("Folder", str(e))
        path = unique_path(folder / safe_name(self.name_var.get() or entry_id(url)))
        self.bar["value"] = 0
        self.bar_label.configure(text="Starting...", style="TLabel")
        self.open_btn.grid_forget()
        self.dl_btn.state(["disabled"])
        self.status.set(f"Downloading to {path} ...")
        self.cmd("download", (url, path))

    def show_file(self):
        if not self.last_file:
            return
        folder = Path(self.last_file).parent
        if os.name == "nt":
            os.startfile(folder)
        elif sys.platform == "darwin":
            subprocess.run(["open", str(folder)])
        else:
            subprocess.run(["xdg-open", str(folder)])

    # ---- updates (GitHub Releases)
    def check_update(self):
        if "/" not in GITHUB_REPO or GITHUB_REPO.startswith("YOUR_"):
            return

        def work():
            try:
                if getattr(sys, "frozen", False):
                    cleanup_old_updates()
                r = requests.get(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
                                 headers={"Accept": "application/vnd.github+json",
                                          "User-Agent": "ToledoDL"}, timeout=6)
                if not r.ok:
                    return
                d = r.json()
                tag = d.get("tag_name", "")
                if parse_version(tag) <= parse_version(APP_VERSION):
                    return
                asset = next((a["browser_download_url"] for a in d.get("assets", [])
                              if a.get("name", "").lower().endswith(".zip")), None)
                self.out.put(("update", (tag, asset, d.get("html_url", ""),
                                         (d.get("body") or "").strip())))
            except Exception:
                pass   # no internet / rate limited: just skip the check
        threading.Thread(target=work, daemon=True).start()

    def offer_update(self, tag, asset, page, notes):
        can_auto = bool(asset) and getattr(sys, "frozen", False) and os.name == "nt"
        msg = f"A new version ({tag}) is available. You have v{APP_VERSION}.\n\n"
        if notes:
            msg += notes[:400] + "\n\n"
        msg += "Update now? The app will restart." if can_auto else "Open the download page?"
        if not messagebox.askyesno("Update available", msg):
            return
        if can_auto:
            self.status.set("Downloading update...")
            threading.Thread(target=self.install_update, args=(asset,), daemon=True).start()
        elif page:
            webbrowser.open(page)

    def install_update(self, url):
        try:
            tmp = Path(tempfile.mkdtemp(prefix="toledodl_update_"))
            zpath = tmp / "update.zip"
            with requests.get(url, stream=True, timeout=30, headers={"User-Agent": "ToledoDL"}) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length", 0))
                done = 0
                with open(zpath, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                        done += len(chunk)
                        if total:
                            self.out.put(("status", f"Downloading update... {done * 100 // total}%"))
            exe = Path(sys.executable)
            src = prepare_update(zpath, tmp, exe.name)     # validated before we touch anything
            dst = exe.parent
            bat = tmp / "update.bat"
            bat.write_text(
                "@echo off\r\n"
                "timeout /t 2 /nobreak >nul\r\n"            # let this app exit first
                f'robocopy "{src}" "{dst}" /E /R:15 /W:1 /NFL /NDL /NJH /NJS /NP >nul\r\n'
                f'start "" "{exe}"\r\n', encoding="utf-8")
            self.out.put(("update_ready", str(bat)))
        except Exception as e:
            self.out.put(("error", f"Update failed: {e}"))

    # ---- worker events
    def poll(self):
        try:
            while True:
                kind, data = self.out.get_nowait()
                if kind == "status":
                    self.status.set(data)
                elif kind == "error":
                    self.status.set("Error: " + data)
                    self.dl_btn.state(["!disabled"])
                elif kind == "update":
                    self.offer_update(*data)
                elif kind == "update_ready":
                    self.status.set("Installing update, the app will restart...")
                    subprocess.Popen(["cmd", "/c", data], close_fds=True,
                                     creationflags=0x08000000 | 0x00000200)  # no window, new group
                    self.on_close()
                    return
                elif kind == "log":
                    self.log.insert("end", data + "\n")
                    self.log.see("end")
                elif kind == "browser_closed":
                    self.started = False; self.status.set("The browser was closed. Click 'Open browser' to start again.")
                elif kind == "captured":
                    url, size, title = data
                    label = f"{size / 1e6:,.0f} MB" if size else "?"
                    shown = f"{title}   ({entry_id(url)})" if title else f"{entry_id(url)}   ...{url.split('?')[0][-45:]}"
                    iid = self.tree.insert("", "end", values=(label, shown))
                    self.urls[iid] = url
                    self.titles[iid] = title
                    self.tree.selection_set(iid)
                    self.status.set("Video found. Pick the biggest size for best quality, then Download.")
                elif kind == "progress":
                    done, total = data
                    if total:
                        self.bar["value"] = done / total * 100
                        self.bar_label.configure(text=f"{done / total * 100:.0f}%", style="TLabel")
                        self.status.set(f"Downloading... {done / 1e6:,.0f} / {total / 1e6:,.0f} MB")
                    else:
                        self.bar_label.configure(text=f"{done / 1e6:,.0f} MB", style="TLabel")
                        self.status.set(f"Downloading... {done / 1e6:,.0f} MB")
                elif kind == "done":
                    self.bar["value"] = 100
                    self.bar_label.configure(text="Complete ✓", style="Done.TLabel")
                    self.last_file = data
                    self.status.set(f"Saved: {data}")
                    self.dl_btn.state(["!disabled"])
                    self.open_btn.grid(row=3, column=2, pady=(6, 0), sticky="e")
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def on_close(self):
        self.cmd("quit")
        self.after(500, self.destroy)


if __name__ == "__main__":
    App().mainloop()
