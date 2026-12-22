"""
Pruebas de contenido: verifican que el archivo resultante sea CORRECTO,
no solo que exista. Cada una cubre una falla real detectada en la revisión.
"""
import io
import sys
from pathlib import Path

import docx
import ezdxf
import pymupdf
import pytest
from PIL import Image, ImageChops, ImageDraw, ImageStat

RAIZ = Path(__file__).resolve().parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from converters import cad_converter as cad
from converters import pdf_advanced_tools as pat
from converters import pdf_editor as ed
from converters import word_editor as we

SECRETO = "RUT 12.345.678-9"


def crear_pdf(textos, rotacion=0):
    doc = pymupdf.open()
    for t in textos:
        page = doc.new_page()
        page.insert_text((60, 100), t, fontsize=14)
        page.insert_text((60, 300), "Texto visible", fontsize=14)
        page.set_rotation(rotacion)
    return doc.tobytes()


def pdf_con_imagen(img, formato, **kw):
    buf = io.BytesIO()
    img.save(buf, formato, **kw)
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=450)
    page.insert_image(page.rect, stream=buf.getvalue())
    return doc.tobytes()


def factura(size=(2400, 1800), modo="RGB"):
    img = Image.effect_noise(size, 12).convert("RGB")
    d = ImageDraw.Draw(img)
    d.rectangle([100, 100, 2300, 900], fill="#1976d2")
    d.rectangle([300, 1100, 2000, 1400], fill="black")
    return img.convert(modo)


def render(datos, pagina=0, dpi=72):
    return ed.render_pdf_page_to_image(datos, pagina, dpi).convert("RGB")


def diferencia(a, b):
    return sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3


# ---------------------------------------------------------------- Censura
@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_censura_elimina_el_texto(rot):
    doc = pymupdf.open(stream=crear_pdf([SECRETO], rot))
    page = doc[0]
    zona = page.search_for("12.345.678-9")[0]
    # el editor trabaja en coordenadas visuales (página ya rotada)
    vis = (zona * page.rotation_matrix).normalize() + (-3, -3, 3, 3)
    ed.apply_editor_redactions(page, [{"x": vis.x0, "y": vis.y0, "w": vis.width, "h": vis.height}])
    salida = doc.tobytes(garbage=3, deflate=True)
    texto = pymupdf.open(stream=salida)[0].get_text()
    assert "12.345" not in texto
    assert "Texto visible" in texto
    assert b"12.345" not in pymupdf.open(stream=salida).tobytes(expand=255)


def test_censura_borra_pixeles_de_un_escaneo():
    img = Image.new("RGB", (1200, 900), "white")
    ImageDraw.Draw(img).rectangle([200, 200, 400, 300], fill="red")
    doc = pymupdf.open(stream=pdf_con_imagen(img, "PNG"))
    ed.apply_editor_redactions(doc[0], [{"x": 95, "y": 95, "w": 115, "h": 65}])
    doc = pymupdf.open(stream=doc.tobytes(garbage=3))
    for info in doc[0].get_images():
        interna = Image.open(io.BytesIO(doc.extract_image(info[0])["image"])).convert("RGB")
        assert interna.getpixel((300, 250)) != (255, 0, 0)


def a_visual(page, rect):
    """Caja del editor (coordenadas visuales) que corresponde a un rectángulo de la página sin rotar."""
    v = (pymupdf.Rect(rect) * page.rotation_matrix).normalize()
    return {"x": v.x0, "y": v.y0, "w": v.width, "h": v.height}


@pytest.mark.parametrize("rot", [0, 90])
def test_censura_elimina_comentarios_y_campos(rot):
    doc = pymupdf.open(stream=crear_pdf(["hola"]))
    page = doc[0]
    page.add_freetext_annot(pymupdf.Rect(60, 200, 260, 230), SECRETO)
    w = pymupdf.Widget()
    w.field_name, w.field_type, w.field_value = "rut", pymupdf.PDF_WIDGET_TYPE_TEXT, SECRETO
    w.rect = pymupdf.Rect(60, 240, 260, 270)
    page.add_widget(w)
    page.set_rotation(rot)
    ed.apply_editor_redactions(page, [a_visual(page, (50, 190, 350, 280))])
    assert b"12.345" not in doc.tobytes(garbage=4, expand=255)


@pytest.mark.parametrize("rot", [0, 90, 270])
def test_censura_avisa_si_quedan_trazos_vectoriales(rot):
    doc = pymupdf.open(stream=crear_pdf(["hola"]))
    page = doc[0]
    sh = page.new_shape()
    # un mismo trazo con parte dentro y parte fuera de la censura
    for x in range(100, 400, 10):
        sh.draw_line((x, 500), (x + 5, 510))
    sh.finish()
    sh.commit()
    page.set_rotation(rot)
    assert ed.apply_editor_redactions(page, [a_visual(page, (95, 490, 195, 520))]) is True
    limpio = pymupdf.open(stream=crear_pdf([SECRETO]))
    assert ed.apply_editor_redactions(limpio[0], [{"x": 50, "y": 80, "w": 300, "h": 30}]) is False


