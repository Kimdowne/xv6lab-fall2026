# Python 접근 생성기와 xv6 기본 LRU 시뮬레이션

이 단계는 `experiment/learned-cache-admission`에서 합성 블록 접근을 만들고, 30슬롯 기본 LRU로 재생하는 환경을 구현했습니다. 기준 xv6는 `riscv` 커밋 `9857e899521d7d13ebf3067ef758a88a7674f588`입니다. 구현 범위는 [구현 계획서](learned_cache_admission_plan.md)의 1주차입니다.

## 1. 파이프라인

```text
시나리오·블록 수·seed
          ↓
generate_accesses()    접근 이벤트를 요청 순서대로 생성
          ↓
LRUCache.read()        적중/미스 및 제거한 (dev, blockno) 반환
          ↓
simulate()             측정 구간의 적중·미스·교체 횟수 집계
          ↓
run_lru.py             결과 출력
```

| 코드 | 역할 |
| --- | --- |
| [workloads.py](../simulator/workloads.py) | No-scan, ScanHot, Interleaved, Phase 접근을 생성합니다. 접근은 `dev`와 `blockno`로 식별하고 파일 ID, 파일 내 블록 번호, 접근 종류, Hot 여부, 측정 구간 여부를 함께 전달합니다. |
| [lru.py](../simulator/lru.py) | 캐시 블록을 오래된 쪽에서 최근 쪽으로 Python 리스트에 보관합니다. 적중하면 기존 항목을 마지막으로 옮깁니다. 미스면 빈 공간을 사용하고, 꽉 찼을 때만 첫 항목을 제거합니다. |
| [run_lru.py](../simulator/run_lru.py) | 이벤트를 하나씩 캐시에 보내고, 측정 구간의 접근·적중·미스와 Hot·Cold·기타 미스 및 교체 수를 셉니다. |
| [test_lru.py](../simulator/test_lru.py) | 손계산 사례, 장치 번호가 다른 블록, 메타데이터의 슬롯 점유, 시나리오별 수치와 실제 xv6 로그 재생을 검증합니다. |

생성기는 먼저 Hot 파일을 읽어 캐시를 채웁니다. 이 단계는 LRU 순서를 갱신하고 `measured=False`여서 출력 집계에는 들어가지 않습니다. ScanHot과 Interleaved는 같은 seed와 옵션에서 **같은 Cold 블록을 같은 순서로** 읽습니다. Interleaved는 정해진 블록 간격마다 Hot 접근을 끼웁니다. Phase는 회차 중간에 반복해서 읽는 Hot 집합을 다른 블록으로 바꿉니다. seed는 블록 번호 배치를 바꾸므로 접근 패턴의 일반화를 시험하려면 스캔 길이·갱신 간격·Hot 집합 크기도 바꿔야 합니다.

### 손으로 따라가는 예시

용량 2인 캐시에 `A, B, A, C, B, A`를 입력합니다. 표의 캐시 목록은 왼쪽이 LRU, 오른쪽이 MRU입니다.

| 요청 | 결과 | 교체 | 접근 후 캐시 |
| --- | --- | --- | --- |
| A | 미스 | — | A |
| B | 미스 | — | A, B |
| A | 적중 | — | B, A |
| C | 미스 | B | A, C |
| B | 미스 | A | C, B |
| A | 미스 | C | B, A |

총 5미스입니다. `A`에 적중한 뒤 `B`가 가장 오래된 블록이 됐기 때문에 `C`가 들어올 때 `B`가 제거됩니다.

## 2. 실행

Ubuntu WSL의 실험 worktree에서 Python 표준 라이브러리만으로 실행합니다.

```bash
cd /home/kimdowon/xv6-learned-cache-admission

python3 -B simulator/run_lru.py no-scan
python3 -B simulator/run_lru.py scanhot
python3 -B simulator/run_lru.py interleaved
python3 -B simulator/run_lru.py phase
python3 -B -m unittest discover -s simulator -v
```

기본값은 캐시 30슬롯, 4회차, Hot 4블록, 회차당 Cold 64블록, 교차 간격 8블록, seed 1입니다. 예를 들어 `python3 -B simulator/run_lru.py scanhot --rounds 1 --seed 42`로 한 회차를 실행할 수 있습니다.

