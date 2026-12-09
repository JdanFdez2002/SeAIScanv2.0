# Laboratorio de terreno, etapa 09.3

Laboratorio registra qué camiones y objetivos físicos se evaluaron, qué devolvió el sistema y qué comprobó una persona.

Desde la raíz, con la instalación compartida del proyecto, abre la aplicación con `python ./Laboratorio/laboratorio.py`. El motor se importa con `from Laboratorio import MotorLaboratorio` y funciona sin crear una aplicación Qt.

## Interfaz de terreno

- **Jornadas.** Busca por nombre, fecha, ubicación o responsable y filtra por estado. Selecciona una fila para abrir el detalle. Usa Ctrl o Mayús para seleccionar varias. Al vaciar la selección se recupera una jornada activa si existe. Arrastra el separador para distribuir el espacio entre la lista y las acciones del panel derecho. La aplicación recuerda la distribución. Evaluación, Historial y Resultados requieren una única jornada seleccionada. Una jornada finalizada admite consultas hasta que se reabre explícitamente para capturar. Las acciones actúan sobre la jornada abierta, que aparece arriba de las pestañas. **Corregir jornada** guarda el operador y los valores anterior y posterior. Cierra el camión activo antes de finalizar la jornada.
- **Evaluación.** Al iniciar o reabrir una jornada se abre la vista de operación. Pulsa **Conectar cámara**, **Abrir fotografía** o **Abrir vídeo**. En vídeo puedes reproducir, pausar y elegir un fotograma. **Capturar y leer** archiva la imagen mostrada y abre el camión si hace falta. En cámara puedes elegir una caja YOLO, usar los botones PTZ o los mandos del visor y activar **Autoseguimiento** y **Captura automática**.
- Revisa **Seleccionados**, **Sugeridos** y **Pendientes** en las mismas tarjetas que utiliza Principal. **Ver candidatos** abre el listado completo del camión. **Incluir**, **Corregir**, **Descartar** y **Agregar** registran la intervención. Configura el operador una vez o confírmalo en la primera intervención. **Condiciones** y **Acotación rápida** son opcionales. **Siguiente camión** espera el registro de la captura y cierra la inspección.
- **Historial.** Selecciona una inspección para registrar un objetivo físico, incluso después del cierre. Revisa los objetivos, referencias y asociaciones desde los detalles. La vista de objetivos permite seleccionar varios del camión activo y preparar las siguientes capturas. Desde los intentos puedes abrir el original, sus recortes y la traza, revisar detecciones o solicitar un intento adicional manual sobre la fuente de Evaluación.
- **Resultados.** Consulta los identificadores seleccionados de cada camión y su cierre. La verificación de terreno tiene su propio historial.
- **Configuración.** El tema oscuro es el predeterminado. El tema, operador, geometría, paneles y preferencias de fuente y canales se guardan bajo la configuración de Laboratorio. Los motores y ajustes de base proceden del proyecto compartido.

### Jornadas registradas desde Principal

La lista de **Jornadas** detecta los cambios externos mientras está visible. Conserva selección y desplazamiento y aplaza la actualización durante la edición de formularios. La fila amarilla y el candado identifican una jornada activa. **Eliminar jornadas** requiere confirmación y admite una selección múltiple. Si alguna jornada está activa, tiene entregas pendientes o su origen no puede verificarse, Registros protege el lote completo. La eliminación alcanza los datos técnicos de la selección y las evidencias que quedan sin referencias.

**Finalizar jornada** puede solicitarse desde el detalle. El título indica cuándo hay un cierre solicitado. Principal completa la captura técnica admitida y entrega la cola en orden. Si Principal está cerrado y la cola está vacía, Laboratorio completa el cierre directamente. Si quedan envíos en disco, abre Principal con el mismo almacén para completar la entrega y el cierre. Cerrar las ventanas conserva la jornada y su vinculación. **Reabrir jornada** inicia un nuevo período cuando la jornada tiene una autorización anterior de Principal. Requiere que se hayan entregado los envíos anteriores y que el mismo origen esté libre. Principal detecta la reapertura durante la operación o al próximo arranque. Las jornadas creadas y operadas exclusivamente en Laboratorio siguen bajo control local.