# ------------------------------------------------------------ Desbloquear
def test_desbloquear_quita_la_clave(tmp_path):
    (tmp_path / "a.pdf").write_bytes(crear_pdf(["Hola"]))
    pat.protect_pdf(tmp_path / "a.pdf", tmp_path / "p.pdf", "clave1")
    assert pymupdf.open(tmp_path / "p.pdf").needs_pass
    pat.unlock_pdf(tmp_path / "p.pdf", tmp_path / "u.pdf", "clave1")
    doc = pymupdf.open(tmp_path / "u.pdf")
    assert not doc.needs_pass and "Hola" in doc[0].get_text()
    assert doc.permissions & pymupdf.PDF_PERM_MODIFY
    with pytest.raises(ValueError):
        pat.unlock_pdf(tmp_path / "p.pdf", tmp_path / "x.pdf", "mala")


# -------------------------------------------------------------- Comprimir
@pytest.mark.parametrize("nivel", ["low", "recommended", "extreme"])
@pytest.mark.parametrize("formato,modo,kw", [
    ("JPEG", "RGB", {"quality": 95}), ("PNG", "RGB", {}), ("PNG", "L", {}),
    ("PNG", "RGBA", {}), ("JPEG", "CMYK", {"quality": 95}), ("PNG", "1", {}),
])
def test_comprimir_conserva_la_imagen(tmp_path, nivel, formato, modo, kw):
    img = factura(modo=modo)
    if modo == "RGBA":
        img.paste((0, 0, 0, 0), [0, 1500, 2400, 1800])
    datos = pdf_con_imagen(img, formato, **kw)
    (tmp_path / "a.pdf").write_bytes(datos)
    _, antes, despues = pat.compress_pdf(tmp_path / "a.pdf", tmp_path / "c.pdf", nivel)
    assert despues <= antes
    assert diferencia(render(datos), render((tmp_path / "c.pdf").read_bytes())) < 6


def test_niveles_de_compresion_reducen_de_verdad(tmp_path):
    (tmp_path / "a.pdf").write_bytes(pdf_con_imagen(factura(), "JPEG", quality=95))
    r = {n: pat.compress_pdf(tmp_path / "a.pdf", tmp_path / f"{n}.pdf", n)
         for n in ("low", "recommended", "extreme")}
    assert r["recommended"][2] < r["recommended"][1] * 0.6
    assert r["extreme"][2] < r["recommended"][2]


# ------------------------------------------------------------------- Word
TEXTO = ("# TÍTULO\n\n## Sección\n\nCosto < 5 UF & total > 3 UF\n\n- viñeta uno\n- viñeta dos\n\n"
         "> NOTA: revisar\n\n1. OBJETO del contrato\n\nTexto con **negrita** aquí\n\n"
         "| Ítem | Monto |\n|---|---|\n| Filtro | 100 |")


def test_word_exporta_docx_sin_perder_texto():
    d = docx.Document(io.BytesIO(we.compile_html_to_docx(we.text_to_html(TEXTO))))
    p = {x.text: x for x in d.paragraphs}
    assert p["TÍTULO"].style.name == "Heading 1"
    assert p["Sección"].style.name == "Heading 2"
    assert "Costo < 5 UF & total > 3 UF" in p
    assert p["viñeta uno"].style.name == "List Bullet"
    assert "NOTA: revisar" in p and "1. OBJETO del contrato" in p
    assert [r.text for r in p["Texto con negrita aquí"].runs if r.bold] == ["negrita"]
    assert [[c.text for c in f.cells] for f in d.tables[0].rows] == [["Ítem", "Monto"], ["Filtro", "100"]]


def test_word_exporta_pdf_con_parrafos_separados():
    page = pymupdf.open(stream=we.compile_html_to_pdf(we.text_to_html(TEXTO)))[0]
    lineas = [l.strip('• \t') for l in page.get_text().splitlines()]
    for esperado in ("TÍTULO", "Sección", "Costo < 5 UF & total > 3 UF", "viñeta uno",
                     "NOTA: revisar", "1. OBJETO del contrato", "Filtro"):
        assert esperado in lineas


def test_word_no_interpreta_cifras_como_formato():
    html = we.text_to_html("> 5 UF se rechaza\n#123 es la OT\n3 * 4 * 5")
    assert "&gt; 5 UF" in html and "#123" in html and "3 * 4 * 5" in html
    assert "<blockquote" not in html and "<h1" not in html and "<i>" not in html


