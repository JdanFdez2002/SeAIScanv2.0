# Laboratorio OCR

Desde la raíz del repositorio, con la instalación editable en la `.venv` compartida:

```powershell
.\.venv\Scripts\python.exe ./OCR/ocr.py
```

**Abrir imágenes** admite selección múltiple. **Abrir carpeta** incorpora las imágenes de sus subcarpetas, incluidas las colecciones PNG exportadas por Captura. **Abrir DatasetOCR** abre la carpeta hermana `../DatasetOCR/`. Las flechas recorren la galería y Ctrl o Mayús permiten seleccionar varias fotos. Usa la rueda para ampliar y arrastra la imagen para desplazarte.

El laboratorio procesa la imagen activa, la selección, la galería o una partición en un hilo de trabajo. Los cambios de configuración se aplican al siguiente procesamiento. Las lecturas de la sesión conservan los ajustes con los que se obtuvieron y se guardan por método y modo de rotación.

## Métodos de reconocimiento

- **Original** ejecuta OCR sobre la foto completa y es el modo inicial. Se puede usar con los recursos OCR locales aunque falte `Modelos/weights.pt`.
- **YOLO + OCR** usa Captura sobre la fotografía local, procesa cada imagen de `prepared_images` y combina las lecturas. Si no hay detecciones, usa la foto completa y lo indica en el resultado.
- **Comparativo** ejecuta ambos métodos sobre la misma foto. Si YOLO no detecta candidatos, se reutiliza la pasada OCR de la foto completa.

En **Reconocimiento** puedes cambiar la confianza de YOLO, la resolución de inferencia y el margen por lado. El laboratorio comparte estos ajustes con Captura mediante `Configuracion/local.captura.json`. YOLO usa el dispositivo y la preferencia de precisión de Seguimiento. La vista izquierda dibuja las detecciones sobre el original. En **Inspeccionar** se puede ver el resultado combinado, cada recorte con su lectura y, en el modo comparativo, el OCR directo. El panel muestra el tiempo de detección YOLO, el tiempo de detección y preparación de Captura, el tiempo OCR y el tiempo total.

Cada recorte conserva su ruta de origen, sus límites y la clase, confianza y caja de YOLO. Los polígonos OCR exportados de las nuevas lecturas usan las coordenadas del original, incluidos los de cada rotación. Se eliminan observaciones repetidas entre recortes cuando coinciden el texto normalizado y la ubicación. La búsqueda de códigos puede reunir fragmentos dentro de una misma lectura de un recorte y orientación.

**Rotación automática** está desactivada al abrir el laboratorio. Desactivada, usa el ángulo manual, incluido 0°. Activada, aplica el preprocesamiento una vez y reconoce a 0°, 90°, 180° y 270° con la misma sesión del motor. El visor dibuja las regiones combinadas sobre la imagen original. Se incorpora una región por observación cuando el mismo texto y su ubicación coinciden entre orientaciones. Las lecturas distintas se conservan, junto con los textos, confianzas, polígonos y tiempos de cada orientación. Cambiar de modo permite volver a los resultados del otro modo.

En **Original** con rotación automática, **Evaluación** compara las mismas fotos con la lectura de 0° del propio lote, exportada en columnas `base_*`. En **Comparativo** los resúmenes usan las fotos con ambos métodos completados. El filtro **Efecto del recorte** identifica mejoras, pérdidas, resultados mixtos, casos sin cambio y respaldos a foto completa. Si se reconocen los mismos códigos, el efecto se decide por la distancia de edición cuando está disponible. La coincidencia exacta y la CER usan el texto completo de cada método.

El CSV registra el modo activo, los ajustes, los tiempos, el resultado Original en columnas `original_*` para el comparativo y el informe completo en `procesamiento_json`, con las lecturas por recorte y orientación. Se pueden reimportar los informes nuevos y los CSV anteriores para recalcular la evaluación sin inferencias.

## Instalación y operación offline