En **Historial**, cada camión tiene un número dentro de la jornada, según el orden de alta de su inspección técnica. Expande su fila para ver todas sus lecturas, candidatos y referencias físicas. Los identificadores seleccionados aparecen también en la fila del camión. Usa la búsqueda, el filtro de estado, Ctrl o Mayús y **Seleccionar camiones visibles** para delimitar el detalle. El menú contextual de la cabecera permite mostrar **Origen**. Las capturas y lecturas independientes tienen su propio grupo.

El selector del panel derecho da acceso a los intentos, asociaciones, revisiones y acotaciones del grupo. Selecciona una lectura o un objetivo del árbol para consultar o revisar su registro. **Abrir evidencia** permite revisar el original, los recortes y la traza. También permite consultar los adjuntos de lecturas sin una captura registrada. **Lecturas** e **Intervenciones** muestran el resultado operativo y sus cambios. En la traza JSON, Ctrl+F enfoca la búsqueda. **Anterior** y **Siguiente** recorren las coincidencias resaltadas. **Limpiar** deja el texto completo disponible para copiar. **Períodos de Principal** conserva el entorno de cada activación y señala interrupciones con fecha de fin desconocida.

La inspección original, el UUID del intento y el vínculo entre candidato, lectura y recorte se conservan si constan en origen. Las series provisionales, detecciones, lecturas sin camión y códigos sin asignación física quedan disponibles para revisión. El límite de intentos de Laboratorio se aplica a sus propias adquisiciones. Las comprobaciones de códigos reales se incorporan por separado mediante **Verificar código real**.

### Asociación de intentos

La captura ordinaria registra camión, jornada y original. Cuando existe un objetivo de seguimiento vigente, el intento de cámara conserva también la caja de la vista previa, canal, secuencia y dimensiones. La foto de reconocimiento tiene sus propias detecciones. El código leído, el número de cajas y la selección de una sugerencia son insuficientes por sí solos para crear un objetivo físico verificado.

Los intentos sin plan explícito llevan una serie provisional. El límite de la jornada se aplica a esa serie y los intentos adicionales quedan identificados. Cambiar de fuente, elegir una caja, pulsar **Leer otro objetivo del camión** o pasar al siguiente camión inicia otra serie. Los objetivos indicados expresamente conservan sus límites individuales. Si se vuelve a evaluar el mismo archivo archivado en el mismo camión sin plan explícito, se recuperan las asociaciones positivas revisadas de ese original cuando los dictámenes vigentes coinciden. La procedencia de esa asociación queda en el historial. Una referencia comprobada se introduce desde Historial y se conserva aparte del reconocimiento.

## Ciclo de una evaluación

```python
from datetime import date
from Laboratorio import EstadoReferencia, MotorLaboratorio

lab = MotorLaboratorio()
try:
    campo = lab.campo
    jornada = lab.crear_jornada("Acceso norte", date.today(), ubicacion="Acceso norte",
                                responsable="Turno A", condiciones={"luz": "natural"}, max_intentos=3)
    campo.iniciar_jornada(jornada)
    camion = campo.iniciar_inspeccion(jornada, "Camión 1")
    patente = campo.registrar_objetivo(camion, "Patente", "delantera")
    precinto = campo.registrar_objetivo(camion, "Precinto", "puerta derecha")
    resultado = lab.procesar_foto(camion, [patente, precinto], ruta_foto).result()
    campo.finalizar_inspeccion(camion)
    campo.finalizar_jornada(jornada)
    # La comprobación independiente también se puede ingresar después del cierre.
    campo.verificar(patente, EstadoReferencia.VERIFICADO, "Operador A",
                    codigos=(codigo_comprobado,), intento=resultado.intento_id)
    datos = campo.consultar_jornada(jornada)
finally:
    lab.cerrar().result()
```

`ruta_foto` y `codigo_comprobado` son datos aportados por el consumidor. Las operaciones de `campo` son síncronas y transaccionales. En una interfaz, envía las escrituras, la obtención del entorno de la jornada y la consulta detallada a un trabajador. Las adquisiciones y el cierre de `lab` entregan futuros del coordinador. Espera los futuros de captura antes de finalizar el camión y consulta tanto sus excepciones como `resultado.traza.incidencias`.

## API pública

