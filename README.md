# 주가 아나운서 (Stock Announcer)
**네이버 증권 시세로 내 종목의 등락률과 손익률을 보여주고, 중요한 순간을 아나운서 음성으로 알려주는 로컬 웹페이지**

> 작성일 2026-12-10 · 버전 1.0 · 개인 용도
> 표시 규칙: **[확인]** 공개 자료로 확인한 내용, **[추정]** 직접 검증하지 못했거나 근사한 내용

---

## 0. GitHub에서 받기

```bash
git clone https://github.com/cncnature/stock-announcer.git
cd stock-announcer
python server.py        # Windows는 start.bat 더블클릭
```
또는 GitHub 페이지의 **Code → Download ZIP**으로 받아 압축을 풀고 `start.bat`을 실행하세요.

**GitHub Pages 데모**: 저장소 Settings → Pages → Source를 *GitHub Actions*로 두면 `static/`이 웹에 배포되어 설치 없이 **데모 시세(가상 데이터)**로 화면·음성을 체험할 수 있습니다. 네이버 실시간 시세는 브라우저 보안(CORS) 때문에 Pages에서는 받을 수 없고, 로컬에서 `server.py`를 실행해야 합니다. (비공개 저장소의 Pages는 GitHub 유료 플랜 필요)

### GitHub Pages에서 실제 시세 보기 (Cloudflare Worker 중계, 무료)
Pages는 정적 사이트라 네이버 시세를 직접 못 받습니다. `worker/worker.js`를 Cloudflare Workers(무료 플랜)에 올리면 Pages에서도 실제 시세가 나옵니다.
1. https://dash.cloudflare.com/sign-up 에서 무료 가입
2. **Workers & Pages → Create application → Import a repository** → GitHub 연결 → `cncnature/stock-announcer` 선택 → 설정은 그대로 두고 **Deploy** (저장소의 `wrangler.toml`대로 배포)
   - 대안: *Start with Hello World* 로 Worker를 만든 뒤 **Edit code**에서 `worker/worker.js` 내용을 통째로 붙여넣고 Deploy
3. 배포 후 나오는 주소(`https://stock-announcer-api.<내 아이디>.workers.dev`)를 복사
4. Pages 사이트 → 설정 → **시세 중계 주소**에 붙여넣고 **저장·연결 확인**

Worker는 네이버의 정해진 시세·검색 주소만 호출하고(임의 주소 중계 불가), `cncnature.github.io`와 `localhost:8765`에서 온 요청만 받으며, 같은 요청은 2초 캐시합니다. 다른 사이트 주소에서 쓰려면 `worker.js` 맨 위 `ALLOWED_ORIGINS`에 추가하세요. **[추정]** 네이버가 Cloudflare 서버의 요청을 막으면 동작하지 않을 수 있습니다(연결 확인 버튼으로 바로 알 수 있음).

### GitHub 로그인으로 종목 동기화
설정 → **☁ GitHub 로그인**에서 GitHub 토큰(권한은 `gist`만)으로 로그인하면, 내 계정의 **비밀 Gist** 하나에 종목·평균가·수량·목표가·손절가를 저장합니다. PC(`localhost`)와 GitHub Pages, 다른 PC 어디서 열든 같은 목록을 쓰고, 수정하면 자동 저장됩니다.
- 토큰 만들기: https://github.com/settings/tokens/new?scopes=gist&description=stock-announcer
- 토큰은 그 브라우저의 localStorage에만 저장되고, 요청은 브라우저에서 api.github.com으로만 갑니다.
- 비밀 Gist는 검색·목록에 나오지 않지만 주소를 아는 사람은 볼 수 있습니다(완전 비공개 아님).
- 음성·알림 규칙 설정은 기기마다 따로 유지됩니다.

## 1. 실행 방법 (3분)

1. **Python 설치** (이미 있으면 생략): https://www.python.org/downloads/ → 설치 화면에서 *Add Python to PATH* 체크
2. 이 폴더(`stock-announcer`)를 내 컴퓨터에 내려받기
3. 실행
   - **Windows**: `start.bat` 더블클릭
   - **Mac / Linux**: 터미널에서 `./start.sh` 또는 `python3 server.py`