def test_word_edicion_por_pagina_no_pierde_texto():
    doc = we.PagedText(["uno\n\ndos", "tres", "cuatro"])
    doc.set_page(1, "TRES A\n\nTRES B")
    assert doc.full_text == "uno\n\ndos\n\nTRES A\n\nTRES B\n\ncuatro"
    doc.full_text = doc.full_text.replace("uno", "UNO\n\nagregado")
    assert [doc.page(i) for i in range(3)] == ["UNO\n\nagregado\n\ndos", "TRES A\n\nTRES B", "cuatro"]
    doc.set_page(0, "")
    assert doc.page(1) == "TRES A\n\nTRES B" and doc.page(2) == "cuatro"
    doc.full_text = "todo\n\nreescrito"
    assert "\n\n".join(x for x in (doc.page(i) for i in range(3)) if x) == "todo\n\nreescrito"


# -------------------------------------------------------------------- CAD
@pytest.fixture
def plano(tmp_path):
    d = ezdxf.new("R2010")
    m = d.modelspace()
    m.add_line((0, 0), (100, 60))
    m.add_circle((50, 30), 20)
    m.add_text("PLANO", dxfattribs={"height": 5}).set_placement((5, 50))
    d.saveas(tmp_path / "plano.dxf")
    return tmp_path / "plano.dxf"


def fondo_blanco_con_trazos(img):
    est = ImageStat.Stat(img.convert("L"))
    assert est.mean[0] > 220, "el fondo debe ser blanco"
    assert est.extrema[0][0] < 100, "debe haber trazos dibujados"


@pytest.mark.parametrize("modo,color", [("model", "monochrome"), ("model", "color"), ("all_layouts", "monochrome")])
def test_plano_dibujado_solo_en_modelo_sale_legible(plano, tmp_path, modo, color):
    cad.dxf_to_pdf(plano, tmp_path / "p.pdf", space_mode=modo, color_mode=color)
    datos = (tmp_path / "p.pdf").read_bytes()
    assert "no contiene entidades" not in pymupdf.open(stream=datos)[0].get_text()
    fondo_blanco_con_trazos(render(datos, dpi=100))


@pytest.mark.parametrize("fmt,real", [("png", "PNG"), ("jpg", "JPEG")])
def test_dxf_a_imagen(plano, tmp_path, fmt, real):
    img = Image.open(cad.dxf_to_image(plano, tmp_path / f"p.{fmt}", img_format=fmt))
    assert img.format == real
    fondo_blanco_con_trazos(img)


def entidades(ruta):
    return sorted(e.dxftype() for e in cad.load_dxf_document(ruta).modelspace())


def test_dxf_dwg_ida_y_vuelta(plano, tmp_path):
    try:
        dwg = cad.dxf_to_dwg(plano, tmp_path / "p.dwg")
    except cad.LibreDWGNoDisponible as e:
        pytest.skip(str(e))
    assert Path(dwg).read_bytes()[:2] == b"AC"
    assert entidades(cad.dwg_to_dxf(dwg, tmp_path / "v.dxf")) == ["CIRCLE", "LINE", "TEXT"]


def test_dxf_a_dwg_con_cotas_y_bloques(tmp_path):
    d = ezdxf.new("R2018", setup=True)
    m = d.modelspace()
    d.blocks.new("PUERTA").add_line((0, 0), (1, 1))
    m.add_blockref("PUERTA", (3, 3))
    m.add_lwpolyline([(0, 0), (10, 0), (10, 5)])
    m.add_mtext("Sala ñandú")
    m.add_linear_dim((0, 3), (0, 0), (5, 0)).render()
    d.saveas(tmp_path / "c.dxf")
    avisos = []
    try:
        dwg = cad.dxf_to_dwg(tmp_path / "c.dxf", tmp_path / "c.dwg", avisos.append)
    except cad.LibreDWGNoDisponible as e:
        pytest.skip(str(e))
    vuelta = cad.load_dxf_document(cad.dwg_to_dxf(dwg, tmp_path / "v.dxf")).modelspace()
    assert vuelta.query("INSERT") and vuelta.query("LWPOLYLINE")
    assert any("ñandú" in x.text for x in vuelta.query("MTEXT"))
    assert vuelta.query("DIMENSION") or any("cotas" in a for a in avisos)


def test_dxf_a_dwg_informa_el_error(tmp_path):
    malo = tmp_path / "malo.dxf"
    malo.write_text("esto no es un plano")
    with pytest.raises(RuntimeError):
        cad.dxf_to_dwg(malo, tmp_path / "m.dwg")