| Operación | Contrato |
| --- | --- |
| `MotorLaboratorio(carpeta_tecnica=...)` | Abre una sola instancia de `CoordinadorGeneral` en ámbito técnico. La ruta predeterminada es `Datos/Laboratorio`. |
| `lab.crear_jornada(nombre, fecha, *, ubicacion, responsable, condiciones, max_intentos, opciones)` | Devuelve un ID estable. Acepta fecha ISO o `date`. Los argumentos por nombre son opcionales. Guarda los ajustes de los motores, versiones instaladas, huellas locales y hardware que se pudo consultar. Los ajustes de la jornada describen la línea base. Cada captura conserva los que realmente utilizó. |
| `campo.crear_jornada(..., configuracion=..., versiones=..., hardware=...)` | Entrada de persistencia para metadatos suministrados. Las condiciones y metadatos admiten objetos compatibles con JSON. Los desconocidos quedan nulos. |
| `campo.eliminar_jornadas(ids)` | Elimina el lote técnico en una transacción. Devuelve las rutas huérfanas cuya retirada física falló después de confirmar la eliminación. |
| `campo.iniciar_jornada(id)`, `finalizar_jornada(id)`, `reabrir_jornada(id)` | Transiciones de creada a activa, de activa a finalizada y de finalizada a activa. Cada transición queda fechada. Para finalizar la jornada hay que cerrar su camión activo. |
| `campo.editar_jornada(jornada, operador, *, nombre, fecha, ubicacion, responsable, condiciones, max_intentos)` | Corrige los datos descriptivos y el límite. Conserva el antes y después en `ediciones`. |
| `campo.listar_jornadas()`, `campo.consultar_jornada(id)` | Listado ligero e instantánea detallada de una jornada en una misma transacción de lectura, respectivamente. |
| `campo.iniciar_inspeccion(jornada, nombre, condiciones=...)`, `finalizar_inspeccion(id)` | Cada camión tiene una sesión propia de Registros. La inspección copia las condiciones de la jornada salvo que se proporcionen otras. Puede cerrarse con pendientes. |
| `campo.cambiar_condiciones(inspeccion, condiciones)` | Sustituye las condiciones de ese camión y registra el cambio en el historial de la sesión. Cada intento guarda las condiciones vigentes al admitir la captura. |
| `campo.registrar_objetivo(inspeccion, tipo, descripcion=None, max_intentos=...)` | Devuelve un ID por objeto físico. Admite múltiples patentes, contenedores y precintos, incluso con la misma clase o código, sin detección o sin fotografía. Se pueden inventariar después del cierre. El límite propio prevalece sobre el de la jornada. Dos límites nulos permiten seguir capturando. |
| `lab.procesar_foto(inspeccion, objetivos, ruta, fecha=..., opciones=...)` | Usa una fotografía local. Guarda el origen y archiva los bytes en Registros. |
| `lab.capturar(inspeccion, objetivos, flujo, camara, opciones=...)` | Recibe el flujo y los ajustes de la sesión de cámara del coordinador. Conserva el canal efectivo, la resolución y los canales de imagen. Registra FPS medidos cuando la vista RTSP corresponde al canal capturado. |
| `lab.procesar_fotograma(inspeccion, objetivos, imagen, entrada, fecha=..., opciones=...)` | Recibe la imagen de un fotograma elegido y `EntradaEvaluacion(Fuente.VIDEO, origen, fotograma=..., segundos_video=..., fps=...)`. El índice parte de cero y el tiempo se expresa en segundos. Indica los datos conocidos y deja los demás en `None`. La aplicación que selecciona el fotograma debe conservar su archivo de imagen hasta que termine el futuro. La reproducción y la decodificación continua quedan para la interfaz de vídeo. |
| `campo.revisar_objetivo_intento(intento, objetivo, evaluado, operador, motivo="")` | Añade o retira una asociación de evaluación tras revisar la foto. Conserva el plan inicial y todas las revisiones. Puede incorporar un objetivo descubierto más tarde. |
| `campo.revisar_deteccion(intento, indice, estado, operador, objetivo=...)` | Revisa una caja de `traza.procesamiento.detecciones_originales` por índice desde cero. Admite `confirmada` con objetivo físico, `falso positivo` y `sin resolver`. Cada decisión agrega una revisión fechada. |
| `campo.verificar(objetivo, estado, operador, codigos=(), intento=None)` | Agrega una revisión de la referencia de terreno. Acepta los valores de `EstadoReferencia`. Para `verificado` admite una tupla de códigos o una tupla vacía si se comprobó la ausencia de código. Para `ilegible` y `no verificado` exige la tupla vacía. |
| `campo.intervenir(accion, operador, *, lectura=None, objetivo=None, intento=None, codigo=None, tipo=None, motivo=None)` | Aplica la decisión y registra la lectura, el intento, el objetivo, los valores anterior y posterior, el operador y la fecha en la misma transacción. Devuelve el ID de lectura. |
| `campo.categorias()`, `campo.agregar_categoria(nombre)`, `campo.anotar(jornada, *, inspeccion=None, objetivo=None, intento=None, texto=None, categorias=())` | Observación sobre la jornada o uno de los tres niveles más específicos. Acepta texto libre, una o varias categorías del catálogo, o ambos. |
| `campo.cerrar_interrumpido(intento, operador, motivo="")` | Recupera un intento que quedó en curso tras la pérdida del proceso. Úsalo una vez detenido su trabajador. Conserva la foto, el ordinal y la última traza disponibles. Una solicitud interrumpida antes de archivar la foto libera su reserva. |

