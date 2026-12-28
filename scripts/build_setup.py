"""Build standalone Windows GUI EXE (PyInstaller) + GUI Setup Installer (Inno Setup 6).

Strictly enforces ZERO secrets/local runtime data in the build output:
`config.json`, `user_prompts.json`, `browser_profile/`, `logs/`, `.env` are NEVER bundled.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST_APP_DIR = ROOT / "dist" / "StarRailFlashCUA"
BUILD_DIR = ROOT / "build"
RELEASE_DIR = ROOT / "release"
ISS_PATH = ROOT / "installer" / "StarRailFlashCUA.iss"

FORBIDDEN_FILENAMES = {
    "config.json",
    "user_prompts.json",
    ".env",
    "cookies",
    "login data",
}
FORBIDDEN_DIRNAMES = {"browser_profile", "logs", ".venv", ".git"}
SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{30,}"),
]

# Unused heavy packages/Qt modules excluded to keep the Setup EXE fast and compact
EXCLUDED_MODULES = [
    "pytest",
    "_pytest",
    "tkinter",
    "matplotlib",
    "scipy",
    "IPython",
    "jupyter",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtBluetooth",
    "PySide6.QtCharts",
    "PySide6.QtConcurrent",
    "PySide6.QtDataVisualization",
    "PySide6.QtDBus",
    "PySide6.QtDesigner",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtHelp",
    "PySide6.QtHttpServer",
    "PySide6.QtLocation",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtNetwork",
    "PySide6.QtNetworkAuth",
    "PySide6.QtNfc",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtPositioning",
    "PySide6.QtPrintSupport",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuickWidgets",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialBus",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtSql",
    "PySide6.QtStateMachine",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtTest",
    "PySide6.QtTextToSpeech",
    "PySide6.QtUiTools",
    "PySide6.QtWebChannel",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
]


def find_iscc() -> Path | None:
    """Locate Inno Setup 6 compiler (ISCC.exe)."""
    candidates = [
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    ]
    for p in candidates:
        if p.exists():
            return p
    found = shutil.which("ISCC.exe") or shutil.which("iscc")
    return Path(found) if found else None


def ensure_assets() -> None:
    icon = ROOT / "assets" / "icon.ico"
    wizard = ROOT / "assets" / "installer_wizard.bmp"
    small = ROOT / "assets" / "installer_small.bmp"
    if not (icon.exists() and wizard.exists() and small.exists()):
        subprocess.check_call([sys.executable, str(ROOT / "scripts" / "generate_assets.py")], cwd=ROOT)


def run_pyinstaller() -> None:
    print("\n=== [1/3] Building StarRailFlashCUA.exe with PyInstaller ===")
    if DIST_APP_DIR.exists():
        shutil.rmtree(DIST_APP_DIR)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name",
        "StarRailFlashCUA",
        "--icon",
        str(ROOT / "assets" / "icon.ico"),
        "--add-data",
        f"{ROOT / 'assets' / 'icon.ico'};assets",
        # Bundle Playwright driver + metadata so Built-in Cloud Browser works out of the box
        "--collect-all",
        "playwright",
        "--hidden-import",
        "playwright.sync_api",
        "--hidden-import",
        "greenlet",
        "--hidden-import",
        "pyee",
        "--hidden-import",
        "mss",
        "--hidden-import",
        "psutil",
        "--hidden-import",
        "openai",
        "--hidden-import",
        "httpx",
        "--hidden-import",
        "certifi",
    ]
    for mod in EXCLUDED_MODULES:
        cmd.extend(["--exclude-module", mod])
    cmd.append(str(ROOT / "main.py"))

    print("Running:", " ".join(cmd[:14]), "...")
    subprocess.check_call(cmd, cwd=ROOT)

    exe_path = DIST_APP_DIR / "StarRailFlashCUA.exe"
    if not exe_path.exists():
        raise RuntimeError(f"Expected EXE not produced: {exe_path}")
    print(f"EXE ready: {exe_path} ({exe_path.stat().st_size / (1024 * 1024):.2f} MB)")


def audit_dist_clean() -> None:
    """Verify ZERO secrets or local runtime files leaked into dist/StarRailFlashCUA."""
    print("\n=== [2/3] Auditing dist/StarRailFlashCUA for secrets & forbidden files ===")
    violations: list[str] = []
    for path in DIST_APP_DIR.rglob("*"):
        low_name = path.name.lower()
        if path.is_dir() and low_name in FORBIDDEN_DIRNAMES:
            violations.append(f"Forbidden directory: {path}")
        elif path.is_file() and low_name in FORBIDDEN_FILENAMES:
            violations.append(f"Forbidden file: {path}")
        elif path.is_file() and path.suffix.lower() in {".py", ".json", ".txt", ".md", ".yaml", ".yml", ".ini", ".cfg"}:
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for pat in SECRET_PATTERNS:
                if pat.search(text):
                    violations.append(f"Secret pattern {pat.pattern} matched in {path}")
    if violations:
        for v in violations:
            print(f"[AUDIT FAILED] {v}")
        raise SystemExit(1)
    total_mb = sum(p.stat().st_size for p in DIST_APP_DIR.rglob("*") if p.is_file()) / (1024 * 1024)
    print(f"Audit PASSED: zero forbidden files or secrets. Total unpacked size: {total_mb:.1f} MB")


def run_inno_setup() -> Path:
    print("\n=== [3/3] Compiling Windows GUI Installer (Inno Setup 6) ===")
    iscc = find_iscc()
    if iscc is None:
        raise RuntimeError(
            "Inno Setup 6 (ISCC.exe) not found. Install via: "
            "winget install --id JRSoftware.InnoSetup"
        )
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [str(iscc), str(ISS_PATH)]
    print(f"Running ISCC: {iscc} {ISS_PATH}")
    subprocess.check_call(cmd, cwd=ROOT)
    setup_exe = RELEASE_DIR / "StarRailFlashCUA_Setup.exe"
    if not setup_exe.exists():
        raise RuntimeError(f"Expected installer not found: {setup_exe}")
    print(
        f"Setup installer ready: {setup_exe} "
        f"({setup_exe.stat().st_size / (1024 * 1024):.2f} MB)"
    )
    return setup_exe


def main() -> int:
    ensure_assets()
    run_pyinstaller()
    audit_dist_clean()
    if "--exe-only" not in sys.argv:
        run_inno_setup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
