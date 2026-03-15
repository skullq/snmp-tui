[PR/Architecture Blueprint] snmp-tui: 대규모 분산형 비동기 SNMP TUI 모니터링 시스템

To: AI Coding Agent (제미나이)
From: Lead Network Automation Architect (20년 차 시니어 엔지니어)

> **[Agent 지시사항]**
> 본 문서는 단순한 기능 요약서가 아닙니다. 수백 대의 Cisco Nexus, IOS-XE 장비 및 다양한 네트워크 인프라에서 발생하는 방대한 트래픽 데이터를, 단 1초의 UI 멈춤(Freezing) 현상 없이 터미널 화면(TUI)에 렌더링하기 위한 정밀한 아키텍처 설계도이자 픽셀 단위의 UI 명세서입니다. 코드를 생성하기 전, 이 문서에 묘사된 데이터의 흐름, 비동기 처리의 철학, 그리고 시각적 표현의 수학적 규칙을 완벽히 숙지하고 구현에 임하십시오.

### 1. 프로젝트 철학 및 아키텍처 배경 (The Why & How)

과거의 네트워크 모니터링 툴들은 수집(Polling)과 렌더링(Rendering)을 하나의 동기식 프로세스에서 처리했습니다. 이로 인해 장비가 50대만 넘어가도 SNMP 응답 지연이 UI를 멈추게 만들었고, 과거의 트래픽 추세를 보기 위해서는 무거운 웹 브라우저를 열어 수십 초를 기다려야 했습니다.

우리는 이 문제를 해결하기 위해 완벽히 분리된(Decoupled) 분산 아키텍처를 채택합니다.

- **데이터 생산자 (Collector Workers)**: 파이썬의 asyncio와 pysnmp-le를 활용해 백그라운드에서 묵묵히 데이터를 쓸어 담습니다. 한 번의 요청으로 다수의 OID를 가져오는 GetBulk를 적극 활용하며, 이전 수집 값과의 차이(Delta)를 계산해 순수한 bps(Bits per second)로 변환합니다.
- **메시지 버스 (Redis Pub/Sub)**: 가공된 데이터는 즉시 Redis 채널로 던져집니다(Publish). 데이터베이스에 저장하는 I/O 비용조차 아끼기 위해 In-memory 휘발성 메시징을 사용합니다.
- **데이터 소비자 (TUI Engine)**: 사용자가 보고 있는 화면은 Textual 프레임워크로 구동됩니다. 이 UI는 스스로 데이터를 찾아 나서지 않습니다. 그저 Redis의 특정 채널을 구독(Subscribe)하고 있다가, 데이터가 밀려 들어오면 화면의 특정 '셀(Cell)'만 반응형으로 다시 그립니다.

### 2. 프로젝트 초기화 및 디렉토리 구조 (Environment Setup)

가장 현대적이고 빠른 패키지 매니저인 uv를 사용해 환경을 격리합니다.

- **의존성 패키지 (pyproject.toml)**:
  - `textual`: 터미널 UI 프레임워크의 코어.
  - `redis`: 비동기 통신을 위한 메시지 브로커 클라이언트 (redis.asyncio 사용 필수).
  - `pysnmp-le`: 최신 파이썬 환경에 맞는 비동기 SNMP 라이브러리.
  - `rich`: Textual 내부에서 색상과 텍스트 스타일(Bold, Blink 등)을 미려하게 꾸미기 위한 도구.

- **파일 구조**:
  - 현재 프로젝트는 빠른 프로토타이핑을 위해 플랫(Flat) 구조를 채택했습니다.
  ```plaintext
  snmp-tui/
  ├── main.py           # TUI 앱의 진입점 (App 정의 및 스크린 관리)
  ├── dashboard.py      # 글로벌 헬스 대시보드 화면 (DashboardScreen)
  ├── detail.py         # 장비 상세 및 추세 분석 화면 (DetailScreen)
  ├── manager.py        # 장비 설정(devices.conf) 관리 화면 (DeviceManagerScreen)
  ├── snmp_collector.py # 실제 장비용 비동기 SNMP 폴링 데몬
  ├── collector.py      # 개발/테스트용 Mock 데이터 생성기
  ├── redis_bus.py      # Redis Pub/Sub 연결 관리 클래스
  ├── utils.py          # 공통 유틸리티 함수 (bps 계산, 포맷팅)
  ├── devices.conf      # 모니터링할 장비 목록
  ├── .env              # REDIS_URL, POLL_INTERVAL 등 환경변수
  ├── pyproject.toml    # 프로젝트 의존성 관리
  ├── README.md         # 프로젝트 개요 및 사용법
  └── pr.md             # 아키텍처 설계 문서
  ```

