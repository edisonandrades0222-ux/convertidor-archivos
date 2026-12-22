"""Word, Excel y PowerPoint a PDF mediante LibreOffice."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

EXTENSIONES = [".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt", ".odt", ".ods", ".odp"]
PLANILLAS = {".xlsx", ".xls", ".ods"}


def get_soffice_path():
    """Ruta a LibreOffice, o None si no está instalado."""
    for nombre in ("soffice", "libreoffice"):
        ruta = shutil.which(nombre)
        if ruta:
            return ruta
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            exe = Path(base) / "LibreOffice" / "program" / "soffice.exe"
            if exe.is_file():
                return str(exe)
    return None


def office_to_pdf(input_path, output_path, una_pagina_por_hoja=False):
    """
    Convierte un documento de Office a PDF.
    una_pagina_por_hoja: en planillas, ajusta cada hoja completa a una sola página.
    """
    exe = get_soffice_path()
    if not exe:
        raise RuntimeError("LibreOffice no está disponible en este equipo, y es necesario para convertir archivos de Office.")
    input_path, output_path = Path(input_path), Path(output_path)
    destino = "pdf"
    if una_pagina_por_hoja and input_path.suffix.lower() in PLANILLAS:
        destino = 'pdf:calc_pdf_Export:{"SinglePageSheets":{"type":"boolean","value":"true"}}'

    with tempfile.TemporaryDirectory() as tmp:
        # Perfil propio: permite conversiones simultáneas de distintos usuarios
        perfil = (Path(tmp) / "perfil").as_uri()
        salida = Path(tmp) / "salida"
        try:
            r = subprocess.run(
                [exe, "--headless", "--norestore", f"-env:UserInstallation={perfil}",
                 "--convert-to", destino, "--outdir", str(salida), str(input_path)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("La conversión tardó más de 3 minutos y se canceló.")
        generado = salida / f"{input_path.stem}.pdf"
        if not generado.is_file():
            detalle = r.stderr.decode("utf-8", "replace").strip()[-200:]
            raise RuntimeError(f"No se pudo convertir: el archivo está dañado o protegido con contraseña. {detalle}")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(generado), str(output_path))
    return str(output_path)
