"""
OCR sin servicios externos: usa el motor Tesseract incluido en PyMuPDF y los datos
de idioma de la carpeta tessdata/ del proyecto. El documento no se envía a terceros.
"""
from pathlib import Path

import pymupdf

TESSDATA = Path(__file__).resolve().parent.parent / "tessdata"
IDIOMAS = "spa+eng"
DPI = 300
MAX_PIXELES = 25_000_000  # evita agotar la memoria del servidor con planos grandes


def _tiene_texto(page):
    return len(page.get_text().strip()) >= 20


def _capa_de_texto(page):
    """PDF de una página, del tamaño visible, que solo contiene el texto reconocido (invisible)."""
    escala = min(DPI / 72, (MAX_PIXELES / (page.rect.width * page.rect.height)) ** 0.5)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(escala, escala), alpha=False)
    pix.set_dpi(round(72 * escala), round(72 * escala))
    datos = pix.pdfocr_tobytes(compress=False, language=IDIOMAS, tessdata=str(TESSDATA))
    capa = pymupdf.open("pdf", datos)
    for img in capa[0].get_images():
        capa[0].delete_image(img[0])
    return capa


def ocr_pdf(pdf_path, output_path, progress_callback=None):
    """
    Crea un PDF igual al original pero con texto seleccionable y buscable.
    Las páginas que ya tienen texto se dejan como están. Retorna cuántas páginas se reconocieron.
    """
    reconocidas = 0
    with pymupdf.open(str(pdf_path)) as doc:
        for i, page in enumerate(doc):
            if progress_callback:
                progress_callback(f"Leyendo página {i + 1} de {len(doc)}...")
            if _tiene_texto(page):
                continue
            with _capa_de_texto(page) as capa:
                if capa[0].get_text().strip():
                    page.show_pdf_page(page.rect * page.derotation_matrix, capa, 0,
                                       rotate=page.rotation, overlay=True)
                    reconocidas += 1
        doc.save(str(output_path), garbage=3, deflate=True)
    return reconocidas


def ocr_to_text(pdf_path, output_path, progress_callback=None):
    """Extrae a .txt el texto de todo el PDF, usando OCR solo en las páginas escaneadas."""
    partes = []
    with pymupdf.open(str(pdf_path)) as doc:
        for i, page in enumerate(doc):
            if progress_callback:
                progress_callback(f"Leyendo página {i + 1} de {len(doc)}...")
            if _tiene_texto(page):
                texto = page.get_text()
            else:
                with _capa_de_texto(page) as capa:
                    texto = capa[0].get_text(sort=True)
            partes.append(f"--- PÁGINA {i + 1} ---\n{texto.strip()}\n")
    Path(output_path).write_text("\n".join(partes), encoding="utf-8")
    return str(output_path)
