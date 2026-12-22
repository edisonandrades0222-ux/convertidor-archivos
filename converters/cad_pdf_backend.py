"""
Salida PDF para planos CAD grandes. Dibuja lo mismo que el backend PyMuPDF de ezdxf,
pero escribe el contenido de la página directamente: varias veces más rápido en planos
con decenas de miles de líneas.
"""
from ezdxf.addons.drawing.pymupdf import PyMuPdfBackend, PyMuPdfRenderBackend, alpha_to_opacity
from ezdxf.path import Command


def _trazado(path, cerrar):
    ini = path.start
    x0, y0 = ini.x, ini.y
    ops = [f"{x0:.2f} {y0:.2f} m"]
    for c in path.commands():
        e = c.end
        x, y = e.x, e.y
        if c.type == Command.MOVE_TO:
            ops.append(f"h\n{x:.2f} {y:.2f} m" if cerrar else f"{x:.2f} {y:.2f} m")
        elif c.type == Command.LINE_TO:
            ops.append(f"{x:.2f} {y:.2f} l")
        elif c.type == Command.CURVE3_TO:
            k = c.ctrl
            ops.append(f"{x0 + (k.x - x0) * 2 / 3:.2f} {y0 + (k.y - y0) * 2 / 3:.2f} "
                       f"{x + (k.x - x) * 2 / 3:.2f} {y + (k.y - y) * 2 / 3:.2f} {x:.2f} {y:.2f} c")
        else:
            a, b = c.ctrl1, c.ctrl2
            ops.append(f"{a.x:.2f} {a.y:.2f} {b.x:.2f} {b.y:.2f} {x:.2f} {y:.2f} c")
        x0, y0 = x, y
    if cerrar:
        ops.append("h")
    return "\n".join(ops)


class _Escritor(PyMuPdfRenderBackend):
    def __init__(self, page, settings):
        super().__init__(page, settings)
        self._ops = []
        self._estado = {}
        self._imagenes = []

    def _fijar(self, clave, valor):
        if self._estado.get(clave) != valor:
            self._estado[clave] = valor
            self._ops.append(valor)

    def _color(self, properties):
        # La transparencia se resuelve mezclando con el blanco de la hoja
        op = alpha_to_opacity(properties.color[7:9])
        return " ".join(f"{1 - (1 - c) * op:.3f}" for c in self.resolve_color(properties.color))

    def _linea(self, properties, trazos):
        self._fijar("RG", f"{self._color(properties)} RG")
        self._fijar("w", f"{self.resolve_stroke_width(properties.lineweight):.3f} w")
        self._ops.append(trazos)
        self._ops.append("S")

    def _relleno(self, properties, trazos):
        self._fijar("rg", f"{self._color(properties)} rg")
        self._ops.append(trazos)
        self._ops.append("f*")

    def draw_point(self, pos, properties):
        self.draw_line(pos, pos, properties)

    def draw_line(self, start, end, properties):
        self._linea(properties, f"{start.x:.2f} {start.y:.2f} m {end.x:.2f} {end.y:.2f} l")

    def draw_solid_lines(self, lines, properties):
        t = "\n".join(f"{a.x:.2f} {a.y:.2f} m {b.x:.2f} {b.y:.2f} l" for a, b in lines)
        if t:
            self._linea(properties, t)

    def draw_path(self, path, properties):
        if len(path):
            self._linea(properties, _trazado(path, False))

    def draw_filled_paths(self, paths, properties):
        t = "\n".join(_trazado(p, True) for p in paths if len(p))
        if t:
            self._relleno(properties, t)

    def draw_filled_polygon(self, points, properties):
        v = points.vertices()
        if len(v) >= 3:
            self._relleno(properties, f"{v[0].x:.2f} {v[0].y:.2f} m\n"
                          + "\n".join(f"{p.x:.2f} {p.y:.2f} l" for p in v[1:]) + "\nh")

    def draw_image(self, image_data, properties):
        super().draw_image(image_data, properties)  # quedan debajo de las líneas

    def finalize(self):
        super().finalize()
        cuerpo = "\n".join(["q", f"1 0 0 -1 0 {self.page.rect.height:.3f} cm", "1 J 1 j"] + self._ops + ["Q"])
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, "<<>>")
        self.doc.update_stream(xref, cuerpo.encode("ascii"))
        previos = [f"{x} 0 R" for x in self.page.get_contents()]
        self.doc.xref_set_key(self.page.xref, "Contents", "[" + " ".join(previos + [f"{xref} 0 R"]) + "]")

    def get_pdf_bytes(self):
        return self.doc.tobytes(deflate=True)


class PdfRapidoBackend(PyMuPdfBackend):
    @staticmethod
    def make_backend(page, settings):
        return _Escritor(page, settings)