Elige una sola opción de instalación según la GPU y el controlador. Cada opción fija las ruedas CUDA compatibles en la `.venv` compartida. [Versiones oficiales de PyTorch](https://pytorch.org/get-started/previous-versions/)

| Equipo | PyTorch | TorchVision | CUDA | Extras |
| --- | --- | --- | --- | --- |
| RTX 5050 del proyecto | `2.15.0+cu132` | `0.29.2+cu132` | 13.2 | `ocr,seguimiento` |
| GTX 1050 Ti temporal | `2.14.1+cu126` | `0.29.1+cu126` | 12.6 | `cuda126` |

Para preparar una `.venv` nueva con red, ejecuta solo la línea que corresponda desde la raíz. El extra `cuda126` incluye OCR y Seguimiento.

```powershell
# RTX 5050
.\.venv\Scripts\python.exe -m pip install --extra-index-url https://download.pytorch.org/whl/cu132 -e ".[ocr,seguimiento]"
# GTX 1050 Ti
.\.venv\Scripts\python.exe -m pip install --extra-index-url https://download.pytorch.org/whl/cu126 -e ".[cuda126]"
```

Para aprovisionar los modelos locales en cualquiera de los dos equipos:

```powershell
.\.venv\Scripts\python.exe -m OCR.descargar_modelos
```

El descargador guarda el detector, el reconocedor y el diccionario multilingüe PP-OCRv6 Medium en `Modelos/OCR/`. Comprueba SHA-256 antes de colocar cada archivo. Para preparar una estación desconectada se puede copiar esa carpeta después de recrear la instalación de dependencias. El motor emplea rutas locales explícitas y comunica qué recurso falta. La rotación del laboratorio es manual. [Catálogo oficial de RapidAI](https://rapidai.github.io/RapidOCRDocs/main/en/model_list/)

## API pública

`OCR.coordinador.CoordinadorOCR(motor, captura=None)` integra las operaciones de foto local sin PySide6. `procesar(ruta, metodo, ajustes, automatica=False, captura=None)` devuelve un `ProcesamientoFoto` con las lecturas, recortes y tiempos. Los métodos se declaran en `OCR.coordinador.METODOS`. El llamador debe ejecutar el coordinador en su trabajador cuando use una interfaz. El coordinador crea el detector únicamente al usar un método con YOLO. Si se aporta un `CaptureEngine` existente, usa el detector de ese motor. El llamador administra ese detector. `cerrar()` libera el detector creado por el coordinador.

`procesar_integrado(ruta, ajustes, automatica=False, captura=None)` es la entrada que usa el flujo automático de `CoordinadorGeneral` desde la etapa 08.4.1. Lee la foto completa una vez con las rotaciones solicitadas y añade las lecturas de los recortes con detección. Si faltan detecciones, `ProcesamientoFoto.recortes` queda vacío (`None`). Si un recorte reutiliza los mismos píxeles que el original, reutiliza también su lectura y el tiempo total de OCR contabiliza esa pasada una sola vez. `procesar(...)` sigue disponible para el diagnóstico y la evaluación independientes.

`Compartido.ocr.MotorOCR` define el protocolo que pueden consumir otros módulos sin importar PySide6. `OCR.motor.MotorRapidOCR(config=None, modelos=DIRECTORIO)` lo implementa. Conserva una instancia del motor durante la sesión para reutilizar los pesos. Las llamadas sobre la misma instancia se serializan.

La etapa 07 también admite `CoordinadorOCR(motor, detector=detector, preferencias_yolo=seguimiento)`. El llamador configura y cierra el detector de su sesión. Captura usa ese detector y el medidor registra en `ProcesamientoFoto.detecciones_originales` las cajas que devolvió antes de la selección de recortes únicos. Cada `LecturaRecorte.segundos` mide el tiempo empleado en ese recorte, incluido un pase fallido. Los CSV anteriores siguen admitiéndose.

```python
from Compartido.ocr import MotorOCR
from OCR.motor import MotorRapidOCR

motor: MotorOCR = MotorRapidOCR()
resultado = motor.procesar(foto)  # Photo de Captura
for lectura in motor.procesar_coleccion(captura):  # CaptureResult
    consumir(lectura.texto, lectura.regiones)
```

- `procesar(imagen)` acepta una ruta local, un array BGR uint8 H×W×3, un `Photo` o un `PreparedImage`.
- `procesar_coleccion(imagenes)` devuelve un iterador en el orden de entrada. Con un `CaptureResult` procesa todos sus `prepared_images`. Los errores de entrada o del backend se propagan al consumidor. El laboratorio los registra por foto y continúa con el lote.
- `ResultadoOCR.regiones` contiene objetos `RegionOCR(texto, confianza, puntos)`. La confianza va de 0 a 1 y las coordenadas (x, y) se refieren a la imagen entregada al motor, después de cualquier transformación manual. `ResultadoOCR.texto` conserva las cadenas en el orden de RapidOCR y usa un salto de línea entre regiones. Una lectura vacía devuelve una tupla vacía y texto vacío.
- `ResultadoOCR.segundos` mide la llamada al backend y la conversión del resultado. Incluye las cargas de pesos que ocurran durante esa llamada. La lectura de disco y el preprocesamiento manual quedan fuera del cronómetro. `dispositivo` informa el dispositivo de inferencia de PyTorch, por ejemplo `cuda:0` o `cpu`.
- `Configuracion.ocr.ConfigOCR` contiene dispositivo, umbral de reconocimiento y umbral de detección. `cargar()` y `guardar(config)` comparten `Configuracion/local.ocr.json` entre consumidores. `motor.configurar(config)` ajusta los umbrales en memoria. Cambiar el dispositivo reinicia la sesión en la siguiente llamada. En automática se prioriza CUDA. Solicitar CUDA explícitamente cuando no está disponible produce un error.

## Etiquetado y evaluación

En **Dataset**, escribe el código principal y, si corresponde, un código por línea en **Códigos adicionales**. Cada edición guarda la referencia, dificultad, legibilidad y partición en `Datos/OCR/etiquetas.sqlite3`, asociadas a la ruta absoluta de la foto. La base admite las etiquetas de un solo código. La asignación inicial es Desarrollo. Marca manualmente las fotos reservadas como Evaluación antes de ajustar los parámetros con Desarrollo. Las referencias se usan únicamente en la evaluación.

La exactitud y la CER conservan la comparación de la lectura completa con el código principal, incluyendo espacios, mayúsculas y separadores entre regiones. Las fotos pendientes, ilegibles, legibles sin código principal o con error se excluyen de esta comparación. En una foto marcada **Sin texto**, la referencia es vacía. El tiempo medio incluye todas las llamadas completadas del grupo.

La evaluación por códigos ignora mayúsculas y espacios y conserva los demás caracteres. Busca el código entero dentro de la lectura, incluso si está dividido entre regiones consecutivas. La foto es **Completa** si aparecen todos los códigos, **Parcial** si aparece alguno, **Incorrecta** si hay lectura pero ningún código coincide, y **Ausente** si la lectura está vacía y se esperaba un código. En una foto **Sin texto**, una lectura vacía cuenta como completa y cualquier texto cuenta como incorrecto. El porcentaje de códigos reconocidos usa como denominador los códigos esperados.

En **Evaluación**, los filtros por partición, dificultad y resultado afectan a la lista, los resúmenes y **Exportar CSV**. Los resúmenes muestran el total filtrado y el desglose por partición y dificultad. Abre una foto de la lista con doble clic para seleccionarla en la galería. **Dataset** muestra sus códigos reconocidos y omitidos.

**Importar CSV** recalcula los indicadores con las lecturas, regiones y tiempos guardados. Admite exportaciones anteriores y puede evaluar filas aunque la fotografía original ya no esté en el mismo equipo. Se usan las etiquetas de SQLite cuando existen en la ruta registrada y las del CSV para las demás fotos. Editar una etiqueta recalcula los indicadores de inmediato.

El CSV UTF-8 incluye una fila por foto filtrada, sus referencias y resultados, regiones y confianzas, ajustes, dispositivo efectivo, tiempo, y métricas por partición y dificultad. El destino predeterminado es `Datos/OCR/evaluacion.ocr.csv`. Los CSV `*.ocr.csv`, modelos OCR, etiquetas y datasets están excluidos de Git.
