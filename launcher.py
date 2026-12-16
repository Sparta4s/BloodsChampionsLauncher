"""
Launcher de Minecraft con sincronización automática de mods.
- Instala Minecraft + Fabric/Forge
- Descarga/actualiza/elimina mods según un manifest.json remoto
- Se conecta directo al servidor al pulsar JUGAR
"""
import hashlib
import math
import os
import random
import re
import json
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from urllib.parse import urljoin
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from tkinter import font as tkfont

import requests
import minecraft_launcher_lib as mll
from PIL import Image, ImageTk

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
APP_VERSION = "1.0.3"  # el workflow lo reemplaza con el nombre del tag al compilar
UPDATE_API = "https://api.github.com/repos/Sparta4s/BloodsChampionsLauncher/releases/latest"
INITIAL_SIZE = (1050, 660)  # tamaño inicial de la ventana (el jugador puede cambiarlo; se reduce sola si la pantalla es pequeña)
EXE_ASSET = "BCLauncher.exe"  # nombre del .exe subido a la Release (ver build-exe.yml)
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


# ---------------- Auto-actualización del launcher ----------------
def parse_version(v):
    nums = [int(n) for n in re.findall(r"\d+", str(v))[:3]]
    return tuple(nums + [0] * (3 - len(nums)))


def cleanup_old_exe():
    """Borra el .exe viejo que quedó de la actualización anterior."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        try:
            exe.with_name(exe.name + ".old").unlink(missing_ok=True)
        except Exception:
            pass


def check_launcher_update():
    """Devuelve (version, url_exe, sha256) si hay una Release más nueva; si no, None."""
    if not getattr(sys, "frozen", False):
        return None  # ejecutando como script .py, no como .exe
    r = requests.get(UPDATE_API, timeout=10,
                     headers={"Accept": "application/vnd.github+json"})
    r.raise_for_status()
    rel = r.json()
    latest = rel["tag_name"]
    if parse_version(latest) <= parse_version(APP_VERSION):
        return None
    assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
    if EXE_ASSET not in assets or EXE_ASSET + ".sha256" not in assets:
        return None
    sha = requests.get(assets[EXE_ASSET + ".sha256"], timeout=10).text.split()[0].lower()
    return latest, assets[EXE_ASSET], sha


def download_and_replace(url, sha, progress):
    """Descarga el .exe nuevo, verifica el hash y lo deja en lugar del actual.
    Windows no deja borrar un .exe en uso, pero sí renombrarlo."""
    exe = Path(sys.executable)
    new = exe.with_name(exe.name + ".new")
    old = exe.with_name(exe.name + ".old")
    with requests.get(url, stream=True, timeout=30) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0))
        done = 0
        with open(new, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
                done += len(chunk)
                progress(done, total)
    if sha256_of(new) != sha:
        new.unlink(missing_ok=True)
        raise RuntimeError("La descarga del launcher está corrupta (hash incorrecto)")
    old.unlink(missing_ok=True)
    os.replace(exe, old)
    try:
        os.replace(new, exe)
    except Exception:
        os.replace(old, exe)  # deshacer si algo falla
        raise


def restart_self():
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")  # proceso "limpio" (PyInstaller >= 6.9)
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([sys.executable], env=env, close_fds=True, creationflags=flags)


# ---------------- Manifest y mods ----------------
def fetch_manifest():
    r = requests.get(MANIFEST_URL, timeout=20)
    r.raise_for_status()
    return r.json()


def sync_files(entries, dest_dir, state_key, status, progress, label):
    """Descarga/actualiza archivos de una lista y borra los gestionados que ya no están."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    state = load_json(STATE_FILE, {})
    wanted = {m["filename"] for m in entries}

    for name in state.get(state_key, []):
        if name not in wanted:
            p = dest_dir / name
            if p.exists():
                status(f"Eliminando {label} antiguo: {name}")
                p.unlink()

    total = len(entries)
    for i, item in enumerate(entries, 1):
        dest = dest_dir / item["filename"]
        expected = item.get("sha256", "").lower()
        progress(i - 1, total)
        if dest.exists() and (not expected or sha256_of(dest) == expected):
            continue
        status(f"Descargando {label} {i}/{total}: {item['filename']}")
        url = urljoin(MANIFEST_URL, item["url"])
        tmp = dest.with_suffix(dest.suffix + ".part")
        with requests.get(url, stream=True, timeout=30) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
        if expected and sha256_of(tmp) != expected:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"Hash incorrecto en {item['filename']}")
        tmp.replace(dest)
    progress(total, total)

    state = load_json(STATE_FILE, {})
    state[state_key] = sorted(wanted)
    save_json(STATE_FILE, state)


