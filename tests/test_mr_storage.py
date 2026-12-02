"""mindroom.storage: auto → FileStore, 분리 저장, purge / close_dangling / mirror."""
import json
from datetime import datetime

import pytest

from mindroom.settings import load_settings
from mindroom.storage import FileStore, StoreUnavailable, SupabaseStore, make_store


@pytest.fixture(autouse=True)
def _no_supabase(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)


def _cfg(tmp_path, **storage):
    return load_settings("sim", overrides={
        "paths": {"sessions_dir": str(tmp_path / "sessions")},
        "mindroom": {"storage": {"data_dir": str(tmp_path / "data"), **storage}, "media": {"root": str(tmp_path / "media")},
                     "assets": {"images_dir": str(tmp_path / "images")}}})


def test_auto_without_supabase_is_filestore(tmp_path):
    s = make_store(_cfg(tmp_path))
    assert isinstance(s, FileStore) and s.name == "files"
    assert s.data_dir == tmp_path / "data"
    assert isinstance(make_store(_cfg(tmp_path, backend="supabase")), FileStore)   # 명시해도 멈추지 않는다
    assert isinstance(make_store(_cfg(tmp_path, backend="files")), FileStore)


def test_supabase_placeholder(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    with pytest.raises(StoreUnavailable):
        SupabaseStore(cfg)
    monkeypatch.setenv("SUPABASE_URL", "https://example.invalid")
    monkeypatch.setenv("SUPABASE_KEY", "test")
    s = SupabaseStore(cfg)
    with pytest.raises(NotImplementedError):
        s.ping()
    with pytest.raises(NotImplementedError):
        s.save_session("x", {})
    assert isinstance(make_store(cfg), FileStore)                 # ping 실패 → 파일


def test_default_data_dir_is_next_to_sessions(tmp_path):
    cfg = _cfg(tmp_path, data_dir="")
    assert make_store(cfg).data_dir == tmp_path / "mindroom"


def test_session_and_private_are_separate(tmp_path):
    s = FileStore(tmp_path / "d")
    sid = "20261202_153000_123"
    s.save_session(sid, {"session_id": sid, "name": "홍길동", "product_id": "eau_swamp"})
    rec = s.load_session(sid)
    assert rec == {"session_id": sid, "product_id": "eau_swamp"}       # 이름은 익명 기록에 남지 않는다
    s.save_private(sid, {"name": "홍길동", "consent_version": "v1"}, b"\x89PNGfake")
    pd = tmp_path / "d" / "private" / sid
    assert json.loads((pd / "person.json").read_text(encoding="utf-8"))["name"] == "홍길동"
    assert (pd / "signature.png").read_bytes() == b"\x89PNGfake"
    assert s.session_dir(sid) == tmp_path / "d" / "sessions" / sid
    assert s.private_dir(sid) == pd
    assert "홍길동" not in (tmp_path / "d" / "sessions" / sid / "session.json").read_text(encoding="utf-8")
    assert s.load_session("20261202_000000_000") is None
    with pytest.raises(ValueError):
        s.load_session("nope")


def test_list_and_close_dangling(tmp_path):
    s = FileStore(tmp_path / "d")
    s.save_session("20261201_100000_000", {"ended_at": "2026-12-01T10:05:00"})
    s.save_session("20261202_100000_000", {})
    s.save_session("20261203_100000_000", {})
    (s.session_dir("20261204_100000_000") / "session.json").write_text("{broken", encoding="utf-8")
    lst = s.list_sessions()
    assert [r["session_id"] for r in lst] == ["20261203_100000_000", "20261202_100000_000", "20261201_100000_000"]
    assert len(s.list_sessions(limit=1)) == 1
    assert s.close_dangling() == 2
    r = s.load_session("20261202_100000_000")
    assert r["aborted"] is True and r["ended_at"]
    assert "aborted" not in s.load_session("20261201_100000_000")
    assert s.close_dangling() == 0


def test_purge_expired(tmp_path):
    s = FileStore(tmp_path / "d")
    old = "20200101_000000_000"
    new = datetime.now().strftime("%Y%m%d_%H%M%S_000")
    for sid in (old, new):
        s.save_session(sid, {})
        s.save_private(sid, {"name": "x"}, None)
    assert s.purge_expired(30) == 1
    assert not (tmp_path / "d" / "sessions" / old).exists() and not (tmp_path / "d" / "private" / old).exists()
    assert s.load_session(new) == {} and (tmp_path / "d" / "private" / new / "person.json").exists()
    assert s.purge_expired(0) == 0


def test_mirror(tmp_path):
    s = FileStore(tmp_path / "d", mirror_dir=tmp_path / "nas")
    sid = "20261202_153000_123"
    s.save_session(sid, {"a": 1})
    s.save_private(sid, {"name": "x"}, b"png")
    s.mirror(sid)
    assert json.loads((tmp_path / "nas" / "sessions" / sid / "session.json").read_text(encoding="utf-8")) == {"a": 1}
    assert not (tmp_path / "nas" / "private").exists()          # 이름·서명은 미러하지 않는다
    s.mirror("../private")                                        # 잘못된 sid 도 조용히 (복사 없음)
    assert not (tmp_path / "nas" / "private").exists()
    FileStore(tmp_path / "d").mirror(sid)                 # mirror_dir 없음 → 아무 일 없음
    (tmp_path / "blocked").write_text("file", encoding="utf-8")
    FileStore(tmp_path / "d", mirror_dir=tmp_path / "blocked").mirror(sid)   # 실패해도 조용히


def test_purge_with_mirror_never_creates_private(tmp_path):
    nas = tmp_path / "nas"
    s = FileStore(tmp_path / "d", mirror_dir=nas)
    old = "20200101_000000_000"
    new = datetime.now().strftime("%Y%m%d_%H%M%S_000")
    for sid in (old, new):
        s.save_session(sid, {"a": 1})
        s.save_private(sid, {"name": "홍길동"}, b"png")
        s.mirror(sid)
    assert not (nas / "private").exists()
    leftover = nas / "private" / old                               # 예전 버전이 남긴 private
    leftover.mkdir(parents=True)
    (leftover / "person.json").write_text('{"name": "x"}', encoding="utf-8")
    assert s.purge_expired(30) == 1
    assert not (nas / "sessions" / old).exists() and (nas / "sessions" / new / "session.json").exists()
    assert not (nas / "private").exists()
    s.mirror(new)
    assert not (nas / "private").exists()


def test_concurrent_saves_same_sid(tmp_path):
    import threading

    s = FileStore(tmp_path / "d")
    sid = "20261202_153000_123"
    errors = []

    def work(k):
        for i in range(200):
            try:
                s.save_session(sid, {"k": k, "i": i, "pad": "x" * 200})
            except Exception as e:  # noqa: BLE001
                errors.append(e)
    ts = [threading.Thread(target=work, args=(k,)) for k in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errors == []
    rec = json.loads((tmp_path / "d" / "sessions" / sid / "session.json").read_text(encoding="utf-8"))
    assert rec["i"] == 199
    assert list((tmp_path / "d" / "sessions" / sid).glob("*.tmp")) == []


def test_replace_retries_on_permission_error(tmp_path, monkeypatch):
    from mindroom.storage import files

    s = FileStore(tmp_path / "d")
    sid = "20261202_153000_123"
    s.save_session(sid, {"v": 1})
    real, calls = files.os.replace, []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) <= 2:
            raise PermissionError("file is open elsewhere")
        return real(src, dst)

    path = tmp_path / "d" / "sessions" / sid / "session.json"
    # 실제 상황: 다른 핸들이 읽는 중 (Windows 에서는 os.replace 가 PermissionError) → 0.1 s 뒤 닫힘 → 재시도로 성공
    import threading
    fh = open(path, encoding="utf-8")
    threading.Timer(0.1, fh.close).start()
    s.save_session(sid, {"v": 2})
    assert s.load_session(sid) == {"v": 2}
    fh.close()

    monkeypatch.setattr(files.os, "replace", flaky)
    monkeypatch.setattr(files, "REPLACE_BACKOFF_S", 0.001)
    s.save_session(sid, {"v": 2.5})                                # 두 번 실패 후 성공
    assert len(calls) == 3 and s.load_session(sid) == {"v": 2.5}

    def always(src, dst):
        raise PermissionError("locked")
    monkeypatch.setattr(files.os, "replace", always)
    with pytest.raises(PermissionError):
        s.save_session(sid, {"v": 3})
    assert len(calls) == 3 and s.load_session(sid) == {"v": 2.5}
    assert list(path.parent.glob("*.tmp")) == []                   # 실패해도 임시 파일을 남기지 않는다


@pytest.mark.parametrize("bad", ["..", "../x", "..\\x", "", "20261202_153000_12", "20261202_153000_123/..",
                                 "a" * 19, "20261202_153000_123\n"])
def test_bad_sid_rejected(tmp_path, bad):
    s = FileStore(tmp_path / "d")
    for call in (lambda: s.session_dir(bad), lambda: s.private_dir(bad), lambda: s.save_session(bad, {}),
                 lambda: s.load_session(bad), lambda: s.save_private(bad, {}, None),
                 lambda: s.session_dir(bad, create=False)):
        with pytest.raises(ValueError):
            call()
    assert sorted(p.name for p in (tmp_path / "d").rglob("*")) == ["private", "sessions"]


def test_dir_create_false(tmp_path):
    s = FileStore(tmp_path / "d")
    sid = "20261202_153000_123"
    assert s.session_dir(sid, create=False) == tmp_path / "d" / "sessions" / sid
    assert s.private_dir(sid, create=False) == tmp_path / "d" / "private" / sid
    assert not (tmp_path / "d" / "sessions" / sid).exists() and not (tmp_path / "d" / "private" / sid).exists()
    assert s.session_dir(sid).is_dir()


def test_nested_name_scrubbed(tmp_path):
    s = FileStore(tmp_path / "d")
    sid = "20261202_153000_123"
    s.save_session(sid, {"session_id": sid,
                         "visitor": {"name": "홍길동", "age": 30, "signature_png": "data:..."},
                         "events": [{"name": "홍길동", "t": 1}, {"signature": "sig"}],
                         "product": {"id": "eau_swamp", "name": "Eau de Swamp"}})
    text = (tmp_path / "d" / "sessions" / sid / "session.json").read_text(encoding="utf-8")
    assert "홍길동" not in text and "signature" not in text
    rec = json.loads(text)
    assert rec["product"] == {"id": "eau_swamp", "name": "Eau de Swamp"}
    assert rec["visitor"] == {"age": 30} and rec["events"] == [{"t": 1}, {}]
