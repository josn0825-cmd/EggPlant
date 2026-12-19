/* The manual: a first run, step by step, from the run sheet to the export.
   The numbers on a picture are the numbers of the list under it. The pictures are taken from the synthetic demo
   by tools/build_manual_shots.py, which also rewrites the size table below. */
const MAN_BASE = "/static/manual/";
/* sizes:begin */
const MAN_SIZE = { "01_run_start": [1012, 524], "01b_run_period": [604, 444], "02_run_progress": [1172, 849], "03_overview": [1016, 723], "04_signals_list": [1176, 574], "05_signal_detail": [938, 920], "05b_signal_open": [900, 117], "06_grade_dock": [772, 900], "07_monitor_pick": [678, 660], "08_monitor_line": [660, 772], "09_monitor_charts": [618, 844], "09b_monitor_multi": [618, 973], "10_monitor_decide": [650, 104], "11_decided": [1172, 623], "12_export": [1176, 560], "12b_storage": [1176, 768], "13_config": [711, 1184], "13b_rework_confirm": [584, 335] };
/* sizes:end */
const manSrc = (n) => (window.MANUAL_IMG && window.MANUAL_IMG[n]) || MAN_BASE + n + ".webp";

/* a step: where it happens, what it is for, then blocks in reading order
   - shot: a picture and the numbered list that explains its marks
   - table: a small lookup, - note: one thing not to miss, - text: a plain sentence */
