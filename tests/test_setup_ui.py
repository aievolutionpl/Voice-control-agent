import importlib.util
import sys
from pathlib import Path

from freefall.cli import build_parser, cmd_doctor
from freefall.i18n import tr


def _load_setup_module():
    path = Path(__file__).resolve().parents[1] / "scripts" / "setup.py"
    spec = importlib.util.spec_from_file_location("freefall_setup_script", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_setup_script_install_spec_and_python_version():
    mod = _load_setup_module()
    mod.ensure_python_version()
    assert mod.install_spec() == "."
    assert mod.install_spec(voice=True) == ".[voice]"
    assert mod.install_spec(voice=True, dev=True) == ".[voice,dev]"
    py = mod.venv_python(Path("/tmp/example-venv"))
    assert py.name.startswith("python")


def test_doctor_reports_gui_and_browser_cdp(capsys, monkeypatch):
    monkeypatch.setattr("freefall.cli._perm_checks", lambda: [("Screen", "ready", "ok")])
    monkeypatch.setattr("freefall.cli._port_open", lambda _host, _port: False)
    args = build_parser().parse_args(["doctor"])
    rc = cmd_doctor(args)
    out = capsys.readouterr().out
    assert rc == 0
    assert "Desktop GUI (Tkinter):" in out
    assert "AI Browser (CDP):" in out


def test_i18n_setup_and_hud_keys_exist_in_en_and_pl():
    keys = (
        "btn.refresh_check",
        "btn.open_task",
        "btn.import_env",
        "btn.detect_local",
        "btn.go_steer",
        "btn.mic",
        "btn.clear_marks",
        "lbl.speed",
        "lbl.readiness",
    )
    for k in keys:
        en = tr("en", k)
        pl = tr("pl", k)
        assert en and en != k
        assert pl and pl != k
    assert tr("pl", "btn.detect_local") != tr("en", "btn.detect_local")


def test_skydive_hud_apply_language_without_open_window():
    import tkinter as tk
    from freefall.overlay import SkydiveHUD

    class _Dummy:
        root = None

    hud = SkydiveHUD(_Dummy())
    try:
        hud.apply_language("pl")
        assert hud._lang == "pl"
    except tk.TclError:
        pass