4. 브라우저가 자동으로 `http://localhost:8765` 를 엽니다 → **🔊 음성과 함께 시작** 클릭
5. **＋ 종목 추가** → 종목명 검색 → 평균 매수가, 수량(선택), 목표가·손절가(선택) 입력

- 별도 패키지 설치가 필요 없습니다 (Python 표준 라이브러리만 사용).
- 서버는 내 컴퓨터(127.0.0.1)에서만 접속되며, 종목·평균가는 브라우저(localStorage)에만 저장됩니다.
- 포트 변경: `python server.py 9000`
- **추천 브라우저**: Windows는 **Microsoft Edge**(“SunHi Online (Natural)” 같은 신경망 한국어 음성이 기본 제공되어 가장 부드럽습니다), Mac은 Safari/Chrome(“Yuna”). 설정 → *한국어 음성*에서 바꿀 수 있습니다.
- 서버 없이 `static/index.html`만 열면 **데모 시세(가상 데이터)**로 화면과 음성을 체험할 수 있습니다.

| 파일 | 역할 |
|---|---|
| `server.py` | 로컬 프록시. 네이버 시세를 받아 공통 JSON으로 변환 (`/api/quotes`, `/api/search`) |
| `static/index.html` | 대시보드 + 알림 엔진 + 음성 (단일 파일, 빌드 불필요) |
| `start.bat` / `start.sh` | 실행 스크립트 |

단축키: **B** 브리핑 · **M** 음성 켜기/끄기 · **N** 종목 추가 · **Esc** 안내 중지

---

## 2. 구조

```
[브라우저 index.html] --(3초마다)--> [server.py :8765] --> polling.finance.naver.com (실시간 시세)
   ├ 알림 엔진(10개 규칙)                               └-> ac.stock.naver.com (종목 검색)
   ├ 알림 융합 · 예산 관리
   └ Web Speech API (한국어 음성) + Web Audio (알림음)
```

- 브라우저는 다른 도메인의 API를 직접 부를 수 없어서(CORS) 작은 로컬 서버가 대신 요청합니다 [1].
- 시세 엔드포인트 `polling.finance.naver.com/api/realtime/domestic/stock/{코드}` 는 공개 문서가 없는 **비공식 API**입니다 [2][3]. 필드명(`closePrice`, `fluctuationsRatio`, `compareToPreviousPrice.code`, `overMarketPriceInfo` 등)은 공개 저장소의 사용 예로 확인했습니다 **[확인]**. 2026-12-10 사용자 PC의 실제 응답(`/api/raw`)으로 필드 구조를 확인했습니다 **[확인]**. 응답에는 매수·매도 호가가 없어 체결강도는 BVC 방식으로 추정합니다. 신형 API가 실패하면 구형 `api/realtime?query=SERVICE_ITEM:` 형식으로 자동 재시도합니다.
- 서버는 같은 주소를 1.5초 동안 캐시해 과도한 호출을 막습니다. 네이버 이용약관상 개인적·비상업적 용도로만 쓰세요.

---

## 3. 화면 설계 (증시 실무 관점)

| 영역 | 내용 | 설계 이유 |
|---|---|---|
| 상단 바 | 장 상태(장전/동시호가/정규장/NXT·애프터마켓), KST 시계, 코스피·코스닥 | 같은 1% 움직임도 장 시간대에 따라 의미가 다름 |
| 계좌 요약 | 평가금액, 평가손익·수익률, **오늘 계좌 변동**, **시장 대비(계좌 등락 − 코스피)**, 음성 알림 사용량 | 누적 손익과 오늘 손익을 분리해야 “오늘 잘한 건지” 판단 가능 |
| 종목 표 | 현재가(틱 변화 시 깜빡임), 등락률, 흐름 스파크라인(전일 종가 점선 기준), **일중 범위 막대(저가–고가 + 현재가 + 평균가 ▼ + 전일종가)**, 손익률, 평가손익 | 한 줄에서 “지금 어디쯤인지, 내 평단과의 거리”를 한눈에 |
| 아나운서 패널 | 지금 읽는 문장 자막 + 파형, 건너뛰기 | 소리를 놓쳐도 자막으로 확인 |
| 알림 기록 | 우선순위 색, 규칙 종류, ↻ 다시 듣기, 무음 처리 사유 | 사후 복기 |