const MANUAL = [
  { part: "실행", sheet: "run", sheetName: "실행", title: "분석 시작하기", goal: "분석 기간과 스크린 디스크립션을 정하고 분석을 시작합니다.", blocks: [
    { shot: "01_run_start", alt: "실행 시트 · 시작 전", items: [
      "<b>분석 기간</b> — 지금 정해진 기간이 보입니다. <kbd>기간 설정</kbd>을 누르면 이 화면에서 바로 바꿉니다.",
      "<b>스크린 디스크립션</b> — <kbd>엑셀 불러오기</kbd> 또는 <kbd>붙여넣기</kbd>로 지금 쓰는 판정 기준을 넣습니다. 표는 <code>등급 · 아이템 · 하한 · 상한 · (단위)</code> 순서입니다. 넣지 않으면 카탈로그 기준을 씁니다.",
      "<kbd>시작</kbd> — tray 목록을 확인한 뒤 분석을 시작합니다."] },
    { note: "분석 기간과 스크린 디스크립션은 시작하기 전에 정하세요. 실행한 뒤에 바꾸면 다시 실행해야 결과에 반영됩니다." },
    { shot: "01b_run_period", alt: "실행 시트 · 분석 기간 설정", items: [
      "<b>최근 기간</b> — 가장 최근 tray에서 거꾸로 센 기간입니다(오늘 기준이 아님). <kbd>1개월</kbd> – <kbd>전체</kbd>에서 고르거나 일수를 직접 적습니다.",
      "<b>날짜 범위</b> — 필요할 때만 넣습니다. 비우면 처음부터 · 끝까지이고, 최근 기간과 함께 쓰면 둘 다에 드는 tray만 처리합니다.",
      "아래에 분석 대상이 한 줄로 정리됩니다. 확인하고 <kbd>저장</kbd>을 누릅니다."] },
    { text: "처음에는 날짜가 비어 있고 최근 기간이 365일입니다. 처음 써 볼 때는 1개월처럼 짧게 잡으면 빨리 끝나서 흐름을 익히기 좋습니다." },
    { text: "스크린 디스크립션의 엑셀 파일은 첫 번째 시트를 환경1, 두 번째 시트를 환경2로 읽습니다. 숫자가 아닌 값이나 하한 > 상한 같은 오류가 있으면 행별로 알려 주고 저장하지 않습니다." }] },

  { part: "실행", sheet: "run", sheetName: "실행", title: "진행 확인하고 기다리기", goal: "끝날 때까지 기다립니다. 다른 시트를 보고 있어도 실행은 계속됩니다.", blocks: [
    { shot: "02_run_progress", alt: "실행 시트 · 실행 중", items: [
      "<kbd>일시정지</kbd> · <kbd>중지</kbd> — 둘 다 처리 중인 tray를 마친 뒤에 멈춥니다. 끝난 tray는 보존되고 다시 처리하지 않습니다.",
      "지금 상황 한 문장과 완료 예정 시각입니다. 달걀판은 한 칸이 4 %입니다.",
      "<b>단계</b> — S2(tray 통계)가 끝나면 S3–S8(집계 · 모니터링 정의 · 순위 확인)이 자동으로 이어집니다. 모두 <em>완료</em>가 되면 결과 시트를 볼 수 있습니다.",
      "<kbd>다시 집계</kbd> — tray를 다시 조회하지 않고 쌓인 통계로 S3–S8만 다시 돌립니다(실행 중에는 누를 수 없음). <kbd>엑셀 보고서</kbd> — 집계 결과 전체를 엑셀로 저장합니다."] },
    { table: { head: ["실행 버튼 이름", "보이는 때", "누르면"], rows: [
      ["시작", "처음", "tray 목록을 확인한 뒤 분석을 시작"],
      ["이어서 실행", "중지했거나 끊겼을 때", "남은 tray부터 처리 · 끝난 tray는 건너뜀"],
      ["다시 실행", "완료된 뒤", "새로 들어온 tray만 추가로 처리"],
      ["재개", "일시정지 중", "멈춘 곳부터 이어서 진행"]] } },
    { text: "진행률은 사이드바 아래와 화면 오른쪽 위에 항상 보입니다. 그 아래 워커 카드와 로그는 속도가 느리거나 오류가 날 때 봅니다. 메모리가 빠듯하면 워커 수를 알아서 줄였다가 다시 늘립니다." }] },

  { part: "찾기", sheet: "overview", sheetName: "요약", title: "결과 훑어보기", goal: "이번 분석에서 무엇이 나왔는지 한 화면으로 봅니다.", blocks: [
    { shot: "03_overview", alt: "요약 시트", items: [
      "<b>작업 네 단계</b> — 어디까지 했는지 보입니다. <em>모니터링 정의</em> 칸의 <kbd>이어서 하기 →</kbd>를 누르면 다음에 볼 등급으로 바로 갑니다.",
      "<b>이번 분석의 결론</b> — 분석한 쌍 → 통계적으로 유의 → 가비지로 제외 → 남은 신호 순서입니다. 남은 신호 중 <em>신규 아이템</em>이 새로 볼 것입니다.",
      "<b>먼저 볼 신호</b> — 신규 아이템 중 점수가 높은 3개입니다. 카드를 누르면 근거가 열립니다."] },
    { text: "아래로 내리면 등급별 한 줄 요약과 가비지로 제외한 것이 있습니다. 맨 아래 <em>자가 점검</em>은 이미 아는 관계(등급 × 그 등급의 판정 아이템)를 분석이 다시 찾아낸 비율입니다. 낮으면 기간이 짧거나 그 등급의 원소가 적은 경우가 많습니다." }] },

  { part: "찾기", sheet: "signals", sheetName: "신호 탐색", title: "신호 고르기", goal: "등급과 아이템의 쌍을 훑고, 볼 만한 것의 근거를 확인합니다.", blocks: [
    { shot: "04_signals_list", alt: "신호 탐색 · 목록", items: [
      "<b>보기 전환</b> — <kbd>아이템별</kbd>(한 쌍이 한 줄) · <kbd>등급별</kbd> · <kbd>불합격 원인</kbd>.",
      "<b>분류</b> — 처음에는 <em>신규 아이템</em>과 <em>타 아이템</em>만 켜져 있습니다. 판정 아이템 · 재검토 · 가비지 후보는 눌러서 켭니다.",
      "<b>방향</b>(높음 ▲ · 낮음 ▼)과 <kbd>마지널 구간만</kbd>으로 좁힙니다.",
      "<b>정렬</b> — 종합 점수 · 세기 · 마지널 위험 · 물량.",
      "행 하나가 (등급, 아이템) 한 쌍입니다. 누르면 오른쪽에 근거가 열립니다."] },
    { table: { head: ["분류", "뜻"], rows: [
      ["신규 아이템", "어느 등급의 판정 아이템도 아닌데 유의 — 새 모니터링 후보"],
      ["타 아이템", "다른 등급의 판정 아이템인데 이 등급과도 관련"],
      ["판정 아이템", "그 등급을 가르는 아이템이라 유의한 것이 당연"],
      ["재검토", "판정 아이템인데 유의하지 않음"],
      ["가비지 후보", "이산형 · 급격한 이상치 · 계단형 · 효과 작음 — 순위에서 뺀 것"]] } },
    { table: { head: ["열", "읽는 법"], rows: [
      ["분포", "good 원소와 fail 원소의 분포 · 점선은 판정 기준 · 색 띠는 마지널 구간"],
      ["방향 · 세기", "fail 원소의 값이 good 원소보다 높은지 낮은지, 그 차이의 세기(5칸)"],
      ["Warning / 부담", "모니터링 정의로 봤을 때, 그 등급이 나온 egg 중 잡히는 비율 / 그 외 egg 중 잡히는 비율"],
      ["판정 기준과 거리", "fail 원소의 중앙값이 판정 기준에서 떨어진 정도(good 원소의 σ 단위)"],
      ["위치 유형", "영역형(맵에서 모여 있음) · 산발형(흩어져 있음) — 둘 다 모니터링 대상"],
      ["기간 일관성", "기간을 나눠 봤을 때 같은 방향이 유지된 정도(10칸)"]] } },
    { text: "아이템 이름 아래 <em>같은 계열 외 N개</em>는 이름 앞부분이 같은 아이템을 대표 하나로 접은 것입니다. 누르면 펼쳐집니다." },
    { shot: "05_signal_detail", alt: "신호 탐색 · 근거", items: [
      "결론 한 문장과 도장입니다.",
      "<b>척도 4개</b> — 세기 · 기간 일관성 · 판정 기준과 거리 · 위치 유형.",
      "<b>분포</b> — good 원소와 fail 원소를 겹쳐 봅니다. 오른쪽 버튼으로 높이 기준과 범위를 바꿉니다.",
      "<kbd>이전</kbd> · <kbd>다음</kbd> · <kbd>닫기</kbd> — 키보드 <kbd>↑</kbd> <kbd>↓</kbd>로 넘기고 <kbd>Esc</kbd>로 닫습니다."] },
    { shot: "05b_signal_open", alt: "신호 탐색 · 근거 맨 아래", items: [
      "근거 맨 아래 <kbd>모니터링 정의 열기</kbd> — 시트를 옮기지 않고 오른쪽에서 이 쌍의 모니터링 정의를 엽니다."] }] },

  { part: "찾기", sheet: "gradecard", sheetName: "등급 카드", title: "등급 배경 보기", goal: "그 등급이 지금 무엇으로 판정되는지 알고 나서 신규 아이템을 판단합니다.", blocks: [
    { text: "어느 시트에서든 화면 오른쪽 가장자리의 <kbd>등급 배경</kbd> 탭을 누르면 지금 보는 등급의 카드가 열립니다. 등급 이름에 마우스를 올리면 요약 카드가 뜨고, 거기서 <kbd>도크에 고정</kbd>을 눌러도 됩니다." },
    { shot: "06_grade_dock", alt: "등급 배경 도크", items: [
      "<kbd>따라감</kbd> — 보고 있는 등급을 따라 바뀝니다. 누르면 이 등급에 고정됩니다. <kbd>크게</kbd> — 등급 카드 시트에서 크게 봅니다. <kbd>새 창</kbd> — 별도 창으로 띄웁니다. <kbd>›</kbd> — 접습니다.",
      "<b>현행 판정 아이템</b> — 판정 기준과, 그 아이템이 이 등급 판정에서 차지하는 비율입니다.",
      "<b>최근 3개월 추이</b> — 주별 fail 원소[%]입니다.",
      "<b>판정 순서에서의 자리</b> — 이 등급에서 판정이 멈춰 뒤 아이템이 측정되지 않는 비율입니다."] },
    { text: "모니터가 두 대면 <kbd>새 창</kbd>으로 띄워 옆에 두고 보면 편합니다. 새 창이 열리지 않으면 브라우저의 팝업 차단을 확인하세요." }] },

  { part: "정의하기", sheet: "monitor", sheetName: "모니터링 정의", title: "후보 고르기", goal: "등급을 고르고, 그 등급의 후보 중 볼 것을 고릅니다.", blocks: [
    { shot: "07_monitor_pick", alt: "모니터링 정의 · 등급과 후보", items: [
      "등급을 고릅니다. 이름 옆에 지금 정의 상태가 보입니다.",
      "<b>정렬</b>(추천순 · 발생 많은 순 · 이름순)과 <b>필터</b>(전체 · 미확정 · 확정).",
      "후보는 유형별로 나옵니다. <em>추천</em>이 붙은 것부터 봅니다. 막대는 위가 Warning, 아래가 부담입니다.",
      "<kbd>같은 계열 외 N개</kbd> — 이름 앞부분이 같은 아이템을 대표 하나로 묶은 것입니다. 누르면 펼쳐집니다.",
      "<b>기존 기준 강화</b> — 이 등급의 판정 아이템에서, 판정 기준은 그대로 두고 안쪽에 모니터링선을 더하는 후보입니다."] },
    { table: { head: ["후보 유형", "뜻"], rows: [
      ["신규 아이템", "판정 아이템이 아닌 아이템"],
      ["기존 기준 강화", "이 등급의 판정 아이템 안쪽"],
      ["타 아이템", "다른 등급의 판정 아이템"],
      ["혼합", "여러 아이템의 가중 합"]] } },
    { note: "이 도구는 판정 기준을 바꾸지 않습니다. 정하는 것은 모니터링할 아이템과 모니터링선입니다." }] },

  { part: "정의하기", sheet: "monitor", sheetName: "모니터링 정의", title: "모니터링선과 주의 기준 정하기", goal: "선을 어디에 둘지, egg를 언제 주의로 볼지 정합니다.", blocks: [
    { shot: "08_monitor_line", alt: "모니터링 정의 · 카드 위쪽", items: [
      "<b>요약</b> — 신호 세기(원소 단위), Warning과 부담(egg 단위), 지금 정의 상태.",
      "<b>모니터링선</b> — 판정 기준에서 안쪽으로 몇 σ에 선을 둘지 고릅니다. 선과 판정 기준 사이가 마지널 구간입니다.",
      "<b>세는 단위</b> — <kbd>egg 전체</kbd>는 그 egg의 모든 원소로, <kbd>가장 나쁜 그리드</kbd>는 마지널 원소가 가장 많은 그리드 하나로 셉니다. 그리드 정보가 있는 데이터에서만 보입니다.",
      "<b>egg 주의 기준</b> — 마지널 원소가 이 비율 이상이면 그 egg를 주의로 봅니다.",
      "<kbd>부담 5%에 맞추기</kbd> — 부담률이 목표가 되는 주의 기준을 넣어 줍니다."] },
    { table: { head: ["지표", "뜻", "좋은 방향"], rows: [
      ["Warning률", "이 등급이 나온 egg 중 주의로 잡힌 비율", "높을수록"],
      ["부담률", "이 등급이 나오지 않은 egg 중 주의로 잡힌 비율", "낮을수록"]] } },
    { text: "선이나 주의 기준을 바꾸면 아래 분포와 그림, Warning률 · 부담률이 바로 따라 바뀝니다." }] },

  { part: "정의하기", sheet: "monitor", sheetName: "모니터링 정의", title: "그림으로 확인하기", goal: "숫자가 맞는지 egg 한 장 한 장으로 확인합니다.", blocks: [
    { shot: "09_monitor_charts", alt: "모니터링 정의 · 산점도 · 맵 · Warning 곡선", items: [
      "<b>egg별 값 · 등급[%]</b> — 점 하나가 egg 하나입니다. 가로는 egg별 아이템 값, 세로는 egg별 등급[%]이고 주황 점은 주의로 잡힌 egg입니다. 점을 누르면 그 egg가 맵에 열립니다.",
      "<b>egg 한 장에서 본 모습</b> — 원소 자리마다 안정범위 · 마지널 · fail 원소를 색으로 보여 줍니다. <kbd>‹</kbd> <kbd>›</kbd>로 다른 egg로 넘깁니다.",
      "<b>Warning 곡선</b> — 주의 기준을 옮길 때 Warning률과 부담률이 어떻게 바뀌는지입니다. 왼쪽 위에 붙을수록 좋고, 곡선 위를 누르면 그 기준으로 바뀝니다."] },
    { shot: "09b_monitor_multi", alt: "모니터링 정의 · 여러 egg 선택", items: [
      "점을 끌어 상자로 묶거나 <kbd>Shift</kbd>+클릭으로 여러 egg를 고릅니다.",
      "고른 egg를 겹친 맵이 나옵니다. 아래 작은 그림을 누르면 한 장씩 보고, <kbd>선택 해제</kbd>로 돌아갑니다."] },
    { text: "카드 맨 아래에 Warning률 · 부담률 · 농축 배수 · 값 연속성이 정리되어 있습니다. 선과 주의 기준의 기본값은 앞 기간 egg로 정한 것이고, <em>뒤 기간</em> 값은 나머지 egg에서 다시 잰 것입니다. 두 값이 크게 다르면 기간에 따라 흔들리는 정의입니다." }] },

  { part: "정의하기", sheet: "monitor", sheetName: "모니터링 정의", title: "판단 남기기", goal: "본 후보마다 판단을 남기고 다음으로 넘어갑니다.", blocks: [
    { shot: "10_monitor_decide", alt: "모니터링 정의 · 판단 줄", items: [
      "<b>메모</b> — 판단과 함께 저장됩니다.",
      "<kbd>후보</kbd> 더 볼 것 · <kbd>확정</kbd> 이 정의로 정함 · <kbd>보류</kbd> 판단을 미룸 · <kbd>제외</kbd> 쓰지 않음. 지금 화면의 모니터링선 · 세는 단위 · 주의 기준이 함께 저장됩니다.",
      "<kbd>다음 후보 →</kbd> — 목록의 다음 후보로 넘어갑니다. 그 등급을 다 보면 다음 등급으로 갑니다."] },
    { text: "판단은 다른 버튼을 눌러 바꾸거나 <kbd>지우기</kbd>로 없앨 수 있습니다. 사이드바의 <em>모니터링 정의</em> 옆 숫자는 아직 확정하지 않은 등급 수입니다." }] },

  { part: "공유 · 관리", sheet: "decided", sheetName: "확정 목록", title: "확정 목록 검토하고 내보내기", goal: "정한 것을 한 번에 훑어보고 파일로 내보냅니다.", blocks: [
    { shot: "11_decided", alt: "확정 목록", items: [
      "<b>등급별 정의 현황</b> — 확정 · 후보만 · 보류만 · 정의 없음.",
      "<kbd>판단별</kbd> · <kbd>아이템별</kbd>로 묶음을 바꿉니다.",
      "아이템을 누르면 이 화면 오른쪽에 그 정의가 열립니다. 판단은 행 끝에서 바로 바꿀 수 있습니다.",
      "<kbd>엑셀로 내보내기</kbd> — 정의와 판단을 엑셀로 저장합니다."] },
    { shot: "12_export", alt: "내보내기 · 근거 패키지", items: [
      "<kbd>내보내기</kbd> — 근거 패키지를 만듭니다. 집계값만 담고 원소 단위 값은 담지 않습니다.",
      "<kbd>근거 패키지</kbd> · <kbd>저장소</kbd> 전환.",
      "쌍을 누르면 오른쪽에서 그 근거로 이동합니다."] },
    { shot: "12b_storage", alt: "저장소", items: [
      "<b>사용량</b> — 목표와 상한 대비 얼마나 썼는지입니다.",
      "<b>정리</b> — 지워도 다시 만들 수 있는 것부터 나옵니다. <kbd>지우기</kbd>는 한 번 더 눌러야 실행됩니다."] },
    { text: "집계 결과 전체가 든 엑셀은 실행 시트의 <kbd>엑셀 보고서</kbd>에서 만듭니다." }] },

  { part: "공유 · 관리", sheet: "config", sheetName: "설정", title: "설정을 바꿨을 때", goal: "무엇을 바꿨는지에 따라 다시 눌러야 하는 것이 다릅니다.", blocks: [
    { shot: "13_config", alt: "설정 시트", items: [
      "<b>자주 바꾸는 설정</b> — 분석 기간(실행 시트의 <kbd>기간 설정</kbd>과 같은 값), 최대 워커, 메모리 한도, DB 동시 조회 상한.",
      "<b>가비지 판정 기준</b> — 무엇을 가비지 후보로 걸러 낼지.",
      "<b>모니터링 정의</b> — 등급별 후보 수, 계열로 묶는 이름 토큰 수, 부담률 목표, 표본 tray 수.",
      "<b>선택 컬럼 이름</b> — 조회 결과의 좌표 · 그리드 컬럼명이 기본과 다를 때만 적습니다.",
      "<kbd>설정 저장</kbd> — 형식만 확인하고 바로 끝납니다. 이전 파일은 .bak으로 남습니다."] },
    { table: { head: ["바꾼 것", "반영하려면"], rows: [
      ["가비지 판정 기준 · 등급별 후보 수 · 이름 토큰 수 · 부담률 목표", "저장한 뒤 실행 시트에서 <kbd>다시 집계</kbd> (tray를 다시 조회하지 않음)"],
      ["기존 tray 다시 처리 · 그리드 통계 채우기", "실행 시트에서 <kbd>시작</kbd> — 다시 처리할 tray 수를 보여 주고 한 번 더 확인함 · 끝나면 자동으로 꺼짐"],
      ["좌표 · 그리드 컬럼 이름 · 표본 tray 수", "다음 실행부터 반영"],
      ["분석 기간 · 스크린 디스크립션", "실행 시트에서 다시 실행 (이미 처리한 tray를 다시 처리한 뒤 자동으로 다시 집계)"],
      ["최대 워커 · 메모리 한도 · DB 동시 조회 상한", "다음 실행부터 반영 (결과는 바뀌지 않음)"]] } },
    { text: "결과가 이전 설정으로 계산된 것이면 결과 시트 위에 띠가 뜨고, 무엇을 눌러야 하는지 알려 줍니다." },
    { shot: "13b_rework_confirm", alt: "실행 시트 · 기존 tray 다시 처리 확인", items: [
      "이미 처리한 tray 가운데 몇 개를 지우고 다시 처리하는지, 예상 시간과 함께 보여 줍니다.",
      "왜 다시 처리하는지입니다. 설정의 <em>기존 tray 다시 처리</em> · <em>그리드 통계 채우기</em>를 켰거나, 평가 아이템 목록 · 구간 수 · 마지널 폭 · good 등급을 바꾸면 나옵니다.",
      "<kbd>다시 처리하고 시작</kbd> — 진행합니다. <kbd>다시 처리 없이 시작</kbd> — 설정을 끄고, 처리한 tray는 그대로 둔 채 새 tray만 처리합니다. <kbd>취소</kbd> — 아무것도 하지 않습니다."] },
    { note: "실행 시트에서 <kbd>시작</kbd> · <kbd>이어서 실행</kbd>을 눌렀을 때 이미 처리한 tray를 지우게 되면, 바로 시작하지 않고 이 창으로 한 번 더 묻습니다." },
    { text: "<em>기존 tray 다시 처리</em> · <em>그리드 통계 채우기</em>는 다시 처리가 모두 끝나면 자동으로 꺼집니다. 중간에 멈췄다가 이어서 실행하면 다시 묻지 않고 이어서 처리합니다. 실행 중에 설정을 저장했다면 자동으로 끄지 않습니다." }] },
];

