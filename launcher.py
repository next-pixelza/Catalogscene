"""MarketForge desktop launcher: starts the local server, opens the browser, shows a small control window."""
import os, sys, socket, threading, time, webbrowser, secrets, urllib.request
from pathlib import Path

APP = "MarketForge"

def data_home():
    if os.environ.get("MARKETFORGE_HOME"): return Path(os.environ["MARKETFORGE_HOME"])
    if sys.platform == "win32": return Path(os.environ.get("APPDATA", Path.home())) / APP
    if sys.platform == "darwin": return Path.home() / "Library" / "Application Support" / APP
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP.lower()

def port_free(p):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0

def is_ours(p):
    try: return b"MarketForge" in urllib.request.urlopen("http://127.0.0.1:%d/" % p, timeout=2).read()
    except Exception: return False

def load_env(f):
    if f.exists():
        for ln in f.read_text().splitlines():
            if "=" in ln and not ln.lstrip().startswith("#"):
                k, v = ln.split("=", 1); os.environ.setdefault(k.strip(), v.strip())

def main():
    home = data_home(); home.mkdir(parents=True, exist_ok=True); os.chdir(home)
    if getattr(sys, "frozen", False) and sys.stdout is None:   # windowed build has no console
        sys.stdout = sys.stderr = open(home / "marketforge.log", "a", buffering=1)
    cfg = home / "config.env"; os.environ["MARKETFORGE_CONFIG"] = str(cfg); load_env(cfg)
    key = home / "secret.key"
    if not key.exists(): key.write_text(secrets.token_hex(32))
    os.environ.setdefault("SECRET_KEY", key.read_text().strip())
    (home / "data" / "files").mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("DATABASE_URL", "sqlite:///" + (home / "data" / "app.db").as_posix())
    os.environ.setdefault("STORAGE_DIR", str(home / "data" / "files"))

    port = int(os.environ.get("PORT", 8000))
    if not port_free(port):
        if is_ours(port): webbrowser.open("http://127.0.0.1:%d" % port); return   # already running
        port = next(p for p in range(8001, 8100) if port_free(p))
    url = "http://127.0.0.1:%d" % port
    os.environ.setdefault("APP_URL", url)

    import uvicorn
    from app.main import app
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started: break
        time.sleep(0.1)
    webbrowser.open(url)

    try: import tkinter as tk
    except Exception:
        print("MarketForge running at", url, "- press Ctrl+C to stop")
        try:
            while True: time.sleep(3600)
        except KeyboardInterrupt: pass
        server.should_exit = True; return
    root = tk.Tk(); root.title(APP); root.geometry("340x170"); root.resizable(False, False)
    tk.Label(root, text="MarketForge is running", font=("Segoe UI", 13, "bold")).pack(pady=(16, 2))
    tk.Label(root, text=url).pack()
    tk.Button(root, text="Open MarketForge", width=22, command=lambda: webbrowser.open(url)).pack(pady=8)
    tk.Button(root, text="Open data folder", width=22, command=lambda: webbrowser.open(home.as_uri())).pack()
    tk.Label(root, text="Close this window to stop the app.", fg="#666").pack(pady=8)
    def quit_():
        server.should_exit = True; root.destroy()
    root.protocol("WM_DELETE_WINDOW", quit_); root.mainloop(); time.sleep(0.5)

if __name__ == "__main__":
    main()
