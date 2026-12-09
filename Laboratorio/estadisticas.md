# Motor estadístico de Laboratorio

La etapa 09.3 lee el almacén técnico SQLite de esquema 9 en `Datos/Laboratorio` o en la carpeta técnica indicada. Puede usarse desde un trabajador del futuro panel o desde un proceso de informes sin inicializar Qt, cámara ni modelos.

## Consulta, actualización y detalle

```python
from Laboratorio import FiltrosEstadisticos, MotorEstadistico

with MotorEstadistico() as motor:
    resultado = motor.consultar()
    actividad = resultado.metricas["operacion.solicitudes"]
    solicitudes = resultado.detalle(actividad.id)
    curva = resultado.datos_serie("reconocimiento.precinto.acumulado")
    jornadas = resultado.detalle("operacion.jornadas")
    if jornadas:
        seleccion = FiltrosEstadisticos(jornadas=(jornadas[0]["id"],), tipos=("Precinto",))
        precintos = motor.consultar(seleccion)
        pendientes = precintos.detalle("reconocimiento.precinto.exacto", excluidos=True)
```

Construir, consultar y cerrar el motor en el mismo hilo. Una segunda llamada a `consultar` toma los datos confirmados disponibles al comenzar la lectura. La conexión usa `mode=ro` y reutiliza la proyección de `EvaluacionCampo`. Comprueba `PRAGMA data_version` en la misma conexión antes y después de reunir las jornadas. Una escritura concurrente invalida esa lectura. Hay hasta tres intentos para obtener una generación coherente. Ante contención SQLite o cambios continuos, la llamada puede devolver `sqlite3.OperationalError`. El consumidor puede conservar su último resultado visible y pedir otra actualización.

Los cursores se liberan por sentencia. La agregación, las curvas y la preparación del resultado se ejecutan en memoria, sin transacción de lectura abierta. El modo de diario configurado por Registros sigue gobernando los bloqueos breves de SQLite durante cada SELECT. La selección por jornada o inspección acota primero las jornadas en SQL. Por conexión se reutilizan hasta 16 proyecciones y cuatro consultas recientes. Una escritura confirmada invalida las cachés, incluso si modifica una jornada cerrada. El esquema carece de un contador de revisión por jornada. La copia entregada al consumidor puede modificarse sin afectar otra consulta.

### Filtros

Una colección vacía admite todos los valores de su dimensión. Los valores de una colección se combinan por unión y las dimensiones por intersección.

| Campo | Identidad y alcance |
| --- | --- |
| `jornadas`, `inspecciones` | UUID de jornada e ID entero de sesión técnica. El nombre visible y el número de camión dentro de la jornada sirven para presentación. |
| `desde`, `hasta` | Instantes con zona horaria. Inicio inclusivo y fin exclusivo. La adquisición usa `inicio` de la solicitud, incluso para fotos antiguas. Una lectura vinculada sigue a su captura. Una lectura suelta usa su propio instante. Los eventos y las acotaciones tienen además su fecha propia. |
| `tipos` | Valores de `Clase`, por ejemplo `Precinto`, `Contenedor` y `Patente`. Cuando se conoce el objetivo, prevalece su tipo físico. Para material sin asignación se usa la clase de la lectura, candidato o caja. El tipo previsto sirve para una solicitud sin resultados. |
| `estados_inspeccion` | `abierta`, `cerrada`, `independiente`. Para la captura se usa la sesión original. Para la selección operativa se usa la sesión vigente de la lectura. |
| `fuentes` | `fotografía`, `vídeo`, `cámara` o `desconocido`, según la entrada archivada. |
| `condiciones`, `configuraciones`, `versiones`, `hardware` | IDs de `resultado.dimensiones[campo]`. El catálogo relaciona cada ID con los valores registrados. La clave SHA-256 se calcula sobre JSON ordenado, independiente del orden de las propiedades. `desconocido` identifica la falta de datos. Se pueden seleccionar varias combinaciones. |
| `verificacion` | `verificado`, `no verificado`, `ilegible` o `sin asociación`. Se aplica la última referencia independiente del objetivo, también cuando se registró después del cierre. |

