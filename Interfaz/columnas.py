"""Distribución proporcional de columnas interactivas en tablas y árboles."""
from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QHeaderView


class Columnas(QObject):
    def __init__(self, vista, encabezado, *, identificadores=(), preferencias=None, clave="", conservar_anchos=False):
        super().__init__(vista)
        self.vista = vista
        self.encabezado = encabezado
        self.identificadores = identificadores
        self.preferencias = preferencias
        self.clave = clave
        self.manuales = (preferencias.value(clave) or {}) if preferencias is not None else {}
        self.contexto = ""
        if conservar_anchos and not preferencias.contains(clave):
            ultima = encabezado.logicalIndex(encabezado.count() - 1) if encabezado.stretchLastSection() else -1
            self.manuales[""] = {
                str(i): encabezado.sectionSize(i) for i in range(encabezado.count())
                if i != ultima and not encabezado.isSectionHidden(i)
                and encabezado.sectionSize(i) != encabezado.defaultSectionSize()
            }
            preferencias.setValue(clave, self.manuales)
        self.ajustando = True
        encabezado.setStretchLastSection(False)
        encabezado.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.ajustando = False
        self.temporizador = QTimer(self)
        self.temporizador.setSingleShot(True)
        self.temporizador.timeout.connect(self.distribuir)
        vista.viewport().installEventFilter(self)
        encabezado.sectionResized.connect(self.redimensionada)
        self.programar()

    def eventFilter(self, objeto, evento):
        if evento.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.programar()
        return super().eventFilter(objeto, evento)

    def programar(self):
        self.temporizador.start(0)

    def redimensionada(self, columna, anterior, ancho):
        if self.ajustando or self.encabezado.isSectionHidden(columna):
            return
        self.manuales.setdefault(self.contexto, {})[str(columna)] = ancho
        if self.preferencias is not None:
            self.preferencias.setValue(self.clave, self.manuales)

    def distribuir(self):
        if not self.vista.isVisible():
            return
        h = self.encabezado
        manuales = self.manuales.get(self.contexto, {})
        bases = {}
        for columna in range(h.count()):
            if h.isSectionHidden(columna):
                continue
            contenido = self.vista.sizeHintForColumn(columna)
            cabecera = h.sectionSizeHint(columna)
            if columna not in self.identificadores:
                contenido = min(contenido, 280)
            minimo = max(h.minimumSectionSize(), cabecera, contenido if columna in self.identificadores else 0)
            bases[columna] = max(minimo, manuales.get(str(columna), contenido))
        total = sum(bases.values())
        if not total:
            return
        sobrante = max(0, self.vista.viewport().width() - total)
        acumulado = repartido = 0
        self.ajustando = True
        try:
            for columna, base in bases.items():
                acumulado += base
                parte = sobrante * acumulado // total
                h.resizeSection(columna, base + parte - repartido)
                repartido = parte
        finally:
            self.ajustando = False
