# Reglas de trabajo de SeAIScanv2.0

## Alcance

- Mantén todo SeAIScanv2.0 en un único repositorio Git. Modifica únicamente los módulos asignados, salvo autorización explícita para ampliar el alcance.
- Prioriza las funciones esenciales. Reserva los perfiles personalizados y la superresolución mediante IA para etapas posteriores.
- Ejecuta pruebas y simulaciones únicamente por solicitud explícita. Agrega archivos, dependencias, abstracciones y componentes solo cuando sean necesarios para la tarea.

## Arquitectura

- Usa Python y PySide6 como tecnologías principales. Mantén un único código fuente y una sola `.venv` por equipo, compartida por todos los módulos.
- Proporciona a cada módulo funcional su propia interfaz gráfica ejecutable de forma independiente. Desde la raíz debe ser posible ejecutar comandos como `python ./Seguimiento/seguimiento.py` cuando exista el módulo.
- Resuelve las importaciones cruzadas con paquetes instalables e importaciones absolutas. Mantén `sys.path` intacto.
- Haz que las interfaces independientes y `Principal` consuman los mismos motores. Mantén los motores libres de dependencias de las interfaces gráficas y reutiliza la implementación existente.
- Mantén los módulos independientes de `Principal` y evita dependencias circulares. Ubica los contratos y estructuras comunes en `Compartido`.
- Comparte la misma configuración persistente entre las interfaces independientes y `Principal`.
- Mantén una sola autoridad de movimiento físico PTZ por sesión de operación.
- Garantiza el funcionamiento offline en producción, incluido el acceso por red local a las cámaras RTSP.

## Presentación de las interfaces

- Las interfaces actuales y futuras de SeaAIScan, incluido Laboratorio, deben prescindir de emojis, iconos gráficos y símbolos decorativos, incluidos los separadores de punto medio. Usa texto descriptivo en botones, títulos, pestañas, menús y controles.
- Conserva los indicadores funcionales nativos, como las casillas y las flechas de los desplegables. Distingue acciones y estados con color, contraste y tipografía, y preserva íntegro el texto original del OCR.
- El candado de las lecturas protegidas es una excepción funcional autorizada. Identifica un registro protegido contra la eliminación individual y muestra el texto «Protegida: Dentro de una inspección» al pasar el ratón.

## Operación automática y asistencia manual

- Usa el flujo automático por defecto y ofrece una acción manual directa cuando la detección o el reconocimiento no resuelvan el caso.
- Permite registrar un intento sin código con su fotografía, fecha, tipo y motivo. El operador puede completar el código o agregar un identificador omitido por la detección desde el flujo de trabajo habitual.
- Distingue las lecturas automáticas, manuales y corregidas. Conserva el resultado original y el historial de las intervenciones.
- Permite finalizar la inspección con lecturas pendientes y completarlas después dentro de la misma inspección.

## GPU y portabilidad

- Prioriza CUDA para la inferencia de modelos compatibles. Evalúa NVDEC para decodificar video RTSP y usa la GPU para procesar imágenes cuando aporte una mejora real de rendimiento.
- Prioriza baja latencia, estabilidad y precisión. Evita transferencias innecesarias entre RAM y VRAM.
- Mantén los modelos cargados en memoria cuando resulte conveniente y evita instancias innecesarias del mismo modelo.
- Mantén el software independiente del modelo de GPU. La GTX 1050 Ti se usa exclusivamente para desarrollo temporal. El equipo del proyecto utiliza una RTX 5050 y migrará a una GPU NVIDIA más potente.
- Los requisitos compartidos pueden declarar varias combinaciones compatibles de PyTorch, TorchVision y CUDA. Fija las tres versiones como un conjunto en cada opción de instalación. Selecciona e instala en la `.venv` la combinación correspondiente al hardware y al controlador de cada equipo. Conserva las dependencias generales del proyecto ante las limitaciones del equipo doméstico y recrea el entorno a partir de las dependencias declaradas y los recursos locales que correspondan.
- No introduzcas código, motores duplicados ni parches específicos para la GTX 1050 Ti.
- Detecta dinámicamente las capacidades del hardware y utiliza las aceleraciones compatibles. Ofrece selección de dispositivo `automática`, `CUDA` o `CPU` e informa claramente cuando un componente opere en CPU en lugar de GPU.
- Mantén configurables la precisión numérica, la resolución de inferencia, el tamaño de lote y los demás parámetros de rendimiento. Evita límites permanentes de rendimiento derivados del hardware de desarrollo.
- Mantén disponibles localmente los modelos y demás recursos requeridos para preservar la operación offline en producción.
