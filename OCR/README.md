# Laboratorio OCR

Desde la raíz del repositorio, con la instalación editable en la `.venv` compartida:

```powershell
.\.venv\Scripts\python.exe ./OCR/ocr.py
```

**Abrir imágenes** admite selección múltiple. **Abrir carpeta** incorpora las imágenes de sus subcarpetas, incluidas las colecciones PNG exportadas por Captura. **Abrir DatasetOCR** abre la carpeta hermana `../DatasetOCR/`. Las flechas recorren la galería y Ctrl o Mayús permiten seleccionar varias fotos. Usa la rueda para ampliar y arrastra la imagen para desplazarte.

La vista izquierda conserva el original. La derecha muestra las transformaciones de la foto activa y los polígonos del último reconocimiento. Cambiar el preprocesamiento invalida la lectura de esa foto. Cambiar los umbrales o el dispositivo invalida las lecturas de la galería. El laboratorio procesa la imagen activa, la selección, la galería o una partición en un hilo de trabajo.

## Instalación y operación offline

La dependencia opcional `ocr` en `pyproject.toml` declara RapidOCR 3.10.0, OpenCV headless y la versión compartida de PyTorch. En una estación nueva, instala primero el PyTorch apropiado para su GPU siguiendo las instrucciones de Seguimiento. En el equipo de desarrollo se reutiliza PyTorch 2.15.0+cu132. El paquete RapidOCR admite NumPy desde 1.19.5 hasta antes de 3 y OpenCV headless desde 4.5.1.48. Las dependencias auxiliares se resuelven con pip. [Instalación CUDA del proyecto](../Seguimiento/README.md)

Durante el aprovisionamiento con red, desde la raíz:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[ocr]"
.\.venv\Scripts\python.exe -m OCR.descargar_modelos
```

El descargador guarda el detector, el reconocedor y el diccionario multilingüe PP-OCRv6 Medium en `Modelos/OCR/`. Comprueba SHA-256 antes de colocar cada archivo. Para preparar una estación desconectada se puede copiar esa carpeta después de recrear la instalación de dependencias. El motor emplea rutas locales explícitas y comunica qué recurso falta. La rotación del laboratorio es manual. [Catálogo oficial de RapidAI](https://rapidai.github.io/RapidOCRDocs/main/en/model_list/)

## API pública

`Compartido.ocr.MotorOCR` define el protocolo que pueden consumir otros módulos sin importar PySide6. `OCR.motor.MotorRapidOCR(config=None, modelos=DIRECTORIO)` lo implementa. Conserva una instancia del motor durante la sesión para reutilizar los pesos. Las llamadas sobre la misma instancia se serializan.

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

Introduce el código verdadero en la pestaña **Dataset**. Cada edición guarda código, dificultad, legibilidad y partición en `Datos/OCR/etiquetas.sqlite3`, asociados a la ruta absoluta de la foto. La asignación inicial es Desarrollo. Marca manualmente las fotos reservadas como Evaluación antes de ajustar los parámetros con Desarrollo. Los resultados OCR duran la sesión y pueden conservarse mediante **Exportar resultados CSV**.

La unidad de evaluación es una fotografía. Se compara la lectura completa con la referencia carácter por carácter, incluyendo espacios, mayúsculas y separadores entre regiones. Cada partición tiene sus propios contadores:

- La exactitud es el porcentaje de lecturas idénticas entre las fotos evaluables. Una foto marcada **Sin texto** tiene referencia vacía y una lectura no vacía cuenta como incorrecta.
- La CER es la suma de distancias de Levenshtein dividida por la suma de caracteres de referencia. Incluye las inserciones en fotos sin texto. Cuando el denominador es cero se muestra un guion.
- Una referencia no vacía con lectura vacía cuenta como **Ausente**. Una lectura no vacía distinta cuenta como **Incorrecta**.
- Las fotos pendientes, ilegibles, legibles sin código o con error se excluyen de los indicadores de exactitud y CER. El tiempo medio incluye todas las llamadas completadas de la partición.

El CSV UTF-8 incluye una fila por foto, su estado, referencia, lectura, regiones y confianzas, ajustes, dispositivo efectivo, tiempo y métricas de su partición. El destino predeterminado es `Datos/OCR/evaluacion.ocr.csv`. Los archivos `*.ocr.csv`, modelos locales, etiquetas y datasets están excluidos de Git.
