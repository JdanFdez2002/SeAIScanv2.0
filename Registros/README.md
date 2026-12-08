# Registros · etapa 06.1

Registros guarda lecturas de inspección y sus fotografías en un almacén local. La interfaz PySide6 y los consumidores Python utilizan el mismo `MotorRegistros`. El motor solo requiere la biblioteca estándar y los contratos del proyecto.

Desde la raíz del repositorio, con el proyecto instalado en la única `.venv` del equipo, ejecuta

```powershell
.\.venv\Scripts\python.exe ./Registros/registros.py
```

Si una instalación editable anterior todavía desconoce el paquete Registros, actualiza el paquete local en ese entorno con `.\.venv\Scripts\python.exe -m pip install --no-index --no-deps --no-build-isolation -e .`. Este comando utiliza el backend de empaquetado ya instalado.

## Operación con fotografías locales

- **Ingresar lectura** permite agregar un identificador omitido por la detección. Para archivar un intento fallido, marca **Guardar para completar el código después** e indica la foto original, el tipo y el motivo. Se guardan la fecha y, si existe, el fragmento original del OCR.
- Activa **Solo códigos pendientes** para localizar intentos por resolver. Selecciona la fila y usa **Completar o corregir**. Un doble clic abre las imágenes, la procedencia y el historial. La confianza y la validación corresponden al resultado de origen. Completar una lectura conserva su vínculo con la inspección, incluso si ya está cerrada.
- **Importar JSON** acepta la exportación versión 1 de Identificadores, incluidas sus revisiones manuales, regiones, sugerencias y coordenadas. Resuelve las rutas relativas desde la carpeta del informe. Si una foto ya no está allí, conserva la lectura, el nombre de la fuente y los límites disponibles. El visor señala su ausencia. **Adjuntar imagen** permite añadir evidencia a una lectura existente.
- El JSON de Identificadores carece de fecha de captura. La importación usa el instante de ingreso y lo identifica como tal. La API acepta una fecha conocida. Las sugerencias temporales muestran el origen de la fecha para que el operador valore la relación, especialmente al importar un lote.
- En **Sesiones** se inicia, edita, finaliza o reabre una inspección. La casilla superior controla la asignación de las próximas altas a la sesión activa. Se puede desmarcar para ingresar lecturas independientes. El cierre detiene las asignaciones automáticas y conserva los vínculos existentes.
- En **Lecturas**, selecciona varias filas con Ctrl o Mayús y abre **Asociaciones** para crear una agrupación, reasignar o desvincular. Cada lectura admite una sesión y una agrupación opcionales e independientes. Una inspección admite cualquier combinación y número de lecturas. Para evaluar sugerencias, selecciona una lectura de referencia y el intervalo temporal. El operador elige las filas y confirma su destino.
- La búsqueda incluye el código vigente, el texto original y el normalizado. Los filtros se combinan y los contadores se calculan sobre las filas visibles. Una lectura está vinculada si tiene sesión, agrupación o ambas. El resto está pendiente de asociación. Los estados vigente, obsoleta y descartada conservan la lectura y sus evidencias.
- **Archivo** permite exportar la consulta visible, respaldar el almacén completo o seleccionar otra carpeta. Al cambiar de carpeta se abre el almacén de ese directorio y las próximas instancias usarán esa ubicación. Para trasladar datos existentes se puede restaurar un respaldo en la nueva carpeta.

## API pública

`exportar_operacion(ruta, inspecciones, incluir_pendientes=True)` escribe un JSON UTF-8 de versión 1 a partir del mismo resumen que usa Principal. Cada inspección contiene `identificadores` con pares tipo y código. Cuando se incluyen pendientes, aparecen en una lista propia con `codigo: null`. El archivo técnico completo se obtiene con `respaldar(ruta)` en formato ZIP.

Importa `MotorRegistros` y `FiltrosRegistros` desde `Registros`. Un consumidor puede pasar directamente los candidatos que ya obtuvo de Identificadores. El siguiente fragmento recibe un iterable de `Compartido.identificadores.Candidato` y la fecha conocida de la fotografía.

```python
from Registros import FiltrosRegistros, MotorRegistros

def registrar_foto(candidatos, carpeta_fotos, fecha_foto):
    registros = MotorRegistros()
    ids = registros.guardar_resultados(candidatos, carpeta_fuentes=carpeta_fotos,
                                       fecha=fecha_foto, asociar_activa=True)
    pendientes = registros.listar(FiltrosRegistros(vinculada=False))
    return ids, pendientes
```

