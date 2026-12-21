# 주가 아나운서 (stock-announcer) — Claude Code 안내

네이버 증권 시세를 음성으로 알려 주는 로컬 웹앱. `start.bat`(Windows) 또는 `python server.py` 로 http://localhost:8765 에서 실행한다.
표준 라이브러리만 쓰는 Python 서버(server.py) + 단일 파일 UI(static/index.html) + 계산 엔진(static/*-engine.js) 구조.

## 자가 자문: 투자 대가 원탁회의
- `/council <종목코드> [평균가] [수량]` → `.claude/skills/investor-council/SKILL.md` 절차로 버핏·린치·멍거 자문.
- 서브에이전트: `.claude/agents/buffett-advisor.md`, `lynch-advisor.md`, `munger-advisor.md` (서로의 결론을 보지 않고 병렬로).
- 숫자 기준은 `static/advisor-engine.js` 하나뿐이다. 규칙을 바꾸면 화면·CLI(`tools/council_cli.js`)·스킬 요약표를 함께 고친다.
- 사용자의 의사결정 기록은 `data/council-journal.md` (git 제외).

## 지켜야 할 것
- 실제 인물의 발언처럼 쓰지 않는다. "~의 원칙으로 보면".
- 매수·매도 지시 금지. 결론에는 근거와 조건을 달고 "투자 권유가 아닙니다"로 끝낸다.
- 네이버 비공식 API 필드는 바뀔 수 있다. 진단: `http://localhost:8765/api/raw?code=005930&kind=info|fin|chart|frgn`.
- 사용자는 Windows `C:\stock-announcer` 에서 실행한다. 바뀐 파일만 덮어쓸 경로와 함께 안내한다.
