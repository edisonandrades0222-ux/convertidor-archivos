"""Punto único de conversión: qué formatos admite cada archivo y qué función los produce."""
import shutil
from pathlib import Path

from converters import cad_converter, image_converter, ocr, office_converter, pdf_advanced_tools, pdf_converter

IMAGENES = [".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"]
CAD = [".dwg", ".dxf"]

# código -> (texto en pantalla)
_PDF = {
    "docx": "Word Editable (.docx)",
    "xlsx": "Excel con Tablas Estructuradas (.xlsx) ⭐ iLovePDF",
    "pptx": "PowerPoint Presentación Diapositivas (.pptx) ⭐ iLovePDF",
    "png": "Imágenes PNG en ZIP (.png)",
    "jpg": "Imágenes JPG en ZIP (.jpg)",
    "txt": "Texto Plano (.txt)",
    "ocr_pdf": "🔍 PDF con texto buscable, OCR para escaneos (.pdf)",
    "ocr_txt": "🔍 Texto de un escaneo, OCR (.txt)",
}
_DWG = {"pdf": "Documento PDF Vectorial (.pdf)", "dxf": "Plano DXF (.dxf)"}
_DXF = {"pdf": "Documento PDF Vectorial (.pdf)", "dwg": "Plano DWG (.dwg)",
        "png": "Imagen PNG (.png)", "jpg": "Imagen JPG (.jpg)"}
_IMAGEN = {"pdf": "Documento PDF (.pdf)", "png": "Imagen PNG (.png)", "jpg": "Imagen JPG (.jpg)",
           "webp": "Imagen WEBP (.webp)", "ico": "Icono (.ico)"}


def categoria(extension):
    """'pdf', 'cad', 'imagen' u 'office' (None si no se admite)."""
    e = extension.lower()
    if e == ".pdf":
        return "pdf"
    if e in CAD:
        return "cad"
    if e in IMAGENES:
        return "imagen"
    if e in office_converter.EXTENSIONES:
        return "office"
    return None


def destinos(extensiones):
    """Formatos de salida comunes a todos los archivos: {código: texto}."""
    exts = {e.lower() for e in extensiones}
    cats = {categoria(e) for e in exts}
    if len(cats) != 1:
        return {}
    cat = cats.pop()
    if cat == "pdf":
        return _PDF
    if cat == "imagen":
        return _IMAGEN
    if cat == "office":
        return {"pdf": "Documento PDF (.pdf)"}
    if cat == "cad":
        return {"pdf": _DWG["pdf"]} if len(exts) > 1 else (_DWG if ".dwg" in exts else _DXF)
    return {}


def convertir(entrada, carpeta, destino, opciones=None, aviso=None):
    """
    Convierte un archivo y retorna la ruta del resultado dentro de `carpeta`.
    opciones: cad (dict para PDF de planos), formato_numeros, hoja_imagen, una_pagina_por_hoja.
    aviso: función que recibe cada mensaje de progreso; las advertencias empiezan con "Advertencia".
    """
    entrada, carpeta = Path(entrada), Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    op = opciones or {}
    ext = entrada.suffix.lower()
    cat = categoria(ext)
    if destino not in destinos([ext]):
        raise ValueError(f"No se puede convertir {ext} a ese formato.")
    salida = carpeta / f"{entrada.stem}.{destino}"

    if cat == "pdf":
        if destino == "docx":
            pdf_converter.pdf_to_docx(entrada, salida)
        elif destino == "xlsx":
            pdf_advanced_tools.pdf_to_excel(entrada, salida, number_format=op.get("formato_numeros", "cl"))
        elif destino == "pptx":
            pdf_advanced_tools.pdf_to_pptx(entrada, salida)
        elif destino == "txt":
            pdf_converter.pdf_to_text(entrada, salida)
        elif destino == "ocr_pdf":
            salida = carpeta / f"{entrada.stem}_ocr.pdf"
            if not ocr.ocr_pdf(entrada, salida, aviso) and aviso:
                aviso("Advertencia: no se reconoció texto nuevo. El PDF ya tenía texto o las páginas están en blanco.")
        elif destino == "ocr_txt":
            salida = carpeta / f"{entrada.stem}_ocr.txt"
            ocr.ocr_to_text(entrada, salida, aviso)
        else:
            imgs = carpeta / f"{entrada.stem}_imagenes"
            pdf_converter.pdf_to_images(entrada, imgs, img_format=destino)
            salida = Path(shutil.make_archive(str(imgs), "zip", imgs))
            shutil.rmtree(imgs)
    elif cat == "cad":
        if destino == "pdf":
            f = cad_converter.dwg_to_pdf if ext == ".dwg" else cad_converter.dxf_to_pdf
            f(entrada, salida, progress_callback=aviso, **op.get("cad", {}))
        elif destino == "dxf":
            cad_converter.dwg_to_dxf(entrada, salida)
        elif destino == "dwg":
            cad_converter.dxf_to_dwg(entrada, salida, progress_callback=aviso)
        else:
            cad_converter.dxf_to_image(entrada, salida, img_format=destino)
    elif cat == "imagen":
        if destino == "pdf":
            pdf_converter.images_to_pdf([entrada], salida, page_size=op.get("hoja_imagen"))
        else:
            image_converter.convert_image(entrada, target_format=destino, output_path=salida)
    else:
        office_converter.office_to_pdf(entrada, salida, op.get("una_pagina_por_hoja", False))
    return salida


def nombre_libre(ruta):
    """Evita pisar un archivo existente: informe.pdf, informe (2).pdf, ..."""
    ruta = Path(ruta)
    n, libre = 2, ruta
    while libre.exists():
        libre = ruta.with_name(f"{ruta.stem} ({n}){ruta.suffix}")
        n += 1
    return libre