| Operación | Resultado o efecto |
| --- | --- |
| `MotorRegistros(carpeta=None)` | Abre o crea el almacén. Por defecto lee la configuración compartida. Pasar una ruta explícita solo afecta a esa instancia. La propiedad `carpeta` devuelve el directorio resuelto. |
| `guardar_resultados(candidatos, *, carpeta_fuentes=None, fecha=None, asociar_activa=True)` | Guarda el lote completo y devuelve los ID enteros en el orden de entrada. Cada llamada registra una nueva observación. La base para las rutas relativas es el directorio de trabajo si se omite `carpeta_fuentes`. |
| `importar_json(ruta, *, carpeta_fuentes=None, fecha=None, asociar_activa=True)` | Guarda el informe completo en una transacción. Reimportar un archivo de contenido idéntico devuelve los ID previos y respeta las correcciones y asociaciones posteriores. La carpeta de fuentes predeterminada es la del JSON. |
| `guardar_manual(original, tipo, *, normalizado=None, validacion=Validacion.REVISION, confianza=None, fecha=None, foto=None, recorte=None, asociar_activa=True, sesion_id=None)` | Devuelve el ID. Admite los valores de `Clase` y `Validacion` de Identificadores. La confianza es opcional y está entre 0 y 1. El normalizado predeterminado es el original en mayúsculas y sin espacios de borde. |
| `guardar_pendiente(tipo, motivo, *, foto, fecha=None, recorte=None, texto_original="", confianza=None, asociar_activa=True, sesion_id=None)` | Devuelve el ID de un intento automático sin código. Archiva la foto original obligatoria y conserva el motivo, el tipo previsto y el fragmento de OCR opcional. Si se omite la fecha, usa el instante de ingreso. |
| `completar_pendiente(id_, codigo, *, tipo=None, motivo="")` | Guarda el primer código manual sobre el mismo registro. Por defecto conserva la clase prevista. Admite sesiones cerradas y registra la intervención en el historial. Si la lectura ya fue completada, produce `ValueError`. |
| `listar(filtros=FiltrosRegistros(), *, codigo_pendiente=None)`, `detalle(id_)` | Devuelven una lista de diccionarios o un diccionario, respectivamente. Con `codigo_pendiente=True`, la lista muestra solo intentos pendientes de código. El detalle añade candidato, evidencias e historial. `ruta_evidencia(relativa)` resuelve la ruta de una evidencia disponible en este almacén. |
| `corregir(id_, codigo, tipo, motivo="", *, incluir_en_camion=False)`, `cambiar_estado(ids, estado, motivo="")`, `adjuntar(id_, rol, ruta)` | Registran el cambio en el historial. La opción `incluir_en_camion` incluye un identificador operativo corregido en su sesión, dentro de la misma transacción. Los estados admitidos son `vigente`, `obsoleta` y `descartada`. El rol de una imagen es `original` o `recorte`. |
| `iniciar_sesion(nombre)`, `editar_sesion(id_, nombre)`, `finalizar_sesion(id_)`, `reabrir_sesion(id_)` | El inicio devuelve el ID. Una sola sesión puede estar activa por almacén. El historial de cada sesión conserva los cierres y reaperturas. |
| `crear_grupo(nombre, ids)`, `vincular(ids, entidad, destino)` | La creación devuelve el ID y asigna la selección en una transacción. La entidad es `"sesion"` o `"grupo"`. Pasar otro ID reasigna el vínculo y pasar `None` lo quita. |
| `colecciones(entidad)`, `historial_coleccion(entidad, id_)` | Devuelven listas de diccionarios. Cada colección incluye un contador de lecturas. Los movimientos entre colecciones quedan en el historial individual de cada lectura. |
| `lecturas_eliminables(ids)`, `eliminar_lecturas(ids)` | La consulta devuelve los IDs existentes que se pueden ofrecer para confirmación. La eliminación revalida la selección dentro de la transacción, omite las lecturas protegidas y devuelve `(total_lecturas, rutas_no_retiradas)`. Mantiene los intentos de captura. |
| `eliminar_inspecciones(ids)` | Elimina inspecciones y sus lecturas por lote y devuelve `(total_inspecciones, total_lecturas, rutas_no_retiradas)`. Rechaza el lote si algún intento asociado está en curso. |
| `evidencias_inspeccion(sesion)`, `evidencia_intento(intento_id, sesion)` | Enumeran los intentos y las lecturas sin intento de una inspección. Al abrir un intento, entregan la foto, la traza técnica y las lecturas vinculadas a la inspección consultada. |
| `sugerir(id_, minutos=5)` | Consulta lecturas vigentes sin agrupación dentro de la ventana simétrica alrededor de la lectura indicada. Devuelve candidatos a asociación para revisión. |
| `exportar(ruta, filtros=FiltrosRegistros(), *, codigo_pendiente=None)` | Devuelve la cantidad de filas. Admite el mismo filtro de código pendiente que `listar`. El CSV incluye un campo JSON de evidencias. El JSON contiene el detalle y el historial de cada lectura. |
| `respaldar(ruta)` | Escribe el archivo ZIP y devuelve su ruta. Incluye la base completa y las imágenes referenciadas por esa instantánea. |