def sync_mods(manifest, status, progress):
    sync_files(manifest.get("mods", []), MODS_DIR, "managed", status, progress, "mod")
    state = load_json(STATE_FILE, {})
    state["manifest_version"] = manifest.get("version")
    save_json(STATE_FILE, state)


def sync_shaders(manifest, status, progress):
    """Sincroniza la carpeta shaderpacks y deja seleccionado el shader del manifest."""
    sync_files(manifest.get("shaderpacks", []), GAME_DIR / "shaderpacks",
               "managed_shaders", status, progress, "shader")
    apply_shader_selection(manifest)


def apply_shader_selection(manifest):
    """Activa el shader en Oculus, solo cuando el shader del manifest cambia
    (así el jugador puede desactivarlo después si quiere)."""
    shader = manifest.get("shader_pack")
    if not shader:
        return
    state = load_json(STATE_FILE, {})
    if state.get("applied_shader") == shader:
        return
    cfg_dir = GAME_DIR / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    path = cfg_dir / "oculus.properties"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    wanted = {"enableShaders": "true", "shaderPack": shader}
    out, seen = [], set()
    for line in lines:
        key = line.split("=", 1)[0].strip()
        if "=" in line and key in wanted:
            out.append(f"{key}={wanted[key]}")
            seen.add(key)
        else:
            out.append(line)
    for key, val in wanted.items():
        if key not in seen:
            out.append(f"{key}={val}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    state["applied_shader"] = shader
    save_json(STATE_FILE, state)


def sync_resourcepacks(manifest, status, progress):
    """Sincroniza la carpeta resourcepacks y deja activado el pack del manifest."""
    sync_files(manifest.get("resourcepacks", []), GAME_DIR / "resourcepacks",
               "managed_resourcepacks", status, progress, "pack de texturas")
    apply_resourcepack_selection(manifest)


def apply_resourcepack_selection(manifest):
    """Activa el pack en options.txt solo cuando el pack del manifest cambia
    (así el jugador puede desactivarlo después si quiere)."""
    pack = manifest.get("resource_pack")
    if not pack:
        return
    state = load_json(STATE_FILE, {})
    prev = state.get("applied_resourcepack")
    if prev == pack:
        return
    path = GAME_DIR / "options.txt"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    packs, idx = ["vanilla"], None
    for i, line in enumerate(lines):
        if line.startswith("resourcePacks:"):
            idx = i
            try:
                packs = json.loads(line.split(":", 1)[1])
            except Exception:
                pass
    if prev:
        packs = [x for x in packs if x != f"file/{prev}"]
    entry = f"file/{pack}"
    if entry not in packs:
        packs.append(entry)  # el último de la lista es el de mayor prioridad
    new_line = "resourcePacks:" + json.dumps(packs, separators=(",", ":"), ensure_ascii=False)
    if idx is None:
        lines.append(new_line)
    else:
        lines[idx] = new_line
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    state["applied_resourcepack"] = pack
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



def ensure_server_entry(manifest, status):
    """Agrega el servidor a la lista de Multijugador (servers.dat) si no existe."""
    server = manifest.get("server")
    if not server:
        return
    name = manifest.get("server_name") or APP_NAME
    path = GAME_DIR / "servers.dat"
    try:
        import nbtlib
        from nbtlib import tag
        if path.exists():
            f = nbtlib.load(str(path), gzipped=False)
        else:
            f = nbtlib.File({"servers": tag.List[tag.Compound]([])})
        if "servers" not in f:
            f["servers"] = tag.List[tag.Compound]([])
        servers = f["servers"]
        for entry in servers:
            if str(entry.get("ip", "")) == server:
                entry["name"] = tag.String(name)
                break
        else:
            servers.insert(0, tag.Compound({"name": tag.String(name), "ip": tag.String(server)}))
        f.save(str(path), gzipped=False)
    except Exception as e:
        status(f"No se pudo agregar el servidor a la lista: {e}")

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
    if server and manifest.get("auto_join", True):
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


# ---------------- Tema (apariencia remota) ----------------
THEME_URL = urljoin(MANIFEST_URL, "theme.json")
THEME_DIR = BASE / "theme"
THEME_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_THEME = {
    "title": APP_NAME,
    "window_title": APP_NAME,  # texto de la barra de título de la ventana
    "title_effect": "fire",    # "fire" = letras en llamas, "none" = texto normal
    "fire": {},                # ajustes del fuego (ver FIRE_DEFAULTS), todo opcional
    "subtitle": "",
    "news": "",
    "window_size": "460x400",
    "bg_color": "#14161c",
    "panel_color": "#1d2029",
    "fg_color": "#ffffff",
    "muted_color": "#9aa0ad",
    "accent_color": "#c0392b",
    "button_text_color": "#ffffff",
    "font": "Segoe UI",
    "play_text": "JUGAR",
    "background_image": "",
    "logo_image": "",
    "logo_height": 90,
    "show_options": True,   # mostrar el panel de nick/RAM/offline
    "elements": [],         # textos y botones extra definidos desde theme.json
}


def load_cached_theme():
    t = dict(DEFAULT_THEME)
    t.update(load_json(THEME_DIR / "theme.json", {}))
    return t


def fetch_theme():
    """Descarga theme.json y sus imágenes; si no hay internet usa lo guardado."""
    try:
        r = requests.get(THEME_URL, timeout=10)
        r.raise_for_status()
        remote = r.json()
    except Exception:
        return load_cached_theme()
    theme = dict(DEFAULT_THEME)
    theme.update(remote)
    for key in ("background_image", "logo_image"):
        rel = theme.get(key)
        if not rel:
            continue
        try:
            rr = requests.get(urljoin(THEME_URL, rel), timeout=15)
            rr.raise_for_status()
            (THEME_DIR / Path(rel).name).write_bytes(rr.content)
        except Exception:
            pass
    save_json(THEME_DIR / "theme.json", remote)
    return theme


def theme_signature(theme):
    h = hashlib.sha256(json.dumps(theme, sort_keys=True).encode())
    for key in ("background_image", "logo_image"):
        if theme.get(key):
            p = THEME_DIR / Path(theme[key]).name
            if p.exists():
                h.update(p.read_bytes())
    return h.hexdigest()


def theme_image_path(theme, key):
    if not theme.get(key):
        return None
    p = THEME_DIR / Path(theme[key]).name
    return p if p.exists() else None


# ---------------- Texto con letras en llamas ----------------
def _lerp_color(c1, c2, k):
    k = max(0.0, min(1.0, k))
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(a[j] + (b[j] - a[j]) * k) for j in range(3))


