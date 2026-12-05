# Reglas de trabajo de SeAIScanv2.0

## Alcance

- Mantén todo SeAIScanv2.0 en un único repositorio Git. Modifica únicamente los módulos asignados, salvo autorización explícita para ampliar el alcance.
- Prioriza las funciones esenciales. Reserva los perfiles personalizados y la superresolución mediante IA para etapas posteriores.
- Ejecuta pruebas y simulaciones únicamente por solicitud explícita. Agrega archivos, dependencias, abstracciones y componentes solo cuando sean necesarios para la tarea.

## Arquitectura

- Usa Python y PySide6 como tecnologías principales. Usa un entorno virtual compartido y admite otro únicamente ante una incompatibilidad técnica demostrable.
- Proporciona a cada módulo funcional su propia interfaz gráfica ejecutable de forma independiente. Desde la raíz debe ser posible ejecutar comandos como `python ./Seguimiento/seguimiento.py` cuando exista el módulo.
- Resuelve las importaciones cruzadas con paquetes instalables e importaciones absolutas. Mantén `sys.path` intacto.
- Haz que las interfaces independientes y `Principal` consuman los mismos motores. Mantén los motores libres de dependencias de las interfaces gráficas y reutiliza la implementación existente.
- Mantén los módulos independientes de `Principal` y evita dependencias circulares. Ubica los contratos y estructuras comunes en `Compartido`.
- Comparte la misma configuración persistente entre las interfaces independientes y `Principal`.
- Mantén una sola autoridad de movimiento físico PTZ por sesión de operación.
- Garantiza el funcionamiento offline en producción, incluido el acceso por red local a las cámaras RTSP.

## GPU y portabilidad

- Prioriza CUDA para la inferencia de modelos compatibles. Evalúa NVDEC para decodificar video RTSP y usa la GPU para procesar imágenes cuando aporte una mejora real de rendimiento.
- Prioriza baja latencia, estabilidad y precisión. Evita transferencias innecesarias entre RAM y VRAM.
- Mantén los modelos cargados en memoria cuando resulte conveniente y evita instancias innecesarias del mismo modelo.
- Detecta automáticamente las capacidades del hardware. Ofrece selección de dispositivo `automática`, `CUDA` o `CPU` e informa claramente cuando un componente opere en CPU en lugar de GPU.
- Usa la RTX 5050 como equipo de desarrollo y evita fijar límites de rendimiento específicos de esa GPU. Permite aprovechar una estación con una GPU NVIDIA más potente.
- Centraliza la gestión de dependencias y de compatibilidad CUDA. Facilita la reinstalación en otro computador mediante la recreación del entorno a partir de las dependencias declaradas, sin copiar entornos virtuales.
- Mantén disponibles localmente los modelos y demás recursos requeridos para preservar la operación offline en producción.