- 색상은 **한국 관례(상승 빨강, 하락 파랑)** 를 따릅니다.
- NXT(넥스트레이드) 가격이 오면 현재가 아래에 함께 표시합니다.

## 3-1. 종목 상세 · 전문가 패널 (종목 행 클릭)
| 영역 | 내용 | 계산 근거 |
|---|---|---|
| 내 포지션 | 수익률, 평가손익, **손익분기가**, 계좌 비중 | 손익분기 = 평균가×(1+0.015%)÷(1−0.015%−0.20%) · 2026 거래세 코스피 0.05%+농특세 0.15%, 코스닥 0.20% |
| 가격 흐름 | 120일 캔들 + 20·60일선 + 평균가/목표/손절선 + 거래량 | 네이버 일봉(fchart) |
| 가격 위치 | 52주 범위 내 위치, 고점·저점 대비, 20일 범위 | 일봉 또는 네이버 52주 값 |
| 기술 지표 | 이평 이격, RSI(14), MACD(12,26,9) 교차, 볼린저 %b, ATR(14), 거래량 배수, 5·20·60일 수익률, 연환산 변동성 | 브라우저에서 직접 계산 (Wilder RSI/ATR) |
| 외국인·기관 수급 | **N거래일 연속 순매수/순매도**, 5·20일 누적, 외국인 보유율 20일 변화, 20일 막대, 일별 표 | 네이버 종목 > 외국인·기관 (약 40거래일) **[추정: 페이지 구조 변동 가능]** |
| 밸류에이션 | PER·추정PER·PBR·EPS·BPS·배당수익률·시가총액 | 네이버 종목 지표 **[추정: 필드명 변동 가능]** |
| 매매 시나리오 | 손절 후보(ATR 2배·20일 저점·60일선), 목표 후보(20일 고점·ATR 3배·52주 고점), 손익비, 포지션 가이드, 손절/목표가 바로 설정 | 호가단위 반올림 |
| 신호 종합 | 추세·RSI·MACD·거래량·외국인/기관 연속 매매·52주 위치 점수 → 매수 우위/중립/매도 우위 + 음성 요약 | 규칙 기반 참고용, 투자 권유 아님 |

데이터가 안 맞으면 `http://localhost:8765/api/raw?code=005930&kind=info` (지표), `&kind=frgn` (수급), `&kind=chart` (일봉) 원본을 확인하세요.

## 4. 알림 규칙 (기본값, 설정에서 변경)

| # | 규칙 | 기본값 | 우선순위 | 근거 |
|---|---|---|---|---|
| 1 | 상·하한가 근접/도달 | ±27% 근접, ±29.85% 도달 | 긴급 | 가격제한폭 ±30% (2015-06-15 확대) [4] |
| 2 | VI 근접 **[추정]** | 시가 대비 ±9% | 긴급 | 정적 VI ±10% 시 2분 단일가 매매 [5]. 기준가는 원래 “직전 단일가 체결가”이며 자료마다 “전일 종가”로 설명하기도 해서 시가로 근사함. 동적 VI(코스피200 ±3%, 그 외 ±6%, 직전 체결가 기준)는 체결 단위라 3초 폴링으로는 감지하지 않음 |
| 3 | 급등락(속도) | 3분 내 ±1.5% | 높음 | 수준보다 **속도**가 수급 이벤트를 먼저 보여줌 |
| 4 | 전일 대비 단계 돌파 | 3·5·10·15·20·25% | 보통/높음 | 하루 한 번, 가장 높은 새 단계만 |
| 5 | 수익률 단계 | +3·5·10·20·30·50% | 보통/높음 | 평균단가 기준 |
| 6 | 손실률 단계 | −3·5·10·15·20·30% | 보통/높음 | 평균단가 기준 |
| 7 | 평균단가 회복/이탈 | ±0.2% 히스테리시스 | 높음 | 본전 근처 깜빡임 방지 |
| 8 | 목표가·손절가 | 사용자 입력 | 긴급 | 30분 재알림 간격 |
| 9 | 장중 신고가/신저가 | 09:30 이후, ±2% 이상 | 보통 | 시가 직후 잡음 제외 |
| 10 | 거래량 급증 | 직전 평균 × 5배 | 보통 | 가격보다 먼저 나타나는 신호 |
| + | 시장 대비 문구 | 코스피와 3%p 이상 차이 | 문구 | “종목 고유 이슈인지 시장 전체인지” 구분 |
| + | 브리핑 | 09:00 개장, 15:30 마감, 정규장 30분마다 | 보통 | 코스피·코스닥, 계좌 손익, 최강·최약 종목 |

