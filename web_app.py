import os
import sys
import hashlib
import hmac
import time
import tempfile
import shutil
import io
import base64
from pathlib import Path
import streamlit as st
import streamlit.components.v1 as components
from PIL import Image

# Configurar path
BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# Componente interactivo de edicion visual
INTERACTIVE_EDITOR_DIR = BASE_DIR / "frontend" / "interactive_pdf_editor"
pdf_interactive_editor = components.declare_component(
    "pdf_interactive_editor",
    path=str(INTERACTIVE_EDITOR_DIR)
)

# Componente de miniaturas para ordenar páginas
page_organizer = components.declare_component(
    "page_organizer",
    path=str(BASE_DIR / "frontend" / "page_organizer")
)

# Importar conversores y herramientas del sistema
from converters.cad_converter import ensure_ezdxf_fonts
from converters.office_converter import EXTENSIONES as EXT_OFFICE, PLANILLAS, get_soffice_path
from converters.pdf_converter import images_to_pdf
from converters.universal import CAD, IMAGENES, categoria, convertir, destinos, nombre_libre
from converters.pdf_editor import (
    render_pdf_page_to_image, apply_all_figures_to_pdf,
    apply_editor_redactions, apply_editor_figures,
    draw_vector_arrow, draw_vector_circle, draw_vector_rect,
    draw_vector_line, add_vector_text, add_permanent_redaction, add_image_overlay
)
try:
    from converters.pdf_advanced_tools import (
        merge_pdfs, split_pdf, remove_pages, extract_pages, rotate_pages,
        compress_pdf, protect_pdf, unlock_pdf, watermark_pdf, add_page_numbers,
        crop_pdf, expand_page_ranges, reorganize_pages,
        rotate_page_bytes, insert_blank_page_bytes, duplicate_page_bytes,
        delete_page_bytes, extract_single_page_bytes
    )
except ImportError as _e1:
    import traceback
    st.error(f"Error cargando converters.pdf_advanced_tools: {_e1}")
    st.code(traceback.format_exc())

try:
    from converters.gemini_pdf_assistant import (
        get_gemini_client, gemini_ocr_pdf, gemini_summarize_pdf,
        gemini_chat_with_pdf, gemini_translate_pdf_text, gemini_assist_page
    )
except ImportError as _e2:
    import traceback
    st.error(f"Error cargando converters.gemini_pdf_assistant: {_e2}")
    st.code(traceback.format_exc())

try:
    from converters.word_editor import (
        extract_pdf_to_document_data, compile_html_to_pdf,
        compile_html_to_docx, text_to_html, PagedText, gemini_ai_word_assistant
    )
except ImportError as _e3:
    import traceback
    st.error(f"Error cargando converters.word_editor: {_e3}")
    st.code(traceback.format_exc())

# Garantizar fuentes disponibles de forma eficiente
@st.cache_resource
def init_fonts():
    ensure_ezdxf_fonts()
    return True

init_fonts()

