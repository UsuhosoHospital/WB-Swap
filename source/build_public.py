"""Verify, test and rebuild the public Windows source archive without game fixtures."""
from __future__ import annotations

import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
SPINE = "node_modules/@esotericsoftware/spine-core"
SPINE_JS = SPINE + "/dist/iife/spine-core.min.js"
STUDIO_DATA = ["native_studio/pose.js", "motion-transfer.js", SPINE_JS, SPINE + "/LICENSE"]
GL_TESTS = ["studio_window_test", "studio_image_link_test"]


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def sha256(path):
    with path.open("rb") as reader:
        return hashlib.file_digest(reader, "sha256").hexdigest()


def verify(edited=False):
    manifest = json.loads((ROOT / "SOURCE-MANIFEST.json").read_text(encoding="utf-8"))
    require(manifest.get("format") == 1 and re.fullmatch(r"\d+\.\d+\.\d+", manifest["version"]),
            "지원하지 않는 소스 목록입니다.")
    for name, expected in manifest["files"].items():
        rel = PurePosixPath(name)
        require(name == rel.as_posix() and not rel.is_absolute() and ".." not in rel.parts
                and ":" not in name and "\\" not in name, f"경로 확인 필요  {name}")
        source = ROOT / name
        require(source.is_file() and source.resolve() == source, f"파일 누락 또는 링크  {name}")
        if not edited:
            require(sha256(source) == expected, f"원본과 다른 파일  {name}")
    print(f"WB Swap v{manifest['version']}  {len(manifest['files'])}개 파일 확인", flush=True)
    return manifest


def requirements():
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.partition("#")[0].strip()
        if line:
            name, version = line.split("==")
            yield name, version


def check_dependencies(manifest):
    require(sys.platform == "win32" and platform.python_implementation() == "CPython"
            and sys.version_info[:2] == (3, 12) and struct.calcsize("P") == 8
            and platform.machine().lower() in ("amd64", "x86_64"),
            "Windows x64와 CPython 3.12 x64가 필요합니다.")
    require(sys.prefix != sys.base_prefix, "빌드 전용 가상 환경의 python.exe로 실행하세요.")
    require(sys.flags.optimize == 0, "검사를 위해 Python 최적화 옵션을 해제하세요.")
    missing = []
    for name, expected in requirements():
        try:
            actual = metadata.version(name)
        except metadata.PackageNotFoundError:
            actual = "없음"
        if actual != expected:
            missing.append(f"{name}=={expected}  현재 {actual}")
    require(not missing, "의존성 버전을 확인하세요.\n" + "\n".join(missing))
    studio = ROOT / "aura-studio"
    for name in STUDIO_DATA:
        require((studio / name).is_file(), f"필요한 작업실 파일이 없습니다.  {name}")
    require(sha256(studio / SPINE_JS) == manifest["spine_js_sha256"],
            "Spine 런타임이 원래 배포본과 다릅니다. npm ci로 다시 설치하세요.")
    license_file = studio / SPINE / "LICENSE"
    require(sha256(license_file) == sha256(ROOT / "licenses/Spine-Runtimes-LICENSE.txt"),
            "Spine 라이선스 파일을 확인하세요.")
    print("Python 패키지와 Spine 런타임 확인 완료", flush=True)


def isolated_workspace(manifest, product):
    base = ROOT / "build"
    base.mkdir(exist_ok=True)
    require(base.resolve() == base, "build 폴더는 링크로 연결할 수 없습니다.")
    work = Path(tempfile.mkdtemp(prefix=product + "-", dir=base))
    src = work / "src"
    # Work only with listed inputs. Never copy the user's settings, backups or caches.
    for name in [*manifest["files"], "aura-studio/" + SPINE_JS, "aura-studio/" + SPINE + "/LICENSE"]:
        if name.startswith(("aura-studio/", "resource-finder/")):
            dst = src / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, dst)
    for name in ("tmp", "state", "app", "staging", "backups"):
        (src / name).mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("WB_", "PYTHON", "PYINSTALLER_"))}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONNOUSERSITE="1",
               PYTHONPATH=os.pathsep.join(str(src / p) for p in ("resource-finder", "aura-studio")),
               PYINSTALLER_CONFIG_DIR=str(work / "pyinstaller-cache"),
               TEMP=str(src / "tmp"), TMP=str(src / "tmp"), OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    print(f"분리된 작업 폴더  {work}", flush=True)
    return work, src, env


def run(command, cwd, env, timeout=600):
    subprocess.run([str(x) for x in command], check=True, cwd=cwd, env=env, timeout=timeout)


def tests(src, env):
    app, studio = src / "resource-finder", src / "aura-studio"
    launcher = [sys.executable, "-B", "-m", "unittest"]
    app_tests = sorted(p.stem for p in app.glob("test_*.py"))
    studio_tests = sorted(p.stem for p in studio.glob("*_test.py") if p.stem not in GL_TESTS)
    require(app_tests and studio_tests, "테스트 모듈을 찾을 수 없습니다.")
    run([*launcher, *app_tests], app, env)
    run([*launcher, *studio_tests], studio, env)
    run([*launcher, *GL_TESTS], studio, env)
    report = src / "tmp/ui-check.json"
    run([sys.executable, "-B", "app.py", "--ui-check", "--report", report], app, env, 120)
    data = json.loads(report.read_text(encoding="utf-8"))
    require(data["status"] == "passed" and data["initial_directories_blank"]
            and data["initial_mod_library_empty"], "초기 화면 검사를 통과하지 못했습니다.")
    print("소스 테스트 및 초기 화면 확인 완료", flush=True)