Una inspección entra por actividad seleccionada o por su inicio y condiciones cuando los filtros permiten inventario sin captura. Para objetivos sin foto se usa la inspección como contexto disponible. Exigir fuente, configuración efectiva, versión de modelos o hardware de la captura requiere un vínculo con una solicitud. Una anotación de jornada conserva su alcance general. La vista por camión u objetivo muestra las anotaciones vinculadas al ámbito elegido. El resultado representa el estado vigente de la cohorte y su evidencia asociada. El intervalo de adquisición no reconstruye una versión histórica de las decisiones.

Las condiciones del intento corresponden al instante de admisión. La configuración agrupa los ajustes efectivos de reconocimiento, seguimiento, cámara y canal. La versión de modelos agrupa las huellas archivadas. El detalle del intento también conserva las versiones de paquetes y los dispositivos efectivos que consten. Para Laboratorio, el hardware disponible procede del inventario de la jornada. Para Principal, procede del período de registro correspondiente. Un período interrumpido con fin incierto deja el hardware indeterminado.

### Contrato para panel e informes

`ResultadoEstadistico` contiene `metricas`, `series`, `registros`, `dimensiones` y los filtros efectivos. Una `Metrica` tiene ID, nombre, descripción, valor, unidad, numerador, denominador, tamaño de muestra, cantidad y motivos de exclusión, disponibilidad y referencias. La disponibilidad es `disponible`, `parcial` o `no disponible`. El cero representa un conteo conocido o un porcentaje con denominador positivo. Una división sin denominador, una medición ausente o un dictamen indeterminado devuelve `None`.

`detalle(id)` resuelve los registros contribuyentes. `detalle(id, excluidos=True)` devuelve los excluidos. Los IDs del detalle permiten abrir una jornada, inspección, intento, objetivo o lectura en el historial existente. Las claves compuestas de cajas y candidatos añaden su índice original. Varias muestras pueden compartir un registro de origen. Las exclusiones cuentan unidades del cálculo y las referencias se entregan sin duplicar.

`datos_serie(id)` devuelve pares de punto y métrica. Cada punto lleva categoría estable, etiqueta y coordenada X cuando corresponde. La serie declara forma, unidad y eje X. Se entregan tarjetas de indicadores, barras, curvas, distribuciones, histogramas, dispersión, tablas y comparaciones entre jornadas. Una serie sin observaciones puede estar vacía. Los conteos de incidencias y sustituciones tienen categorías abiertas. El catálogo `series` permite descubrir las que existen.

## Definiciones operativas