# ---------------------------------------------------- Interfaz (Streamlit)
@pytest.fixture
def app(monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return AppTest.from_file(str(RAIZ / "web_app.py"), default_timeout=90).run()


def por_key(lista, key):
    return next(w for w in lista if w.key == key)


def boton(app, texto):
    return next(b for b in app.button if texto in b.label)


def test_ui_unir_archivos_con_el_mismo_nombre(app, monkeypatch):
    unidos = []
    original = pat.merge_pdfs

    def espia(rutas, salida):
        r = original(rutas, salida)
        with pymupdf.open(salida) as d:
            unidos.extend(p.get_text().splitlines()[0] for p in d)
        return r
    monkeypatch.setattr(pat, "merge_pdfs", espia)
    por_key(app.file_uploader, "merge_files").set_value([
        ("informe.pdf", crear_pdf(["ENERO"]), "application/pdf"),
        ("informe.pdf", crear_pdf(["FEBRERO"]), "application/pdf")]).run()
    boton(app, "Unir PDFs Ahora").click().run()
    assert not app.exception
    assert unidos == ["ENERO", "FEBRERO"]


@pytest.mark.parametrize("formato", ["(.pdf)", "(.png)", "(.jpg)", "(.dwg)"])
def test_ui_convierte_dxf(app, plano, tmp_path, formato):
    if formato == "(.dwg)":
        try:
            cad.dxf_to_dwg(plano, tmp_path / "x.dwg")
        except cad.LibreDWGNoDisponible as e:
            pytest.skip(str(e))
    por_key(app.file_uploader, "converter_uploader").set_value(
        [("plano.dxf", plano.read_bytes(), "image/vnd.dxf")]).run()
    sel = next(s for s in app.selectbox if s.label.startswith("Convertir plano"))
    sel.set_value(next(o for o in sel.options if formato in o)).run()
    por_key(app.button, "btn_run_conversion").click().run()
    assert not app.error and not app.exception
    assert any("Conversión exitosa" in s.value for s in app.success)


def test_ui_convierte_dwg_a_dxf(app, plano, tmp_path):
    try:
        dwg = Path(cad.dxf_to_dwg(plano, tmp_path / "x.dwg"))
    except cad.LibreDWGNoDisponible as e:
        pytest.skip(str(e))
    por_key(app.file_uploader, "converter_uploader").set_value(
        [("plano.dwg", dwg.read_bytes(), "image/vnd.dwg")]).run()
    sel = next(s for s in app.selectbox if s.label.startswith("Convertir plano"))
    sel.set_value(next(o for o in sel.options if "(.dxf)" in o)).run()
    por_key(app.button, "btn_run_conversion").click().run()
    assert not app.error and any("Conversión exitosa" in s.value for s in app.success)


@pytest.mark.parametrize("opcion,esperado", [("0.50", .5), ("0.25", .25), ("1.00", 1.0), ("1.50", 1.5)])
def test_ui_grosor_cad(app, plano, monkeypatch, opcion, esperado):
    visto = {}

    def espia(entrada, salida, **kw):
        visto.update(kw)
        Path(salida).write_bytes(b"%PDF")
    monkeypatch.setattr(cad, "dxf_to_pdf", espia)
    por_key(app.file_uploader, "converter_uploader").set_value(
        [("plano.dxf", plano.read_bytes(), "image/vnd.dxf")]).run()
    sel = next(s for s in app.selectbox if s.label.startswith("Grosor"))
    sel.set_value(next(o for o in sel.options if opcion in o)).run()
    por_key(app.button, "btn_run_conversion").click().run()
    assert visto["lineweight_scale"] == esperado


def test_ui_modo_word(app, monkeypatch):
    area = lambda: por_key(app.text_area, "word_editor_textarea")
    por_key(app.file_uploader, "editor_pdf_uploader").set_value(
        ("a.pdf", crear_pdf(["PAGINA UNO", "PAGINA DOS"]), "application/pdf")).run()
    modo = por_key(app.radio, "pdf_editor_mode_radio")
    modo.set_value(modo.options[1]).run()
    assert "PAGINA UNO" in area().value and "PAGINA DOS" in area().value

    boton(app, "Título H1").click().run()
    assert area().value.startswith("# TÍTULO PRINCIPAL")

    sel = por_key(app.selectbox, "word_page_sel")
    sel.set_value(2).run()
    assert "PAGINA DOS" in area().value and "PAGINA UNO" not in area().value
    area().set_value("PAGINA DOS EDITADA").run()

    # al volver al documento completo se conserva lo editado en la página
    sel = por_key(app.selectbox, "word_page_sel")
    sel.set_value(0).run()
    assert area().value.startswith("# TÍTULO PRINCIPAL")
    assert "PAGINA UNO" in area().value and area().value.endswith("PAGINA DOS EDITADA")

    monkeypatch.setattr(we, "gemini_ai_word_assistant", lambda t, **k: "CORREGIDO POR IA")
    boton(app, "Corregir Ortografía").click().run()
    assert area().value == "CORREGIDO POR IA"

    boton(app, "Restaurar Texto").click().run()
    assert "PAGINA DOS" in area().value and "EDITADA" not in area().value
    assert not app.exception


# ================================================================ Fase 2
def test_montos_chilenos_a_numero():
    n = lambda t, f="cl": (pat.parse_number(t, f) or (None,))[0]
    assert n("1.250.000") == 1250000 and n("$ 1.250.000") == 1250000 and n("1.250") == 1250
    assert n("1.234,56") == 1234.56 and n("12,5") == 12.5 and n("3.5") == 3.5 and n("0,75") == 0.75
    assert n("(1.200)") == -1200 and n("-450") == -450 and n("$-1.200") == -1200 and n("0") == 0
    assert n("12,5%") == pytest.approx(0.125)
    assert n("1,234.56", "us") == 1234.56 and n("1,250", "us") == 1250
    for texto in ("12.345.678-9", "22-12-2026", "22/12/2026", "00123", "+56 9 1234", "UF 3.200", "A-12",
                  "1.25.000", "", "-", "$", "1234567890123456", "1,234.56"):
        assert pat.parse_number(texto) is None, texto
    assert pat.parse_number("1.250", "texto") is None
    assert pat.parse_number("45231")[1] == "0"  # un N° de OT no lleva separador de miles


def test_excel_suma_montos_y_no_crea_formulas(tmp_path):
    import openpyxl
    filas = [["Ítem", "RUT", "Monto"], ["Filtro", "12.345.678-9", "$ 1.250.000"], ["=1+1", "00123", "850.500"]]
    doc = pymupdf.open()
    page = doc.new_page()
    for r, fila in enumerate(filas):
        for c, texto in enumerate(fila):
            celda = pymupdf.Rect(50 + c * 150, 50 + r * 30, 200 + c * 150, 80 + r * 30)
            page.draw_rect(celda)
            page.insert_text((celda.x0 + 5, celda.y0 + 20), texto)
    doc.save(tmp_path / "t.pdf")
    pat.pdf_to_excel(tmp_path / "t.pdf", tmp_path / "t.xlsx")
    ws = openpyxl.load_workbook(tmp_path / "t.xlsx").active
    datos = [[c.value for c in f] for f in ws.iter_rows(min_row=2)]
    assert datos == [["Ítem", "RUT", "Monto"], ["Filtro", "12.345.678-9", 1250000], ["=1+1", "00123", 850500]]
    assert ws["A4"].data_type == "s"


def palabras_visibles(ruta, pagina=0):
    """Texto con su caja tal como se ve, más la dirección de lectura en pantalla."""
    page = pymupdf.open(ruta)[pagina]
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            d = pymupdf.Point(l["dir"]) * pymupdf.Matrix(page.rotation_matrix.a, page.rotation_matrix.b,
                                                         page.rotation_matrix.c, page.rotation_matrix.d, 0, 0)
            caja = (pymupdf.Rect(l["bbox"]) * page.rotation_matrix).normalize()
            yield "".join(s["text"] for s in l["spans"]), caja, (round(d.x), round(d.y)), page.rect


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_numeracion_derecha_en_paginas_rotadas(tmp_path, rot):
    (tmp_path / "a.pdf").write_bytes(crear_pdf(["x"], rot))
    pat.add_page_numbers(tmp_path / "a.pdf", tmp_path / "n.pdf", position="bottom_right")
    _, caja, direccion, hoja = next(x for x in palabras_visibles(tmp_path / "n.pdf") if "Página 1 de 1" in x[0])
    assert direccion == (1, 0)
    assert hoja.width - 45 < caja.x1 < hoja.width and hoja.height - 50 < caja.y1 < hoja.height


@pytest.mark.parametrize("rot", [0, 90])
def test_marca_de_agua_centrada(tmp_path, rot):
    (tmp_path / "a.pdf").write_bytes(crear_pdf(["x"], rot))
    pat.watermark_pdf(tmp_path / "a.pdf", tmp_path / "m.pdf", text="CONFIDENCIAL", angle=0)
    _, caja, direccion, hoja = next(x for x in palabras_visibles(tmp_path / "m.pdf") if "CONFID" in x[0])
    assert direccion == (1, 0)
    assert abs((caja.x0 + caja.x1) / 2 - hoja.width / 2) < 5 and abs((caja.y0 + caja.y1) / 2 - hoja.height / 2) < 15


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_recorte_segun_lo_que_se_ve(tmp_path, rot):
    datos = crear_pdf(["x"], rot)
    (tmp_path / "a.pdf").write_bytes(datos)
    for origen, destino in (("a", "b"), ("b", "c")):  # dos veces: el segundo parte del primero
        pat.crop_pdf(tmp_path / f"{origen}.pdf", tmp_path / f"{destino}.pdf", (30, 10, 0, 0))
    entero, recortado = render(datos), render((tmp_path / "c.pdf").read_bytes())
    esperado = entero.crop((60, 20, entero.width, entero.height))
    assert recortado.size == esperado.size
    assert diferencia(recortado, esperado) < 1


def test_rangos_de_paginas_claros():
    assert pat.expand_page_ranges("1-3, 5; 8-99", 9) == [1, 2, 3, 5, 8, 9]
    for malo in ("1-", "a", "", "3-1", "12", "0"):
        with pytest.raises(ValueError):
            pat.expand_page_ranges(malo, 9)


def test_no_se_pueden_eliminar_todas(tmp_path):
    (tmp_path / "a.pdf").write_bytes(crear_pdf(["1", "2"]))
    with pytest.raises(ValueError, match="todas"):
        pat.remove_pages(tmp_path / "a.pdf", [1, 2], tmp_path / "b.pdf")


def test_foto_de_celular_queda_derecha(tmp_path):
    from converters.image_converter import convert_image
    from converters.pdf_converter import images_to_pdf
    img = Image.new("RGB", (400, 200), "white")
    exif = Image.Exif()
    exif[274] = 6
    img.save(tmp_path / "f.jpg", exif=exif)
    images_to_pdf([tmp_path / "f.jpg"], tmp_path / "f.pdf")
    r = pymupdf.open(tmp_path / "f.pdf")[0].rect
    assert r.height > r.width
    assert Image.open(convert_image(tmp_path / "f.jpg", "png", tmp_path / "f.png")).size == (200, 400)
    images_to_pdf([tmp_path / "f.jpg"], tmp_path / "c.pdf", page_size="carta")
    assert pymupdf.open(tmp_path / "c.pdf")[0].rect == pymupdf.Rect(0, 0, 612, 792)


def test_lamina_con_error_no_se_informa_como_vacia(plano, tmp_path, monkeypatch):
    from ezdxf.addons.drawing import Frontend

    def falla(*a, **k):
        raise RuntimeError("bloque dañado")
    monkeypatch.setattr(Frontend, "draw_layout", falla)
    avisos = []
    cad.dxf_to_pdf(plano, tmp_path / "p.pdf", progress_callback=avisos.append)
    assert any(a.startswith("Advertencia") and "bloque dañado" in a for a in avisos)
    assert "ERROR" in pymupdf.open(tmp_path / "p.pdf")[0].get_text()


def figura_trazo(**kw):
    return {"tipo": "trazo", "matriz": [1, 0, 0, 1, 100, 100], "opacidad": 1, "borde": None, "relleno": None,
            "grosor": 0, "punteado": None, "extremo": "butt", "union": "miter",
            "trazado": [["M", -50, -20], ["L", 50, -20], ["L", 50, 20], ["L", -50, 20], ["Z"]], **kw}


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_figuras_del_editor_son_vectores_en_su_lugar(rot):
    doc = pymupdf.open()
    page = doc.new_page()
    page.set_rotation(rot)
    ed.apply_editor_figures(page, [
        figura_trazo(relleno="#ff0000"),
        {"tipo": "texto", "matriz": [1, 0, 0, 1, 200, 300], "opacidad": 1, "fuente": "helvetica", "color": "#0000ff",
         "negrita": True, "cursiva": False, "subrayado": False, "tamano": 20,
         "lineas": [{"texto": "Revisión ñ", "x": -50, "y": 5, "ancho": 100}]}])
    img = render(doc.tobytes())
    assert img.getpixel((60, 85)) == (255, 0, 0) and img.getpixel((140, 115)) == (255, 0, 0)
    assert img.getpixel((40, 100)) == (255, 255, 255) and img.getpixel((100, 130)) == (255, 255, 255)
    assert page.get_images() == [] and "Revisión ñ" in page.get_text()


def test_figura_girada_y_resaltador():
    doc = pymupdf.open()
    page = doc.new_page()
    # giro de 90° en pantalla: el rectángulo ancho queda alto
    ed.apply_editor_figures(page, [figura_trazo(relleno="rgba(255, 235, 59, 0.4)", matriz=[0, 1, -1, 0, 100, 100])])
    img = render(doc.tobytes())
    assert img.getpixel((100, 60))[2] < 200 and img.getpixel((60, 100)) == (255, 255, 255)
    assert img.getpixel((100, 60))[0] == 255


# ================================================================ Fase 3
from converters import ocr, office_converter, universal


def escaneo(textos):
    doc = pymupdf.open(stream=crear_pdf(textos))
    salida = pymupdf.open()
    for page in doc:
        pix = page.get_pixmap(dpi=200)
        nueva = salida.new_page(width=page.rect.width, height=page.rect.height)
        nueva.insert_image(nueva.rect, stream=pix.tobytes("png"))
    return salida.tobytes()


def test_ocr_hace_buscable_un_escaneo(tmp_path):
    datos = escaneo(["Mantención de climatización N 4521", "Señor Muñoz"])
    (tmp_path / "e.pdf").write_bytes(datos)
    assert pymupdf.open(stream=datos)[0].get_text().strip() == ""
    assert ocr.ocr_pdf(tmp_path / "e.pdf", tmp_path / "o.pdf") == 2
    doc = pymupdf.open(tmp_path / "o.pdf")
    assert "Mantención de climatización" in doc[0].get_text() and "Muñoz" in doc[1].get_text()
    caja = doc[0].search_for("climatización")[0]
    real = pymupdf.open(stream=crear_pdf(["Mantención de climatización N 4521"]))[0].search_for("climatización")[0]
    assert abs(caja.x0 - real.x0) < 4 and abs(caja.y1 - real.y1) < 8
    assert diferencia(render(datos), render((tmp_path / "o.pdf").read_bytes())) < 0.5  # se ve igual
    ocr.ocr_to_text(tmp_path / "e.pdf", tmp_path / "o.txt")
    assert "Muñoz" in (tmp_path / "o.txt").read_text(encoding="utf-8")


def test_ocr_en_pagina_rotada(tmp_path):
    doc = pymupdf.open(stream=crear_pdf(["Equipo rotado"]))
    pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(3, 3).prerotate(-90))
    esc = pymupdf.open()
    page = esc.new_page(width=842, height=595)
    page.insert_image(page.rect, stream=pix.tobytes("png"))
    page.set_rotation(90)
    esc.save(tmp_path / "r.pdf")
    assert ocr.ocr_pdf(tmp_path / "r.pdf", tmp_path / "o.pdf") == 1
    texto, caja, direccion, hoja = next(x for x in palabras_visibles(tmp_path / "o.pdf") if "Equipo" in x[0])
    assert "Equipo rotado" in texto and direccion == (1, 0)
    assert abs(caja.x0 - 60) < 6 and 80 < caja.y1 < 112