st.set_page_config(
    page_title="Universal PDF & CAD Suite - iLovePDF Pro Gratuito",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Estilos CSS personalizados
st.markdown("""
<style>
    .main-title {
        font-size: 2.2rem;
        font-weight: 800;
        background: -webkit-linear-gradient(45deg, #FF4B4B, #1E88E5);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        margin-bottom: 0px;
    }
    .badge-pro {
        background-color: #2e7d32;
        color: white;
        padding: 3px 8px;
        border-radius: 6px;
        font-size: 0.75rem;
        font-weight: bold;
        text-transform: uppercase;
        margin-left: 6px;
    }
    .badge-gemini {
        background: linear-gradient(90deg, #4285F4, #9B51E0);
        color: white;
        padding: 3px 8px;
        border-radius: 6px;
        font-size: 0.75rem;
        font-weight: bold;
        margin-left: 6px;
    }
    .stTabs [data-baseweb="tab-list"] {
        gap: 8px;
    }
    .stTabs [data-baseweb="tab"] {
        font-weight: 600;
        border-radius: 6px 6px 0 0;
        padding: 10px 16px;
    }
</style>
""", unsafe_allow_html=True)

def exigir_clave():
    """
    Pide la clave de acceso si el dueño configuró APP_PASSWORD (Streamlit Cloud > Settings > Secrets).
    Sin esa variable la app queda abierta, como antes.
    """
    clave = os.environ.get("APP_PASSWORD")
    if not clave or st.session_state.get("acceso_ok"):
        return
    st.title("🔒 Universal PDF & CAD Suite")
    with st.form("form_acceso"):
        intento = st.text_input("Clave de acceso:", type="password", key="clave_acceso")
        entrar = st.form_submit_button("Entrar", type="primary")
    if entrar:
        if hmac.compare_digest(intento.encode("utf-8"), clave.encode("utf-8")):
            st.session_state["acceso_ok"] = True
            st.rerun()
        time.sleep(1)  # frena los intentos automáticos
        st.error("Clave incorrecta.")
    st.stop()

exigir_clave()

def guardar_vista_word():
    """Traspasa lo escrito en el cuadro de texto a la página (o documento) que se estaba editando."""
    ss = st.session_state
    texto = ss.get("word_editor_textarea")
    if "word_doc" not in ss or ss.get("word_view") is None or texto is None or texto == ss.get("word_loaded"):
        return
    if ss["word_view"] == 0:
        ss["word_doc"].full_text = texto
    else:
        ss["word_doc"].set_page(ss["word_view"] - 1, texto)
    ss["word_loaded"] = texto

def reemplazar_vista_word(vista, texto):
    """Cambia el texto de la vista desde un botón y fuerza a recargar el cuadro de texto."""
    if vista == 0:
        st.session_state["word_doc"].full_text = texto
    else:
        st.session_state["word_doc"].set_page(vista - 1, texto)
    st.session_state["word_view"] = None
    st.rerun()

@st.cache_data(max_entries=3, show_spinner=False)
def generar_miniaturas(pdf_bytes):
    """Miniatura JPG de cada página, lista para mostrar en el navegador."""
    import pymupdf
    minis = []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        for page in doc:
            zoom = 260 / max(page.rect.width, page.rect.height)
            jpg = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("jpeg", jpg_quality=70)
            minis.append("data:image/jpeg;base64," + base64.b64encode(jpg).decode("ascii"))
    return minis

# Encabezado principal
col_t1, col_t2 = st.columns([4, 1])
with col_t1:
    st.markdown('<div class="main-title">⚡ Universal PDF & CAD Suite</div>', unsafe_allow_html=True)
    st.markdown("##### Editor de PDF con Figuras (Flechas, Círculos, Cuadros) & Suite Completa iLovePDF Pro 100% Gratuita")
with col_t2:
    gemini_active = get_gemini_client() is not None
    if gemini_active:
        st.markdown('<span class="badge-gemini">✨ Gemini 3.8 Flash Activo</span>', unsafe_allow_html=True)
    else:
        st.caption("⚠️ Gemini API sin clave")

st.markdown("---")

# Estructura en 5 pestañas principales
tabs = st.tabs([
    "🎨 1. Editar PDF (Figuras y Flechas)",
    "⚡ 2. Convertidor Universal",
    "📑 3. Organizar y Optimizar",
    "🔒 4. Seguridad y Herramientas Pro",
    "🤖 5. Asistente Gemini AI"
])

# =========================================================================
# PESTAÑA 1: EDITAR PDF (FIGURAS, FLECHAS, CÍRCULOS, RECTÁNGULOS, TEXTOS)
# =========================================================================
with tabs[0]:
    st.header("🎨 Editor Interactivo de PDF (Arrastrar, Escalar y Rotar Figuras)")
    st.markdown(
        "Haz clic en **➡️ Flecha**, **⭕ Círculo**, **⏹️ Rectángulo**, **🔤 Texto** o **⬛ Censura**. "
        "**Arrastra directamente con el ratón** para mover las figuras, usa las **esquinas para cambiar el tamaño** y el **manejador superior para rotarlas**."
    )

    edit_uploaded = st.file_uploader(
        "Carga el PDF que deseas editar:",
        type=["pdf"],
        key="editor_pdf_uploader"
    )

    if edit_uploaded:
        file_sig = f"{edit_uploaded.name}_{edit_uploaded.size}"
        if st.session_state.get("active_editor_file_sig") != file_sig:
            st.session_state["active_editor_file_sig"] = file_sig
            st.session_state["current_editing_pdf"] = edit_uploaded.getvalue()
            st.session_state["saved_interactive_pdf"] = None
            st.session_state["editor_page_num"] = 1
            st.session_state["last_processed_overlay_ts"] = None
            st.session_state["aviso_censura"] = None

        pdf_bytes = st.session_state.get("current_editing_pdf", edit_uploaded.getvalue())

        edit_mode = st.radio(
            "Selecciona el Modo de Edición:",
            [
                "🎨 1. Editor Visual (Figuras, Flechas, Firmas, Sellos y Censura)",
                "📝 2. Modo Word / Procesador de Texto (Editar y Reescribir Texto en Línea)"
            ],
            horizontal=True,
            key="pdf_editor_mode_radio"
        )

        guardar_vista_word()

        if edit_mode.startswith("📝 2."):
            st.subheader("📝 Modo Procesador de Texto (Estilo Microsoft Word)")
            st.caption("Edita, elimina y reescribe libremente el texto del PDF en línea como si estuvieras en Word. Corrige errores tipográficos, modifica cláusulas o cambia redacción con asistencia de Gemini 3.8 Flash.")

            # Se vuelve a extraer si cambió el PDF, incluidas las ediciones del Modo 1:
            # así un texto censurado allá no reaparece aquí.
            word_sig = hashlib.sha256(pdf_bytes).hexdigest()
            if st.session_state.get("word_editor_sig") != word_sig:
                doc_data = extract_pdf_to_document_data(pdf_bytes)
                st.session_state["word_editor_sig"] = word_sig
                st.session_state["word_original"] = [p["text"] for p in doc_data["pages"]]
                st.session_state["word_doc"] = PagedText(st.session_state["word_original"])
                st.session_state["word_view"] = None
                st.session_state.pop("word_page_sel", None)

            word_doc = st.session_state["word_doc"]

            # Vista 0 = documento completo; vista N = página N
            word_vista = st.selectbox(
                "Sección para cargar en el editor:",
                range(len(st.session_state["word_original"]) + 1),
                format_func=lambda n: f"Página {n}" if n else "📄 Todo el Documento Completo",
                key="word_page_sel"
            )
            if word_vista:
                st.info(f"💡 Editando solo la **Página {word_vista}**. La exportación incluye siempre el documento completo.")

            if st.session_state.get("word_view") != word_vista or "word_editor_textarea" not in st.session_state:
                texto_vista = word_doc.page(word_vista - 1) if word_vista else word_doc.full_text
                st.session_state["word_editor_textarea"] = texto_vista
                st.session_state["word_loaded"] = texto_vista
                st.session_state["word_view"] = word_vista
            texto_actual = st.session_state["word_editor_textarea"]

            # Barra de herramientas de formato rápido
            fmt_c1, fmt_c2, fmt_c3, fmt_c4, fmt_c5 = st.columns(5)
            with fmt_c1:
                if st.button("➕ Título H1", use_container_width=True, help="Insertar título principal"):
                    reemplazar_vista_word(word_vista, "# TÍTULO PRINCIPAL\n\n" + texto_actual)
            with fmt_c2:
                if st.button("➕ Subtítulo H2", use_container_width=True, help="Insertar subtítulo"):
                    reemplazar_vista_word(word_vista, "## Subtítulo de Sección\n\n" + texto_actual)
            with fmt_c3:
                if st.button("➕ Viñeta", use_container_width=True, help="Insertar viñeta"):
                    reemplazar_vista_word(word_vista, "- Punto importante a destacar\n" + texto_actual)
            with fmt_c4:
                if st.button("➕ Cláusula / Nota", use_container_width=True, help="Insertar recuadro formal"):
                    reemplazar_vista_word(word_vista, "> NOTA TÉCNICA: Modificación aprobada conforme a especificaciones.\n\n" + texto_actual)
            with fmt_c5:
                if st.button("🔄 Restaurar Texto", use_container_width=True, help="Restaurar todo el texto original extraído del PDF"):
                    st.session_state["word_doc"] = PagedText(st.session_state["word_original"])
                    st.session_state["word_view"] = None
                    st.toast("Texto restaurado al contenido original del PDF", icon="🔄")
                    st.rerun()

            # Área de edición de texto enriquecida
            edited_text = st.text_area(
                "Contenido del Documento (Edita, elimina o agrega texto como en Word):",
                height=450,
                key="word_editor_textarea"
            )

            # Estadísticas en vivo
            w_count = len(edited_text.split())
            c_count = len(edited_text)
            st.caption(f"📊 Estadísticas: **{w_count:,} palabras** | **{c_count:,} caracteres** | Párrafos: **{len([p for p in edited_text.splitlines() if p.strip()]):,}**")

            # Asistente Gemini 3.8 Flash para redacción
            with st.expander("🤖 Asistente Gemini 3.8 Flash para Redacción y Corrección", expanded=False):
                st.markdown("Aplica inteligencia artificial con **Gemini 3.8 Flash** para perfeccionar tu documento:")
                ai_c1, ai_c2, ai_c3, ai_c4 = st.columns(4)
                with ai_c1:
                    if st.button("🪄 Corregir Ortografía", use_container_width=True, help="Corrige errores ortográficos, tildes y puntuación"):
                        with st.spinner("Gemini 3.8 Flash corrigiendo gramática y ortografía..."):
                            try:
                                corrected = gemini_ai_word_assistant(edited_text, action="grammar")
                                st.toast("¡Texto corregido con Gemini 3.8 Flash!", icon="🪄")
                                reemplazar_vista_word(word_vista, corrected)
                            except Exception as ex:
                                st.error(f"Error con Gemini API: {ex}")
                with ai_c2:
                    if st.button("👔 Tono Ejecutivo", use_container_width=True, help="Reescribe con redacción formal corporativa"):
                        with st.spinner("Gemini 3.8 Flash elevando a redacción formal..."):
                            try:
                                formal_t = gemini_ai_word_assistant(edited_text, action="formal")
                                st.toast("¡Redacción formal aplicada!", icon="👔")
                                reemplazar_vista_word(word_vista, formal_t)
                            except Exception as ex:
                                st.error(f"Error con Gemini API: {ex}")
                with ai_c3:
                    if st.button("🌐 Traducir a Inglés", use_container_width=True):
                        with st.spinner("Gemini 3.8 Flash traduciendo al inglés..."):
                            try:
                                en_t = gemini_ai_word_assistant(edited_text, action="translate_en")
                                st.toast("¡Documento traducido a inglés!", icon="🌐")
                                reemplazar_vista_word(word_vista, en_t)
                            except Exception as ex:
                                st.error(f"Error con Gemini API: {ex}")
                with ai_c4:
                    if st.button("📋 Resumen Ejecutivo", use_container_width=True):
                        with st.spinner("Gemini 3.8 Flash sintetizando..."):
                            try:
                                sum_t = gemini_ai_word_assistant(edited_text, action="summarize")
                                st.info(f"**Resumen Ejecutivo:**\n\n{sum_t}")
                            except Exception as ex:
                                st.error(f"Error con Gemini API: {ex}")

                # Redacción personalizada con Gemini
                ai_inst = st.text_input(
                    "O escribe una orden para redactar o transformar:",
                    placeholder="Ej: Agrega una sección de conclusiones y firma responsable al final.",
                    key="word_custom_prompt"
                )
                if st.button("✨ Ejecutar con Gemini 3.8 Flash", key="btn_exec_gemini_word"):
                    if ai_inst.strip():
                        with st.spinner("Gemini 3.8 Flash redactando..."):
                            try:
                                res_inst = gemini_ai_word_assistant(edited_text, action="custom", custom_instruction=ai_inst)
                                st.toast("¡Documento actualizado con Gemini 3.8 Flash!", icon="✨")
                                reemplazar_vista_word(word_vista, res_inst)
                            except Exception as ex:
                                st.error(f"Error con Gemini API: {ex}")

            # Exportación con 1 Clic
            st.markdown("---")
            st.markdown("##### 📥 Exportar Documento Editado:")
            word_html = text_to_html(word_doc.full_text)
            down_c1, down_c2 = st.columns(2)
            with down_c1:
                docx_bytes = compile_html_to_docx(word_html, doc_title=Path(edit_uploaded.name).stem)
                st.download_button(
                    on_click="ignore",
                    label="📄 Descargar como Word Editable (.docx)",
                    data=docx_bytes,
                    file_name=f"{Path(edit_uploaded.name).stem}_editado.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    type="primary",
                    use_container_width=True,
                    help="Descarga el documento con formato nativo de Microsoft Word para abrirlo en Word o Google Docs"
                )
            with down_c2:
                pdf_compiled_bytes = compile_html_to_pdf(word_html, doc_title=Path(edit_uploaded.name).stem)
                st.download_button(
                    on_click="ignore",
                    label="📥 Descargar como PDF Listo (.pdf)",
                    data=pdf_compiled_bytes,
                    file_name=f"{Path(edit_uploaded.name).stem}_editado_word.pdf",
                    mime="application/pdf",
                    type="primary",
                    use_container_width=True,
                    help="Compila y descarga el texto editado directamente como un PDF nuevo y profesional"
                )

        else:
            # =========================================================================
            # MODO 1: LIENZO VISUAL (FIGURAS, FLECHAS, FIRMAS, SELLOS Y CENSURA)
            # =========================================================================

            import pymupdf as fitz
            temp_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            total_p = len(temp_doc)
    
            # Barra de navegación de páginas
            nav_col1, nav_col2, nav_col3, nav_col4, nav_col5, nav_col6 = st.columns([1, 1, 2, 1, 1, 1.5])
            with nav_col1:
                if st.button("⏮️ Primera", disabled=(st.session_state["editor_page_num"] <= 1), use_container_width=True):
                    st.session_state["editor_page_num"] = 1
                    st.rerun()
            with nav_col2:
                if st.button("◀️ Anterior", disabled=(st.session_state["editor_page_num"] <= 1), use_container_width=True):
                    st.session_state["editor_page_num"] = max(1, st.session_state["editor_page_num"] - 1)
                    st.rerun()
            with nav_col3:
                curr_sel = st.number_input(
                    "Página activa:",
                    min_value=1,
                    max_value=total_p,
                    value=st.session_state["editor_page_num"],
                    step=1,
                    label_visibility="collapsed"
                )
                if curr_sel != st.session_state["editor_page_num"]:
                    st.session_state["editor_page_num"] = curr_sel
                    st.rerun()
            with nav_col4:
                if st.button("Siguiente ▶️", disabled=(st.session_state["editor_page_num"] >= total_p), use_container_width=True):
                    st.session_state["editor_page_num"] = min(total_p, st.session_state["editor_page_num"] + 1)
                    st.rerun()
            with nav_col5:
                if st.button("Última ⏭️", disabled=(st.session_state["editor_page_num"] >= total_p), use_container_width=True):
                    st.session_state["editor_page_num"] = total_p
                    st.rerun()
            with nav_col6:
                if st.button("🔄 Revertir todo", help="Descartar todas las modificaciones y volver al PDF original", use_container_width=True):
                    st.session_state["current_editing_pdf"] = edit_uploaded.getvalue()
                    st.session_state["saved_interactive_pdf"] = None
                    st.session_state["aviso_censura"] = None
                    st.session_state["last_processed_overlay_ts"] = None
                    st.rerun()
    
            current_page = st.session_state["editor_page_num"] - 1
            curr_page_obj = temp_doc[current_page]
            page_w = float(curr_page_obj.rect.width)
            page_h = float(curr_page_obj.rect.height)
            rot_deg = curr_page_obj.rotation if hasattr(curr_page_obj, "rotation") else 0
            temp_doc.close()
    
            st.caption(f"📄 Editando **Página {current_page + 1} de {total_p}** | Tamaño: **{page_w:.0f} x {page_h:.0f} pt** (Rotación: {rot_deg}°)")
    
            # Barra de Acciones Rápidas sobre la Página (Suite iLovePDF)
            act_col1, act_col2, act_col3, act_col4, act_col5 = st.columns(5)
            with act_col1:
                if st.button("🔄 Girar (+90°)", help="Gira la página activa 90 grados a la derecha", use_container_width=True):
                    new_bytes = rotate_page_bytes(pdf_bytes, current_page, 90)
                    st.session_state["current_editing_pdf"] = new_bytes
                    st.session_state["saved_interactive_pdf"] = new_bytes
                    st.toast(f"Página {current_page + 1} rotada 90°", icon="🔄")
                    st.rerun()
            with act_col2:
                if st.button("➕ Pág. en Blanco", help="Inserta una página en blanco después de esta", use_container_width=True):
                    new_bytes = insert_blank_page_bytes(pdf_bytes, current_page, width=page_w, height=page_h)
                    st.session_state["current_editing_pdf"] = new_bytes
                    st.session_state["saved_interactive_pdf"] = new_bytes
                    st.session_state["editor_page_num"] = current_page + 2
                    st.toast(f"Página en blanco insertada en la posición {current_page + 2}", icon="➕")
                    st.rerun()
            with act_col3:
                if st.button("📄 Duplicar Pág.", help="Crea una copia idéntica de esta página", use_container_width=True):
                    new_bytes = duplicate_page_bytes(pdf_bytes, current_page)
                    st.session_state["current_editing_pdf"] = new_bytes
                    st.session_state["saved_interactive_pdf"] = new_bytes
                    st.session_state["editor_page_num"] = current_page + 2
                    st.toast(f"Página {current_page + 1} duplicada", icon="📄")
                    st.rerun()
            with act_col4:
                if st.button("🗑️ Eliminar Pág.", disabled=(total_p <= 1), help="Elimina esta página del documento", use_container_width=True):
                    new_bytes = delete_page_bytes(pdf_bytes, current_page)
                    st.session_state["current_editing_pdf"] = new_bytes
                    st.session_state["saved_interactive_pdf"] = new_bytes
                    st.session_state["editor_page_num"] = max(1, min(current_page + 1, total_p - 1))
                    st.toast(f"Página eliminada", icon="🗑️")
                    st.rerun()
            with act_col5:
                single_page_pdf = extract_single_page_bytes(pdf_bytes, current_page)
                st.download_button(
                    on_click="ignore",
                    label=f"📑 Extraer Pág. {current_page + 1}",
                    data=single_page_pdf,
                    file_name=f"{Path(edit_uploaded.name).stem}_pag_{current_page + 1}.pdf",
                    mime="application/pdf",
                    use_container_width=True,
                    help="Descarga solo esta página como archivo PDF"
                )
    
            # Renderizar la página actual como imagen para fondo del canvas
            page_pil = render_pdf_page_to_image(pdf_bytes, current_page, dpi=130)
            img_buf = io.BytesIO()
            page_pil.save(img_buf, format="PNG")
            bg_b64 = "data:image/png;base64," + base64.b64encode(img_buf.getvalue()).decode("utf-8")
    
            # 1. LIENZO INTERACTIVO WYSIWYG
            editor_output = pdf_interactive_editor(
                bg_image_base64=bg_b64,
                page_index=current_page,
                page_width=page_w,
                page_height=page_h,
                doc_id=file_sig,
                key=f"visual_canvas_{current_page}"
            )
    
            # Procesar resultado enviado desde el canvas
            if editor_output and isinstance(editor_output, dict):
                overlay_ts = editor_output.get("timestamp")
                last_ts = st.session_state.get("last_processed_overlay_ts")
                if overlay_ts and overlay_ts != last_ts and editor_output.get("figuras"):
                    st.session_state["last_processed_overlay_ts"] = overlay_ts
                    try:
                        doc_edit = fitz.open(stream=pdf_bytes, filetype="pdf")
                        p_edit = doc_edit[current_page]
                        zonas_censura = editor_output.get("redactions") or []
                        quedan_trazos = apply_editor_redactions(p_edit, zonas_censura)
                        apply_editor_figures(p_edit, editor_output["figuras"])
                        saved_pdf = doc_edit.tobytes(deflate=True, garbage=3)
                        doc_edit.close()
                        st.session_state["current_editing_pdf"] = saved_pdf
                        st.session_state["saved_interactive_pdf"] = saved_pdf
                        if quedan_trazos:
                            st.session_state["aviso_censura"] = current_page + 1
                        st.toast("✅ ¡Figuras guardadas correctamente en la página actual!", icon="💾")
                        st.rerun()
                    except Exception as ex:
                        st.error(f"Error procesando figuras: {ex}")
    
            if st.session_state.get("aviso_censura"):
                st.warning(
                    f"⚠️ **Revisa la censura de la página {st.session_state['aviso_censura']}:** el texto y las imágenes se eliminaron, "
                    "pero debajo quedaron líneas de dibujo (por ejemplo, letras de un plano CAD) que aún se podrían recuperar. "
                    "Si es información sensible, convierte la página a imagen antes de compartirla."
                )

            # Botón y estado de descarga
            if st.session_state.get("saved_interactive_pdf"):
                st.success("🎉 ¡Documento PDF con figuras y modificaciones guardadas con éxito!")
                dl_col1, dl_col2 = st.columns([3, 1])
                with dl_col1:
                    st.download_button(
                        on_click="ignore",
                        label="📥 Descargar PDF Editado Completo",
                        data=st.session_state["saved_interactive_pdf"],
                        file_name=f"{Path(edit_uploaded.name).stem}_editado.pdf",
                        mime="application/pdf",
                        type="primary",
                        use_container_width=True
                    )
                with dl_col2:
                    if st.button("🗑️ Descartar Cambios", use_container_width=True):
                        st.session_state["current_editing_pdf"] = edit_uploaded.getvalue()
                        st.session_state["saved_interactive_pdf"] = None
                        st.session_state["aviso_censura"] = None
                        st.rerun()
    
            # Asistente Inteligente Gemini 3.8 Flash para esta página
            with st.expander("🤖 Asistente Gemini 3.8 Flash para esta Página", expanded=False):
                st.caption("Aprovecha la inteligencia artificial de Gemini 3.8 Flash para digitalizar texto escaneado (OCR), resumir, traducir o redactar notas sobre la página activa.")
                gem_c1, gem_c2, gem_c3 = st.columns(3)
                with gem_c1:
                    if st.button("🔍 Extraer Texto (OCR con IA)", use_container_width=True, key=f"btn_ocr_{current_page}"):
                        with st.spinner("Gemini 3.8 Flash digitalizando página con OCR..."):
                            try:
                                res_ocr = gemini_assist_page(pdf_bytes, current_page, action="ocr")
                                st.session_state[f"gem_active_res_{current_page}"] = ("OCR de la Página con Gemini 3.8 Flash", res_ocr)
                            except Exception as ex:
                                st.error(f"Error al conectar con Gemini API: {ex}")
                with gem_c2:
                    if st.button("💡 Resumir esta Página", use_container_width=True, key=f"btn_sum_{current_page}"):
                        with st.spinner("Gemini 3.8 Flash resumiendo puntos clave..."):
                            try:
                                res_sum = gemini_assist_page(pdf_bytes, current_page, action="summary")
                                st.session_state[f"gem_active_res_{current_page}"] = ("Resumen de la Página con Gemini 3.8 Flash", res_sum)
                            except Exception as ex:
                                st.error(f"Error al conectar con Gemini API: {ex}")
                with gem_c3:
                    target_lang = st.selectbox("Traducir página a:", ["Español", "Inglés", "Portugués", "Francés", "Alemán"], key=f"sel_lang_{current_page}")
                    if st.button("🌐 Traducir Página", use_container_width=True, key=f"btn_trans_{current_page}"):
                        with st.spinner(f"Gemini 3.8 Flash traduciendo a {target_lang}..."):
                            try:
                                res_tr = gemini_assist_page(pdf_bytes, current_page, action="translate", target_language=target_lang)
                                st.session_state[f"gem_active_res_{current_page}"] = (f"Traducción a {target_lang}", res_tr)
                            except Exception as ex:
                                st.error(f"Error al conectar con Gemini API: {ex}")
    
                st.markdown("---")
                st.markdown("**✍️ Redactor de Notas / Cláusulas Técnicas con Gemini:**")
                custom_draft = st.text_input(
                    "Instrucción para redactar:",
                    placeholder="Ej: Redacta una nota formal de aprobación técnica para firma de planos.",
                    key=f"input_draft_{current_page}"
                )
                if st.button("✨ Generar Texto con Gemini 3.8 Flash", key=f"btn_draft_{current_page}"):
                    if custom_draft.strip():
                        with st.spinner("Gemini 3.8 Flash redactando texto..."):
                            try:
                                res_dr = gemini_assist_page(pdf_bytes, current_page, action="draft_note", custom_prompt=custom_draft)
                                st.session_state[f"gem_active_res_{current_page}"] = ("Texto Generado para Copiar/Insertar", res_dr)
                            except Exception as ex:
                                st.error(f"Error con Gemini API: {ex}")
    
                if f"gem_active_res_{current_page}" in st.session_state:
                    res_title, res_text = st.session_state[f"gem_active_res_{current_page}"]
                    st.info(f"**{res_title}:**")
                    st.markdown(res_text)
                    st.caption("💡 Puedes copiar este texto y usar la herramienta **🔤 Texto** en el editor de arriba para colocarlo en cualquier posición de la hoja.")
    
# =========================================================================
# PESTAÑA 2: CONVERTIDOR UNIVERSAL (CAD, OFFICE, IMÁGENES)
# =========================================================================
with tabs[1]:
    st.header("⚡ Convertidor Universal de Archivos")
    st.caption("PDF a Word / Excel / PPTX | Word, Excel y PowerPoint a PDF | OCR de escaneos | AutoCAD DWG / DXF | Imágenes")

    hay_office = get_soffice_path() is not None
    tipos = [".pdf"] + CAD + IMAGENES + (EXT_OFFICE if hay_office else [])
    conv_files = st.file_uploader(
        "Selecciona uno o varios archivos del mismo tipo:",
        type=[t[1:] for t in tipos],
        accept_multiple_files=True,
        key="converter_uploader"
    )

    if conv_files:
        exts = {Path(f.name).suffix.lower() for f in conv_files}
        peso = sum(f.size for f in conv_files) / 1024
        if len(conv_files) == 1:
            st.info(f"📄 **Archivo cargado:** `{conv_files[0].name}` ({peso:.1f} KB)")
        else:
            st.info(f"📄 **{len(conv_files)} archivos cargados** ({peso:,.1f} KB en total)")

        opciones_destino = destinos(exts)
        if not opciones_destino:
            st.warning("⚠️ Los archivos son de distinto tipo. Sube juntos solo PDF, solo planos, solo imágenes o solo documentos de Office.")
        else:
            cat = categoria(next(iter(exts)))
            etiqueta = {"pdf": "Convertir PDF a:", "cad": "Convertir plano CAD a:",
                        "imagen": "Convertir imagen a:", "office": "Convertir documento a:"}[cat]
            target_fmt = st.selectbox(etiqueta, list(opciones_destino.values()))
            destino = next(c for c, t in opciones_destino.items() if t == target_fmt)
            conv_opts = {}
            combinar = False

            if destino == "xlsx":
                fmt_num = st.selectbox(
                    "Montos en el PDF:",
                    ["Chile: 1.234.567,89", "Estados Unidos: 1,234,567.89", "Dejar todo como texto"],
                    help="Los montos se guardan como números para poder sumarlos. RUT, fechas y códigos quedan como texto."
                )
                conv_opts["formato_numeros"] = {"C": "cl", "E": "us", "D": "texto"}[fmt_num[0]]
            elif destino in ("ocr_pdf", "ocr_txt"):
                st.caption("Reconoce español e inglés sin usar Gemini ni otro servicio externo. Demora algunos segundos por página.")
            elif cat == "office" and exts & PLANILLAS:
                conv_opts["una_pagina_por_hoja"] = st.checkbox("Excel: ajustar cada hoja a una sola página", value=True)
            elif cat == "imagen" and destino == "pdf":
                hoja = st.selectbox("Tamaño de hoja:", ["Igual a la imagen", "Carta", "A4"])
                conv_opts["hoja_imagen"] = {"Carta": "carta", "A4": "a4"}.get(hoja)
                if len(conv_files) > 1:
                    combinar = st.checkbox("Combinar todas las imágenes en un solo PDF", value=True)
                    if combinar and st.checkbox("Ordenar por nombre de archivo", value=False):
                        conv_files = sorted(conv_files, key=lambda f: f.name.lower())
            elif cat == "cad" and destino == "pdf":
                with st.expander("📐 Opciones Avanzadas CAD", expanded=True):
                    c1, c2 = st.columns(2)
                    with c1:
                        sc = st.selectbox("Láminas / Layouts:", ["📑 Todos los Layouts", "📄 Solo Primera Lámina", "🗺️ Espacio Modelo"])
                        colr = st.selectbox("Estilo de color:", ["Monocromático (Líneas Negras)", "Color original"])
                    with c2:
                        lw = st.selectbox("Grosor de línea:", ["Fino (0.50x)", "Ultrafino (0.25x)", "Normal (1.00x)", "Grueso (1.50x)"])
                        ps = st.selectbox("Tamaño de hoja:", ["Auto (Detectar en CAD)", "A3", "A4", "A2", "A1", "A0", "Carta", "Oficio"])
                        ori = st.radio("Orientación:", ["Horizontal", "Vertical"], horizontal=True)

                    conv_opts["cad"] = {
                        "space_mode": "all_layouts" if "Todos" in sc else ("model" if "Modelo" in sc else "layout"),
                        "color_mode": "monochrome" if "Monocromático" in colr else "color",
                        "lineweight_scale": float(lw.split("(")[1].split("x")[0]),
                        "paper_size": "Auto" if "Auto" in ps else ps.split()[0],
                        "orientation": "portrait" if ori == "Vertical" else "landscape"
                    }

            if st.button("🚀 Iniciar Conversión", type="primary", use_container_width=True, key="btn_run_conversion"):
                total = len(conv_files)
                barra = st.progress(0.0, text="Preparando...")
                errores = []
                with tempfile.TemporaryDirectory() as tmpdir:
                    salida = Path(tmpdir) / "resultado"
                    salida.mkdir()
                    entradas = []
                    for i, f in enumerate(conv_files):
                        # Una subcarpeta por archivo: dos con el mismo nombre no se pisan
                        ruta = Path(tmpdir) / f"{i:03d}" / f.name
                        ruta.parent.mkdir()
                        ruta.write_bytes(f.getbuffer())
                        entradas.append(ruta)

                    if combinar:
                        try:
                            images_to_pdf(entradas, salida / "imagenes_combinadas.pdf", page_size=conv_opts.get("hoja_imagen"))
                        except Exception as err:
                            errores.append(f"No se pudieron combinar: {err}")
                    else:
                        for i, ruta in enumerate(entradas):
                            def progreso(msg, i=i, nombre=ruta.name):
                                if msg.startswith("Advertencia"):
                                    st.warning(f"⚠️ `{nombre}`: {msg}")
                                else:
                                    barra.progress(i / total, text=f"{nombre}: {msg}")
                            progreso(f"archivo {i + 1} de {total}")
                            try:
                                hecho = convertir(ruta, ruta.parent / "salida", destino, conv_opts, progreso)
                                shutil.move(str(hecho), str(nombre_libre(salida / hecho.name)))
                            except Exception as err:
                                errores.append(f"`{ruta.name}`: {err}")
                    barra.empty()

                    for e in errores:
                        st.error(f"❌ Error durante la conversión: {e}")
                    hechos = sorted(salida.iterdir())
                    if hechos:
                        if len(hechos) == 1:
                            final = hechos[0]
                            st.success(f"🎉 Conversión exitosa: `{final.name}`")
                        else:
                            final = Path(shutil.make_archive(str(Path(tmpdir) / "archivos_convertidos"), "zip", salida))
                            st.success(f"🎉 Conversión exitosa: {len(hechos)} de {total} archivos")
                        st.download_button(
                            on_click="ignore",
                            label=f"📥 Descargar {final.name}",
                            data=final.read_bytes(),
                            file_name=final.name,
                            use_container_width=True
                        )

# =========================================================================
# PESTAÑA 3: ORGANIZAR Y OPTIMIZAR PDF (iLovePDF GRATUITO)
# =========================================================================
with tabs[2]:
    st.header("📑 Organizar y Optimizar PDF")
    st.caption("Unir, Dividir, Comprimir (Baja, Recomendada, Extrema), Rotar, Eliminar y Extraer páginas.")

    tool_mode = st.radio(
        "Herramienta:",
        [
            "🔗 Unir PDFs (Merge)",
            "🧩 Ordenar Páginas (Miniaturas)",
            "✂️ Dividir PDF (Split)",
            "⚡ Comprimir PDF (Reducción de tamaño)",
            "🔄 Rotar Páginas",
            "🗑️ Eliminar Páginas",
            "📑 Extraer Páginas",
            "📐 Recortar PDF (Crop)"
        ],
        horizontal=True
    )

    st.markdown("---")

    # 1. UNIR PDF
    if "Unir" in tool_mode:
        st.subheader("🔗 Unir Múltiples PDFs")
        multi_files = st.file_uploader("Selecciona o arrastra 2 o más archivos PDF:", type=["pdf"], accept_multiple_files=True, key="merge_files")
        if multi_files and len(multi_files) >= 2:
            st.write(f"Archivos a unir ({len(multi_files)}):")
            for i, mf in enumerate(multi_files):
                st.caption(f"{i + 1}. `{mf.name}` ({mf.size / 1024:.1f} KB)")

            if st.button("🚀 Unir PDFs Ahora", type="primary"):
                with tempfile.TemporaryDirectory() as td:
                    paths = []
                    for i, mf in enumerate(multi_files):
                        # Una subcarpeta por archivo: dos PDF con el mismo nombre no se pisan
                        p = Path(td) / f"{i:03d}" / mf.name
                        p.parent.mkdir()
                        with open(p, "wb") as f:
                            f.write(mf.getbuffer())
                        paths.append(p)
                    out_merged = Path(td) / "documento_unido.pdf"
                    try:
                        merge_pdfs(paths, out_merged)
                        with open(out_merged, "rb") as rf:
                            data_m = rf.read()
                        st.success("🎉 ¡PDFs unidos exitosamente!")
                        st.download_button(on_click="ignore", label="📥 Descargar PDF Combinado", data=data_m, file_name="documentos_unidos.pdf", mime="application/pdf")
                    except Exception as err:
                        st.error(f"❌ No se pudieron unir: {err}. Si alguno tiene contraseña, desbloquéalo primero en la pestaña 4.")

    # 1b. ORDENAR PÁGINAS CON MINIATURAS
    elif "Ordenar" in tool_mode:
        st.subheader("🧩 Ordenar, Girar y Eliminar Páginas")
        org_f = st.file_uploader("Carga el PDF a ordenar:", type=["pdf"], key="org_file")
        if org_f:
            org_bytes = org_f.getvalue()
            org_id = hashlib.sha256(org_bytes).hexdigest()
            try:
                with st.spinner("Generando miniaturas..."):
                    minis = generar_miniaturas(org_bytes)
            except Exception as err:
                st.error(f"❌ No se pudo abrir el PDF: {err}. Si tiene contraseña, desbloquéalo primero en la pestaña 4.")
            else:
                cambios = page_organizer(miniaturas=minis, doc_id=org_id, key="page_organizer", default=None)
                if cambios and cambios.get("doc_id") == org_id:
                    try:
                        org_res = reorganize_pages(org_bytes, cambios["orden"])
                        st.success(f"🎉 Listo: el PDF quedó con {len(cambios['orden'])} páginas en el nuevo orden.")
                        st.download_button(
                            on_click="ignore",
                            label="📥 Descargar PDF Ordenado",
                            data=org_res,
                            file_name=f"{Path(org_f.name).stem}_ordenado.pdf",
                            mime="application/pdf",
                            type="primary"
                        )
                    except Exception as err:
                        st.error(f"❌ {err}")

    # 2. DIVIDIR PDF
    elif "Dividir" in tool_mode:
        st.subheader("✂️ Dividir PDF por Rangos o Páginas")
        split_f = st.file_uploader("Carga el PDF a dividir:", type=["pdf"], key="split_file")
        if split_f:
            split_opt = st.radio("Modo de división:", ["Por Rangos Específicos (ej: 1-3, 5, 8-10)", "Separar todas las páginas individuales"])
            ranges_val = None
            if "Rangos" in split_opt:
                ranges_val = st.text_input("Ingresa los rangos separados por comas:", "1-2, 3")

            if st.button("🚀 Dividir PDF", type="primary"):
                try:
                    with tempfile.TemporaryDirectory() as td:
                        in_sp = Path(td) / split_f.name
                        with open(in_sp, "wb") as f:
                            f.write(split_f.getbuffer())
                        out_dir = Path(td) / "divididos"
                        created = split_pdf(in_sp, out_dir, ranges=ranges_val if "Rangos" in split_opt else None)
                        zip_res = shutil.make_archive(str(Path(td) / "paginas_divididas"), 'zip', out_dir)
                        with open(zip_res, "rb") as zf:
                            z_bytes = zf.read()
                        st.success(f"🎉 Se crearon {len(created)} archivos PDF.")
                        st.download_button(on_click="ignore", label="📥 Descargar Archivos Divididos (.zip)", data=z_bytes, file_name=f"{in_sp.stem}_dividido.zip", mime="application/zip")
                except ValueError as err:
                    st.error(f"❌ {err}")

    # 3. COMPRIMIR PDF
    elif "Comprimir" in tool_mode:
        st.subheader("⚡ Comprimir PDF")
        st.markdown('<span class="badge-pro">Función Pro de Pago en iLovePDF - 100% Gratis Aquí</span>', unsafe_allow_html=True)
        comp_f = st.file_uploader("Carga el PDF a comprimir:", type=["pdf"], key="comp_file")
        if comp_f:
            clevel = st.select_slider(
                "Nivel de Compresión:",
                options=["low", "recommended", "extreme"],
                value="recommended",
                format_func=lambda x: "💎 Compresión Baja (Máxima Calidad)" if x == "low" else ("⚖️ Compresión Recomendada (Balance Óptimo)" if x == "recommended" else "⚡ Compresión Extrema (Mínimo Peso)")
            )
            if st.button("🚀 Comprimir PDF Ahora", type="primary"):
                with tempfile.TemporaryDirectory() as td:
                    in_cp = Path(td) / comp_f.name
                    with open(in_cp, "wb") as f:
                        f.write(comp_f.getbuffer())
                    out_cp = Path(td) / f"{in_cp.stem}_comprimido.pdf"
                    _, o_sz, c_sz = compress_pdf(in_cp, out_cp, level=clevel)
                    with open(out_cp, "rb") as rf:
                        comp_bytes = rf.read()
                    ahorro = (1.0 - (c_sz / max(o_sz, 1))) * 100.0
                    col_m1, col_m2, col_m3 = st.columns(3)
                    col_m1.metric("Peso Original", f"{o_sz / 1024:.1f} KB")
                    col_m2.metric("Peso Comprimido", f"{c_sz / 1024:.1f} KB")
                    col_m3.metric("Ahorro de Espacio", f"{ahorro:.1f}%")
                    st.download_button(on_click="ignore", label="📥 Descargar PDF Comprimido", data=comp_bytes, file_name=out_cp.name, mime="application/pdf", use_container_width=True)

    # 4. ROTAR PÁGINAS
    elif "Rotar" in tool_mode:
        st.subheader("🔄 Rotar Páginas del PDF")
        rot_f = st.file_uploader("Carga el PDF a rotar:", type=["pdf"], key="rot_file")
        if rot_f:
            rot_deg = st.selectbox("Ángulo de rotación:", [90, 180, 270], format_func=lambda x: f"{x}° en sentido horario")
            if st.button("🚀 Rotar PDF", type="primary"):
                with tempfile.TemporaryDirectory() as td:
                    in_rp = Path(td) / rot_f.name
                    with open(in_rp, "wb") as f:
                        f.write(rot_f.getbuffer())
                    out_rp = Path(td) / f"{in_rp.stem}_rotado.pdf"
                    rotate_pages(in_rp, rot_deg, pages="all", output_path=out_rp)
                    with open(out_rp, "rb") as rf:
                        r_bytes = rf.read()
                    st.success("🎉 ¡Páginas rotadas exitosamente!")
                    st.download_button(on_click="ignore", label="📥 Descargar PDF Rotado", data=r_bytes, file_name=out_rp.name, mime="application/pdf")

    # 5. ELIMINAR / EXTRAER PÁGINAS
    elif "Eliminar" in tool_mode or "Extraer" in tool_mode:
        is_remove = "Eliminar" in tool_mode
        st.subheader(f"{'🗑️ Eliminar' if is_remove else '📑 Extraer'} Páginas del PDF")
        pe_f = st.file_uploader("Carga el archivo PDF:", type=["pdf"], key="pe_file")
        if pe_f:
            pages_str = st.text_input(
                f"Páginas a {'eliminar' if is_remove else 'conservar'} (números y rangos, ej: 1-3, 5, 8-10):",
                "2" if is_remove else "1, 3"
            )
            if st.button(f"🚀 {'Eliminar Páginas' if is_remove else 'Extraer Páginas'}", type="primary"):
                try:
                    with tempfile.TemporaryDirectory() as td:
                        in_pep = Path(td) / pe_f.name
                        with open(in_pep, "wb") as f:
                            f.write(pe_f.getbuffer())
                        import pymupdf
                        with pymupdf.open(in_pep) as d_pep:
                            num_list = expand_page_ranges(pages_str, len(d_pep))
                        out_pep = Path(td) / f"{in_pep.stem}_{'modificado' if is_remove else 'extraido'}.pdf"
                        if is_remove:
                            remove_pages(in_pep, num_list, out_pep)
                        else:
                            extract_pages(in_pep, num_list, out_pep)
                        with open(out_pep, "rb") as rf:
                            pe_bytes = rf.read()
                        st.success("🎉 Documento procesado con éxito.")
                        st.download_button(on_click="ignore", label="📥 Descargar PDF Resultante", data=pe_bytes, file_name=out_pep.name, mime="application/pdf")
                except Exception as e:
                    st.error(f"Error: {e}")

    # 6. RECORTAR PDF
    elif "Recortar" in tool_mode:
        st.subheader("📐 Recortar Márgenes del PDF")
        cr_f = st.file_uploader("Carga el archivo PDF a recortar:", type=["pdf"], key="crop_file")
        if cr_f:
            col_m1, col_m2 = st.columns(2)
            with col_m1:
                m_left = st.slider("Margen Izquierdo (pt):", 0, 150, 20)
                m_top = st.slider("Margen Superior (pt):", 0, 150, 20)
            with col_m2:
                m_right = st.slider("Margen Derecho (pt):", 0, 150, 20)
                m_bottom = st.slider("Margen Inferior (pt):", 0, 150, 20)
            if st.button("🚀 Recortar PDF", type="primary"):
                with tempfile.TemporaryDirectory() as td:
                    in_cr = Path(td) / cr_f.name
                    with open(in_cr, "wb") as f:
                        f.write(cr_f.getbuffer())
                    out_cr = Path(td) / f"{in_cr.stem}_recortado.pdf"
                    crop_pdf(in_cr, out_cr, margins=(m_left, m_top, m_right, m_bottom))
                    with open(out_cr, "rb") as rf:
                        cr_bytes = rf.read()
                    st.success("🎉 PDF recortado exitosamente.")
                    st.download_button(on_click="ignore", label="📥 Descargar PDF Recortado", data=cr_bytes, file_name=out_cr.name, mime="application/pdf")

# =========================================================================
# PESTAÑA 4: SEGURIDAD Y HERRAMIENTAS PRO (iLovePDF PREMIUM)
# =========================================================================
with tabs[3]:
    st.header("🔒 Seguridad y Herramientas Avanzadas")
    st.caption("Cifrado AES-256 bits, Desbloqueo, Marcas de agua, Numeración de páginas y Firma de documentos.")

    sec_tool = st.radio(
        "Herramienta Pro:",
        [
            "🔐 Proteger PDF con Contraseña",
            "🔓 Desbloquear PDF",
            "💧 Añadir Marca de Agua",
            "🔢 Numerar Páginas",
            "✍️ Firmar PDF (Firma Digital / Visual)"
        ],
        horizontal=True
    )
    st.markdown("---")

    # 1. PROTEGER PDF
    if "Proteger" in sec_tool:
        st.subheader("🔐 Proteger PDF con Encriptación Militar AES-256")
        st.markdown('<span class="badge-pro">iLovePDF Premium</span>', unsafe_allow_html=True)
        prot_f = st.file_uploader("Carga el PDF a proteger:", type=["pdf"], key="prot_file")
        if prot_f:
            col_pw1, col_pw2 = st.columns(2)
            with col_pw1:
                pwd_user = st.text_input("Contraseña de Apertura:", type="password")
            with col_pw2:
                pwd_confirm = st.text_input("Confirmar Contraseña:", type="password")

            if st.button("🚀 Encriptar y Proteger PDF", type="primary"):
                if not pwd_user or pwd_user != pwd_confirm:
                    st.error("Las contraseñas no coinciden o están vacías.")
                else:
                    with tempfile.TemporaryDirectory() as td:
                        in_pr = Path(td) / prot_f.name
                        with open(in_pr, "wb") as f:
                            f.write(prot_f.getbuffer())
                        out_pr = Path(td) / f"{in_pr.stem}_protegido.pdf"
                        protect_pdf(in_pr, out_pr, pwd_user)
                        with open(out_pr, "rb") as rf:
                            pr_bytes = rf.read()
                        st.success("🎉 ¡PDF encriptado exitosamente con AES-256 bits!")
                        st.download_button(on_click="ignore", label="📥 Descargar PDF Protegido", data=pr_bytes, file_name=out_pr.name, mime="application/pdf")

    # 2. DESBLOQUEAR PDF
    elif "Desbloquear" in sec_tool:
        st.subheader("🔓 Desbloquear PDF y Eliminar Restricciones")
        unl_f = st.file_uploader("Carga el PDF protegido:", type=["pdf"], key="unl_file")
        if unl_f:
            pwd_unlock = st.text_input("Ingresa la contraseña del documento:", type="password")
            if st.button("🚀 Desbloquear PDF", type="primary"):
                try:
                    with tempfile.TemporaryDirectory() as td:
                        in_ul = Path(td) / unl_f.name
                        with open(in_ul, "wb") as f:
                            f.write(unl_f.getbuffer())
                        out_ul = Path(td) / f"{in_ul.stem}_desbloqueado.pdf"
                        unlock_pdf(in_ul, out_ul, pwd_unlock)
                        with open(out_ul, "rb") as rf:
                            ul_bytes = rf.read()
                        st.success("🎉 PDF desbloqueado. Se han eliminado las contraseñas y restricciones.")
                        st.download_button(on_click="ignore", label="📥 Descargar PDF Desbloqueado", data=ul_bytes, file_name=out_ul.name, mime="application/pdf")
                except Exception as err:
                    st.error(f"Error al desbloquear: {err}")

    # 3. MARCA DE AGUA
    elif "Marca de Agua" in sec_tool:
        st.subheader("💧 Añadir Marca de Agua Personalizada")
        wm_f = st.file_uploader("Carga el PDF para colocar marca de agua:", type=["pdf"], key="wm_file")
        if wm_f:
            col_w1, col_w2 = st.columns(2)
            with col_w1:
                wm_text = st.text_input("Texto de Marca de Agua:", "CONFIDENCIAL")
                wm_angle = st.slider("Ángulo de inclinación:", -90.0, 90.0, 45.0, 5.0)
            with col_w2:
                wm_opacity = st.slider("Opacidad / Transparencia:", 0.05, 1.0, 0.35, 0.05)
                wm_color = st.color_picker("Color de la marca de agua:", "#757575")

            if st.button("🚀 Aplicar Marca de Agua", type="primary"):
                with tempfile.TemporaryDirectory() as td:
                    in_wm = Path(td) / wm_f.name
                    with open(in_wm, "wb") as f:
                        f.write(wm_f.getbuffer())
                    out_wm = Path(td) / f"{in_wm.stem}_marca_agua.pdf"
                    watermark_pdf(in_wm, out_wm, text=wm_text, opacity=wm_opacity, angle=wm_angle, color=wm_color)
                    with open(out_wm, "rb") as rf:
                        wm_bytes = rf.read()
                    st.success("🎉 Marca de agua aplicada en todas las páginas.")
                    st.download_button(on_click="ignore", label="📥 Descargar PDF con Marca de Agua", data=wm_bytes, file_name=out_wm.name, mime="application/pdf")

    # 4. NUMERAR PÁGINAS
    elif "Numerar" in sec_tool:
        st.subheader("🔢 Insertar Numeración de Páginas")
        num_f = st.file_uploader("Carga el PDF a numerar:", type=["pdf"], key="num_file")
        if num_f:
            col_n1, col_n2 = st.columns(2)
            with col_n1:
                pos_choice = st.selectbox(
                    "Ubicación del número:",
                    [
                        "Pie de página - Centro (Recomendado)",
                        "Pie de página - Derecha",
                        "Pie de página - Izquierda",
                        "Encabezado - Centro",
                        "Encabezado - Derecha"
                    ]
                )
                fmt_template = st.text_input("Formato:", "Página {page} de {total}")
            with col_n2:
                num_size = st.slider("Tamaño de Fuente:", 8, 16, 10)
                num_color = st.color_picker("Color de texto:", "#424242")

            pos_key = "bottom_center"
            if "Derecha" in pos_choice and "Pie" in pos_choice:
                pos_key = "bottom_right"
            elif "Izquierda" in pos_choice:
                pos_key = "bottom_left"
            elif "Encabezado" in pos_choice and "Centro" in pos_choice:
                pos_key = "top_center"
            elif "Encabezado" in pos_choice:
                pos_key = "top_right"

            if st.button("🚀 Numerar Páginas", type="primary"):
                with tempfile.TemporaryDirectory() as td:
                    in_nm = Path(td) / num_f.name
                    with open(in_nm, "wb") as f:
                        f.write(num_f.getbuffer())
                    out_nm = Path(td) / f"{in_nm.stem}_numerado.pdf"
                    add_page_numbers(in_nm, out_nm, format_template=fmt_template, position=pos_key, font_size=num_size, color=num_color)
                    with open(out_nm, "rb") as rf:
                        nm_bytes = rf.read()
                    st.success("🎉 Páginas numeradas correctamente.")
                    st.download_button(on_click="ignore", label="📥 Descargar PDF Numerado", data=nm_bytes, file_name=out_nm.name, mime="application/pdf")

    # 5. FIRMAR PDF
    elif "Firmar" in sec_tool:
        st.subheader("✍️ Estampar Firma Digital / Visual en PDF")
        st.markdown('<span class="badge-pro">iLovePDF Sign</span>', unsafe_allow_html=True)
        sign_doc = st.file_uploader("1. Carga el documento a firmar:", type=["pdf"], key="sign_doc")
        sign_img = st.file_uploader("2. Carga la imagen de tu firma o rúbrica (.png o .jpg):", type=["png", "jpg", "jpeg"], key="sign_img")

        if sign_doc and sign_img:
            col_sg1, col_sg2 = st.columns(2)
            with col_sg1:
                page_to_sign = st.number_input("Página donde estampar la firma:", min_value=1, value=1) - 1
                pos_x = st.slider("Posición Horizontal X:", 0, 500, 350)
            with col_sg2:
                pos_y = st.slider("Posición Vertical Y:", 0, 800, 650)
                stamp_w = st.slider("Ancho de la firma:", 50, 250, 140)
                stamp_h = st.slider("Alto de la firma:", 20, 150, 60)

            if st.button("🚀 Estampar Firma y Certificar", type="primary"):
                with tempfile.TemporaryDirectory() as td:
                    in_sg = Path(td) / sign_doc.name
                    with open(in_sg, "wb") as f:
                        f.write(sign_doc.getbuffer())
                    out_sg = Path(td) / f"{in_sg.stem}_firmado.pdf"

                    figs_dict = {
                        page_to_sign: [
                            {
                                "type": "signature",
                                "x": pos_x, "y": pos_y, "w": stamp_w, "h": stamp_h,
                                "data": sign_img.getvalue()
                            }
                        ]
                    }
                    apply_all_figures_to_pdf(in_sg, out_sg, figs_dict)
                    with open(out_sg, "rb") as rf:
                        sg_bytes = rf.read()
                    st.success("🎉 ¡Firma estampada con éxito!")
                    st.download_button(on_click="ignore", label="📥 Descargar PDF Firmado", data=sg_bytes, file_name=out_sg.name, mime="application/pdf")

# =========================================================================
# PESTAÑA 5: ASISTENTE GEMINI AI (gemini-3.8-flash)
# =========================================================================
with tabs[4]:
    st.header("🤖 Asistente Inteligente Gemini AI")
    st.caption("Potenciado por Google Gemini 3.8 Flash con ventana de contexto de 1M de tokens.")

    if not gemini_active:
        st.warning("⚠️ La variable de entorno `GEMINI_API_KEY` no está configurada. Por favor configúrala para habilitar las funciones de IA.")
    else:
        ai_f = st.file_uploader("Carga el PDF para procesar con IA:", type=["pdf"], key="gemini_pdf_uploader")

        if ai_f:
            ai_bytes = ai_f.getvalue()
            ai_task = st.radio(
                "Selecciona la tarea inteligente a realizar:",
                [
                    "🔍 OCR Inteligente (Extraer texto de PDFs escaneados y tablas)",
                    "📋 Resumen Ejecutivo y Puntos Críticos",
                    "💬 Chat con el PDF (Preguntarle al documento)",
                    "🌐 Traducir Documento"
                ],
                horizontal=True
            )
            st.markdown("---")

            # 1. OCR INTELIGENTE
            if "OCR" in ai_task:
                st.subheader("🔍 OCR Multimodal con Gemini 3.8 Flash")
                st.info("Reconoce texto mecanografiado, notas manuscritas, tablas y sellos incluso en scans borrosos.")
                if st.button("🚀 Iniciar OCR Inteligente", type="primary"):
                    with st.spinner("Gemini 3.8 Flash está leyendo y transcribiendo el documento..."):
                        try:
                            ocr_result = gemini_ocr_pdf(ai_bytes)
                            st.markdown("### 📄 Texto y Tablas Extraídas:")
                            st.markdown(ocr_result)
                            st.download_button(
                                on_click="ignore",
                                label="📥 Descargar Transcripción (.txt / Markdown)",
                                data=ocr_result,
                                file_name=f"{Path(ai_f.name).stem}_OCR.md",
                                mime="text/markdown"
                            )
                        except Exception as e:
                            st.error(f"Error durante OCR: {e}")

            # 2. RESUMEN EJECUTIVO
            elif "Resumen" in ai_task:
                st.subheader("📋 Resumen Ejecutivo y Hallazgos")
                sum_type = st.selectbox("Formato del resumen:", ["Resumen Ejecutivo Estructurado", "Puntos Críticos (Bullet Points)", "Análisis Profundo Sección por Sección"])
                type_code = "bullets" if "Puntos" in sum_type else ("deep" if "Profundo" in sum_type else "executive")

                if st.button("🚀 Generar Resumen con Gemini", type="primary"):
                    with st.spinner("Analizando documento con Gemini 3.8 Flash..."):
                        try:
                            summary_res = gemini_summarize_pdf(ai_bytes, summary_type=type_code)
                            st.markdown(summary_res)
                            st.download_button(
                                on_click="ignore",
                                label="📥 Descargar Resumen (.md)",
                                data=summary_res,
                                file_name=f"{Path(ai_f.name).stem}_resumen.md",
                                mime="text/markdown"
                            )
                        except Exception as e:
                            st.error(f"Error al resumir: {e}")

            # 3. CHAT CON EL PDF
            elif "Chat" in ai_task:
                st.subheader("💬 Pregúntale a tu Documento PDF")
                if "chat_messages" not in st.session_state:
                    st.session_state["chat_messages"] = []

                # Mostrar historial
                for msg in st.session_state["chat_messages"]:
                    with st.chat_message(msg["role"]):
                        st.markdown(msg["content"])

                user_q = st.chat_input("Escribe tu pregunta sobre el contenido del PDF...")
                if user_q:
                    st.session_state["chat_messages"].append({"role": "user", "content": user_q})
                    with st.chat_message("user"):
                        st.markdown(user_q)

                    with st.chat_message("assistant"):
                        with st.spinner("Consultando al documento..."):
                            try:
                                ans = gemini_chat_with_pdf(ai_bytes, user_q, chat_history=st.session_state["chat_messages"])
                                st.markdown(ans)
                                st.session_state["chat_messages"].append({"role": "assistant", "content": ans})
                            except Exception as e:
                                st.error(f"Error: {e}")

            # 4. TRADUCIR
            elif "Traducir" in ai_task:
                st.subheader("🌐 Traducción Inteligente de Documento")
                target_lang = st.selectbox("Idioma de destino:", ["Español", "Inglés", "Francés", "Alemán", "Portugués", "Italiano", "Chino Mandarín", "Japonés"])
                if st.button("🚀 Traducir Documento Ahora", type="primary"):
                    with st.spinner(f"Traduciendo a {target_lang} con Gemini 3.8 Flash..."):
                        try:
                            trans_res = gemini_translate_pdf_text(ai_bytes, target_language=target_lang)
                            st.markdown(trans_res)
                            st.download_button(
                                on_click="ignore",
                                label="📥 Descargar Traducción (.md)",
                                data=trans_res,
                                file_name=f"{Path(ai_f.name).stem}_traducido_{target_lang}.md",
                                mime="text/markdown"
                            )
                        except Exception as e:
                            st.error(f"Error al traducir: {e}")
