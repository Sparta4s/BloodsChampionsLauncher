"""
Herramienta para el DUEÑO del servidor: genera manifest.json a partir de tu carpeta de mods.

Uso:
  python make_manifest.py ./mods --base-url https://TU-DOMINIO.com/mods/ \
      --mc 1.20.1 --loader fabric --server play.tuserver.com:25565

Luego sube manifest.json y la carpeta mods/ a tu hosting.
Cada vez que agregues/quites/cambies un mod, vuelve a ejecutarlo y sube de nuevo:
el "version" sube solo y todos los jugadores se actualizan al pulsar JUGAR.
"""
import argparse, hashlib, json
from pathlib import Path
from urllib.parse import quote

p = argparse.ArgumentParser()
p.add_argument("mods_dir")
p.add_argument("--base-url", required=True, help="URL pública donde estarán los .jar (termina en /)")
p.add_argument("--mc", required=True, help="Versión de Minecraft, ej. 1.20.1")
p.add_argument("--loader", default="fabric", choices=["fabric", "forge"])
p.add_argument("--loader-version", default=None)
p.add_argument("--server", required=True, help="ip:puerto del servidor")
p.add_argument("--out", default="manifest.json")
a = p.parse_args()

old = {}
if Path(a.out).exists():
    old = json.loads(Path(a.out).read_text(encoding="utf-8"))

mods = []
for jar in sorted(Path(a.mods_dir).glob("*.jar")):
    h = hashlib.sha256(jar.read_bytes()).hexdigest()
    mods.append({"filename": jar.name, "url": a.base_url.rstrip("/") + "/" + quote(jar.name), "sha256": h})

manifest = {
    "version": old.get("version", 0),
    "minecraft_version": a.mc,
    "loader": a.loader,
    "loader_version": a.loader_version,
    "server": a.server,
    "mods": mods,
}
if {k: v for k, v in manifest.items() if k != "version"} != {k: v for k, v in old.items() if k != "version"}:
    manifest["version"] = old.get("version", 0) + 1
Path(a.out).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print(f"OK: {len(mods)} mods, versión {manifest['version']} -> {a.out}")
