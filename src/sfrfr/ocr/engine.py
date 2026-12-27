"""OCR: текст из txt/изображений/PDF (Tesseract + pypdf)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

logger = logging.getLogger(__name__)

from sfrfr.core.config import get_settings

_TEXT_SUFFIXES = {".txt", ".md", ".csv"}
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
_DOCX_SUFFIXES = {".docx"}


def extract_text(path: Path | str) -> str:
    """Извлечь текст из файла. При ошибках OCR — понятное сообщение, без падения пайплайна."""
    file_path = Path(path)
    if not file_path.exists():
        return f"[ocr_error] файл не найден: {file_path.name}"

    suffix = file_path.suffix.lower()
    if suffix in _TEXT_SUFFIXES:
        return file_path.read_text(encoding="utf-8", errors="ignore").strip()

    if suffix == ".pdf":
        return _extract_pdf(file_path)

    if suffix in _IMAGE_SUFFIXES:
        return _extract_image(file_path)

    if suffix in _DOCX_SUFFIXES:
        return _extract_docx(file_path)

    # неизвестный тип — пробуем как текст
    try:
        return file_path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return f"[ocr_error] неподдерживаемый тип: {suffix or 'unknown'}"


def _extract_docx(path: Path) -> str:
    try:
        from docx import Document
    except ImportError:
        return "[ocr_error] python-docx не установлен"

    try:
        document = Document(str(path))
        parts: list[str] = []
        title = str(getattr(document.core_properties, "title", "") or "").strip()
        if title:
            parts.append(title)
        parts.extend(p.text.strip() for p in document.paragraphs if p.text and p.text.strip())
        for table in document.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                if cells:
                    parts.append(" ".join(cells))
        # Колонтитулы — часто там заголовок «Трудовая книжка».
        for section in document.sections:
            for header_footer in (section.header, section.footer):
                try:
                    for p in header_footer.paragraphs:
                        raw = (p.text or "").strip()
                        if raw:
                            parts.append(raw)
                except Exception:  # noqa: BLE001
                    continue
        return "\n".join(parts).strip() or "[ocr_empty] docx без текста"
    except Exception as exc:  # noqa: BLE001
        return f"[ocr_error] docx: {exc}"


def extract_texts(paths: Sequence[Path | str]) -> list[str]:
    return [extract_text(p) for p in paths]


def _abbyy_then_tesseract_image(path: Path, image: object) -> str:
    engine = get_settings().ocr_engine.strip().lower()
    if engine == "abbyy_hotfolder":
        try:
            from sfrfr.ocr.adapters.abbyy_hotfolder import recognize_file_if_configured

            text = recognize_file_if_configured(path)
            if text:
                return text.strip()
        except Exception as exc:  # noqa: BLE001
            logger.debug("abbyy image ocr skipped: %s", exc)
    return _ocr_pil(image)


def _extract_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return "[ocr_error] pypdf не установлен"

    try:
        reader = PdfReader(str(path))
        chunks = [(page.extract_text() or "").strip() for page in reader.pages]
        text = "\n".join(c for c in chunks if c).strip()
        if text:
            return text
    except Exception as exc:  # noqa: BLE001
        return f"[ocr_error] pdf: {exc}"

    engine = get_settings().ocr_engine.strip().lower()
    if engine == "abbyy_hotfolder":
        try:
            from sfrfr.ocr.adapters.abbyy_hotfolder import recognize_file_if_configured

            abbyy_text = recognize_file_if_configured(path)
            if abbyy_text:
                return abbyy_text.strip()
        except Exception as exc:  # noqa: BLE001
            logger.debug("abbyy pdf ocr skipped: %s", exc)

    # текстового слоя нет — пробуем rasterize + tesseract (нужен poppler)
    try:
        from pdf2image import convert_from_path
    except ImportError:
        return "[ocr_empty] PDF без текстового слоя (pdf2image недоступен)"

    try:
        images = convert_from_path(str(path), dpi=200)
    except Exception as exc:  # noqa: BLE001
        return f"[ocr_error] pdf2image: {exc}"

    parts = [_ocr_pil(img) for img in images]
    joined = "\n".join(p for p in parts if p).strip()
    return joined or "[ocr_empty] PDF: текст не распознан"


def _extract_image(path: Path) -> str:
    try:
        from PIL import Image
    except ImportError:
        return "[ocr_error] pillow не установлен"

    try:
        image = Image.open(path)
    except Exception as exc:  # noqa: BLE001
        return f"[ocr_error] image open: {exc}"

    text = _abbyy_then_tesseract_image(path, image)
    return text or f"[ocr_empty] изображение без текста: {path.name}"


def _sniff_suffix(data: bytes, filename: str) -> str:
    """Расширение по имени или magic bytes (MAX часто шлёт «document» без суффикса)."""
    suffix = Path(filename or "document.bin").suffix.lower()
    if suffix in _TEXT_SUFFIXES | _IMAGE_SUFFIXES | _DOCX_SUFFIXES | {".pdf", ".doc"}:
        return suffix
    head = data[:8] if data else b""
    if head.startswith(b"%PDF"):
        return ".pdf"
    # DOCX = ZIP (PK); старый .doc — OLE, здесь не парсим.
    if head.startswith(b"PK"):
        return ".docx"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return ".doc"
    return suffix or ".bin"


def extract_text_from_bytes(data: bytes, filename: str) -> str:
    """OCR из байтов (чек из MAX/кабинета) через временный файл."""
    import tempfile

    suffix = _sniff_suffix(data, filename)
    if suffix == ".doc":
        return "[ocr_error] формат .doc не поддерживается — нужен .docx или PDF"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(data)
            tmp_path = Path(tmp.name)
        return extract_text(tmp_path)
    except Exception as exc:  # noqa: BLE001
        return f"[ocr_error] bytes: {exc}"
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _ocr_pil(image: object) -> str:
    settings = get_settings()
    try:
        import pytesseract
    except ImportError:
        return "[ocr_error] pytesseract не установлен"

    try:
        return (pytesseract.image_to_string(image, lang=settings.tesseract_lang) or "").strip()
    except Exception as exc:  # noqa: BLE001
        # часто: нет бинарника tesseract в PATH
        return f"[ocr_error] tesseract: {exc}"
