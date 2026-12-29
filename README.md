![WB Swap v0.7.2 카드 스킨 모드](wb-swap-v0.7.2.png)

# WB Swap

섀도우버스 월즈 비욘드의 리더와 카드 스킨을 바꿔 보세요. **카드는 Special K 없이도 적용됩니다.**

[WB Swap v0.7.2 다운로드](https://github.com/UsuhosoHospital/WB-Swap/releases/download/v0.7.2/WB_Swap_v0.7.2.zip) · Windows 10/11 64비트

## 처음 한 번만

1. ZIP을 풀고 **WB Swap**을 실행하세요. 게임과 모드는 별도로 준비하세요.
2. 게임을 자동으로 못 찾으면 **스팀/에픽 설치 폴더**를 지정하세요.
3. **모드 번들 폴더**에서 모드 압축을 푼 폴더를 선택하세요.

카드 DDS는 모드 번들 폴더 안의 `dds_for_specialK`에 넣으세요. 기존 Special K 스킨은 **폴더 자동 검색**으로 불러올 수 있어요.

## 카드 스킨 바꾸기

1. **카드 스킨 모드 전환**을 누르세요.
2. 카드명이나 확장팩을 검색하세요. 빈칸에서 **Enter**를 누르면 전체 목록이 나옵니다.

![올리비에 검색 예시](images/search.png)

3. **진화 전은 두 번째 칸**, **진화 후는 네 번째 칸**을 선택하세요. 둘 다 바꾸려면 **Ctrl + 클릭**하세요.

![진화 전후 스킨 두 칸을 선택한 모습](images/selected.png)

4. 게임을 닫고 **선택한 카드 적용**을 누르세요.

![선택한 카드 적용](images/apply.png)

> **패치 자동 검색·적용**은 검색 결과 밖의 카드까지 일괄 처리합니다.

**작게 보기**에서는 진화가 없는 칸에 대시만 표시됩니다.

![미보유와 진화 불가 표시 비교](images/small.png)

### 내 그림으로 바꾸려면

**자세히 보기**에서 스킨 칸에 그림을 끌어 놓으세요. 아래 버튼으로도 지정할 수 있어요. 그림을 확인한 뒤 **선택한 카드 적용**을 누르세요.

![이미지 지정 버튼](images/assign.png)

## 리더 스킨 바꾸기

1. **리더 스킨 모드**에서 리더를 클릭하세요.
2. 버전이 여러 개면 **1~5** 중 하나를 고르세요.
3. 게임을 닫고 **선택한 모드 수동 적용**을 누르세요.

![직업별 리더 선택 화면](images/leaders.png)

여러 리더를 한꺼번에 바꾸려면 아래 버튼을 누르세요.

![패치 자동 검색·적용](images/auto.png)

## 자주 쓰는 기능

| 할 일 | 조작 |
| --- | --- |
| 크게 보기 | 그림 더블클릭 |
| 여러 개 선택 / 선택 해제 | Ctrl + 클릭 / Ctrl + D |
| 스킨 끄기 | 우클릭 후 다시 적용 |
| 이미지 저장 | 추출 폴더 선택 → 원본 DDS로 또는 JPG로 |
| 단축키 보기 | F1 |

![이미지 추출 버튼](images/export.png)

<details>
<summary><strong>원본으로 되돌리기</strong></summary>

<p><b>카드</b> · 스킨을 선택하고 <b>선택한 카드 원본 복원</b>을 누르세요. 다음 일괄 적용에서도 제외하려면 우클릭으로 꺼 두세요.</p>
<p><b>리더</b> · <b>적용 전 파일 복원</b>에서 해당 작업의 <code>session.json</code>을 선택하세요.</p>
<p><b>Special K용 리더</b> · 끄고 적용하면 Special K 폴더의 복사본이 영구 삭제됩니다. 원본은 따로 보관하세요.</p>
</details>

<details>
<summary><strong>업데이트와 백업</strong></summary>

<p>게임 업데이트 후에는 카드 목록에서 <b>새로고침</b>을 누르세요.</p>
<p>앱을 옮길 때는 <code>data</code>, <code>settings</code>와 백업 폴더를 함께 보관하세요.</p>
<p>모드를 공유할 때는 개인 경로가 담긴 <code>.wb-swap</code> 폴더를 빼 주세요.</p>
</details>

<details>
<summary><strong>0.7 버전에서 달라진 점</strong></summary>

<ul>
<li><b>0.7.2</b> · 변경이 없는 카드는 건너뛰어 재적용 시간을 줄였습니다.</li>
<li><b>0.7.1</b> · 피아시, 밤피, [크리스마스] 호짱, 아르비아를 추가했습니다.</li>
<li><b>0.7.0</b> · 카드 직접 적용, 진화 전후 비교, 이미지 교체와 추출을 지원합니다.</li>
</ul>
</details>

[문제 신고](https://github.com/UsuhosoHospital/WB-Swap/issues)


[파일 검증용 SHA-256](SHA256SUMS.txt) · 라이선스는 ZIP 안의 THIRD_PARTY_NOTICES.txt와 licenses에서 확인하세요.

[0.7.2 소스 복구와 빌드 안내](source/BUILD-KO.md) · [배포판 검증 기록](release-info.json)
