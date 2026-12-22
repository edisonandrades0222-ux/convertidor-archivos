import os
import io
import re
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, Any, List, Optional
import pymupdf as fitz
import docx
from docx.shared import Pt, Inches
from google import genai
from converters.gemini_pdf_assistant import get_gemini_client

class PagedText:
    """
    Texto editable por página o completo, sin perder cambios al pasar de una vista a otra.
    Al editar el documento completo, cada línea sin cambios conserva su página; las líneas
    nuevas quedan en la página donde se escribieron.
    """

    def __init__(self, pages: List[str]):
        self._pages = list(pages) or [""]

    def page(self, i: int) -> str:
        return self._pages[i]

    def set_page(self, i: int, text: str):
        self._pages[i] = text.strip("\n")

    @property
    def full_text(self) -> str:
        return "\n\n".join(p for p in self._pages if p)

    @full_text.setter
    def full_text(self, text: str):
        lineas, duenos = [], []
        for i, pagina in enumerate(self._pages):
            if not pagina:
                continue
            if lineas:
                lineas.append("")
                duenos.append(duenos[-1])
            nuevas = pagina.split("\n")
            lineas += nuevas
            duenos += [i] * len(nuevas)
        if not lineas:
            lineas, duenos = [""], [0]

        nuevo = text.strip("\n").split("\n")
        tope = min(len(lineas), len(nuevo))
        ini = 0
        while ini < tope and lineas[ini] == nuevo[ini]:
            ini += 1
        fin = 0
        while fin < tope - ini and lineas[-1 - fin] == nuevo[-1 - fin]:
            fin += 1

        # Tramo modificado: se reparte proporcionalmente entre las páginas que ocupaba
        medio = duenos[ini:len(duenos) - fin] or [duenos[max(ini - 1, 0)]]
        cuantas = len(nuevo) - ini - fin
        asignadas = (duenos[:ini]
                     + [medio[k * len(medio) // cuantas] for k in range(cuantas)]
                     + duenos[len(duenos) - fin:])
        paginas = [[] for _ in self._pages]
        for linea, i in zip(nuevo, asignadas):
            paginas[i].append(linea)
        self._pages = ["\n".join(p).strip("\n") for p in paginas]

def _formato_en_linea(texto: str) -> str:
    """Escapa el texto y aplica **negrita** y *cursiva*."""
    t = escape(texto, quote=False)
    t = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<b>\1</b>", t)
    return re.sub(r"(?<![\w*])\*(?=[^\s*])([^*]+?)(?<=\S)\*(?![\w*])", r"<i>\1</i>", t)

def text_to_html(text: str) -> str:
    """
    Convierte el texto del editor (cada línea es un párrafo) a HTML, reconociendo el formato
    que insertan los botones y Gemini: # títulos, - viñetas, > notas, | tablas |, **negrita**.
    Las listas numeradas se dejan tal cual para no alterar la numeración de cláusulas.
    """
    partes = []
    lineas = [l.strip() for l in text.splitlines()]
    i = 0
    while i < len(lineas):
        l = lineas[i]
        if not l:
            i += 1
        elif len(l) > 2 and l.startswith("|") and l.endswith("|"):
            filas = []
            while i < len(lineas) and lineas[i].startswith("|") and lineas[i].endswith("|"):
                celdas = [c.strip() for c in lineas[i].strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in celdas):
                    filas.append("<tr>" + "".join(f"<td>{_formato_en_linea(c)}</td>" for c in celdas) + "</tr>")
                i += 1
            partes.append("<table>" + "".join(filas) + "</table>")
        elif re.match(r"[-*•]\s+\S", l):
            items = []
            while i < len(lineas) and re.match(r"[-*•]\s+\S", lineas[i]):
                items.append("<li>" + _formato_en_linea(re.sub(r"^[-*•]\s+", "", lineas[i])) + "</li>")
                i += 1
            partes.append("<ul>" + "".join(items) + "</ul>")
        else:
            titulo = re.match(r"(#{1,6})\s+(.+)", l)
            nota = re.match(r">\s*([^\d\s=].*)", l)  # "> 5 UF" es una comparación, no una nota
            if titulo:
                n = min(len(titulo.group(1)), 3)
                partes.append(f"<h{n}>{_formato_en_linea(titulo.group(2))}</h{n}>")
            elif nota:
                partes.append(f"<blockquote>{_formato_en_linea(nota.group(1))}</blockquote>")
            else:
                partes.append(f"<p>{_formato_en_linea(l)}</p>")
            i += 1
    return "\n".join(partes)

def extract_pdf_to_document_data(pdf_bytes: bytes) -> Dict[str, Any]:
    """
    Extrae el contenido de un PDF con estructura semántica (títulos, párrafos, páginas)
    para alimentar el procesador de texto en línea estilo Microsoft Word.
    """
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pages_data = []
    full_paragraphs = []
    html_parts = []

    for i, page in enumerate(doc):
        page_num = i + 1
        blocks = page.get_text("blocks")
        page_text_blocks = []

        for b in blocks:
            # b = (x0, y0, x1, y1, "text", block_no, block_type)
            # block_type == 0 es texto
            if b[6] == 0:
                raw_text = b[4].strip()
                if not raw_text:
                    continue
                
                # Heurística para detectar encabezados según longitud y mayúsculas
                lines = raw_text.split("\n")
                first_line = lines[0].strip()
                is_heading = len(raw_text) < 70 and (first_line.isupper() or len(lines) == 1)
                
                clean_text = " ".join(lines)
                page_text_blocks.append(clean_text)
                full_paragraphs.append(clean_text)

                if is_heading and len(clean_text) < 50:
                    html_parts.append(f"<h3>{escape(clean_text)}</h3>")
                else:
                    html_parts.append(f"<p>{escape(clean_text)}</p>")

        pages_data.append({
            "page_num": page_num,
            "text": "\n\n".join(page_text_blocks),
            "paragraphs": page_text_blocks
        })

    doc.close()

    full_plain_text = "\n\n".join(full_paragraphs)
    full_html = "".join(html_parts) if html_parts else f"<p>{escape(full_plain_text)}</p>"

    return {
        "total_pages": len(pages_data),
        "pages": pages_data,
        "full_text": full_plain_text,
        "html_content": full_html
    }

def compile_html_to_pdf(html_text: str, doc_title: str = "Documento") -> bytes:
    """
    Compila el texto enriquecido editado en el procesador Word a un PDF editorial
    en memoria (A4, márgenes 2cm, tipografía limpia Helvetica y paginación) con PyMuPDF.
    """
    # Envolver con estilos CSS limpios tipo Word
    styled_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8">
    <style>
      body {{
        font-family: Helvetica, Arial, sans-serif;
        font-size: 11pt;
        line-height: 1.6;
        color: #222222;
      }}
      h1 {{
        font-size: 20pt;
        color: #1a237e;
        border-bottom: 2px solid #1a237e;
        padding-bottom: 4px;
        margin-top: 18px;
        margin-bottom: 12px;
      }}
      h2 {{
        font-size: 15pt;
        color: #0d47a1;
        margin-top: 14px;
        margin-bottom: 8px;
      }}
      h3 {{
        font-size: 12pt;
        color: #1565c0;
        margin-top: 12px;
        margin-bottom: 6px;
      }}
      p {{
        margin-top: 0;
        margin-bottom: 10px;
        text-align: justify;
      }}
      ul, ol {{
        margin-top: 4px;
        margin-bottom: 10px;
        padding-left: 24px;
      }}
      li {{
        margin-bottom: 4px;
      }}
      table {{
        border-collapse: collapse;
        margin-bottom: 10px;
      }}
      td, th {{
        border: 1px solid #999999;
        padding: 4px;
      }}
      blockquote {{
        border-left: 4px solid #3b8ed0;
        padding-left: 12px;
        color: #555555;
        margin-left: 0;
      }}
    </style>
    </head>
    <body>
    {html_text}
    </body>
    </html>
    """

    buf = io.BytesIO()
    writer = fitz.DocumentWriter(buf)
    story = fitz.Story(html=styled_html)

    # Dimensiones estándar A4 (595 x 842 pt) con márgenes de 54 pt (0.75 pulgadas)
    mediabox = fitz.Rect(0, 0, 595, 842)
    printable_area = fitz.Rect(54, 54, 595 - 54, 842 - 54)

    more = 1
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(printable_area)
        story.draw(dev)
        writer.end_page()

    writer.close()
    return buf.getvalue()

class _HtmlToDocx(HTMLParser):
    """Traduce el HTML básico del editor (h1-h3, p, li, blockquote, b, i, tablas) a un documento Word."""

    ESTILOS = {"h1": "Heading 1", "h2": "Heading 2", "h3": "Heading 3", "li": "List Bullet", "blockquote": "Quote"}

    def __init__(self, documento):
        super().__init__(convert_charrefs=True)
        self.doc = documento
        self.parrafo = None
        self.bold = self.italic = 0
        self.filas = None
        self.omitir = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "title"):
            self.omitir += 1
        elif tag in self.ESTILOS:
            self.parrafo = self.doc.add_paragraph(style=self.ESTILOS[tag])
        elif tag == "p":
            self._nuevo_parrafo()
        elif tag in ("b", "strong"):
            self.bold += 1
        elif tag in ("i", "em"):
            self.italic += 1
        elif tag == "br" and self.parrafo is not None:
            self.parrafo.add_run().add_break()
        elif tag == "table":
            self.filas = []
        elif tag == "tr" and self.filas is not None:
            self.filas.append([])
        elif tag in ("td", "th") and self.filas:
            self.filas[-1].append("")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "title"):
            self.omitir = max(0, self.omitir - 1)
        elif tag in self.ESTILOS or tag == "p":
            self.parrafo = None
        elif tag in ("b", "strong"):
            self.bold = max(0, self.bold - 1)
        elif tag in ("i", "em"):
            self.italic = max(0, self.italic - 1)
        elif tag == "table" and self.filas is not None:
            self._volcar_tabla()

    def handle_data(self, data):
        if self.omitir:
            return
        if self.filas is not None:
            if self.filas and self.filas[-1]:
                self.filas[-1][-1] += data
            return
        if self.parrafo is None:
            if not data.strip():
                return
            self._nuevo_parrafo()
        run = self.parrafo.add_run(data)
        run.bold = True if self.bold else None
        run.italic = True if self.italic else None

    def _nuevo_parrafo(self):
        self.parrafo = self.doc.add_paragraph()
        self.parrafo.paragraph_format.line_spacing = 1.15
        self.parrafo.paragraph_format.space_after = Pt(6)

    def _volcar_tabla(self):
        filas = [f for f in self.filas if f]
        self.filas = None
        if not filas:
            return
        tabla = self.doc.add_table(rows=len(filas), cols=max(len(f) for f in filas), style="Table Grid")
        for i, fila in enumerate(filas):
            for j, texto in enumerate(fila):
                run = tabla.cell(i, j).paragraphs[0].add_run(texto.strip())
                run.bold = True if i == 0 else None

def compile_html_to_docx(html_text: str, doc_title: str = "Documento") -> bytes:
    """
    Convierte el HTML del procesador Word a un archivo nativo Microsoft Word (.docx).
    Para texto escrito en el editor, pasarlo antes por text_to_html().
    """
    doc = docx.Document()

    # Configurar márgenes estándar de 1 pulgada (2.54 cm)
    for section in doc.sections:
        section.top_margin = Inches(1.0)
        section.bottom_margin = Inches(1.0)
        section.left_margin = Inches(1.0)
        section.right_margin = Inches(1.0)

    conversor = _HtmlToDocx(doc)
    conversor.feed(html_text)
    conversor.close()

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()

def gemini_ai_word_assistant(
    text: str, 
    action: str = "grammar", 
    custom_instruction: Optional[str] = None
) -> str:
    """
    Asistente inteligente con Gemini 3.8 Flash para redacción, corrección de estilo
    y traducción en el modo procesador de texto (Microsoft Word).
    """
    client = get_gemini_client()
    if not client:
        raise RuntimeError("No se detectó la clave de API GEMINI_API_KEY.")

    if action == "grammar":
        prompt = (
            "Eres un corrector de estilo y editor editorial experto. Revisa y corrige minuciosamente "
            "la ortografía, acentuación, concordancia, puntuación y gramática del siguiente texto. "
            "Conserva intacta la intención y formato del documento. Devuelve únicamente el texto corregido:\n\n"
            f"{text}"
        )
    elif action == "formal":
        prompt = (
            "Reescribe el siguiente texto con un tono ejecutivo, formal y corporativo de alto nivel, "
            "garantizando precisión técnica y elegancia en la redacción. Devuelve únicamente el texto reescrito:\n\n"
            f"{text}"
        )
    elif action == "summarize":
        prompt = (
            "Elabora un resumen ejecutivo profesional y estructurado con viñetas del siguiente documento:\n\n"
            f"{text}"
        )
    elif action == "translate_en":
        prompt = (
            "Translate the following text into professional, fluent English. "
            "Preserve formatting, technical terms, and paragraph structure. Return only the translated text:\n\n"
            f"{text}"
        )
    elif action == "translate_es":
        prompt = (
            "Traduce el siguiente texto a un español profesional y fluido. "
            "Conserva la terminología técnica y estructura de párrafos. Devuelve únicamente el texto traducido:\n\n"
            f"{text}"
        )
    else:
        prompt = (
            f"Instrucción especial del usuario: {custom_instruction or 'Mejora este texto'}\n\n"
            f"Texto a procesar:\n{text}\n\n"
            "Devuelve el resultado listo para insertar en el documento."
        )

    response = client.models.generate_content(
        model="gemini-3.8-flash",
        contents=prompt
    )
    return response.text or ""