`FiltrosRegistros` admite `codigo`, `desde`, `hasta`, `tipo`, `confianza_min`, `confianza_max`, `validacion`, `vinculada`, `estado`, `sesion_id` y `grupo_id`. Las fechas son objetos `date` y sus extremos son inclusivos en la zona local del equipo. Una confianza desconocida aparece en las consultas sin umbrales de confianza. Las fechas de alta aceptan `datetime` con zona horaria o una hora local sin zona.

En `guardar_manual` y `guardar_pendiente`, un `sesion_id` explícito prevalece sobre la asignación automática y admite una sesión cerrada. En su ausencia, `asociar_activa=True` usa la sesión activa si existe.

```python
id_ = registros.guardar_pendiente("Precinto", "El OCR no obtuvo un código",
                                  foto=ruta_foto, fecha=fecha_foto)
# En la revisión posterior, incluso después de finalizar la sesión.
registros.completar_pendiente(id_, codigo_confirmado)
```

Cada fila expone `origen` (automática o manual), `modo` (automática, manual o corregida), `codigo_pendiente` (0 o 1) y `motivo_fallo` (texto o nulo). El primer código manual de un intento fallido deja el modo en manual. Una corrección posterior cambia el modo a corregida. El motivo de modificación es opcional. El historial de correcciones de patente conserva el código ingresado y distingue los cambios de formato de los de caracteres mediante `tipo_cambio`. Confirmar un código y tipo idénticos registra la intervención en el historial. `corregir` también admite una lectura pendiente y registra su primer código como ingreso manual.

Los datos inválidos y las operaciones incompatibles con la sesión activa producen `ValueError`. Los errores de archivos o de SQLite se propagan al consumidor. Las operaciones por lote revierten el conjunto ante un fallo.

## Esquema y portabilidad

La carpeta inicial es `Datos/Registros/`. `Configuracion.registros.cargar()` y `guardar(carpeta)` leen y escriben la preferencia en `Configuracion/local.registros.json`. Una carpeta dentro del proyecto queda configurada mediante una ruta relativa a la raíz.

| Tabla de `registros.sqlite3` | Contenido |
| --- | --- |
| `lecturas` | ID, instante UTC, origen de fecha, texto original y normalizado, tipo original, código y tipo vigentes, confianza, validación, estado, candidato JSON, origen de la lectura, motivo de fallo y claves opcionales de sesión, agrupación e importación. El código vacío y un motivo de fallo identifican una lectura pendiente. |
| `sesiones`, `grupos` | ID, nombre y fecha de inicio o creación. Una sesión abierta tiene `fin` nulo. Un índice único parcial garantiza una sola sesión abierta incluso con varios consumidores. |
| `importaciones` | Huella SHA-256 del contenido del informe. Permite reconocer reintentos dentro del mismo almacén. |
| `archivos` | Clave SHA-256 del contenido y ruta única relativa al directorio de datos. Una foto compartida por varios candidatos ocupa un solo archivo. |
| `evidencias` | ID, lectura, rol, nombre de origen, clave de archivo opcional y límites de recorte opcionales. Una clave nula identifica una fuente ausente al importar. |
| `historial` | ID, instante, acción, motivo, entidad afectada y valores anterior y posterior en JSON. Incluye altas, correcciones, confirmaciones manuales, asociaciones, cambios de estado y eventos de sesión. |

La vista `resumen` reúne las lecturas, los nombres de sus colecciones, el modo y el indicador de código pendiente. Las conexiones activan las claves foráneas. Las escrituras adquieren el bloqueo de SQLite antes de consultar la sesión activa o modificar el lote. La apertura migra los esquemas 1 a 3 en una transacción. Las bases 1 y 2 se identifican como operativas. La versión 3 define el ámbito del almacén, los intentos, los vínculos de lectura y las verificaciones de objetivos.

El esquema 4 añade `seleccion_camion` para las decisiones explícitas. La migración conserva los datos anteriores. En el resumen, las altas manuales de identificadores y los pendientes completados manualmente se incluyen por defecto. Los candidatos OCR anteriores siguen disponibles para seleccionar. La tabla de historial registra las decisiones, correcciones y reasignaciones. `panel_camiones(sesion_id=None)` proyecta las observaciones de una o todas las inspecciones. `seleccionar_camion(ids, sesion, incluir, tipo=None)` comprueba la asociación dentro de la transacción. El ID y la sesión del intento original se conservan al mover una lectura. Los respaldos del esquema 4 requieren una versión de Registros compatible con este esquema.

