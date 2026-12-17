# Egg Plant (`egg_eval_tool`)

등급별로 "그 등급을 강하게 설명하는 평가 항목"을 찾기 위한 **분석 도구의 뼈대(skeleton)** 입니다.
예시 도메인은 달걀 농장(tray → egg → element → check)이며, 실제 데이터 연결은 전부 **adapter 인터페이스 뒤**에 있습니다.
이 저장소는 실제 데이터 소스, 자격증명, 실제 스키마 이름을 포함하지 않습니다.

현재 단계: **M4** (spec §17). S0~S8 연산과 전체 UI가 모두 실제 결과로 동작합니다. 실제 결과가 아직 없는 화면만 샘플 결과(fixture)를 보여 주며 화면마다 배지로 구분합니다.

---

## 1. 설치

```bash
python -m pip install -e .            # Python 3.11+
python -m pip install -e ".[dev]"     # 테스트까지
```

의존성: numpy, pandas, pyarrow, pyyaml, scipy, openpyxl. UI는 표준 라이브러리 HTTP 서버와 순수 JS/SVG로 동작하며 **외부 CDN을 쓰지 않습니다**(오프라인 환경 가능).

## 2. 빠른 시작 (합성 데이터)

```bash
python -m egg_eval_tool synth --out sample/data          # 합성 데이터 생성 (실데이터 아님)
python -m egg_eval_tool validate --config sample/sample.yaml --probe
python -m egg_eval_tool run --config sample/sample.yaml  # 재개 가능. 다시 실행하면 이어서 진행
python -m egg_eval_tool ui --config sample/sample.yaml   # http://127.0.0.1:8765
```

`python -m egg_eval_tool fixtures --config ...` 는 UI용 fixture를 다시 만듭니다(S2 결과가 있으면 그것을 간이 집계해 그럴듯한 값을 만듭니다).

## 3. 실제 데이터 연동 (코드 수정 없음)

pull한 코드는 수정하지 않습니다. 별도 패키지(예: `my_decoder`)에 아래 세 인터페이스의 구현체를 만들고 config에 class 경로만 적습니다.

```yaml
source:
  adapter_class: "my_decoder.adapters:EggSource"
  params: {}                    # 생성자 인자 (키가 *_dir, *_path, path 이면 config 위치 기준 상대경로 해석)
criteria:
  mode: "adapter"               # adapter | file
  adapter_class: "my_decoder.adapters:EggCriteria"
policy:
  adapter_class: "my_decoder.adapters:EggPolicy"   # 생략하면 policy_params 사용
```

### 인터페이스 계약 (interface version 1.0)

| 인터페이스 | 메서드 | 반환 |
|---|---|---|
| `SourceAdapter` | `list_units(job: dict) -> list[UnitRef]` | 분석 대상 tray 목록. `job["data"]`의 기간/필터 반영 |
| | `load_unit(unit: UnitRef, check_codes: list[str]) -> DataFrame` | 한 tray의 wide frame. **요청한 check만** 조회 |
| | `describe() -> dict` | (선택) 비밀정보 없는 메타 |
| `CriteriaAdapter` | `list_checks() -> list[CheckMeta]` | 평가 항목 카탈로그 |
| `PolicyAdapter` | `good_grade()`, `label_mode()`, `grade_order()`, `stage_order()` | 라벨 정책 |

정의는 `src/egg_eval_tool/adapters/base.py`에 있습니다.

**WideFrame 규칙**
- 필수 컬럼: `tray_id, egg_id, element_id, grade_code` + 요청한 check 컬럼. 메타(`stage_code, check_time, equipment_id, position_*, farm_id`)는 있으면 사용합니다.
- check 값은 **float32**, 결측은 NaN, 문자열 키/메타는 categorical 권장.
- `position_x, position_y`(egg 안에서 element의 위치, 숫자)가 있으면 위치 유형(영역형 · 산발형, §9 신호 선별)을 계산합니다. 없으면 그 표시만 빠집니다.
- 위 선택 컬럼(`position_x`, `position_y`, `grid_x`, `grid_y`)의 이름이 조회 결과에서 다르면 설정의 `source.columns`에 `도구의 이름: 조회 결과의 이름`으로 적습니다(예: `grid_x: BLOCK_X`). 조회 결과에 그 컬럼이 들어 있어야 합니다. 이름이 맞지 않으면 오류 없이 해당 기능만 꺼지므로, 실행 화면의 '그리드 신호' 표시나 모니터링 정의의 그리드 그림이 나오는지로 확인합니다.
- `grid_x, grid_y`(element가 속한 사각 그리드의 인덱스, 정수)가 있으면 모니터링 정의를 그리드로도 봅니다(§9 모니터링 정의). 없으면 그 부분만 빠집니다.
- **재검사는 adapter가 최종 측정값 + 최종 등급 1행으로 정리**합니다. element 키가 중복되면 계약 오류로 처리합니다.
- 데이터 소스가 long 형태라면 wide 변환과 그 메모리 관리는 adapter 책임입니다.

**UnitRef**: `unit_id`(문자열), `unit_time`(ISO 날짜, 정렬·주 단위 구간에 사용), `extra`(dict).

**CheckMeta**: `check_code, check_order, stage_code, direction(range|below|above), is_gate, is_composite, category, grade_code, lower, upper, unit`.
`is_composite=True` 항목은 예측변수에서 자동 제외됩니다(라벨 누수 방지). 판정에 참여하는 항목(`is_gate`)은 `grade_code`가 필수입니다.

file 모드 카탈로그(`check_catalog.csv`/`.xlsx`)의 헤더는 spec §5.2.1과 같습니다. `FileCriteriaAdapter`가 참조 구현입니다.

