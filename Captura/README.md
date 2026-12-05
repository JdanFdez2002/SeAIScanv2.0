# Captura

Desde la raíz, con el paquete instalado en el entorno compartido y las dependencias de
Seguimiento disponibles localmente:

```powershell
.\.venv\Scripts\python.exe ./Captura/captura.py
```

La ventana usa los datos de conexión de Cámara y solicita la contraseña al conectar. El selector
de canal actualiza `CameraSettings.capture_channel`. La vista en directo sirve para encuadrar y
la pestaña **Original** muestra las detecciones de la fotografía obtenida. La galería muestra
una miniatura por recorte. Elige una miniatura, un recuadro del original o una entrada de la
lista para inspeccionar una imagen. La confianza y la resolución se aplican a la siguiente
detección. **Volver a detectar** las aplica a la foto abierta. El margen actualiza todos los
recortes de la fotografía. **Guardar imagen preparada** guarda la imagen seleccionada y
**Guardar todas** exporta los PNG y un archivo `metadatos.json` a una nueva subcarpeta.

Captura guarda confianza, resolución de inferencia y margen en `Configuracion/local.captura.json`.
Usa el dispositivo y la precisión FP16 de la configuración de Seguimiento. La ventana indica el
dispositivo efectivo de YOLO y el decodificador de la vista en directo.

## API pública

| Operación | Contrato |
| --- | --- |
| `Captura.motor.load_photo(path)` | Lee una fotografía local y devuelve un `Photo` con los bytes originales, píxeles BGR, ruta, fecha y hora de carga, resolución y nitidez. |
| `Captura.motor.capture_photo(stream, camera_settings)` | Obtiene un JPEG de un `Camara.rtsp.VideoStream` existente y devuelve un `Photo` con el canal efectivo y la fecha y hora de adquisición. Si `capture_channel` es `None`, fija el canal que muestra el flujo al iniciar la captura. |
| `Captura.motor.CaptureEngine(detector, processor=None)` | Recibe el `Seguimiento.detector.Detector` de la sesión. El procesador opcional recibe una copia BGR del recorte o de la foto completa y devuelve una imagen BGR `uint8`. |
| `engine.detect(photo, settings)` | Recibe un `Configuracion.captura.CaptureSettings` y devuelve un `CaptureResult` con una imagen por detección válida, o una sola imagen de la foto completa si no hay detecciones. |
| `engine.prepare(result, margin=…, target_index=None)` | Actualiza el margen de toda la colección y la selección de vista. `target_index` corresponde al índice en `result.detections`. Con `None` se muestra el objetivo de mayor confianza, si existe. El margen es un porcentaje del ancho y alto de la caja por lado. |
| `save_original(photo, path)` y `save_prepared(result, path)` | Escriben los bytes originales y un PNG de la imagen seleccionada, respectivamente. |
| `save_all_prepared(result, directory)` | Exporta todas las imágenes y sus metadatos y devuelve la ruta de la subcarpeta creada. |

`result.prepared_images` es una tupla de `PreparedImage` para el futuro consumidor OCR. Cada
entrada expone `photo` como referencia al original, `pixels` como arreglo BGR de solo lectura,
`resolution` como `(ancho, alto)` y `sharpness` como varianza del Laplaciano. `detection`
incluye clase, confianza y coordenadas flotantes en los píxeles del original, o vale `None`
para la foto completa. `crop_bounds` usa `(izquierda, arriba, derecha, abajo)`, con derecha y
abajo exclusivos. `result.selected_image` y `result.prepared` dan acceso a la vista individual.

Captura conserva el umbral configurado. Entre cajas de la misma clase con un solapamiento
IoU de al menos 0,90, conserva la de mayor confianza para evitar recortes duplicados.

Para integrar con Principal, pasa a `CaptureEngine` el mismo detector que recibe el video de
Seguimiento. Las fotos y el video se procesan de forma serial en su trabajador YOLO. Las
solicitudes de fotos conservan sus propios umbrales y tamaños de inferencia, sin modificar el
resultado de seguimiento. El llamador administra el cierre del detector y del flujo de video.
Ejecuta la captura, la carga y la detección en un trabajador si se invocan desde una interfaz.
