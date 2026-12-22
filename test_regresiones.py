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
    assert any("cotas" in a for a in avisos)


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
        ("plano.dxf", plano.read_bytes(), "image/vnd.dxf")).run()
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
        ("plano.dwg", dwg.read_bytes(), "image/vnd.dwg")).run()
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
        ("plano.dxf", plano.read_bytes(), "image/vnd.dxf")).run()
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
