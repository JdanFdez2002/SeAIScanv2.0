# Coordinador general · etapa 07

`CoordinadorGeneral` procesa una captura por solicitud y devuelve un `Future[ResultadoIntento]`. Una aplicación crea una instancia durante su arranque, comparte esa instancia entre sus vistas y la cierra al salir. El cálculo, el acceso a cámara y las escrituras de cada solicitud se ejecutan en un trabajador en orden de envío. Los modelos se cargan al usarlos y se reutilizan durante la sesión.

## Integración de Principal y Laboratorio

Principal usa `CoordinadorGeneral()`. Lee la configuración compartida de los motores y guarda los datos en la carpeta elegida en Registros, normalmente `Datos/Registros`. Desde la etapa 08.4.1, cada solicitud automática ejecuta OCR sobre la foto original una vez, con las rotaciones configuradas, y sobre todos los recortes con detección de YOLO. Si no hay detecciones, el informe contiene solo la lectura de la foto completa. Si falla la detección, el coordinador registra el fallo y procesa la original disponible.

Identificadores recibe las lecturas juntas y agrupa las observaciones cuando coinciden el código normalizado, la clase y la ubicación en la foto. Cada candidato agrupado conserva la evidencia de sus lecturas, con su método, orientación y recorte cuando corresponde. Las lecturas, los recortes y sus tiempos se guardan en el mismo intento.

Laboratorio usa `CoordinadorGeneral(ambito="laboratorio")`. Ejecuta el mismo código y abre otra base y otro archivo de evidencias en `Datos/Laboratorio`. Puede seleccionar otra ubicación con `carpeta_tecnica`. Los dos almacenes registran su ámbito y conservan sus propios ID de inspecciones y lecturas. El coordinador lee los recursos de modelos del equipo.

Ejemplo para un consumidor de consola o un trabajador de la aplicación:

```python
from Coordinador import ContextoIntento, CoordinadorGeneral

servicio = CoordinadorGeneral()
try:
    inspeccion = servicio.iniciar_inspeccion("Inspección de acceso").result()
    contexto = ContextoIntento("jornada-15", "objetivo-04", inspeccion_id=inspeccion)
    intento = servicio.procesar_foto(r"C:\fotos\captura.jpg", contexto).result()
    servicio.finalizar_inspeccion(inspeccion).result()
    if intento.pendientes:
        lectura_a_revisar = intento.pendientes[0]
        # El operador puede completar esta lectura después del cierre.
finally:
    servicio.cerrar().result()
```

En PySide6, inicializa el servicio fuera del hilo gráfico si la apertura del almacén puede requerir una migración. Envía el trabajo y devuelve el control al bucle de eventos. Usa `Future.add_done_callback` para emitir una señal Qt conectada al receptor de la interfaz mediante una conexión encolada. Lee `result()` cuando el futuro haya terminado y maneja también sus excepciones. Las consultas síncronas disponibles a través de `servicio.registros` deben ejecutarse en un trabajador.

En una sesión con cámara, la aplicación entrega a `capturar(flujo, camara, contexto)` su `Camara.rtsp.VideoStream` y su `CameraSettings`. Captura elige el canal configurado y registra el canal efectivo. La aplicación mantiene el flujo abierto hasta terminar las capturas encoladas. Para vídeo en vivo, usa `servicio.detector.offer(...)` y `snapshot()` sobre el detector compartido con Captura. Configura sus preferencias al construir el servicio. El bucle de seguimiento entrega las observaciones al único `Tracker` de la sesión. Los movimientos automáticos, manuales y las paradas pasan por ese mismo `Tracker` y su único `IsapiController`. El modo local solo requiere una ruta a la fotografía.

## API pública

Importa `CoordinadorGeneral`, `OpcionesReconocimiento`, `ContextoIntento`, `ResultadoIntento` y `ReferenciaVerificada` desde `Coordinador`. Los contratos de persistencia y resultado viven en `Compartido.integracion`.

| Llamada | Resultado |
| --- | --- |
| `CoordinadorGeneral(*, ambito="operacion", carpeta_tecnica=None, config_ocr=None, seguimiento=None, config_identificadores=None)` | Abre Registros y compone los motores con sus configuraciones públicas. Acepta instancias de `ConfigOCR`, `TrackingSettings` y `ConfigIdentificadores`. Los valores omitidos se leen de la configuración compartida al abrir. |
| `procesar_foto(ruta, contexto, opciones=…, *, fecha=None)` | Archiva los bytes del archivo y procesa esa copia. La fecha local usa la aportada o el instante de ingreso. |
| `capturar(flujo, camara, contexto, opciones=…)` | Obtiene una fotografía del flujo existente y procesa los bytes archivados. La fecha procede de Captura. |
| `iniciar_inspeccion(nombre)`, `finalizar_inspeccion(id)` | El inicio devuelve el ID de sesión de Registros. El cierre admite lecturas pendientes. |
| `registrar_pendiente(intento_id, tipo, motivo)` | Agrega un pendiente vinculado a la fotografía del intento. Devuelve el ID de lectura. |
| `completar_pendiente(lectura_id, codigo, *, tipo=None, motivo="")` | Completa esa lectura en su inspección. El historial conserva el motivo cuando el operador lo proporciona. |
| `agregar_manual(intento_id, codigo, tipo)`, `corregir(lectura_id, codigo, tipo, motivo)` | El alta devuelve el ID del identificador omitido. La corrección conserva la lectura de origen, el valor anterior y el posterior. |
| `detalle_intento(intento_id)`, `leer_recorte(intento_id, indice)` | Recuperan el detalle persistido o los píxeles BGR del recorte en su resolución original. El índice comienza en cero. |
| `registrar_referencia(referencia)` | Agrega una verificación manual al historial de un objetivo de Laboratorio. |
| `cerrar()` | Devuelve un futuro que termina al drenar los trabajos y liberar los motores propios. Puede llamarse varias veces. Con envíos técnicos únicamente en memoria, el futuro informa del bloqueo y el coordinador sigue disponible para recuperar los envíos o continuar la operación. |

