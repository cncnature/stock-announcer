/**
 * 주가 아나운서 - 시세 중계 서버 (Cloudflare Worker, 무료 플랜)
 * ------------------------------------------------------------------
 * GitHub Pages 같은 정적 사이트는 브라우저 보안(CORS) 때문에 네이버 시세를 직접 못 받습니다.
 * 이 Worker가 네이버 시세를 대신 받아 server.py 와 똑같은 형식(JSON)으로 돌려줍니다.
 *
 * 남용 방지
 *  - 허용 경로만: /api/quotes, /api/search, /api/ping  (그 외 404)
 *  - 네이버의 정해진 주소 3종만 호출 (임의 URL 중계 불가 = 오픈 프록시 아님)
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
const CACHE_SEC = 2;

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
      if (url.pathname === "/api/ping") return json({ ok: true, server: "stock-announcer-worker", version: 1 }, 200, cors);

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

// 네이버 호출 + 2초 캐시 (Cloudflare Cache API)
async function getJson(target, ctx) {
  const cache = caches.default;
  const key = new Request(target);
  let res = await cache.match(key);
  if (!res) {
    const r = await fetch(target, { headers: { "User-Agent": UA, "Referer": "https://finance.naver.com/", "Accept": "application/json, text/plain, */*" } });
    if (!r.ok) throw new Error(`naver ${r.status}`);
    const buf = await r.arrayBuffer();
    const ctype = (r.headers.get("Content-Type") || "").toLowerCase();
    const text = new TextDecoder(ctype.includes("euc-kr") ? "euc-kr" : "utf-8").decode(buf);
    res = new Response(text, { headers: { "Content-Type": "application/json", "Cache-Control": `max-age=${CACHE_SEC}` } });
    ctx.waitUntil(cache.put(key, res.clone()));
  }
  return JSON.parse(await res.text());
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
