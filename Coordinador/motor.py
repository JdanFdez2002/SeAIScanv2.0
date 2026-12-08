"""Servicio común de Principal y Laboratorio. La cámara pertenece a la sesión de vídeo."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from functools import lru_cache
from hashlib import file_digest
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import os
import platform
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter

from Camara.rtsp import VideoStream
from Coordinador.video import SesionVideo
from Captura.motor import capture_photo, save_original
from Compartido.identificadores import Clase, Validacion
from Compartido.integracion import ContextoIntento, Incidencia, ReferenciaVerificada, ResultadoIntento, TrazaIntento
from Compartido.laboratorio import EntradaEvaluacion, Fuente
from Configuracion import ocr, registros
from Configuracion.camara import CameraSettings
from Configuracion.captura import CaptureSettings, load_capture_settings
from Configuracion.seguimiento import load_tracking_settings
from Identificadores.motor import MotorIdentificadores
from OCR.coordinador import CoordinadorOCR, METODOS, ORIGINAL, RECORTES
from OCR.descargar_modelos import RECURSOS
from OCR.imagenes import AjustesImagen, leer
from OCR.motor import MotorRapidOCR
from Registros import MotorRegistros
from Seguimiento.detector import Detector, MODEL_PATH


@dataclass(frozen=True)
class OpcionesReconocimiento:
    metodo: str = RECORTES
    automatica: bool = True
    ajustes: AjustesImagen = AjustesImagen()
    captura: CaptureSettings | None = None

    def __post_init__(self):
        if self.metodo not in METODOS:
            raise ValueError(f"Método desconocido: {self.metodo}")


@lru_cache(maxsize=32)
def _firma(ruta, tamano, modificacion):
    with ruta.open("rb") as archivo:
        return file_digest(archivo, "sha256").hexdigest()


def _versiones(rutas, *, tecnicas=False):
    versiones = {"Python": platform.python_version(), "plataforma": platform.platform(), "modelos_sha256": {}}
    for paquete in ("SeAIScan", "rapidocr", "torch", "torchvision", "ultralytics",
                    "ultralytics-opencv-headless", "opencv-python-headless", "numpy", "av"):
        try:
            versiones[paquete] = version(paquete)
        except PackageNotFoundError:
            if tecnicas:
                versiones[paquete] = None
    for ruta in rutas:
        try:
            info = ruta.stat()
            firma = _firma(ruta, info.st_size, info.st_mtime_ns)
        except OSError as exc:
            firma = None if tecnicas else f"No disponible: {exc}"
            if tecnicas:
                versiones.setdefault("errores_modelos", {})[ruta.name] = str(exc)
        versiones["modelos_sha256"][ruta.name] = firma
    return versiones


@contextmanager
def _medir(traza, etapa):
    inicio = perf_counter()
    try:
        yield
    finally:
        traza.segundos[etapa] = perf_counter() - inicio


def _motivo(exc):
    return str(exc) or type(exc).__name__


def _pendientes(informe, candidatos, previsto):
    tipos = (Clase.PRECINTO, Clase.CONTENEDOR, Clase.PATENTE)
    identificadores = [c for c in candidatos if c.clase in tipos
                       and c.validacion in (Validacion.FORMATO, Validacion.VERIFICADO)]
    objetos = {(r.objeto, c.clase) for c in identificadores for e in c.evidencias for r in e.regiones
               if r.objeto is not None}
    recortes = informe.recortes.recortes if informe and informe.recortes else ()
    tipos_detectados = set()
    for i, recorte in enumerate(recortes):
        deteccion = recorte.deteccion
        if deteccion is None:
            continue
        tipo = next((t for t in tipos if t.casefold() == deteccion.label.strip().casefold()), previsto)
        tipos_detectados.add(tipo)
        if any(objeto == i and (tipo == Clase.DESCONOCIDO or clase == tipo) for objeto, clase in objetos):
            continue
        motivo = f"Objeto detectado ({deteccion.label}) sin código válido asociado"
        if recorte.error:
            motivo = f"{motivo}. OCR: {recorte.error}"
        yield i, tipo, recorte.resultado.texto if recorte.resultado else "", recorte.limites, motivo

    if previsto in tipos_detectados or (previsto == Clase.DESCONOCIDO and tipos_detectados):
        return
    if not any(previsto == Clase.DESCONOCIDO or c.clase == previsto for c in identificadores):
        original = informe.original if informe else None
        error = (informe.error_original or informe.error_recortes) if informe else ""
        if original is None and recortes and recortes[0].deteccion is None:
            original = recortes[0].resultado
        yield None, previsto, original.texto if original else "", None, error


class CoordinadorGeneral:
    def __init__(self, *, ambito="operacion", carpeta_tecnica=None, config_ocr=None,
                 seguimiento=None, config_identificadores=None, edicion_en_paralelo=False):
        if ambito not in ("operacion", "laboratorio"):
            raise ValueError("Ámbito desconocido.")
        operacion = registros.cargar().resolve()
        tecnica = Path(carpeta_tecnica or registros.RAIZ / "Datos" / "Laboratorio").resolve()
        if ambito == "laboratorio" and (tecnica.is_relative_to(operacion) or operacion.is_relative_to(tecnica)):
            raise ValueError("Operación y Laboratorio requieren carpetas independientes.")
        self.ambito = ambito
        self.registros = MotorRegistros(tecnica if ambito == "laboratorio" else operacion, ambito=ambito)
        self.registro_tecnico = self.registros.registro_desde_principal(tecnica) if ambito == "operacion" else None
        self._config_ocr = config_ocr or ocr.cargar()
        self._seguimiento = seguimiento or load_tracking_settings()
        self._captura = load_capture_settings()
        self._identificadores = MotorIdentificadores(config_identificadores)
        self._ocr = MotorRapidOCR(self._config_ocr)
        self.detector = Detector()
        self.detector.configure(self._seguimiento)
        self._reconocimiento = CoordinadorOCR(self._ocr, detector=self.detector, preferencias_yolo=self._seguimiento)
        self._cola = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Coordinador")
        self._ediciones = (ThreadPoolExecutor(max_workers=1, thread_name_prefix="Edición operativa")
                           if edicion_en_paralelo else self._cola)
        self._cierre = None
        self._lock = Lock()
        self.video = None
        self._desconexion = None

    def conectar_video(self, camara, clave):
        if self._cierre is not None:
            raise RuntimeError("El coordinador se está cerrando.")
        if self.video or (self._desconexion and not self._desconexion.done()):
            raise RuntimeError("Hay una sesión de cámara en curso.")
        self.video = SesionVideo(camara, clave, self.detector, self._seguimiento)
        return self.video

    def desconectar_video(self):
        if self.video:
            sesion = self.video
            sesion.detener()
            self.video = None
            self._desconexion = self._enviar(sesion.cerrar)
        return self._desconexion

    def consultar_operacion(self, filtros, pendientes=None):
        def consultar():
            return (self.registros.colecciones("sesion"),
                    self.registros.listar(filtros, codigo_pendiente=pendientes))
        return self._editar(consultar)

    def inspeccion_activa(self):
        def consultar():
            return next((s["id"] for s in self.registros.colecciones("sesion") if s["fin"] is None), None)
        return self._enviar(consultar)

    def ruta_evidencia(self, relativa):
        return self.registros.ruta_evidencia(relativa)

    def detalle_lectura(self, lectura):
        return self._editar(self.registros.detalle, lectura)

    def consultar_evidencias(self, sesion):
        return self._editar(self.registros.evidencias_inspeccion, sesion)

    def evidencia_intento(self, intento, sesion=None):
        if sesion is None:
            return self._editar(self.registros.detalle_intento, intento)
        return self._editar(self.registros.evidencia_intento, intento, sesion)

    def eliminar_inspecciones(self, ids):
        return self._editar(self.registros.eliminar_inspecciones, tuple(ids))

    def eliminar_lecturas(self, ids):
        return self._editar(self.registros.eliminar_lecturas, tuple(ids))

    def lecturas_eliminables(self, ids):
        return self._editar(self.registros.lecturas_eliminables, tuple(ids))

    def asociar_lectura(self, lectura, sesion):
        return self._editar(self.registros.vincular, [lectura], "sesion", sesion)

    def asociar_lecturas(self, lecturas, sesion):
        return self._editar(self.registros.vincular, tuple(lecturas), "sesion", sesion)

    def panel_camiones(self, sesion=None):
        return self._editar(self.registros.panel_camiones, sesion)

    def inspecciones(self):
        return self._editar(self.registros.colecciones, "sesion")

    def exportar_operacion(self, ruta, ids, *, incluir_pendientes=True):
        return self._editar(self.registros.exportar_operacion, ruta, tuple(ids), incluir_pendientes=incluir_pendientes)

    def exportar_tecnico(self, ruta):
        return self._editar(self.registros.respaldar, ruta)

    def seleccionar_camion(self, ids, sesion, incluir, *, tipo=None):
        return self._editar(self.registros.seleccionar_camion, tuple(ids), sesion, incluir, tipo=tipo)

    def ingreso_manual(self, codigo, tipo, sesion, foto=None):
        return self._editar(self.registros.guardar_manual, codigo, tipo, sesion_id=sesion,
                            asociar_activa=False, foto=foto)

    def procesar_foto(self, ruta, contexto: ContextoIntento, opciones=OpcionesReconocimiento(),
                      *, fecha=None, abrir_inspeccion=False, disparo="manual", preferencias=None) -> Future[ResultadoIntento]:
        return self._enviar(self._procesar_captura, contexto, opciones, ruta=Path(ruta).absolute(), fecha=fecha,
                            abrir_inspeccion=abrir_inspeccion, disparo=disparo, preferencias=preferencias)

    def capturar(self, flujo: VideoStream, camara: CameraSettings, contexto: ContextoIntento,
                 opciones=OpcionesReconocimiento(), *, abrir_inspeccion=False, disparo="manual",
                 preferencias=None) -> Future[ResultadoIntento]:
        observacion = (self.video.observacion_objetivo() if self.video and self.registro_tecnico
                       and self.registro_tecnico.jornada else None)
        return self._enviar(self._procesar_captura, contexto, opciones, flujo=flujo, camara=camara,
                            abrir_inspeccion=abrir_inspeccion, disparo=disparo, preferencias=preferencias,
                            observacion=observacion)

    def _enviar(self, trabajo, *args, **kwargs):
        return self._encolar(self._cola, trabajo, *args, **kwargs)

    def _editar(self, trabajo, *args, **kwargs):
        return self._encolar(self._ediciones, trabajo, *args, **kwargs)

    def _encolar(self, cola, trabajo, *args, **kwargs):
        with self._lock:
            if self._cierre is not None:
                raise RuntimeError("El coordinador se está cerrando.")
            return cola.submit(trabajo, *args, **kwargs)

    def iniciar_inspeccion(self, nombre):
        return self._enviar(self.registros.iniciar_sesion, nombre)

    def finalizar_inspeccion(self, id_):
        def finalizar():
            self.registros.finalizar_sesion(id_)
            if self.registro_tecnico and self.registro_tecnico.jornada:
                # La lectura operativa ya está confirmada. El error de entrega queda en el estado técnico.
                try:
                    self.registro_tecnico.reintentar()
                except Exception:
                    pass
        return self._transicion(finalizar)

    def _transicion(self, accion):
        """Delimita capturas y ediciones aceptadas antes y después del cambio de estado."""
        if self._ediciones is self._cola:
            return self._enviar(accion)
        with self._lock:
            if self._cierre is not None:
                raise RuntimeError("El coordinador se está cerrando.")
            ediciones = self._ediciones.submit(lambda: None)
            def cambiar():
                ediciones.result()
                return accion()
            futuro = self._cola.submit(cambiar)
            self._ediciones.submit(futuro.exception)
            return futuro

    def jornadas_compatibles(self):
        return self._enviar(self._registro_operativo().compatibles)

    def _registro_operativo(self):
        if self.registro_tecnico is None:
            raise ValueError("El registro técnico de Principal requiere un coordinador operativo.")
        return self.registro_tecnico

    def iniciar_registro_tecnico(self, *, nombre=None, jornada=None):
        registro = self._registro_operativo()
        return self._transicion(lambda: registro.iniciar(
            nombre=nombre, jornada=jornada, entorno=self.entorno_evaluacion()))

    def finalizar_registro_tecnico(self):
        return self._transicion(self._registro_operativo().finalizar)

    def consultar_reapertura_tecnica(self):
        return self._editar(self._registro_operativo().vinculacion_disponible)

    def historial_inspecciones(self):
        def consultar():
            sesiones, grupos = self.registros.panel_camiones()
            return sesiones, grupos, *self.registro_tecnico.inspecciones_vinculadas()
        return self._editar(consultar)

    def consultar_cierre_tecnico(self):
        return self._editar(self._registro_operativo().cierre_solicitado)

    def recuperar_registro_tecnico(self):
        return self._transicion(self._registro_operativo().recuperar)

    def registrar_pendiente(self, intento_id, tipo, motivo):
        return self._enviar(self.registros.guardar_pendiente, tipo, motivo, intento_id=intento_id)

    def completar_pendiente(self, lectura_id, codigo, *, tipo=None, motivo=""):
        return self._enviar(self.registros.completar_pendiente, lectura_id, codigo, tipo=tipo, motivo=motivo)

    def agregar_manual(self, intento_id, codigo, tipo):
        return self._editar(self.registros.guardar_manual, codigo, tipo, intento_id=intento_id)

    def corregir(self, lectura_id, codigo, tipo, motivo="", *, incluir_en_camion=False):
        return self._editar(self.registros.corregir, lectura_id, codigo, tipo, motivo,
                            incluir_en_camion=incluir_en_camion)

    def registrar_referencia(self, referencia: ReferenciaVerificada):
        return self._enviar(self.registros.registrar_referencia, referencia)

    def detalle_intento(self, intento_id):
        return self._enviar(self.registros.detalle_intento, intento_id)

    def leer_recorte(self, intento_id, indice):
        """Recupera los píxeles BGR del recorte incluso si su reconocimiento falló."""
        return self._enviar(self._leer_recorte, intento_id, indice)

    def _leer_recorte(self, intento_id, indice):
        detalle = self.registros.detalle_intento(intento_id)
        procesamiento = detalle["traza"]["procesamiento"] or {}
        recortes = (procesamiento.get("recortes") or {}).get("recortes", ())
        if type(indice) is not int or not 0 <= indice < len(recortes):
            raise ValueError("El intento carece de ese recorte.")
        x, y, derecha, abajo = recortes[indice]["limites"]
        foto = leer(self.registros.ruta_evidencia(detalle["foto"]))
        return foto[y:abajo, x:derecha].copy()

    def cerrar(self):
        """Drena los trabajos aceptados y libera el detector fuera del hilo de la interfaz."""
        self.desconectar_video()
        with self._lock:
            if self._cierre is None:
                self._cierre = Future()
                self._cierre.set_running_or_notify_cancel()
                self._cola.submit(self._liberar)
            return self._cierre

    def _liberar(self):
        try:
            if self._ediciones is not self._cola:
                self._ediciones.submit(lambda: None).result()
            if self.registro_tecnico and self.registro_tecnico.en_memoria:
                with self._lock:
                    futuro, self._cierre = self._cierre, None
                futuro.set_exception(RuntimeError("Hay registros técnicos guardados únicamente en memoria."))
                return
            self._cola.shutdown(wait=False)
            if self._ediciones is not self._cola:
                self._ediciones.shutdown(wait=True)
            self.detector.close()
            self._reconocimiento.cerrar()
            self._reconocimiento = self._ocr = None
            if self.registro_tecnico:
                self.registro_tecnico.cerrar()
        except Exception as exc:
            self._cierre.set_exception(exc)
        else:
            self._cierre.set_result(None)

    def _configuracion(self, opciones):
        metodo = "Original + recortes YOLO" if opciones.metodo == RECORTES else opciones.metodo
        return dict(ambito=self.ambito, metodo=metodo, ajustes=asdict(opciones.ajustes),
                    automatica=opciones.automatica, captura=asdict(opciones.captura or self._captura),
                    ocr=asdict(self._config_ocr), seguimiento=asdict(self._seguimiento),
                    identificadores=asdict(self._identificadores.config))

    def _versiones_modelos(self, opciones):
        modelos = [self._ocr.modelos / Path(recurso).name for recurso in RECURSOS]
        if opciones.metodo != ORIGINAL:
            modelos.append(MODEL_PATH)
        return _versiones(modelos, tecnicas=self.ambito == "laboratorio" or bool(
            self.registro_tecnico and self.registro_tecnico.jornada))

    def entorno_evaluacion(self, opciones=OpcionesReconocimiento()):
        hardware = dict(arquitectura=platform.machine() or None, procesador=platform.processor() or None,
                        cpu_logicas=os.cpu_count(), gpu_cuda=None)
        versiones = self._versiones_modelos(opciones)
        try:
            import torch
            versiones["runtime_cuda"] = torch.version.cuda
            hardware["gpu_cuda"] = [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]
        except Exception as exc:
            hardware["error_consulta_cuda"] = _motivo(exc)
        return dict(configuracion=self._configuracion(opciones), versiones=versiones, hardware=hardware)

    def _procesar_captura(self, *args, **kwargs):
        if self.registro_tecnico:
            with self.registro_tecnico.captura():
                return self._procesar(*args, **kwargs)
        return self._procesar(*args, **kwargs)

    def _procesar(self, contexto, opciones, *, ruta=None, fecha=None, flujo=None, camara=None, abrir_inspeccion=False,
                  disparo="manual", preferencias=None, observacion=None):
        inicio = perf_counter()
        captura = opciones.captura or self._captura
        integrado = opciones.metodo == RECORTES
        configuracion = self._configuracion(opciones)
        configuracion["tipo_previsto"] = contexto.tipo_previsto
        if camara is not None:
            configuracion["camara"] = asdict(camara)
        if self.registro_tecnico and self.registro_tecnico.jornada:
            entrada = (EntradaEvaluacion(Fuente.FOTO, str(ruta)) if ruta is not None else
                       EntradaEvaluacion(Fuente.CAMARA, camara.host, observacion_seguimiento=observacion))
            configuracion["entrada_principal"] = dict(asdict(entrada), aplicacion="Principal", disparo=disparo,
                serie_provisional=contexto.objetivo_id, jornada_operativa=contexto.jornada_id,
                preferencias=preferencias)
        traza = TrazaIntento(configuracion)
        fuente = str(ruta) if ruta is not None else "cámara"
        intento, sesion = self.registros.iniciar_intento(contexto, fuente, traza, abrir_inspeccion=abrir_inspeccion)
        original = numero = informe = None
        lecturas, pendientes = [], []
        try:
            traza.versiones = self._versiones_modelos(opciones)
        except Exception as exc:
            traza.incidencias.append(Incidencia("versiones", _motivo(exc)))
        etapa = "adquisición"
        try:
            with _medir(traza, etapa):
                original, numero = self._adquirir(intento, traza, ruta, fecha, flujo, camara)
            etapa = "reconocimiento"
            with _medir(traza, etapa):
                if integrado:
                    informe = self._reconocimiento.procesar_integrado(
                        original, opciones.ajustes, automatica=opciones.automatica, captura=captura)
                else:
                    informe = self._reconocimiento.procesar(
                        original, opciones.metodo, opciones.ajustes, automatica=opciones.automatica, captura=captura)
            relativa = original.relative_to(self.registros.carpeta).as_posix()
            if informe.recortes is not None:
                recortes = tuple(replace(r, archivo=relativa) for r in informe.recortes.recortes)
                informe = replace(informe, recortes=replace(informe.recortes, recortes=recortes))
            traza.procesamiento = asdict(informe)
            self._incidencias_ocr(traza, informe)
            self._dispositivo_ocr(traza, informe)
            etapa = "clasificación"
            with _medir(traza, etapa):
                traza.candidatos = self._clasificar(informe, traza, archivo=relativa,
                                                    grados=None if opciones.automatica else opciones.ajustes.grados)
        except Exception as exc:
            traza.incidencias.append(Incidencia(etapa, _motivo(exc)))

        if original is not None:
            try:
                with _medir(traza, "registro"):
                    self._registrar(intento, contexto, informe, traza, lecturas, pendientes)
            except Exception as exc:
                traza.incidencias.append(Incidencia("registro", _motivo(exc)))
        traza.segundos["total"] = perf_counter() - inicio
        try:
            estado = "con incidencias" if traza.incidencias else "finalizado"
            self.registros.guardar_traza(intento, traza, estado)
        except Exception as exc:
            traza.incidencias.append(Incidencia("guardar traza final", _motivo(exc)))
        return ResultadoIntento(intento, sesion, numero, tuple(lecturas), tuple(pendientes), traza)

    def _adquirir(self, intento, traza, ruta, fecha, flujo, camara):
        if ruta is not None:
            traza.configuracion["origen_fecha"] = "aportada" if fecha else "ingreso"
            fecha = fecha or datetime.now().astimezone()
            original, numero = self.registros.archivar_foto_intento(intento, ruta, fecha, traza=traza,
                                                                    origen_fecha=traza.configuracion["origen_fecha"])
        else:
            with _medir(traza, "captura_camara"):
                foto = capture_photo(flujo, camara)
            fecha = foto.acquired_at
            traza.configuracion.update(canal_efectivo=foto.channel, origen_fecha="captura")
            if self.ambito == "laboratorio" or "entrada_principal" in traza.configuracion:
                traza.configuracion.update(resolucion=foto.resolution, canales=foto.pixels.shape[2],
                                           fps=None)
                try:
                    vista = flujo.snapshot()
                    if vista.channel == foto.channel:
                        traza.configuracion["fps"] = vista.fps
                        traza.configuracion["decodificador_efectivo"] = vista.device
                except Exception as exc:
                    traza.incidencias.append(Incidencia("metadatos del flujo", _motivo(exc)))
            with TemporaryDirectory() as temporal:
                ruta = Path(temporal) / "captura.jpg"
                save_original(foto, ruta)
                original, numero = self.registros.archivar_foto_intento(intento, ruta, fecha, traza=traza)
        return original, numero

    @staticmethod
    def _dispositivo_ocr(traza, informe):
        torch = sys.modules.get("torch")
        if torch is None:
            return
        try:
            traza.versiones["runtime_cuda"] = torch.version.cuda
            for resultado in (informe.original, informe.recortes):
                if resultado and resultado.dispositivo.startswith("cuda"):
                    traza.versiones["gpu_ocr"] = torch.cuda.get_device_name(resultado.dispositivo)
                    break
        except Exception as exc:
            traza.incidencias.append(Incidencia("dispositivo OCR", _motivo(exc)))

    def _clasificar(self, informe, traza, **origen):
        try:
            return self._identificadores.analizar_ocr(informe, **origen)
        except Exception as exc:
            if informe.recortes is None:
                raise
            traza.incidencias.append(Incidencia("clasificación conjunta", _motivo(exc)))
        # Aislar la entrada defectuosa conservando los índices y cajas del marco original.
        vacios = [replace(r, resultado=None) for r in informe.recortes.recortes]
        candidatos = []
        for i in [None, *range(len(vacios))]:
            recortes = vacios.copy()
            if i is not None:
                recortes[i] = informe.recortes.recortes[i]
            parcial = replace(informe, original=informe.original if i is None else None,
                              recortes=replace(informe.recortes, recortes=tuple(recortes)))
            try:
                candidatos.extend(self._identificadores.analizar_ocr(parcial, **origen))
            except Exception as exc:
                traza.incidencias.append(Incidencia("clasificación", _motivo(exc), i))
        return tuple(candidatos)

    @staticmethod
    def _incidencias_ocr(traza, informe):
        for etapa, motivo in (("original", informe.error_original), ("recortes", informe.error_recortes)):
            if motivo:
                traza.incidencias.append(Incidencia(etapa, motivo))
        resultados = [(None, informe.original)]
        if informe.recortes:
            for i, recorte in enumerate(informe.recortes.recortes):
                if recorte.error:
                    traza.incidencias.append(Incidencia("OCR", recorte.error, i))
                if recorte.resultado is not informe.original:
                    resultados.append((i, recorte.resultado))
        for indice, resultado in resultados:
            for giro in getattr(resultado, "orientaciones", ()):
                if giro.error:
                    traza.incidencias.append(Incidencia(f"OCR {giro.grados}°", giro.error, indice))

    def _registrar(self, intento, contexto, informe, traza, lecturas, pendientes):
        # Conservar la salida automática incluso si una de las altas siguientes falla.
        try:
            self.registros.guardar_traza(intento, traza, "en curso")
        except Exception as exc:
            traza.incidencias.append(Incidencia("guardar traza", _motivo(exc)))
        for i, candidato in enumerate(traza.candidatos):
            try:
                ids = self.registros.guardar_resultados((candidato,), carpeta_fuentes=self.registros.carpeta,
                                                        intento_id=intento, indice_inicial=i)
                lecturas.extend(ids)
            except Exception as exc:
                traza.incidencias.append(Incidencia(f"guardar candidato {i}", _motivo(exc)))
        for i, tipo, texto, limites, error in _pendientes(informe, traza.candidatos, contexto.tipo_previsto):
            errores = (incidencia.motivo for incidencia in traza.incidencias
                       if incidencia.etapa in ("clasificación", "reconocimiento") and incidencia.recorte in (None, i))
            motivo = error or next(errores, "Sin identificador reconocido del tipo previsto")
            traza.incidencias.append(Incidencia("identificación pendiente", motivo, i))
            try:
                id_ = self.registros.guardar_pendiente(tipo, motivo, texto_original=texto, intento_id=intento,
                                                       indice_recorte=i, limites=limites)
                pendientes.append(id_)
            except Exception as exc:
                traza.incidencias.append(Incidencia("guardar pendiente", _motivo(exc), i))
