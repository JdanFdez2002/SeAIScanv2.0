# Principal / Operación SVTI

Desde la raíz del repositorio, con la instalación compartida del equipo, ejecuta

```powershell
.\.venv\Scripts\python.exe ./Principal/principal.py
```

## Operación

La primera captura abre la inspección del camión si hace falta. **Finalizar inspección** y **Siguiente camión** cierran la actual con un clic. Si hay un reconocimiento en curso, el cierre espera a que termine el registro en la inspección de origen. La captura posterior abre la siguiente. El operador determina el cambio de camión incluso cuando dos camiones llegan seguidos o uno permanece varios minutos. Principal recupera la inspección abierta al arrancar. En Configuración → Captura puedes desactivar el inicio automático y utilizar el botón de inicio manual o capturar lecturas independientes.

**Abrir fotografía** muestra la fuente local en el visor de vídeo, ajustada a su tamaño y proporción. **Capturar y leer** procesa el archivo original mediante el mismo coordinador que se usa en directo. Puedes indicar el tipo esperado antes de capturar o dejarlo en **Automático**. Si falta el código, queda un pendiente de la clase conocida o de tipo desconocido.

### Registrar una jornada técnica

1. En **Operación**, pulsa **Registrar jornada técnica**. Crea una jornada con un nombre o selecciona una compatible. Se ofrecen jornadas creadas o activas sin una inspección de Laboratorio abierta y cuya procedencia técnica, si existe, corresponde al mismo almacén operativo.
2. Trabaja desde Principal con los controles habituales. Junto al acceso se muestran el nombre y los totales archivados de inspecciones, capturas y lecturas. Una captura independiente se conserva en la jornada aunque no tenga camión. La jornada recopila los eventos posteriores a su activación, incluida cualquier edición que hagas sobre una lectura anterior. El intento original de esa lectura puede quedar fuera del período.
3. Pulsa **Finalizar registro técnico**. Principal espera los procesamientos y ediciones ya solicitados y entrega el cierre después de los datos. Puedes continuar usando Principal y la inspección operativa.
4. Puedes cerrar Principal o Laboratorio y continuar la jornada más tarde. Principal recupera el período activo del mismo almacén operativo después de adquirir la reserva exclusiva. Sin una vinculación activa, el registro comienza desactivado.
5. Si falla el almacenamiento, **Recuperar pendientes** reintenta la entrega. Los envíos en disco sobreviven al reinicio. Si quedan envíos únicamente en memoria, Principal espera las capturas y ediciones y ofrece **Reintentar** o **Cancelar** antes de salir.

En **Historial**, la pestaña **Inspecciones** muestra inicialmente las inspecciones de la jornada técnica vinculada. El selector **Todas las inspecciones** amplía la vista al historial operativo completo. Las inspecciones se identifican por su vínculo de origen, incluidas las pendientes de entrega.