Los métodos de la tabla, salvo el constructor, entregan futuros. Un futuro de procesamiento se puede cancelar antes de que el trabajador lo inicie. El cierre acepta la finalización de los trabajos ya enviados.

`OpcionesReconocimiento(metodo, automatica, ajustes, captura)` conserva los valores de `OCR.coordinador.METODOS` para los llamadores existentes. El valor predeterminado `YOLO + OCR` ejecuta el flujo integrado mediante `CoordinadorOCR.procesar_integrado`. Las solicitudes explícitas `Original` y `Comparativo` siguen usando la API de diagnóstico de OCR. `automatica` controla los pases de rotación. `ajustes` es un `OCR.imagenes.AjustesImagen`. `captura` admite `CaptureSettings` para fijar confianza YOLO, resolución y margen en esa solicitud.

## Identidad y trazabilidad

| Contrato | Campos y significado |
| --- | --- |
| `ContextoIntento` | `jornada_id` y `objetivo_id` son identificadores estables asignados por la aplicación. Reutiliza el par para todas las capturas del mismo objetivo real. `inspeccion_id` indica una sesión concreta. Al omitirlo, `asociar_activa=True` fija la inspección activa al comenzar el trabajo. Con `False`, la captura puede quedar independiente. `tipo_previsto` orienta el alta pendiente. |
| `ResultadoIntento` | `intento_id` es único. `numero` comienza en 1 por jornada y objetivo. `inspeccion_id` identifica la sesión fijada. `lecturas` y `pendientes` contienen los ID de las altas confirmadas por Registros. `traza` conserva el procesamiento obtenido, incluso ante un error de escritura posterior. |
| `TrazaIntento` | `configuracion` recoge el método, ajustes, rotaciones, umbrales, ajustes de rendimiento y patrones. `versiones` incluye versiones instaladas, Python, plataforma y huellas SHA-256 de modelos locales. Los resultados incluyen el dispositivo efectivo de YOLO y OCR. Cuando PyTorch lo expone, también se guarda la versión de su runtime CUDA y el modelo de GPU usado por OCR. |
| `TrazaIntento.procesamiento` | Representación de `ProcesamientoFoto` con la lectura original, cajas devueltas por el detector y recortes únicos con límites y detección. Guarda regiones OCR con texto, geometría en la foto original y confianza, además de orientaciones y errores. `respaldo` indica el uso de la foto completa cuando faltan detecciones o falla la preparación de recortes en el flujo integrado. El original archivado y los límites de cada recorte permiten recuperar sus píxeles aunque OCR falle. |
| `TrazaIntento.candidatos` | Salida de Identificadores, con clase, texto normalizado, validación, sugerencias, regiones de origen y asociaciones geométricas. En `detalle_intento()["lecturas"]`, los campos `candidato` y `recorte` apuntan por índice a la salida correspondiente. Las altas manuales conservan el vínculo al intento. |
| `TrazaIntento.segundos` | Segundos de adquisición, reconocimiento, clasificación, registro y total hasta preparar el último guardado. La captura de cámara tiene su propio cronómetro. Dentro del procesamiento figuran detección, preparación con Captura, OCR, recortes y pases de orientación. Son duraciones anidadas. El tiempo en cola y la transacción de cierre quedan fuera del total. |
| `Incidencia` | Etapa, motivo y, si corresponde, índice del recorte. Una lectura fallida conserva sus evidencias mientras los demás recortes y candidatos continúan. |
| `ReferenciaVerificada` | Jornada, objetivo, tupla de códigos comprobados en terreno y operador. Una tupla vacía representa un objetivo verificado sin códigos. Cada revisión agrega una fila fechada. |

Cada solicitud de foto representa una adquisición destinada a reconocer el objetivo. El ordinal se asigna una vez al archivar la fotografía. Los métodos comparados, los giros, los recortes y las ediciones manuales comparten ese ordinal. Una adquisición fallida antes del archivo queda registrada con su motivo y `numero=None`. Si se pierde el proceso, el intento puede quedar **en curso**. Su original archivado, la última traza confirmada y las lecturas comprometidas siguen disponibles.

