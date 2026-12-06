# Identificadores · etapa 05.1

Desde la raíz, con la instalación editable en la `.venv` compartida, ejecuta

```powershell
.\.venv\Scripts\python.exe ./Identificadores/identificadores.py
```

**Analizar texto** acepta una lectura por línea. **Abrir resultados OCR** lee los CSV del laboratorio, incluidos los anteriores a YOLO, o un JSON con un resultado OCR o un informe por foto. Cada análisis reemplaza la lista visible. Se puede trabajar offline con las rutas y regiones guardadas, incluso después de mover las fotos.

Selecciona una fila para inspeccionar texto normalizado, clasificación automática, validación, motivo, sugerencias y evidencias. Con doble clic o **Revisar candidato** puedes confirmar o corregir el texto, cambiar la clase y escribir el motivo. **Exportar JSON** guarda todos los candidatos, sus observaciones y la revisión manual vigente.

## Reglas

- **Precinto.** Los patrones iniciales reconocen ML-CL (también MLCL) y HLK seguidos de siete dígitos. Una coincidencia obtiene el estado «Coincidencia de formato». Las lecturas de fabricantes desconocidos con aspecto de código se conservan para revisión, incluidos los códigos numéricos y alfanuméricos con guiones.
- **Contenedor.** La clasificación exige una categoría de equipo U, J o Z. La estructura completa incluye tres letras de propietario, la categoría, seis cifras de serie y un dígito verificador. El cálculo usa pesos sucesivos de potencias de dos y módulo 11. El resto 10 corresponde al dígito 0. Una estructura completa cuyo dígito no verifica queda en «Revisión» con el motivo correspondiente. [ISO 6346, anexo A](https://kis.vmtp.ru/WebPortalVCT/Insructions/ISO_6346_1995.pdf#page=14)
- **Patente.** Los patrones iniciales cubren los formatos chilenos de vehículos de cuatro o más ruedas de dos letras y cuatro cifras, cuatro letras y dos cifras, y cinco letras y una cifra. Admiten letras A–Z para reconocer la forma visual. La confirmación de identidad requiere revisión manual. [Reglamento de placa patente única](https://www.bcn.cl/leychile/navegar?idNorma=133287&idVersion=2026-01-16)
- **Texto adicional y Desconocido.** Las leyendas alfabéticas y las lecturas sin una regla concluyente se conservan. Las posibles confusiones entre O y 0 se muestran en `sugerencias`. Solo una revisión explícita puede incorporarlas al texto confirmado.

El motor conserva los fragmentos individuales. Para proponer una unión busca vecinos próximos, de altura y orientación compatibles, dentro de la misma foto, pasada, rotación y recorte. Cuando existen cajas YOLO, utiliza el centro de cada región para asignarla a una única detección. Las regiones ambiguas o del margen se conservan individualmente. En fotos sin cajas, la geometría y el formato sustentan la hipótesis de unión. La atribución a un objeto físico sigue requiriendo criterio del operador. Para ISO también se evalúan bloques apilados y órdenes inversos. Los índices de región permiten recuperar el orden que produjo el OCR.

Cuando una lectura admite varias clasificaciones, la tabla y la exportación conservan un candidato por clase con su evidencia. El contexto YOLO ayuda a ordenar las opciones y a proponer precintos genéricos.

## API pública

La GUI y otros consumidores importan la API desde `Identificadores`. El motor usa la biblioteca estándar. Los contratos inmutables están en `Compartido.identificadores`. El siguiente ejemplo recibe un `ResultadoOCR` existente.

```python
from pathlib import Path
from Identificadores import Clase, MotorIdentificadores, exportar_json, revisar

motor = MotorIdentificadores()
candidatos = list(motor.analizar_ocr(resultado_ocr, archivo="foto-17.png"))
manuales = motor.analizar_texto("BCDF12")
revisado = revisar(manuales[0], "BCDF12", Clase.PATENTE, "Cotejada con la foto original.")
exportar_json(Path("inspeccion.json"), [*candidatos, revisado])
```

| Operación | Contrato |
| --- | --- |
| `MotorIdentificadores(config=None)` | Lee la configuración persistente al crear el motor. También acepta un `ConfigIdentificadores` explícito. |
| `motor.analizar_texto(texto, *, archivo="", clase_yolo="")` | Devuelve una tupla de `Candidato`. Las líneas manuales son independientes y su confianza OCR es `None`. |
| `motor.analizar_ocr(resultado, *, archivo="", clase_yolo="", grados=None)` | Acepta `Compartido.ocr.ResultadoOCR`, sus variantes con rotaciones o recortes, `OCR.coordinador.ProcesamientoFoto` o sus diccionarios obtenidos con `dataclasses.asdict`. En un informe comparativo incluye ambos métodos. |
| `adaptar_ocr(resultado, **origen)` | Devuelve una tupla de `Origen` con texto exacto, índice, polígono, confianza OCR y, cuando existen, foto, orientación, recorte, límites y detección YOLO. |
| `cargar_ocr(ruta)` | Itera las fotos de un CSV o de un JSON de una foto y entrega una tupla de orígenes por foto. Usa `procesamiento_json` en CSV actuales y `regiones_json` / `orientaciones_json` en los antiguos. Las referencias de evaluación quedan fuera de la identificación. |
| `motor.analizar_regiones(origenes)` | Analiza una foto o entrada lógica a la vez. Acepta directamente cada lote de `cargar_ocr`. |
| `digito_iso6346(base)` | Devuelve un entero de 0 a 9. Requiere diez caracteres normalizados con estructura válida y señala una base inválida con `ValueError`. |
| `revisar(candidato, texto, clase, motivo)` | Devuelve una copia con `RevisionManual`. El consumidor puede mostrar `revision.texto` y `revision.clase` junto al dictamen automático. |
| `exportar_json(ruta, candidatos)` | Escribe UTF-8 con `version: 1` y una lista `candidatos`. Conserva el destino previo si falla la escritura del temporal. |

Cada candidato expone `texto_original` (primera evidencia), `texto_normalizado`, `clase`, `validacion`, `motivo`, `confianza_ocr`, `evidencias`, `sugerencias` y `revision`. En el JSON el texto original de cada observación está en `evidencias[].texto_original`. Cada evidencia enumera sus regiones y el tipo de reconstrucción. En un segmento, `tramo` contiene los índices inicial e inmediatamente posterior al texto extraído. Los índices de región, recorte y objeto de la API empiezan en cero.

Las observaciones de la misma lectura, clase, foto y ubicación se agrupan. Cada región conserva su confianza OCR. La confianza de una unión es la mínima de sus fragmentos y la cifra mostrada para un candidato es la mayor entre sus evidencias. Esta cifra describe el reconocimiento óptico y es independiente de la validación del identificador.

## Configuración compartida

**Configurar patrones** guarda expresiones regulares en `Configuracion/local.identificadores.json` para el próximo análisis. `Configuracion.identificadores.cargar()` y `guardar(config)` exponen la misma configuración a otros consumidores. `ConfigIdentificadores(precintos=..., patentes=...)` acepta una secuencia de patrones por clase (lista o tupla). Una lista vacía desactiva las coincidencias por patrón de esa clase.

Los patrones se aplican con `re.fullmatch`. Para precintos se compara la lectura exacta y sus variantes en mayúsculas, con separadores o en forma compacta. El resultado normalizado del precinto conserva los guiones observados. Los valores iniciales se usan cuando la configuración local no define la lista de precintos. Para patentes se evalúan las formas en mayúsculas, compacta y con separadores impresos.