## 4. 파이프라인 (S0~S2)

| 단계 | 내용 | 산출 |
|---|---|---|
| S0 | config·adapter·카탈로그 검증, unit 목록, 조회할 check 결정(예측 check + 판정 check) | `state/s0_resolved.json` |
| S1 | 샘플 tray로 단계별 조기중단 여부 추정, 정상군 σ, **고정 히스토그램 경계(동결)**, tray당 피크 메모리 | `state/s1_profile.json` |
| S2 | tray별 충분통계량(`unit_stats`), 등급×항목 효과(`unit_assoc`), 판정 기여(`first_fail`) | `state/units/S2_unit_association/<tray>/` |

S2 효과크기는 δ = 2·AUC − 1 (등급군 vs 정상군, 동률 ½). 비교는 **해당 check 측정 단계까지 도달한 element끼리만** 합니다(조기중단 결측 보정). 표준오차는 Hanley–McNeil 근사에 egg 군집 설계효과(ANOVA ICC)를 곱해 키웁니다.

히스토그램 경계가 바뀌면(check 목록, 구간 수, k 변경 등) 기존 S2 결과는 무효로 보고 다시 계산합니다.

## 5. 재개·상태 규칙

- 작업 단위 = tray. 결과는 임시 디렉터리에 모두 쓴 뒤 **완료 마커와 함께 rename** 한 번으로 커밋됩니다.
- 시작할 때: 마커와 checksum이 맞으면 건너뛰고, 아니면 삭제 후 재계산합니다. 남은 임시 디렉터리도 정리합니다.
- 일시정지/중지: `state/control.json`(UI 버튼이 씀). 일시정지는 새 tray 투입만 멈추고 진행 중인 tray는 마무리합니다.
- worker 수 = min(`max_workers`, `memory_budget_gb` ÷ (tray당 피크 × (1+prefetch)), CPU 수). worker당 BLAS 스레드는 `threads_per_worker`로 고정합니다.
- 같은 config와 같은 데이터면 같은 결과가 나옵니다(seed는 config).

### 테스트용 장애 주입 환경변수
| 변수 | 동작 |
|---|---|
| `EGG_EVAL_FAULT_AFTER_UNITS=N` | 이번 실행에서 N개 커밋 후 프로세스 강제 종료(종료코드 18) |
| `EGG_EVAL_FAULT_BEFORE_COMMIT=<tray_id>` | 해당 tray를 다 쓴 뒤 커밋 직전에 강제 종료(17) |
| `EGG_EVAL_TEST_UNIT_DELAY=초` | tray마다 지연 |


### 실패 tray
- tray 하나가 `max_attempts`번 모두 실패하면 "실패"로 남기고 나머지를 계속 처리합니다. 실행은 정상 종료(종료 코드 0)로 끝나므로 자동 재개가 반복되지 않습니다. 자동 재개는 실행 프로세스가 비정상으로 죽었을 때만 동작합니다.
- 실패 tray가 `work.max_failed_share`(기본 0.02) 이하면 그 tray를 빼고 S3~S8을 진행하고, 결과에 `excluded_failed`로 남깁니다. 넘으면 집계하지 않고 기다립니다.
- 실행 화면의 실패 tray 카드에 사유별 개수와 tray 목록이 나오고, ‘다시 시도’는 실패한 tray만 다시 처리합니다(모두 성공하면 자동으로 다시 집계).

## 6. UI

`python -m egg_eval_tool ui --config ...`

화면은 작업 순서대로 일곱 개입니다.

| 단계 | 화면 | 내용 |
|---|---|---|
| 1 실행 | 실행 | 진행 · 워커 · 현행 기준표 · 단계 |
| 2 찾기 | 요약 | 결론 한 줄(분석한 쌍 → 유의 → 가비지 제외 → 남은 신호 → 신규 후보), 먼저 볼 신호 3개, 등급별 한 줄 요약, 가비지로 제외한 것 |
| | 신호 탐색 | 같은 (등급, 항목) 목록을 **항목별 · 등급별 · 불합격 원인**으로 전환. 분류(신규 후보 · 타 등급 판정 · 판정항목 · 재검토 · 가비지 후보)는 필터 칩이며 판정항목과 가비지 후보는 기본으로 접혀 있음 |
| 3 정의하기 | 모니터링 정의 · 확정 목록 | 등급별 후보(네 유형), 모니터링 선과 egg 주의 기준, 포착 · 부담, 판단과 메모 |
| 4 공유 · 관리 | 내보내기 · 저장소 · 설정 | 근거 패키지, 사용량과 정리, 설정(검증 후 저장, .bak 백업) |

신호 탐색의 행은 점수 숫자 대신 읽히는 척도로 보여 줍니다.

| 열 | 뜻 | 출처 |
|---|---|---|
| 분포 | 정상 vs 등급의 미니 분포, 기준선, 마지널 구간(각 군을 자기 최댓값에 맞춰 모양을 비교) | 근거 캐시(`evidence_dist`) — 점수 상위 300쌍과 가비지 후보 상위 150쌍. 그 밖의 행은 눌렀을 때 조회 |
| 세기 | \|δ\| 5단계: 미미 < 0.147 ≤ 약 < 0.33 ≤ 보통 < 0.474 ≤ 강 < 0.75 ≤ 매우 강 | `theta_shrunk` |
| 기준선과 거리 | 효과 방향 쪽 기준선에서 등급 중앙값까지의 거리(정상군 σ), 기준 밖 · 마지널 구간 비율 | 분포 |
| 위치 유형 | 영역형 · 산발형(둘 다 모니터링 대상), 걸러진 쌍은 계단형 · 급격한 이상치 · 0/1형 (그림은 유형 기호이며 실제 맵이 아님) | 신호 선별 열 |
| 기간 일관성 | 안정성 π를 10칸으로 | `pi_stability` |