def test_ocr_no_toca_paginas_con_texto(tmp_path):
    (tmp_path / "a.pdf").write_bytes(crear_pdf(["Un documento que ya tiene texto"]))
    assert ocr.ocr_pdf(tmp_path / "a.pdf", tmp_path / "o.pdf") == 0


def documentos_office(carpeta):
    import openpyxl
    import pptx
    d = docx.Document()
    d.add_paragraph("Informe de mantención")
    d.save(carpeta / "a.docx")
    w = openpyxl.Workbook()
    for c in range(1, 31):
        w.active.cell(1, c, f"Columna{c}")
    w.save(carpeta / "a.xlsx")
    p = pptx.Presentation()
    p.slides.add_slide(p.slide_layouts[0]).shapes.title.text = "Presentación"
    p.save(carpeta / "a.pptx")


@pytest.mark.skipif(not office_converter.get_soffice_path(), reason="LibreOffice no instalado")
def test_office_a_pdf(tmp_path):
    documentos_office(tmp_path)
    esperado = {"docx": "Informe de mantención", "xlsx": "Columna30", "pptx": "Presentación"}
    for ext, texto in esperado.items():
        r = universal.convertir(tmp_path / f"a.{ext}", tmp_path / ext, "pdf", {"una_pagina_por_hoja": True})
        doc = pymupdf.open(r)
        assert len(doc) == 1 and texto in doc[0].get_text()
    r = universal.convertir(tmp_path / "a.xlsx", tmp_path / "x2", "pdf", {"una_pagina_por_hoja": False})
    assert len(pymupdf.open(r)) > 1