def include_licenses(bundle):
    folder = bundle / "licenses"
    folder.mkdir(exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", folder / "Python-LICENSE.txt")
    shutil.copyfile(ROOT / "licenses/Spine-Runtimes-LICENSE.txt", folder / "Spine-Runtimes-LICENSE.txt")
    for name, version in requirements():
        dist = metadata.distribution(name)
        for item in dist.files or ():
            if len(item.parts) < 2 or not item.parts[0].endswith(".dist-info") or ".." in item.parts:
                continue
            if "licenses" in item.parts or item.name.lower().startswith(("license", "copying", "notice")):
                dest = folder / item
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(dist.locate_file(item), dest)


def freeze(work, src, env, product):
    app, studio = src / "resource-finder", src / "aura-studio"
    command = [
        sys.executable, "-B", "-m", "PyInstaller", "--onedir", "--windowed", "--noupx",
        "--name", product, "--distpath", work / "dist", "--workpath", work / "work",
        "--specpath", src, "--paths", app, "--paths", studio,
        "--add-data", str(app / "assets") + ";assets", "--icon", app / "assets/app-icon.ico",
    ]
    for mod in ("UnityPy", "texture2ddecoder", "etcpak", "astc_encoder", "archspec",
                "google_crc32c", "tkinterdnd2", "ispc_texcomp"):
        command.extend(["--collect-all", mod])
    for mod in ("studio_legacy", "torch", "matplotlib", "IPython", "pytest",
                "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets"):
        command.extend(["--exclude-module", mod])
    for mod in ("app", "studio_store", "native_app", "native_studio.smoke", "native_studio.editor",
                "native_studio.motion", "_quickjs", "glcontext.wgl", "_moderngl", "studio",
                "studio_recycle", "win32com.shell.shell", "win32com.shell.shellcon", "pythoncom",
                "pywintypes", "cv2", "numpy"):
        command.extend(["--hidden-import", mod])
    win = metadata.distribution("pywin32")
    for filename in ("pythoncom312.dll", "pywintypes312.dll"):
        dll = win.locate_file("pywin32_system32/" + filename)
        require(dll.is_file(), f"pywin32 설치 파일을 확인하세요.  {filename}")
        command.extend(["--add-binary", str(dll) + ";."])
    for name in STUDIO_DATA:
        dest = (Path("aura-studio") / Path(name).parent).as_posix()
        command.extend(["--add-data", str(studio / name) + ";" + dest])
    gl = metadata.distribution("PySide6-Essentials").locate_file("PySide6/opengl32sw.dll")
    require(gl.is_file(), "PySide6의 opengl32sw.dll을 찾지 못했습니다.")
    command.extend(["--add-binary", str(gl) + ";PySide6", app / "wb_entry.py"])
    run(command, src, env, 1800)
    bundle = work / "dist" / product
    for name in ("사용 안내.txt", "THIRD_PARTY_NOTICES.txt"):
        shutil.copyfile(app / name, bundle / name)
    include_licenses(bundle)
    for name in ("_internal/python312.dll", "_internal/PySide6/opengl32sw.dll",
                 "_internal/aura-studio/" + SPINE_JS, product + ".exe"):
        require((bundle / name).is_file(), f"빌드 누락  {name}")
    return bundle


def check_bundle(work, bundle, env, version):
    target = work / "한글 경로 확인" / bundle.name
    shutil.copytree(bundle, target)
    exe = target / (bundle.name + ".exe")
    clean = {k: v for k, v in env.items() if not k.startswith(("PYTHON", "PYINSTALLER_"))}
    ui, studio = work / "ui-report.json", work / "studio-report.json"
    run([exe, "--ui-check", "--report", ui], work, clean, 120)
    result = json.loads(ui.read_text(encoding="utf-8"))
    require(result["status"] == "passed" and result["version"] == version
            and result["initial_directories_blank"] and result["initial_mod_library_empty"]
            and Path(result["app_directory"]).resolve() == target.resolve(), "포터블 UI 확인 실패")
    run([exe, "--studio-check", studio], work, clean, 120)
    result = json.loads(studio.read_text(encoding="utf-8"))
    require(result["cv"] and result["numpy"] and result["recycle"], "작업실 구성 확인 실패")


def archive_bundle(work, bundle):
    output = work / (bundle.name + ".zip")
    require(not any((bundle / d).exists() for d in ("data", "settings", "tmp", "backups", "state")),
            "사용자 데이터가 있는 폴더는 배포할 수 없습니다.")
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(bundle.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(bundle.parent).as_posix())
    with zipfile.ZipFile(output) as archive:
        require(archive.testzip() is None, "완성된 ZIP을 다시 읽지 못했습니다.")
    print(f"포터블 ZIP  {output}\nSHA-256  {sha256(output)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("verify", "deps", "test", "build"))
    parser.add_argument("--edited", action="store_true", help="Allow intentional edits to listed source files.")
    args = parser.parse_args()
    require(not (args.edited and args.action == "verify"), "verify는 원본 비교 전용입니다.")
    manifest = verify(args.edited)
    if args.action == "verify":
        return
    check_dependencies(manifest)
    if args.action == "deps":
        return
    product = "WB_Swap_v" + manifest["version"]
    work, src, env = isolated_workspace(manifest, product)
    if args.action == "test":
        tests(src, env)
        return
    bundle = freeze(work, src, env, product)
    check_bundle(work, bundle, env, manifest["version"])
    archive_bundle(work, bundle)


if __name__ == "__main__":
    main()