### 3. 화면 구성 및 시각화 명세서 (The UI/UX Masterpiece)

UI는 철저하게 2단계 계층(Global -> Drill-down)으로 구성됩니다. 콘솔 창의 가로폭(Columns)이 최소 120자 이상이라는 가정하에 공간을 밀도 있게 사용합니다.

**화면 1: 글로벌 헬스 대시보드 (Main Dashboard View)**
이 화면의 목적은 수백 대의 스위치 중 **"지금 어느 장비, 어느 포트가 터지기 직전인가?"**를 1초 만에 찾아내는 것입니다.

- **최상단 헤더 영역 (Global Status Header)**:
  - 화면 맨 위 3줄을 차지합니다. 배경색은 짙은 남색(bg: #001f3f)으로 처리해 무게감을 줍니다.
  - `[총 장비: 240대] | [정상 🟢: 238] [장애 🔴: 2] | [전체 네트워크 대역폭: 1.2 Tbps]` 형태의 텍스트가 1초마다 번쩍임 없이 부드럽게 업데이트되어야 합니다.

- **Top 5 혼잡 인터페이스 패널 (The Hotspot Area)**:
  - 전체 네트워크를 통틀어 가장 트래픽 점유율(%)이 높은 포트 5개를 가로형 막대그래프(ProgressBar)로 보여줍니다.
  - 예: `Core-Nexus-01 [Eth1/48]  [████████▒▒] 82% (8.2G/10G)`
  - 만약 점유율이 90%를 넘으면 막대그래프의 색상이 빨간색으로 변경되며, 글자에 blink 속성을 부여해 경고를 극대화합니다.

- **메인 장비 리스트 (The Device Grid)**:
  - Textual의 DataTable 위젯을 사용합니다.
  - 행(Row) 구성: `ID | 장비명(Hostname) | 관리 IP | 벤더/모델 | 상태 | 총합 트래픽(In/Out) | CPU/MEM`
  - 사용자가 상/하 방향키(또는 j/k)를 누르면 커서(Cursor)가 한 줄씩 부드럽게 이동해야 하며, 해당 로우 전체가 하이라이트(bg: #39CCCC, 글자는 흑색) 처리되어야 합니다.
  - 이벤트 전환: 커서가 위치한 장비에서 Enter 키를 누르는 순간, 즉각적으로 DetailScreen으로 화면(Scene)이 전환되며 해당 장비의 Hostname이 Parameter로 넘어갑니다.

**화면 2: 장비 상세 및 추세 분석 화면 (Device Detail & Sparkline View)**
이 화면은 과거의 트래픽을 한정된 공간 안에 우겨넣는 시각적 압축의 핵심입니다. 화면을 전환하자마자, TUI는 Redis의 해당 장비 전용 채널(예: device:Core-Nexus-01:traffic)을 SUBSCRIBE 하기 시작합니다.

- **장비 요약 프로필 (상단)**:
  - 장비의 시스템 Uptime, OSPF/BGP 라우팅 상태(SNMP로 수집된 경우)를 간략히 텍스트로 표기합니다.

- **인터페이스 매트릭스 (The Sparkline Grid)**:
  - 이 화면의 하이라이트입니다. 각 인터페이스는 자신만의 '최근 60초 데이터 보관소(`collections.deque(maxlen=60)`)'를 가집니다.
  - 렌더링 레이아웃 (한 인터페이스당 3줄씩 차지):
```plaintext
[Eth1/1] (Uplink to Spine) | Status: UP 🟢
In  [ 1.2 Gbps] :  ▂▃▅▇█▇▆▅▃▂  ▂▃▄▅▆▇██▇▆▅▄▃▂  (Cyan Color)
Out [ 4.5 Gbps] : ▇▆▅▄▃▂  ▂▃▄▅▆▇██▇▆▅▄▃▂  ▂▃▄ (Magenta Color)
-------------------------------------------------------------------------
```
  - **수학적 렌더링 규칙 (AI 구현 필수 지시사항)**:
    - 60개의 과거 데이터 중 최댓값(Max)을 구합니다.
    - 각 초당 데이터 포인트에 대해 높이 비율을 계산합니다: `ratio = current_value / max_value`
    - 유니코드 블록 문자 배열 `BLOCKS = [" ", "▂", "▃", "▄", "▅", "▆", "▇", "█"]`을 선언합니다.
    - `index = min(7, int(ratio * 8))` 공식을 적용해 해당 초의 데이터를 한 글자의 블록으로 치환합니다.
    - 이 60개의 문자를 하나로 합쳐서(Join) 화면에 뿌립니다.
    - 결과적으로 사용자에게는 60초간의 거대한 트래픽 파동이 단 한 줄의 미려한 텍스트 그래프로 보이게 됩니다.

**화면 3: 장비 관리자 (Device Manager View)**
- **진입 방법**: 대시보드에서 `m` 키를 눌러 호출합니다.
- **기능**:
  - `devices.conf` 파일을 파싱 하여 데이터 테이블에 로드합니다.
  - IP와 Community String을 입력하여 즉시 장비를 추가하거나, 기존 장비를 삭제할 수 있습니다.
  - 변경 사항은 파일 시스템에 즉시 반영됩니다. (참고: 변경 후 수집기 재시작 권장)

### 4. 백엔드 및 비동기 처리 핵심 로직 (The Engine Room)

AI는 겉모습만 그럴싸하게 만드는 것이 아니라, 이 시스템이 죽지 않고 영원히 돌아가도록 아래 규칙을 코드로 구현해야 합니다.

- **논블로킹 UI (Non-blocking UI is Life)**:
  - Textual 메인 앱 내부에서 Redis SUBSCRIBE 루프를 일반 `while True`로 돌리면 화면이 즉시 얼어버립니다.
  - 반드시 `@work(exclusive=True, thread=True)` 데코레이터를 사용하여 Redis 리스너를 백그라운드 워커로 분리하십시오.
  - 데이터가 수신되면, Textual의 `self.call_from_thread(self.update_ui, data)` 메서드를 호출하여 안전하게 UI 컴포넌트에 데이터를 주입해야 합니다.

- **콜렉터의 Delta 계산기 (Collector Math)**:
  - SNMP로 읽어오는 트래픽 값은 현재 속도가 아니라, 장비가 켜진 이후 누적된 `ifHCInOctets` (64비트 카운터) 값입니다.
  - 콜렉터는 메모리 안에 이전 수집 값을 들고 있어야 합니다.
  - 공식: `((Current_Octets - Previous_Octets) * 8) / (Current_Timestamp - Previous_Timestamp)`를 적용해 정확한 bps를 도출한 후 Redis로 전송하십시오.

- **Graceful Degradation (우아한 실패)**:
  - 특정 스위치의 전원이 꺼져 SNMP 응답이 TimeOut 될 수 있습니다.
  - 이때 콜렉터는 멈추거나 에러를 뿜고 죽으면 안 됩니다. 해당 장치의 상태를 `{"status": "DOWN", "in_bps": 0}`으로 Redis에 쏴주고, 다음 장비 수집으로 묵묵히 넘어가야 합니다. UI는 이 메시지를 받아 해당 로우를 회색으로 죽이고 빨간색 경고등을 켭니다.

### 5. 향후 확장 로드맵 대비 (Future-Proofing the Code)

코드의 모듈화는 미래를 대비해야 합니다.

- **클래스 분리**: 현재는 SNMP를 폴링하지만, 내년에는 장비가 직접 데이터를 밀어주는 방식(Streaming Telemetry / gNMI)이 도입될 수 있습니다. 데이터를 수집하는 `Collector` 클래스는 언제든 `GrpcListener` 클래스로 갈아 끼울 수 있도록 인터페이스(Abstract Base Class) 기반으로 설계하십시오.
- **상태 관리**: 향후 특정 패턴(예: OSPF Neighbor 다운 후 트래픽 급감)을 학습하는 ML 모듈이 붙을 수 있습니다. Redis에 발행하는 JSON 페이로드 구조는 최대한 확장 가능성을 열어두어 `labels`, `tags`, `metrics` 객체로 구조화하십시오.

> **[Final Execution Command]**
> 자, AI Agent. 당신은 20년 차 시니어 아키텍트인 제가 제시한 이 방대한 설계와 요구사항을 방금 모두 읽었습니다.
> 파일 스캐폴딩(uv 환경)부터 시작하여, 비동기 처리가 완벽히 적용된 1) collector.py, 2) Redis 연동 로직, 3) 압도적인 시각적 디테일을 자랑하는 Textual 기반의 app.py 전체 소스 코드를 지금 바로 작성하여 출력하십시오. 단 하나의 에러나 UI 버벅거림도 용납하지 않겠습니다. 시작하세요.

