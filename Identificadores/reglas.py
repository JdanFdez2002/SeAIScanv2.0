import re
from typing import NamedTuple

from Compartido.identificadores import Clase, Validacion
from Configuracion.identificadores import ConfigIdentificadores

PREFIJO = r"[A-Z]{3}[UJZ]"
BASE = re.compile(PREFIJO + r"[0-9]{6}")
ISO = re.compile(BASE.pattern + r"[0-9]")
CODIGO = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*")
TAMANO_TIPO = re.compile(r"[1-5A-HKMNP][024-9C-FLMNPR-U][GBSVRHWUPKNT][0-9ABDGJMVWXY]")
MEDIDA = re.compile(
    r"(?:(?:MAX\.?\s*(?:GROSS|PAYLOAD)|GROSS|TARE|NET|PAYLOAD|CU\.?\s*CAP\.?)\s*:?\s*)?"
    r"[0-9]+(?:[.,\s][0-9]+)*\s*(?:KGS?|LBS?|TONS?|M[³3]|FT[³3]|CU\.?\s*(?:M|FT))\.?"
)
SEPARADORES_PATENTE = re.compile(r"[\s.·•-]")
FORMATOS_PATENTE = (re.compile(r"([A-Z]{2})([A-Z]{2})([0-9]{2})"),
                   re.compile(r"([A-Z]{2})([0-9]{2})([0-9]{2})"))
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


def _normalizar(texto):
    # Un carácter observado no debe convertirse en varios al cambiar de caja.
    return " ".join("".join(c.upper() if len(c.upper()) == 1 else c for c in texto).split())


def compactar_iso(texto):
    return re.sub(r"[\s.-]", "", _normalizar(texto))


def normalizar_patente(texto: str) -> str:
    """Formatea las patentes conocidas sin completar ni sustituir caracteres."""
    compacto = SEPARADORES_PATENTE.sub("", _normalizar(texto))
    for patron in FORMATOS_PATENTE:
        if coincidencia := patron.fullmatch(compacto):
            return "-".join(coincidencia.groups())
    return texto.strip()


def marca_contenedor(texto):
    limpio = _normalizar(texto)
    if TAMANO_TIPO.fullmatch(limpio.rstrip(".")):
        return "Código de tamaño y tipo de contenedor."
    if MEDIDA.fullmatch(limpio):
        return "Información de peso o capacidad."
    return ""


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
    compacto_patente = SEPARADORES_PATENTE.sub("", limpio)
    sello = limpio.replace(" ", "")
    contexto = contexto.casefold().strip()
    marca = marca_contenedor(limpio)
    if marca:
        return (Diagnostico(limpio, Clase.ADICIONAL, Validacion.INFORMATIVO, marca),)
    contenedores = _contenedores(limpio, compacto)
    if contenedores:
        return contenedores
    if contexto == "contenedor" and re.fullmatch(r"[0-9]{1,7}", compacto):
        return (Diagnostico(compacto, Clase.CONTENEDOR, Validacion.INCOMPLETO,
                            "Fragmento numérico asociado a un identificador de contenedor."),)
    fabricante = _coincidencia(config.precintos, texto, limpio, sello, compacto)
    patente = _coincidencia(config.patentes, compacto_patente, sello)
    opciones = []
    posible = None
    if fabricante:
        opciones.append(Diagnostico(sello, Clase.PRECINTO, Validacion.FORMATO,
                                     f"Coincide con el patrón de fabricante {fabricante}."))
    elif contexto == "precinto" or (not patente and contexto in ("", "desconocido")):
        posible = _coincidencia(config.precintos_posibles, sello)
        if posible:
            estado = Validacion.REVISION if sello.isdecimal() and contexto != "precinto" else Validacion.FORMATO
            opciones.append(Diagnostico(sello, Clase.PRECINTO, estado,
                                         f"Posible precinto según el patrón {posible}. Requiere confirmación manual."))
    if patente:
        opciones.append(Diagnostico(normalizar_patente(limpio), Clase.PATENTE, Validacion.FORMATO,
                                     f"Coincide con {patente}. La identidad requiere confirmación manual."))
    admite_precinto_generico = not opciones or contexto == "precinto"
    if not opciones:
        duda = _patente_dudosa(limpio, compacto_patente, contexto, config)
        if duda:
            opciones.append(duda)
    if admite_precinto_generico and not (fabricante or posible):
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
    if re.fullmatch(r"[A-Z0]{3}[UJZ][0-9O]{7}", compacto):
        return (Diagnostico(compacto, Clase.CONTENEDOR, Validacion.REVISION,
                            "Posible confusión entre O y 0 en una posición ISO."),)
    if BASE.fullmatch(compacto):
        return (Diagnostico(compacto, Clase.CONTENEDOR, Validacion.INCOMPLETO,
                            "Prefijo y serie observados. Falta el dígito verificador."),)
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
    ambigua = False
    if contexto == "patente" or (len(compacto) == 6 and any(c.isdigit() for c in compacto)):
        for i, c in enumerate(compacto):
            if c in "O0":
                otro = compacto[:i] + ("O" if c == "0" else "0") + compacto[i+1:]
                if _coincidencia(config.patentes, otro):
                    ambigua = True
                    break
    if ambigua:
        return Diagnostico(limpio, Clase.PATENTE, Validacion.REVISION, "Posible confusión entre O y 0 en la patente.")
    if contexto == "patente":
        return Diagnostico(limpio, Clase.PATENTE, Validacion.REVISION,
                           "Lectura sin coincidencia con los patrones de patente.")


def _precinto_generico(limpio, sello, contexto):
    sin_espacios = " " not in limpio
    prefijo_y_serie = re.fullmatch(r"[A-Z]+(?:-[A-Z]+)*-? [0-9]+(?: [0-9]+)*", limpio)
    tiene_digitos = len(sello) > 1 and any(c.isdigit() for c in sello)
    if CODIGO.fullmatch(sello) and ((sin_espacios and (tiene_digitos or contexto == "precinto"))
                                  or prefijo_y_serie):
        motivo = ("El detector sugiere un precinto." if contexto == "precinto" else "Posible código de precinto.")
        return Diagnostico(sello, Clase.PRECINTO, Validacion.REVISION, motivo + " Sin patrón de fabricante coincidente.")