행을 누르면 목록 옆에 근거가 열립니다(창이 좁으면 서랍). <kbd>↑</kbd><kbd>↓</kbd>로 다음 항목, <kbd>Esc</kbd>로 닫습니다. 근거는 한 문장 결론과 판단, 기준 눈금이 있는 척도 4개(세기 · 기간 일관성 · 기준선과 거리 · 위치 유형), 분포(선 옆에 이름, 구간 비율은 100 % 막대), 기간별 효과 순이며 나머지 수치는 "상세 수치"에 접혀 있습니다. 문장과 판단은 결과 값에서 규칙으로 만듭니다(예: 유의하고 신규 후보이면 "볼 만한 신규 후보", 가비지 사유가 있으면 그 사유). 분포 비교와 기간별 추이는 **S2 실측값**으로 그립니다.

달걀 표시는 뜻이 있는 자리에만 씁니다.

- 실행: 진행률은 **달걀판 5×5**(tray 한 판, 한 칸 = 4 %, 한 줄이 찰 때마다 줄 끝에 기념 달걀), 지금 상황은 한 문장(품는 중 · 메모리로 미룸/줄임 · 일시정지 · 멈춤 · 실패 · 완료), 단계는 한 줄 레일.
- 워커: **달걀 + 고리 3칸**(조회 → 계산 → 저장). 색이 상태입니다 — 청록 작업, 회색 대기, 보라 시작/교체, 자주 재시작 대기, 점선 꺼짐.
- 어느 화면에서든: 사이드바 아래 둥지와 상단 상태에 달걀 게이지, 브라우저 탭 제목에 진행률. 사이드바 구역 표시는 알 → 금 간 알 → 부화 → 병아리.
- 그 밖: 세기 5칸과 등급 점은 달걀 모양, 근거의 판단은 도장, 오류 화면은 깨진 달걀.

예전 주소(`#ranking`, `#grade/…`, `#cases/…`, `#firstfail/…`)는 신호 탐색의 해당 보기로 넘어갑니다.

**정적 데모**: `python tools/build_static_demo.py` → `demo/index.html` (서버 없이 열리는 단일 파일, 합성 데이터만 사용). UI를 고친 뒤 다시 실행하면 데모도 갱신됩니다. 실제 데이터로는 만들지 마세요.

결과 테이블은 `out/results/<table>.parquet`이 있으면 그것을, 없으면 `out/fixtures/`를 읽습니다. 화면 배지가 `Fixture` / `실제 결과`를 구분합니다. UI는 §6 스키마에만 의존합니다.


### 이전 설정 결과 표시
S3·S7·S8은 끝날 때 자기가 쓴 설정(분석 범위, 기준표 지문, 구간 설정, 분석 설정, 모니터링 정의 설정, 검증 설정, 포함 tray 수)을 `results_info.json`의 `basis`에 기록합니다. 화면은 이를 지금 설정과 비교합니다.
- 다르면 실행 화면의 S3–S8 카드가 "이전 설정"으로 바뀌고, 결과 화면 위에 바뀐 항목 비교 띠가 뜹니다. 워커 수·메모리 같은 실행 설정은 비교하지 않습니다.
- 분석 범위·기준표·구간 설정이 바뀌면 S0~S2가 "다시 필요"이고 ‘재개’로 처리합니다 (처리한 tray는 다시 씀). 점수·모니터링 정의·검증 설정만 바뀌면 ‘다시 집계’로 충분합니다.
- 엑셀 보고서 README 시트에 설정 상태·분석 기간·기준표 지문이 들어가고, 이전 설정 결과면 파일 이름에 `_이전설정`이 붙습니다. 근거 패키지 manifest에도 `result_basis`가 들어갑니다.
- 기록이 없는 예전 결과는 표시하지 않습니다.

## 7. 산출물 스키마

`src/egg_eval_tool/schemas/__init__.py`의 `SCHEMAS`가 §6 최소 필수 컬럼입니다. 보조 테이블 `importance`, `tradeoff`가 추가되어 있습니다.

근거 패키지(`out/evidence/`)는 집계값만 담고 element 단위 값은 담지 않습니다(테스트로 확인).

## 8. 테스트

```bash
python -m pytest -q
EGG_EVAL_FORBIDDEN_TOKENS=/path/to/tokens.txt python -m pytest -q tests/test_forbidden_terms.py
```

금지어 목록은 내부 정책이라 저장소에 없습니다. 파일 한 줄에 토큰 하나(정규식은 `re:` 접두어)를 적어 환경변수로 넘기면 스캔하고, 없으면 건너뜁니다(skip으로 표시).

포함된 검증: adapter 동적 로드·계약 위반, 카탈로그 csv/xlsx, 라벨 정책, 상태 저장(원자성·checksum·잠금), 통계 정확성(원자료·전수 AUC와 비교), 조기중단 도달 마스크, E2E 신호 복원(심어 둔 CASE3·양방향 신호), 재실행 시 건너뜀, 손상 tray만 재계산, 강제 종료 후 재개(중복·누락 없음), 커밋 직전 종료, 일시정지/중지/재개, config만으로 adapter 교체, fixture 스키마, 스윗스팟 탐색(달성 가능/충돌), UI API·근거 패키지.

## 9. 집계 (S3~S6)

