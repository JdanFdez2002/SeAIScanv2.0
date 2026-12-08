# SeAIScanv2.0

Sistema modular de visión artificial para las sesiones de inspección de SVTI.

Principal integra los seis motores mediante el coordinador común. Desde la raíz se inicia con `.\.venv\Scripts\python.exe ./Principal/principal.py`. Consulta los [controles de operación](Principal/README.md).

## Estructura

| Directorio | Responsabilidad |
| --- | --- |
| `Principal/` | Aplicación de operación SVTI con fuentes de cámara y fotografía local. |
| `Laboratorio/` | Evaluación de terreno por jornada, camión, objetivo físico y captura. [API y modelo de datos](Laboratorio/README.md) |
| `Coordinador/` | Procesamiento de fotos, captura, clasificación, evidencias e intervenciones por intento. |
| `Camara/` | RTSP, canales 101/102/103 y control Hikvision de PTZ, enfoque y zoom. |
| `Seguimiento/` | Detección con YOLO, selección manual y automática de objetivos y autoseguimiento. |
| `Captura/` | Fotografía de alta resolución, recorte del objetivo y procesamiento de imágenes. |
| `OCR/` | Recepción de imágenes y devolución de resultados de reconocimiento. |
| `Identificadores/` | Clasificación y validación de precintos, códigos de contenedores y patentes. |
| `Registros/` | SQLite, evidencias, filtros, edición, vinculación de lecturas y sesiones de inspección. |
| `Compartido/` | Contratos y estructuras de datos comunes. |
| `Modelos/` | Recursos locales de los modelos de inferencia. |
| `Configuracion/` | Configuración persistente compartida. |
| `Datos/` | Datos locales de operación y evidencias. |
| `docs/` | Documentación del proyecto. |

Consulta la [arquitectura](docs/arquitectura.md) para conocer las reglas de integración y despliegue, y [AGENTS.md](AGENTS.md) para las reglas de trabajo en el repositorio.

## Hoja de ruta

| Etapa | Entrega | Estado |
| --- | --- | --- |
| 01–06.2 | Motores e interfaces independientes de Cámara, Seguimiento, Captura, OCR, Identificadores y Registros | Registros 06.1 y 06.2 validados manualmente |
| 07 | Coordinador general, trazabilidad por captura y referencias verificadas de objetivos | Implementada. Validación de ejecución y de cámara en terreno pendiente |
| 08.1 | Principal para la operación SVTI | Implementada. Validación funcional y de campo pendiente |
| 08.2 | Inicio por captura, siguiente camión, selección de identificadores e historial por inspección | Implementada. Revisión estática |
| 08.3 | Rediseño de Principal, historial maestro-detalle y exportaciones | Implementada. Revisión estática |
| 09.1 | Infraestructura y almacenamiento del Laboratorio de terreno | Implementada. Validación de ejecución y terreno pendiente |
| 09.2 | Laboratorio con flujo de operación compartido con Principal, historial técnico y resultados por camión | Implementada. Revisión estática |
| 09.2.2 | Registro técnico opcional desde Principal y consulta concurrente en Laboratorio | 17/17 comprobaciones funcionales locales |
| 09.2.3 A | Gestión de jornadas, continuidad tras reinicio y cierre coordinado | 20/20 comprobaciones funcionales locales |
| 09.2.3 B | Reapertura sincronizada, historial por camión, búsqueda JSON y filtro de inspecciones | Implementada. Revisión estática. Validación funcional pendiente |
| 09.2.3 C | Distribución de Laboratorio, navegación JSON, visor fotográfico compartido, motivos opcionales y reglas de identificadores | Implementada. Revisión estática. Validación funcional pendiente |
| Evaluación e informes | Reconocimiento por número de intentos y generación de informes con evidencias de terreno | Pendientes |

La [API del coordinador](Coordinador/README.md) documenta la integración de ambas aplicaciones, el ciclo de una inspección y la recuperación de evidencias.