| Indicador o familia | Unidad, fórmula y límites |
| --- | --- |
| `operacion.jornadas`, `camiones`, `abiertas`, `cerradas` | IDs distintos de jornada o sesión. Una sesión representa una visita. El campo `fin` indica cierre administrativo, incluso con lecturas pendientes. |
| `operacion.vehiculos_unicos` | Nulo. El modelo carece de una identidad comprobada que vincule visitas repetidas al mismo vehículo. |
| `operacion.objetivos`, `reconocimiento.T.cobertura_verificacion` | Inventario físico total y porcentaje del inventario de la clase T con referencia verificada, incluida la ausencia expresamente comprobada de código. |
| `operacion.solicitudes`, `sin_foto`, `en_curso` | UUID de solicitud. La adquisición terminada sin original y la solicitud todavía abierta tienen indicadores propios. |
| `operacion.capturas`, `asociadas`, `independientes` | Originales dentro de la jornada y sesión original. Para fotos se agrupa por archivo archivado por contenido. Para vídeo se usa origen y fotograma, o posición y original si falta el índice. Para cámara se usa la adquisición. Reprocesar una fotografía puede generar varios tiempos y una sola captura física. |
| `operacion.intentos`, `sin_asociacion` | El primero cuenta pares distintos de captura física y objetivo con asociación de evaluación vigente. Una foto con dos objetivos aporta dos pares. El segundo cuenta las solicitudes con foto que carecen de objetivo evaluado. Las series provisionales permanecen localizables por intento. |
| `operacion.incluidas`, `descartadas`, `pendientes` | Filas de lectura. La inclusión usa la regla compartida de Registros. Se descuenta la baja obsoleta y el descarte de los pendientes vigentes. |
| `operacion.identificadores_incluidos`, `identificadores_descartados`, `identificadores_pendientes` | Grupos por visita, tipo y código canónico. Basta una inclusión vigente. El grupo descartado requiere que todas sus lecturas actuales estén descartadas. Los pendientes sin código se agrupan mediante la proyección operativa de Registros por objetivo o serie disponible. |
| `operacion.capturas_por_inspeccion`, `operacion.distribucion.N` | Capturas asociadas / visitas seleccionadas, incluidas las visitas con cero capturas. La distribución cuenta visitas con exactamente N pares distintos de tipo y código incluidos. |
| `operacion.duracion.*`, `productividad` | Duración completa de cada visita seleccionada con fin conocido, en segundos. La productividad divide las visitas con duración positiva por la suma de esas duraciones en horas. Mide horas de inspección. Una visita abierta, un intervalo invertido o una duración nula carecen de exposición para esa tasa. |
| `contraste.inspecciones_inventario` | Fracción porcentual de visitas cuyo inventario seleccionado tiene todos sus resultados finales comprobados y correctos. Un error comprobado determina fallo. Un inventario vacío o con pendientes y sin fallo comprobado queda excluido. Tampoco existe certificación de que se haya inventariado todo lo visible en el vehículo. |

## Exactitud, curvas y detector

Se publican familias separadas para precinto, contenedor y patente. La referencia vigente procede del último registro de `verificaciones`. La ausencia verificada de código, la ilegibilidad y la verificación pendiente se muestran por separado. Las comparaciones usan `Registros.seleccion.codigo_comparable`, la normalización compartida de patentes y la compactación ISO. En precintos se pliegan mayúsculas y espacios y se conservan los guiones del identificador. Todos los códigos se comparan como texto, incluidos los ceros iniciales.