- 첫 시세에서 이미 넘어 있는 단계는 **말하지 않고** 표시만 합니다 (새로고침 때마다 같은 말 반복 방지).
- 날짜가 바뀌면 단계 기록이 초기화됩니다. 공휴일은 반영하지 않습니다 **[추정: 휴장일엔 시세가 안 바뀌어 알림도 없음]**.
- 장 시간 기준: KRX 정규장 09:00–15:30(동시호가 08:30–09:00, 15:20–15:30), NXT 프리 08:00–08:50, NXT 애프터 15:30–20:00, KRX 애프터마켓 16:00–20:00(2026-09-14 시행) [6][7].

## 5. 음성 설계

- **음성 선택**: 브라우저의 한국어 음성 중 *Natural/Neural/Online* → *Google* → *Yuna/SunHi* 순으로 자동 선택. 속도 0.95, 높이 1.0 (차분한 뉴스 낭독 톤) [8].
- **문장 템플릿**: “삼성전자, 3분 사이 1.8퍼센트 급등했습니다. 현재가 72,000원, 전일 대비 2.3퍼센트 상승. 계좌 영향은 약 21만 원입니다.” 하락은 ‘폭락’ 같은 감정어 대신 “빠르게 하락했습니다”로 중립 표현.
- 금액은 “1억 2,300만 원”처럼 만·억 단위로 읽어 귀로 듣기 쉽게.
- 크롬의 긴 문장 끊김 문제를 피하려고 문장 단위로 나눠 읽습니다 [8].
- 백그라운드 탭에서는 브라우저가 타이머를 늦추므로(Chrome 88+ 강한 스로틀링) **Web Worker 타이머**로 폴링합니다 [9].

---

## 6. 기존 제품과의 차별점 (새 아이디어)

증권사 MTS(가격 도달 푸시), 네이버 증권 관심종목, 해외 Stock Alert 앱들은 대부분 **“조건 1개 = 알림 1개”** 구조의 텍스트 푸시입니다. 이 프로젝트는 아래 6가지를 결합했습니다.

1. **알림 융합(Alert Fusion)**: 같은 종목에서 여러 규칙이 동시에 걸리면 가장 중요한 하나를 주문장으로 삼고 나머지는 “함께 확인된 신호는 …”으로 한 문장에 붙입니다. 여러 종목이 1.5초 안에 걸리면 “3건의 변동이 있습니다…”로 묶습니다.
2. **음성 예산(Alert Budget)**: 시간당 음성 상한(기본 20회). 넘으면 보통 알림은 기록만 남기고, 긴급 알림(상·하한가, VI, 목표·손절)만 말합니다. 의료 현장의 *알람 피로* 연구에서 가져온 개념입니다 [10].
3. **이어콘(Earcon)으로 방향 선전달**: 말하기 전 0.3초 차임. 오르는 두 음 = 상승, 내리는 두 음 = 하락, 세 음 = 긴급. 움직임이 클수록 음정 폭이 넓어져 **문장을 듣기 전에 방향과 크기**를 압니다 [11].
4. **계좌 영향 금액 낭독**: 퍼센트만이 아니라 “계좌 영향 약 21만 원”처럼 **보유 수량 × 변동폭**을 말해 비중이 큰 종목의 움직임을 더 무겁게 느끼게 합니다.
5. **시장 대비 귀속(Attribution)**: “코스피보다 4.7퍼센트포인트 강한 흐름”처럼 종목 고유 이슈인지 시장 전체 흐름인지 구분해 줍니다. 상단에 계좌 등락 − 코스피 등락도 표시합니다.
6. **감정 중립 낭독**: 손실을 자극적으로 말하지 않습니다. 손실 회피·처분효과 [12], 잦은 매매가 수익을 깎는다는 연구 [13] 를 반영해 “충동 매매를 부르지 않는 알림”을 목표로 했습니다.

