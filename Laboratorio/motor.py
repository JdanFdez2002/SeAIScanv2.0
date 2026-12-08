"""Adquisición de campo con una sola instancia de los motores compartidos."""
from pathlib import Path
from uuid import uuid4

from Compartido.integracion import ContextoIntento
from Compartido.laboratorio import EntradaEvaluacion, Fuente, PlanCaptura
from Coordinador import CoordinadorGeneral, OpcionesReconocimiento


class MotorLaboratorio:
    def __init__(self, *, carpeta_tecnica=None, seguimiento=None):
        self.coordinador = CoordinadorGeneral(ambito="laboratorio", carpeta_tecnica=carpeta_tecnica, seguimiento=seguimiento)
        self.campo = self.coordinador.registros.evaluacion

    def crear_jornada(self, nombre, fecha, *, ubicacion=None, responsable=None, condiciones=None,
                      max_intentos=None, opciones=OpcionesReconocimiento()):
        entorno = self.coordinador.entorno_evaluacion(opciones)
        return self.campo.crear_jornada(nombre, fecha, ubicacion=ubicacion, responsable=responsable,
                                        condiciones=condiciones, max_intentos=max_intentos, **entorno)

    def _contexto(self, inspeccion, objetivos, entrada, disparo, operador, serie):
        plan = PlanCaptura(entrada, tuple(objetivos), disparo, operador)
        jornada = self.campo.jornada_de_inspeccion(inspeccion)
        # El contexto histórico admite una sola clave. Los ordinales de campo viven en objetivos_intento.
        clave = plan.objetivos[0] if plan.objetivos else serie or uuid4().hex
        return ContextoIntento(jornada, clave, inspeccion, asociar_activa=False, evaluacion=plan)

    def procesar_foto(self, inspeccion, objetivos, ruta, *, fecha=None, opciones=OpcionesReconocimiento(),
                      disparo="manual", operador=None, serie=None):
        ruta = Path(ruta).resolve()
        entrada = EntradaEvaluacion(Fuente.FOTO, str(ruta))
        contexto = self._contexto(inspeccion, objetivos, entrada, disparo, operador, serie)
        return self.coordinador.procesar_foto(ruta, contexto, opciones, fecha=fecha)

    def procesar_fotograma(self, inspeccion, objetivos, imagen, entrada: EntradaEvaluacion, *,
                           fecha=None, opciones=OpcionesReconocimiento(), disparo="manual", operador=None, serie=None):
        """Procesa la imagen seleccionada explícitamente por el consumidor del vídeo."""
        if entrada.fuente != Fuente.VIDEO:
            raise ValueError("Indique el origen del vídeo grabado.")
        contexto = self._contexto(inspeccion, objetivos, entrada, disparo, operador, serie)
        return self.coordinador.procesar_foto(imagen, contexto, opciones, fecha=fecha)

    def capturar(self, inspeccion, objetivos, flujo, camara, *, opciones=OpcionesReconocimiento(),
                 disparo="manual", operador=None, serie=None, observacion_seguimiento=None):
        entrada = EntradaEvaluacion(Fuente.CAMARA, camara.host, observacion_seguimiento=observacion_seguimiento)
        contexto = self._contexto(inspeccion, objetivos, entrada, disparo, operador, serie)
        return self.coordinador.capturar(flujo, camara, contexto, opciones)

    def cerrar(self):
        return self.coordinador.cerrar()