def test_reorganizar_paginas():
    datos = crear_pdf(["UNO", "DOS", "TRES"])
    doc = pymupdf.open(stream=pat.reorganize_pages(datos, [(2, 0), (0, 90)]))
    assert [p.get_text().split()[0] for p in doc] == ["TRES", "UNO"]
    assert [p.rotation for p in doc] == [0, 90]
    for malo in ([], [(5, 0)], [(0, 0), (0, 0)]):
        with pytest.raises(ValueError):
            pat.reorganize_pages(datos, malo)


def test_destinos_segun_archivos():
    assert list(universal.destinos([".dwg", ".dxf"])) == ["pdf"]
    assert "dwg" in universal.destinos([".DXF"]) and "dwg" not in universal.destinos([".dwg"])
    assert universal.destinos([".pdf", ".png"]) == {} and universal.destinos([".exe"]) == {}


def descarga(app):
    return next(d for d in app.get("download_button") if "Descargar" in d.proto.label)


def test_ui_convierte_por_lotes_e_informa_errores(app):
    por_key(app.file_uploader, "converter_uploader").set_value([
        ("informe.pdf", crear_pdf(["ENERO"]), "application/pdf"),
        ("informe.pdf", crear_pdf(["FEBRERO"]), "application/pdf"),
        ("roto.pdf", b"esto no es un pdf", "application/pdf")]).run()
    sel = next(s for s in app.selectbox if s.label == "Convertir PDF a:")
    sel.set_value(next(o for o in sel.options if "Texto Plano" in o)).run()
    por_key(app.button, "btn_run_conversion").click().run()
    assert not app.exception
    assert any("2 de 3" in s.value for s in app.success)
    assert len(app.error) == 1 and "roto.pdf" in app.error[0].value
    assert "archivos_convertidos.zip" in descarga(app).proto.label