En **Jornadas** de Laboratorio, selecciona una fila para consultar sus datos o solicitar la finalización. Una reapertura explícita desde Laboratorio recupera la vinculación autorizada con el mismo almacén operativo, tanto con Principal abierto como al reiniciarlo. Si Principal está procesando una captura, la completa y entrega sus registros antes del cierre técnico. [Consulta de registros de Principal](../Laboratorio/README.md#jornadas-registradas-desde-principal)

**Conectar cámara** solicita la contraseña de la sesión. El selector **Vídeo** elige el canal del visor y **Captura** el canal de la fotografía de reconocimiento. El canal visible puede usarse también para capturar. Cambiar el canal de vídeo detiene el movimiento y limpia la selección anterior.

| Acción | Control |
| --- | --- |
| Elegir objetivo | Clic izquierdo sobre una caja YOLO vigente |
| Mover la cámara | Mantener pulsados los botones de dirección, usar W/A/S/D con el visor enfocado o arrastrar con el botón derecho |
| Zoom y enfoque | I/K o rueda para zoom, J/L para enfoque, o botones del panel PTZ |
| Parada de emergencia | Esc o **Parada PTZ** |
| Captura puntual | **Capturar y leer** en una fuente disponible |

Activa **Detectar en vídeo** en Configuración para ver cajas y utilizar autoseguimiento. La disponibilidad de los controles depende del estado del vídeo y de las capacidades que comunica la cámara. El movimiento manual tiene prioridad. Al cambiar de pestaña o abandonar la ventana se detienen los mandos.

La captura automática arranca desactivada. Habilita **Autoseguimiento** y luego **Captura automática**. El disparo requiere la preparación estable de Seguimiento y una inspección abierta o el inicio automático habilitado. Principal admite un procesamiento a la vez y respeta el intervalo y límite por objetivo. Al obtener una lectura reconocida sin pendientes o alcanzar el límite se desarma. En **Cámara y seguimiento**, **Leer otro objetivo del camión** inicia el contador de otro objeto dentro de la misma inspección. Las fotografías sucesivas del mismo objetivo comparten su identificador. Desmarcar la captura automática detiene nuevos disparos.

## Inspección e historial

Las tarjetas muestran el código completo, el tipo y el estado. Operación destaca hasta tres sugerencias y prioriza las que tienen dígito verificador correcto. **Ver candidatos** abre el listado completo con búsqueda y filtros. Las tarjetas ofrecen **Corregir**, **Incluir** y **Descartar** según el estado de la lectura. Al incluir un texto adicional o desconocido, el selector solicita el tipo. Al guardar una corrección con tipo patente, contenedor o precinto, Principal incluye el código automáticamente en su inspección. **Más…** permite abrir la evidencia o cambiar la asociación. Descartar conserva la observación y su evidencia.

Cada inspección presenta una entrada por clase y código y reúne los pendientes repetidos por jornada, objetivo y tipo. Al seleccionar el identificador correspondiente, el pendiente de ese objetivo deja de contarse en el resumen. Cada observación, su fotografía y su intento continúan disponibles en el historial individual.

**Agregar** incorpora identificadores omitidos. En Operación se vinculan a la última captura del objetivo actual cuando existe. Desde Historial se agregan directamente a la inspección seleccionada. Se puede cerrar una inspección con pendientes y completarlos después.

Historial abre en **Inspecciones**. Busca y selecciona una inspección a la izquierda. **Evidencias** muestra una entrada por intento. Al abrirla puedes consultar su fotografía original, recortes, lecturas vinculadas y traza técnica. Las lecturas sin vínculo a un intento aparecen como entradas independientes.

Para eliminar inspecciones, marca sus casillas o selecciona una y pulsa **Eliminar inspecciones…**. La confirmación indica cuántas inspecciones y lecturas se eliminarán. Si alguna inspección tiene un procesamiento activo, el lote se rechaza. En **Lecturas individuales**, usa las casillas **Marcar** o la selección de filas para asociar o eliminar una o varias lecturas. **Eliminar lecturas…** pide confirmación con el total. Registros conserva la evidencia que todavía pertenece a una captura o lectura superviviente.

En **Lecturas individuales**, el selector **Todas las inspecciones** puede combinarse con la búsqueda y los filtros. Desde **Inspecciones**, el botón **Ver lecturas de la inspección** abre la tabla filtrada. Selecciona filas con clic, arrastre, Ctrl o Shift. Las casillas reflejan la selección, que puedes cambiar con **Seleccionar todo**, **Desmarcar todo** o un clic en el área vacía. Pulsa **Fecha**, **Lectura**, **Tipo** o **Código** para ordenar. La fecha visible usa la hora local y el orden se determina por el instante de registro.

El fondo amarillo y el candado identifican las lecturas incluidas en una inspección abierta o cerrada. **Eliminar lecturas…** confirma únicamente el total de lecturas eliminables. Las protegidas se conservan, incluso si estaban seleccionadas junto a las demás. Puedes retirarlas voluntariamente con **Descartar** o cambiar su asociación desde **Asociar…**. **Eliminar inspecciones…** sigue disponible para eliminar una inspección completa con sus lecturas.

El archivado futuro deberá definir períodos de retención, destino, verificación de los respaldos y recuperación de inspecciones archivadas. En la etapa 08.4.2 la eliminación es manual.

**Exportar JSON** usa las inspecciones marcadas o la inspección activa en el listado. Incluye los precintos, contenedores y patentes seleccionados. La casilla opcional incluye pendientes en su propia lista con código `null`. **Exportar respaldo técnico** genera un ZIP del almacén operativo completo con SQLite y archivos de evidencia.

## Preferencias e integración

Arrastra el separador para distribuir el espacio entre vídeo y lecturas. En Apariencia y controles puedes colocar la inspección al costado o debajo del vídeo. Principal guarda el tamaño y posición de la ventana, la distribución, la visibilidad del panel PTZ, el tema y los límites de captura mediante QSettings. El tema inicial es oscuro. Los parámetros técnicos se editan por categoría y se guardan con las API de Configuracion. Apariencia y límites se aplican al guardar. Reiniciar Principal aplica el conjunto de ajustes de motores y almacenamiento. La contraseña de cámara se entrega en memoria.

Principal usa una instancia operativa de `CoordinadorGeneral`. El coordinador crea la sesión de vídeo al conectar y presta a Captura y al vídeo el mismo detector. Un solo Tracker envía los mandos a ISAPI. La desconexión solicita la parada y cierra los trabajadores. La salida espera el drenaje del coordinador. El visor de cajas y los formularios de revisión y evidencia son componentes compartidos con los módulos independientes.

El selector de tema aplica y guarda el cambio inmediatamente. La transición explícita entra por `Principal.siguiente_camion()`, disponible para una futura señal de cambio de camión. La validación de campo del seguimiento, la óptica y los límites de captura automática queda pendiente.

El paquete `Interfaz` reúne la hoja QSS, las paletas clara y oscura y los componentes Qt reutilizables. Los encabezados de Configuración se abren con clic, espacio o teclado y conservan los formularios persistentes de cada motor.