### 발전 제안 (다음 단계 아이디어)
- **포트폴리오 위험 음성 브리핑**: 종목 간 상관관계로 “오늘 계좌 변동의 70%는 반도체 두 종목에서 나왔습니다” 같은 기여도 분해.
- **공시·뉴스 결합**: DART OpenAPI [14] 로 급등락 시점의 공시 제목을 함께 읽어 “왜 움직였는지”까지 안내.
- **증권사 공식 API 전환**: 한국투자증권 Open API 등의 웹소켓 실시간 체결가 [15] 로 바꾸면 동적 VI 근사와 체결 강도 알림까지 가능.
- **실용신안 관점의 청구 포인트 후보**: ① 다중 규칙 동시 발생 시 우선순위 기반 문장 융합, ② 시간당 음성 예산과 우선순위 예외를 결합한 알림 피로 억제, ③ 방향·크기를 음정으로 부호화한 선행 이어콘 + 후행 음성의 2단 알림. 출원 전에는 KIPRIS·Google Patents 선행기술 조사가 필요합니다 **[추정: 동일 결합의 선행기술 존재 여부는 조사하지 않음]**.

---

## 7. 한계와 주의
- 비공식 API라 네이버가 형식을 바꾸면 동작하지 않을 수 있습니다. 화면 상단에 “데모 시세”가 뜨면 서버 연결이나 네이버 응답 문제입니다.
- 3초 폴링은 실제 체결보다 늦을 수 있습니다. 매매 판단은 증권사 HTS/MTS로 확인하세요.
- 이 도구는 정보 제공용이며 투자 권유가 아닙니다.

## 8. 레퍼런스
1. MDN, *Cross-Origin Resource Sharing (CORS)* — https://developer.mozilla.org/docs/Web/HTTP/CORS
2. jkjyys/DESK-TILES PR #5, 네이버 실시간 시세·NXT 필드 사용 예 — https://github.com/jkjyys/DESK-TILES/pull/5
3. dd3ok/naverfinance-api-skill (비공식 API 불안정성 주의) — https://skills.lc/dd3ok/naverfinance-api-skill/dd3ok-naverfinance-api-skill-skill-md
4. 한국거래소, 가격제한폭 ±30% 확대(2015.6.15) — https://global.krx.co.kr
5. KB Think, *주식 VI 발동 뜻은? 동적·정적 VI 조건과 기준* — https://kbthink.com/stock/vi.html
6. 알파스퀘어, *9월 14일부터 KRX시장 밤 8시까지 거래 가능* — https://alphasquare.co.kr/home/insight/posts/941994a5-b760-4675-8693-ba08d50374f1
7. KB Think, *대체거래소 출범! 밤에도 주식 거래* — https://kbthink.com/stock/next-trade.html
8. MDN, *Web Speech API / SpeechSynthesis* — https://developer.mozilla.org/docs/Web/API/SpeechSynthesis
9. Chrome Developers, *Heavy throttling of chained JS timers beginning in Chrome 88* — https://developer.chrome.com/blog/timer-throttling-in-chrome-88
10. Sendelbach S., Funk M. (2013), *Alarm fatigue: a patient safety concern*, AACN Advanced Critical Care 24(4):378–386
11. Blattner M., Sumikawa D., Greenberg R. (1989), *Earcons and Icons: Their Structure and Common Design Principles*, Human–Computer Interaction 4(1):11–44
12. Shefrin H., Statman M. (1985), *The Disposition to Sell Winners Too Early and Ride Losers Too Long*, Journal of Finance 40(3):777–790
13. Barber B., Odean T. (2000), *Trading Is Hazardous to Your Wealth*, Journal of Finance 55(2):773–806
14. 금융감독원 DART OpenAPI — https://opendart.fss.or.kr
15. 한국투자증권 Open API 포털 — https://apiportal.koreainvestment.com