S2가 모든 tray를 커밋하면 이어서 S3~S8과 내보내기가 자동으로 돌고(`work.aggregate_after_s2`), 결과는 `<output.dir>/results/`에 같은 스키마로 쓰입니다. 화면은 표마다 실제 결과가 있으면 그것을, 없으면 샘플 결과를 보여 줍니다. S3~S6은 데이터 소스에 접속하지 않습니다(S7의 재판정 캐시 생성만 표본 tray를 다시 조회).

```bash
python -m egg_eval_tool export-excel --config job.yaml   # 엑셀 보고서만 다시
```
다시 집계하는 명령은 §12를 보세요.

| 단계 | 방법 |
|---|---|
| 경로(§5.10) | 등급 표본 ≥ `rare_grade.min_n_unit`인 tray가 `min_units_meta`개 이상이면 meta, 아니면 합산 표본 ≥ `min_n_total`이면 pooled, 그 외 insufficient(점수 없음) |
| meta | tray별 효과 δ = 2·AUC − 1(egg 군집 보정 SE)에 랜덤효과 메타: τ² REML(Fisher scoring, DL 초기값), 신뢰구간 HKSJ(t 분포, 계수 ≥ 1로 절단) |
| pooled | 전 기간 합산 히스토그램으로 AUC 1회, SE = Hanley–McNeil × √(평균 설계효과) × √(1 + 1/출현 tray 수) |
| 축소 | 전체 (등급, 항목) 효과에 ash(0 중심 정규 혼합 + 0 점질량, EM, 영 쪽 가중 사전) → 사후평균 θ̃, lfsr |
| 안정성 π | 기간을 시간 블록으로 나눠(기본 10, 블록당 tray ≥ `stability_min_units_per_block`가 되도록 자동 축소) 블록마다 메타·축소 → 부호가 같고 lfsr < 기준인 블록 비율(분모 = 데이터가 있는 블록 수, 최소 3) |
| score A | \|θ̃\| × π, lfsr < `score.lfsr_max` 그리고 π ≥ `score.pi_min`. 도달률 < 0.5인 쌍은 비례 강등(§5.11) |
| score C | 마지널 구간(기준선 안쪽 `margin.k_sigma`·σ_정상 이내)에 든 원소를 기준선에 가까울수록 크게(기준선 1 → 구간 안쪽 끝 0, 선형) 세어, 등급군 비율이 정상군의 몇 배인지 로그 → 축소(ash) × π. S2 히스토그램으로 계산(재조회 없음). 구간 안 등급 원소가 `margin.min_count`(기본 10)개 미만이면 0. 보조 열: `margin_n`(구간 안 등급 원소 수), `margin_lift`(가중 배수) |
| 신호 선별 | score A·C 계산 뒤, 0/1형·급격한 이상치·계단형·효과 작음에 해당하는 쌍의 점수를 0으로 내리고 사유를 남김(아래 "신호 선별") |
| CASE(§5.13) | 유의 쌍을 판정항목 여부로 case1/2/3, 판정항목인데 유의하지 않으면 case1_weak, 등급 간 방향이 반대면 표시 |
| 중요도 | volume = Σ_g w_g·score A(w_g = 불합격 원소 중 등급 g 점유율), critical = max_g score A |
| 판정 기여율 | 등급별 최초 불합격 판정항목 비율 + 주별 추세: 그 주 등급 불합격 수로 가중한 기울기, 불합격 `trend.min_week_fails`(5) 미만 주 제외, 쓸 수 있는 주 `trend.min_weeks`(4) 미만이면 0. `trend_z`(기울기 / 이항 표준오차)가 \|z\| ≥ 2일 때만 화면에 증가·감소 표시 |
| 마지널 거리 | `margin_sigma` = 정상군 평균 → 기준선 거리(σ), `margin_tail_sigma` = 정상군 0.1 % 꼬리 → 기준선 거리(σ), `margin_good_share` = 마지널 구간 안 정상 비율 |

주 단위 병합(§5.9): 한 주(ISO week)의 tray가 모두 커밋되면 `unit_stats`를 `.state/stats_weekly/<yyyy-Www>.parquet`로 합산하고 tray 폴더의 통계 파일을 지웁니다(tray는 DONE 그대로, 체크섬 갱신). 중간에 끊겨도 다시 돌리면 이어서 합니다. 재조회 없이 집계를 몇 번이든 다시 돌릴 수 있습니다.

규모: 등급 × 항목 8만 쌍 × tray 250개(2천만 행) 집계가 약 20초, 메모리 약 2GB 증가(2코어 기준). tray 수에 거의 비례합니다.

### 신호 선별 (가비지 후보)

표본이 크면 아주 작은 차이도, 몇 개의 극단값도 "유의"로 나옵니다. 찾으려는 것은 **값이 분포와 이어진 채 기준선 쪽으로 다가가는** 항목이므로, 아래에 해당하는 (등급, 항목) 쌍은 순위에서 내립니다. 지우지는 않습니다: `score`·`score_C`를 0으로 두고 원래 점수는 `score_raw`, 사유는 `screen`에 남기며, 신호 탐색의 "가비지 후보" 묶음과 엑셀 "가비지 후보" 시트에서 볼 수 있습니다. 그 등급의 판정항목은 내리지 않고 수치만 붙입니다.

기준은 **값의 연속성**입니다. 맵에서의 **위치**는 걸러내는 조건이 아니라 유형 표시입니다 — 값이 분포와 이어져 있으면 맵의 무작위 위치에 낱개로 흩어져 있어도 마지널 신호입니다.