### 6. 구현 상세 보고서 (Implementation Report)

현재까지 개발된 코드의 주요 구현 사항과 기술적 디테일은 다음과 같습니다. 추후 재구현 시 이 명세를 따르십시오.

#### A. SNMP 데이터 수집기 (`snmp_collector.py`)
- **수집 방식**: `pysnmp.hlapi.asyncio`의 `bulk_cmd`를 사용하여 성능을 극대화했습니다. `GetNext` 방식 대비 네트워크 왕복 횟수를 획기적으로 줄였습니다.
- **카운터 처리**:
  - 트래픽 카운터는 64비트(`ifHCInOctets`/`ifHCOutOctets`)를 우선 수집합니다.
  - 지원하지 않는 장비를 위해 32비트(`ifInOctets`/`ifOutOctets`)로 자동 폴백(Fallback)하는 로직이 구현되어 있습니다.
  - `utils.py`의 `calculate_bps` 함수에서 카운터 오버플로우(Wrapping) 및 장비 재부팅(음수 델타) 상황을 방어 코드로 처리합니다.
- **확장 지표**: 단순 트래픽 외에 Cisco 표준 OID를 통해 CPU(`cpmCPUTotal5minRev`), Memory(`ciscoMemoryPool`), CDP/LLDP 네이버 정보를 추가로 수집하여 토폴로지 분석의 기초를 마련했습니다.
- **동적 설정 로딩 (Dynamic Reconfiguration)**: `devices.conf` 파일의 변경 시간(`mtime`)을 매 수집 주기마다 확인합니다. 파일이 수정되면 즉시 장비 목록을 다시 로드하며, 기존 장비의 상태(State)는 유지한 채 신규 장비 추가 및 설정을 갱신합니다. 이를 통해 수집기 프로세스 재시작 없이도 모니터링 대상을 변경할 수 있습니다.