El esquema 5 mantiene la numeración de sesiones y lecturas tras una eliminación y registra el ID de la inspección original en cada intento. Los intentos compartidos conservan su traza y los vínculos a las lecturas de otras inspecciones. Registros elimina las relaciones de SQLite en una sola transacción. Después del commit retira únicamente los archivos sin referencias, bajo el bloqueo de escritura. Si el sistema de archivos impide retirar una ruta, la API la devuelve al consumidor junto con el resultado de la eliminación.

El esquema 8 incorpora la cola de entrega de Principal al almacén operativo y la procedencia de sesiones, lecturas e intervenciones al almacén técnico. Cada recepción se confirma junto con su proyección en Laboratorio. El acuse elimina el envío operativo y libera las evidencias retenidas por ese envío. Si falla la escritura técnica, los envíos confirmados en la cola sobreviven al reinicio. Si falla la escritura del propio diario local mientras el cambio operativo puede confirmarse, Principal mantiene los envíos afectados en memoria y muestra el fallo para permitir reintentar desde la misma instancia. [Recuperación desde Principal](../Principal/README.md#registrar-una-jornada-técnica)

El esquema 9 identifica el período al que se aplica una solicitud de cierre. Laboratorio verifica la identidad del origen y publica el límite de admisión en la base operativa junto con la solicitud técnica, mediante una transacción SQLite con ambas bases adjuntas. Principal conserva la admisión de una captura hasta su última escritura. Las ediciones independientes comprueban el límite en su transacción operativa. La recepción del evento final y su retirada de la cola se confirman juntas. Cada jornada eliminada conserva su identificador en el almacén técnico para reconocer entregas tardías. Las fotos se retiran después del commit, tras comprobar las referencias supervivientes.

Al reabrir una jornada previamente autorizada, Registros reactiva la vinculación y crea el período en la misma transacción de la reapertura. El entorno heredado identifica su período de referencia. El nuevo período tiene su propio límite de admisión y utiliza la misma reserva exclusiva, la misma cola y las correspondencias existentes entre entidades operativas y técnicas. La incorporación de la inspección abierta utiliza una clave estable por jornada, período e inspección.

Desde la etapa 08.5, Registros usa el formato canónico de Identificadores para patentes en altas, correcciones, consultas y exportaciones. Las patentes guardadas antes de esta etapa se muestran en su forma canónica sin migrar sus lecturas originales. Las variantes equivalentes seleccionadas en una inspección producen una única entrada en el JSON operativo, que conserva la versión 1.

Desde la etapa 08.6, `listar` informa `protegida` cuando la lectura está vigente e incluida como identificador en una inspección, tanto por selección explícita como por una inclusión manual reconocida en el panel del camión. La protección se aplica a inspecciones abiertas y cerradas. La eliminación de una inspección completa conserva sus reglas específicas.

`MotorRegistros(carpeta, ambito="laboratorio")` abre un almacén técnico. El ámbito predeterminado es `"operacion"`. Una vez creado el almacén, Registros comprueba el ámbito al abrirlo. Las altas automáticas, manuales y pendientes admiten `intento_id` para conservar la fecha e inspección de esa captura. `detalle(lectura_id)` incluye el vínculo inverso y el historial. Consulta las operaciones de intento y los campos técnicos en la [API del coordinador](../Coordinador/README.md).

Las imágenes se archivan en `evidencias-registros/<primeros dos dígitos de la huella>/<huella>.<extensión>`. El JSON de Identificadores describe sus recortes mediante la fotografía original y el rectángulo `[izquierda, arriba, derecha, abajo]`, con los extremos derecho e inferior excluidos. Registros conserva ambos, y el visor reconstruye esos píxeles desde la copia archivada. Los recortes recibidos como archivos independientes se conservan con sus bytes originales. Las regiones guardan la ruta interna o el nombre de la fuente ausente.

El respaldo usa la API de copia de SQLite y enumera las imágenes desde la base copiada. El bloqueo de escritura protege esa copia y los archivos que referencia durante la compresión. La exportación y el respaldo publican el archivo de destino al terminar la escritura. Para restaurar, extrae el ZIP en un directorio vacío y ábrelo desde **Archivo → Seleccionar carpeta de almacenamiento**.

Para guardar datos operativos dentro del repositorio, utiliza `Datos/`. Git también excluye la base, sus archivos auxiliares, el directorio de evidencias y los nombres de salida `*.registros.csv`, `*.registros.json` y `*.registros.zip` en otras carpetas. Conserva esos sufijos si eliges guardar exportaciones fuera de `Datos/` dentro del repositorio.

## Fuente histórica del puerto

El puerto podría entregar una fuente histórica independiente de códigos de precintos, posiblemente en Excel. Su formato, campos, identificadores y criterio de correspondencia quedan pendientes de conocer el archivo real. Una etapa posterior podrá definir su incorporación y procedencia por separado del historial operativo y de las correcciones del operador.
