"""mindroom.printing: 카드 크기·이름 영역, 시뮬레이션 프린터, 윈도우 프린터(없는 프린터 경로만). 실제 인쇄는 하지 않는다."""
from dataclasses import replace
from datetime import datetime

import numpy as np
import pytest

from mindroom import printing
from mindroom.assets import load_library
from mindroom.printing import CardData, SimPrinter, WindowsPrinter, make_printer, render_card
from mindroom.settings import load_settings

LABELS = {"focus": "집중", "arousal": "각성", "relax": "이완", "valence": "긍정", "drowsy": "졸림", "interest": "흥미"}
METRICS = {"focus": 62, "arousal": 48, "relax": 55, "valence": 71, "drowsy": 20, "interest": 66}


def _cfg(tmp_path, **printer):
    return load_settings("sim", overrides={
        "paths": {"sessions_dir": str(tmp_path / "sessions")},
        "mindroom": {"storage": {"data_dir": str(tmp_path / "data")}, "media": {"root": str(tmp_path / "media")},
                     "assets": {"images_dir": str(tmp_path / "images")}, "printer": printer}})


def _data(cfg, **kw):
    lib = load_library(cfg)
    d = CardData(name="홍길동", when=datetime(2026, 12, 2, 15, 30), product=lib.products["eau_swamp"], quadrant="calm",
                 label_ko="차분함", valence=-0.4, arousal=-0.3, metrics=dict(METRICS), metric_labels=dict(LABELS), session_no=42)
    return replace(d, **kw)


def test_card_size_and_name_region(tmp_path):
    cfg = _cfg(tmp_path)
    a = render_card(_data(cfg), cfg)
    assert a.size == (1240, 1844) and a.mode == "RGB"
    a.save(tmp_path / "card.png")                     # 육안 확인용 (tmp)
    b = render_card(_data(cfg, name="김철수"), cfg)
    diff = np.abs(np.asarray(a, np.int16) - np.asarray(b, np.int16)).sum(axis=2)
    rows = np.nonzero(diff.any(axis=1))[0]
    assert rows.size and rows.min() > 1844 - 200      # 이름은 맨 아래 줄에만 그려진다


def test_card_quadrant_metrics_notes(tmp_path):
    cfg = _cfg(tmp_path)
    base = np.asarray(render_card(_data(cfg), cfg))
    other = np.asarray(render_card(_data(cfg, quadrant="flutter", label_ko="설렘", valence=0.5, arousal=0.5), cfg))
    assert (base != other).any()
    lib = load_library(cfg)
    p = lib.products["eau_swamp"]
    empty = replace(p, notes={"top": "", "middle": None, "base": " "})
    assert (np.asarray(render_card(_data(cfg, product=empty), cfg)) == base).all()        # 빈 노트는 생략
    filled = replace(p, notes={"top": "블랙베리", "middle": "", "base": "머스크"})
    assert (np.asarray(render_card(_data(cfg, product=filled), cfg)) != base).any()
    odd = _data(cfg, metrics={"focus": 150}, metric_labels={"focus": "집중", "x": "기타"})  # 범위 밖·누락 값도 그린다
    render_card(odd, cfg)


def test_card_other_paper_size(tmp_path):
    cfg = _cfg(tmp_path, paper_px=[620, 922])
    assert render_card(_data(cfg), cfg).size == (620, 922)


def test_sim_printer(tmp_path):
    p = make_printer(_cfg(tmp_path))
    assert isinstance(p, SimPrinter) and p.status()["ok"]
    f = tmp_path / "card.png"
    f.write_bytes(b"png")
    assert p.print_image(f) == "sim_saved"
    with pytest.raises(FileNotFoundError):
        p.print_image(tmp_path / "missing.png")
    out = SimPrinter(tmp_path / "out")
    assert out.print_image(f) == "sim_saved" and (tmp_path / "out" / "card.png").exists()


def test_windows_printer_missing(tmp_path):
    p = make_printer(_cfg(tmp_path, driver="windows", name="__mindroom_no_such_printer__"))
    assert isinstance(p, WindowsPrinter) and p.name == "__mindroom_no_such_printer__"
    st = p.status()
    assert st["ok"] is False and "__mindroom_no_such_printer__" in st["message"]
    f = tmp_path / "card.png"
    f.write_bytes(b"png")
    with pytest.raises(RuntimeError):                  # 상태가 나쁘면 인쇄 요청 전에 멈춘다
        p.print_image(f)


def test_windows_printer_without_pywin32(monkeypatch):
    def no_pywin32():
        raise ImportError("no win32print")
    monkeypatch.setattr(printing.WindowsPrinter, "_win32", staticmethod(no_pywin32))
    st = WindowsPrinter("DP-DS620").status()
    assert st["ok"] is False and "pywin32" in st["message"]