### Intervenciones

Usa `AccionCampo.ASOCIAR` para identificar por primera vez el objeto al que pertenece una lectura. `REASOCIAR` registra el cambio de objetivo dentro del mismo camión. Admite `objetivo=None` para retirar la asociación. El historial conserva el vínculo anterior. La lista de objetivos evaluados en la foto y la asignación de cada lectura se revisan por separado.

`SUGERENCIA` y `CANDIDATO` seleccionan una lectura según la propuesta automática archivada. `CORREGIR` requiere el nuevo código y `CLASIFICAR` la nueva clase. La corrección de un identificador de camión lo incluye en el resultado final. `MANUAL` permite completar una lectura pendiente o dar de alta un código omitido, con intento opcional. `DESCARTAR` conserva la lectura y su evidencia. Puede usarse con una lectura espuria sin objetivo físico. Las selecciones y correcciones utilizan las operaciones de Registros. Cada verificación de terreno pasa por `verificar` y conserva su propia secuencia.

## Modelo y evidencias

Registros migra ambos almacenes al esquema 9 con tablas propias para cada ámbito. El respaldo técnico incluye la base SQLite y los originales archivados por contenido. Los intentos y referencias anteriores conservan sus claves históricas. La migración conserva la procedencia desconocida de los registros antiguos.

| Conjunto en `consultar_jornada` | Unidad conservada |
| --- | --- |
| `cambios`, `inspecciones`, `objetivos` | Transiciones de jornada, camiones y objetivos físicos. Cada objetivo tiene `estado_referencia`, número de capturas revisado y `estado_captura`. Un objetivo ilegible o verificado puede estar sin captura. |
| `intentos` | Una fila por solicitud, con origen de entrada, fechas, foto si se obtuvo, condiciones, estado, traza y lista de ID de lecturas sugeridas. Una lista vacía indica que no se propuso ninguna lectura. Un valor nulo indica que la propuesta no se fijó. |
| `objetivos_intento`, `revisiones_objetivo` | Un par captura–objetivo, su pertenencia al plan inicial, ordinal original por objetivo, asociación vigente y ordinal revisado en orden de solicitud. Se conserva cada rectificación. |
| `lecturas`, `intervenciones` | Lecturas automáticas, pendientes y manuales con sus ID, índice de candidato en la traza, objetivo asignado y selección vigente. Las intervenciones guardan los valores antes y después. |
| `referencias`, `revisiones_deteccion` | Historial independiente de comprobaciones de códigos y dictámenes sobre las cajas de YOLO. La referencia anterior se recupera en orden de revisión. La última revisión de cada caja determina su dictamen vigente. |
| `observaciones` | Nivel, texto, categorías e instante de registro. |

Registros reserva los objetivos en una transacción antes de adquirir la imagen. Una solicitud ordinaria que incluya un objetivo con el límite alcanzado se rechaza completa. Una foto original archivada consume una plaza para cada objetivo previsto, aunque haya cero detecciones o falle el OCR. Una adquisición sin foto conserva su error y un ordinal nulo. Los recortes, giros, pasadas OCR y consultas de vídeo comparten la captura. Se admite una captura sin objetivos previstos, por ejemplo para revisar falsas detecciones. Una rectificación posterior puede documentar evaluaciones por encima del límite histórico y se tiene en cuenta al admitir futuras capturas.

