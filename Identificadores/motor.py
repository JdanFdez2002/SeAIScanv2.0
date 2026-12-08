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
from Configuracion.identificadores import (
    PATRONES_PATENTES, PATRONES_PRECINTOS, PATRONES_PRECINTOS_POSIBLES, ConfigIdentificadores, cargar,
)
from Identificadores.adaptadores import adaptar_ocr
from Identificadores.geometria import bloques_iso, cadenas, caja, misma_ubicacion
from Identificadores.reglas import BASE, CODIGO, ISO, Diagnostico, clasificar, compactar_iso, marca_contenedor, normalizar_patente

if TYPE_CHECKING:
    from Compartido.ocr import ResultadoOCR
    from OCR.coordinador import ProcesamientoFoto


def _estructurado(d: Diagnostico):
    return d.estado in (Validacion.VERIFICADO, Validacion.FORMATO) or (
        d.clase == Clase.CONTENEDOR and d.estado == Validacion.REVISION
        and ISO.fullmatch(d.texto) is not None
    )


def _lecturas(region, config, contexto):
    texto = region.texto
    diagnosticos = clasificar(texto, contexto, config)
    for d in diagnosticos:
        yield d, Evidencia(texto, (region,))
    # Una región puede contener una leyenda y varios identificadores independientes.
    tokens = list(re.finditer(r"[^\W_]+(?:[.,·•-][^\W_]+)*", texto))
    if (not tokens or (len(tokens) == 1 and tokens[0].group() == texto.strip())
            or any(map(_estructurado, diagnosticos)) or marca_contenedor(texto)):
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
                    and config.precintos_posibles in ((), PATRONES_PRECINTOS_POSIBLES)
                    and config.patentes == PATRONES_PATENTES):
                break
            opciones = clasificar(tramo, contexto, config)
            if (any(_estructurado(d) or (d.clase == Clase.CONTENEDOR and BASE.fullmatch(d.texto))
                    for d in opciones) or marca_contenedor(tramo) or (j == i and any(c.isdigit() for c in tramo))):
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
    if d.clase == Clase.CONTENEDOR and ISO.fullmatch(d.texto) and re.fullmatch(r"[0-9]", textos[-1]):
        # Un dígito aislado solo completa el código cuando verifica la base observada.
        return d.estado == Validacion.VERIFICADO
    if _estructurado(d):
        return True
    if d.clase == Clase.CONTENEDOR and d.estado == Validacion.INCOMPLETO:
        return bool(re.fullmatch(r"[A-Z]{3}[UJZ][0-9]{1,6}", d.texto))
    if d.clase != Clase.PRECINTO or not all(t.isdigit() for t in textos[1:]):
        return False
    prefijo = textos[0].rstrip("-").isalpha()
    return (contexto.casefold() == "precinto" and (prefijo or textos[0].isdigit())) or (prefijo and textos[0].endswith("-"))


def _reconstrucciones(regiones, config):
    bloques = set()
    for partes in bloques_iso(regiones):
        textos = [r.texto.strip() for r in partes]
        codigo = "".join(map(compactar_iso, textos))
        for d in clasificar(codigo, Clase.CONTENEDOR, config):
            if d.texto == codigo and _admitir_union(d, textos, Clase.CONTENEDOR, "bloque", "directo"):
                bloques.add((codigo, frozenset(partes)))
                yield d, Evidencia(" ".join(r.texto for r in partes), partes, "Unión geométrica ISO 6346")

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
                        if d.clase == Clase.CONTENEDOR:
                            if (primera.clase_yolo.casefold().strip() in ("precinto", "patente")
                                    or d.texto != compactar_iso(lectura) or (d.texto, frozenset(partes)) in bloques):
                                continue
                        if clave not in emitidos and _admitir_union(d, valores, primera.clase_yolo, direccion, orden):
                            emitidos.add(clave)
                            yield d, Evidencia(original, tuple(partes), f"Unión en {direccion}, orden {orden}")


