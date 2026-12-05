# Cámara Hikvision

Ejecuta este comando en PowerShell desde la raíz, con la `.venv` preparada.

```powershell
.\.venv\Scripts\python.exe ./Camara/camara.py
```

Ingresa la contraseña y pulsa **Conectar**. Los valores iniciales son `192.168.1.50`, usuario `admin`, puerto ISAPI `80` y puerto RTSP `554`. Selecciona el canal 101, 102 o 103. La vista muestra la resolución, los FPS recibidos, el estado del flujo y el decodificador activo. **Automática** y **CUDA** intentan NVDEC cuando FFmpeg y el controlador NVIDIA lo admiten, con respaldo por CPU.

Mantén pulsado un botón de movimiento o su tecla. `W A S D` controlan la dirección, `I K` el zoom y `J L` el enfoque. Suelta el control para detener ese movimiento o pulsa **Parar** (`Esc`) para detener todos los ejes.

Elige una carpeta de fotos y selecciona el canal de captura. La opción predeterminada es 101. **Capturar fotografía** guarda el JPEG a resolución original con un nombre como `192.168.1.50_101_2026-12-05_15-30-45-123.jpg`. Si el canal de captura difiere del visualizado, la cámara debe admitir dos conexiones RTSP simultáneas.

## API de Python

| Importación | Uso |
| --- | --- |
| `Configuracion.camara` | `load_camera_settings()` y `save_camera_settings(settings)` comparten `Configuracion/local.camara.json`. `photo_directory` guarda la ruta absoluta de destino o una cadena vacía. `capture_channel` guarda `101`, `102`, `103` o `None` para el canal actual. `settings.connection(password)` crea las credenciales de la sesión en memoria. |
| `Camara.rtsp.VideoStream(connection, channel=101, decoder=...)` | Abre la lectura en segundo plano. `select_channel(channel)` cambia de flujo. `snapshot()` entrega estado, FPS, decodificador y último fotograma. `latest_frame()` entrega ese fotograma o `None`. `pixels` contiene un arreglo BGR de solo lectura y `received_at` usa el reloj monotónico. Usa `sequence` para detectar fotogramas nuevos. |
| `VideoStream.capture_photo(channel=101)` | Devuelve bytes JPEG del canal indicado o lanza `CameraVideoError`. Usa `None` para capturar el canal visualizado al solicitar la foto. Puede bloquear. Reutiliza la vista cuando coincide con el canal solicitado y abre un flujo temporal en los demás casos. |
| `Camara.isapi.IsapiController(connection)` | Reserva el control PTZ por IP entre aplicaciones locales que usan este motor. `snapshot()` informa las capacidades `direction`, `zoom` y `focus` y el estado de parada. `command(pan=0, tilt=0, zoom=0, focus=0, until=None)` recibe velocidades enteras de −100 a 100. `until` puede ser un plazo absoluto de `time.monotonic()`. `stop()` prioriza el envío de ceros y permite reintentar una parada sin confirmar. |
| `request_close()` y `close()` | Ambos motores ofrecen `request_close()` para iniciar la desconexión sin bloquear. Llama a `close()` para esperar la liberación de recursos. En ISAPI, consulta `snapshot().stop_unconfirmed` después del cierre para conocer el resultado de la parada. |

Los motores se pueden usar desde otros módulos sin iniciar PySide6. Durante la operación utilizan la red local de la cámara.

## Reinstalación

Usa estos comandos desde la raíz en otra estación con Python 3.12 x64.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -e .
```

Para una instalación offline, conserva localmente los paquetes en formato wheel de `pyproject.toml`, sus dependencias transitivas y `setuptools`. Usa `--no-index --find-links` para resolverlos desde esa carpeta.