def test_ui_combina_imagenes(app, monkeypatch):
    visto = []
    from converters import pdf_converter
    original = pdf_converter.images_to_pdf

    def espia(rutas, salida, **kw):
        r = original(rutas, salida, **kw)
        visto.append(len(pymupdf.open(r)))
        return r
    monkeypatch.setattr(pdf_converter, "images_to_pdf", espia)
    buf = io.BytesIO()
    Image.new("RGB", (50, 50)).save(buf, "PNG")
    por_key(app.file_uploader, "converter_uploader").set_value(
        [(f"{n}.png", buf.getvalue(), "image/png") for n in "abc"]).run()
    por_key(app.button, "btn_run_conversion").click().run()
    assert not app.exception and visto == [3]


def test_ui_rechaza_mezcla_de_tipos(app):
    por_key(app.file_uploader, "converter_uploader").set_value(
        [("a.pdf", crear_pdf(["x"]), "application/pdf"), ("a.dxf", b"0", "image/vnd.dxf")]).run()
    assert any("distinto tipo" in w.value for w in app.warning)


def test_ui_rango_mal_escrito_no_rompe(app):
    modo = next(r for r in app.radio if r.label == "Herramienta:")
    modo.set_value(next(o for o in modo.options if "Dividir" in o)).run()
    por_key(app.file_uploader, "split_file").set_value(("a.pdf", crear_pdf(["x"]), "application/pdf")).run()
    next(t for t in app.text_input if "rangos" in t.label).set_value("1-, a").run()
    boton(app, "Dividir PDF").click().run()
    assert not app.exception and any("No se entiende" in e.value for e in app.error)


