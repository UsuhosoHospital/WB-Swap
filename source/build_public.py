"""Rebuild the Windows portable folder from the WB Swap 0.7.2 source kit."""

import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from importlib import metadata, util
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "resource-finder"
NAME = "WB_Swap_v0.7.2"
DOCUMENTS = ("사용 안내.txt", "THIRD_PARTY_NOTICES.txt")
COLLECT = (
    "UnityPy", "texture2ddecoder", "etcpak", "astc_encoder", "archspec",
    "google_crc32c", "tkinterdnd2", "ispc_texcomp",
)
EXCLUDE = ("numpy", "torch", "matplotlib", "IPython", "pytest")


def check_inputs():
    if (sys.platform != "win32" or sys.implementation.name != "cpython"
            or sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8):
        raise SystemExit("Use 64-bit CPython 3.12 on Windows.")
    if util.find_spec("_tkinter") is None:
        raise SystemExit("Install Python with Tcl/Tk support.")
    for name in ("app.py", "core.py", "card_mode.py", "card_view.py",
                 "wb_workflow.py", "assets/app-icon.ico", "assets/leaders.json",
                 *DOCUMENTS):
        if not (SOURCE / name).is_file():
            raise SystemExit(f"Missing source input: resource-finder/{name}")

    packages = []
    errors = []
    for line in (ROOT / "requirements-build.txt").read_text(encoding="utf-8-sig").splitlines():
        pin = line.partition("#")[0].strip()
        if not pin:
            continue
        name, expected = pin.split("==")
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            errors.append(f"{pin} is missing")
            continue
        if dist.version != expected:
            errors.append(f"{pin} required, found {dist.version}")
        packages.append(dist)
    if errors:
        raise SystemExit("\n".join(errors + ["Install requirements-build.txt in a fresh environment."]))
    return packages


def copy_licenses(packages, target):
    target.mkdir()
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", target / "Python-LICENSE.txt")
    for dist in packages:
        copied = 0
        for entry in dist.files or ():
            parts = entry.parts
            if (len(parts) < 2 or ".." in parts or entry.is_absolute()
                    or not parts[0].lower().endswith(".dist-info")):
                continue
            if (parts[1].lower() != "licenses" and not entry.name.lower().startswith(
                    ("license", "licence", "copying", "notice"))):
                continue
            dest = target.joinpath(*parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dist.locate_file(entry), dest)
            copied += 1
        if not copied:
            raise SystemExit(f"No license files for {dist.metadata['Name']}. Check the installation.")


def build(work, packages):
    env = os.environ.copy()
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8",
               PYINSTALLER_CONFIG_DIR=str(work / "cache"))
    command = [
        sys.executable, "-m", "PyInstaller", "--onedir", "--windowed", "--noupx",
        "--name", NAME, "--distpath", str(work / "dist"),
        "--workpath", str(work / "work"), "--specpath", str(work),
        "--add-data", f"{SOURCE / 'assets'};assets",
        "--icon", str(SOURCE / "assets/app-icon.ico"),
    ]
    for package in COLLECT:
        command.extend(["--collect-all", package])
    for package in EXCLUDE:
        command.extend(["--exclude-module", package])
    subprocess.run([*command, str(SOURCE / "app.py")], cwd=SOURCE, env=env, check=True)

    bundle = work / "dist" / NAME
    for name in DOCUMENTS:
        shutil.copyfile(SOURCE / name, bundle / name)
    copy_licenses(packages, bundle / "licenses")
    for name in (NAME + ".exe", "_internal/python312.dll", "_internal/assets/leaders.json"):
        if not (bundle / name).is_file():
            raise SystemExit(f"Missing build output: {name}")
    if any((bundle / name).exists() for name in ("settings", "data")):
        raise SystemExit("Unexpected application state in output.")

    archive = work / (NAME + ".zip")
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as output:
        for file in sorted(bundle.rglob("*")):
            if file.is_file():
                output.write(file, file.relative_to(bundle.parent))
    with zipfile.ZipFile(archive) as output:
        bad = output.testzip()
        if bad is not None:
            raise SystemExit(f"ZIP integrity check failed: {bad}")
    return bundle, archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist", help="Output directory")
    parser.add_argument("--check-only", action="store_true", help="Check inputs without building")
    args = parser.parse_args()
    packages = check_inputs()
    print(f"Source inputs and {len(packages)} package versions checked.", flush=True)
    if args.check_only:
        return
    out = args.output.resolve()
    if out.is_relative_to(SOURCE.resolve()):
        raise SystemExit("Choose an output directory outside resource-finder.")
    out.mkdir(parents=True, exist_ok=True)
    if any(os.path.lexists(out / name) for name in (NAME, NAME + ".zip")):
        raise SystemExit("Output already exists. Choose a new directory with --output.")
    with tempfile.TemporaryDirectory(prefix="wb-", dir=out) as tmp:
        bundle, archive = build(Path(tmp), packages)
        for result in (bundle, archive):
            print(result.rename(out / result.name))


if __name__ == "__main__":
    main()