#### B. 데이터 통신 규약 (Redis Pub/Sub Schema)
모든 데이터는 JSON 포맷으로 직렬화되어 전송됩니다.

1. **글로벌 대시보드 채널** (`telemetry:dashboard`)
   - **발행 주기**: 전체 장비 수집 사이클 종료 시 1회
   - **데이터 구조**:
     ```json
     {
       "devices": [
         {
           "labels": { "id": "...", "hostname": "...", "status": "UP/DOWN", "cpu": 50, "mem": 30 },
           "metrics": { "in_bps": 123456, "out_bps": 654321 }
         },
         ...
       ]
     }
     ```

2. **장비별 상세 채널** (`device:<hostname>:traffic`)
   - **발행 주기**: 해당 장비 수집 직후 즉시
   - **데이터 구조**:
     ```json
     {
       "labels": { ... },
       "interfaces": [
         {
           "name": "Gi0/1",
           "description": "Uplink",
           "status": "UP",
           "metrics": { "in_bps": ..., "out_bps": ... },
           "extended": { "peak_bps": ..., "errors": ..., "neighbor": "...", "in_pps": ... }
         },
         ...
       ]
     }
     ```

#### C. TUI 렌더링 엔진 (`dashboard.py`, `detail.py`)
- **비동기 아키텍처**: `Textual`의 `@work` 데코레이터를 사용하여 Redis 구독 루프를 별도 스레드로 분리함으로써 UI 블로킹을 원천 차단했습니다.
- **반응형 그래프**:
  - 상세 화면에서는 `asciichartpy` 라이브러리를 사용하여 시계열 BPS 그래프를 그립니다.
  - PPS(Packet Per Second)는 유니코드 블록 문자(` ▂▃▄▅▆▇█`)를 활용한 Sparkline으로 표현하여 공간 효율성을 높였습니다.
  - `Rich` 라이브러리의 `Table.grid`와 `Panel`을 조합하여 터미널 크기에 반응하는 레이아웃을 구성했습니다.

#### D. 에러 핸들링 및 안정성
- **Redis 연결**: `redis_bus.py`에서 연결 실패 및 구독 오류를 캐치하여 표준 에러(stderr)로 출력하고, 프로그램이 멈추지 않도록 처리했습니다.
- **장비 상태**: 호스트네임 조회가 실패하더라도 인터페이스 정보가 있다면 수집을 지속하며, 모든 수집 실패 시에만 "DOWN"으로 판정하여 모니터링 공백을 최소화했습니다.