FIRE_DEFAULTS = {
    "layers": 12,      # capas por letra: más = llama más suave (2 a 30)
    "embers": 36,      # cantidad de brasas (0 a 80)
    "height": 1.0,     # altura de las llamas (0.3 a 3)
    "fps": 22,         # fotogramas por segundo (8 a 40)
    "colors": ["#3d0900", "#8b1a00", "#d9480f", "#ff7a18", "#ffb020"],  # llama, de atrás hacia adelante
    "core": ["#ffd23f", "#fff7c2"],                                    # color de la letra (parpadea entre los dos)
    "ember_colors": ["#fff1a8", "#ffb020", "#ff6a00", "#a31d05", "#2a0700"],  # brasa nueva -> apagada
}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _gradient(stops, k):
    k = max(0.0, min(1.0, k))
    if len(stops) == 1:
        return stops[0]
    pos = k * (len(stops) - 1)
    i = min(int(pos), len(stops) - 2)
    return _lerp_color(stops[i], stops[i + 1], pos - i)


def fire_options(raw):
    """Mezcla lo que venga en theme.json ("fire") con los valores por defecto, validando todo."""
    raw = raw if isinstance(raw, dict) else {}
    opts = {}
    for key, default in FIRE_DEFAULTS.items():
        val = raw.get(key, default)
        try:
            if key in ("layers", "embers", "fps"):
                lo, hi = {"layers": (2, 30), "embers": (0, 80), "fps": (8, 40)}[key]
                val = max(lo, min(hi, int(val)))
            elif key == "height":
                val = max(0.3, min(3.0, float(val)))
            else:
                if not (isinstance(val, list) and len(val) >= 2 and
                        all(isinstance(c, str) and _HEX.match(c) for c in val)):
                    val = default
        except Exception:
            val = default
        opts[key] = val
    return opts


