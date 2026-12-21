/**
 * 주가 아나운서 - 시세 중계 서버 (Cloudflare Worker, 무료 플랜)
 * ------------------------------------------------------------------
 * GitHub Pages 같은 정적 사이트는 브라우저 보안(CORS) 때문에 네이버 시세를 직접 못 받습니다.
 * 이 Worker가 네이버 시세를 대신 받아 server.py 와 똑같은 형식(JSON)으로 돌려줍니다.
 *
 * 남용 방지
 *  - 허용 경로만: /api/quotes, /api/search, /api/detail, /api/fund, /api/ping, /api/yahoo, /api/kbars  (그 외 404)
 *  - /api/yahoo 는 미국→한국 연동 화면용. 정해진 미국 종목·지수·선물 목록과 한국 6자리코드.KS/.KQ 만 허용
 *  - 네이버의 정해진 주소(시세·검색·일봉·종목지표)만 호출 (임의 URL 중계 불가 = 오픈 프록시 아님)
 *  - 종목코드 형식 검사, 한 번에 최대 40종목
 *  - 응답 2초 캐시 (같은 요청이 몰려도 네이버 호출은 1번)
 *  - ALLOWED_ORIGINS 에 있는 사이트에서만 브라우저 호출 허용
 *
 * 배포: Cloudflare 대시보드 → Workers → Create → 이 파일 전체를 붙여넣고 Deploy
 */

// 내 사이트 주소만 허용 (다른 사이트가 내 Worker를 쓰지 못하게)
const ALLOWED_ORIGINS = [
  "https://cncnature.github.io",
  "http://localhost:8765",
  "http://127.0.0.1:8765",
];

const UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36";
const NEW_STOCK = code => `https://polling.finance.naver.com/api/realtime/domestic/stock/${code}`;
const NEW_INDEX = code => `https://polling.finance.naver.com/api/realtime/domestic/index/${code}`;
const SEARCH = q => `https://ac.stock.naver.com/ac?q=${encodeURIComponent(q)}&target=stock`;
const FCHART = code => `https://fchart.stock.naver.com/sise.nhn?symbol=${code}&timeframe=day&count=260&requestType=0`;
const INTEGRATION = code => `https://m.stock.naver.com/api/stock/${code}/integration`;
const FINANCE = code => `https://m.stock.naver.com/api/stock/${code}/finance/annual`;
const FRGN = (code, page) => `https://finance.naver.com/item/frgn.naver?code=${code}&page=${page}`;
const CACHE_SEC = 2;
// 미국→한국 연동(uslink)용 Yahoo 차트 (비공식). 허용 심볼만 중계
const YAHOO = (host, sym, range, iv) => `https://${host}/v8/finance/chart/${encodeURIComponent(sym)}?range=${range}&interval=${iv}&includePrePost=false`;
const US_ALLOWED = new Set(("NVDA AMD MU AVGO TSM ASML AMAT LRCX SMH GEV CEG VST ETN SMR OKLO TSLA ALB LIT AAPL MSFT GOOGL META AMZN " +
  "LLY NVO XBI LMT NOC RKLB ITA LNG XOM JPM GM F ISRG COIN MSTR BTC-USD NUE FCX ^GSPC ^IXIC ^SOX ^VIX KRW=X ES=F NQ=F").split(" "));
const KBARS = code => `https://fchart.stock.naver.com/sise.nhn?symbol=${code}&timeframe=day&count=520&requestType=0`;

