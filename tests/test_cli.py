"""CLI 스모크 테스트.

`cli.py` 는 다른 테스트에서 import 되지 않아, 여기 들어간 구문 오류가
전체 스위트를 통과해 버린 적이 있다 (2026-11-26). 최소한의 가드를 둔다.
네트워크나 API 호출은 하지 않는다 (--help 로 파서만 확인).
"""
import pytest

from luvfume import cli


def test_module_imports():
    """구문 오류 / import 시점 오류를 잡는다."""
    assert callable(cli.main)


@pytest.mark.parametrize("sub", ["led-spec", "eeg-check", "record", "analyze",
                                 "generate", "postprocess", "run"])
def test_subcommand_help(sub, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main([sub, "--help"])
    assert e.value.code == 0
    assert sub.split("-")[0] in capsys.readouterr().out


def test_generate_has_out_flag(capsys):
    """같은 이미지를 조건만 바꿔 여러 번 뽑을 때 출력 폴더가 겹치지 않아야 한다."""
    with pytest.raises(SystemExit):
        cli.main(["generate", "--help"])
    out = capsys.readouterr().out
    for flag in ("--out", "--prompt", "--provider", "--emotion",
                 "--raw-prompt", "--end-image", "--duration",
                 "--aspect-ratio", "--resolution", "--no-postprocess"):
        assert flag in out, flag


def test_run_loop_survives_session_error(monkeypatch, capsys):
    """한 세션의 예외가 `luvfume run` 루프를 멈추지 않는다 (디스크·네트워크 없음: Popup 을 가짜로)."""
    from types import SimpleNamespace

    import luvfume.pipeline as pipeline

    calls = []

    class FakePopup:
        def __init__(self, cfg, seed=None):
            pass

        def run_session(self, rec, on_image=None, on_video=None):
            calls.append(rec)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return SimpleNamespace(emotion={"label": "joy"}, image={"file": "x.jpg"}, video="v.mp4",
                                   fallback_used=None)

    monkeypatch.setattr(pipeline, "Popup", FakePopup)
    cli.main(["run", "--simulate", "--repeat", "2"])
    assert len(calls) == 2
    io = capsys.readouterr()
    assert "boom" in io.err and "=> joy" in io.out
