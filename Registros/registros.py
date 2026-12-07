"""Interfaz independiente de Registros."""
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path

from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from Configuracion import registros as configuracion
from Registros import FiltrosRegistros, MotorRegistros
from Registros.dialogos import (
    Correccion, Detalle, Filtros, Manual, botones, fecha_local, imagen_local, llenar,
    seleccion, tabla, texto_historial, texto_solo,
)
from Registros.motor import ESTADOS

ERRORES = (OSError, ValueError, sqlite3.Error, KeyError, OverflowError)


class Ventana(QMainWindow):
    def __init__(self, motor):
        super().__init__()
        self.motor = motor
        self.filtros = FiltrosRegistros()
        self.setWindowTitle("SeAIScan · Registros")
        self.resize(1160, 720)
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        barra = QHBoxLayout()
        layout.addLayout(barra)
        self.boton(barra, "Ingresar lectura…", self.manual)
        self.boton(barra, "Importar JSON…", self.importar)
        self.automatica = QCheckBox("Asociar nuevas lecturas a la sesión activa")
        self.automatica.setChecked(True)
        barra.addWidget(self.automatica)
        barra.addStretch()
        self.activa = QLabel()
        barra.addWidget(self.activa)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        historial = QWidget()
        self.tabs.addTab(historial, "Lecturas")
        pagina = QVBoxLayout(historial)
        buscar = QHBoxLayout()
        pagina.addLayout(buscar)
        self.busqueda = QLineEdit()
        self.busqueda.setPlaceholderText("Buscar código, patente o contenedor")
        buscar.addWidget(self.busqueda)
        self.busqueda.returnPressed.connect(lambda: self.ejecutar(self.buscar))
        self.boton(buscar, "Buscar", self.buscar)
        self.boton(buscar, "Filtros…", self.filtrar)
        self.sin_codigo = QCheckBox("Solo códigos pendientes")
        self.sin_codigo.toggled.connect(lambda _: self.ejecutar(self.buscar))
        buscar.addWidget(self.sin_codigo)
        self.boton(buscar, "Mostrar todo", self.limpiar)
        self.resumen = QLabel()
        pagina.addWidget(self.resumen)
        self.lecturas = tabla(["ID", "Fecha y hora local", "Tipo", "Código vigente", "Texto original",
                               "Modo", "Confianza OCR", "Validación de origen", "Estado", "Sesión", "Agrupación"], True)
        pagina.addWidget(self.lecturas)
        self.lecturas.cellDoubleClicked.connect(lambda *_: self.ejecutar(self.detalle))
        operaciones = QHBoxLayout()
        pagina.addLayout(operaciones)
        self.boton(operaciones, "Ver lectura…", self.detalle)
        self.boton(operaciones, "Completar o corregir…", self.corregir)
        self.boton(operaciones, "Adjuntar imagen…", self.adjuntar)
        self.boton(operaciones, "Cambiar estado…", self.estado)
        relaciones = QPushButton("Asociaciones")
        menu = QMenu(relaciones)
        for titulo, funcion in (
            ("Crear agrupación con la selección…", self.crear_grupo),
            ("Sugerir por proximidad temporal…", self.sugerir),
            ("Vincular o reasignar a sesión…", lambda: self.vincular("sesion")),
            ("Vincular o reasignar a agrupación…", lambda: self.vincular("grupo")),
            ("Desvincular de sesión", lambda: self.vincular("sesion", desvincular=True)),
            ("Desvincular de agrupación", lambda: self.vincular("grupo", desvincular=True)),
        ):
            self.accion(menu, titulo, funcion)
        relaciones.setMenu(menu)
        operaciones.addWidget(relaciones)
        operaciones.addStretch()
        self.colecciones = {}
        for entidad, titulo in (("sesion", "Sesiones"), ("grupo", "Agrupaciones")):
            panel = QWidget()
            self.tabs.addTab(panel, titulo)
            contenedor = QVBoxLayout(panel)
            columnas = ["ID", "Nombre", "Inicio", "Cierre", "Lecturas"] if entidad == "sesion" else [
                "ID", "Nombre", "Creación", "Lecturas"]
            vista = tabla(columnas)
            self.colecciones[entidad] = vista
            contenedor.addWidget(vista)
            fila = QHBoxLayout()
            contenedor.addLayout(fila)
            if entidad == "sesion":
                for titulo_accion, funcion in (("Iniciar sesión…", self.iniciar), ("Editar…", self.editar),
                                               ("Finalizar", self.finalizar), ("Reabrir", self.reabrir)):
                    self.boton(fila, titulo_accion, funcion)
            self.boton(fila, "Ver lecturas", lambda e=entidad: self.ver_coleccion(e))
            self.boton(fila, "Historial…", lambda e=entidad: self.historial_coleccion(e))
            vista.cellDoubleClicked.connect(lambda *_, e=entidad: self.ejecutar(lambda: self.ver_coleccion(e)))
            fila.addStretch()
        archivo = self.menuBar().addMenu("Archivo")
        self.accion(archivo, "Exportar lecturas visibles a CSV…", lambda: self.exportar("csv"))
        self.accion(archivo, "Exportar lecturas visibles a JSON…", lambda: self.exportar("json"))
        self.accion(archivo, "Respaldar base y evidencias…", self.respaldar)
        self.accion(archivo, "Seleccionar carpeta de almacenamiento…", self.configurar)
        self.accion(archivo, "Actualizar vista", self.actualizar)
        self.actualizar()

    def ejecutar(self, funcion):
        try:
            funcion()
        except ERRORES as exc:
            QMessageBox.warning(self, "Registros", str(exc))

    def accion(self, menu, titulo, funcion):
        accion = QAction(titulo, menu)
        accion.triggered.connect(lambda _: self.ejecutar(funcion))
        menu.addAction(accion)

    def boton(self, fila, titulo, funcion):
        boton = QPushButton(titulo)
        boton.clicked.connect(lambda _: self.ejecutar(funcion))
        fila.addWidget(boton)

    def actualizar(self):
        self.mostrar(self.filtros)
        sesiones = self.motor.colecciones("sesion")
        grupos = self.motor.colecciones("grupo")
        llenar(self.colecciones["sesion"], [(s["id"], s["nombre"], fecha_local(s["inicio"]),
                                             fecha_local(s["fin"]) or "Activa", s["lecturas"]) for s in sesiones])
        llenar(self.colecciones["grupo"], [(g["id"], g["nombre"], fecha_local(g["creacion"]), g["lecturas"])
                                          for g in grupos])
        activa = next((s["nombre"] for s in sesiones if s["fin"] is None), None)
        self.activa.setText(f"Sesión activa · {activa}" if activa else "Sin sesión activa")
        self.statusBar().showMessage(str(self.motor.carpeta))

    def mostrar(self, filtros):
        filas = self.motor.listar(filtros, codigo_pendiente=True if self.sin_codigo.isChecked() else None)
        self.filtros = filtros
        llenar(self.lecturas, [
            (r["id"], fecha_local(r["instante"]), r["tipo"], r["codigo"] or "Pendiente", r["texto_original"], r["modo"],
             f"{r['confianza_ocr']:.3f}" if r["confianza_ocr"] is not None else "—", r["validacion"],
             r["estado"], r["sesion"], r["grupo"]) for r in filas])
        vinculadas = sum(r["sesion_id"] is not None or r["grupo_id"] is not None for r in filas)
        contexto = ""
        if filtros.sesion_id is not None:
            contexto = f"Sesión {filtros.sesion_id} · "
        elif filtros.grupo_id is not None:
            contexto = f"Agrupación {filtros.grupo_id} · "
        elif filtros != FiltrosRegistros():
            contexto = "Historial filtrado · "
        sin_codigo = sum(r["codigo_pendiente"] for r in filas)
        self.resumen.setText(f"{contexto}{len(filas)} lecturas · {vinculadas} vinculadas · "
                             f"{len(filas) - vinculadas} pendientes de asociación · {sin_codigo} sin código")

    def buscar(self):
        self.mostrar(replace(self.filtros, codigo=self.busqueda.text().strip()))

    def filtrar(self):
        dialogo = Filtros(self.filtros, self)
        if dialogo.exec():
            self.mostrar(replace(self.filtros, codigo=self.busqueda.text().strip(), **dialogo.valores()))

    def limpiar(self):
        self.busqueda.clear()
        self.sin_codigo.setChecked(False)
        self.mostrar(FiltrosRegistros())

    def ids(self, entidad="lectura", *, uno=False):
        vista = self.lecturas if entidad == "lectura" else self.colecciones[entidad]
        ids = seleccion(vista)
        if not ids or (uno and len(ids) != 1):
            raise ValueError("Seleccione una fila." if uno else "Seleccione una o más lecturas.")
        return ids[0] if uno else ids

    def manual(self):
        dialogo = Manual(self)
        if dialogo.exec():
            guardar = self.motor.guardar_pendiente if dialogo.pendiente.isChecked() else self.motor.guardar_manual
            id_ = guardar(**dialogo.valores(), asociar_activa=self.automatica.isChecked())
            self.actualizar()
            self.statusBar().showMessage(f"Lectura {id_} guardada.")

    def importar(self):
        ruta = QFileDialog.getOpenFileName(self, "Importar resultados de Identificadores", "", "JSON (*.json)")[0]
        if ruta:
            ids = self.motor.importar_json(ruta, asociar_activa=self.automatica.isChecked())
            self.actualizar()
            self.statusBar().showMessage(f"{len(ids)} lecturas del informe en el historial.")

    def detalle(self):
        lectura = self.motor.detalle(self.ids(uno=True))
        Detalle(self.motor, lectura, self).exec()

    def corregir(self):
        id_ = self.ids(uno=True)
        lectura = self.motor.detalle(id_)
        dialogo = Correccion(lectura, self)
        if dialogo.exec():
            codigo, tipo, motivo = dialogo.codigo.text(), dialogo.tipo.currentText(), dialogo.motivo.text()
            if lectura["codigo_pendiente"]:
                self.motor.completar_pendiente(id_, codigo, tipo=tipo, motivo=motivo)
            else:
                self.motor.corregir(id_, codigo, tipo, motivo)
            self.actualizar()

    def adjuntar(self):
        id_ = self.ids(uno=True)
        rol, ok = QInputDialog.getItem(self, "Adjuntar evidencia", "Tipo de imagen", ["original", "recorte"], 0, False)
        if ok and (ruta := imagen_local(self)):
            self.motor.adjuntar(id_, rol, ruta)
            self.actualizar()

    def estado(self):
        ids = self.ids()
        estado, ok = QInputDialog.getItem(self, "Estado de lecturas", f"Estado para {len(ids)} lecturas",
                                          list(ESTADOS), 0, False)
        if ok:
            self.motor.cambiar_estado(ids, estado)
            self.actualizar()

    def crear_grupo(self, ids=None):
        ids = self.ids() if ids is None else ids
        nombre, ok = QInputDialog.getText(self, "Crear agrupación", f"Nombre para la agrupación de {len(ids)} lecturas")
        if ok:
            self.motor.crear_grupo(nombre, ids)
            self.actualizar()

    def vincular(self, entidad, desvincular=False):
        ids = self.ids()
        destino = None
        if not desvincular:
            filas = self.motor.colecciones(entidad)
            if not filas:
                raise ValueError("Primero cree una sesión o agrupación de destino.")
            opciones = {f"{r['id']} · {r['nombre']}": r["id"] for r in filas}
            opcion, ok = QInputDialog.getItem(self, "Asociar lecturas", f"Destino para {len(ids)} lecturas",
                                              list(opciones), 0, False)
            if not ok:
                return
            destino = opciones[opcion]
        self.motor.vincular(ids, entidad, destino)
        self.actualizar()

    def sugerir(self):
        id_ = self.ids(uno=True)
        minutos, ok = QInputDialog.getInt(self, "Proximidad temporal", "Minutos antes y después", 5, 0, 525600)
        if not ok:
            return
        filas = self.motor.sugerir(id_, minutos)
        if not filas:
            QMessageBox.information(self, "Sugerencias", "No hay lecturas vigentes sin agrupación en ese intervalo.")
            return
        ancla = self.motor.detalle(id_)
        dialogo = QDialog(self)
        dialogo.setWindowTitle(f"Sugerencias para la lectura {id_} · {ancla['codigo']}")
        dialogo.resize(800, 430)
        layout = QVBoxLayout(dialogo)
        layout.addWidget(QLabel("Seleccione las lecturas que corresponden a la misma inspección."))
        vista = tabla(["ID", "Fecha y hora", "Origen de fecha", "Código", "Tipo", "Sesión"], True)
        llenar(vista, [(r["id"], fecha_local(r["instante"]), r["origen_fecha"], r["codigo"], r["tipo"], r["sesion"])
                       for r in filas])
        layout.addWidget(vista)
        grupo = ancla["grupo_id"]
        layout.addWidget(botones(dialogo, f"Vincular a la agrupación {grupo}" if grupo else "Crear agrupación…"))
        if dialogo.exec():
            elegidas = seleccion(vista)
            if not elegidas:
                raise ValueError("Seleccione al menos una sugerencia.")
            if grupo is None:
                self.crear_grupo([id_, *elegidas])
            else:
                self.motor.vincular(elegidas, "grupo", grupo)
                self.actualizar()

    def iniciar(self):
        nombre, ok = QInputDialog.getText(self, "Iniciar sesión", "Nombre de la inspección")
        if ok:
            self.motor.iniciar_sesion(nombre)
            self.actualizar()

    def editar(self):
        id_ = self.ids("sesion", uno=True)
        vista = self.colecciones["sesion"]
        nombre, ok = QInputDialog.getText(self, "Editar sesión", "Nombre", text=vista.item(vista.currentRow(), 1).text())
        if ok:
            self.motor.editar_sesion(id_, nombre)
            self.actualizar()

    def finalizar(self):
        self.motor.finalizar_sesion(self.ids("sesion", uno=True))
        self.actualizar()

    def reabrir(self):
        self.motor.reabrir_sesion(self.ids("sesion", uno=True))
        self.actualizar()

    def ver_coleccion(self, entidad):
        id_ = self.ids(entidad, uno=True)
        self.busqueda.clear()
        self.mostrar(FiltrosRegistros(**{f"{entidad}_id": id_}))
        self.tabs.setCurrentIndex(0)

    def historial_coleccion(self, entidad):
        id_ = self.ids(entidad, uno=True)
        dialogo = QDialog(self)
        dialogo.setWindowTitle(f"Historial · {id_}")
        dialogo.resize(640, 440)
        layout = QVBoxLayout(dialogo)
        layout.addWidget(texto_solo(texto_historial(self.motor.historial_coleccion(entidad, id_))))
        dialogo.exec()

    def salida(self, titulo, nombre, extension):
        ruta = QFileDialog.getSaveFileName(self, titulo, str(self.motor.carpeta / nombre),
                                           f"{extension.upper()} (*.{extension})")[0]
        if ruta and Path(ruta).suffix.lower() != f".{extension}":
            raise ValueError(f"Use la extensión .{extension}.")
        return ruta

    def exportar(self, formato):
        ruta = self.salida("Exportar historial visible", f"lecturas.registros.{formato}", formato)
        if ruta:
            cantidad = self.motor.exportar(ruta, self.filtros,
                                          codigo_pendiente=True if self.sin_codigo.isChecked() else None)
            self.statusBar().showMessage(f"{cantidad} lecturas exportadas a {ruta}")

    def respaldar(self):
        ruta = self.salida("Respaldar base y evidencias", "respaldo.registros.zip", "zip")
        if ruta:
            self.motor.respaldar(ruta)
            self.statusBar().showMessage(f"Respaldo guardado en {ruta}")

    def configurar(self):
        ruta = QFileDialog.getExistingDirectory(self, "Abrir o crear almacén de Registros", str(self.motor.carpeta))
        if ruta:
            nuevo = MotorRegistros(ruta)
            configuracion.guardar(nuevo.carpeta)
            self.motor = nuevo
            self.filtros = FiltrosRegistros()
            self.busqueda.clear()
            self.actualizar()


def main():
    app = QApplication(sys.argv)
    try:
        ventana = Ventana(MotorRegistros())
    except ERRORES as exc:
        QMessageBox.critical(None, "Abrir Registros", str(exc))
        return 1
    ventana.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
