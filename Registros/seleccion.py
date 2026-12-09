"""Proyección operativa de lecturas. Cada observación original conserva su ID."""
from Compartido.identificadores import Clase, Validacion
from Identificadores.reglas import compactar_iso, normalizar_patente

TIPOS_CAMION = (Clase.PRECINTO, Clase.CONTENEDOR, Clase.PATENTE)


def lectura_incluida(fila):
    manual = fila["origen"] == "manual" or bool(fila["motivo_fallo"] and fila["codigo"])
    incluida = manual if fila["incluida"] is None else bool(fila["incluida"])
    return (fila["sesion_id"] is not None and fila["tipo"] in TIPOS_CAMION
            and bool(fila["codigo"].strip()) and fila["estado"] == "vigente" and incluida)


def codigo_vigente(codigo, tipo):
    return normalizar_patente(codigo) if tipo == Clase.PATENTE else codigo


def codigo_comparable(codigo, tipo):
    """Clave textual para comparar referencias. Los guiones del precinto pueden ser significativos."""
    if tipo == Clase.CONTENEDOR:
        return compactar_iso(codigo)
    if tipo == Clase.PRECINTO:
        return "".join(codigo.upper().split())
    return codigo_vigente(codigo, tipo).strip().upper()


def agrupar(filas):
    grupos = {}
    resueltos = set()
    clases_por_codigo = {}
    for fila in filas:
        objetivo = (fila["sesion_id"], fila["jornada"], fila["objetivo"] or fila["id"])
        tipo = fila["tipo"]
        pendiente = bool(fila["codigo_pendiente"])
        codigo = codigo_vigente(fila["codigo"], tipo)
        clave = (objetivo if pendiente else fila["sesion_id"], tipo, codigo.strip().upper())
        if clave not in grupos:
            grupos[clave] = dict(fila, codigo=codigo, ids=[], seleccionada=False, sugerida=False, objetivos=set(),
                                 rechazada=pendiente)
        grupo = grupos[clave]
        grupo["ids"].append(fila["id"])
        grupo["objetivos"].add(objetivo)
        identificador = tipo in TIPOS_CAMION and not pendiente
        if lectura_incluida(fila):
            grupo["id"] = fila["id"]
            grupo["seleccionada"] = True
        if (identificador and fila["estado"] == "vigente" and fila["incluida"] is None
                and fila["validacion"] in (Validacion.VERIFICADO, Validacion.FORMATO)):
            if not grupo["seleccionada"] and not grupo["sugerida"]:
                grupo["id"] = fila["id"]
            grupo["sugerida"] = True
            clases_por_codigo.setdefault((fila["sesion_id"], clave[-1]), set()).add(tipo)
        descartada = fila["incluida"] == 0 or fila["estado"] == "descartada"
        if pendiente:
            grupo["rechazada"] &= descartada
        elif descartada:
            grupo["rechazada"] = True
    for g in grupos.values():
        clases = clases_por_codigo.get((g["sesion_id"], g["codigo"].strip().upper()), ())
        if len(clases) > 1:
            g["sugerida"] = False
        if g["seleccionada"]:
            for objetivo in g["objetivos"]:
                resueltos.add((objetivo, g["tipo"]))
                resueltos.add((objetivo, Clase.DESCONOCIDO))
    pendientes = {}
    resultado = []
    for g in grupos.values():
        if g["codigo_pendiente"] and not g["rechazada"]:
            objetivo = next(iter(g["objetivos"]))
            if (objetivo, g["tipo"]) not in resueltos:
                pendientes.setdefault(objetivo, {})[g["tipo"]] = g
        else:
            resultado.append(g)
    for tipos in pendientes.values():
        if len(tipos) == 2 and Clase.DESCONOCIDO in tipos:
            desconocido = tipos.pop(Clase.DESCONOCIDO)
            conocido = next(iter(tipos.values()))
            conocido["ids"].extend(desconocido["ids"])
        resultado.extend(tipos.values())
    return resultado
