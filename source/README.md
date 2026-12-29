# WB Swap v0.8.35 소스 복구와 Windows 빌드

이 ZIP으로 WB Swap과 네이티브 스킨 작업실의 소스를 복구하고 Windows용 포터블 앱을 다시 만들 수 있습니다. 완성된 앱을 바로 쓰려면 같은 버전의 **포터블 ZIP**을 받아 폴더 전체를 풀고 `WB_Swap_v0.8.35.exe`를 실행하세요.

## 1. 소스 원본 확인

소스 ZIP을 쓰기 가능한 짧은 경로에 새로 풉니다. 기존 설치본이나 개인 작업 폴더 위에 덮어쓰면 사용자의 설정과 작업 파일이 섞일 수 있습니다. `README.md`와 `build_public.py`가 함께 있는 폴더에서 PowerShell을 여세요.

Windows 10/11 x64, Tcl/Tk가 포함된 CPython 3.12 x64와 npm이 포함된 Node.js가 필요합니다. 원본 빌드에서 사용한 Python은 3.12.10입니다. 아래 명령은 Python 런처 `py`와 npm 9 이상을 가정합니다. npm은 작업실의 Spine 런타임 설치에 한 번 사용합니다.

```powershell
py -3.12 -B -X utf8 .\build_public.py verify
```

이 검사는 `SOURCE-MANIFEST.json`에 적힌 파일과 추출한 각 파일의 SHA-256을 비교합니다. 오류가 나면 새 폴더에 원본 ZIP을 다시 풀고 확인하세요. 목록의 `portable_exe_sha256`은 원래 배포된 실행 파일의 값입니다. 새로 만든 실행 파일은 빌드 환경과 시점에 따라 바이트가 달라질 수 있습니다. 원본 ZIP 자체의 출처와 해시도 별도로 확인하세요.

## 2. 전용 환경 설치

처음 설치할 때는 Python 패키지와 Spine 런타임을 받을 수 있어야 합니다. 앱의 일반 실행에는 Node.js가 필요하지 않습니다. 각 명령이 성공한 뒤 다음 줄로 진행하세요.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\requirements.txt
.\.venv\Scripts\python.exe -m pip check
npm.cmd --prefix .\aura-studio ci --ignore-scripts --no-audit --no-fund
.\.venv\Scripts\python.exe -B -X utf8 .\build_public.py deps
```

`requirements.txt`에는 실행 및 빌드에 필요한 Python 패키지와 간접 의존성의 버전이 고정되어 있습니다. `aura-studio/requirements-native.txt`는 작업실 의존성만 담은 참고 목록입니다. `aura-studio/package-lock.json`은 `@esotericsoftware/spine-core` 4.2.121만 고정합니다. `deps`는 설치된 패키지 버전과 원래 배포본의 Spine 실행 코드 및 라이선스를 대조합니다.

패키지 저장소에 접속할 수 없는 환경에서는 같은 Windows x64 및 Python 버전에서 준비한 패키지 휠을 `pip install --no-index --find-links .\wheelhouse -r .\requirements.txt`로 설치할 수 있습니다. npm 캐시에 잠금 파일이 가리키는 패키지가 이미 있으면 위 `npm.cmd` 명령에 `--offline`을 추가하세요. 이 소스 ZIP은 저장소와 별개로 쓸 수 있는 오프라인 의존성 백업을 포함하지 않습니다.

## 3. 테스트와 빌드

Windows 바탕 화면에 로그인한 상태에서 실행하세요. Tk, Qt 창, OpenGL 3.3을 사용하는 테스트가 있습니다. `test`와 `build`는 각각 독립된 `build` 하위 폴더를 만들며, 프로그램 설정이나 개인 모드를 가져오지 않습니다.

```powershell
.\.venv\Scripts\python.exe -B -X utf8 .\build_public.py test
.\.venv\Scripts\python.exe -B -X utf8 .\build_public.py build
```

- `test`는 앱과 작업실의 단위 테스트, 별도 프로세스에서 실행하는 창 테스트와 초기 화면 검사를 수행합니다. 게임 파일에 의존하는 선택 테스트는 건너뜁니다. OpenGL 초기화가 실패하면 새 PowerShell에서 `$env:QT_OPENGL = "software"`를 지정하고 같은 명령을 다시 시도하세요.
- `build`는 PyInstaller로 포터블 폴더를 만듭니다. 한글과 공백이 들어간 다른 경로에 복사해 초기 화면과 작업실의 필수 모듈을 검사한 뒤 깨끗한 원본 폴더만 압축합니다. 최종 출력에 `WB_Swap_v0.8.35.zip`의 경로와 SHA-256이 표시됩니다.
- 빌드에 사용한 `build` 하위 폴더에는 중간 파일과 검사 결과가 남습니다. 재배포 시 콘솔에 표시된 **포터블 ZIP만** 사용하세요. 작업 폴더 전체를 공개하면 로컬 경로가 포함될 수 있습니다.

게임 본체, MOD, 사용자의 그림과 작업실 저장본, 백업, 설정, 이전 웹 편집기와 개인 자료를 사용하는 검사는 포함하지 않습니다. 이 절차로 확인할 수 있는 범위는 앱의 초기 동작과 합성 자료 기반 테스트입니다. 게임 내 재생, 특정 모드와의 호환성, 실제 설치본의 저장·복구는 별도 확인이 필요합니다.

## 4. 소스와 사용자 데이터 복구

| 경로 | 용도 |
| --- | --- |
| `resource-finder/wb_entry.py` | 포터블 앱 진입점 |
| `resource-finder/app.py` | 메인 창과 카드·리더 작업 |
| `resource-finder/assets` | 앱 아이콘, 표시용 이미지, 리더 목록, DDS 식별 자료와 주아체 |
| `aura-studio/native_app.py`, `aura-studio/native_studio` | 네이티브 스킨 작업실과 렌더러 |
| `resource-finder/사용 안내.txt` | 앱 사용법과 모드 백업 및 복원 |

소스를 수정하기 전 깨끗한 ZIP을 보관하세요. 이미 목록에 있는 파일을 직접 수정해 시험할 때는 `test` 또는 `build` 뒤에 `--edited`를 추가합니다. 이 옵션은 소스 해시 비교를 생략하며 목록 밖의 새 파일은 빌드에 복사하지 않습니다. 직접 수정한 빌드는 원래의 공개 배포본과 구분해 관리하세요.

**개인 데이터는 별도 백업이 필요합니다.** 일반 포터블 실행에서는 `%LOCALAPPDATA%\WB Swap`에 설정과 데이터를 저장합니다. 이전 버전에서 실행 파일 옆에 설정과 데이터가 남아 있을 수 있습니다. 기존 앱을 닫고 해당 폴더와 직접 지정한 백업 폴더, 모드 폴더의 숨김 하위 폴더 `.wb-swap`까지 따로 보관하세요. 모드 백업 ZIP과 게임에 적용하기 전의 원본 백업은 각각 보존하세요. 소스 ZIP으로 개인 데이터나 게임 원본을 복구할 수는 없습니다.

## 5. 포함 자료와 라이선스

타사 고지는 `resource-finder/THIRD_PARTY_NOTICES.txt`, 글꼴 고지는 `resource-finder/assets/fonts/jua-OFL.txt`, Spine 사용 조건은 `licenses/Spine-Runtimes-LICENSE.txt`에 있습니다. Python 패키지와 Spine 실행 코드는 설치 단계에서 받습니다. 포터블 빌드에는 설치된 패키지의 라이선스 파일과 Spine 라이선스가 포함됩니다. 각 구성 요소의 이용·재배포 조건을 확인하세요.