El coordinador registra los candidatos antes de generar los pendientes. Cada detección puede dejar un pendiente del tipo detectado si carece de un código con formato reconocido o verificador válido asociado a esa caja. El pendiente guarda el motivo, el índice y los límites del recorte. Un precinto detectado sin código y un contenedor o patente reconocidos en la misma foto quedan registrados por separado dentro del intento.

Si el contexto indica un tipo previsto y la foto carece de una lectura válida y de una detección de ese tipo, se registra un pendiente de la foto. Si el tipo es desconocido, el pendiente de la foto se usa cuando faltan tanto detecciones como identificadores utilizables. Los fragmentos y los candidatos en revisión conservan sus estados y evidencias.

Para consultar los resultados después de reiniciar, usa `registros.listar_intentos(jornada_id, objetivo_id)`, `detalle_intento(intento_id)` y `registros.detalle(lectura_id)`. El último devuelve el identificador vigente, el original, los vínculos actuales y el historial de intervenciones. `registros.listar(codigo_pendiente=True)` localiza pendientes. `detalle_intento()["foto"]` es una ruta relativa que resuelve `registros.ruta_evidencia(...)`. El respaldo habitual de Registros incluye trazas y originales.

Una evaluación futura podrá unir los intentos numerados con `registros.referencias(jornada_id, objetivo_id)` en el almacén técnico. Para medir el reconocimiento automático se leen los candidatos originales de cada intento. Las verificaciones se escriben y consultan por una API independiente. El detector, OCR e Identificadores reciben solo la fotografía, sus resultados intermedios y su configuración.

## Adaptaciones de las API existentes

Principal 08.3 usa `exportar_operacion(ruta, ids, incluir_pendientes=True)` para crear un JSON versionado con la selección de las inspecciones indicadas. `exportar_tecnico(ruta)` llama al respaldo ZIP de Registros y conserva la base y los archivos de evidencia. `consultar_evidencias(sesion)` lista capturas y lecturas de una inspección. `evidencia_intento(id)` recupera el original y los límites de recorte mediante el detalle existente. Estas llamadas devuelven futuros y reutilizan el almacén del coordinador.

Principal usa `conectar_video(camara, clave)` para crear explícitamente una sesión con el detector compartido. La sesión se actualiza desde el hilo de operación y expone el flujo utilizado por `capturar`. `desconectar_video()` solicita la parada y devuelve el futuro de cierre cuando existe una sesión. `cerrar()` también desconecta el vídeo. El flujo de fotografías locales sigue entrando por `procesar_foto`.

`inspeccion_activa()`, `consultar_operacion(filtros, pendientes=None)` y `detalle_lectura(id)` devuelven futuros para recuperar, respectivamente, el ID activo, el par de listas de inspecciones y lecturas, y el detalle individual. `ruta_evidencia(relativa)` resuelve una ruta del archivo operativo. `asociar_lectura(lectura, sesion)` e `ingreso_manual(codigo, tipo, sesion, foto=None)` delegan las escrituras a Registros en el trabajador del coordinador.

- OCR admite un detector prestado y expone sus detecciones y tiempos de recorte. La interfaz OCR puede seguir creando su detector o aportando su propio `CaptureEngine`.
- Registros admite intentos, ordinales y referencias, y enlaza cada alta con su intento dentro de la misma transacción. Reutiliza su SQLite, archivo de originales por contenido, representación de recortes e historial. La migración se aplica al abrir el almacén con esta versión.
- Registros migra al esquema 4. La migración conserva el ámbito definido en el esquema 3. Las bases de versiones 1 y 2 se consideran operativas.

En 08.2, `procesar_foto` y `capturar` admiten el argumento opcional `abrir_inspeccion=True`. Registros fija la sesión en la misma transacción que crea el intento. `panel_camiones(sesion=None)` devuelve inspecciones y observaciones agrupadas para presentación. `seleccionar_camion(ids, sesion, incluir, tipo=None)` registra la decisión con su inspección, y admite confirmar una clase. `asociar_lecturas(ids, sesion)` reasigna o desvincula un lote atómicamente. Cada operación devuelve un futuro. Principal utiliza `edicion_en_paralelo=True` para atender consultas y correcciones durante el OCR con el mismo almacén. Los demás consumidores conservan por defecto la cola única y el comportamiento previo al iniciar intentos.
## Registro opcional de Principal

`jornadas_compatibles()`, `iniciar_registro_tecnico(nombre=...)`, `iniciar_registro_tecnico(jornada=...)`, `finalizar_registro_tecnico()` y `recuperar_registro_tecnico()` devuelven futuros en el coordinador operativo. Las transiciones esperan las capturas y ediciones anteriores. La entrega registra su progreso y sus errores en `registro_tecnico`. El procesamiento admite los parámetros opcionales `disparo` y `preferencias` para documentar la solicitud original. [Persistencia y recuperación](../Registros/README.md)