def test_ui_clave_de_acceso(monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("APP_PASSWORD", "clave-ñ")
    at = AppTest.from_file(str(RAIZ / "web_app.py"), default_timeout=90).run()
    assert not at.tabs and not at.file_uploader
    at.text_input[0].set_value("mala")
    at.button[0].click().run()
    assert not at.tabs and at.error[0].value == "Clave incorrecta."
    at.text_input[0].set_value("clave-ñ")
    at.button[0].click().run()
    assert at.tabs and not at.exception


# ========================================================= Planos reales
def test_lector_dwg_incluido_en_linux():
    from converters import dwg_setup
    if sys.platform.startswith("linux"):
        assert "tools/linux" in dwg_setup.get_dwg2dxf_path()


@pytest.mark.parametrize("color", ["monochrome", "color"])
def test_mascara_de_texto_corrupta_no_tapa_el_plano(tmp_path, color):
    d = ezdxf.new("R2010")
    m = d.modelspace()
    for i in range(20):
        m.add_line((0, i * 5), (100, i * 5))
    t = m.add_mtext("NOTA", dxfattribs={"char_height": 3, "insert": (50, 50)})
    t.dxf.bg_fill, t.dxf.box_fill_scale, t.dxf.bg_fill_color = 1, 2576980378.0, 5
    d.saveas(tmp_path / "m.dxf")
    cad.dxf_to_pdf(tmp_path / "m.dxf", tmp_path / "m.pdf", color_mode=color)
    fondo_blanco_con_trazos(render((tmp_path / "m.pdf").read_bytes(), dpi=100))


def test_elemento_perdido_no_achica_el_plano(tmp_path):
    d = ezdxf.new("R2010")
    m = d.modelspace()
    for i in range(100):
        m.add_line((0, i), (100, i))
    m.add_line((900000, 900000), (900001, 900000))
    d.saveas(tmp_path / "l.dxf")
    avisos = []
    cad.dxf_to_pdf(tmp_path / "l.dxf", tmp_path / "l.pdf", progress_callback=avisos.append)
    assert any("se omitieron 1 " in a for a in avisos)
    page = pymupdf.open(tmp_path / "l.pdf")[0]
    assert max(x["rect"].width for x in page.get_drawings()) > 300


def test_capas_sin_nombre_no_impiden_abrir(plano, tmp_path):
    texto = plano.read_text(encoding="utf-8")
    i = texto.index("AcDbLayerTableRecord")
    j = texto.index("\n  2\n", i)
    k = texto.index("\n", j + 5)
    (tmp_path / "s.dxf").write_text(texto[:j] + texto[k:], encoding="utf-8")
    assert len(cad.load_dxf_document(tmp_path / "s.dxf").modelspace()) == 3