값은 tray마다 정상군 기준 강건 단위로 봅니다: z = (값 − 정상군 중앙값) / σ_r, σ_r = (정상군 84 % 분위 − 16 % 분위) / 2. \|z\| ≤ `body_sigma`(4)는 **몸통**, 그 밖 `extreme_sigma`(6)까지는 **중간 구간**, 그보다 멀면 **극단**입니다. σ_r = 0(정상군 절반 이상이 한 값)이면 그 값이 아닌 것은 모두 극단입니다.

| 사유 (`screen`) | 뜻 | 판정 |
|---|---|---|
| `discrete` 이산형 | 값이 사실상 0/1 | 가장 흔한 값 하나의 점유율 ≥ `mode_mass_max`(0.95), 또는 σ_r = 0인 tray가 절반 이상 |
| `tail` 급격한 이상치 | 차이가 분포와 끊긴 극단값에서만 나옴 | 꼬리 기여율 > `tail_share_max`(0.5)이고 중간 구간이 비어 있으며, 몸통만의 효과가 최소 효과를 넘지 못함 |
| `step` 계단형 | 위와 같되 극단값이 한 구역에 뭉쳐 있음 | 극단값의 이웃이 대부분 극단값(`adjacent_min` 0.5 이상) |
| `small` 효과 작음 | 차이가 있어도 너무 작음 | \|효과\| − `confidence_z`·SE ≤ `min_effect`(0.05, δ 단위), 또는 몸통 효과와 전체 효과의 부호가 반대 |

극단값이 주도하더라도 **값이 이어져 있으면** 살립니다: 중간 구간 원소 수 / 극단 원소 수 ≥ `valley_min`(0.2). 극단값 둘레의 이웃이 같은 방향으로 치우친 정도(`halo`, 전이 띠)는 함께 보여 주는 보조 근거입니다.

위치 유형(`position`)은 좌표가 있을 때만 나옵니다.

| 유형 | 뜻 | 판정 |
|---|---|---|
| `region` 영역형 | 맵에서 한 영역으로 모임. 더 명확한 마지널 | 이웃 9개 중앙값으로 고른 뒤의 효과 ÷ 원래 효과(`retention`) ≥ `retention_min`(0.5) |
| `random` 산발형 | 맵 전체에 무작위로 흩어짐. 똑같이 모니터링 대상 | `retention` < `retention_min` |

