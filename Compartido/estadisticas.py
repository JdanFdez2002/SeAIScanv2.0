"""Contratos de consulta de la etapa 09.3. Los identificadores pertenecen al almacén técnico."""
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class FiltrosEstadisticos:
    jornadas: tuple[str, ...] = ()
    inspecciones: tuple[int, ...] = ()
    desde: datetime | None = None
    hasta: datetime | None = None
    tipos: tuple[str, ...] = ()
    estados_inspeccion: tuple[str, ...] = ()
    fuentes: tuple[str, ...] = ()
    condiciones: tuple[str, ...] = ()
    configuraciones: tuple[str, ...] = ()
    versiones: tuple[str, ...] = ()
    hardware: tuple[str, ...] = ()
    verificacion: tuple[str, ...] = ()

    def __post_init__(self):
        for nombre in ("desde", "hasta"):
            limite = getattr(self, nombre)
            if limite is not None:
                if limite.utcoffset() is None:
                    raise ValueError("Indique la zona horaria de ambos límites.")
                object.__setattr__(self, nombre, limite.astimezone(timezone.utc))
        if self.desde and self.hasta and self.desde >= self.hasta:
            raise ValueError("El intervalo debe tener duración positiva.")
        for nombre in self.__dataclass_fields__:
            if nombre not in ("desde", "hasta"):
                valores = getattr(self, nombre)
                if isinstance(valores, str):
                    raise ValueError(f"Indique una colección para {nombre}.")
                object.__setattr__(self, nombre, tuple(sorted(set(valores))))


@dataclass(frozen=True)
class Metrica:
    id: str
    nombre: str
    descripcion: str
    valor: float | int | None
    unidad: str
    numerador: float | int | None
    denominador: float | int | None
    muestra: int
    excluidos: int
    motivos_exclusion: dict[str, int]
    disponibilidad: str
    filtros: FiltrosEstadisticos
    registros: tuple[str, ...]
    registros_excluidos: tuple[str, ...]


@dataclass(frozen=True)
class Punto:
    categoria: str
    etiqueta: str
    metrica: str
    x: float | int | None = None


@dataclass(frozen=True)
class Serie:
    id: str
    nombre: str
    forma: str
    unidad: str
    puntos: tuple[Punto, ...]
    eje_x: str = ""
    unidad_x: str = ""


@dataclass
class ResultadoEstadistico:
    filtros: FiltrosEstadisticos
    metricas: dict[str, Metrica]
    series: dict[str, Serie]
    registros: dict[str, dict]
    dimensiones: dict[str, dict]

    def detalle(self, metrica, *, excluidos=False):
        dato = self.metricas[metrica]
        claves = dato.registros_excluidos if excluidos else dato.registros
        return [self.registros[clave] for clave in claves]

    def datos_serie(self, id_):
        """Une cada punto a su medición y conserva unidad, muestra, exclusiones y procedencia."""
        return [(punto, self.metricas[punto.metrica]) for punto in self.series[id_].puntos]
