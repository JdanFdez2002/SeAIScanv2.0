"""Servicio común de Principal y Laboratorio. La cámara pertenece a la sesión de vídeo."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from functools import lru_cache
from hashlib import file_digest
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter

from Camara.rtsp import VideoStream
from Captura.motor import capture_photo, save_original
from Compartido.identificadores import Clase, Validacion
from Compartido.integracion import ContextoIntento, Incidencia, ReferenciaVerificada, ResultadoIntento, TrazaIntento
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


def _versiones(rutas):
    versiones = {"Python": platform.python_version(), "plataforma": platform.platform(), "modelos_sha256": {}}
    for paquete in ("SeAIScan", "rapidocr", "torch", "torchvision", "ultralytics",
                    "ultralytics-opencv-headless", "opencv-python-headless", "numpy", "av"):
        try:
            versiones[paquete] = version(paquete)
        except PackageNotFoundError:
            continue
    for ruta in rutas:
        try:
            info = ruta.stat()
            firma = _firma(ruta, info.st_size, info.st_mtime_ns)
        except OSError as exc:
            firma = f"No disponible: {exc}"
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
    identificadores = [c for c in candidatos
                       if c.clase not in (Clase.ADICIONAL, Clase.DESCONOCIDO)
                       and c.validacion not in (Validacion.INCOMPLETO, Validacion.INCORRECTO)]
    recortes = informe.recortes.recortes if informe and informe.recortes else ()
    reconoce_tipo_previsto = any(previsto == Clase.DESCONOCIDO or c.clase == previsto
                                for c in identificadores)
    if not recortes:
        if not reconoce_tipo_previsto:
            original = informe.original if informe else None
            error = (informe.error_original or informe.error_recortes) if informe else ""
            yield None, previsto, original.texto if original else "", None, error
        return
    objetos = {(r.objeto, c.clase) for c in identificadores for e in c.evidencias for r in e.regiones
               if r.objeto is not None}
    for i, recorte in enumerate(recortes):
        tipo = previsto
        deteccion = recorte.deteccion
        if deteccion is None:
            if reconoce_tipo_previsto:
                continue
        else:
            if deteccion.label in Clase:
                tipo = Clase(deteccion.label)
            if any(objeto == i and (tipo == Clase.DESCONOCIDO or clase == tipo)
                   for objeto, clase in objetos):
                continue
        yield i, tipo, recorte.resultado.texto if recorte.resultado else "", recorte.limites, recorte.error


class CoordinadorGeneral:
    def __init__(self, *, ambito="operacion", carpeta_tecnica=None, config_ocr=None,
                 seguimiento=None, config_identificadores=None):
        if ambito not in ("operacion", "laboratorio"):
            raise ValueError("Ámbito desconocido.")
        operacion = registros.cargar().resolve()
        tecnica = Path(carpeta_tecnica or registros.RAIZ / "Datos" / "Laboratorio").resolve()
        if operacion == tecnica:
            raise ValueError("Operación y Laboratorio requieren carpetas independientes.")
        self.ambito = ambito
        self.registros = MotorRegistros(tecnica if ambito == "laboratorio" else operacion, ambito=ambito)
        self._config_ocr = config_ocr or ocr.cargar()
        self._seguimiento = seguimiento or load_tracking_settings()
        self._captura = load_capture_settings()
        self._identificadores = MotorIdentificadores(config_identificadores)
        self._ocr = MotorRapidOCR(self._config_ocr)
        self.detector = Detector()
        self.detector.configure(self._seguimiento)
        self._reconocimiento = CoordinadorOCR(self._ocr, detector=self.detector, preferencias_yolo=self._seguimiento)
        self._cola = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Coordinador")
        self._cierre = None
        self._lock = Lock()

    def procesar_foto(self, ruta, contexto: ContextoIntento, opciones=OpcionesReconocimiento(),
                      *, fecha=None) -> Future[ResultadoIntento]:
        return self._enviar(self._procesar, contexto, opciones, ruta=Path(ruta).absolute(), fecha=fecha)

    def capturar(self, flujo: VideoStream, camara: CameraSettings, contexto: ContextoIntento,
                 opciones=OpcionesReconocimiento()) -> Future[ResultadoIntento]:
        return self._enviar(self._procesar, contexto, opciones, flujo=flujo, camara=camara)

    def _enviar(self, trabajo, *args, **kwargs):
        with self._lock:
            if self._cierre is not None:
                raise RuntimeError("El coordinador se está cerrando.")
            return self._cola.submit(trabajo, *args, **kwargs)

    def iniciar_inspeccion(self, nombre):
        return self._enviar(self.registros.iniciar_sesion, nombre)

    def finalizar_inspeccion(self, id_):
        return self._enviar(self.registros.finalizar_sesion, id_)

    def registrar_pendiente(self, intento_id, tipo, motivo):
        return self._enviar(self.registros.guardar_pendiente, tipo, motivo, intento_id=intento_id)

    def completar_pendiente(self, lectura_id, codigo, *, tipo=None, motivo="Ingreso manual del código"):
        return self._enviar(self.registros.completar_pendiente, lectura_id, codigo, tipo=tipo, motivo=motivo)

    def agregar_manual(self, intento_id, codigo, tipo):
        return self._enviar(self.registros.guardar_manual, codigo, tipo, intento_id=intento_id)

    def corregir(self, lectura_id, codigo, tipo, motivo):
        return self._enviar(self.registros.corregir, lectura_id, codigo, tipo, motivo)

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
        with self._lock:
            if self._cierre is None:
                self._cierre = Future()
                self._cierre.set_running_or_notify_cancel()
                self._cola.submit(self._liberar)
                self._cola.shutdown(wait=False)
            return self._cierre

    def _liberar(self):
        try:
            self.detector.close()
            self._reconocimiento.cerrar()
            self._reconocimiento = self._ocr = None
        except Exception as exc:
            self._cierre.set_exception(exc)
        else:
            self._cierre.set_result(None)

    def _procesar(self, contexto, opciones, *, ruta=None, fecha=None, flujo=None, camara=None):
        inicio = perf_counter()
        captura = opciones.captura or self._captura
        configuracion = dict(ambito=self.ambito, metodo=opciones.metodo, ajustes=asdict(opciones.ajustes),
                             automatica=opciones.automatica, captura=asdict(captura),
                             ocr=asdict(self._config_ocr), seguimiento=asdict(self._seguimiento),
                             identificadores=asdict(self._identificadores.config),
                             tipo_previsto=contexto.tipo_previsto)
        if camara is not None:
            configuracion["camara"] = asdict(camara)
        traza = TrazaIntento(configuracion)
        fuente = str(ruta) if ruta is not None else "cámara"
        intento, sesion = self.registros.iniciar_intento(contexto, fuente, traza)
        original = numero = informe = None
        lecturas, pendientes = [], []
        modelos = [self._ocr.modelos / Path(recurso).name for recurso in RECURSOS]
        if opciones.metodo != ORIGINAL:
            modelos.append(MODEL_PATH)
        try:
            traza.versiones = _versiones(modelos)
        except Exception as exc:
            traza.incidencias.append(Incidencia("versiones", _motivo(exc)))
        etapa = "adquisición"
        try:
            with _medir(traza, etapa):
                original, numero = self._adquirir(intento, traza, ruta, fecha, flujo, camara)
            etapa = "reconocimiento"
            with _medir(traza, etapa):
                informe = self._reconocimiento.procesar(original, opciones.metodo, opciones.ajustes,
                                                        automatica=opciones.automatica, captura=captura)
                if opciones.metodo == RECORTES and informe.error_recortes and informe.recortes is None:
                    respaldo = self._reconocimiento.procesar(original, ORIGINAL, opciones.ajustes,
                                                             automatica=opciones.automatica)
                    informe = replace(informe, original=respaldo.original, error_original=respaldo.error_original,
                                      respaldo=True, segundos_ocr=respaldo.segundos_ocr,
                                      segundos_total=informe.segundos_total + respaldo.segundos_total)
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
            original, numero = self.registros.archivar_foto_intento(intento, ruta, fecha,
                                                                    origen_fecha=traza.configuracion["origen_fecha"])
        else:
            with _medir(traza, "captura_camara"):
                foto = capture_photo(flujo, camara)
            fecha = foto.acquired_at
            traza.configuracion.update(canal_efectivo=foto.channel, origen_fecha="captura")
            with TemporaryDirectory() as temporal:
                ruta = Path(temporal) / "captura.jpg"
                save_original(foto, ruta)
                original, numero = self.registros.archivar_foto_intento(intento, ruta, fecha)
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
