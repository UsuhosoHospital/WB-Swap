[![WB Swap v0.8.35 · 섀도우버스 월즈 비욘드 리더와 카드 스킨 · Windows 10/11 64비트 포터블 ZIP 다운로드](images/wb-swap.png)](https://github.com/UsuhosoHospital/WB-Swap/releases/download/v0.8.35/WB_Swap_v0.8.35.zip)

<p align="center">
  <strong><a href="https://github.com/UsuhosoHospital/WB-Swap/releases/download/v0.8.35/WB_Swap_v0.8.35.zip">앱 다운로드</a></strong>　·　<a href="https://github.com/UsuhosoHospital/WB-Swap/releases/download/v0.8.35/WB_Swap_v0.8.35_Guide.html">설명서 저장</a>　·　<a href="#setup">처음 설정</a>　·　<a href="#cards">카드</a>　·　<a href="#leaders">리더</a>　·　<a href="#studio">작업실</a>　·　<a href="#backup">백업과 복원</a>
</p>

**WB Swap**은 섀도우버스 월즈 비욘드의 리더와 카드 스킨을 바꾸는 Windows 앱입니다. 카드는 **Special K 없이도** 적용할 수 있습니다.

<a id="setup"></a>

## <img src="images/01.svg" width="40" alt="01"> 처음 한 번만

**WB_Swap_v0.8.35.zip**을 풀고 폴더 안에서 **WB_Swap_v0.8.35.exe**를 실행하세요. 게임과 모드는 따로 준비하세요.

![Steam, Epic 순으로 게임을 찾습니다. 찾지 못하면 설치 폴더를 고르세요. 모드 번들 폴더에는 모드 압축을 푼 폴더를 지정하세요. 게임을 닫고 모든 모드 백업을 누르세요.](images/quickstart.png)

<details>
<summary><strong>기존 Special K 스킨을 사용하려면</strong></summary>

저장한 경로가 없으면 앱이 실행될 때 폴더를 찾습니다. 한 곳이면 자동으로 연결되고, 여러 곳이면 직접 고릅니다.

![Special K 연결 전의 폴더 자동 검색과 연결 후의 검색 완료 비교](images/special-compare.png)

기존 `SK_Res/inject/textures`에 있는 카드 DDS도 읽습니다. 같은 카드가 양쪽에 있다면 Special K를 끄고 직접 패치한 그림을 확인하세요.

</details>

<a id="cards"></a>

## <img src="images/02.svg" width="40" alt="02"> 카드 스킨 바꾸기

**카드 스킨 모드 전환**을 누르고 카드명이나 확장팩으로 검색하세요.

![올리비에의 진화 전후 원본과 스킨 비교. 두 번째와 네 번째 스킨 칸이 선택된 화면](images/cards.png)

- **진화 전**은 두 번째 칸, **진화 후**는 네 번째 칸입니다. 둘 다 고르려면 **Ctrl + 클릭**하세요.
- **내 그림**은 자세히 보기에서 스킨 칸에 끌어 놓거나 **이미지 지정**으로 넣으세요.
- **카드 DDS**는 모드 번들 폴더 안의 `dds_for_specialK`에 넣고 **새로고침**을 누르세요. 파일명은 유지하세요.

![변경 적용은 직접 그림을 바꾸거나 켜고 끈 카드에, 선택만 적용은 고른 단계에 적용합니다. 전체 복원과 선택만 복원도 가능합니다.](images/apply.png)

**새로 받은 카드까지 모두 적용**하려면 카드 모드에서 **패치 자동 검색·적용**을 누르세요. 검색 결과 밖의 스킨도 포함됩니다.

<a id="leaders"></a>

## <img src="images/03.svg" width="40" alt="03"> 리더 스킨 바꾸기

리더를 클릭하고 **모드 버전 1~5** 중 하나를 고르세요. 우클릭하면 켜고 끌 수 있습니다.

![드래곤 줄에서 루미오르를 선택한 화면. 빨간 테두리는 선택, 노란색은 비활성화, 회색은 미보유](images/leaders.png)

![선택한 리더만 바꾸려면 선택한 모드 수동 적용, 리더 전체는 패치 자동 검색·적용](images/leader-pick.png)

> Special K용 리더를 끄고 적용하면 **Special K 폴더에서 해당 DDS가 영구 삭제됩니다.** 직접 넣은 파일도 내용이 같으면 삭제되니 먼저 백업하세요.

<a id="studio"></a>

## <img src="images/04.svg" width="40" alt="04"> 스킨 작업실

리더를 **더블클릭**하거나 한 명을 선택해 노란색 **스킨 작업실** 버튼을 누르세요.

1. **원본**이나 모드 번호를 고르고 **기준 모션**에서 장면을 고르세요.
2. **Space**로 재생하고 **분해본 보기**로 부품을 확인하세요.
3. **번호를 지정해 저장**한 다음 WB Swap에서 그 번호를 적용하세요.

![스킨 작업실의 분해본 보기와 부품 목록. 앱 아이콘으로 만든 예시](images/studio.png)

<details>
<summary><strong>모션 비교와 PNG 추출</strong></summary>

- **연동**을 켜면 장면과 그림이 함께 바뀝니다. **교차 보기**로 같은 부품을 비교하세요.
- 분해본이 없다면 입력 그림을 고르고 **다른 모드 모션 이식 → 분해 후 이식**을 누르세요. 한 장에 보이지 않는 부위는 직접 확인하세요.
- **V**는 레이어 이동, **H**는 캔버스 이동, **F1**은 단축키 목록입니다.

WB Swap의 리더 상세정보나 카드 목록에서 **Ctrl + 클릭**으로 이미지를 고르고 **추출 폴더 선택 → PNG로**를 누르세요. **Ctrl + D**로 선택을 취소합니다.

![이미지 두 개를 선택한 뒤 PNG로 추출하는 영역](images/export.png)

</details>

<a id="backup"></a>

## <img src="images/05.svg" width="40" alt="05"> 백업과 원본 복원

![모든 모드 백업은 모드를 ZIP으로 보관합니다. 카드는 전체 복원 또는 선택만 복원, 리더 번들은 적용 전 파일 복원에서 session.json을 고릅니다.](images/backup-guide.png)

백업 폴더의 **모든 모드 백업**에서 ZIP을 찾으세요. 번들, Special K DDS, 작업실 저장본이 들어 있습니다. 직접 지정한 그림은 게임용으로 변환된 파일만 포함합니다.

> **원본 그림과 게임 복원용 백업 폴더는 따로 보관하세요.** 모드 백업 ZIP에는 개인 경로가 들어 있으니 공개하지 마세요.

리더의 `session.json`은 그 기록에 담긴 **모든 번들**을 적용 전 상태로 되돌립니다. 한 명만 되돌리려면 복원 기록이 있는 리더를 끄고 **선택한 모드 수동 적용**을 누르세요.

<details>
<summary><strong>기존 버전에서 옮기려면</strong></summary>

새 버전은 이전 버전과 나란히 새 폴더에 풀어 실행하세요. 공용 설정이 없으면 같은 게임을 쓰던 이전 폴더에서 자료를 가져옵니다.

누락됐다면 앱을 닫고 **Shift를 누른 채 새 실행 파일을 열어 이전 앱 폴더를 선택**하세요. 현재 설정과 백업은 별도 보관됩니다. 기존 모드와 외부 백업 폴더는 계속 사용하니 지우지 마세요.

카드를 복원해도 스킨 파일과 활성화 설정은 남습니다. 다음 전체 적용에서 빼려면 해당 스킨을 꺼 두세요.

</details>

---

[0.8.35 변경 사항](https://github.com/UsuhosoHospital/WB-Swap/releases/tag/v0.8.35) · [문제 신고](https://github.com/UsuhosoHospital/WB-Swap/issues) · [소스와 빌드 안내](source/README.md) · [0.7.2 복구 자료](https://github.com/UsuhosoHospital/WB-Swap/tree/source-v0.7.2/source) · [SHA-256](SHA256SUMS.txt) · [검증 기록](release-info.json)