class FireTitle:
    """Cada letra se dibuja en varias capas que se estiran hacia arriba y cambian de
    color (efecto de llama), más brasas que suben y se apagan.
    Todo se ajusta desde theme.json con la clave "fire" (ver FIRE_DEFAULTS)."""

    def __init__(self, app, canvas, cx, y, text, family, size, scale, opts=None):
        o = opts or fire_options(None)
        self.app, self.c, self.y, self.s = app, canvas, y, scale
        self.n_layers, self.height = o["layers"], o["height"]
        self.tick_ms = int(1000 / o["fps"])
        self.colors, self.core, self.ember_colors = o["colors"], o["core"], o["ember_colors"]
        self.job = None
        self.font = tkfont.Font(family=family, size=size, weight="bold")
        widths = [self.font.measure(ch) for ch in text]
        x = cx - sum(widths) / 2
        self.letters = []  # (centro_x, ancho, [items de texto])
        for ch, w in zip(text, widths):
            lx = x + w / 2
            x += w
            if ch.strip():
                items = [canvas.create_text(lx, y, text=ch, font=self.font, anchor="n")
                         for _ in range(self.n_layers)]
                self.letters.append((lx, w, items))
        self.embers = []
        for _ in range(o["embers"]):
            oid = canvas.create_oval(0, 0, 0, 0, outline="", fill=self.ember_colors[0])
            e = {"id": oid}
            self._reset_ember(e, random.random())
            self.embers.append(e)
        self.tick()

    def _reset_ember(self, e, life_frac=1.0):
        if self.letters:
            lx, w, _ = random.choice(self.letters)
        else:
            lx, w = self.c.winfo_width() / 2, 10
        e["x"] = lx + random.uniform(-w / 2, w / 2)
        e["y"] = self.y + random.uniform(-0.05, 0.45) * self.font.metrics("linespace")
        e["vy"] = -random.uniform(0.5, 1.5) * self.s * self.height
        e["ph"] = random.uniform(0, 6.28)
        e["max"] = random.uniform(0.5, 1.2)
        e["life"] = e["max"] * life_frac

    def stop(self):
        if self.job is not None:
            try:
                self.app.after_cancel(self.job)
            except Exception:
                pass
            self.job = None

    def tick(self):
        t, s, c = time.time(), self.s, self.c
        try:
            for i, (lx, w, items) in enumerate(self.letters):
                # parpadeo irregular propio de cada letra (0 a 1)
                fl = (math.sin(t * 6.5 + i * 1.7) + 0.6 * math.sin(t * 10.3 + i * 2.9)
                      + 0.4 * math.sin(t * 16.1 + i * 0.7) + 2.0) / 4.0
                reach = s * self.height * (6 + 12 * fl)  # cuánto se estira la llama hacia arriba
                n = len(items)
                for k, it in enumerate(items):
                    frac = k / (n - 1)  # 0 = capa de atrás, 1 = capa de adelante
                    wob = (math.sin(t * 9 + i + k * 0.5)
                           + 0.5 * math.sin(t * 14 + i * 1.7 + k * 0.8)) * s * 1.1 * (1 - frac)
                    c.coords(it, lx + wob, self.y - reach * (1 - frac) ** 1.4)
                    if k < n - 1:
                        col = _gradient(self.colors, k / max(1, n - 2))
                    else:
                        col = _lerp_color(self.core[0], self.core[-1], fl)
                    c.itemconfigure(it, fill=col)
            dt = self.tick_ms / 1000
            for e in self.embers:
                e["life"] -= dt
                if e["life"] <= 0:
                    self._reset_ember(e)
                e["x"] += math.sin(t * 7 + e["ph"]) * s * 0.5
                e["y"] += e["vy"]
                age = 1 - max(0.0, e["life"]) / e["max"]  # 0 = nueva, 1 = apagándose
                r = max(0.5, s * (1.9 - 1.4 * age))
                c.coords(e["id"], e["x"] - r, e["y"] - r, e["x"] + r, e["y"] + r)
                c.itemconfigure(e["id"], fill=_gradient(self.ember_colors, age))
        except tk.TclError:
            return  # el canvas ya no existe (se reconstruyó la interfaz)
        self.job = self.app.after(self.tick_ms, self.tick)


