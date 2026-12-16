"""
Launcher de Minecraft con sincronización automática de mods.
- Instala Minecraft + Fabric/Forge
- Descarga/actualiza/elimina mods según un manifest.json remoto
- Se conecta directo al servidor al pulsar JUGAR
"""
import hashlib
import os
import json
import subprocess
import sys
import threading
import uuid
import webbrowser
from pathlib import Path
from urllib.parse import urljoin
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

import requests
import minecraft_launcher_lib as mll

# Con --noconsole stdout/stderr son None y algunas librerías fallan
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

# ============== CONFIGURA ESTO ==============
APP_NAME = "BC Launcher"  # nombre del launcher
MANIFEST_URL = "https://raw.githubusercontent.com/Sparta4s/BloodsChampionsLauncher/main/manifest.json"
CLIENT_ID = "TU_AZURE_CLIENT_ID"                         # Ver README (login Microsoft)
REDIRECT_URI = "http://localhost"
# ============================================

BASE = Path.home() / f".{APP_NAME.lower()}"
GAME_DIR = BASE / "game"
MODS_DIR = GAME_DIR / "mods"
CONFIG_FILE = BASE / "config.json"
STATE_FILE = BASE / "state.json"
for d in (BASE, GAME_DIR, MODS_DIR):
    d.mkdir(parents=True, exist_ok=True)


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------- Manifest y mods ----------------
def fetch_manifest():
    r = requests.get(MANIFEST_URL, timeout=20)
    r.raise_for_status()
    return r.json()


def sync_mods(manifest, status, progress):
    """Descarga mods nuevos/cambiados y borra los que ya no están en el manifest."""
    state = load_json(STATE_FILE, {"managed": []})
    mods = manifest.get("mods", [])
    wanted = {m["filename"] for m in mods}

    # Borrar mods gestionados que ya no existen en el manifest
    for name in state.get("managed", []):
        if name not in wanted:
            p = MODS_DIR / name
            if p.exists():
                status(f"Eliminando mod antiguo: {name}")
                p.unlink()

    total = len(mods)
    for i, mod in enumerate(mods, 1):
        dest = MODS_DIR / mod["filename"]
        expected = mod.get("sha256", "").lower()
        progress(i - 1, total)
        if dest.exists() and (not expected or sha256_of(dest) == expected):
            continue
        status(f"Descargando mod {i}/{total}: {mod['filename']}")
        url = urljoin(MANIFEST_URL, mod["url"])
        tmp = dest.with_suffix(dest.suffix + ".part")
        with requests.get(url, stream=True, timeout=30) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
        if expected and sha256_of(tmp) != expected:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"Hash incorrecto en {mod['filename']}")
        tmp.replace(dest)
    progress(total, total)

    state["managed"] = sorted(wanted)
    state["manifest_version"] = manifest.get("version")
    save_json(STATE_FILE, state)


# ---------------- Instalación de Minecraft + loader ----------------
def ensure_game(manifest, status, progress):
    mc = manifest["minecraft_version"]
    loader = manifest.get("loader", "fabric").lower()
    cb = {
        "setStatus": lambda t: status(t),
        "setProgress": lambda v: None,
        "setMax": lambda v: None,
    }

    if loader == "fabric":
        lv = manifest.get("loader_version") or mll.fabric.get_latest_loader_version()
        version_id = f"fabric-loader-{lv}-{mc}"
        installed = {v["id"] for v in mll.utils.get_installed_versions(str(GAME_DIR))}
        if version_id not in installed:
            status("Instalando Minecraft y Fabric...")
            mll.fabric.install_fabric(mc, str(GAME_DIR), loader_version=lv, callback=cb)
        return version_id

    if loader == "forge":
        fv = manifest.get("loader_version") or mll.forge.find_forge_version(mc)
        if not fv:
            raise RuntimeError(f"No hay Forge para {mc}")
        version_id = mll.forge.forge_to_installed_version(fv)
        installed = {v["id"] for v in mll.utils.get_installed_versions(str(GAME_DIR))}
        if version_id not in installed:
            status("Instalando Minecraft...")
            mll.install.install_minecraft_version(mc, str(GAME_DIR), callback=cb)
            java = None
            try:
                info = json.loads((GAME_DIR / "versions" / mc / f"{mc}.json").read_text(encoding="utf-8"))
                comp = info["javaVersion"]["component"]
                java = mll.runtime.get_executable_path(comp, str(GAME_DIR))
            except Exception:
                pass
            status("Instalando Forge (puede tardar unos minutos)...")
            mll.forge.install_forge_version(fv, str(GAME_DIR), callback=cb, java=java)
        return version_id

    raise RuntimeError(f"Loader no soportado: {loader}")


# ---------------- Login ----------------
def microsoft_login(cfg, ask_url):
    if cfg.get("refresh_token"):
        try:
            res = mll.microsoft_account.complete_refresh(
                CLIENT_ID, None, REDIRECT_URI, cfg["refresh_token"])
            return res
        except Exception:
            pass
    url, state, verifier = mll.microsoft_account.get_secure_login_data(
        CLIENT_ID, REDIRECT_URI)
    webbrowser.open(url)
    redirected = ask_url()
    if not redirected:
        raise RuntimeError("Login cancelado")
    code = mll.microsoft_account.parse_auth_code_url(redirected, state)
    return mll.microsoft_account.complete_login(
        CLIENT_ID, None, REDIRECT_URI, code, verifier)