| Familia | Regla y denominador |
| --- | --- |
| `reconocimiento.T.exacto` | Objetivos con al menos un candidato original de clase correcta y código de referencia / objetivos con dictamen automático determinable. Requiere un par de evaluación vigente. La lectura asignada enlaza con el índice de candidato. También se acepta una asignación inequívoca de todas sus regiones a una caja revisada y confirmada. Una desasociación expresa prevalece sobre la caja. Un fallo solo entra al denominador cuando una revisión positiva del par, un candidato asignado o una caja confirmada acredita la presencia del objetivo. El plan inicial por sí solo aporta exposición operativa. |
| `reconocimiento.T.sugerido` | Misma regla restringida a IDs de lectura de la lista de sugerencias archivada. Una lista vacía es un resultado conocido. Una lista nula carece de dictamen. Las alternativas textuales del candidato están disponibles en su detalle. |
| `reconocimiento.T.final` | Objetivos cuyo conjunto de pares tipo–código incluidos y asignados coincide exactamente con el conjunto esperado / objetivos con resultado final determinable. Una selección manual puede producir un acierto con referencia independiente. Falta de selección, referencia o asociación suficiente produce exclusión. |
| `sin_captura`, `sin_verificar`, `ilegibles`, `sin_codigo`, `indeterminados`, `no_reconocidos` | Cobertura del inventario y sus motivos. «Sin captura» significa sin foto asociada al objetivo en la cohorte. «No reconocido» exige por lo menos una evaluación verificable y ningún acierto ni oportunidad indeterminada. |
| `acumulado.K`, `expuestos.K`, `expuestos_inventario.K`, `primero.K` | Se ordenan los originales de cada objetivo por el orden revisado de Registros antes de filtrar. Los reprocesamientos comparten ordinal. Para el acumulado, numerador = objetivos con acierto observado hasta K. Denominador = misma cohorte en todos los puntos. Entran objetivos con referencia y captura cuyo primer acierto en la selección se puede situar, o cuyo fallo es comprobable en todos sus intentos seleccionados. Un desconocido anterior al primer acierto excluye al objetivo de la curva. Se publica la exposición en cada ordinal para la cohorte verificable y para todo el inventario seleccionado, y la distribución de primeros aciertos observados. |
| `candidatos.T.incompletos/incorrectos` | Frecuencia del diagnóstico original del clasificador. `contraste.T.fragmento/incorrecto` compara cada candidato atribuible con terreno. Fragmento requiere misma clase y subcadena propia no vacía de un código comprobado. Incorrecto recoge los demás desacuerdos. |
| `yolo.T.falsos_positivos` | Cajas con último dictamen explícito de falso positivo. Muestra = cajas confirmadas o falsas. Las cajas pendientes o sin resolver quedan excluidas. |
| `yolo.T.falsos_negativos` | Pares solicitud–objetivo comprobables para el detector. Una caja confirmada acredita detección. Para acreditar omisión hacen falta revisión humana positiva de la presencia en esa foto, ejecución YOLO documentada y dictamen definitivo de todas las cajas sin ninguna atribuida a ese objetivo. El descarte OCR y la ausencia de un código correcto carecen de ese valor probatorio. |
| `ocr.T.sustituciones`, `ocr.confusiones.T` | Sustituciones observadas, por carácter real y carácter leído. Exigen referencia única y una región OCR completa del candidato asignado, alineable por posición tras normalizar. La muestra cuenta posiciones alfanuméricas comparables. Se deduplica la misma región y pasada por objetivo y solicitud. Se excluyen regiones fragmentadas, referencias múltiples y alineaciones de longitud diferente. |
| `contexto.*`, `comparacion.*` | Acierto entre candidatos por par físico en cada condición, fuente, configuración, versión o hardware. Si un original se procesa en dos configuraciones, puede figurar en ambas. Las comparaciones por jornada entregan volumen de solicitudes y exactitud por objetivo y clase con sus respectivos denominadores. |

Un código exacto sin asignación mantiene indeterminado el posible acierto. Si la lista de sugerencias menciona una lectura cuyo candidato original falta, el resultado de sugerencia queda indeterminado salvo que exista otro acierto comprobable. Una traza abierta o interrumpida queda fuera de la exactitud automática. La posibilidad de un acierto se evalúa sobre candidatos originales, aunque luego hayan sido modificados o descartados. El detalle conserva todos los ordinales seleccionados y `primero` indica el primer acierto observado en la selección. `primer_ordinal_comprobado` requiere que el filtro haya conservado todas las solicitudes hasta ese ordinal, incluidos los reprocesamientos.

## Intervenciones

`intervencion.eventos` cuenta IDs de eventos y `intervencion.objetivos` cuenta IDs físicos distintos documentados en sus extremos. Los eventos sin vínculo siguen en el historial. Para cada categoría hay medidas `.eventos` y `.objetivos`. Una reasociación entre dos objetivos cuenta una vez como evento y puede afectar a dos objetivos. Cada registro conserva acción, fecha, operador, antes, después, motivo y vínculo de origen.

Las selecciones de sugerencia u otro candidato se contrastan con el candidato original, la lista archivada, el objetivo documentado en la intervención y su referencia independiente. Se publican las correctas, las incorrectas comprobadas y las indeterminadas. Una edición con diferencia canónica cuenta como caracteres. Si solo varía la presentación se contabiliza en formato, incluido el marcador que Registros conserva cuando el código persistido coincide. Una edición simultánea de clase y caracteres puede aparecer en ambas categorías de historial y sigue siendo un solo evento. Manual, inclusión revisada, descarte, asociación, reasociación y otras acciones conservan categorías propias. Las verificaciones de terreno están fuera del historial operativo.

