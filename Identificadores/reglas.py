import re
from typing import NamedTuple

from Compartido.identificadores import Clase, Validacion
from Configuracion.identificadores import ConfigIdentificadores

PREFIJO = r"[A-Z]{3}[UJZ]"
BASE = re.compile(PREFIJO + r"[0-9]{6}")
ISO = re.compile(BASE.pattern + r"[0-9]")
CODIGO = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*")
LETRAS = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (n for n in range(10, 39) if n % 11)))


def digito_iso6346(base: str) -> int:
    """Calcula el dígito de cuatro letras ISO y seis cifras ya observadas."""
    if not BASE.fullmatch(base):
        raise ValueError("Se requieren tres letras de propietario, U/J/Z y seis dígitos.")
    suma = sum((LETRAS[c] if c in LETRAS else int(c)) * (1 << i) for i, c in enumerate(base))
    return (suma % 11) % 10


class Diagnostico(NamedTuple):
    texto: str
    clase: Clase
    estado: Validacion
    motivo: str
    sugerencias: tuple[str, ...] = ()


def _iso(codigo):
    if digito_iso6346(codigo[:10]) == int(codigo[-1]):
        return Diagnostico(codigo, Clase.CONTENEDOR, Validacion.VERIFICADO, "Estructura y verificador ISO 6346 correctos.")
    return Diagnostico(codigo, Clase.CONTENEDOR, Validacion.REVISION,
                       "La estructura ISO 6346 coincide, pero el dígito observado no verifica.")


def _coincidencia(patrones, *lecturas):
    return next((p for p in patrones if any(re.fullmatch(p, texto, re.ASCII) for texto in lecturas)), None)


def _sugerencias_iso(codigo):
    if len(codigo) != 11:
        return ()
    propuesta = codigo[:4].replace("0", "O") + codigo[4:].replace("O", "0")
    if propuesta != codigo and ISO.fullmatch(propuesta):
        return (propuesta,)
    return ()


def _normalizar(texto):
    # Un carácter observado no debe convertirse en varios al cambiar de caja.
    return " ".join("".join(c.upper() if len(c.upper()) == 1 else c for c in texto).split())


def iso_inversos(texto):
    limpio = _normalizar(texto)
    compacto = re.sub(r"[\s.-]", "", limpio)
    if len(compacto) != 11 or ISO.fullmatch(compacto):
        return ()
    partes = re.findall(r"[A-Z]+|[0-9]+|[^A-Z0-9]+", compacto)
    ordenes = ("".join(reversed(re.split(r"[\s.-]+", limpio))), "".join(reversed(partes)), compacto[::-1])
    resultados = [_iso(s) for s in dict.fromkeys(ordenes) if ISO.fullmatch(s)]
    return tuple(d._replace(motivo="Orden inverso de lectura. " + d.motivo)
                 for d in sorted(resultados, key=lambda d: d.estado != Validacion.VERIFICADO))


def clasificar(texto: str, contexto: str, config: ConfigIdentificadores) -> tuple[Diagnostico, ...]:
    limpio = _normalizar(texto)
    compacto = re.sub(r"[\s.-]", "", limpio)
    sello = limpio.replace(" ", "")
    contexto = contexto.casefold().strip()
    fabricante = _coincidencia(config.precintos, texto, limpio, sello, compacto)
    patente = _coincidencia(config.patentes, compacto, sello)
    opciones = []
    if fabricante:
        opciones.append(Diagnostico(sello, Clase.PRECINTO, Validacion.FORMATO,
                                     f"Coincide con el patrón de fabricante {fabricante}."))
    if patente:
        opciones.append(Diagnostico(compacto, Clase.PATENTE, Validacion.FORMATO,
                                     f"Coincide con {patente}. La identidad requiere confirmación manual."))
    contenedores = _contenedores(limpio, compacto)
    opciones.extend(contenedores)
    iso_por_revisar = bool(contenedores) and not any(d.estado == Validacion.VERIFICADO for d in contenedores)
    admite_precinto_generico = not opciones or contexto == "precinto" or iso_por_revisar
    if not patente:
        duda = _patente_dudosa(limpio, compacto, contexto, config)
        if duda and (duda.sugerencias or not opciones):
            opciones.append(duda)
    if not fabricante and admite_precinto_generico:
        precinto = _precinto_generico(limpio, sello, contexto)
        if precinto:
            opciones.append(precinto)
    if opciones:
        return tuple(sorted(opciones, key=lambda d: (
            d.estado not in (Validacion.VERIFICADO, Validacion.FORMATO), d.clase.casefold() != contexto,
            d.estado != Validacion.VERIFICADO,
        )))
    if all(c.isalpha() or c.isspace() for c in limpio) and (" " in limpio or len(limpio) > 3):
        return (Diagnostico(limpio, Clase.ADICIONAL, Validacion.INFORMATIVO, "Texto alfabético sin patrón de identificación."),)
    return (Diagnostico(limpio, Clase.DESCONOCIDO, Validacion.REVISION, "Lectura sin un formato reconocible."),)


def _contenedores(limpio, compacto):
    if ISO.fullmatch(compacto):
        return (_iso(compacto),)
    inversos = iso_inversos(limpio)
    if inversos:
        return inversos
    sugerencias = _sugerencias_iso(compacto)
    if sugerencias:
        return (Diagnostico(compacto, Clase.CONTENEDOR, Validacion.REVISION,
                            "Posible confusión entre O y 0 en una posición ISO.", sugerencias),)
    if re.fullmatch(PREFIJO + r"[0-9]{0,6}", compacto):
        return (Diagnostico(compacto, Clase.CONTENEDOR, Validacion.INCOMPLETO,
                            "Faltan caracteres para validar la lectura ISO 6346."),)
    if re.fullmatch(PREFIJO + r"[0-9]{8,}", compacto):
        return (Diagnostico(compacto, Clase.CONTENEDOR, Validacion.INCORRECTO,
                            "Longitud incompatible con ISO 6346."),)
    if re.fullmatch(PREFIJO + r"[A-Z0-9]{7}", compacto):
        return (Diagnostico(compacto, Clase.CONTENEDOR, Validacion.INCORRECTO,
                            "La serie y el verificador ISO deben contener exclusivamente dígitos."),)
    return ()


def _patente_dudosa(limpio, compacto, contexto, config):
    alternativas = []
    if contexto == "patente" or (len(compacto) == 6 and any(c.isdigit() for c in compacto)):
        for i, c in enumerate(compacto):
            if c in "O0":
                otro = compacto[:i] + ("O" if c == "0" else "0") + compacto[i+1:]
                if _coincidencia(config.patentes, otro):
                    alternativas.append(otro)
    if alternativas or contexto == "patente":
        return Diagnostico(limpio, Clase.PATENTE, Validacion.REVISION,
                           "Lectura sin coincidencia con los patrones de patente.", tuple(alternativas))


def _precinto_generico(limpio, sello, contexto):
    sin_espacios = " " not in limpio
    prefijo_y_serie = re.fullmatch(r"[A-Z]+(?:-[A-Z]+)*-? [0-9]+(?: [0-9]+)*", limpio)
    tiene_digitos = any(c.isdigit() for c in sello)
    if CODIGO.fullmatch(sello) and ((sin_espacios and (tiene_digitos or contexto == "precinto"))
                                  or prefijo_y_serie):
        motivo = ("El detector sugiere un precinto." if contexto == "precinto" else "Posible código de precinto.")
        return Diagnostico(sello, Clase.PRECINTO, Validacion.REVISION, motivo + " Sin patrón de fabricante coincidente.")
