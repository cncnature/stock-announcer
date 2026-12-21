#!/usr/bin/env node
/* 투자 대가 원탁회의 CLI — Claude Code 스킬(.claude/skills/investor-council)과 터미널에서 쓰는 도구
 * 사용: node tools/council_cli.js 005930 [--avg 57360 --qty 10 --stop 52000 --target 70000 --weight 0.3 --bond 3.0] [--api http://localhost:8765]
 * server.py(또는 Cloudflare Worker)의 /api/detail 에서 일봉·지표·연간 재무를 받아 static/advisor-engine.js 로 계산해 JSON 으로 출력한다.
 * 화면(index.html 상세 패널)과 같은 엔진을 쓰므로 결과가 같다(단, 화면은 매물대 손절 점수까지 넣어 '시간 지평 분리'를 계산). */
const path = require("path");
const Advisor = require(path.join(__dirname, "..", "static", "advisor-engine.js"));
const args = process.argv.slice(2), code = args.find(a => /^[0-9A-Za-z]{6}$/.test(a));
const opt = k => { const i = args.indexOf("--" + k); return i >= 0 ? args[i + 1] : undefined; };
const numOpt = k => opt(k) != null ? Number(opt(k)) : undefined;
if (!code) { console.error("사용: node tools/council_cli.js <종목코드 6자리> [--avg 평균가 --qty 수량 --stop 손절가 --target 목표가 --weight 계좌비중(0~1)]"); process.exit(2); }
const api = (opt("api") || "http://localhost:8765").replace(/\/$/, "");
(async () => {
  let d;
  if (opt("file")) d = JSON.parse(require("fs").readFileSync(opt("file"), "utf8"));
  else { const r = await fetch(`${api}/api/detail?code=${code}`); d = await r.json(); }
  if (!d || !d.ok) { console.error("상세 데이터를 받지 못했습니다:", d && (d.error || (d.errors || []).join("; "))); process.exit(1); }
  const c = (d.bars || []).map(b => b.c), n = c.length, px = numOpt("px") || c[n - 1];
  const ret = k => n > k ? (px / c[n - 1 - k] - 1) * 100 : null;
  const sma = k => n >= k ? c.slice(-k).reduce((s, v) => s + v, 0) / k : null;
  let g = 0, l = 0; for (let i = Math.max(1, n - 14); i < n; i++) { const df = c[i] - c[i - 1]; if (df > 0) g += df; else l -= df; }
  const rsi = n > 15 ? (l === 0 ? 100 : 100 - 100 / (1 + g / l)) : null;   // 단순 14일 RSI (화면은 Wilder 평활, 근사치)
  const v = (d.bars || []).map(b => b.v), v20 = v.slice(-21, -1).reduce((s, x) => s + x, 0) / 20;
  const C = Advisor.council({ px, avg: numOpt("avg"), qty: numOpt("qty"), stop: numOpt("stop"), target: numOpt("target"), weight: numOpt("weight"),
    info: d.info || {}, fin: d.fin || null, bondYield: numOpt("bond"),
    tech: { ret5: ret(5), ret20: ret(20), ret60: ret(60), rsi, ma20: sma(20), volX: v20 ? v[n - 1] / v20 : null } });
  const out = { code, px, demo: !!d.demo, dataErrors: d.errors || [], final: C.final, consensus: +C.consensus.toFixed(2), disagree: +C.disagree.toFixed(2),
    confidence: +C.conf.toFixed(2), veto: C.veto, devil: C.devil, biases: C.biases,
    masters: C.masters.map(m => ({ id: m.id, name: m.name, score: m.score, stance: +m.stance.toFixed(2), label: m.label, reasons: m.R, ...(m.cat ? { category: m.cat } : {}),
      ...(m.pegy != null ? { pegy: +m.pegy.toFixed(2) } : {}), ...(m.iv ? { intrinsicValue: Math.round(m.iv), marginOfSafety: Math.round(m.mos) } : {}), ...(m.vetoes ? { vetoes: m.vetoes } : {}) })),
    fundamentals: Object.fromEntries(Object.entries(C.F).filter(([, x]) => typeof x !== "object" || x === null)),
    speech: Advisor.speech(code, C).map(s => s.text).join(" ") };
  console.log(JSON.stringify(out, null, 2));
})().catch(e => { console.error("오류:", e.message, "\n→ server.py 가 켜져 있는지 확인하세요 (start.bat)"); process.exit(1); });
