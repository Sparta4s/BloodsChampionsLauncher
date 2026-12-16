# Launcher con auto-actualización de mods

## Cómo funciona
1. Tú (dueño) pones los `.jar` y un `manifest.json` en un hosting público (GitHub Pages/Releases, tu web, etc.).
2. El jugador abre el launcher y pulsa **JUGAR**: instala Minecraft + Fabric/Forge, descarga los mods
   (verifica SHA-256), borra los que ya no estén en el manifest y entra directo al servidor.
3. Si agregas un mod: copia el .jar a tu carpeta, ejecuta `make_manifest.py`, sube los archivos. Listo.

## Configuración (arriba de launcher.py)
- `APP_NAME`, `MANIFEST_URL`.
- `CLIENT_ID`: para login Microsoft crea una app en https://portal.azure.com → Registro de aplicaciones
  (cuentas personales de Microsoft, tipo "Cliente público", redirect URI `http://localhost`).
  Además Microsoft exige aprobar la app para la API de Minecraft: https://aka.ms/AppRegInfo
  Si tu servidor es no-premium, usa el "Modo offline" y no necesitas esto.

## Probar
    pip install -r requirements.txt
    python launcher.py

## Generar .exe para tus jugadores
    pip install pyinstaller
    pyinstaller --onefile --noconsole --name MiServidorLauncher launcher.py

## Requisitos
Java lo descarga solo la librería para versiones modernas (Mojang runtime).
