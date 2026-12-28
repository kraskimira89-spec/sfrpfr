"""ABBYY Hot Folder OCR adapter (mock IN/OUT на файловой системе)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from sfrfr.ocr.adapters import abbyy_hotfolder as abbyy
from sfrfr.ocr.engine import extract_text


def _fake_processor(in_dir: Path, out_dir: Path, *, delay: float = 0.05) -> threading.Thread:
    """Имитация ABBYY: .txt в OUT с тем же stem, что у файла в IN."""

    def _run() -> None:
        while True:
            for src in list(in_dir.glob("sfrfr-*")):
                if not src.is_file():
                    continue
                time.sleep(delay)
                out_dir.joinpath(f"{src.stem}.txt").write_text(
                    "распознанный текст ABBYY", encoding="utf-8"
                )
                try:
                    src.unlink()
                except OSError:
                    pass
            time.sleep(0.02)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    return thread


def test_recognize_success_txt(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()
    _fake_processor(in_dir, out_dir)
    source = tmp_path / "scan.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\n")

    text = abbyy.recognize_file(
        source,
        in_dir=in_dir,
        out_dir=out_dir,
        timeout_sec=5.0,
        poll_sec=0.05,
    )
    assert text == "распознанный текст ABBYY"


def test_recognize_timeout_returns_none(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()
    source = tmp_path / "page.tif"
    source.write_bytes(b"TIFF")

    text = abbyy.recognize_file(
        source,
        in_dir=in_dir,
        out_dir=out_dir,
        timeout_sec=0.2,
        poll_sec=0.05,
    )
    assert text is None
    assert list(in_dir.glob("sfrfr-*")) == []


def test_recognize_success_does_not_delete_in(tmp_path: Path) -> None:
    """Успех: файл в IN остаётся — его переносит ABBYY в processed."""

    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    def _out_only() -> None:
        while True:
            for src in list(in_dir.glob("sfrfr-*")):
                if not src.is_file():
                    continue
                out_path = out_dir / f"{src.stem}.txt"
                if not out_path.is_file():
                    time.sleep(0.03)
                    out_path.write_text("текст без unlink IN", encoding="utf-8")
            time.sleep(0.02)

    threading.Thread(target=_out_only, daemon=True).start()
    source = tmp_path / "scan.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\n")

    text = abbyy.recognize_file(
        source,
        in_dir=in_dir,
        out_dir=out_dir,
        timeout_sec=5.0,
        poll_sec=0.05,
    )
    assert text == "текст без unlink IN"
    assert len(list(in_dir.glob("sfrfr-*"))) == 1


def test_engine_falls_back_to_tesseract_when_abbyy_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(
        "sfrfr.ocr.engine.get_settings",
        lambda: SimpleNamespace(
            ocr_engine="abbyy_hotfolder",
            tesseract_lang="rus+eng",
            abbyy_hotfolder_in=str(tmp_path / "in"),
            abbyy_hotfolder_out=str(tmp_path / "out"),
            abbyy_hotfolder_timeout_sec=0.15,
            abbyy_hotfolder_poll_sec=0.05,
        ),
    )
    monkeypatch.setattr(
        "sfrfr.ocr.adapters.abbyy_hotfolder.get_settings",
        lambda: SimpleNamespace(
            abbyy_hotfolder_in=str(tmp_path / "in"),
            abbyy_hotfolder_out=str(tmp_path / "out"),
            abbyy_hotfolder_timeout_sec=0.15,
            abbyy_hotfolder_poll_sec=0.05,
        ),
    )
    monkeypatch.setattr("sfrfr.ocr.engine._ocr_pil", lambda _img: "tesseract fallback")
    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()

    from PIL import Image

    img = tmp_path / "x.png"
    Image.new("RGB", (2, 2), color="white").save(img)
    out = extract_text(img)
    assert "tesseract fallback" in out


def test_is_configured_requires_both_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(
        "sfrfr.ocr.adapters.abbyy_hotfolder.get_settings",
        lambda: SimpleNamespace(
            abbyy_hotfolder_in="",
            abbyy_hotfolder_out=str(tmp_path),
        ),
    )
    assert abbyy.is_configured() is False

    monkeypatch.setattr(
        "sfrfr.ocr.adapters.abbyy_hotfolder.get_settings",
        lambda: SimpleNamespace(
            abbyy_hotfolder_in=str(tmp_path / "in"),
            abbyy_hotfolder_out=str(tmp_path / "out"),
        ),
    )
    assert abbyy.is_configured() is True