# ---------------- Interfaz ----------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.resizable(True, True)
        self.cfg = load_json(CONFIG_FILE, {})
        self.cfg.setdefault("ram", 4096)
        self.cfg.setdefault("nick", "Jugador")
        self.nick = tk.StringVar(value=self.cfg["nick"])
        self.ram = tk.IntVar(value=self.cfg["ram"])
        self.busy = False
        self.info_text = "Consultando servidor..."
        self.status_text = "Listo"
        self.theme = load_cached_theme()
        self.sig = theme_signature(self.theme)
        self.canvas = None
        self.s = 1.0
        self._base = None          # tamaño base del diseño (window_size)
        self._cur = None           # tamaño actual de la ventana
        self._resize_job = None
        self.bar_visible = False
        self.progress = (0, 1)
        self.fire = None
        self.build_ui()
        self.bind("<Configure>", self.on_configure)
        threading.Thread(target=self.startup, daemon=True).start()

    # ---------- construcción de la interfaz ----------
    def px(self, n):
        return int(n * self.s)

    def build_ui(self, size=None):
        t = self.theme
        try:
            W0, H0 = (int(x) for x in t["window_size"].lower().split("x"))
        except Exception:
            W0, H0 = 460, 400
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        if self._base != (W0, H0):
            # primera vez (o el tema cambió el tamaño base): tamaño inicial y centrado
            self._base = (W0, H0)
            W = max(W0, min(INITIAL_SIZE[0], sw - 40))
            H = max(H0, min(INITIAL_SIZE[1], sh - 80))
            self.minsize(W0, H0)
            self.geometry(f"{W}x{H}+{(sw - W) // 2}+{max(0, (sh - H) // 2 - 20)}")
        elif size:
            W, H = size            # el jugador redimensionó la ventana
        else:
            W, H = self._cur       # solo se reconstruye (por ejemplo, tema nuevo)
        self._cur = (W, H)
        # la interfaz se escala según el tamaño de la ventana
        self.s = max(0.5, min(W / W0, H / H0))
        px = self.px
        self.title(t["window_title"])
        if self.fire:
            self.fire.stop()
            self.fire = None
        if self.canvas is not None:
            self.canvas.destroy()
        c = tk.Canvas(self, width=W, height=H, bg=t["bg_color"], highlightthickness=0)
        c.pack(fill="both", expand=True)
        self.canvas = c
        self._imgs = []
        font, fg, muted = t["font"], t["fg_color"], t["muted_color"]

        # fondo
        p = theme_image_path(t, "background_image")
        if p:
            try:
                img = Image.open(p).convert("RGB")
                k = max(W / img.width, H / img.height)
                img = img.resize((int(img.width * k) + 1, int(img.height * k) + 1), Image.LANCZOS)
                l, tp = (img.width - W) // 2, (img.height - H) // 2
                ph = ImageTk.PhotoImage(img.crop((l, tp, l + W, tp + H)))
                self._imgs.append(ph)
                c.create_image(0, 0, image=ph, anchor="nw")
            except Exception:
                pass

        # logo o título
        y = px(18)
        logo_ok = False
        p = theme_image_path(t, "logo_image")
        if p:
            try:
                img = Image.open(p).convert("RGBA")
                k = min(px(int(t["logo_height"])) / img.height, (W - px(40)) / img.width)
                img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)
                ph = ImageTk.PhotoImage(img)
                self._imgs.append(ph)
                c.create_image(W // 2, y, image=ph, anchor="n")
                y += img.height + px(8)
                logo_ok = True
            except Exception:
                pass
        if not logo_ok:
            if t.get("title_effect", "fire") == "fire":
                y += px(12)  # espacio para que se vean las llamas
                self.fire = FireTitle(self, c, W // 2, y, t["title"], font, px(22), self.s,
                                      fire_options(t.get("fire")))
            else:
                c.create_text(W // 2, y, text=t["title"], fill=fg, font=(font, px(22), "bold"), anchor="n")
            y += px(48)
        if t["subtitle"]:
            c.create_text(W // 2, y, text=t["subtitle"], fill=muted, font=(font, px(10)), anchor="n")
            y += px(24)
        self.info_id = c.create_text(W // 2, y, text=self.info_text, fill=muted,
                                     font=(font, px(9)), anchor="n")
        y += px(26)
        if t["news"]:
            nid = c.create_text(W // 2, y, text=t["news"], fill=fg, font=(font, px(10)),
                                width=W - px(60), anchor="n", justify="center")
            y = c.bbox(nid)[3] + px(12)

        # textos y botones definidos remotamente en theme.json
        y = self.render_elements(c, W, y)

        # panel de opciones (nick y RAM)
        if t.get("show_options", True):
            self.build_options_panel(c, W, y)
        self.build_bottom(c, W, H)

    def build_options_panel(self, c, W, y):
        t, px = self.theme, self.px
        font, fg = t["font"], t["fg_color"]
        panel = tk.Frame(c, bg=t["panel_color"], padx=px(14), pady=px(10))
        tk.Label(panel, text="Nick:", bg=t["panel_color"], fg=fg,
                 font=(font, px(9))).grid(row=0, column=0, sticky="w", pady=px(3))
        tk.Entry(panel, textvariable=self.nick, width=22, bg="#2a2e3a", fg=fg,
                 insertbackground=fg, relief="flat", font=(font, px(9))
                 ).grid(row=0, column=1, padx=(px(8), 0))
        tk.Label(panel, text="RAM (MB):", bg=t["panel_color"], fg=fg,
                 font=(font, px(9))).grid(row=1, column=0, sticky="w", pady=px(3))
        tk.Spinbox(panel, from_=1024, to=16384, increment=512, textvariable=self.ram,
                   width=10, bg="#2a2e3a", fg=fg, buttonbackground="#2a2e3a",
                   relief="flat", font=(font, px(9))
                   ).grid(row=1, column=1, sticky="w", padx=(px(8), 0))
        c.create_window(W // 2, y, window=panel, anchor="n")

    def build_bottom(self, c, W, H):
        t, px = self.theme, self.px
        font, fg = t["font"], t["fg_color"]
        # botón JUGAR (abajo del todo)
        self.btn = tk.Button(c, text=t["play_text"], command=self.on_play,
                             bg=t["accent_color"], fg=t["button_text_color"],
                             activebackground=t["accent_color"],
                             activeforeground=t["button_text_color"],
                             relief="flat", font=(font, px(13), "bold"), cursor="hand2",
                             width=16, pady=px(6),
                             state="disabled" if self.busy else "normal")
        c.create_window(W // 2, H - px(16), window=self.btn, anchor="s")

        # barra de progreso (encima del botón; solo se ve mientras trabaja)
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("BC.Horizontal.TProgressbar", troughcolor=t["panel_color"],
                        background=t["accent_color"], bordercolor=t["panel_color"],
                        lightcolor=t["accent_color"], darkcolor=t["accent_color"],
                        thickness=px(14))
        self.bar = ttk.Progressbar(c, length=W - px(60), style="BC.Horizontal.TProgressbar")
        self.update_idletasks()
        bar_bottom = H - px(16) - self.btn.winfo_reqheight() - px(12)
        self.bar_id = c.create_window(W // 2, bar_bottom, window=self.bar, anchor="s",
                                      state="normal" if self.bar_visible else "hidden")
        v, total = self.progress
        self.bar.config(maximum=max(total, 1), value=v)

        # texto de estado (encima de la barra)
        self.status_id = c.create_text(W // 2, bar_bottom - self.bar.winfo_reqheight() - px(8),
                                       text=self.status_text, fill=fg,
                                       font=(font, px(9)), anchor="s")

        # versión del launcher (esquina inferior derecha)
        c.create_text(W - px(10), H - px(8), text=f"v{APP_VERSION}", fill=t["muted_color"],
                      font=(font, px(8)), anchor="se")

    def on_configure(self, e):
        """Reconstruye la interfaz cuando el jugador cambia el tamaño de la ventana."""
        if e.widget is not self or e.width < 100 or e.height < 100:
            return
        size = (e.width, e.height)
        if size == self._cur:
            return
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(120, lambda: self.apply_resize(size))

    def apply_resize(self, size):
        self._resize_job = None
        if size != self._cur:
            self.build_ui(size)

    # ---------- elementos dinámicos (theme.json -> "elements") ----------
    def run_action(self, el):
        """Solo se permiten estas acciones; cualquier otra se ignora (seguridad)."""
        act = el.get("action")
        if act == "open_url":
            url = str(el.get("url", ""))
            if url.startswith(("https://", "http://")):
                webbrowser.open(url)
        elif act == "open_folder":
            if sys.platform == "win32":
                os.startfile(str(GAME_DIR))
        elif act == "play":
            if not self.busy:
                self.on_play()

    def render_elements(self, c, W, y):
        t, px = self.theme, self.px
        font, fg = t["font"], t["fg_color"]
        for el in t.get("elements", []):
            try:
                kind = el.get("type")
                if kind == "text":
                    weight = "bold" if el.get("bold") else "normal"
                    tid = c.create_text(W // 2, y, text=str(el.get("text", "")),
                                        fill=el.get("color", fg),
                                        font=(font, px(int(el.get("size", 10))), weight),
                                        width=W - px(60), anchor="n", justify="center")
                    y = c.bbox(tid)[3] + px(int(el.get("gap", 8)))
                elif kind == "buttons":
                    btns = []
                    for b in el.get("items", []):
                        primary = b.get("style", "secondary") == "primary"
                        bg = t["accent_color"] if primary else "#2a2e3a"
                        btns.append(tk.Button(
                            c, text=str(b.get("text", "")),
                            command=lambda b=b: self.run_action(b),
                            bg=bg, fg=t["button_text_color"],
                            activebackground=bg, activeforeground=t["button_text_color"],
                            relief="flat", cursor="hand2", font=(font, px(9), "bold"),
                            padx=px(10), pady=px(3)))
                    if not btns:
                        continue
                    self.update_idletasks()
                    gap = px(8)
                    total = sum(b.winfo_reqwidth() for b in btns) + gap * (len(btns) - 1)
                    x = (W - total) // 2
                    for b in btns:
                        c.create_window(x, y, window=b, anchor="nw")
                        x += b.winfo_reqwidth() + gap
                    y += max(b.winfo_reqheight() for b in btns) + px(int(el.get("gap", 10)))
            except Exception:
                continue  # un elemento mal escrito no debe romper todo el launcher
        return y

    # ---------- helpers thread-safe ----------
    def set_status(self, text):
        def f():
            self.status_text = text
            try:
                self.canvas.itemconfig(self.status_id, text=text)
            except Exception:
                pass
        self.after(0, f)

    def set_info(self, text):
        def f():
            self.info_text = text
            try:
                self.canvas.itemconfig(self.info_id, text=text)
            except Exception:
                pass
        self.after(0, f)

    def set_progress(self, v, total):
        def f():
            self.progress = (v, total)
            try:
                if not self.bar_visible:
                    self.bar_visible = True
                    self.canvas.itemconfigure(self.bar_id, state="normal")
                self.bar.config(maximum=max(total, 1), value=v)
            except Exception:
                pass
        self.after(0, f)

    def hide_bar(self):
        """Oculta la barra y la reinicia (cuando termina el trabajo)."""
        def f():
            self.bar_visible = False
            self.progress = (0, 1)
            try:
                self.canvas.itemconfigure(self.bar_id, state="hidden")
                self.bar.config(maximum=1, value=0)
            except Exception:
                pass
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

    def ask_yes_no(self, title, text):
        ev, box = threading.Event(), {}

        def dialog():
            box["v"] = messagebox.askyesno(title, text, parent=self)
            ev.set()
        self.after(0, dialog)
        ev.wait()
        return box.get("v", False)

    def try_self_update(self):
        """True si se descargó una versión nueva y el launcher se está reiniciando."""
        try:
            upd = check_launcher_update()
        except Exception:
            return False  # sin internet o API caída: seguimos normal
        if not upd:
            return False
        ver, url, sha = upd
        if not self.ask_yes_no("Actualización del launcher",
                               f"Hay una versión nueva del launcher ({ver}).\n¿Actualizar ahora?"):
            return False
        self.busy = True
        self.after(0, lambda: self.btn.config(state="disabled"))
        try:
            self.set_status(f"Descargando launcher {ver}...")
            download_and_replace(url, sha, self.set_progress)
            restart_self()
            self.after(0, self.destroy)
            return True
        except Exception as e:
            self.busy = False
            msg = str(e)
            self.after(0, lambda: (self.btn.config(state="normal"),
                                   messagebox.showerror("Error", f"No se pudo actualizar el launcher: {msg}")))
            self.set_status("Error al actualizar el launcher")
            self.hide_bar()
            return False

    # ---------- arranque: tema + actualizaciones ----------
    def startup(self):
        if self.try_self_update():
            return
        theme = fetch_theme()
        sig = theme_signature(theme)
        if sig != self.sig:
            self.after(0, lambda: self.apply_theme(theme, sig))
        self.check_updates()

    def apply_theme(self, theme, sig):
        if self.busy:
            return
        self.theme, self.sig = theme, sig
        self.build_ui()

    def check_updates(self):
        try:
            m = fetch_manifest()
            state = load_json(STATE_FILE, {})
            txt = f"MC {m['minecraft_version']} · {m.get('loader', 'fabric')} · {len(m.get('mods', []))} mods"
            if state.get("manifest_version") != m.get("version"):
                txt += "  — ¡actualización disponible!"
            self.set_info(txt)
        except Exception as e:
            self.set_info(f"Sin conexión al manifest: {e}")

    # ---------- jugar ----------
    def on_play(self):
        self.busy = True
        self.btn.config(state="disabled")
        self.cfg.update(ram=self.ram.get(), nick=self.nick.get())
        save_json(CONFIG_FILE, self.cfg)
        threading.Thread(target=self.run_flow, daemon=True).start()

    def run_flow(self):
        try:
            self.set_status("Comprobando actualizaciones...")
            manifest = fetch_manifest()

            name = self.cfg["nick"].strip() or "Jugador"
            account = {"name": name, "id": offline_uuid(name), "token": "0"}

            version_id = ensure_game(manifest, self.set_status, self.set_progress)
            sync_mods(manifest, self.set_status, self.set_progress)
            self.set_info(f"MC {manifest['minecraft_version']} · {manifest.get('loader', 'fabric')} · "
                          f"{len(manifest.get('mods', []))} mods")  # ya está al día
            sync_shaders(manifest, self.set_status, self.set_progress)
            sync_resourcepacks(manifest, self.set_status, self.set_progress)

            ensure_server_entry(manifest, self.set_status)
            self.set_status("Iniciando Minecraft...")
            launch(version_id, manifest, account, self.cfg["ram"])
            self.set_status("¡Juego iniciado!")
        except Exception as e:
            msg = str(e)
            self.after(0, lambda: messagebox.showerror("Error", msg))
            self.set_status("Error")
        finally:
            self.busy = False
            self.hide_bar()
            self.after(0, lambda: self.btn.config(state="normal"))


if __name__ == "__main__":
    cleanup_old_exe()
    App().mainloop()