export default {
  async fetch(request, env, ctx) {
    const origin = request.headers.get("Origin") || "";
    const allowOrigin = ALLOWED_ORIGINS.includes(origin) ? origin : ALLOWED_ORIGINS[0];
    const cors = {
      "Access-Control-Allow-Origin": allowOrigin,
      "Access-Control-Allow-Methods": "GET, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
      "Vary": "Origin",
    };
    if (request.method === "OPTIONS") return new Response(null, { headers: cors });
    if (request.method !== "GET") return json({ ok: false, error: "method" }, 405, cors);
    // 브라우저 호출인데 허용되지 않은 사이트면 거절 (주소창 직접 열기/테스트는 허용)
    if (origin && !ALLOWED_ORIGINS.includes(origin)) return json({ ok: false, error: "origin not allowed" }, 403, cors);

    const url = new URL(request.url);
    try {
      if (url.pathname === "/api/ping") return json({ ok: true, server: "stock-announcer-worker", version: 6, uslink: true, advisor: true, fund: 6, usHot: usHot() }, 200, cors);

      // 미국·선물·환율 일봉/15분봉 (Yahoo) — 원본 JSON 그대로
      if (url.pathname === "/api/yahoo") {
        const sym = (url.searchParams.get("sym") || "").trim();
        const iv = url.searchParams.get("iv") === "15m" ? "15m" : "1d";
        const range = iv === "15m" ? "5d" : "2y";
        if (!US_ALLOWED.has(sym) && !/^\d{6}\.(KS|KQ)$/.test(sym)) return json({ ok: false, error: "symbol not allowed" }, 400, cors);
        let last;
        for (const host of ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]) {
          try {
            const t = await getText(YAHOO(host, sym, range, iv), ctx, iv === "15m" ? 120 : usHot() ? 60 : 600, { "Referer": "https://finance.yahoo.com/" });
            return new Response(t, { status: 200, headers: { ...cors, "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });
          } catch (e) { last = e; }
        }
        return json({ ok: false, error: String(last && last.message || last) }, 502, cors);
      }

      // 한국 일봉 2년 (네이버 fchart) — server.py 의 parse_bars 와 같은 형식
      if (url.pathname === "/api/kbars") {
        const code = (url.searchParams.get("code") || "").trim();
        if (!/^\d{6}$/.test(code)) return json({ ok: false, error: "bad code" }, 400, cors);
        const bars = parseBars(await getText(KBARS(code), ctx, 600));
        return json({ ok: bars.length > 0, code, bars }, 200, cors);
      }

      if (url.pathname === "/api/quotes") {
        const codes = (url.searchParams.get("codes") || "").split(",").map(s => s.trim())
          .filter(c => /^[0-9A-Za-z]{6}$/.test(c)).slice(0, 40);
        const results = await Promise.all(codes.map(c => getJson(NEW_STOCK(c), ctx).then(d => {
          const x = (d.datas || [])[0]; return x ? normNew(x) : null;
        }).catch(e => ({ __err: `${c}: ${e.message}` }))));
        const quotes = results.filter(r => r && !r.__err);
        const errors = results.filter(r => r && r.__err).map(r => r.__err);
        const indices = url.searchParams.get("indices") === "1" ? await fetchIndices(ctx) : null;
        return json({ ok: quotes.length > 0 || codes.length === 0, source: "naver", time: Date.now(), quotes, indices, errors }, 200, cors);
      }

      // 투자 대가 픽 스크리닝: 지표 + 연간 재무만.
      // 종목당 네이버 호출 2회 + 캐시 조회·저장 4회 → 무료 플랜 하위요청 한도(50)를 넘지 않게 한 번에 6종목까지.
      // (예전 20종목은 한도를 넘어 일부 종목이 빈 재무로 와서 PC 결과와 달랐음)
      if (url.pathname === "/api/fund") {
        const codes = (url.searchParams.get("codes") || "").split(",").map(s => s.trim()).filter(c => /^[0-9A-Za-z]{6}$/.test(c)).slice(0, 6);
        const items = {};
        await Promise.all(codes.map(async code => {
          const it = items[code] = { code, info: {}, fin: null, errors: [] };
          await Promise.all([
            getText(INTEGRATION(code), ctx, 600).then(t => { it.info = parseIntegration(JSON.parse(t)).info; }).catch(e => it.errors.push("info: " + e.message)),
            getText(FINANCE(code), ctx, 3600).then(t => { it.fin = parseFinance(JSON.parse(t)); }).catch(e => it.errors.push("fin: " + e.message)),
          ]);
        }));
        return json({ ok: Object.values(items).some(r => Object.keys(r.info).length > 1 || r.fin), items }, 200, cors);
      }

      if (url.pathname === "/api/detail") {
        const code = (url.searchParams.get("code") || "").trim();
        if (!/^[0-9A-Za-z]{6}$/.test(code)) return json({ ok: false, error: "bad code" }, 400, cors);
        const out = { ok: true, code, bars: [], info: {}, flows: [], errors: [] };
        await Promise.all([
          getText(FCHART(code), ctx, 300).then(t => { out.bars = parseBars(t); }).catch(e => out.errors.push("chart: " + e.message)),
          getText(INTEGRATION(code), ctx, 60).then(t => { const r = parseIntegration(JSON.parse(t)); out.info = r.info; out.flows = r.flows; }).catch(e => out.errors.push("info: " + e.message)),
          getText(FINANCE(code), ctx, 3600).then(t => { out.fin = parseFinance(JSON.parse(t)); }).catch(e => out.errors.push("fin: " + e.message)),
        ]);
        // 외국인·기관 일별 순매매 (약 40거래일)
        try {
          const pages = await Promise.all([1, 2].map(p => getText(FRGN(code, p), ctx, 120).then(parseFrgn).catch(() => [])));
          const seen = new Set(), rows = [];
          for (const r of pages.flat()) if (!seen.has(r.date)) { seen.add(r.date); rows.push(r); }
          if (rows.length) { out.flows = rows; out.flowSource = "frgn"; }
        } catch (e) { out.errors.push("frgn: " + e.message); }
        out.ok = out.bars.length > 0 || Object.keys(out.info).length > 0;
        return json(out, 200, cors);
      }

      if (url.pathname === "/api/search") {
        const q = (url.searchParams.get("q") || "").trim().slice(0, 30);
        if (!q) return json({ ok: true, items: [] }, 200, cors);
        let items = [];
        try {
          const d = await getJson(SEARCH(q), ctx);
          items = (d.items || []).filter(it => it && typeof it === "object" && !Array.isArray(it))
            .filter(it => !it.nationCode || it.nationCode === "KOR")
            .map(it => ({ code: it.code, name: it.name, market: it.typeName || it.typeCode || "" }));
        } catch (e) { /* 검색 실패 시 아래 코드 직접 조회로 */ }
        if (!items.length && /^\d{6}$/.test(q)) {
          try { const d = await getJson(NEW_STOCK(q), ctx); const x = (d.datas || [])[0]; if (x) items.push({ code: q, name: x.stockName, market: "" }); } catch (e) {}
        }
        return json({ ok: true, items: items.slice(0, 10) }, 200, cors);
      }
    } catch (e) {
      return json({ ok: false, error: String(e.message || e) }, 502, cors);
    }
    return json({ ok: false, error: "not found" }, 404, cors);
  },
};

function json(obj, status, headers) {
  return new Response(JSON.stringify(obj), {
    status, headers: { ...headers, "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" },
  });
}

// 네이버 호출 + 캐시 (Cloudflare Cache API). ttl초 동안 같은 주소는 재사용
async function getJson(target, ctx) { return JSON.parse(await getText(target, ctx, CACHE_SEC)); }
async function getText(target, ctx, ttl, extra) {
  const cache = caches.default;
  const key = new Request(target);
  let res = await cache.match(key);
  if (!res) {
    const r = await fetch(target, { headers: { "User-Agent": UA, "Referer": "https://finance.naver.com/", "Accept": "application/json, text/plain, */*", ...(extra || {}) } });
    if (!r.ok) throw new Error(`${new URL(target).hostname} ${r.status}`);
    const buf = await r.arrayBuffer();
    const ctype = (r.headers.get("Content-Type") || "").toLowerCase();
    let text;
    try { text = new TextDecoder(ctype.includes("euc-kr") ? "euc-kr" : "utf-8").decode(buf); }
    catch (e) { text = new TextDecoder("utf-8").decode(buf); }   // euc-kr 미지원 시: 숫자·날짜(ASCII)는 그대로 읽힘
    res = new Response(text, { headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": `max-age=${ttl}` } });
    ctx.waitUntil(cache.put(key, res.clone()));
  }
  return await res.text();
}

// 외국인·기관 순매매 표 (HTML)  [추정: 페이지 구조 변동 가능]
function parseFrgn(html) {
  const rows = [];
  for (const tr of html.split("<tr")) {
    const m = tr.match(/(\d{4}\.\d{2}\.\d{2})/); if (!m) continue;
    const cells = [...tr.matchAll(/<td[^>]*>([\s\S]*?)<\/td>/g)].map(x => x[1].replace(/<[^>]+>|&nbsp;|\s+/g, "")).filter(Boolean);
    if (cells.length < 9) continue;
    const rate = num(cells[cells.length - 1]); if (rate === null || rate > 100) continue;
    rows.push({ date: m[1].replace(/\./g, ""), close: num(cells[1]), volume: num(cells[cells.length - 5]),
      inst: num(cells[cells.length - 4]), foreign: num(cells[cells.length - 3]), holdRate: rate });
  }
  return rows;
}
// 일봉 XML: <item data="날짜|시가|고가|저가|종가|거래량" />
function parseBars(xml) {
  const bars = [];
  for (const m of xml.matchAll(/data="([^"]+)"/g)) {
    const f = m[1].split("|");
    if (f.length >= 6 && /^\d+$/.test(f[0])) {
      const [o, h, l, c, v] = f.slice(1, 6).map(Number);
      if ([o, h, l, c, v].every(Number.isFinite)) bars.push({ d: f[0], o, h, l, c, v });
    }
  }
  return bars;
}
// 종목지표(PER/PBR/52주 등) + 투자자별 매매동향  [추정: 필드명은 바뀔 수 있음]
const INFO_KEYS = {
  per: [["per"], ["PER"]], pbr: [["pbr"], ["PBR"]], eps: [["eps"], ["EPS"]], bps: [["bps"], ["BPS"]],
  div: [["dividendYieldRatio", "dividendYield"], ["배당수익률"]], mcap: [["marketValue"], ["시총", "시가총액"]],
  foreignRate: [["foreignRate", "foreignerRate"], ["외인소진율", "외국인소진율"]],
  hi52: [["highPriceOf52Weeks"], ["52주 최고"]], lo52: [["lowPriceOf52Weeks"], ["52주 최저"]],
  estPer: [["cnsPer"], ["추정PER"]], estEps: [["cnsEps"], ["추정EPS"]],
};
// 연간 재무 (server.py parse_finance 와 같은 결과): {periods:[{key,title,est}], rows:{제목:[값...]}}
// 미국 정규장(동부 09:25~16:20 평일)이면 true → 미국 시세 캐시 60초 (uslink.py us_hot 과 같은 규칙)
function usHot(ms = Date.now()) {
  const t = new Date(ms), y = t.getUTCFullYear();
  const nthSunday = (m, n) => { const d = new Date(Date.UTC(y, m, 1)); return 1 + ((7 - d.getUTCDay()) % 7) + 7 * (n - 1); };
  const on = Date.UTC(y, 2, nthSunday(2, 2), 7), off = Date.UTC(y, 10, nthSunday(10, 1), 6);
  const et = new Date(ms + (ms >= on && ms < off ? -4 : -5) * 3600e3);
  const mins = et.getUTCHours() * 60 + et.getUTCMinutes(), wd = et.getUTCDay();
  return wd >= 1 && wd <= 5 && mins >= 9 * 60 + 25 && mins < 16 * 60 + 20;
}

function parseFinance(d) {
  const fi = d && typeof d.financeInfo === "object" && d.financeInfo ? d.financeInfo : d;
  if (!fi || typeof fi !== "object") return null;
  const titles = (fi.trTitleList || []).filter(t => t && typeof t === "object" && t.key);
  if (!titles.length) return null;
  const periods = titles.map(t => ({ key: String(t.key), title: String(t.title || t.key), est: String(t.isConsensus || "N").toUpperCase() === "Y" }));
  const rows = {};
  for (const r of fi.rowList || []) {
    if (!r || typeof r !== "object" || !r.title) continue;
    const cols = r.columns || {};
    rows[String(r.title).trim()] = periods.map(p => { const c = cols[p.key]; return c && typeof c === "object" && c.value != null ? num(String(c.value)) : null; });
  }
  return Object.keys(rows).length ? { periods, rows } : null;
}

function parseIntegration(d) {
  const info = {}, text = {}, flows = [];
  for (const it of d.totalInfos || []) {
    if (!it || typeof it !== "object") continue;
    const code = String(it.code || ""), key = String(it.key || "");
    for (const [k, [codes, keys]] of Object.entries(INFO_KEYS)) {
      if (!(k in info) && (codes.includes(code) || keys.includes(key))) {
        text[k] = it.value; info[k] = k === "mcap" ? null : num(String(it.value).replace(/[배원]/g, ""));
      }
    }
  }
  info.text = text;
  for (const it of (d.dealTrendInfos || []).slice(0, 10)) {
    if (it && typeof it === "object") flows.push({ date: it.bizdate, foreign: num(it.foreignerPureBuyQuant), inst: num(it.organPureBuyQuant), indiv: num(it.individualPureBuyQuant), foreignRate: it.foreignerHoldRatio ?? null });
  }
  return { info, flows };
}

const num = v => {
  if (v === null || v === undefined) return null;
  if (typeof v === "number") return v;
  const s = String(v).replace(/[,%+]/g, "").trim();
  if (s === "" || s === "-" || s === "N/A") return null;
  const n = Number(s); return Number.isFinite(n) ? n : null;
};
// 네이버 등락 코드: 1 상한, 2 상승, 3 보합, 4 하한, 5 하락
const DIR = { "1": ["upper", 1], "2": ["up", 1], "3": ["flat", 0], "4": ["lower", -1], "5": ["down", -1],
  UPPER_LIMIT: ["upper", 1], RISING: ["up", 1], EVEN: ["flat", 0], LOWER_LIMIT: ["lower", -1], FALLING: ["down", -1] };
const signed = (v, s) => v === null ? null : s === 0 ? 0 : Math.abs(v) * s;

function normNew(d) {
  const cp = d.compareToPreviousPrice || {};
  let [state, sign] = DIR[String(cp.code || cp.name || "")] || [null, null];
  const price = num(d.closePrice);
  let change = num(d.compareToPreviousClosePrice), rate = num(d.fluctuationsRatio);
  if (sign === null) { sign = (change || 0) > 0 ? 1 : (change || 0) < 0 ? -1 : 0; state = sign > 0 ? "up" : sign < 0 ? "down" : "flat"; }
  change = signed(change, sign); rate = signed(rate, sign);
  const q = {
    code: d.itemCode || d.symbolCode, name: d.stockName || d.indexName || d.itemName,
    price, change, changeRate: rate, state,
    open: num(d.openPrice), high: num(d.highPrice), low: num(d.lowPrice),
    volume: num(d.accumulatedTradingVolumeRaw ?? d.accumulatedTradingVolume),
    value: num(d.accumulatedTradingValueRaw),
    prevClose: price !== null && change !== null ? price - change : null,
    marketStatus: d.marketStatus || null, tradedAt: d.localTradedAt || null, nxt: null,
  };
  const om = d.overMarketPriceInfo;
  if (om && om.overPrice) {
    const ocp = om.compareToPreviousPrice || {};
    const os = (DIR[String(ocp.code || ocp.name || "")] || [null, 1])[1];
    q.nxt = { price: num(om.overPrice), change: signed(num(om.compareToPreviousClosePrice), os),
      changeRate: signed(num(om.fluctuationsRatio), os), status: om.overMarketStatus || null, session: om.tradingSessionType || null };
  }
  return q;
}

async function fetchIndices(ctx) {
  const out = {};
  await Promise.all(["KOSPI", "KOSDAQ"].map(async code => {
    try {
      const d = await getJson(NEW_INDEX(code), ctx); const x = (d.datas || [])[0];
      if (x) { const q = normNew(x); q.code = code; q.name = code; out[code] = q; }
    } catch (e) { out[code] = { code, error: e.message }; }
  }));
  return out;
}
