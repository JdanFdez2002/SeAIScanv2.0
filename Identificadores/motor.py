from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from Compartido.identificadores import Candidato, Clase, Evidencia, Origen, RevisionManual, Validacion
from Configuracion.identificadores import PATRONES_PATENTES, PATRONES_PRECINTOS, ConfigIdentificadores, cargar
from Identificadores.adaptadores import adaptar_ocr
from Identificadores.geometria import cadenas, caja, misma_ubicacion
from Identificadores.reglas import CODIGO, ISO, Diagnostico, clasificar

if TYPE_CHECKING:
    from Compartido.ocr import ResultadoOCR
    from OCR.coordinador import ProcesamientoFoto


def _estructurado(d: Diagnostico):
    return d.estado in (Validacion.VERIFICADO, Validacion.FORMATO) or (
        d.clase == Clase.CONTENEDOR and d.estado == Validacion.REVISION
        and ISO.fullmatch(d.texto) is not None
    )


def _lecturas(region, config):
    texto = region.texto
    diagnosticos = clasificar(texto, region.clase_yolo, config)
    for d in diagnosticos:
        yield d, Evidencia(texto, (region,))
    # Una región puede contener una leyenda y varios identificadores independientes.
    tokens = list(re.finditer(r"[^\W_]+(?:[.-][^\W_]+)*", texto))
    if not tokens or (len(tokens) == 1 and tokens[0].group() == texto.strip()) or any(map(_estructurado, diagnosticos)):
        return
    i = 0
    while i < len(tokens):
        inicio = tokens[i].start()
        mejor = None
        for j in range(i, len(tokens)):
            if j > i and not texto[tokens[j-1].end():tokens[j].start()].isspace():
                break
            tramo = texto[inicio:tokens[j].end()]
            if (j > i and len("".join(tramo.split())) > 12 and config.precintos in ((), PATRONES_PRECINTOS)
                    and config.patentes == PATRONES_PATENTES):
                break
            opciones = clasificar(tramo, region.clase_yolo, config)
            if any(map(_estructurado, opciones)) or (j == i and any(c.isdigit() for c in tramo)):
                mejor = j, opciones, tramo
        if mejor:
            j, opciones, tramo = mejor
            for d in opciones:
                if tramo != texto and d not in diagnosticos:
                    yield d, Evidencia(tramo, (region,), "Segmento de una región", (inicio, tokens[j].end()))
            i = j + 1
        else:
            i += 1


def _admitir_union(d, textos, contexto, direccion, orden):
    if (orden == "inverso" or direccion == "columna") and d.clase != Clase.CONTENEDOR:
        return False
    if _estructurado(d) or d.sugerencias:
        return True
    if d.clase == Clase.CONTENEDOR and d.estado == Validacion.INCOMPLETO:
        return bool(re.fullmatch(r"[A-Z]{3}[UJZ][0-9]{1,6}", d.texto))
    if d.clase != Clase.PRECINTO or not all(t.isdigit() for t in textos[1:]):
        return False
    prefijo = textos[0].rstrip("-").isalpha()
    return (contexto.casefold() == "precinto" and (prefijo or textos[0].isdigit())) or (prefijo and textos[0].endswith("-"))


def _reconstrucciones(regiones, config):
    for direccion, cadena in cadenas(regiones):
        for i, primera in enumerate(cadena[:-1]):
            partes = [primera]
            for otra in cadena[i+1:]:
                partes.append(otra)
                textos = [r.texto.strip() for r in partes]
                if not all(CODIGO.fullmatch(t.upper().replace(" ", "").strip("-")) or t == "-" for t in textos):
                    break
                original = " ".join(r.texto for r in partes)
                emitidos = set()
                for orden, valores in (("directo", textos), ("inverso", textos[::-1])):
                    lectura = "".join(valores)
                    for d in clasificar(lectura, primera.clase_yolo, config):
                        clave = d.texto, d.clase
                        if clave not in emitidos and _admitir_union(d, textos, primera.clase_yolo, direccion, orden):
                            emitidos.add(clave)
                            yield d, Evidencia(original, tuple(partes), f"Unión en {direccion}, orden {orden}")


def _misma_fuente(anterior, nueva):
    a, b = anterior.regiones[0], nueva.regiones[0]
    if a.objeto != b.objeto or a.marco != b.marco:
        return False
    if a.metodo == b.metodo == "Manual":
        return True
    if anterior.regiones == nueva.regiones:
        return True
    # Mantener independientes detecciones/recortes ambiguos aunque sus márgenes se solapen.
    if (not a.permite_union or not b.permite_union) and (a.metodo, a.recorte) != (b.metodo, b.recorte):
        return False
    return misma_ubicacion(caja(anterior.regiones), caja(nueva.regiones))


class MotorIdentificadores:
    def __init__(self, config: ConfigIdentificadores | None = None):
        self.config = config if config is not None else cargar()

    def analizar_texto(self, texto: str, *, archivo: str = "", clase_yolo: str = "") -> tuple[Candidato, ...]:
        regiones = tuple(Origen(archivo, "Manual", i, linea, clase_yolo=clase_yolo, marco="texto manual")
                         for i, linea in enumerate(texto.splitlines()) if linea.strip())
        return self.analizar_regiones(regiones)

    def analizar_ocr(self, resultado: ResultadoOCR | ProcesamientoFoto | dict, **origen) -> tuple[Candidato, ...]:
        return self.analizar_regiones(adaptar_ocr(resultado, **origen))

    def analizar_regiones(self, regiones: Iterable[Origen]) -> tuple[Candidato, ...]:
        regiones = tuple(regiones)
        candidatos = []
        indice = defaultdict(list)

        def agregar(d, evidencia):
            clave = evidencia.regiones[0].archivo, d.clase, d.texto
            confianzas = [r.confianza for r in evidencia.regiones if r.confianza is not None]
            confianza = min(confianzas, default=None)
            for pos in indice[clave]:
                candidato = candidatos[pos]
                if _misma_fuente(candidato.evidencias[0], evidencia):
                    if evidencia not in candidato.evidencias:
                        valores = [c for c in (candidato.confianza_ocr, confianza) if c is not None]
                        candidatos[pos] = replace(candidato, evidencias=(*candidato.evidencias, evidencia),
                                                  confianza_ocr=max(valores, default=None))
                    return
            indice[clave].append(len(candidatos))
            candidatos.append(Candidato(d.texto, d.clase, d.estado, d.motivo, confianza, (evidencia,), d.sugerencias))

        for region in regiones:
            for d, evidencia in _lecturas(region, self.config):
                agregar(d, evidencia)
        for d, evidencia in _reconstrucciones(regiones, self.config):
            agregar(d, evidencia)
        return tuple(candidatos)


def revisar(candidato: Candidato, texto: str, clase: Clase, motivo: str) -> Candidato:
    if not texto.strip() or not motivo.strip():
        raise ValueError("Indique el texto confirmado y el motivo de la revisión.")
    return replace(candidato, revision=RevisionManual(texto.strip(), Clase(clase), motivo.strip()))


def exportar_json(ruta: Path, candidatos: Iterable[Candidato]) -> None:
    ruta = Path(ruta)
    informe = {"version": 1, "candidatos": [asdict(c) for c in candidatos]}
    with NamedTemporaryFile(dir=ruta.parent, delete=False) as archivo:
        temporal = Path(archivo.name)
    try:
        temporal.write_text(json.dumps(informe, ensure_ascii=False, indent=2), encoding="utf-8")
        temporal.replace(ruta)
    finally:
        temporal.unlink(missing_ok=True)