Las tres entradas de adquisición aceptan `disparo` y `operador`. Los modos `manual` y `automático` respetan el límite. `adicional manual` exige operador y permite superarlo. El origen de la captura guarda la modalidad, el operador disponible y los límites superados por objetivo.

La traza contiene la configuración efectiva, las versiones y huellas disponibles, cajas, clases y confianzas YOLO, regiones y orientaciones OCR, texto original, reconstrucciones, alternativas, incidencias y tiempos por etapa. La resolución y los canales en `procesamiento` corresponden a los píxeles decodificados que recibió el motor. Los parámetros de cámara y el canal efectivo están en `traza.configuracion`. Los tiempos internos pueden estar anidados. El original se resuelve con `lab.coordinador.ruta_evidencia(foto)` y `lab.coordinador.leer_recorte(id, indice)` recupera los píxeles mediante el original y sus límites. [Contrato de la traza](../Coordinador/README.md)

## Criterios de evaluación

1. **Código correcto entre candidatos.** Compara el identificador reconstruido de cada candidato original asignado al objetivo con su referencia comprobada. Conserva por separado las alternativas textuales de Identificadores. Para dos objetivos con la misma clase, la mera presencia de un código en la foto resulta insuficiente para atribuir un acierto.
2. **Sugerencia automática correcta.** Compara la referencia con el código y clase originales de las lecturas de la lista `sugeridos` del intento. Esa lista se fija al cerrar el procesamiento con la regla compartida de agrupación y sugerencia de Registros, aplicada a las lecturas de la captura. El archivo conserva los candidatos de la traza incluso si falló el alta de una lectura.
3. **Resultado final corregido.** Usa el código y la clase vigentes de la lectura incluida, su objetivo y la secuencia de intervenciones. Esto permite distinguir una confirmación, una corrección y un ingreso enteramente manual. La verificación de referencia se contabiliza aparte.

Para medir cobertura, parte de todos los camiones y objetivos de la jornada. Para reconocimiento por número de intento, usa los pares captura–objetivo y su ordinal revisado. `ResultadoIntento.numero` es el ordinal del contexto simple del coordinador. Una foto con tres objetivos aporta tres oportunidades y una sola duración de procesamiento. Publica por separado las adquisiciones fallidas, objetivos sin captura, objetivos ilegibles, asociaciones pendientes y referencias pendientes. El denominador de exactitud requiere referencia comprobable. El de cobertura incluye todo el inventario. El cierre administrativo de un camión y la resolución de todos sus objetivos son hechos independientes.

Para falsos positivos de YOLO, utiliza los dictámenes explícitos por caja. Una caja pendiente de revisión sigue pendiente y descartar un código OCR solo documenta esa decisión sobre el identificador. Para comparar jornadas, conserva las condiciones, la configuración, versiones, modelos, hardware, tamaño de muestra y cobertura de verificación de cada una.

## Etapas posteriores

El motor estadístico se consulta desde Python. La documentación incluye filtros, definiciones, ejemplos de consulta y casos de validación manual. [Motor estadístico de Laboratorio](estadisticas.md)

Quedan la validación funcional y en terreno, el panel interactivo y los informes PDF y Excel.

## Manejo de Jornadas, Evaluación e Historial

Jornadas conserva los anchos de columna y la distribución lateral. En Evaluación se pueden arrastrar los separadores entre fuente e inspección y entre imagen y mandos. Ambas posiciones se recuperan al volver a abrir Laboratorio.

En Historial, pulse un encabezado para alternar el orden dentro del árbol. El número de camión se ordena numéricamente. Origen se puede mostrar desde el menú del encabezado. En la traza JSON, Ctrl+F enfoca la búsqueda y Anterior o Siguiente centra la coincidencia activa.

En las fotografías locales de Principal y Laboratorio, la rueda amplía alrededor del puntero y el arrastre desplaza la imagen ampliada. Con el foco en la fotografía, Q y E giran un cuarto de vuelta. Restablecer vista recupera el encuadre inicial. Los mismos controles están disponibles al consultar evidencias y recortes. Las cajas de detección guardadas en la traza siguen la posición y el giro de la fotografía.
