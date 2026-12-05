# Arquitectura de SeAIScanv2.0

## Módulos y dependencias

`Principal` coordina el flujo de inspección y consume los motores de `Camara`, `Seguimiento`, `Captura`, `OCR`, `Identificadores` y `Registros`. Cada módulo funcional tendrá una interfaz gráfica PySide6 que podrá ejecutarse por separado y usará el mismo motor Python que consume `Principal`. Los motores serán independientes de PySide6 y de las interfaces gráficas. Cada función tendrá una sola implementación.

`Compartido` define los contratos y las estructuras comunes. `Principal` y las interfaces independientes componen el flujo mediante esos contratos. `Compartido` permanece independiente de los módulos funcionales, ningún módulo importa `Principal` y el grafo de dependencias es acíclico.

Cuando se incorporen los módulos, sus paquetes se declararán en la configuración de empaquetado de la raíz y se instalarán en el entorno virtual compartido. En desarrollo podrá usarse una instalación editable. Los archivos ejecutables de las interfaces usarán importaciones absolutas, de modo que `python ./Seguimiento/seguimiento.py` funcione desde la raíz con el entorno configurado, sin modificar `sys.path`. Se mantendrá un único repositorio Git y se admitirá otro entorno virtual solo ante una incompatibilidad técnica demostrable.

## Configuración y operación

Las interfaces independientes y `Principal` leerán y escribirán la misma configuración persistente en `Configuracion/`, con rutas resueltas de forma coherente entre puntos de entrada. `Modelos/` alojará los recursos de inferencia locales y `Datos/` los datos de operación. `Registros` gestionará SQLite, las evidencias y la asociación de lecturas con sesiones de inspección.

Una única autoridad por sesión de operación administrará el movimiento físico PTZ. Las solicitudes manuales y las de autoseguimiento pasarán por esa autoridad antes de llegar a la cámara, incluso si coinciden entradas de más de una interfaz. Producción operará offline con acceso a la cámara por red local y disponibilidad local de modelos, configuración y datos.

## GPU y portabilidad

- Priorizar CUDA para la inferencia de modelos compatibles. Evaluar NVDEC para la decodificación RTSP y usar la GPU en el procesamiento de imágenes cuando exista una mejora real de rendimiento.
- Priorizar baja latencia, estabilidad y precisión. Evitar transferencias innecesarias entre RAM y VRAM, mantener los modelos cargados en memoria cuando convenga y evitar múltiples instancias innecesarias de los mismos modelos.
- Detectar automáticamente las capacidades del hardware y permitir seleccionar `automática`, `CUDA` o `CPU`. Informar el dispositivo efectivo por componente e indicar claramente cuando se use CPU en lugar de GPU.
- Adaptar la ejecución al hardware detectado. La RTX 5050 es el equipo de desarrollo y no fija límites de rendimiento para la futura estación con una GPU NVIDIA más potente.
- Centralizar las dependencias y la compatibilidad CUDA en la raíz del proyecto. La reinstalación recreará el entorno virtual a partir de las dependencias declaradas y los recursos de instalación disponibles, sin copiar el entorno de otra máquina.
- Mantener los modelos y recursos disponibles localmente y preservar el funcionamiento offline en producción con cualquiera de los dispositivos admitidos.