`intervencion.sin_resolver` cuenta objetivos sin lectura incluida y asociada. La serie `intervencion.final` asigna exactamente un destino por objetivo. Sin inclusiones distingue descarte completo y pendiente. Para una lectura incluida conserva, en orden de prioridad, el ingreso manual, la corrección de caracteres, la clasificación y el formato. Cuando no hay edición toma la última decisión de selección o la procedencia manual registrada. También identifica una inclusión sin historia atribuible. Si las lecturas incluidas de un mismo objetivo tienen destinos diferentes, su categoría es mixta. Esta distribución describe el origen del resultado vigente y puede consultarse junto al historial completo de las lecturas.

## Rendimiento y observaciones

Para cada medición se publican media, mediana, mínimo, máximo, P90 y P95. Los percentiles interpolan linealmente entre los valores ordenados en la posición `(n - 1) × p`. Un dato único produce los mismos seis estadísticos. Los nulos se excluyen y un cero registrado se conserva. Una solicitud multiobjetivo aporta una sola muestra a cada reloj. Las confianzas tienen una muestra por candidato o caja seleccionados.

| ID bajo `tecnica.total` | Valor archivado |
| --- | --- |
| `adquisicion`, `captura_camara` | Relojes de adquisición y archivo, y de obtención de la foto de cámara. |
| `yolo`, `ocr`, `preparacion`, `procesamiento` | Segundos de detección, OCR, preparación con Captura y total de procesamiento de la foto en la traza interna. |
| `reconocimiento`, `identificacion`, `registro`, `total` | Relojes del coordinador para reconocimiento, clasificación de identificadores, registro y tiempo desde el inicio hasta preparar el último guardado. Hay etapas anidadas. El total procede de su propio reloj. |
| `fps`, `ancho`, `alto`, `canales` | FPS registrados del vídeo o flujo y dimensiones de la imagen procesada, con respaldo de las dimensiones de captura si existen. Los FPS de entrada describen la fuente. |
| `confianza_ocr`, `confianza_yolo` | Fracciones registradas por candidato y caja, respectivamente. |

Las mismas familias existen por dimensión y valor observado. Las tablas por grupo enlazan con la media y los demás estadísticos comparten su prefijo. El histograma usa segundos de tiempo total en intervalos cerrados por la izquierda con cortes en 1, 5, 10, 30 y 60. La dispersión relaciona número de cajas seleccionadas y total de la solicitud. El inventario de hardware y el dispositivo efectivo son datos descriptivos. El almacén carece de series de utilización de CPU/GPU, RAM/VRAM y tiempo en cola.

`observaciones.total` conserva incluso una acotación libre sin categorías. La serie `observaciones` cuenta cada categoría de cada anotación una vez. La serie `incidencias` cuenta ocurrencias de etapa, con su motivo original, recorte e intento. Una anotación puede pertenecer a varias categorías. Las agrupaciones describen coincidencias registradas y carecen de una variable que certifique la causa.

## Validación manual en las jornadas existentes

Desde la raíz del repositorio, abre la consola de Python con el intérprete del proyecto y pega esta consulta de solo lectura.

```python
from Laboratorio import FiltrosEstadisticos, MotorEstadistico

with MotorEstadistico() as motor:
    todo = motor.consultar()
    for clave in ("operacion.jornadas", "operacion.cerradas", "operacion.solicitudes",
                  "operacion.capturas", "operacion.independientes", "intervencion.eventos",
                  "tecnica.total.total.media", "reconocimiento.precinto.exacto",
                  "intervencion.seleccion_indeterminada.eventos"):
        m = todo.metricas[clave]
        print(m.nombre, m.valor, m.muestra, m.disponibilidad, m.motivos_exclusion)
    jornadas = todo.detalle("operacion.jornadas")
    if jornadas:
        una = motor.consultar(FiltrosEstadisticos(jornadas=(jornadas[0]["id"],)))
        print([(r["inspeccion"], r["id"]) for r in una.detalle("operacion.solicitudes")])
        print(una.dimensiones.get("fuentes", {}))
```

