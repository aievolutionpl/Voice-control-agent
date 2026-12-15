"""Cross-build the portable x64 release from the checkout using uv and Zig."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
PYTHON = "cpython-3.12.16-windows-x86_64-none"
NAME = "Voice-control-agent-Windows-x64"


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def build(work):
    folder = work / NAME
    folder.mkdir()
    run(sys.executable, "-m", "ziglang", "cc", "-target", "x86_64-windows-gnu", "-Os",
        "-s", "-Wl,--subsystem,windows", "scripts/windows/launcher.c", "scripts/windows/launcher.rc",
        "-o", folder / "Voice-control-agent.exe", "-luser32")
    run("uv", "python", "install", "--no-bin", "--no-registry", "--install-dir", work / "py", PYTHON)
    runtime = folder / "runtime"
    # Preserve the Python and Tcl/Tk licenses. Omit development headers,
    # package managers, build-machine links and absolute entry-point scripts.
    shutil.copytree(work / "py" / PYTHON, runtime, ignore=shutil.ignore_patterns(
        "python", "include", "libs", "Scripts", "site-packages", "__pycache__"))
    packages = runtime / "Lib" / "site-packages"
    run("uv", "pip", "install", "--target", packages, "--python-version", "3.12",
        "--python-platform", "x86_64-pc-windows-msvc", ".[voice]")
    for name in ("LICENSE", "WINDOWS.md"):
        shutil.copyfile(ROOT / name, folder / name)
    archive = ROOT / "dist" / (NAME + ".zip")
    archive.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(folder.rglob("*")):
            if not path.is_file() or path.name == "direct_url.json" or "__pycache__" in path.parts:
                continue
            if path.parent in (packages / "bin", packages / "Scripts"):
                continue
            z.write(path, path.relative_to(work))
    print(archive)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        build(Path(work))
