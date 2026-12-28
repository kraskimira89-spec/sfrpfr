"""ABBYY FineReader Hot Folder: файл в IN → результат в OUT (poll + timeout)."""

from __future__ import annotations

import logging
import shutil
import time
import uuid
from pathlib import Path

from sfrfr.core.config import get_settings

logger = logging.getLogger(__name__)

_OUTPUT_SUFFIXES = (".txt", ".xml", ".pdf", ".rtf")


def is_configured() -> bool:
    settings = get_settings()
    return bool(str(settings.abbyy_hotfolder_in or "").strip()) and bool(
        str(settings.abbyy_hotfolder_out or "").strip()
    )


def recognize_file_if_configured(source: Path | str) -> str | None:
    """OCR через Hot Folder, если заданы пути в env. Иначе None."""
    if not is_configured():
        return None
    settings = get_settings()
    return recognize_file(
        Path(source),
        in_dir=Path(settings.abbyy_hotfolder_in),
        out_dir=Path(settings.abbyy_hotfolder_out),
        timeout_sec=float(settings.abbyy_hotfolder_timeout_sec),
        poll_sec=float(settings.abbyy_hotfolder_poll_sec),
    )


def recognize_file(
    source: Path,
    *,
    in_dir: Path,
    out_dir: Path,
    timeout_sec: float,
    poll_sec: float,
) -> str | None:
    """Копия в IN, ожидание файла в OUT с тем же stem. Текст или None."""
    src = Path(source)
    if not src.is_file():
        logger.warning("abbyy hotfolder: source missing %s", src.name)
        return None
    if not in_dir.is_dir() or not out_dir.is_dir():
        logger.warning("abbyy hotfolder: in/out dirs not ready")
        return None

    suffix = src.suffix.lower() or ".bin"
    job_name = f"sfrfr-{uuid.uuid4().hex[:12]}{suffix}"
    in_path = in_dir / job_name
    stem = in_path.stem
    try:
        shutil.copy2(src, in_path)
    except OSError as exc:
        logger.warning("abbyy hotfolder copy failed: %s", exc)
        return None

    deadline = time.monotonic() + max(0.5, timeout_sec)
    poll = max(0.2, poll_sec)
    while time.monotonic() < deadline:
        text = _first_output_text(out_dir, stem)
        if text:
            # IN не удаляем: ABBYY забирает файл в processed после распознавания.
            return text
        time.sleep(poll)
    try:
        in_path.unlink(missing_ok=True)
    except OSError:
        pass
    return None


def _first_output_text(out_dir: Path, stem: str) -> str | None:
    candidates = sorted(
        p for p in out_dir.glob(f"{stem}*") if p.is_file() and p.suffix.lower() in _OUTPUT_SUFFIXES
    )
    for path in candidates:
        text = _read_output_text(path)
        if text:
            return text
    return None


def _read_output_text(path: Path) -> str:
    suffix = path.suffix.lower()
    try:
        if suffix == ".txt" or suffix == ".rtf":
            raw = path.read_text(encoding="utf-8", errors="ignore").strip()
            if suffix == ".rtf" and raw.startswith("{\\rtf"):
                return _strip_rtf(raw)
            return raw
        if suffix == ".xml":
            raw = path.read_text(encoding="utf-8", errors="ignore")
            return _rough_xml_text(raw)
        if suffix == ".pdf":
            return _pdf_text_layer(path)
    except OSError as exc:
        logger.debug("abbyy out read failed %s: %s", path.name, exc)
    return ""


def _pdf_text_layer(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        reader = PdfReader(str(path))
        chunks = [(page.extract_text() or "").strip() for page in reader.pages]
        return "\n".join(c for c in chunks if c).strip()
    except Exception:  # noqa: BLE001
        return ""


def _rough_xml_text(raw: str) -> str:
    """Минимальная вытяжка текста из ABBYY XML без полного парсера."""
    import re

    parts = re.findall(r">([^<>]{2,})<", raw)
    cleaned = [p.strip() for p in parts if p.strip() and not p.strip().startswith("?")]
    return "\n".join(cleaned).strip()


def _strip_rtf(raw: str) -> str:
    import re

    text = re.sub(r"\\[a-z]+\d*\s?", "", raw)
    text = text.replace("{", "").replace("}", "")
    return " ".join(text.split()).strip()