- 계산 위치: 몸통 효과·구간별 개수·맵 통계는 S2에서 tray마다 계산해 `unit_screen`(tray × 등급 × 항목), `unit_checkshape`(tray × 항목)로 저장합니다. 맵 통계는 tray마다 고르게 뽑은 egg `map.eggs_per_tray`(10)개에서, element마다 가까운 이웃 `map.neighbors`(8)개로 계산합니다(이웃 간격의 2.5배보다 먼 이웃은 제외). 값은 ±`extreme_sigma`로 잘라서 씁니다.
- 근거 수준(`screen_basis`): 이 통계가 있는 tray가 `min_coverage`(0.5) 이상이면 `raw`, 아니면 `hist` — 저장된 히스토그램만으로 판정합니다(양 끝 구간을 극단으로 봄). `hist`에서는 이산형과, 차이가 양 끝 구간에만 있는 경우만 잡히고 위치 유형은 나오지 않습니다.
- 이 기능 이전에 처리한 tray에는 통계가 없습니다. `analysis.screen.backfill: true`(설정 화면의 "이전 tray 다시 계산")로 두고 재개하면 그런 tray만 다시 조회해 채웁니다. 꺼 두면 새로 처리하는 tray부터 쌓입니다.
- 끄기: `analysis.screen.enabled: false`(S2 통계와 S3 판정 모두), 맵 통계만 끄려면 `analysis.screen.map.enabled: false`.
- 추가 열(`meta_assoc`): `screen, screen_basis, score_raw, core_theta`(몸통 효과), `tail_share`(꼬리 기여율), `ext_share`, `valley_ratio`(중간값 비율), `retention`(평활 유지율), `moran`(Moran's I), `halo`(전이 띠), `ext_adjacent, mode_mass, screen_trays`, `position`(위치 유형). 실행 요약은 `results_info.json`의 `screen`.
- 비용: tray 계산 시간이 항목 하나당 약 2 ms 늘어납니다(합성 tray, 2코어 기준. 대부분 맵 통계이며 `map.eggs_per_tray`에 비례).

엑셀 시트 구성은 §12를 보세요.

### 모니터링 정의 (등급별 · egg 단위)

판정 기준은 그대로 두고, 그 안쪽에 **모니터링 선**을 하나 더 두는 정의를 등급마다 만듭니다. 계산은 표본 tray의 원본 값(표본 캐시)으로 합니다.

- **마지널 원소**: 값이 모니터링 선과 판정 기준 사이에 있는 원소. 맵에서 한곳에 모여 있든 낱개로 흩어져 있든 모두 셉니다. 빼는 것은 그 egg 자신의 분포와 끊긴 값뿐입니다(egg의 중앙값에서 견고 σ의 `extreme_sigma`배 넘게 떨어져 있고, 그 앞 구간에 이어지는 값이 거의 없는 경우).
- **egg의 마지널 비율**: 그 egg에서 측정된 원소 중 마지널 원소의 비율.
- **egg 주의**: 마지널 비율이 주의 기준 이상인 egg.
- **포착률 / 부담률**: 그 등급이 나온 egg 중 주의인 비율 / 나오지 않은 egg 중 주의인 비율. 등급이 거의 모든 egg에 나오면 "평소보다 많이 나온 egg"와 나머지를 비교합니다(화면에 표시).
- **기본값**: 선은 `lines`(판정 기준에서 정상 σ의 몇 배 안쪽)의 후보 중에서, 주의 기준은 부담률이 `burden_target`이 되는 값으로 잡고 포착률이 가장 높은 선을 고릅니다. 기간의 앞부분(`discovery_share`) egg로 정하고, 나머지 egg에서 다시 잰 값을 "뒤 기간"으로 같이 보여 줍니다.

후보는 등급별 상위 `per_grade`쌍(걸러진 쌍 제외)이고 네 유형으로 묶입니다.

| 유형 | 뜻 |
|---|---|
| 신규 아이템 | 어느 등급의 판정항목도 아닌 항목 |
| 기존 기준 강화 | 그 등급 자신의 판정항목. 판정 기준 안쪽에 선을 더함 |
| 타 아이템 | 다른 등급의 판정항목 |
| 혼합 | 위 정의 2~3개의 마지널 비율을 "그 외 egg" 기준으로 맞춰 가중 합한 지수. 가중치는 각 항목이 등급 나온 egg를 가르는 정도에 비례하고, 항목을 더해도 앞 기간 포착률이 오르지 않으면 만들지 않음 |

선을 둘 판정 기준이 그 방향에 없는 항목(등급에서 값이 높아지는데 상한이 없는 경우 등)은 후보에 이유와 함께 남고 계산하지 않습니다. 앞 판정에서 멈춰 측정되지 않은 원소는 비율의 분모에서 빠집니다.

화면 **모니터링 정의**에서 선과 주의 기준을 바꿔 보면 포착률 · 부담률이 바로 다시 계산됩니다. 판단(후보 · 확정 · 보류 · 제외)과 메모는 `out/decisions.json`에 남고 다시 집계해도 지워지지 않습니다. **확정 목록**에서 등급별 정의 현황을 보고 엑셀('모니터링 정의', '확정 목록' 시트)로 내보냅니다.

```yaml
analysis:
  monitor:
    per_grade: 6          # 등급별 후보 쌍 수
    max_checks: 150       # 표본 캐시에 더 담을 항목 수 상한
    lines: [0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
    burden_target: 0.05
    discovery_share: 0.7
```

**그리드** — 조회 결과에 `grid_x`, `grid_y`(원소가 속한 사각 그리드의 인덱스, 모든 그리드 같은 크기)가 있으면 같은 정의를 그리드로도 봅니다. 없으면 이 부분만 꺼집니다.

| 보는 것 | 뜻 |
|---|---|
| 가장 나쁜 그리드 | egg 전체 비율 대신 "그 egg에서 마지널 비율이 가장 높은 그리드의 비율"로 주의를 판단. 한 그리드에 몰린 신호가 egg 전체에 희석되지 않음. 전체 기간에서 포착 − 부담이 0.05 넘게 좋으면 이 단위를 권장 |
| 그리드형 | 이웃 원소가 함께 마지널인 정도가 그리드 안에서 경계 너머보다 `grid_align_min`(2)배 이상 |
| 그리드 내 위치형 | 모든 그리드를 한 장으로 겹쳤을 때 상위 10% 자리에 마지널 원소가 고르게 퍼졌을 때의 `grid_lift_min`(3)배 이상 몰림 |
| 고정 그리드형 | egg를 겹쳐 그리드별로 셌을 때 상위 10% 그리드에 같은 기준으로 몰리고, 그리드 경계도 따름 |
| 나머지 원소 비교 | 등급이 **아닌** 원소만 놓고, 등급이 나온 그리드와 같은 egg의 다른 그리드의 마지널 비율을 비교 |

몰린 정도는 짝수 번째 egg에서 고른 자리를 홀수 번째 egg에서 재서, 많은 자리를 골랐다는 이유만으로 커지지 않게 합니다. egg 가장자리에서 잘린 그리드도 그리드 안의 자리는 온전한 그리드 기준으로 맞춥니다. 이전에 만든 표본 캐시는 다음 '다시 집계' 때 위치 · 그리드 인덱스만 표본 tray에서 한 번 더 조회해 채웁니다.

**그리드의 정상 원소로 찾는 신호 (순위 반영)** — tray 통계 단계에서 등급 × 항목마다, 그 등급이 나온 그리드의 **정상 원소**를 같은 egg의 다른 그리드의 정상 원소와 비교합니다(그리드 자리마다 평소 차이는 뺌). 등급 원소 자신은 비교에서 빠지므로 그 원소의 극단값이 효과를 만들 수 없고, egg 전체가 통째로 다른 것도 효과로 잡히지 않습니다.

- tray별 효과(순위 차이, Cliff's δ 척도)를 역분산 가중으로 합치고, tray 간 불일치가 크면 오차를 그만큼 넓힙니다. 오차는 원소가 아니라 그리드를 단위로 계산합니다.
- 그리드 신호 조건: tray `min_trays`(5)개 이상, |z| ≥ `z_min`(4), |효과| ≥ `min_effect`(0.1), 같은 방향 tray 비율 ≥ `sign_min`(0.7), 극단값(정상 분포의 견고 6σ 밖)을 빼도 효과의 `core_min`(0.5) 이상이 남을 것. 마지막 조건은 그리드가 분포에서 떨어져 통째로 튀는 경우를 걸러냅니다.
- 원소 단위로는 점수가 0인데 그리드 신호인 쌍은 그리드 점수를 점수로 받아 순위 · 분류 · 모니터링 후보에 들어갑니다(`signal_via = grid`, 화면에 '그리드' 표시). 값이 분포와 끊겨 가비지 후보가 된 쌍(0/1형 · 급격한 이상치 · 계단형)은 올리지 않습니다.
- 이미 처리한 tray에는 이 통계가 없습니다. 새로 처리하는 tray부터 쌓이고, 설정의 '기존 tray에 그리드 통계 채우기'(`analysis.grid.backfill`)를 켜면 다음 실행에서 기존 tray를 다시 처리합니다.
- 등급 원소가 그 항목에서 한 번도 측정되지 않은 쌍(앞 판정에서 멈춘 등급 × 뒤 항목)도 대상입니다. 이런 쌍은 원소 단위 통계 없이(`n_total = 0`) 그리드 점수만으로 표에 추가됩니다. 근거 패널의 분포 그림에는 등급 원소가 없고 정상 분포만 나옵니다.

결과 표 `monitor_def`: 쌍마다 유형, 기준 쪽, 선 위치, 주의 기준, egg 수, 두 집단의 평균 마지널 비율, 포착률 · 부담률 · 농축 배수, 뒤 기간 값, 끊긴 값 비율.

## 10. 표본 캐시 (S7)

모니터링 정의는 원소 단위의 원본 값이 필요하므로, 기간에 고르게 뽑은 표본 tray(`analysis.replay.sample_trays`, 기본 40)의 값을 `<state_dir>/replay/`에 따로 보관합니다. 담는 것은 후보 항목의 값과 원소의 등급 · 위치뿐입니다.

- 후보가 바뀌면 이미 보관한 tray는 그대로 두고 **빠진 항목의 열만** 조회해 더합니다.
- 표본 tray, 판정 기준, 라벨 정책이 바뀌면 캐시를 새로 만듭니다.
- 판정 기준을 옮겨 보는 기능(기준 제안 · 스윗스팟 · 등급 목표)은 없습니다. 이 도구는 판정 기준을 바꾸지 않고 모니터링 정의만 만듭니다. 설정 파일에 남아 있는 `targets`, `analysis.sweetspot`은 무시됩니다.

## 11. 순위 확인 (S8)

기간을 `validation.groups`개 구간으로 나누고 구간마다 앞 `discovery_share`를 발견, 나머지를 검증으로 둡니다. 발견 주와 검증 주에서 S3를 따로 돌려 상위 N개의 겹침과 score A의 Spearman 상관을 `rank_agreement`로 남깁니다. 모니터링 정의의 기간 검증은 정의마다 "뒤 기간" 값으로 따로 나옵니다.

## 12. 내보내기 · 스냅샷 · 보존 · 용량 (M4)

| 항목 | 동작 | 설정 |
|---|---|---|
| 엑셀 | README · 등급요약 · CASE1~3 · 양방향 · CASE1_약함 · 판정기여율 · **모니터링 정의 · 확정 목록** · 전체 점수 | `output.excel` |
| AI-bundle | `out/ai_bundle/` findings · criteria_proposal · methodology.json · summary.md (읽기 전용) | `output.ai_bundle` |
| 근거 패키지 | 상위 finding + 모니터링 정의 표와 판단 기록, 집계값만(원소 단위 값 없음) | `output.evidence_pack`, `evidence_top_n` |
| 스냅샷 | 집계할 때마다 결과 테이블을 `out/snapshots/<시각>/`에 복사, 최근 N개 유지. 중요도 표에 직전 스냅샷 순위(`rank_prev`) | `work.snapshots_keep` |
| 분석 기간 | 가장 최근 tray 기준 `window_days` 이내 주차만 집계·조회(주 단위). 0/null이면 전체 | `work.window_days` |
| 보존 | 기간 밖으로 나간 주차는 월 요약(`.state/longterm/<yyyy-mm>.parquet`: 등급×항목 효과·등급 비율·마지널 비율의 합산값)으로 바꾸고 tray 결과를 지웁니다. 지운 tray는 다시 조회하지 않습니다 | `work.retention.after_window` (monthly_summary / delete), `summary_keep_years` |
| 용량 | 목표 초과 시 경고. 상한의 90%에 닿으면 표본 캐시 → 이전 스냅샷(1개 남김) → 근거 패키지 순으로 자동 정리. 그래도 넘치면 새 tray 처리를 일시정지하고, 가장 오래된 주차 전환은 **사용자 확인**(저장소 화면 ‘요약 전환’) 후에만 합니다 | `work.storage_target_gb`, `storage_max_gb` |
| 증분 | `work.mode: incremental`: 커밋된 tray는 건너뛰고 새 tray만 S2 처리 후 S3~S8 재집계. 히스토그램 경계(항목 목록·구간 수·k)가 바뀌었으면 실행을 거부하고 full 실행을 안내합니다. 이미 병합한 주에 늦게 들어온 tray도 그 주 통계에 합칩니다 | `work.mode` |

```bash
python -m egg_eval_tool aggregate --config job.yaml                  # S3~S8 + 내보내기 (표본 캐시에 없는 항목만 표본 tray에서 조회)
python -m egg_eval_tool aggregate --config job.yaml --only-s3        # S3~S6만 (데이터 조회 없음)
python -m egg_eval_tool aggregate --config job.yaml --no-replay-build
```
실행 화면의 "다시 집계"는 같은 일을 별도 프로세스로 돌립니다(화면은 멈추지 않음).

## 13. 알려진 제한

- 모니터링 정의는 표본 tray에서 계산합니다. 표본이 작으면 드문 등급의 포착률 · 부담률은 잡음이 큽니다(`sample_trays`를 늘리면 캐시 용량이 비례해 커집니다).
- 불합격 뒤 측정을 멈추는 단계에서는 기준을 완화했을 때 그 뒤 결과를 알 수 없어 통과로 셉니다(`released_uncertain`로 따로 표시).
- 3개 이상 항목을 동시에 움직이는 탐색은 아직 없습니다(1~2개).
- `data_margin_edge`(데이터 기반 마지널 경계)는 비워 둡니다.
- 신호 선별의 기본 임계값은 합성 신호(완만한 증가 · 전이 띠가 있는 급변 · 무작위 위치의 완만한 값 · 칼같은 경계 · 분포와 끊긴 값 · 0/1형)로만 맞췄습니다. 실제 결과를 보며 `analysis.screen.*`을 조정해야 합니다.
- 위치 유형은 egg 안에서만 봅니다(egg 사이, tray 사이의 위치 관계는 쓰지 않음).
- 화면은 밝은 테마만 지원합니다.

## 워커 운영 (S2)

S2는 감독(supervisor) 프로세스가 워커를 하나씩 직접 띄워 관리합니다. 설정은 `work.max_workers`(상한, CPU 수를 넘지 않음)와 `work.supervisor` 아래 값입니다.

| 기능 | 동작 | 주요 설정 (기본값) |
|---|---|---|
| 시작 워커 수 | (여유 메모리 − 예비분) ÷ tray당 예상 메모리, 상한 이내 | `reserve_gb` 1.5 |
| 메모리 조절 | 사용률 85% 신규 투입 보류 · 90% 목표 −1 · 95% 메모리를 가장 많이 쓰는 작업 정지 후 재대기 · 75% 이하로 30초 유지 시 여유 메모리가 허용하는 만큼 증설(한 번에 현재의 절반까지) · 메모리로 멈춘 워커는 비정상 종료로 세지 않음 · 증설을 기다리는 이유는 워커 카드에 표시 | `mem_pause` `mem_shrink` `mem_kill` `mem_resume` `grow_after_s` |
| 투입 조건 | 여유 메모리 − 예비분 ≥ tray당 예상 메모리(관측값 상위 10%) | — |
| 비정상 종료 복구 | 해당 tray만 재대기, 워커는 2→4→…→60초 간격으로 재시작, tray당 3회 실패 시 실패 처리, 5분에 5회 이상 종료 시 목표 −1 | `max_attempts` `backoff_base_s` `backoff_max_s` `crash_window_s` `crash_limit` |
| 멈춤 감지 | 응답 없음 120초 또는 tray 처리 시간이 max(30분, 중앙값×4) 초과 시 강제 종료 후 재대기 | `hb_timeout_s` `unit_timeout_min_s` `unit_timeout_factor` |
| 워커 교체 | 20 tray마다 새 프로세스로 교체 (메모리 단편화 해소) | `max_units_per_worker` |
| DB 동시 조회 상한 | 0이면 제한 없음 | `db_max_concurrent` |
| 낮은 우선순위 | 워커를 보통 이하 우선순위로 실행해 PC 사용성 유지 | `low_priority` true |
| 큰 tray 먼저 | 어댑터가 `UnitRef.extra["size_hint"]`를 주면 큰 것부터 처리해 마지막 꼬리 시간을 줄임 | `order` |
| 실행 자동 재개 | 화면 서버로 시작한 실행이 비정상 종료되면 15초→… 간격으로 다시 시작(완료 tray는 건너뜀), 시간당 5회까지 | `work.auto_resume` `work.auto_resume_max_per_hour` |

실행 화면의 "워커" 카드에 워커별 상태·tray·단계·경과·메모리, 메모리 사용률(표시선 포함), 최근 조절 이벤트가 표시됩니다. 메모리 측정은 psutil이 있으면 사용하고, 없으면 Windows API / `/proc`로 대신합니다.

## 현행 기준표 (평가환경별)

실행 화면의 "현행 기준표" 카드에서 환경별 기준을 넣습니다.

- **엑셀 불러오기**: 첫 번째 시트 = 환경1, 두 번째 시트 = 환경2. 시트 이름이 환경 이름이 됩니다.
- **표 붙여넣기**: 환경1, 환경2 칸에 엑셀에서 복사한 셀을 각각 붙여넣습니다.
- 표 형식(긴 형식): `등급 · 아이템 · 하한 · 상한 · (단위)`. 머리글은 한글/영문 별칭(grade, item, lower/LSL, upper/USL, unit 등)을 인식하고, 머리글이 없으면 이 순서로 읽습니다. 저장 전에 행별 오류(숫자 아님, 하한 > 상한, 같은 환경의 아이템 중복 등)를 보여 주며 오류가 있으면 저장되지 않습니다.
- 저장하면 `criteria/e1_<hash>.csv`, `criteria/e2_<hash>.csv`로 보관되고 설정 `criteria.env_tables`에 반영되어 **현행 기준**(판정 재현 · 마진 · 모니터링 정의의 현행 값)으로 쓰입니다. "비우기"는 카탈로그 기준으로 되돌립니다.

판정 순서: 환경1 → 환경2. 환경1에서 양품(`policy_params.good_grade`)인 원소만 환경2 결과로 덮어쓰고, 환경1의 다른 등급은 최종입니다. 같은 아이템이 두 환경에 모두 있을 수 있어 기준 항목 코드는 `아이템@E1`, `아이템@E2`가 됩니다. 데이터 어댑터는 `adapters.env_criteria.split_env_code(code)`로 환경을 나눠 따로 조회하고, 환경2를 받지 않은 원소의 환경2 값은 비워(NaN) 두면 됩니다. 어느 환경 표에도 없는 카탈로그 항목은 판정 없이 분석 항목으로 남습니다.