Contrasta los IDs con **Historial** en la jornada seleccionada. Para comparar capturas y solicitudes, comprueba qué solicitudes de la misma inspección abren el mismo original. Cambia el filtro a otra jornada o agrega un ID de inspección para comprobar que los resultados y sus detalles siguen la selección. El corte documentado abajo permite comprobar actividad y datos ausentes. Los casos con referencias, revisiones de caja y reasociaciones requieren registros que ya tengan esa evidencia.

### Casos y resultados esperados

Los siguientes casos son criterios de aceptación. Se pueden contrastar con Historial, la traza y los IDs técnicos cuando existan casos reales adecuados o en una copia de validación ya preparada. Los ejemplos numéricos son de papel.

1. **Línea base local del 8 de diciembre de 2026.** En la consulta sin filtros, contrastar 2 jornadas, 3 inspecciones cerradas, 11 solicitudes de fotografía con original, 9 capturas distintas por visita, 0 capturas independientes y 13 intervenciones. La media de capturas por visita debe ser 3. La muestra de tiempo total debe ser 11. En este corte había 0 objetivos, verificaciones y revisiones de cajas. La exactitud y los falsos positivos comprobables deben resultar nulos. Las 8 selecciones de sugerencia quedan indeterminadas. Recontar en Historial si el almacén ha cambiado.
2. **Captura compartida y reprocesamiento.** Con dos precintos verificados A y B en una misma foto, un reprocesamiento del mismo original y una segunda foto solo de B, esperar tres solicitudes, dos capturas y tres pares físicos. Con presencia confirmada de cada objetivo en sus fotos, si A acierta en la primera y B en la segunda, el acumulado debe ser 1/2 y 2/2. La exposición debe ser 2 y 1. Filtrar solo la segunda foto conserva el ordinal 2 de B y deja nulo su primer ordinal comprobado del historial.
3. **Ambigüedad y cobertura.** Con dos precintos en la misma foto y un candidato exacto sin atribución que podría corresponder a ambos, comprobar la exclusión de ambos posibles aciertos. Revisar aparte un objetivo ilegible, uno con ausencia comprobada y uno verificado sin foto. Cada uno debe aparecer en su conteo de cobertura pertinente.
4. **Decisiones.** Contrastar un cambio de `JC7046` a `JC-70-46`, un cambio de `0012` a `0013` y una reasociación A–B. Esperar un evento de formato, uno de caracteres y un evento de reasociación con dos objetivos afectados. Una verificación posterior solo puede cambiar los dictámenes de exactitud. La suma de destinos finales debe coincidir con el inventario filtrado.
5. **Detector y OCR.** Una caja descartada como lectura sigue sin dictamen YOLO. Con revisión explícita de falso positivo debe aportar uno. Una foto con presencia revisada, detección ejecutada y cero cajas debe aportar un falso negativo. Una región asignada `00B1` frente a la referencia única `0081` aporta una sustitución de `8` leído como `B`, con los ceros conservados.
6. **Relojes y datos ausentes.** Para tiempos totales de 1 y 3 s y un tercero ausente, esperar media y mediana 2 s, mínimo 1, máximo 3, P90 2,8, P95 2,9, muestra 2 y una exclusión. Un tiempo OCR contenido en el total conserva su propia serie.
7. **Filtros y detalle.** Seleccionar dos jornadas y luego una visita por ID. Alternar `independiente`, clase, referencia, fuente y un ID de entorno del catálogo. Comprobar que una lectura de otro tipo en la misma foto no añade una segunda duración. Verificar los dos límites del intervalo, una nota sin categorías y los IDs de cada punto mediante `detalle`.
8. **Jornada activa.** Desde un lector separado, consultar dos veces y actualizar después de una entrega real confirmada por Principal. Comprobar que se ve la entrega completa y que las decisiones anteriores se actualizan si corresponde. Un cierre administrativo con pendientes debe conservar tanto el cierre como los pendientes.