def _fragmentos_iso(reconstrucciones):
    fragmentos = defaultdict(set)
    for d, evidencia in reconstrucciones:
        if d.clase != Clase.CONTENEDOR or not (BASE.fullmatch(d.texto) or ISO.fullmatch(d.texto)):
            continue
        for region in evidencia.regiones:
            texto = "".join(region.texto.split())
            if re.fullmatch(r"[0-9]{1,7}", texto):
                fragmentos[region.archivo, region.marco, texto].add(region)
    return fragmentos


def _contexto(region, fragmentos):
    originales = fragmentos.get((region.archivo, region.marco, "".join(region.texto.split())), ())
    if region.permite_union and region.clase_yolo.casefold().strip() not in ("precinto", "patente"):
        for original in originales:
            if (region.objeto is None or original.objeto is None or region.objeto == original.objeto) and (
                region == original or misma_ubicacion(caja((region,)), caja((original,)))
            ):
                return Clase.CONTENEDOR
    return region.clase_yolo


def _prioridad(candidato):
    if candidato.validacion == Validacion.VERIFICADO:
        return 0, 0
    if candidato.validacion == Validacion.FORMATO:
        return 1, 0
    if candidato.clase == Clase.CONTENEDOR:
        return 2, -len(candidato.texto_normalizado)
    return 3, 0


def _misma_fuente(anterior, nueva):
    a, b = anterior.regiones[0], nueva.regiones[0]
    if a.marco != b.marco:
        return False
    if a.objeto != b.objeto:
        if a.marco != "foto original" or (a.objeto is not None and b.objeto is not None):
            return False
        if (a.metodo, a.recorte) == (b.metodo, b.recorte):
            return False
    if a.metodo == b.metodo == "Manual":
        return True
    if anterior.regiones == nueva.regiones:
        return True
    # Comparar lecturas ambiguas de fuentes distintas solo en el marco compartido.
    if (a.marco != "foto original" and (not a.permite_union or not b.permite_union)
            and (a.metodo, a.recorte) != (b.metodo, b.recorte)):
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
        reconstrucciones = tuple(_reconstrucciones(regiones, self.config))
        fragmentos = _fragmentos_iso(reconstrucciones)
        candidatos = []
        indice = defaultdict(list)

        def agregar(d, evidencia):
            origen = evidencia.regiones[0]
            clave = origen.archivo, d.clase, d.texto
            confianzas = [r.confianza for r in evidencia.regiones if r.confianza is not None]
            confianza = min(confianzas, default=None)
            for pos in indice[clave]:
                candidato = candidatos[pos]
                # Una observación ambigua no debe enlazar dos detecciones diferentes.
                if origen.objeto is not None and any(e.regiones[0].objeto not in (None, origen.objeto)
                                                    for e in candidato.evidencias):
                    continue
                if _misma_fuente(candidato.evidencias[0], evidencia):
                    if evidencia not in candidato.evidencias:
                        valores = [c for c in (candidato.confianza_ocr, confianza) if c is not None]
                        if (d.clase == Clase.PRECINTO and d.texto.isdecimal()
                                and candidato.validacion == Validacion.REVISION and d.estado == Validacion.FORMATO):
                            candidato = replace(candidato, validacion=d.estado, motivo=d.motivo)
                        candidatos[pos] = replace(candidato, evidencias=(*candidato.evidencias, evidencia),
                                                  confianza_ocr=max(valores, default=None))
                    return
            indice[clave].append(len(candidatos))
            candidatos.append(Candidato(d.texto, d.clase, d.estado, d.motivo, confianza, (evidencia,), d.sugerencias))

        for region in regiones:
            for d, evidencia in _lecturas(region, self.config, _contexto(region, fragmentos)):
                agregar(d, evidencia)
        for d, evidencia in reconstrucciones:
            agregar(d, evidencia)
        return tuple(sorted(candidatos, key=_prioridad))


def revisar(candidato: Candidato, texto: str, clase: Clase, motivo: str = "") -> Candidato:
    if not texto.strip():
        raise ValueError("Indique el texto confirmado.")
    clase = Clase(clase)
    vigente = normalizar_patente(texto) if clase == Clase.PATENTE else texto.strip()
    return replace(candidato, revision=RevisionManual(vigente, clase, motivo.strip()))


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
