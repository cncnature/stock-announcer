/* 투자 대가 원탁회의 엔진 (Investor Council) — 버핏 · 린치 · 멍거
 *
 * 무엇을 하나
 *   네이버 증권에서 받은 재무(연간 실적)·지표(PER/PBR/EPS/BPS/배당)·가격 흐름과, 사용자의 보유 정보(평균가·수량·손절가·비중)를
 *   세 대가의 '공개된 원칙'으로 각각 채점하고, 멍거의 역발상(Invert) 거부권과 행동 편향 점검을 거쳐
 *   ① 대가별 판단 ② 합의도·불일치 ③ 내 행동 편향 ④ 기술적 손절 판단과의 '시간 지평 분리' 처방을 만든다.
 *   LLM·API 키 없이 브라우저에서 돌고(규칙 기반), 같은 규칙을 .claude/skills/*.md 가 Claude Code 에 설명한다.
 *
 * 근거 (원칙 → 규칙 매핑, 숫자 기준은 아래 각 함수 주석)
 *   버핏: Berkshire Hathaway 주주서한(1977·1979: 자기자본이익률(ROE)과 적은 부채, 1987: 일관된 수익력, 1992: 내재가치·안전마진),
 *         R. Hagstrom, The Warren Buffett Way (1994) 기업·경영·재무·시장 원칙
 *   린치: P. Lynch, One Up on Wall Street (1989) 7장 6가지 종목 유형, 13장 PER·성장률(PEG)·배당 조정 PEG, 부채비율
 *   멍거: C. Munger, "The Psychology of Human Misjudgment" (1995 하버드 강연), Poor Charlie's Almanack (2005) — "Invert, always invert"
 *   처분효과: Shefrin & Statman (1985), 손실회피: Kahneman & Tversky (1979)
 *   적정 PBR = (ROE − g)/(r − g): 잔여이익(고든) 모형, A. Damodaran, Investment Valuation (2012) 'Justified P/B'
 *
 * 모든 결과는 참고용이며 투자 권유가 아니다.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.Advisor = api;
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";
  const VERSION = 2;
  const DEFAULTS = { bondYield: 3.0, discount: 10.0 };   // 국고채 10년 금리 가정(%) · 요구수익률(%) — 설정에서 바꿀 수 있음
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const isNum = v => typeof v === "number" && Number.isFinite(v);
  const mean = a => a.length ? a.reduce((s, x) => s + x, 0) / a.length : null;
  const f1 = v => (Math.round(v * 10) / 10).toFixed(1);

  /* ---------------- 재무 정리 ----------------
     fin: {periods:[{key,title,est}], rows:{"매출액":[..], "영업이익":[..], "ROE":[..], "부채비율":[..], "EPS":[..], ...}}
     (server.py·worker.js 의 parse_finance 결과. 없으면 info 의 EPS/BPS 로 대신) */
  function rowOf(fin, names) {
    if (!fin || !fin.rows) return null;
    for (const n of names) {
      const k = Object.keys(fin.rows).find(t => t.replace(/\s|\(.*?\)/g, "") === n);
      if (k) return fin.rows[k];
    }
    return null;
  }
  function actual(fin, names) {      // 실적(추정 아님)만, 오래된→최근
    const r = rowOf(fin, names); if (!r) return [];
    return fin.periods.map((p, i) => ({ p, v: r[i] })).filter(x => !x.p.est && isNum(x.v)).map(x => x.v);
  }
  function estimate(fin, names) {    // 첫 추정치(컨센서스)
    const r = rowOf(fin, names); if (!r) return null;
    const i = fin.periods.findIndex(p => p.est); return i >= 0 && isNum(r[i]) ? r[i] : null;
  }
  function cagr(a, b, n) { return a > 0 && b > 0 && n > 0 ? (Math.pow(b / a, 1 / n) - 1) * 100 : null; }

  function fundamentals(x) {
    const info = x.info || {}, fin = x.fin;
    const roeH = actual(fin, ["ROE"]).slice(-5), debtH = actual(fin, ["부채비율"]), opmH = actual(fin, ["영업이익률"]);
    const epsH = actual(fin, ["EPS"]).slice(-5), niH = actual(fin, ["당기순이익", "지배주주순이익"]).slice(-5);
    const salesH = actual(fin, ["매출액"]).slice(-5);
    const eps = isNum(info.eps) ? info.eps : epsH[epsH.length - 1];
    const bps = isNum(info.bps) ? info.bps : (actual(fin, ["BPS"]).slice(-1)[0]);
    const roeNow = roeH.length ? roeH[roeH.length - 1] : (isNum(eps) && bps > 0 ? eps / bps * 100 : null);
    const roe = roeH.length >= 3 ? mean(roeH.slice(-3)) : roeNow;           // 최근 3년 평균 (버핏: 한 해가 아닌 '일관된' 수익력)
    const roeMin = roeH.length >= 3 ? Math.min(...roeH) : null;
    // 성장률: 과거 EPS(없으면 순이익) 연평균 성장률과 다음 해 추정 EPS 성장률. 린치는 과거 성장률을 쓰되 지속 가능성을 본다
    let gHist = null;
    const base = epsH.length >= 3 ? epsH : niH;
    if (base.length >= 3) gHist = cagr(base[0], base[base.length - 1], base.length - 1);
    let gFwd = null;
    const estE = isNum(info.estEps) ? info.estEps : estimate(fin, ["EPS"]);
    if (isNum(estE) && eps > 0) gFwd = (estE / eps - 1) * 100;
    // 컨센서스(추정) 성장은 업황 급변기에 수백 %로 튀므로 ±50%로 자르고, 과거 성장과 보수적으로 혼합(낮은 쪽 60% + 높은 쪽 40%)
    //   예) 삼성전자 2026.12 추정 EPS 45,308원 / 2025 실적 6,564원 = +590% → 그대로 쓰면 PEG 가 0.3 아래로 왜곡됨 [확인: 사용자 PC 실데이터]
    const gF = gFwd == null ? null : clamp(gFwd, -50, 50);
    const g = gHist != null && gF != null ? 0.6 * Math.min(gHist, gF) + 0.4 * Math.max(gHist, gF)
      : gHist != null ? gHist : gF;
    const boom = gFwd != null && gFwd >= 100;   // 추정 이익이 한 해에 2배 이상: 업황 정점 근처일 가능성
    const lossYears = (epsH.length ? epsH : niH).filter(v => v <= 0).length;
    const lastLoss = (epsH.length ? epsH : niH).slice(-1)[0] <= 0 || (isNum(eps) && eps <= 0);
    // 경기순환 판별: 이익 변동계수(CV) 0.6 초과 또는 적자·흑자 전환 이력
    const e5 = epsH.length >= 4 ? epsH : niH;
    let cyclical = false;
    if (e5.length >= 4) {
      const m = mean(e5), sd = Math.sqrt(mean(e5.map(v => (v - m) ** 2)));
      cyclical = (m > 0 && sd / m > 0.6) || (e5.some(v => v <= 0) && e5.some(v => v > 0));
    }
    // 실적이 3년뿐이어도: 이익이 2.5배 이상 출렁이거나 영업이익률이 3배 이상 벌어지면(예: 2.5% → 13%) 업황 산업으로 본다
    if (e5.length >= 3 && e5.every(v => v > 0) && Math.max(...e5) / Math.min(...e5) >= 2.5) cyclical = true;
    if (opmH.length >= 3 && Math.min(...opmH) > 0 && Math.max(...opmH) / Math.min(...opmH) >= 3) cyclical = true;
    if (boom && e5.length >= 2) cyclical = true;
    const estPer = isNum(info.estPer) && info.estPer > 0 ? info.estPer : (isNum(estE) && estE > 0 && x.px > 0 ? x.px / estE : null);
    const per = isNum(info.per) && info.per > 0 && !(isNum(eps) && eps <= 0) ? info.per : null;
    return {
      roe, roeNow, roeMin, roeH, debt: debtH.slice(-1)[0] ?? null, debtH, opm: opmH.slice(-1)[0] ?? null, opmH,
      eps, bps, gHist, gFwd, g: g == null ? null : clamp(g, -50, 80), lossYears, lastLoss, cyclical, boom, estPer,
      per, pbr: isNum(info.pbr) ? info.pbr : null, div: isNum(info.div) ? info.div : 0, salesH,
      sales: salesH.slice(-1)[0] ?? null, years: roeH.length || epsH.length,
      coverage: [roe, per ?? (lastLoss ? 0 : null), (gHist ?? gFwd), debtH.length ? 1 : null, opmH.length ? 1 : null].filter(v => v != null).length / 5,
    };
  }

  const pt = (arr, pts, txt) => arr.push({ s: pts, t: txt });
  function verdictOf(score, table) { for (const [min, lab] of table) if (score >= min) return lab; return table[table.length - 1][1]; }
  function finish(id, name, sum, R, extra = {}) {
    const score = clamp(Math.round(50 + sum * 7), 0, 100);
    const stance = clamp((score - 50) / 20, -2, 2);
    return { id, name, sum, score, stance, R, ...extra };
  }

  /* ---------------- 버핏 ----------------
     1) ROE 3년 평균 ≥15% (+2) / 10~15 (+1) / <10 (−1) / ≤0 (−3)      — 주주서한 1979: "자기자본이익률이 경영 성과의 1차 척도"
     2) 해마다 ROE ≥10% 유지(+1), 적자 해가 있으면 (−2)              — 1987: 일관된 수익력
     3) 부채비율 <100% (+1), >200% (−1)                              — 1977·1987: 부채를 적게 쓰고 높은 ROE
     4) 영업이익률 ≥15% (+1, 가격 결정력 대리지표), <5% (−1)            — 해자(경제적 성) 근사
     5) 이익수익률(1/PER) ≥ 국고채×2 (+1), < 국고채 (−1)               — Hagstrom: 국채 수익률과 비교
     6) 안전마진: 적정가치 = BPS×(ROE−g)/(r−g), 현재가 대비 +30%↑ (+2), 0~30% (+1), −30%↓ (−2)  — 1992 서한·Graham 안전마진
     7) 시장이 탐욕(20일 +25% 또는 RSI≥75) → 신규 매수 (−1)            — 1986 서한: "남들이 탐욕스러울 때 두려워하라" */
  function buffett(F, x) {
    const R = [], t = x.tech || {}, by = x.bondYield ?? DEFAULTS.bondYield, r = (x.discount ?? DEFAULTS.discount) / 100;
    if (F.roe == null) pt(R, 0, "ROE 자료 없음: 수익력을 판단할 수 없어 보수적으로 봅니다");
    else if (F.roe <= 0) pt(R, -3, `ROE ${f1(F.roe)}%: 자본으로 돈을 벌지 못하는 회사`);
    else if (F.roe >= 15) pt(R, 2, `ROE ${f1(F.roe)}%${F.roeH.length >= 3 ? " (3년 평균)" : ""}: 자본을 잘 굴리는 회사`);
    else if (F.roe >= 10) pt(R, 1, `ROE ${f1(F.roe)}%: 무난한 수익력, 15% 기준에는 못 미침`);
    else pt(R, -1, `ROE ${f1(F.roe)}%: 15% 기준보다 낮은 수익력`);
    if (F.roeMin != null) {
      if (F.lossYears > 0) pt(R, -2, `최근 ${F.roeH.length}년 중 적자 ${F.lossYears}해: 이익이 일관되지 않음`);
      else if (F.roeMin >= 10) pt(R, 1, `최근 ${F.roeH.length}년 ROE 최저 ${f1(F.roeMin)}%: 해마다 꾸준함`);
    }
    if (F.debt != null) {
      if (F.debt < 100) pt(R, 1, `부채비율 ${Math.round(F.debt)}%: 빚에 기대지 않는 수익`);
      else if (F.debt > 200) pt(R, -1, `부채비율 ${Math.round(F.debt)}%: 빚으로 키운 ROE일 수 있음`);
    }
    if (F.opm != null) {
      if (F.opm >= 15) pt(R, 1, `영업이익률 ${f1(F.opm)}%: 가격 결정력(해자) 신호`);
      else if (F.opm < 5) pt(R, -1, `영업이익률 ${f1(F.opm)}%: 경쟁이 치열하거나 원가 압박`);
    }
    if (F.per) {
      const ey = 100 / F.per;
      if (ey >= by * 2) pt(R, 1, `이익수익률 ${f1(ey)}% (PER ${f1(F.per)}배): 국고채 ${by}%의 2배 이상`);
      else if (ey < by) pt(R, -1, `이익수익률 ${f1(ey)}%가 국고채 ${by}%보다 낮음: 채권보다 못한 값`);
    }
    let iv = null, mos = null;
    if (F.bps > 0 && F.roe != null && F.roe > 0 && x.px > 0) {
      const g = clamp((F.g ?? 0) / 100, 0, 0.06), roe = F.roe / 100;
      iv = F.bps * Math.max(0, roe - g) / (r - g);
      mos = (iv / x.px - 1) * 100;
      if (mos >= 30) pt(R, 2, `적정가치 약 ${Math.round(iv).toLocaleString("ko-KR")}원, 현재가보다 ${Math.round(mos)}% 높음: 안전마진 충분`);
      else if (mos >= 0) pt(R, 1, `적정가치 약 ${Math.round(iv).toLocaleString("ko-KR")}원, 안전마진 ${Math.round(mos)}%: 얇음`);
      else if (mos <= -30) pt(R, -2, `적정가치 약 ${Math.round(iv).toLocaleString("ko-KR")}원보다 ${Math.round(-mos)}% 비쌈: 안전마진 없음`);
      else pt(R, 0, `적정가치 약 ${Math.round(iv).toLocaleString("ko-KR")}원보다 ${Math.round(-mos)}% 비쌈`);
    }
    if ((t.ret20 != null && t.ret20 >= 25) || (t.rsi != null && t.rsi >= 75)) pt(R, -1, `최근 과열(20일 ${t.ret20 != null ? f1(t.ret20) + "%" : "-"}, RSI ${t.rsi != null ? Math.round(t.rsi) : "-"}): 남들이 탐욕스러울 때는 신중`);
    else if (t.ret60 != null && t.ret60 <= -25 && F.roe >= 12 && !F.lastLoss) pt(R, 1, `60일 ${f1(t.ret60)}% 하락했지만 수익력은 유지: 남들이 두려워할 때가 기회일 수 있음`);
    const sum = R.reduce((s, v) => s + v.s, 0);
    const label = verdictOf(Math.round(50 + sum * 7), [[72, "좋은 회사, 합리적 가격: 장기 보유 후보"], [58, "좋은 회사, 가격은 보통: 보유·분할 매수"], [42, "판단 보류: 내 능력 범위 밖"], [0, "피함: 수익력 또는 가격이 기준 미달"]]);
    return finish("buffett", "워런 버핏", sum, R, { label, iv, mos, quote: "훌륭한 회사를 적당한 가격에 사는 것이, 적당한 회사를 훌륭한 가격에 사는 것보다 낫다." });
  }

  /* ---------------- 린치 ----------------
     6가지 유형(저성장·대형우량·고성장·경기순환·회생·자산주)으로 나누고 유형별로 다르게 본다 (One Up on Wall Street 7장)
     배당 조정 PEG = PER ÷ (이익성장률 + 배당수익률): ≤0.5 (+3), ≤0.67 (+2), ≤1 (+1), ≤1.5 (−1), >1.5 (−2)
       ("성장률+배당 ÷ PER 가 1 미만이면 나쁘고 1.5면 괜찮고 2 이상이면 매우 좋다", 13장)
     성장률 50%↑ 지속 어려움 (−1), 부채비율 <50% (+1) >150% (−1)
     경기순환주는 이익 정점에서 PER 이 가장 낮다 → 저PER 함정 경고 */
  function lynch(F, x) {
    const R = [], t = x.tech || {}, g = F.g;
    let cat;
    if (F.lastLoss) cat = F.lossYears < (F.years || 1) && F.years > 0 ? "회생주(턴어라운드) 후보" : "적자 기업";
    else if (F.lossYears > 0 && !F.lastLoss) cat = "회생주(턴어라운드)";
    else if (F.cyclical) cat = "경기순환주";
    else if (F.pbr != null && F.pbr < 0.8 && (F.roe ?? 0) < 8) cat = "자산주";
    else if (g == null) cat = "유형 판단 불가";
    else if (g >= 20) cat = "고성장주";
    else if (g >= 10) cat = "대형우량주(스탈워트)";
    else cat = "저성장주";
    pt(R, 0, `종목 유형: ${cat}${g != null ? ` (이익 성장률 약 ${f1(g)}%${F.gHist != null && F.gFwd != null ? `, 과거 ${f1(F.gHist)}% · 다음 해 추정 ${f1(F.gFwd)}%` : ""})` : ""}`);
    let pegy = null;
    if (cat === "경기순환주") {
      // 린치: 경기순환주는 PEG 로 보지 않는다. 이익이 정점일 때 PER 이 가장 낮아 보인다 (One Up on Wall Street 7장)
      pt(R, 0, "경기순환주는 PEG 로 평가하지 않음: 업황이 어디쯤인지가 핵심");
      const lowPer = (F.per && F.per < 8) || (F.estPer && F.estPer < 8);
      if (lowPer || F.boom) pt(R, -1, `${F.boom ? `다음 해 추정 이익 ${F.gFwd >= 0 ? "+" : ""}${Math.round(F.gFwd)}%` : ""}${F.boom && lowPer ? ", " : ""}${lowPer ? `${F.estPer && F.estPer < 8 ? "추정 " : ""}PER ${f1(F.estPer && F.estPer < 8 ? F.estPer : F.per)}배` : ""}: 이익 정점 근처일 수 있음(저PER 함정), 업황 꺾임 신호를 먼저 정할 것`);
      else if (F.per && F.per > 30 && (F.opm ?? 99) < 5) pt(R, 1, `업황 바닥(영업이익률 ${f1(F.opm)}%)의 높은 PER ${f1(F.per)}배: 린치는 경기순환주를 이익이 나쁠 때 산다`);
    } else if (F.per && g != null && g + F.div > 0) {
      pegy = F.per / (g + F.div);
      const s = pegy <= 0.5 ? 3 : pegy <= 0.67 ? 2 : pegy <= 1 ? 1 : pegy <= 1.5 ? -1 : -2;
      pt(R, s, `배당 조정 PEG ${pegy.toFixed(2)} (PER ${f1(F.per)} ÷ 성장 ${f1(g)}% + 배당 ${f1(F.div)}%): ${pegy <= 0.5 ? "성장 대비 매우 쌈" : pegy <= 1 ? "성장 대비 적정 이하" : pegy <= 1.5 ? "성장 대비 약간 비쌈" : "성장 대비 비쌈"}`);
    } else if (F.per && g != null) pt(R, -1, `이익이 줄고 있어 PEG 의미 없음 (성장 ${f1(g)}%)`);
    if (g != null && g > 50 && cat !== "경기순환주") pt(R, -1, `성장률 ${f1(g)}%는 오래 지속되기 어렵다 (린치: 25% 넘는 고성장은 의심)`);
    if (F.debt != null) {
      if (F.debt < 50) pt(R, 1, `부채비율 ${Math.round(F.debt)}%: 불황을 버틸 재무`);
      else if (F.debt > 150) pt(R, -1, `부채비율 ${Math.round(F.debt)}%: 어려울 때 빚이 발목`);
    }
    if (cat === "고성장주" && F.per && F.per > 40) pt(R, -1, `고성장주라도 PER ${f1(F.per)}배는 높은 기대가 이미 반영`);
    if (cat === "저성장주") pt(R, F.div >= 3 ? 1 : -1, F.div >= 3 ? `저성장주지만 배당 ${f1(F.div)}%: 배당 보고 보유` : `저성장주에 배당도 ${f1(F.div)}%: 들고 있을 이유가 약함`);
    if (cat === "대형우량주(스탈워트)" && x.pnl != null && x.pnl >= 30) pt(R, 0, `스탈워트로 ${Math.round(x.pnl)}% 수익: 린치는 30~50% 오르면 일부 차익 후 다른 스탈워트로 교체`);
    if (cat === "고성장주" && x.pnl != null && x.pnl >= 20 && pegy != null && pegy <= 1.2) pt(R, 1, `수익 중인 고성장주, 성장 이야기 유효: "꽃을 뽑고 잡초에 물 주지 말라"`);
    if (x.pnl != null && x.pnl <= -20 && (pegy ?? 9) <= 1 && !F.lastLoss) pt(R, 1, `주가는 ${Math.round(x.pnl)}% 빠졌지만 이익 성장 유지: 이야기가 그대로면 하락은 기회`);
    if (t.ret20 != null && t.ret20 >= 40) pt(R, -1, `20일 ${f1(t.ret20)}% 급등: 남이 말하는 '핫한 종목'은 경계`);
    const sum = R.reduce((s, v) => s + v.s, 0);
    const label = verdictOf(Math.round(50 + sum * 7), [[72, "이야기와 숫자가 맞음: 매수·보유"], [58, "괜찮음: 이야기 점검하며 보유"], [42, "애매함: 2분 설명을 못 하면 사지 말 것"], [0, "숫자가 이야기를 받쳐주지 못함: 피함"]]);
    return finish("lynch", "피터 린치", sum, R, { label, cat, pegy, quote: "자신이 무엇을 갖고 있는지, 왜 갖고 있는지 알아라.",
      drill: "이 회사를 2분 안에 설명해 보세요: 왜 샀는지, 앞으로 무엇이 이익을 늘릴지, 무엇이 틀리면 팔지." });
  }

  /* ---------------- 멍거 ----------------
     점수: 훌륭한 기업(ROE≥15·해마다 ≥10·부채<100) (+2), 적정 가격 PER ≤25 (+1) / >40 (−2)
     역발상 거부권(Invert): '이렇게 하면 망한다'에 해당하면 합의와 무관하게 '회피·보류'
       적자(이익 없음) · 부채비율 >200% · 평범한 수익력(ROE<10)에 PER>50 · 5년 중 적자 2해 이상
     행동 편향 점검: The Psychology of Human Misjudgment (1995) 의 경향들을 사용자 보유 상황에 적용 */
  function munger(F, x) {
    const R = [], vetoes = [];
    const great = F.roe != null && F.roe >= 15 && (F.roeMin == null || F.roeMin >= 10) && (F.debt == null || F.debt < 100);
    if (great) pt(R, 2, "훌륭한 기업의 조건(높고 꾸준한 ROE, 적은 부채)을 갖춤");
    else if (F.roe != null && F.roe < 8) pt(R, -1, `ROE ${f1(F.roe)}%: 평범한 사업을 오래 들고 있으면 결과도 평범`);
    if (F.per) {
      if (F.per <= 25) pt(R, 1, `PER ${f1(F.per)}배: 지불할 만한 가격`);
      else if (F.per > 40) pt(R, -2, `PER ${f1(F.per)}배: 완벽을 가정한 가격`);
    }
    if (F.lastLoss) vetoes.push("이익이 없는 회사: 가치를 계산할 수 없으면 사지 않는다");
    if (F.debt != null && F.debt > 200) vetoes.push(`부채비율 ${Math.round(F.debt)}%: 똑똑한 사람을 망하게 하는 건 레버리지`);
    if (F.per && F.per > 50 && (F.roe ?? 0) < 10) vetoes.push(`ROE ${f1(F.roe ?? 0)}%의 평범한 회사에 PER ${f1(F.per)}배`);
    if (F.lossYears >= 2) vetoes.push(`최근 ${F.years}년 중 적자 ${F.lossYears}해: 이익이 믿을 만하지 않다`);
    for (const v of vetoes) pt(R, -2, "역발상 점검(거부): " + v);
    const sum = R.reduce((s, v) => s + v.s, 0);
    let label = verdictOf(Math.round(50 + sum * 7), [[70, "훌륭한 기업: 좋은 가격이면 오래 앉아 있어라"], [55, "괜찮은 기업: 가격이 관건"], [42, "할 말 없음(too hard 바구니)"], [0, "어리석음을 피하라: 들어가지 않는다"]]);
    if (vetoes.length) label = "회피·보류: 역발상 점검에서 거부";
    const res = finish("munger", "찰리 멍거", sum, R, { label, vetoes, quote: "내가 어디서 죽을지 알려 주면, 그곳엔 절대 가지 않겠다." });
    if (vetoes.length) { res.stance = Math.min(res.stance, -1); res.score = Math.min(res.score, 30); }
    return res;
  }

  /* ---------------- 행동 편향 (자가 자문) ----------------
     사용자의 실제 보유 상황에서 멍거가 경고한 판단 오류가 생기기 쉬운 조건을 찾는다 */
  function biases(F, x, consensus) {
    const B = [], t = x.tech || {};
    const add = (name, txt, fix) => B.push({ name, txt, fix });
    if (x.pnl != null && x.pnl <= -15 && consensus < 0)
      add("매몰비용·앵커링", `손실 ${Math.round(x.pnl)}%인데 대가들도 부정적입니다. '평균가까지만'이라는 생각이 판단을 붙잡을 수 있습니다.`, "평균가를 가리고 '지금 이 값이면 새로 사겠는가?'로 다시 묻기");
    if (x.pnl != null && x.pnl >= 15 && consensus > 0.3 && (t.ma20 == null || x.px >= t.ma20))
      add("처분효과", `수익 ${Math.round(x.pnl)}%이고 대가들도 긍정적입니다. 이익을 서둘러 확정하고 싶은 충동이 커지는 구간입니다.`, "전량 매도 대신 일부만 익절하고, 나머지는 추적 손절로 보유");
    if ((t.ret20 != null && t.ret20 >= 25) || (t.rsi != null && t.rsi >= 75 && (t.volX ?? 0) >= 2))
      add("사회적 증거(FOMO)", `최근 급등(20일 ${t.ret20 != null ? f1(t.ret20) : "-"}%)과 거래 급증: 남들이 사니까 사고 싶은 때입니다.`, "추가 매수는 눌림(20일선 근처)까지 미루기");
    if (t.ret5 != null && t.ret5 <= -10 && consensus >= 0)
      add("박탈 과잉반응(공포)", `5일 동안 ${f1(t.ret5)}% 빠졌지만 기업 숫자는 그대로입니다.`, "가격이 아니라 이익이 바뀌었는지 먼저 확인");
    if (x.weight != null && x.weight >= 0.3)
      add("과신·집중", `이 종목이 계좌의 ${Math.round(x.weight * 100)}%입니다.`, "틀렸을 때 계좌가 견딜 수 있는 비중인지 점검(일반적 분산 기준 20~25%)");
    if (x.avg && x.target && Math.abs(x.target / x.avg - 1) <= 0.03)
      add("앵커링(본전 목표)", `목표가가 평균가와 거의 같습니다(±3%). 목표가 기업 가치가 아닌 '내 본전'에 묶여 있습니다.`, "목표가를 적정가치·저항선 기준으로 다시 정하기");
    if (x.avg && !x.stop)
      add("규칙 없는 보유", "손절가가 설정되어 있지 않습니다. 규칙이 없으면 희망이 판단을 대신합니다.", "상세 패널 '손절 판단'의 권장 손절선을 설정");
    if (x.lastDecision && /매수|추가/.test(x.lastDecision.decision) && consensus < -0.3)
      add("일관성 고수(확증편향)", `지난 ${x.lastDecision.date} '${x.lastDecision.decision}' 결정 뒤 대가 의견이 부정으로 바뀌었습니다.`, "그때의 이유가 지금도 맞는지 일지에 다시 적어 보기");
    return B;
  }

  /* ---------------- 원탁회의 합성 ----------------
     합의 = 세 대가 stance(−2~+2) 평균, 불일치 = (최고 − 최저)/4
     확신도 = 자료 충분도 × (1 − 0.5 × 불일치)
     시간 지평 분리 처방: 대가(장기 가치) 판단과 기술적 손절 판단(stopScore: +는 손절 쪽)이 엇갈리면
       '장기 코어'와 '단기 트레이딩' 물량을 나눠 각자의 규칙으로 관리하도록 비율을 제시한다 */
  function council(x) {
    x = { ...x };
    if (x.pnl == null && x.avg > 0 && x.px > 0) x.pnl = (x.px / x.avg - 1) * 100;
    const F = fundamentals(x);
    const M = [buffett(F, x), lynch(F, x), munger(F, x)];
    const st = M.map(m => m.stance);
    const consensus = mean(st), disagree = (Math.max(...st) - Math.min(...st)) / 4;
    const conf = clamp(F.coverage * (1 - 0.5 * disagree), 0, 1);
    const veto = M[2].vetoes.length > 0;
    let final;
    if (veto) final = { t: "회피·보류", c: "down", d: "멍거의 역발상 점검에서 거부 사유가 나왔습니다. 다른 대가의 점수와 무관하게 신규 매수는 피하고, 보유 중이면 손절 규칙을 우선합니다." };
    else if (consensus >= 1) final = { t: "장기 보유 적합", c: "up", d: "세 대가가 대체로 좋은 회사, 받아들일 만한 가격으로 봅니다." };
    else if (consensus >= 0.3) final = { t: "조건부 보유 · 분할 매수 검토", c: "up", d: "긍정이 우세하지만 약점이 있습니다. 약점이 해소되는지 보며 나눠서 접근합니다." };
    else if (consensus > -0.3) final = { t: "관망", c: "flat", d: "판단을 내리기엔 근거가 엇갈리거나 부족합니다. 'too hard' 바구니에 두는 것도 선택입니다." };
    else final = { t: "비중 축소 검토", c: "down", d: "세 대가 모두 지금 이 가격의 이 회사에 확신이 낮습니다." };
    const B = biases(F, x, consensus);
    // 시간 지평 분리
    let horizon = null;
    const sc = x.stopScore;
    if (x.avg && sc != null) {
      const longPos = consensus >= 0.3 && !veto, techCut = sc >= 3, techOk = sc <= 0;
      if (longPos && techCut) {
        const core = clamp(Math.round(conf * (consensus / 2) * 10) * 10 + 20, 20, 70);
        horizon = { kind: "split", core, trade: 100 - core, t: `장기 코어 ${core}% · 트레이딩 ${100 - core}%로 나눠 관리`,
          d: `대가들은 장기적으로 긍정(합의 ${consensus.toFixed(2)})이지만 차트는 손절 쪽(점수 +${sc})입니다. 코어 ${core}%는 기업 숫자가 꺾일 때만 팔고, 나머지 ${100 - core}%는 권장 손절선을 지킵니다.` };
      } else if (!longPos && techOk) horizon = { kind: "trade-only", t: "단기 반등은 트레이딩으로만", d: "차트는 버틸 만하지만 대가들은 장기 보유 근거가 약하다고 봅니다. 반등 시 저항 근처에서 비중을 줄이는 계획을 세웁니다." };
      else if (!longPos && techCut) horizon = { kind: "exit", t: "정리 우선", d: "장기 근거와 단기 차트가 모두 부정적입니다. 손절 규칙을 미루지 않습니다." };
      else if (longPos && techOk) horizon = { kind: "hold", t: "보유 · 추적 손절", d: "장기 근거와 차트가 모두 우호적입니다. 손절선을 올려 가며 보유합니다." };
    }
    // 반대 의견(악마의 변호인): 결론과 반대 방향의 가장 강한 근거
    const all = M.flatMap(m => m.R.map(r => ({ ...r, who: m.name })));
    const devil = consensus >= 0 ? all.filter(r => r.s < 0).sort((a, b) => a.s - b.s)[0] : all.filter(r => r.s > 0).sort((a, b) => b.s - a.s)[0];
    return { version: VERSION, F, masters: M, consensus, disagree, conf, veto, final, biases: B, horizon, devil: devil || null };
  }

  /* 음성 원고: 대가마다 목소리 높이를 달리해 순서대로 읽는다 */
  function speech(name, C) {
    const seg = [];
    const top = m => m.R.filter(r => r.s !== 0).sort((a, b) => Math.abs(b.s) - Math.abs(a.s)).slice(0, 2).map(r => r.t.replace(/^역발상 점검\(거부\): /, "").split(":")[0].replace(/\s*\(.*?\)/g, "")).join(". ");
    seg.push({ who: "사회", pitch: 1.0, text: `${name} 투자 대가 원탁회의입니다.` });
    const P = { buffett: 0.8, lynch: 1.25, munger: 0.65 };
    for (const m of C.masters) seg.push({ who: m.name, pitch: P[m.id], text: `${m.name}입니다. ${m.label}. ${top(m) || "판단할 자료가 부족합니다"}.` });
    let t = `결론은 ${C.final.t}입니다. 합의도 ${Math.round((1 - C.disagree) * 100)}퍼센트, 확신도 ${Math.round(C.conf * 100)}퍼센트.`;
    if (C.horizon) t += ` 처방은 ${C.horizon.t}.`;
    if (C.biases.length) t += ` 주의할 내 판단 습관은 ${C.biases.slice(0, 2).map(b => b.name).join(", ")}입니다.`;
    seg.push({ who: "사회", pitch: 1.0, text: t + " 참고 정보이며 투자 권유가 아닙니다." });
    return seg;
  }

  /* 의사결정 일지 채점: 기록 당시 합의 방향과 그 뒤 수익률 부호가 맞았는지 (20거래일≈28일 이상 지난 기록만) */
  function grade(entries, priceOf, now = Date.now()) {
    const out = { n: 0, hit: { council: 0, buffett: 0, lynch: 0, munger: 0 }, rows: [] };
    for (const e of entries) {
      const p = priceOf(e.code); if (!p || !e.px) continue;
      const ret = (p / e.px - 1) * 100, days = (now - e.t) / 864e5;
      const row = { ...e, ret, days, mature: days >= 28 };
      out.rows.push(row);
      if (!row.mature) continue;
      out.n++;
      const ok = s => (s > 0.15 && ret > 0) || (s < -0.15 && ret < 0) || (Math.abs(s) <= 0.15 && Math.abs(ret) < 5);
      if (ok(e.consensus)) out.hit.council++;
      for (const k of ["buffett", "lynch", "munger"]) if (e.st && ok(e.st[k])) out.hit[k]++;
    }
    return out;
  }

  return { VERSION, DEFAULTS, fundamentals, buffett, lynch, munger, biases, council, speech, grade };
});
