#!/usr/bin/env python3
"""Cross-platform zero-dependency bootstrapper and readiness checker for Voice-control-agent.

Usage:
    python3 scripts/setup.py               # create .venv and install pinned core deps
    python3 scripts/setup.py --voice       # include sounddevice microphone dependency
    python3 scripts/setup.py --dev         # include pytest dev tools
    python3 scripts/setup.py --doctor      # run `freefall doctor` after install
    python3 scripts/setup.py --launch      # open the Desktop UI when ready
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"


def venv_python(venv_dir: Path = VENV) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def ensure_python_version() -> None:
    if sys.version_info < (3, 11):
        raise SystemExit(
            f"Python 3.11+ is required (found {sys.version_info.major}.{sys.version_info.minor}). "
            "Install Python 3.12 or uv (https://docs.astral.sh/uv/)."
        )


def install_spec(*, voice: bool = False, dev: bool = False) -> str:
    extras = [name for name, flag in (("voice", voice), ("dev", dev)) if flag]
    return f".[{','.join(extras)}]" if extras else "."


def create_venv(venv_dir: Path = VENV) -> Path:
    py = venv_python(venv_dir)
    if py.exists():
        check = subprocess.run(
            [str(py), "-c", "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"],
            capture_output=True,
        )
        if check.returncode == 0:
            return py
        shutil.rmtree(venv_dir, ignore_errors=True)
    uv = shutil.which("uv")
    if uv:
        subprocess.run([uv, "venv", "--quiet", "--python", ">=3.11", str(venv_dir)], cwd=ROOT, check=True)
    else:
        venv.create(venv_dir, with_pip=True)
    return py


def install_packages(py: Path, spec: str) -> None:
    uv = shutil.which("uv")
    if uv:
        subprocess.run([uv, "pip", "install", "--quiet", "--python", str(py), "-e", spec], cwd=ROOT, check=True)
    else:
        subprocess.run(
            [str(py), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-e", spec],
            cwd=ROOT,
            check=True,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One-command setup for Voice-control-agent.")
    parser.add_argument("--voice", action="store_true", help="install live microphone support (sounddevice)")
    parser.add_argument("--dev", action="store_true", help="install test dependencies (pytest)")
    parser.add_argument("--doctor", action="store_true", help="run `freefall doctor` after setup")
    parser.add_argument("--launch", action="store_true", help="launch Desktop UI after setup")
    args = parser.parse_args(argv)

    ensure_python_version()
    print(f"==> Creating/verifying {VENV}")
    py = create_venv(VENV)
    spec = install_spec(voice=args.voice, dev=args.dev)
    print(f"==> Installing pinned dependencies ({spec})")
    install_packages(py, spec)

    ver = subprocess.run([str(py), "-m", "freefall.cli", "--version"], cwd=ROOT, capture_output=True, text=True, check=True)
    print(f"    Ready: {ver.stdout.strip()}")
    if args.doctor:
        print("\n==> Running doctor")
        subprocess.run([str(py), "-m", "freefall.cli", "doctor"], cwd=ROOT, check=False)
    print("\nNext commands:")
    print(f"  {py} -m freefall.cli doctor")
    print(f"  {py} -m freefall.desktop")
    if args.launch:
        subprocess.Popen([str(py), "-m", "freefall.desktop"], cwd=ROOT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
