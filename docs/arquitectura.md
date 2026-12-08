# Arquitectura de SeAIScanv2.0

## Módulos y dependencias

`Principal` (operación SVTI) y `Laboratorio` (validación técnica) utilizarán una instancia de `CoordinadorGeneral` por aplicación. El coordinador es un servicio Python sin interfaz gráfica. Compone los motores de `Camara`, `Seguimiento`, `Captura`, `OCR`, `Identificadores` y `Registros`. Las interfaces PySide6 independientes de esos seis módulos siguen usando sus respectivos motores.

`Compartido` define los contratos y estructuras comunes, incluidos el contexto del intento, su traza, el resultado y la referencia verificada. Los motores dependen de esos contratos. Ambas aplicaciones llaman al coordinador y reciben los resultados mediante futuros.

Cuando se incorporen los módulos, sus paquetes se declararán en la configuración de empaquetado de la raíz y se instalarán en el entorno virtual compartido. En desarrollo podrá usarse una instalación editable. Los archivos ejecutables de las interfaces usarán importaciones absolutas, de modo que `python ./Seguimiento/seguimiento.py` funcione desde la raíz con el entorno configurado, sin modificar `sys.path`. Se mantendrá un único repositorio Git y se admitirá otro entorno virtual solo ante una incompatibilidad técnica demostrable.

## Configuración y operación

Las interfaces independientes y `Principal` leerán y escribirán la misma configuración persistente en `Configuracion/`, con rutas resueltas de forma coherente entre puntos de entrada. `Modelos/` alojará los recursos de inferencia locales y `Datos/` los datos de operación. `Registros` gestionará SQLite, las evidencias y la asociación de lecturas con sesiones de inspección.

Una única autoridad por sesión de operación administrará el movimiento físico PTZ. Las solicitudes manuales y las de autoseguimiento pasarán por esa autoridad antes de llegar a la cámara, incluso si coinciden entradas de más de una interfaz. Producción operará offline con acceso a la cámara por red local y disponibilidad local de modelos, configuración y datos.

El coordinador procesa archivos locales por defecto. Para una captura utiliza el `VideoStream` que ya mantiene la sesión. El bucle de vídeo puede ofrecer fotogramas a su mismo `Detector` y conserva la autoridad PTZ en un único `Tracker` con su `IsapiController`. Registros abre un almacén por ámbito. Laboratorio conserva en el suyo las verificaciones manuales por jornada y objetivo. [API y contratos de la etapa 07](../Coordinador/README.md)

En la etapa 08.1, Principal solicita al coordinador la apertura explícita de una `SesionVideo`. El temporizador gráfico actualiza seguimiento y presentación desde un único hilo. RTSP, ISAPI y el detector conservan sus propios trabajadores. Los futuros del coordinador entregan las lecturas y consultas de Registros al hilo gráfico una vez terminadas. [Integración y controles de Principal](../Principal/README.md)

Desde la etapa 08.4.1, el reconocimiento automático combina el OCR de la foto completa y de cada recorte detectado dentro de un solo intento. Identificadores recibe un informe con la geometría de ambas fuentes en coordenadas del original y agrupa las observaciones repetidas con sus evidencias. [Flujo integrado y trazabilidad](../Coordinador/README.md)

Desde la etapa 08.4.2, Principal muestra las evidencias por intento y usa el coordinador para solicitar correcciones y eliminaciones. Registros aplica las modificaciones en transacciones SQLite y conserva los archivos con referencias vigentes. El archivado futuro requerirá definir retención, almacenamiento y restauración antes de incorporarlo al flujo operativo. [API y persistencia de Registros](../Registros/README.md)

En la etapa 09.1, Laboratorio compone el coordinador con el ámbito técnico de Registros. Cada camión utiliza una sesión del almacén técnico. La relación entre una captura y sus objetivos admite varios objetivos físicos, con historial de revisión. Las referencias comprobadas se incorporan por una API de campo separada del procesamiento. [API y modelo de datos de Laboratorio](../Laboratorio/README.md)

Principal y Laboratorio comparten el panel de inspección, las tarjetas de identificadores y el buscador de candidatos de `Interfaz.inspeccion`. Cada aplicación conecta las acciones a su API de almacenamiento. En Laboratorio, la selección operativa y las referencias verificadas tienen historiales independientes. [Operación y revisión de campo](../Laboratorio/README.md)

Desde la etapa 09.2.2, Principal activa la entrega técnica a través de `CoordinadorGeneral`. Registros conserva en el almacén operativo una cola de eventos confirmados junto con el cambio operativo y retiene las evidencias hasta su entrega. El trabajador aplica cada evento al almacén técnico en una transacción que incluye su identificador de recepción. Si el proceso termina entre esa confirmación y el acuse en origen, el siguiente envío del mismo evento se reconoce como entregado. Las evidencias se copian al inventario técnico por huella y los cambios hechos desde Laboratorio actúan sobre su propio almacén.

Las colas del coordinador delimitan el inicio y el cierre del registro y el cambio de inspección. Laboratorio consulta instantáneas SQLite mientras Principal trabaja. La proyección reutiliza las salidas y metadatos obtenidos durante el procesamiento original. Un intento conserva su procedencia aun si carece de inspección, y una revisión de campo determina qué objetivo físico corresponde a la evidencia. [Operación desde Principal](../Principal/README.md#registrar-una-jornada-técnica)

## GPU y portabilidad

- Priorizar CUDA para la inferencia de modelos compatibles. Evaluar NVDEC para la decodificación RTSP y usar la GPU en el procesamiento de imágenes cuando exista una mejora real de rendimiento.
- Priorizar baja latencia, estabilidad y precisión. Evitar transferencias innecesarias entre RAM y VRAM, mantener los modelos cargados en memoria cuando convenga y evitar múltiples instancias innecesarias de los mismos modelos.
- Detectar automáticamente las capacidades del hardware y permitir seleccionar `automática`, `CUDA` o `CPU`. Informar el dispositivo efectivo por componente e indicar claramente cuando se use CPU en lugar de GPU.
- Adaptar la ejecución al hardware detectado. La RTX 5050 es el equipo de desarrollo y no fija límites de rendimiento para la futura estación con una GPU NVIDIA más potente.
- Centralizar las dependencias y la compatibilidad CUDA en la raíz del proyecto. La reinstalación recreará el entorno virtual a partir de las dependencias declaradas y los recursos de instalación disponibles, sin copiar el entorno de otra máquina.
- Mantener los modelos y recursos disponibles localmente y preservar el funcionamiento offline en producción con cualquiera de los dispositivos admitidos.
