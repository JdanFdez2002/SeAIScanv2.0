# Seguimiento

Ejecuta el módulo desde la raíz en PowerShell con el proyecto instalado en modo editable en la `.venv` compartida.

```powershell
.\.venv\Scripts\python.exe ./Seguimiento/seguimiento.py
```

Usa la conexión y el decodificador guardados en Cámara. Ingresa la contraseña de la sesión y selecciona el canal 101, 102 o 103. Los botones PTZ se mantienen pulsados para mover la cámara. Con el foco en el video, `W A S D` controlan la dirección, `I K` el zoom y `J L` el enfoque. `Esc` detiene el movimiento y desarma el autoseguimiento.

Activa la detección y el autoseguimiento con sus controles independientes. El autoseguimiento en espera de detección no envía movimiento. Haz clic sobre un recuadro vigente para darle prioridad frente a la elección automática. Tras un mando manual, activa de nuevo el autoseguimiento si lo necesitas. La preferencia de detección se guarda junto con el umbral, el tamaño, el dispositivo, FP16 y las velocidades de seguimiento. El autoseguimiento se arma en cada sesión.

Los valores iniciales de CameraTester son 14 % de confianza, tamaño de inferencia 1280, velocidades de seguimiento 20 % y 60 %, y velocidad manual 35 %. Los tamaños disponibles son 640, 928 y 1280. La latencia mostrada mide desde que Cámara entrega el fotograma hasta que se completa la detección. La interfaz indica si el resultado proviene de una región ampliada.

`Modelos/weights.pt` es el archivo original de CameraTester. El detector usa los nombres que declara cada modelo y presenta las clases de inspección presentes. Esta copia declara `Precinto`. Se puede proporcionar otra ruta local al detector para un modelo que incluya `Contenedor` o `Patente`.

## Ajustes de operación

| Ajuste | Valor inicial | Efecto |
| --- | --- | --- |
| Máximo acercamiento automático | Activado | Aumenta el zoom PTZ según el espacio libre hasta los cuatro bordes. Al desactivarlo, usa los umbrales de tamaño de CameraTester. |
| Buscar precintos pequeños por regiones | Activado | Si la vista completa carece de un candidato fiable en la zona buscada, prueba un recorte del mismo fotograma antes de publicar el resultado. Alterna entre la zona del objetivo y el barrido de una cuadrícula 3 × 3. |
| Anticipación | 90 ms | Horizonte máximo de la corrección por velocidad estimada, ponderado por la confianza. El rango es de 0 a 150 ms. |
| Espera de enfoque | 450 ms | Pausa fija tras un pulso de zoom para que actúe el autofoco de la cámara. El rango es de 150 a 2000 ms. |

El acercamiento empieza al centrar el objetivo y usa pulsos de hasta 200 ms. El modo máximo solo inicia un acercamiento con el recuadro completo y más del 6 % de margen en cada borde. El siguiente pulso usa una imagen capturada después del anterior. Si Cámara informa que el zoom digital está habilitado, el acercamiento automático queda en pausa.

La preparación empieza al alcanzar el tamaño útil del modo de encuadre activo o al llegar al 90 % del recorrido óptico declarado por Cámara. Ese porcentaje requiere una lectura real y un rango compatible. El límite óptico usa un umbral de retorno del 87 % y el límite de encuadre tiene su propio margen de retorno. Durante la preparación se mantienen el centrado y el autofoco de la cámara. Si la imagen está borrosa, el motor puede solicitar un enfoque regional por preparación cuando el canal lo admite. «Listo para captura» exige una detección vigente, completa, centrada y nítida, con al menos 300 ms de estabilidad observada. La captura es manual.

Una detección válida establece el objetivo. La última posición aparece con trazo discontinuo durante una ausencia breve. La dirección puede seguir usando esa posición por un máximo de 550 ms desde la captura y 300 ms desde el fin de la inferencia. Tras 1,2 s sin ver el objetivo, el motor deja de seguir esa posición y permite hasta tres pulsos de apertura de 200 ms mientras haya video y la detección siga activa. Si recupera el objetivo, vuelve a centrarlo. Al agotar la apertura, la selección automática queda lista para buscar un nuevo objetivo y la selección manual conserva su referencia.

## API pública

| Importación | Uso |
| --- | --- |
| `Configuracion.seguimiento` | `load_tracking_settings()` y `save_tracking_settings(settings)` comparten `Configuracion/local.seguimiento.json` entre interfaces. `TrackingSettings()` proporciona los valores iniciales. |
| `Seguimiento.detector.Detector(model_path=...)` | `configure(settings)` configura YOLO. `offer(frame, search_center=...)` sustituye el fotograma pendiente. El centro opcional está normalizado de −1 a 1 por eje. `snapshot()` entrega estado, dispositivo efectivo y `DetectionResult`. `reset()` invalida fotogramas y resultados al cambiar de fuente sin descargar el modelo. `request_close()` inicia el cierre y `close()` espera al trabajador. |
| `Seguimiento.motor.Tracker(ptz, settings)` | `configure(settings)` actualiza los ajustes de movimiento. `set_enabled(enabled)` arma o desarma y `select_target(result, box)` fija una detección vigente. Llama a `update(result, video_ready=..., detection_enabled=...)` también entre observaciones para vigilar los plazos. Tanto `update()` como `snapshot()` devuelven un `TrackingSnapshot` con `preparing_capture` y `ready_for_capture`, además del objetivo, su observación y `search_center`. |
| `Tracker.manual_command(...)` y `Tracker.stop()` | Usa el mismo `IsapiController` para todo el movimiento. Renueva el mando manual mientras se mantenga pulsado y pasa cero al soltarlo. `stop()` detiene los ejes, desarma y descarta la selección. |
| `Camara.isapi.IsapiController` | `command(..., until=...)` envía una orden con vencimiento. `stop()` descarta las órdenes pendientes y prioriza la parada desde el mismo trabajador PTZ. |

Una integración crea un `Tracker` por sesión PTZ y llama a `update` desde su bucle de operación, con un único hilo para el motor. Al cambiar de canal, llama a `Tracker.stop()` y `Detector.reset()`. Si se pierde el video, pasa `video_ready=False`. Si se apaga la detección, pasa `detection_enabled=False`. Las marcas de tiempo y los vencimientos usan `time.monotonic()`. Un resultado se presenta como actual por hasta 450 ms desde la captura y 200 ms desde la inferencia.

## Dependencias

Con Python 3.12 x64 y la `.venv` compartida, instala las ruedas CUDA del índice de PyTorch y el extra `seguimiento` del proyecto.

```powershell
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: --index-url https://download.pytorch.org/whl/cu132 --extra-index-url https://pypi.org/simple 'torch==2.15.0+cu132' 'torchvision==0.29.2+cu132'
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -e '.[seguimiento]'
```

Para reinstalar sin Internet, conserva localmente el modelo y las ruedas, incluidas las dependencias transitivas y `setuptools`. Usa `--no-index --find-links` en ambos pasos. En operación, Automático usa CUDA si la combinación de GPU y PyTorch es compatible y pasa a CPU si CUDA falla. En CUDA se intenta FP16 cuando está habilitado y la GPU lo admite, con respaldo en FP32. Con GPU explícita, la interfaz informa el error si CUDA no está disponible. La decodificación de video utiliza el NVDEC o la CPU seleccionados por Cámara.
