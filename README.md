# SeAIScanv2.0

Sistema modular de visión artificial para las sesiones de inspección de SVTI.

Esta etapa establece la estructura y la arquitectura. Las funciones de operación y las interfaces se incorporarán en etapas posteriores.

## Estructura

| Directorio | Responsabilidad |
| --- | --- |
| `Principal/` | Integración y coordinación de los módulos. |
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
