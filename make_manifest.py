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
p.add_argument("--shaders-dir", default=None, help="Carpeta con los shaders (.zip), opcional")
p.add_argument("--shaders-base-url", default=None, help="URL pública de los shaders (por defecto base-url con /shaderpacks)")
p.add_argument("--shader-pack", default=None, help="Nombre del .zip a activar (si hay uno solo se elige solo)")
p.add_argument("--resourcepacks-dir", default=None, help="Carpeta con los packs de texturas (.zip), opcional")
p.add_argument("--resourcepacks-base-url", default=None, help="URL pública de los packs de texturas")
p.add_argument("--resourcepack", default=None, help="Nombre del .zip a activar (si hay uno solo se elige solo)")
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
sd = Path(a.shaders_dir) if a.shaders_dir else None
if sd and sd.is_dir():
    sbase = (a.shaders_base_url or a.base_url.rsplit("/", 1)[0] + "/shaderpacks").rstrip("/")
    packs = []
    for z in sorted(sd.glob("*.zip")):
        packs.append({"filename": z.name, "url": sbase + "/" + quote(z.name),
                      "sha256": hashlib.sha256(z.read_bytes()).hexdigest()})
    if packs:
        manifest["shaderpacks"] = packs
        chosen = a.shader_pack or (packs[0]["filename"] if len(packs) == 1 else None)
        if chosen:
            manifest["shader_pack"] = chosen
rd = Path(a.resourcepacks_dir) if a.resourcepacks_dir else None
if rd and rd.is_dir():
    rbase = (a.resourcepacks_base_url or a.base_url.rsplit("/", 1)[0] + "/resourcepacks").rstrip("/")
    rpacks = []
    for z in sorted(rd.glob("*.zip")):
        rpacks.append({"filename": z.name, "url": rbase + "/" + quote(z.name),
                       "sha256": hashlib.sha256(z.read_bytes()).hexdigest()})
    if rpacks:
        manifest["resourcepacks"] = rpacks
        chosen = a.resourcepack or (rpacks[0]["filename"] if len(rpacks) == 1 else None)
        if chosen:
            manifest["resource_pack"] = chosen
if {k: v for k, v in manifest.items() if k != "version"} != {k: v for k, v in old.items() if k != "version"}:
    manifest["version"] = old.get("version", 0) + 1
Path(a.out).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print(f"OK: {len(mods)} mods, versión {manifest['version']} -> {a.out}")