const MAN_FAQ = [
  ["오른쪽 위 상태가 <em>끊김 · 이어서 실행 필요</em>", "실행 시트에서 <kbd>이어서 실행</kbd>을 누릅니다. 끝난 tray는 건너뜁니다."],
  ["결과 시트 위에 <em>이전 설정</em> 띠가 뜸", "띠에 적힌 대로 <kbd>다시 집계</kbd>하거나 다시 실행합니다."],
  ["맵이나 그리드 그림이 보이지 않음", "설정의 <em>선택 컬럼 이름</em>이 조회 결과와 맞는지 확인합니다. 맞지 않으면 오류 없이 맵 · 그리드 기능만 꺼집니다."],
  ["후보에 <em>선을 둘 구간에 값이 없습니다</em>", "판정 기준 근처에 값이 없어 모니터링선을 둘 수 없는 아이템입니다. 다른 후보를 봅니다."],
  ["후보에 <em>비교할 egg 수가 부족합니다</em>", "표본에 그 등급이 나온 egg가 적습니다. 설정에서 표본 tray 수를 늘리면 나아집니다."],
  ["등급 카드의 <kbd>새 창</kbd>이 열리지 않음", "브라우저의 팝업 차단을 풉니다."],
];

const MAN_TERMS = [
  ["tray", "분석이 한 번에 처리하는 묶음입니다. egg 여러 개가 한 tray입니다."],
  ["egg", "모니터링의 단위입니다. 원소가 x · y 좌표로 둥글게 놓여 있습니다."],
  ["원소", "값을 재고 등급을 매기는 가장 작은 단위입니다."],
  ["그리드", "이웃한 원소를 사각형으로 묶은 구역입니다."],
  ["good 원소 · fail 원소", "good 등급인 원소와, 보고 있는 등급으로 판정된 원소입니다."],
  ["판정 기준", "아이템의 하한 · 상한입니다. 이 도구는 바꾸지 않습니다."],
  ["모니터링선", "판정 기준 안쪽에 더하는 선입니다."],
  ["마지널 구간", "모니터링선과 판정 기준 사이입니다. 여기에 든 원소가 마지널 원소입니다."],
  ["Warning률", "그 등급이 나온 egg 중 주의로 잡힌 비율입니다."],
  ["부담률", "그 등급이 나오지 않은 egg 중 주의로 잡힌 비율입니다."],
  ["표본 tray", "원본 값을 보관해 두는 tray입니다. 모니터링 정의의 계산과 그림에 씁니다."],
];

