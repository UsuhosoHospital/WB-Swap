# WB Swap v0.7.2 빌드

이미 배포된 앱을 쓰려면 [0.7.2 포터블 ZIP](https://github.com/UsuhosoHospital/WB-Swap/releases/download/v0.7.2/WB_Swap_v0.7.2.zip)을 받으세요. 이 폴더는 소스를 다시 빌드하는 분을 위한 복구 자료입니다.

원래 공개 태그는 `v0.7.2`입니다. 복구한 소스는 [source-v0.7.2](https://github.com/UsuhosoHospital/WB-Swap/tree/source-v0.7.2/source)에 따로 보관합니다.

Windows 10 또는 11 x64에서 Tcl/Tk가 포함된 64비트 CPython 3.12를 사용하세요. 권장 버전은 3.12.10입니다. 게임 설치와 모드 파일은 필요하지 않습니다.

## PowerShell에서 빌드하기

압축을 푼 뒤 `build_public.py`와 `resource-finder`가 함께 있는 폴더에서 아래 명령을 순서대로 실행하세요. 패키지를 처음 설치할 때는 인터넷 연결이 필요합니다.

```powershell
py -3.12-64 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe build_public.py --check-only
.\.venv\Scripts\python.exe build_public.py
```

`--check-only`는 주요 소스 파일과 패키지 버전을 확인합니다. 빌드하면 `dist\WB_Swap_v0.7.2\`와 `dist\WB_Swap_v0.7.2.zip`이 생깁니다. 실행 파일과 `_internal`, 안내문, 라이선스를 함께 보관하세요. 기존 결과가 있으면 마지막 명령에 `--output .\dist-new`를 붙여 새 폴더를 지정하세요.

## 재현 범위

당시 보관한 소스와 변경 기록을 조합해 앱을 복구했습니다. Python 3.12로 컴파일한 앱 모듈 13개의 코드 객체가 기존 공개 EXE와 모두 일치했습니다. 주석이나 공백까지 같은지는 확인할 수 없습니다. 화면 리소스와 안내 파일은 그 ZIP에서 가져왔습니다. 빌드 스크립트는 개발 PC 경로와 개인 테스트 파일이 필요 없도록 다시 작성했습니다.

파일 무결성과 테스트 73개를 확인하려면 아래 명령을 실행하세요. 테스트는 먼저 패키지를 설치한 뒤 실행하세요.

```powershell
.\.venv\Scripts\python.exe -B -X utf8 check_source.py
.\.venv\Scripts\python.exe -B -X utf8 check_source.py --test
```

공개 ZIP의 라이선스 폴더에서 패키지 17개의 버전을 확인했습니다. Python 3.12.10과 PyInstaller 6.22.3은 공개 전후의 빌드 기록에 공통으로 등장합니다. 나머지 버전은 로컬 설치 기록을 바탕으로 고정했습니다.

이 스크립트는 PyInstaller로 포터블 폴더를 만들고 필수 출력 파일과 ZIP 무결성을 검사합니다. 앱 실행과 게임 연동 검사는 포함하지 않습니다. 원본 빌드 환경 전체가 보존되지는 않아 새로 만든 EXE와 ZIP의 SHA-256은 공개판과 다를 수 있습니다.
