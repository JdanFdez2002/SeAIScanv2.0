"""Consulta síncrona de estadísticas. Una instancia por trabajador de lectura."""
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
import json
import sqlite3

from Compartido.estadisticas import FiltrosEstadisticos
from Configuracion.registros import RAIZ
from Laboratorio.cohorte import Cohorte
from Laboratorio.indicadores import calcular_indicadores
from Registros.almacen import BASE, Repositorio
from Registros.evaluacion import EvaluacionCampo


class _CambioDuranteLectura(Exception):
    pass


class MotorEstadistico:
    def __init__(self, carpeta_tecnica=None):
        carpeta = Path(carpeta_tecnica or RAIZ / "Datos" / "Laboratorio").resolve()
        self._db = sqlite3.connect((carpeta / BASE).as_uri() + "?mode=ro", uri=True,
                                   isolation_level=None, timeout=0.25)
        self._db.row_factory = sqlite3.Row
        try:
            if self._db.execute("SELECT nombre FROM ambito").fetchone()[0] != "laboratorio":
                raise ValueError("Seleccione el almacén técnico de Laboratorio.")
            if self._db.execute("PRAGMA user_version").fetchone()[0] != 9:
                raise ValueError("La etapa 09.3 requiere el esquema técnico 9 de Registros.")
            self._repo = Repositorio(self._db, carpeta, "laboratorio")
            self._jornada = lru_cache(maxsize=16)(self._leer_jornada)
            self._consulta = lru_cache(maxsize=4)(self._calcular)
            self._version = None
        except BaseException:
            self._db.close()
            raise

    def _leer_jornada(self, jornada):
        return EvaluacionCampo.leer_jornada(self._repo, jornada)

    def _generacion(self):
        return self._db.execute("PRAGMA data_version").fetchone()[0]

    def _calcular(self, filtros):
        condiciones, parametros = [], []
        sql = "SELECT id FROM jornadas"
        if filtros.jornadas:
            condiciones.append("id IN (SELECT value FROM json_each(?))")
            parametros.append(json.dumps(filtros.jornadas))
        if filtros.inspecciones:
            condiciones.append("id IN (SELECT jornada FROM inspecciones_campo WHERE sesion_id IN (SELECT value FROM json_each(?)))")
            parametros.append(json.dumps(filtros.inspecciones))
        if condiciones:
            sql += " WHERE " + " AND ".join(condiciones)
        disponibles = [f[0] for f in self._db.execute(sql + " ORDER BY fecha,id", parametros)]
        try:
            datos = [self._jornada(id_) for id_ in disponibles]
        except ValueError:
            if self._generacion() != self._version:
                raise _CambioDuranteLectura from None
            raise
        if self._generacion() != self._version:
            raise _CambioDuranteLectura
        cohorte = Cohorte(filtros)
        for jornada in datos:
            cohorte.agregar(jornada)
        return calcular_indicadores(cohorte)

    def consultar(self, filtros=FiltrosEstadisticos()):
        """Lee una generación coherente sin mantener un bloqueo durante la agregación."""
        for _ in range(3):
            version = self._generacion()
            if version != self._version:
                self._consulta.cache_clear()
                self._jornada.cache_clear()
                self._version = version
            try:
                return deepcopy(self._consulta(filtros))
            except _CambioDuranteLectura:
                continue
        raise sqlite3.OperationalError("El almacén cambió durante las tres lecturas. Repita la consulta.")

    def cerrar(self):
        self._consulta.cache_clear()
        self._jornada.cache_clear()
        self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.cerrar()