const MAN_KEY = "eggplant.manual.done";
function manDone() { try { return new Set(JSON.parse(localStorage.getItem(MAN_KEY) || "[]")); } catch (e) { return new Set(); } }
function manSave(set) { try { localStorage.setItem(MAN_KEY, JSON.stringify([...set])); } catch (e) { /* kept for this visit only */ } }
let MAN_WATCH = null, MAN_Y = 0;   // where the reader was: coming back from a sheet returns there

function manBlock(b) {
  if (b.shot) {
    const z = MAN_SIZE[b.shot], dim = z ? ` width="${z[0]}" height="${z[1]}"` : "";
    return `<figure class="hbfig"><button class="hbimg" data-zoom="${esc(b.shot)}" aria-label="${esc(b.alt)} 크게 보기"><img src="${manSrc(b.shot)}" alt="${esc(b.alt)}"${dim} loading="lazy" decoding="async"></button>
      <ol class="hbmarks">${b.items.map((t, i) => `<li><i class="hbno">${i + 1}</i><span>${t}</span></li>`).join("")}</ol></figure>`;
  }
  if (b.table) return `<div class="hbtw"><table class="hbtab"><thead><tr>${b.table.head.map((h) => `<th>${h}</th>`).join("")}</tr></thead>
    <tbody>${b.table.rows.map((r) => `<tr>${r.map((c, i) => i ? `<td>${c}</td>` : `<th>${c}</th>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  if (b.note) return `<p class="hbnote"><b>꼭 확인</b>${b.note}</p>`;
  return `<p class="hbtext">${b.text}</p>`;
}

function viewManual(param) {
  setSource("");
  const done = manDone(), n = MANUAL.length;
  const idx = MANUAL.map((s, i) => `${i === 0 || MANUAL[i - 1].part !== s.part ? `<div class="hbip">${esc(s.part)}</div>` : ""}
    <a class="hbi${done.has(i) ? " done" : ""}" data-go="${i}"><i>${i + 1}</i><span>${esc(s.title)}</span></a>`).join("");
  const steps = MANUAL.map((s, i) => `<section class="card hbstep" id="man-${i + 1}" data-i="${i}">
      <header class="hbsh"><i class="hbsn">${i + 1}</i><div><h2>${esc(s.title)}</h2><p>${esc(s.goal)}</p></div><span class="sp"></span>
        <a class="btn sm" href="#${s.sheet}">${esc(s.sheetName)} 시트 열기 →</a></header>
      ${s.blocks.map(manBlock).join("")}
      <footer class="hbsf"><button class="btn sm${done.has(i) ? " pri" : ""}" data-done="${i}">${done.has(i) ? "✓ 완료함" : "이 단계 완료로 표시"}</button><span class="sp"></span>
        ${i + 1 < n ? `<a class="lnk" data-go="${i + 1}">다음 · ${i + 2}. ${esc(MANUAL[i + 1].title)} →</a>` : `<a class="lnk" data-go="faq">막혔을 때 보기 →</a>`}</footer></section>`).join("");
  view(`<div class="hb"><nav class="hbindex" aria-label="매뉴얼 차례"><div class="hbih"><b>차례</b><span id="hbprog"></span></div>${idx}
      <div class="hbip">참고</div><a class="hbi ref" data-go="faq"><i>?</i><span>막혔을 때</span></a><a class="hbi ref" data-go="terms"><i>가</i><span>용어</span></a></nav>
    <div class="hbbody"><div class="card hbintro"><b>처음부터 순서대로 따라 하면, 분석을 돌리고 등급별 모니터링 아이템을 정해 내보내는 데까지 갑니다.</b>
        <p>그림의 번호는 그 아래 설명의 번호와 같습니다. 그림은 합성 데이터로 만든 예시 화면이고, 누르면 크게 보입니다.</p></div>
      ${steps}
      <section class="card hbstep" id="man-faq"><header class="hbsh"><i class="hbsn ref">?</i><div><h2>막혔을 때</h2><p>자주 만나는 상황과 할 일입니다.</p></div></header>
        <div class="hbtw"><table class="hbtab"><thead><tr><th>상황</th><th>할 일</th></tr></thead><tbody>${MAN_FAQ.map(([a, b]) => `<tr><th>${a}</th><td>${b}</td></tr>`).join("")}</tbody></table></div></section>
      <section class="card hbstep" id="man-terms"><header class="hbsh"><i class="hbsn ref">가</i><div><h2>용어</h2><p>화면에 나오는 말의 뜻입니다.</p></div></header>
        <dl class="hbterms">${MAN_TERMS.map(([a, b]) => `<div><dt>${a}</dt><dd>${b}</dd></div>`).join("")}</dl></section></div></div>
    <div class="hbzoom" id="hbzoom" hidden><img alt=""></div>`);

  const go = (k, smooth) => { const el = $("#man-" + (k === "faq" || k === "terms" ? k : +k + 1)); if (el) el.scrollIntoView({ block: "start", behavior: smooth ? "smooth" : "auto" }); };
  const prog = () => { const d = manDone(); $("#hbprog").textContent = d.size ? `${d.size} / ${n} 완료` : ""; };
  // the index jumps (a long glide would pass ten steps); the 'next' link at the foot of a step glides
  $$("#view [data-go]").forEach((a) => a.onclick = () => go(a.dataset.go, !a.closest(".hbindex")));
  $$("#view [data-done]").forEach((b) => b.onclick = () => {
    const d = manDone(), i = +b.dataset.done; d.has(i) ? d.delete(i) : d.add(i); manSave(d);
    b.classList.toggle("pri", d.has(i)); b.textContent = d.has(i) ? "✓ 완료함" : "이 단계 완료로 표시";
    $(`.hbi[data-go="${i}"]`).classList.toggle("done", d.has(i)); prog();
  });
  prog();
  const zoom = $("#hbzoom");
  $$("#view [data-zoom]").forEach((b) => b.onclick = () => { zoom.querySelector("img").src = manSrc(b.dataset.zoom); zoom.hidden = false; });
  zoom.onclick = () => { zoom.hidden = true; };
  // the index follows the step in view: the last step whose top has passed the upper part of the window, the last one at the page end
  removeEventListener("scroll", MAN_WATCH);
  let tick = 0;
  MAN_WATCH = () => { if (tick) return; tick = requestAnimationFrame(() => { tick = 0;
    const secs = $$("#view .hbstep"); if (!secs.length) return removeEventListener("scroll", MAN_WATCH);
    let cur = secs[0]; secs.forEach((x) => { if (x.getBoundingClientRect().top <= innerHeight * 0.3) cur = x; });
    if (innerHeight + scrollY >= document.documentElement.scrollHeight - 2) cur = secs[secs.length - 1];
    $$(".hbindex .hbi").forEach((x) => x.classList.toggle("on", "man-" + (/^\d+$/.test(x.dataset.go) ? +x.dataset.go + 1 : x.dataset.go) === cur.id)); MAN_Y = scrollY; }); };
  const back = param ? 0 : MAN_Y;                                               // pictures keep their place while loading, so the offset still fits
  addEventListener("scroll", MAN_WATCH, { passive: true });
  if (back > 0) requestAnimationFrame(() => { scrollTo(0, back); MAN_WATCH(); }); else MAN_WATCH();
  if (param) { const k = /^\d+$/.test(param) ? Math.min(n, Math.max(1, +param)) - 1 : param; requestAnimationFrame(() => go(k, false)); }
}
addEventListener("keydown", (e) => { const z = document.getElementById("hbzoom"); if (e.key === "Escape" && z && !z.hidden) z.hidden = true; });
