# SeAIScanv2.0

Sistema modular de visión artificial para las sesiones de inspección de SVTI.

La etapa 07 integra los seis motores en un coordinador Python común. Principal y Laboratorio serán aplicaciones independientes que consumirán su API.

## Estructura

| Directorio | Responsabilidad |
| --- | --- |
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
| Próximas aplicaciones | Principal para la operación SVTI y Laboratorio para la validación técnica | Pendientes |
| Evaluación e informes | Reconocimiento por número de intentos y generación de informes con evidencias de terreno | Pendientes |

La [API del coordinador](Coordinador/README.md) documenta la integración de ambas aplicaciones, el ciclo de una inspección y la recuperación de evidencias.