| 합성 시나리오 | 측정 접근 | 적중 | 전체 미스 | Hot 미스 | Cold 미스 |
| --- | ---: | ---: | ---: | ---: | ---: |
| No-scan | 16 | 16 | 0 | 0 | 0 |
| ScanHot | 272 | 0 | 272 | 16 | 256 |
| Interleaved | 384 | 128 | 256 | 0 | 256 |
| Phase | 16 | 12 | 4 | 4 | 0 |

앞의 세 시나리오의 데이터 미스는 [기존 기본 xv6 실측](learned_cache_lru_precheck.log)의 부팅당 결과와 같습니다. Phase 수치는 Python에서 계산했습니다.

## 3. xv6와 어떤 부분이 일치하는가

xv6는 `bget()`에서 같은 `(dev, blockno)`를 찾고, 없으면 LRU 쪽부터 참조 없는 버퍼를 골라 재사용합니다. `bread()`는 그 버퍼의 `valid`를 검사하고, 마지막 참조가 해제될 때 `brelse()`가 버퍼를 MRU로 이동합니다. 읽기마다 버퍼를 반환하는 순차 구간에서는 Python의 `read()` 한 번이 이 과정을 수행한 뒤의 순서와 대응합니다. [버퍼 조회](../kernel/bio.c#L58) · [유효 여부 검사](../kernel/bio.c#L92) · [마지막 참조 반환](../kernel/bio.c#L117)

### 수정하지 않은 xv6와의 짧은 대조

1. QEMU를 vCPU 1개로 부팅했습니다. Hot 파일 4블록과 8블록짜리 Cold 파일 8개가 있는 임시 이미지를 조건마다 새로 복제했습니다. 기본 xv6의 `grep ^Z`로 파일을 끝까지 읽었으며, No-scan·ScanHot·Interleaved를 각각 한 회차씩 수행했습니다.
2. 부팅 후 셸 프롬프트가 뜬 다음 GDB를 붙였습니다. `bread()` 진입 시 초기 30개 버퍼의 LRU → MRU 순서와 `refcnt`를 한 번 읽었습니다. 세 실행에서 초기 슬롯은 모두 유효했고 참조 수는 0이었습니다.
3. GDB로 버퍼 키가 덮어써지기 직전의 유효한 후보를 읽고, `bread()`의 `valid` 검사 시점에 현재 블록 키와 적중 여부를 기록했습니다. 실험 바이너리 SHA-256과 사용한 명령 주소는 [xv6 참조 로그](lru_xv6_reference.log)에 있습니다.
4. 검증 테스트는 초기 순서를 Python에 그대로 넣고, 로그의 각 블록 읽기를 차례로 재생해 **적중·미스와 교체된 블록 키**를 대조합니다. 이 로그에는 데이터 블록 외에 게스트 명령 실행 중의 파일 시스템 접근도 포함돼 있습니다.

| 실제 xv6 대조 조건 | 비교한 블록 읽기 | xv6 미스 | Python과 일치한 적중·미스 및 교체 결과 | Hot 재읽기 미스 |
| --- | ---: | ---: | ---: | ---: |
| No-scan | 80 | 10 | 80 / 80 | 0 |
| ScanHot | 392 | 78 | 392 / 392 | 4 |
| Interleaved | 483 | 74 | 483 / 483 | 0 |
| 합계 | **955** | **162** | **955 / 955** | |

GDB로 기록한 구간에는 Hot 파일을 처음 읽는 워밍업과 셸에서 실행한 프로그램의 파일 시스템 접근이 포함됩니다. 따라서 GDB 표의 전체 미스와 합성 시나리오 표의 측정 미스는 집계 대상이 다릅니다. `Hot 재읽기 미스`는 Hot 파일의 최초 장치 읽기 4건을 제외한 값입니다. 최종 테스트 7개가 통과했습니다.

### 검증 범위

**같은 시작 상태와 같은 블록 순서에서 기본 xv6의 순차 적중·미스와 교체 동작을 재현했습니다.** 합성 생성기의 기본 시나리오는 데이터 이벤트를 만들고, 메타데이터 이벤트를 별도로 입력하면 같은 슬롯을 사용합니다. 동시 프로세스의 참조 유지, 로그 pinning, 쓰기와 디스크 시간은 이 모델에 포함되지 않습니다. 강제 Admit·Bypass나 Q-learning은 이후 구현 단계입니다.