def offline_uuid(name):
    return str(uuid.uuid3(uuid.NAMESPACE_OID, "OfflinePlayer:" + name))


# ---------------- Lanzar ----------------
def launch(version_id, manifest, account, ram_mb):
    options = {
        "username": account["name"],
        "uuid": account["id"],
        "token": account["token"],
        "gameDirectory": str(GAME_DIR),
        "jvmArguments": [f"-Xmx{ram_mb}M", f"-Xms{min(ram_mb, 1024)}M"],
    }
    cmd = mll.command.get_minecraft_command(version_id, str(GAME_DIR), options)

    server = manifest.get("server")
    if server:
        try:
            parts = tuple(int(x) for x in manifest["minecraft_version"].split(".")[:2])
        except ValueError:
            parts = (1, 20)
        if parts >= (1, 20):
            cmd += ["--quickPlayMultiplayer", server]
        else:
            host, _, port = server.partition(":")
            cmd += ["--server", host, "--port", port or "25565"]

    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000  # sin ventana de consola
    subprocess.Popen(cmd, cwd=str(GAME_DIR), **kwargs)


# ---------------- Interfaz ----------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} Launcher")
        self.geometry("460x330")
        self.resizable(False, False)
        self.cfg = load_json(CONFIG_FILE, {"ram": 4096, "offline": True, "nick": "Jugador"})

        ttk.Label(self, text=APP_NAME, font=("Segoe UI", 20, "bold")).pack(pady=(14, 4))
        self.info = ttk.Label(self, text="Consultando servidor...")
        self.info.pack()

        frm = ttk.Frame(self)
        frm.pack(pady=10)
        self.offline = tk.BooleanVar(value=self.cfg["offline"])
        ttk.Checkbutton(frm, text="Modo offline (servidor no premium)",
                        variable=self.offline).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(frm, text="Nick (offline):").grid(row=1, column=0, sticky="w")
        self.nick = tk.StringVar(value=self.cfg["nick"])
        ttk.Entry(frm, textvariable=self.nick, width=22).grid(row=1, column=1, pady=2)
        ttk.Label(frm, text="RAM (MB):").grid(row=2, column=0, sticky="w")
        self.ram = tk.IntVar(value=self.cfg["ram"])
        ttk.Spinbox(frm, from_=1024, to=16384, increment=512,
                    textvariable=self.ram, width=10).grid(row=2, column=1, sticky="w", pady=2)

        self.bar = ttk.Progressbar(self, length=400)
        self.bar.pack(pady=8)
        self.status = ttk.Label(self, text="Listo")
        self.status.pack()
        self.btn = ttk.Button(self, text="JUGAR", command=self.on_play)
        self.btn.pack(pady=12, ipadx=30, ipady=6)

        threading.Thread(target=self.check_updates, daemon=True).start()

    # helpers thread-safe
    def set_status(self, t):
        self.after(0, lambda: self.status.config(text=t))

    def set_progress(self, v, total):
        def f():
            self.bar.config(maximum=max(total, 1), value=v)
        self.after(0, f)

    def ask_url(self):
        ev, box = threading.Event(), {}

        def dialog():
            box["v"] = simpledialog.askstring(
                "Login Microsoft",
                "Inicia sesión en el navegador. Al terminar, copia la URL completa\n"
                "de la barra de direcciones (empieza con http://localhost) y pégala aquí:",
                parent=self)
            ev.set()
        self.after(0, dialog)
        ev.wait()
        return box.get("v")

    def check_updates(self):
        try:
            m = fetch_manifest()
            state = load_json(STATE_FILE, {})
            new = state.get("manifest_version") != m.get("version")
            txt = f"MC {m['minecraft_version']} · {m.get('loader','fabric')} · {len(m.get('mods', []))} mods"
            if new:
                txt += "  — ¡actualización disponible!"
            self.after(0, lambda: self.info.config(text=txt))
        except Exception as e:
            self.after(0, lambda: self.info.config(text=f"Sin conexión al manifest: {e}"))

    def on_play(self):
        self.btn.config(state="disabled")
        self.cfg.update(ram=self.ram.get(), offline=self.offline.get(), nick=self.nick.get())
        save_json(CONFIG_FILE, self.cfg)
        threading.Thread(target=self.run_flow, daemon=True).start()

    def run_flow(self):
        try:
            self.set_status("Comprobando actualizaciones...")
            manifest = fetch_manifest()

            if self.cfg["offline"]:
                name = self.cfg["nick"].strip() or "Jugador"
                account = {"name": name, "id": offline_uuid(name), "token": "0"}
            else:
                self.set_status("Iniciando sesión...")
                res = microsoft_login(self.cfg, self.ask_url)
                self.cfg["refresh_token"] = res.get("refresh_token")
                save_json(CONFIG_FILE, self.cfg)
                account = {"name": res["name"], "id": res["id"], "token": res["access_token"]}

            version_id = ensure_game(manifest, self.set_status, self.set_progress)
            sync_mods(manifest, self.set_status, self.set_progress)

            self.set_status("Iniciando Minecraft...")
            launch(version_id, manifest, account, self.cfg["ram"])
            self.set_status("¡Juego iniciado! Entrando al servidor...")
        except Exception as e:
            self.after(0, lambda: messagebox.showerror("Error", str(e)))
            self.set_status("Error")
        finally:
            self.after(0, lambda: self.btn.config(state="normal"))


if __name__ == "__main__":
    App().mainloop()
