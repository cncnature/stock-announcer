/* 미국 → 한국 연동 예측 엔진 (브라우저용, uslink.py 와 같은 계산)
 * -----------------------------------------------------------------
 * GitHub Pages(휴대폰)처럼 server.py 가 없을 때 쓴다. 시세 원자료는 Cloudflare Worker 의
 * /api/yahoo (미국·선물·환율), /api/kbars (국내 일봉) 로 받고, 계산은 이 파일이 브라우저에서 한다.
 * (Worker 무료 플랜은 요청당 CPU 10ms 제한이라 수 초 걸리는 계산을 Worker 에서 돌릴 수 없음)
 * 예측 기록(자기 교정·성적표)은 이 브라우저의 localStorage 에 저장된다.
 * 통계적 참고치이며 투자 권유가 아니다.
 */
(function (root) {
"use strict";

const THEMES = {
  semi: "반도체·AI칩", hbm: "HBM·메모리", power: "AI전력·원전", ev: "2차전지·EV",
  bigtech: "빅테크·플랫폼", bio: "바이오·비만약", defense: "방산·우주", ship: "조선·LNG",
  energy: "정유·에너지", fin: "금융", auto: "자동차", robot: "로봇", crypto: "가상자산",
  apple: "애플 공급망", steel: "철강·소재",
};
const US_TICKERS = {
  NVDA: ["엔비디아", ["semi", "hbm"]], AMD: ["AMD", ["semi"]], MU: ["마이크론", ["hbm", "semi"]],
  AVGO: ["브로드컴", ["semi"]], TSM: ["TSMC", ["semi"]], ASML: ["ASML", ["semi"]],
  AMAT: ["어플라이드", ["semi"]], LRCX: ["램리서치", ["semi"]], SMH: ["반도체ETF", ["semi", "hbm"]],
  GEV: ["GE버노바", ["power"]], CEG: ["컨스텔레이션", ["power"]], VST: ["비스트라", ["power"]],
  ETN: ["이튼", ["power"]], SMR: ["뉴스케일", ["power"]], OKLO: ["오클로", ["power"]],
  TSLA: ["테슬라", ["ev", "robot", "auto"]], ALB: ["앨버말", ["ev"]], LIT: ["리튬·배터리ETF", ["ev"]],
  AAPL: ["애플", ["apple", "bigtech"]], MSFT: ["마이크로소프트", ["bigtech"]],
  GOOGL: ["알파벳", ["bigtech"]], META: ["메타", ["bigtech"]], AMZN: ["아마존", ["bigtech"]],
  LLY: ["일라이릴리", ["bio"]], NVO: ["노보노디스크", ["bio"]], XBI: ["바이오ETF", ["bio"]],
  LMT: ["록히드마틴", ["defense"]], NOC: ["노스롭", ["defense"]], RKLB: ["로켓랩", ["defense"]],
  ITA: ["방산ETF", ["defense"]], LNG: ["셰니어", ["ship", "energy"]], XOM: ["엑슨모빌", ["energy"]],
  JPM: ["JP모건", ["fin"]], GM: ["GM", ["auto"]], F: ["포드", ["auto"]],
  ISRG: ["인튜이티브", ["robot"]], COIN: ["코인베이스", ["crypto"]], MSTR: ["스트래티지", ["crypto"]],
  "BTC-USD": ["비트코인", ["crypto"]], NUE: ["뉴코어", ["steel"]], FCX: ["프리포트", ["steel"]],
};
const MARKET = { "^GSPC": "S&P500", "^IXIC": "나스닥", "^SOX": "필라델피아 반도체", "^VIX": "VIX", "KRW=X": "원/달러" };
const FUTURES = { "ES=F": "S&P500 선물", "NQ=F": "나스닥100 선물" };
const KR_UNIVERSE = [
  ["005930", "삼성전자", ["semi", "hbm", "apple"]], ["000660", "SK하이닉스", ["hbm", "semi"]],
  ["042700", "한미반도체", ["hbm", "semi"]], ["058470", "리노공업", ["semi"]], ["039030", "이오테크닉스", ["semi"]],
  ["034020", "두산에너빌리티", ["power"]], ["267260", "HD현대일렉트릭", ["power"]], ["010120", "LS ELECTRIC", ["power"]],
  ["298040", "효성중공업", ["power"]], ["052690", "한전기술", ["power"]],
  ["373220", "LG에너지솔루션", ["ev"]], ["006400", "삼성SDI", ["ev"]], ["247540", "에코프로비엠", ["ev"]],
  ["086520", "에코프로", ["ev"]], ["003670", "포스코퓨처엠", ["ev", "steel"]],
  ["005380", "현대차", ["auto"]], ["000270", "기아", ["auto"]], ["012330", "현대모비스", ["auto"]],
  ["035420", "NAVER", ["bigtech"]], ["035720", "카카오", ["bigtech"]],
  ["207940", "삼성바이오로직스", ["bio"]], ["068270", "셀트리온", ["bio"]], ["196170", "알테오젠", ["bio"]],
  ["012450", "한화에어로스페이스", ["defense"]], ["079550", "LIG넥스원", ["defense"]], ["064350", "현대로템", ["defense"]],
  ["047810", "한국항공우주", ["defense"]],
  ["329180", "HD현대중공업", ["ship"]], ["042660", "한화오션", ["ship", "defense"]], ["010140", "삼성중공업", ["ship"]],
  ["096770", "SK이노베이션", ["energy", "ev"]], ["010950", "S-Oil", ["energy"]],
  ["105560", "KB금융", ["fin"]], ["055550", "신한지주", ["fin"]],
  ["011070", "LG이노텍", ["apple"]], ["009150", "삼성전기", ["apple", "semi"]],
  ["277810", "레인보우로보틱스", ["robot"]], ["005490", "POSCO홀딩스", ["steel", "ev"]],
  ["039490", "키움증권", ["fin", "crypto"]],
];
const KR_NAME = {}, KR_THEME = {};
for (const [c, n, t] of KR_UNIVERSE) { KR_NAME[c] = n; KR_THEME[c] = t; }
const FEATURES = ["연동종목 합성", "미국 시장", "반도체지수", "VIX 변화", "원/달러", "자기 전일"];
const HALF_LIVES = [null, 250, 120];
const ENGINE_VERSION = 5;   // uslink.py 와 맞출 것. 바뀌면 브라우저의 예전 계산 캐시를 버린다
const TEST_DAYS = 60, MIN_ROWS = 160, MIN_OWN = 40, IPO_SKIP = 5;   // 160일 미만 = 신규 상장 모드(축소 모형 + 대리 종목 혼합)

// ---------------------------------------------------------------- 수학
function solve(A, b) {
  const n = b.length, M = A.map((r, i) => [...r, b[i]]);
  for (let c = 0; c < n; c++) {
    let p = c;
    for (let r = c + 1; r < n; r++) if (Math.abs(M[r][c]) > Math.abs(M[p][c])) p = r;
    if (Math.abs(M[p][c]) < 1e-12) return new Array(n).fill(0);
    [M[c], M[p]] = [M[p], M[c]];
    for (let r = c + 1; r < n; r++) {
      const f = M[r][c] / M[c][c];
      if (f) for (let k = c; k <= n; k++) M[r][k] -= f * M[c][k];
    }
  }
  const x = new Array(n).fill(0);
  for (let r = n - 1; r >= 0; r--) {
    let s = M[r][n];
    for (let k = r + 1; k < n; k++) s -= M[r][k] * x[k];
    x[r] = s / M[r][r];
  }
  return x;
}
const sigmoid = z => z < -35 ? 1e-15 : z > 35 ? 1 - 1e-15 : 1 / (1 + Math.exp(-z));
function standardize(X) {
  const m = X[0].length, n = X.length, mu = [], sd = [];
  for (let j = 0; j < m; j++) {
    let s = 0; for (const r of X) s += r[j]; mu.push(s / n);
    let v = 0; for (const r of X) v += (r[j] - mu[j]) ** 2;
    sd.push(Math.sqrt(v / Math.max(1, n - 1)) || 1);
  }
  return [mu, sd];
}
const zrow = (r, mu, sd) => [1, ...r.map((v, j) => (v - mu[j]) / sd[j])];
function fitLogit(X, y, lam = 2, iters = 8, wts = null) {
  const [mu, sd] = standardize(X), Z = X.map(r => zrow(r, mu, sd)), k = Z[0].length;
  let b = new Array(k).fill(0);
  wts = wts || new Array(Z.length).fill(1);
  for (let it = 0; it < iters; it++) {
    const H = Array.from({ length: k }, () => new Array(k).fill(0)), g = new Array(k).fill(0);
    for (let n = 0; n < Z.length; n++) {
      const z = Z[n]; let s = 0;
      for (let i = 0; i < k; i++) s += b[i] * z[i];
      const p = sigmoid(s), w = wts[n] * p * (1 - p), e = wts[n] * (y[n] - p);
      for (let i = 0; i < k; i++) {
        g[i] += z[i] * e;
        const wz = w * z[i], Hi = H[i];
        for (let j = i; j < k; j++) Hi[j] += wz * z[j];
      }
    }
    for (let i = 0; i < k; i++) {
      for (let j = 0; j < i; j++) H[i][j] = H[j][i];
      if (i) { H[i][i] += lam; g[i] -= lam * b[i]; }
    }
    const step = solve(H, g);
    b = b.map((v, i) => v + step[i]);
    if (Math.max(...step.map(Math.abs)) < 1e-6) break;
  }
  return [b, mu, sd];
}
function fitRidge(X, y, lam = 5) {
  const [mu, sd] = standardize(X), Z = X.map(r => zrow(r, mu, sd)), k = Z[0].length;
  const A = Array.from({ length: k }, () => new Array(k).fill(0)), c = new Array(k).fill(0);
  Z.forEach((z, n) => { for (let i = 0; i < k; i++) { c[i] += z[i] * y[n]; for (let j = 0; j < k; j++) A[i][j] += z[i] * z[j]; } });
  for (let i = 1; i < k; i++) A[i][i] += lam;
  return [solve(A, c), mu, sd];
}
function predict(model, r) { const [b, mu, sd] = model, z = zrow(r, mu, sd); let s = 0; for (let i = 0; i < b.length; i++) s += b[i] * z[i]; return s; }
function corrBeta(xs, ys) {
  const n = xs.length; if (n < 20) return [0, 0, 0];
  let mx = 0, my = 0; for (let i = 0; i < n; i++) { mx += xs[i]; my += ys[i]; } mx /= n; my /= n;
  let sxx = 0, syy = 0, sxy = 0;
  for (let i = 0; i < n; i++) { const a = xs[i] - mx, b = ys[i] - my; sxx += a * a; syy += b * b; sxy += a * b; }
  if (sxx <= 0 || syy <= 0) return [0, 0, 0];
  const r = sxy / Math.sqrt(sxx * syy);
  return [r, sxy / sxx, r * Math.sqrt((n - 2) / Math.max(1e-9, 1 - r * r))];
}
function decay(n, hl) {
  if (!hl) return new Array(n).fill(1);
  const k = Math.log(2) / hl, w = []; let s = 0;
  for (let i = 0; i < n; i++) { const v = Math.exp(-k * (n - 1 - i)); w.push(v); s += v; }
  const m = n / s; return w.map(v => v * m);
}
const logit = p => { p = Math.min(1 - 1e-6, Math.max(1e-6, p)); return Math.log(p / (1 - p)); };
function fitPlatt(samples, lam = 8, iters = 12) {
  let a = 0, b = 1;
  for (let it = 0; it < iters; it++) {
    let g0 = 0, g1 = 0, h00 = 0, h01 = 0, h11 = 0;
    for (const [p, y, w] of samples) {
      const x = logit(p), q = sigmoid(a + b * x), e = w * (y - q), v = w * q * (1 - q);
      g0 += e; g1 += e * x; h00 += v; h01 += v * x; h11 += v * x * x;
    }
    g0 -= lam * a; g1 -= lam * (b - 1); h00 += lam; h11 += lam;
    const det = h00 * h11 - h01 * h01; if (Math.abs(det) < 1e-12) break;
    const da = (h11 * g0 - h01 * g1) / det, db = (h00 * g1 - h01 * g0) / det;
    a += da; b += db;
    if (Math.abs(da) + Math.abs(db) < 1e-7) break;
  }
  return [a, Math.max(0.2, Math.min(2.5, b))];
}
function fitOffset(samples, a, b, lam = 12) {
  let c = 0;
  for (let it = 0; it < 8; it++) {
    let g = 0, h = 0;
    for (const [p, y, w] of samples) { const q = sigmoid(a + b * logit(p) + c); g += w * (y - q); h += w * q * (1 - q); }
    c += (g - lam * c) / (h + lam);
  }
  return Math.max(-1, Math.min(1, c));
}
function brier(S, fn = p => p) { let t = 0, s = 0; for (const [p, y, w] of S) { s += w * (fn(p) - y) ** 2; t += w; } return t ? s / t : null; }
function reliability(S, fn = p => p, bins = [0, .35, .45, .5, .55, .65, 1.01]) {
  const out = [];
  for (let i = 0; i < bins.length - 1; i++) {
    const lo = bins[i], hi = bins[i + 1];
    const sel = S.map(([p, y, w]) => [fn(p), y, w]).filter(([q]) => lo <= q && q < hi);
    const tw = sel.reduce((a, x) => a + x[2], 0);
    if (tw) out.push({ lo: lo * 100, hi: Math.min(hi, 1) * 100, n: sel.length,
      pred: sel.reduce((a, x) => a + x[0] * x[2], 0) / tw * 100, real: sel.reduce((a, x) => a + x[1] * x[2], 0) / tw * 100 });
  }
  return out;
}

// ---------------------------------------------------------------- 외부 신호 (AI Trade Desk · 퀀텀의 신)
// 두 저장소의 커밋 기록으로 '그 시각에 공개돼 있던' 신호를 되살리고, 예측일 09:00 KST 전 스냅숏만 쓴다 (uslink.py 와 같은 계산)
const EXT_SOURCES = [["atd", "ai-trade-desk", "docs/data/latest.json"], ["qg", "quantum-god", "docs/data/latest.json"], ["hy", "quantum-god", "docs/data/hyean.json"]];
const EXT_KEYS = { atd_h5: "AI Trade Desk · 외국인 보유율 상위 그룹", atd_pick: "AI Trade Desk · 검증 통과 후보",
  qg_veto: "퀀텀의 신 · 악재 공시 거부 목록", qg_hyean: "퀀텀의 신 · 혜안 카드 점수" };
const EXT_MIN_EVENTS = 20, EXT_MAX_CODES = 80, EXT_MIN_GAIN = 0.3;
function extExtract(kind, d) {
  const sig = {}, put = (c, n, k, v) => { c = String(c); sig[c] = sig[c] || { _name: n }; sig[c][k] = v; };
  try {
    if (kind === "atd") { for (const p of ((d.h5 || {}).picks || [])) put(p.code, p.name, "atd_h5", 1); for (const p of (d.picks || [])) put(p.code, p.name, "atd_pick", 1); }
    else if (kind === "qg") { for (const c of Object.keys(d.veto || {})) put(c, undefined, "qg_veto", 1); }
    else if (kind === "hy") { for (const c of (d.cards || [])) put(c.code, c.name, "qg_hyean", (+c.score || 0) / 10); }
  } catch (e) {}
  for (const v of Object.values(sig)) if (v._name === undefined) delete v._name;
  return sig;
}
function extForDay(archive, d) {
  const lim = d + "0900", lo = ymdUTC(Date.UTC(+d.slice(0, 4), +d.slice(4, 6) - 1, +d.slice(6, 8)) - 5 * 86400e3) + "0900";
  const out = {}, seen = new Set();
  for (const snap of archive) {
    if (seen.has(snap.src) || !(lo <= snap.t && snap.t < lim)) continue;
    seen.add(snap.src);
    for (const [c, kv] of Object.entries(snap.sig)) out[c] = Object.assign(out[c] || {}, kv);
  }
  return out;
}
function extCodes(archive, limit = EXT_MAX_CODES) {
  const seen = [];
  for (const snap of archive) for (const [c, kv] of Object.entries(snap.sig)) {
    if (kv._name && !KR_NAME[c]) KR_NAME[c] = kv._name;
    if (!seen.includes(c) && /^\d{6}$/.test(c)) seen.push(c);
  }
  return seen.slice(0, limit);
}
class ExtSignals {
  constructor() { this.errors = []; }
  ls(k, v) { try { if (v === undefined) return JSON.parse(localStorage.getItem(k)); localStorage.setItem(k, JSON.stringify(v)); } catch (e) { return null; } }
  async archive() {
    const snaps = [];
    for (const [kind, repo, path] of EXT_SOURCES) {
      let commits = null;
      const ck = `uslink.extc:${kind}`, c0 = this.ls(ck);
      if (c0 && Date.now() - c0.t < 30 * 60e3) commits = c0.v;
      else {
        try {
          const r = await fetch(`https://api.github.com/repos/cncnature/${repo}/commits?path=${encodeURIComponent(path)}&per_page=100`);
          if (!r.ok) throw new Error("HTTP " + r.status);
          commits = (await r.json()).slice(0, 60).map(c => [c.sha, c.commit.committer.date]);
          this.ls(ck, { t: Date.now(), v: commits });
        } catch (e) { this.errors.push(`${repo} 커밋 목록: ${e.message}`); commits = c0 ? c0.v : []; }
      }
      const jobs = commits.map(async ([sha, date]) => {
        const tk = ymdUTC(Date.parse(date) + 9 * 3600e3) + new Date(Date.parse(date) + 9 * 3600e3).toISOString().slice(11, 16).replace(":", "");
        const key = `uslink.ext:${kind}:${sha.slice(0, 12)}`;
        let sig = this.ls(key);
        if (!sig) {
          try { const r = await fetch(`https://raw.githubusercontent.com/cncnature/${repo}/${sha}/${path}`); if (!r.ok) throw new Error("HTTP " + r.status); sig = extExtract(kind, await r.json()); this.ls(key, sig); }
          catch (e) { this.errors.push(`${repo}@${sha.slice(0, 7)}: ${e.message}`); return; }
        }
        snaps.push({ src: kind, t: tk, sig });
      });
      await Promise.all(jobs);
    }
    snaps.sort((a, b) => a.t < b.t ? 1 : a.t > b.t ? -1 : 0);
    return snaps;
  }
}
function extLayer(stocks, live, archive, target, lam = 5) {
  const keys = Object.keys(EXT_KEYS), daySig = {}, rows = [];
  for (const st of stocks) { const o = st._oos || {}; (o.dates || []).forEach((d, i) => rows.push([d, st.code, o.up[i][0], o.up[i][1]])); }
  for (const [c, lst] of Object.entries(live)) for (const [d, pu, yu] of lst) rows.push([d, c, pu, yu]);
  const S = rows.map(([d, c, p, y]) => { if (!(d in daySig)) daySig[d] = extForDay(archive, d); const x = daySig[d][c] || {}; return [d, p, y, keys.map(k => x[k] || 0)]; });
  const covered = Object.keys(daySig).filter(d => Object.keys(daySig[d]).length).sort();
  const report = { days: covered.length, from: covered[0] || null, to: covered[covered.length - 1] || null, snapshots: archive.length, signals: [] };
  const fit = (samples, idx) => {
    let b = idx.map(() => 0);
    for (let it = 0; it < 10; it++) {
      const g = idx.map(() => 0), H = idx.map(() => idx.map(() => 0));
      for (const [, p, y, x] of samples) {
        let z = logit(p); idx.forEach((k, j) => z += b[j] * x[k]);
        const q = sigmoid(z);
        idx.forEach((ki, i) => { g[i] += (y - q) * x[ki]; idx.forEach((kj, j) => H[i][j] += q * (1 - q) * x[ki] * x[kj]); });
      }
      idx.forEach((_, i) => { g[i] -= lam * b[i]; H[i][i] += lam; });
      const step = solve(H, g); b = b.map((v, i) => v + step[i]);
      if (Math.max(0, ...step.map(Math.abs)) < 1e-7) break;
    }
    return b;
  };
  const brierWith = (samples, idx, b) => samples.reduce((a, [, p, y, x]) => { let z = logit(p); idx.forEach((k, j) => z += b[j] * x[k]); return a + (sigmoid(z) - y) ** 2; }, 0);
  const dates = [...new Set(S.map(r => r[0]))].sort(), folds = [new Set(dates.filter((_, i) => i % 2 === 0)), new Set(dates.filter((_, i) => i % 2 === 1))];
  const enabled = [];
  keys.forEach((key, k) => {
    const on = S.filter(r => r[3][k]), n = on.length;
    const info = { key, name: EXT_KEYS[key], n, days: new Set(on.map(r => r[0])).size };
    if (n) {
      info.real = on.reduce((a, r) => a + r[2], 0) / n * 100; info.model = on.reduce((a, r) => a + r[1], 0) / n * 100;
      const tr = {}; for (const [d, p, y] of on) { const t = tr[d] = tr[d] || [0, 0, 0]; t[0]++; t[1] += y; t[2] += p; }
      info.trend = Object.keys(tr).sort().map(d => ({ date: d, n: tr[d][0], real: tr[d][1] / tr[d][0] * 100, model: tr[d][2] / tr[d][0] * 100 })).slice(-30);
    }
    if (n < EXT_MIN_EVENTS) { info.status = "기록 중"; info.beta = 0; report.signals.push(info); return; }
    let before = 0, after = 0;
    for (const f of [0, 1]) {
      const trn = S.filter(r => folds[f].has(r[0])), te = S.filter(r => folds[1 - f].has(r[0]));
      const b = fit(trn, [k]); before += brierWith(te, [k], [0]); after += brierWith(te, [k], b);
    }
    info.cvGain = before ? (1 - after / before) * 100 : 0;
    if (info.cvGain >= EXT_MIN_GAIN) { enabled.push(k); info.status = "사용 중"; } else { info.status = "효과 없음 · 꺼짐"; info.beta = 0; }
    report.signals.push(info);
  });
  const betas = {}; if (enabled.length) fit(S, enabled).forEach((v, i) => betas[enabled[i]] = v);
  for (const info of report.signals) { const k = keys.indexOf(info.key); if (k in betas) info.beta = betas[k]; }
  const today = extForDay(archive, target);
  report.todayCount = Object.keys(today).length;
  for (const st of stocks) {
    const x = today[st.code] || {};
    st.ext = Object.fromEntries(Object.entries(x).filter(([k]) => k in EXT_KEYS));
    let adj = 0; for (const [k, v] of Object.entries(st.ext)) adj += (betas[keys.indexOf(k)] || 0) * v;
    st.extAdj = 0;
    if (adj) { const b0 = st.pUp; st.pUp = sigmoid(logit(st.pUp / 100) + adj) * 100; st.extAdj = st.pUp - b0; }
  }
  return report;
}

// ---------------------------------------------------------------- 시계열
function bisectLeft(a, x) { let lo = 0, hi = a.length; while (lo < hi) { const m = (lo + hi) >> 1; if (a[m] < x) lo = m + 1; else hi = m; } return lo; }
class Series {
  constructor(rows, meta) {
    const m = new Map();
    for (const [d, o, c] of rows) if (c) m.set(d, [o, c]);
    this.dates = [...m.keys()].sort();
    this.o = {}; this.c = {};
    for (const d of this.dates) { this.o[d] = m.get(d)[0]; this.c[d] = m.get(d)[1]; }
    this.meta = meta || {};
  }
  ret(d) {
    const i = bisectLeft(this.dates, d);
    if (i <= 0 || i >= this.dates.length || this.dates[i] !== d) return null;
    const p = this.c[this.dates[i - 1]]; return p ? this.c[d] / p - 1 : null;
  }
  lastBefore(d) { const i = bisectLeft(this.dates, d); return i > 0 ? this.dates[i - 1] : null; }
}
const ymdUTC = t => { const x = new Date(t); return `${x.getUTCFullYear()}${String(x.getUTCMonth() + 1).padStart(2, "0")}${String(x.getUTCDate()).padStart(2, "0")}`; };
function yahooSeries(d) {
  const r = ((d && d.chart && d.chart.result) || [])[0]; if (!r) throw new Error("no data");
  const meta = r.meta || {}, off = +(meta.gmtoffset || 0), ts = r.timestamp || [];
  const q = ((r.indicators || {}).quote || [{}])[0], adj = (((r.indicators || {}).adjclose || [{}])[0] || {}).adjclose;
  const rows = [];
  ts.forEach((t, i) => {
    const c = (q.close || [])[i], o = (q.open || [])[i];
    if (c == null) return;
    const f = adj && adj[i] && c ? adj[i] / c : 1;
    rows.push([ymdUTC((t + off) * 1000), (o || c) * f, c * f]);
  });
  return new Series(rows, meta);
}

// ---------------------------------------------------------------- 데이터 (Worker)
/* 미국 시세 두 경로 중 더 최근 시각(meta.regularMarketTime)의 응답을 쓴다. 같으면 첫 번째. (uslink.py pick_fresher 와 같은 규칙) */
function yahooTime(d) { try { const r = d.chart.result[0]; return +((r.meta || {}).regularMarketTime || (r.timestamp || [0]).slice(-1)[0] || 0); } catch (e) { return 0; } }
function pickFresher(a, b) {   // a = 기본 경로, b = 보조 경로 → [데이터, 0|1]
  if (!b || !yahooTime(b)) return [a, 0];
  if (!a || !yahooTime(a)) return [b, 1];
  return yahooTime(b) > yahooTime(a) ? [b, 1] : [a, 0];
}
class WorkerSource {
  // alt: 보조 경로(예: 같은 PC 에서 켜 둔 server.py). 첫 실패 뒤에는 쓰지 않는다
  constructor(base, alt) { this.base = base.replace(/\/+$/, ""); this.alt = (alt || "").replace(/\/+$/, ""); this.errors = []; this.used = {}; this.names = ["Worker", "PC 서버"]; }
  async get(path, base = this.base, ms = 20000) {
    const ac = typeof AbortController !== "undefined" ? new AbortController() : null, t = ac && setTimeout(() => ac.abort(), ms);
    try {
      const r = await fetch(base + path, { cache: "no-store", ...(ac ? { signal: ac.signal } : {}) });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return await r.json();
    } finally { if (t) clearTimeout(t); }
  }
  async yahoo(path) {
    const pa = this.get(path).catch(e => { this.errors.push(`Worker ${path}: ${e.message}`); return null; });
    const pb = this.alt ? this.get(path, this.alt, 4000).catch(() => { this.alt = ""; return null; }) : Promise.resolve(null);
    const [a, b] = await Promise.all([pa, pb]);
    if (!a && !b) throw new Error("no data");
    const [d, k] = pickFresher(a && a.chart ? a : null, b && b.chart ? b : null);
    const nm = this.names[k]; this.used[nm] = (this.used[nm] || 0) + 1;
    return d;
  }
  async us(sym) { return yahooSeries(await this.yahoo(`/api/yahoo?sym=${encodeURIComponent(sym)}`)); }
  async kr(code) {
    try {
      const d = await this.get(`/api/kbars?code=${code}`);
      if (d.bars && d.bars.length > 50) return new Series(d.bars.map(b => [b.d, b.o, b.c]));
    } catch (e) { this.errors.push(`naver ${code}: ${e.message}`); }
    for (const suf of [".KS", ".KQ"]) { try { const s = await this.us(code + suf); if (s.dates.length > 50) return s; } catch (e) {} }
    throw new Error(`${code}: no KR data`);
  }
  async fetchAll(usSyms, krCodes, onProgress) {
    const jobs = [...usSyms.map(s => ["u", s]), ...krCodes.map(c => ["k", c])];
    const U = {}, K = {}; let done = 0, i = 0;
    const worker = async () => {
      while (i < jobs.length) {
        const [kind, id] = jobs[i++];
        try { if (kind === "u") U[id] = await this.us(id); else K[id] = await this.kr(id); }
        catch (e) { this.errors.push(`${id}: ${e.message}`); }
        done++; onProgress && onProgress(done, jobs.length);
      }
    };
    await Promise.all(Array.from({ length: 6 }, worker));
    return [U, K];
  }
  async futuresDrift(sym, closeTs) {
    try {
      const d = await this.yahoo(`/api/yahoo?sym=${encodeURIComponent(sym)}&iv=15m`);
      const r = d.chart.result[0], ts = r.timestamp || [], cl = r.indicators.quote[0].close;
      let base = null;
      ts.forEach((t, i) => { if (cl[i] != null && t <= closeTs) base = cl[i]; });
      const last = r.meta.regularMarketPrice || [...cl].reverse().find(v => v);
      if (base && last) return last / base - 1;
    } catch (e) { this.errors.push(`${sym} 15m: ${e.message}`); }
    return null;
  }
}

// ---------------------------------------------------------------- 엔진
const kstNow = () => { const d = new Date(Date.now() + 9 * 3600e3); return { y: d.getUTCFullYear(), mo: d.getUTCMonth(), d: d.getUTCDate(), h: d.getUTCHours(), mi: d.getUTCMinutes(), wd: d.getUTCDay(), ymd: ymdUTC(d.getTime()), t: d }; };

class Engine {
  constructor(src, opts = {}) {
    this.src = src; this.demo = !!opts.demo; this.logKey = opts.logKey || "uslink.log";
    this.now = opts.now || kstNow; this.target = opts.target || null; this.ext = opts.ext || null;
  }
  loadLog() { try { return JSON.parse(localStorage.getItem(this.logKey)) || {}; } catch (e) { return {}; } }
  saveLog(log) { try { localStorage.setItem(this.logKey, JSON.stringify(log)); } catch (e) {} }

  targetDay(now) {
    if (this.target) return [this.target, false];
    const afterClose = now.h * 60 + now.mi >= 15 * 60 + 30, weekend = now.wd === 0 || now.wd === 6;
    let t = now.t.getTime();
    if (afterClose || weekend) { do { t += 86400e3; } while ([0, 6].includes(new Date(t).getUTCDay())); }
    return [ymdUTC(t), !afterClose && !weekend && now.h >= 9];
  }

  async run(codes, names, onProgress) {
    const t0 = Date.now(), now = this.now();
    for (const [c, n] of Object.entries(names || {})) if (n && !KR_NAME[c]) KR_NAME[c] = n;
    const [target, krOpen] = this.targetDay(now);
    this.src.errors = []; if (this.src.used) this.src.used = {};
    let archive = [];
    if (this.ext) { try { archive = await this.ext.archive(); } catch (e) { this.src.errors.push("외부 신호: " + e.message); } }
    const extOnly = extCodes(archive).filter(c => !codes.includes(c));
    codes = [...codes, ...extOnly];
    const [U, K] = await this.src.fetchAll([...Object.keys(US_TICKERS), ...Object.keys(MARKET)], codes, onProgress);
    const spx = U["^GSPC"];
    if (!spx || !Object.keys(K).length) return { ok: false, error: "미국 또는 한국 시세 기록을 받지 못했습니다.", errors: this.src.errors.slice(0, 20) };
    const sess = spx.lastBefore(target), meta = spx.meta || {};
    const reg = ((meta.currentTradingPeriod || {}).regular) || {}, nowTs = Date.now() / 1000;
    const usLive = !!(reg.start && reg.start <= nowTs && nowTs < (reg.end || 0));
    const provisional = usLive && sess === spx.dates[spx.dates.length - 1];
    const drift = {};
    if (sess && !provisional) {
      const off = +(meta.gmtoffset || -18000);
      const closeTs = Date.UTC(+sess.slice(0, 4), +sess.slice(4, 6) - 1, +sess.slice(6, 8), 16) / 1000 - off;
      for (const f of Object.keys(FUTURES)) { const v = await this.src.futuresDrift(f, closeTs); if (v != null) drift[f] = v; }
    }
    const fv = Object.values(drift), fut = fv.length ? fv.reduce((a, b) => a + b, 0) / fv.length : 0;

    const lastUs = {};
    for (const [s, ser] of Object.entries(U)) {
      const d = ser.lastBefore(target), r = d ? ser.ret(d) : null;
      if (r != null) lastUs[s] = { ret: r * 100, date: d, stale: d !== sess };
    }
    const themes = this.themes(lastUs);
    const stocks = [], young = [], skipped = {};
    for (const c of codes) {
      if (!K[c]) { skipped[c] = "국내 일봉을 받지 못함 (" + (this.src.errors.find(e => e.startsWith(c) || e.includes(" " + c + ":")) || "Worker/네이버 응답 실패") + ")"; continue; }
      try {
        const st = this.stock(c, K[c], U, target, sess, fut);
        if (st && (st.needProxy || st.young)) young.push(st); else if (st) stocks.push(st); else skipped[c] = "학습 가능한 거래일이 없음";
      } catch (e) { this.src.errors.push(`${c} model: ${e.message}`); skipped[c] = "계산 오류: " + e.message; }
    }
    const baseStocks = [...stocks];
    for (const st of young) {
      try { const b = this.proxyBlend(st, K, baseStocks, target); if (b) stocks.push(b); else skipped[st.code] = `기록이 ${st.n}거래일뿐이고 같이 움직인 대리 종목도 찾지 못함`; }
      catch (e) { this.src.errors.push(`${st.code} proxy: ${e.message}`); skipped[st.code] = "계산 오류: " + e.message; }
    }
    const log = this.demo ? {} : this.loadLog();
    const calib = this.calibrate(stocks, log, K, target);
    let ext = null;
    if (archive.length) {
      try { ext = extLayer(stocks, this.liveSamples(log, K, target), archive, target); ext.errors = (this.ext.errors || []).slice(0, 5); }
      catch (e) { this.src.errors.push("외부 신호 계층: " + e.message); }
    }
    for (const st of stocks) if (extOnly.includes(st.code)) st.extOnly = true;
    stocks.sort((a, b) => b.pUp - a.pUp);
    stocks.forEach((s, i) => { s.rank = i + 1; delete s._oos; });
    const track = this.track(log, target, provisional, now, stocks, K);
    const market = {};
    for (const [s, n] of Object.entries(MARKET)) if (lastUs[s]) market[s] = { ...lastUs[s], name: n };
    const fmt = now.t.toISOString().slice(0, 19).replace("T", " ");
    return {
      ok: true, demo: this.demo, engine: "browser", generatedAt: fmt + " KST", elapsed: +((Date.now() - t0) / 1000).toFixed(2),
      target, usSession: sess, usLive, provisional, usAsOf: meta.regularMarketTime ?? null, usSources: { ...(this.src.used || {}) }, krOpen,
      futures: Object.fromEntries(Object.entries(drift).map(([k, v]) => [k, { name: FUTURES[k], drift: v * 100 }])),
      market,
      usMovers: Object.keys(US_TICKERS).filter(s => lastUs[s]).map(s => ({ sym: s, name: US_TICKERS[s][0], themes: US_TICKERS[s][1], ...lastUs[s] })).sort((a, b) => b.ret - a.ret),
      themes, stocks, track, calib, ext, extKeys: EXT_KEYS, features: FEATURES, themeNames: THEMES, errors: this.src.errors.slice(0, 20), engineVersion: ENGINE_VERSION,
      skipped: Object.entries(skipped).map(([c, r]) => ({ code: c, name: KR_NAME[c] || c, reason: r })),
    };
  }

  themes(lastUs) {
    const out = [];
    for (const [k, label] of Object.entries(THEMES)) {
      const mem = Object.keys(US_TICKERS).filter(s => US_TICKERS[s][1].includes(k) && lastUs[s]);
      if (!mem.length) continue;
      out.push({ key: k, name: label, ret: mem.reduce((a, s) => a + lastUs[s].ret, 0) / mem.length,
        members: mem.map(s => ({ sym: s, name: US_TICKERS[s][0], ret: lastUs[s].ret })).sort((a, b) => b.ret - a.ret),
        kr: KR_UNIVERSE.filter(x => x[2].includes(k)).map(x => x[0]) });
    }
    return out.sort((a, b) => b.ret - a.ret);
  }

  stock(code, K, U, target, sess, fut) {
    let rows = [];
    const kd = K.dates.filter(d => d < target);
    let prevS = null;
    for (let i = 2; i < kd.length; i++) {
      const d = kd[i], p1 = kd[i - 1], p2 = kd[i - 2], s = U["^GSPC"].lastBefore(d);
      if (!s || s === prevS) { prevS = s; continue; }
      prevS = s;
      const row = { d, s, gap: K.o[d] / K.c[p1] - 1, cl: K.c[d] / K.c[p1] - 1, intra: K.o[d] ? K.c[d] / K.o[d] - 1 : 0, own: K.c[p1] / K.c[p2] - 1, us: {} };
      for (const [sym, ser] of Object.entries(U)) { const r = s in ser.c ? ser.ret(s) : null; if (r != null) row.us[sym] = r; }
      if ("^GSPC" in row.us) rows.push(row);
    }
    if (K.dates.length < 500 && rows.length > IPO_SKIP) rows = rows.slice(IPO_SKIP);   // 신규 상장 직후 며칠 제외
    rows = rows.slice(-480);
    const nRows = rows.length;
    if (nRows < MIN_OWN) return { code, needProxy: true, n: nRows };
    const young = nRows < MIN_ROWS;
    const testDays = nRows >= 200 ? TEST_DAYS : Math.max(15, Math.floor(nRows / 4));
    const maxDrv = young ? 1 : 3;
    const train = rows.slice(0, -testDays), test = rows.slice(-testDays);
    const kth = KR_THEME[code] || [];
    const fz = v => Math.atanh(Math.max(-.999, Math.min(.999, v)));

    const select = rs => {
      const cand = [], ys = rs.map(r => r.cl), half = rs.length >> 1;
      for (const sym of Object.keys(US_TICKERS)) {
        if (rs.filter(r => sym in r.us).length < rs.length * .8) continue;
        const xs = rs.map(r => r.us[sym] ?? 0);
        const [r, beta, t] = corrBeta(xs, ys);
        const [r1] = corrBeta(xs.slice(0, half), ys.slice(0, half)), [r2] = corrBeta(xs.slice(half), ys.slice(half));
        const prior = US_TICKERS[sym][1].some(x => kth.includes(x));
        const stable = (r1 > 0) === (r2 > 0) && Math.abs(r1) > .05 && Math.abs(r2) > .05;
        const [rr] = corrBeta(xs.slice(-60), ys.slice(-60));
        const decoupled = r > .1 && Math.abs(t) > 2 && rr < r * .5 && (fz(r) - fz(rr)) * Math.sqrt(57) > 2.0;
        const score = Math.abs(r) + (prior ? .04 : 0) + (stable ? .02 : -.05) - (decoupled ? .15 : 0);
        cand.push({ sym, name: US_TICKERS[sym][0], corr: r, beta, t, prior, stable, score, r1, r2, recent: rr, decoupled });
      }
      cand.sort((a, b) => b.score - a.score);
      let top = cand.filter(c => c.corr > 0 && Math.abs(c.t) > 2 && !c.decoupled).slice(0, maxDrv);
      if (!top.length) top = cand.slice(0, 1);
      return [top, cand];
    };
    const feats = (r, drivers, mktAdd = 0) => {
      const u = r.us;
      const comp = drivers.reduce((a, dv) => a + dv.beta * (u[dv.sym] ?? 0), 0) / Math.max(1, drivers.length);
      const mkt = ((u["^GSPC"] ?? 0) + (u["^IXIC"] ?? u["^GSPC"] ?? 0)) / 2 + mktAdd;
      const vix = (u["^VIX"] != null && u["^VIX"] !== -1) ? Math.log(1 + u["^VIX"]) : 0;
      return [comp, mkt, u["^SOX"] ?? 0, vix, u["KRW=X"] ?? 0, r.own];
    };

    const [drvTr] = select(train);
    const Xtr = train.map(r => feats(r, drvTr)), yuTr = train.map(r => r.cl > 0 ? 1 : 0), ygTr = train.map(r => r.gap > 0 ? 1 : 0);
    const base = yuTr.reduce((a, b) => a + b, 0) / train.length;
    const Xte = test.map(r => feats(r, drvTr)), yuTe = test.map(r => r.cl > 0 ? 1 : 0), ygTe = test.map(r => r.gap > 0 ? 1 : 0);
    let best = null;
    for (const hl of HALF_LIVES) {
      const m = fitLogit(Xtr, yuTr, 2, 8, decay(train.length, hl));
      const pu = Xte.map(x => sigmoid(predict(m, x)));
      const bs = pu.reduce((a, p, i) => a + (p - yuTe[i]) ** 2, 0);
      if (!best || bs < best[0] - 1e-9) best = [bs, hl, m, pu];
    }
    const [brierUp, halfLife, , pu] = best;
    const mGap = fitLogit(Xtr, ygTr, 2, 8, decay(train.length, halfLife));
    const pg = Xte.map(x => sigmoid(predict(mGap, x)));
    const brierRef = yuTe.reduce((a, y) => a + (base - y) ** 2, 0);
    const nt = test.length, testUp = yuTe.reduce((a, b) => a + b, 0) / nt;
    const hi = pu.map((p, i) => [p, yuTe[i]]).filter(([p]) => Math.abs(p - .5) >= .1);
    const oos = {
      n: nt, acc: pu.filter((p, i) => (p > .5) === (yuTe[i] === 1)).length / nt * 100,
      gapAcc: pg.filter((p, i) => (p > .5) === (ygTe[i] === 1)).length / nt * 100,
      naive: Math.max(testUp, 1 - testUp) * 100, brier: brierUp / nt,
      skill: brierRef ? (1 - brierUp / brierRef) * 100 : 0,
      hiN: hi.length, hiAcc: hi.length ? hi.filter(([p, y]) => (p > .5) === (y === 1)).length / hi.length * 100 : null, halfLife,
    };
    const oosSamples = { up: pu.map((p, i) => [p, yuTe[i], 1]), gap: pg.map((p, i) => [p, ygTe[i], 1]), dates: test.map(r => r.d) };

    const [drivers, cand] = select(rows);
    const X = rows.map(r => feats(r, drivers)), W8 = decay(rows.length, halfLife);
    const Mup = fitLogit(X, rows.map(r => r.cl > 0 ? 1 : 0), 2, 8, W8);
    const Mgap = fitLogit(X, rows.map(r => r.gap > 0 ? 1 : 0), 2, 8, W8);
    const Lcl = fitRidge(X, rows.map(r => r.cl * 100)), Lgap = fitRidge(X, rows.map(r => r.gap * 100));

    const nowUs = {};
    for (const [sym, ser] of Object.entries(U)) { const v = sess in ser.c ? ser.ret(sess) : null; if (v != null) nowUs[sym] = v; }
    const kprev = K.dates.filter(d => d < target), L = kprev.length;
    const own = L > 1 ? K.c[kprev[L - 1]] / K.c[kprev[L - 2]] - 1 : 0;
    const xr = { us: nowUs, own }, x = feats(xr, drivers, fut), x0 = feats(xr, drivers);
    const pUp = sigmoid(predict(Mup, x)), pGap = sigmoid(predict(Mgap, x));
    const [b, mu, sd] = Mup;
    const contrib = x.map((v, j) => ({ f: FEATURES[j], raw: v * 100, z: b[j + 1] * (v - mu[j]) / sd[j] }));

    const top = drivers[0], cond = [];
    for (const [lo, hi2] of [[-99, -3], [-3, -1], [-1, 1], [1, 3], [3, 99]]) {
      const sel = rows.filter(r => { const v = (r.us[top.sym] ?? 0) * 100; return lo <= v && v < hi2; });
      if (sel.length) cond.push({ lo, hi: hi2, n: sel.length,
        pUp: sel.filter(r => r.cl > 0).length / sel.length * 100, pGap: sel.filter(r => r.gap > 0).length / sel.length * 100,
        avg: sel.reduce((a, r) => a + r.cl, 0) / sel.length * 100 });
    }
    const gu = rows.filter(r => r.gap > .005).map(r => r.intra);
    const intraday = { n: gu.length, avg: gu.length ? gu.reduce((a, v) => a + v, 0) / gu.length * 100 : null,
      fadePct: gu.length ? gu.filter(v => v < 0).length / gu.length * 100 : null };
    const today = (target in K.c && L) ? { ret: (K.c[target] / K.c[kprev[L - 1]] - 1) * 100, gap: (K.o[target] / K.c[kprev[L - 1]] - 1) * 100 } : null;
    const grade = young ? "N" : oos.skill >= 4 && oos.acc >= 56 ? "A" : oos.skill >= 1 ? "B" : "C";
    return {
      code, name: KR_NAME[code] || code, themes: kth, pUp: pUp * 100, pGap: pGap * 100, pUpNoFut: sigmoid(predict(Mup, x0)) * 100,
      expRet: predict(Lcl, x), expGap: predict(Lgap, x),
      drivers: drivers.map(d => ({ ...d, ret: (nowUs[d.sym] ?? 0) * 100 })),
      themeChecks: cand.filter(c => c.prior).slice(0, 6), contrib, oos, grade, cond,
      condNow: nowUs[top.sym] != null ? nowUs[top.sym] * 100 : null, intraday, today, n: rows.length,
      lastClose: L ? K.c[kprev[L - 1]] : null,
      decoupled: cand.filter(c => c.decoupled).slice(0, 4).map(c => ({ sym: c.sym, name: c.name, corr: c.corr, recent: c.recent })),
      _oos: oosSamples, young: young ? { n: nRows } : null,
    };
  }

  // 신규 상장 종목: 한국 장에서 가장 같이 움직인 기존 종목(대리 종목)의 확률을 빌려 섞는다
  proxyBlend(st, K, baseStocks, target) {
    const ser = K[st.code], n = st.n;
    const mine = ser.dates.filter(d => d < target).slice(1);
    let best = null;
    for (const b of baseStocks) {
      const bs = K[b.code]; if (!bs || b.code === st.code) continue;
      const xs = [], ys = [];
      for (const d of mine.slice(-120)) { const rb = bs.ret(d), ra = ser.ret(d); if (rb != null && ra != null) { xs.push(ra); ys.push(rb); } }
      const [r] = corrBeta(xs, ys);
      if (xs.length >= 20 && (!best || r > best[0])) best = [r, b, xs.length];
    }
    if (!best) return null;
    const [r, b, m] = best, w = st.needProxy ? 0 : n / (n + MIN_ROWS);
    const info = { n, w: w * 100, proxy: { code: b.code, name: b.name, corr: r, days: m } };
    if (st.needProxy) {
      const kprev = ser.dates.filter(d => d < target), L = kprev.length;
      const today = (target in ser.c && L) ? { ret: (ser.c[target] / ser.c[kprev[L - 1]] - 1) * 100, gap: (ser.o[target] / ser.c[kprev[L - 1]] - 1) * 100 } : null;
      st = { code: st.code, name: KR_NAME[st.code] || st.code, themes: KR_THEME[st.code] || [],
        pUp: b.pUp, pGap: b.pGap, pUpNoFut: b.pUpNoFut, expRet: b.expRet, expGap: b.expGap,
        drivers: b.drivers, themeChecks: [], contrib: b.contrib,
        oos: { n: 0, acc: null, gapAcc: null, naive: null, brier: null, skill: 0, hiN: 0, hiAcc: null, halfLife: null },
        grade: "N", cond: [], condNow: null, intraday: { n: 0, avg: null, fadePct: null },
        today, n, lastClose: L ? ser.c[kprev[L - 1]] : null, decoupled: [], _oos: { up: [], gap: [], dates: [] } };
    } else {
      for (const k of ["pUp", "pGap", "pUpNoFut", "expRet", "expGap"]) st[k] = w * st[k] + (1 - w) * b[k];
    }
    st.young = info;
    return st;
  }

  outcome(ser, d) {
    if (!ser || !(d in ser.c)) return null;
    const pd = ser.lastBefore(d); if (!pd) return null;
    return [ser.c[d] > ser.c[pd] ? 1 : 0, ser.o[d] > ser.c[pd] ? 1 : 0];
  }

  liveSamples(log, K, target) {
    const out = {};
    for (const [d, ent] of Object.entries(log)) {
      if (d >= target) continue;
      for (const [c, v] of Object.entries(ent.p || {})) {
        if (v.length < 4) continue;
        const o = this.outcome(K[c], d); if (!o) continue;
        (out[c] = out[c] || []).push([d, v[2] / 100, o[0], v[3] / 100, o[1]]);
      }
    }
    return out;
  }

  calibrate(stocks, log, K, target) {
    const LIVE_W = 3, S = { up: [], gap: [] }, per = {}, daysUp = {};
    const add = (k, v) => { (per[k] = per[k] || []).push(v); };
    for (const st of stocks) {
      const o = st._oos;
      for (const key of ["up", "gap"]) { S[key].push(...o[key]); o[key].forEach(v => add(st.code + key, v)); }
      o.dates.forEach((d, i) => (daysUp[d] = daysUp[d] || []).push(o.up[i]));
    }
    let nLive = 0; const liveN = {};
    for (const [d, ent] of Object.entries(log)) {
      if (d >= target) continue;
      for (const [c, v] of Object.entries(ent.p || {})) {
        if (v.length < 4) continue;
        const o = this.outcome(K[c], d); if (!o) continue;
        const u = [v[2] / 100, o[0], LIVE_W], g = [v[3] / 100, o[1], LIVE_W];
        S.up.push(u); S.gap.push(g); add(c + "up", u); add(c + "gap", g);
        (daysUp[d] = daysUp[d] || []).push(u); nLive++; liveN[c] = (liveN[c] || 0) + 1;
      }
    }
    if (S.up.length < 200) {
      stocks.forEach(st => { st.pUpRaw = st.pUp; st.pGapRaw = st.pGap; });
      return { on: false, reason: "보정 자료 부족", nOos: S.up.length, nLive };
    }
    const dates = Object.keys(daysUp).sort(), folds = [new Set(dates.filter((_, i) => i % 2 === 0)), new Set(dates.filter((_, i) => i % 2 === 1))];
    let before = 0, after = 0, tw = 0;
    for (const k of [0, 1]) {
      const fit = dates.filter(d => folds[k].has(d)).flatMap(d => daysUp[d]);
      const ev = dates.filter(d => folds[1 - k].has(d)).flatMap(d => daysUp[d]);
      const [a, b] = fitPlatt(fit);
      for (const [p, y, w] of ev) { before += w * (p - y) ** 2; after += w * (sigmoid(a + b * logit(p)) - y) ** 2; tw += w; }
    }
    const cv = { before: before / tw, after: after / tw, gain: before ? (1 - after / before) * 100 : 0 };
    const res = { on: true, nOos: S.up.length - nLive, nLive, liveW: LIVE_W, cv };
    for (const key of ["up", "gap"]) {
      const [a, b] = fitPlatt(S[key]), f = p => sigmoid(a + b * logit(p));
      res[key] = { a, b, brierRaw: brier(S[key]), brierCal: brier(S[key], f), relRaw: reliability(S[key]), relCal: reliability(S[key], f) };
    }
    const useCurve = cv.after <= cv.before; res.curveUsed = useCurve;
    const moved = [];
    for (const st of stocks) {
      st.pUpRaw = st.pUp; st.pGapRaw = st.pGap;
      for (const [key, fld] of [["up", "pUp"], ["gap", "pGap"]]) {
        const [a, b] = useCurve ? [res[key].a, res[key].b] : [0, 1];
        const c = fitOffset(per[st.code + key] || [], a, b);
        st[fld] = sigmoid(a + b * logit(st[fld] / 100) + c) * 100;
        if (key === "up") { st.calibOffset = c; st.liveN = liveN[st.code] || 0; }
      }
      if (Math.abs(st.pUp - st.pUpRaw) >= 3) moved.push({ code: st.code, name: st.name, raw: st.pUpRaw, cal: st.pUp, offset: st.calibOffset });
    }
    moved.sort((a, b) => Math.abs(b.cal - b.raw) - Math.abs(a.cal - a.raw));
    res.moved = moved.slice(0, 8);
    const hl = {}; for (const st of stocks) { const k = String(st.oos.halfLife || "균등"); hl[k] = (hl[k] || 0) + 1; }
    res.halfLives = hl; res.decoupled = stocks.filter(s => s.decoupled.length).length;
    return res;
  }

  track(log, target, provisional, now, stocks, K) {
    const exAnte = !provisional && (now.ymd < target || now.h < 9);
    if (!this.demo && exAnte && stocks.length) {
      log[target] = { at: `${now.ymd.slice(4, 6)}-${now.ymd.slice(6)} ${String(now.h).padStart(2, "0")}:${String(now.mi).padStart(2, "0")}`,
        p: Object.fromEntries(stocks.map(s => [s.code, [+s.pUp.toFixed(1), +s.pGap.toFixed(1), +s.pUpRaw.toFixed(1), +s.pGapRaw.toFixed(1)]])) };
      const keys = Object.keys(log).sort(); while (keys.length > 250) delete log[keys.shift()];   // 약 1년치만 보관
      this.saveLog(log);
    }
    const days = []; let n = 0, h = 0, hg = 0, t3n = 0, t3h = 0, hraw = 0;
    for (const d of Object.keys(log).sort()) {
      if (d > target) continue;
      let dn = 0, dh = 0;
      Object.entries(log[d].p).sort((a, b) => b[1][0] - a[1][0]).forEach(([c, v], i) => {
        const o = this.outcome(K[c], d); if (!o) return;
        dn++; dh += (v[0] > 50) === (o[0] === 1); hg += (v[1] > 50) === (o[1] === 1);
        hraw += ((v.length > 2 ? v[2] : v[0]) > 50) === (o[0] === 1);
        if (i < 3) { t3n++; t3h += o[0]; }
      });
      if (dn) { n += dn; h += dh; days.push({ date: d, n: dn, acc: dh / dn * 100 }); }
    }
    return { days: days.slice(-20), n, acc: n ? h / n * 100 : null, accRaw: n ? hraw / n * 100 : null,
      gapAcc: n ? hg / n * 100 : null, top3Up: t3n ? t3h / t3n * 100 : null, logged: Object.keys(log).length, storage: "browser" };
  }

  // 쌍 상세 (산점도 + 60일 이동 상관)
  async pair(code, sym) {
    const [U, K] = await this.src.fetchAll(["^GSPC", sym], [code]);
    if (!U[sym] || !K[code]) return { ok: false, error: "데이터 없음" };
    const spx = U["^GSPC"], us = U[sym], kr = K[code];
    let pts = [];
    for (let i = 1; i < kr.dates.length; i++) {
      const d = kr.dates[i], s = spx.lastBefore(d), r = s ? us.ret(s) : null; if (r == null) continue;
      const pc = kr.c[kr.dates[i - 1]];
      pts.push([+(r * 100).toFixed(3), +((kr.c[d] / pc - 1) * 100).toFixed(3), +((kr.o[d] / pc - 1) * 100).toFixed(3), d]);
    }
    pts = pts.slice(-480);
    const roll = [];
    for (let i = 60; i <= pts.length; i += 5) { const w = pts.slice(i - 60, i); roll.push([w[w.length - 1][3], +corrBeta(w.map(p => p[0]), w.map(p => p[1]))[0].toFixed(3)]); }
    const [r, beta, t] = corrBeta(pts.map(p => p[0]), pts.map(p => p[1])), [rg, bg] = corrBeta(pts.map(p => p[0]), pts.map(p => p[2]));
    return { ok: true, code, name: KR_NAME[code] || code, sym, usName: (US_TICKERS[sym] || [sym])[0], points: pts.slice(-250), rolling: roll,
      corr: r, beta, t, gapCorr: rg, gapBeta: bg, n: pts.length };
  }
}

const api = { ENGINE_VERSION, Engine, ExtSignals, extExtract, WorkerSource, Series, yahooSeries, KR_UNIVERSE, US_TICKERS, MARKET, FUTURES, THEMES, FEATURES };
if (typeof module !== "undefined" && module.exports) module.exports = api; else root.USLink = api;
})(typeof self !== "undefined" ? self : this);
