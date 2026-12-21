#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
주가 아나운서 (Stock Announcer) - 로컬 프록시 서버
-------------------------------------------------
* 설치할 패키지 없음 (Python 3.8+ 표준 라이브러리만 사용)
* 브라우저는 네이버 증권 API를 직접 부를 수 없으므로(CORS), 이 서버가
  대신 받아서 공통 형식(JSON)으로 바꿔 돌려줍니다.
* 실행:  python server.py        -> http://localhost:8765 열기
         python server.py 9000   -> 포트 지정

[주의] 네이버 증권 API는 공개 문서가 없는 비공식 엔드포인트입니다.
       응답 형식이 바뀔 수 있으며, 개인적 용도로만 사용하세요.
       과도한 호출을 막기 위해 1.5초 캐시를 둡니다.
"""
import json
import os
import sys
import time
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8765

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

# 네이버 엔드포인트 (비공식, 2026-12 기준 공개 자료로 확인한 경로)
NEW_STOCK = "https://polling.finance.naver.com/api/realtime/domestic/stock/{code}"
NEW_INDEX = "https://polling.finance.naver.com/api/realtime/domestic/index/{code}"
OLD_STOCK = "https://polling.finance.naver.com/api/realtime?query=SERVICE_ITEM:{codes}"
SEARCH = "https://ac.stock.naver.com/ac?q={q}&target=stock"

_cache = {}
_cache_lock = threading.Lock()
CACHE_SEC = 1.5
_pool = ThreadPoolExecutor(max_workers=8)


# ---------------------------------------------------------------- helpers
def http_get(url, timeout=6, as_json=True, cache_sec=None):
    ttl = CACHE_SEC if cache_sec is None else cache_sec
    with _cache_lock:
        hit = _cache.get(url)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": "https://finance.naver.com/",
        "Accept": "application/json, text/plain, */*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        ctype = r.headers.get("Content-Type", "")
    enc = "euc-kr" if "euc-kr" in ctype.lower() else "utf-8"
    try:
        text = raw.decode(enc)
    except UnicodeDecodeError:
        text = raw.decode("euc-kr", errors="replace")
    data = json.loads(text) if as_json else text
    with _cache_lock:
        _cache[url] = (time.time(), data)
    return data


def num(v):
    """'71,000' / '-1.25' / 71000 / None -> float | None"""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("%", "").replace("+", "").strip()
    if s in ("", "-", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


# 네이버 등락 코드: 1 상한, 2 상승, 3 보합, 4 하한, 5 하락
DIR = {"1": ("upper", 1), "2": ("up", 1), "3": ("flat", 0), "4": ("lower", -1), "5": ("down", -1),
       "UPPER_LIMIT": ("upper", 1), "RISING": ("up", 1), "EVEN": ("flat", 0),
       "LOWER_LIMIT": ("lower", -1), "FALLING": ("down", -1)}


def signed(value, sign):
    if value is None:
        return None
    if sign == 0:
        return 0.0
    return abs(value) * sign


# ------------------------------------------------------------ normalizers
def norm_new(d):
    """polling.finance.naver.com/api/realtime/domestic/stock/{code} 의 datas[0]"""
    cp = d.get("compareToPreviousPrice") or {}
    code = str(cp.get("code") or cp.get("name") or "")
    state, sign = DIR.get(code, (None, None))
    price = num(d.get("closePrice"))
    change = num(d.get("compareToPreviousClosePrice"))
    rate = num(d.get("fluctuationsRatio"))
    if sign is None:  # 코드가 없으면 값의 부호를 그대로 사용
        sign = (1 if (change or 0) > 0 else -1 if (change or 0) < 0 else 0)
        state = {1: "up", -1: "down", 0: "flat"}[sign]
    change, rate = signed(change, sign), signed(rate, sign)
    q = {
        "code": d.get("itemCode") or d.get("symbolCode"),
        "name": d.get("stockName") or d.get("indexName") or d.get("itemName"),
        "price": price, "change": change, "changeRate": rate, "state": state,
        "open": num(d.get("openPrice")), "high": num(d.get("highPrice")), "low": num(d.get("lowPrice")),
        "volume": num(d.get("accumulatedTradingVolume")),
        "value": num(d.get("accumulatedTradingValue")),
        "prevClose": (price - change) if (price is not None and change is not None) else None,
        "marketStatus": d.get("marketStatus"),
        "tradedAt": d.get("localTradedAt"),
        "nxt": None,
    }
    # 넥스트레이드(NXT) 프리/애프터마켓 정보가 있으면 함께 전달
    om = d.get("overMarketPriceInfo")
    if isinstance(om, dict) and om.get("overPrice"):
        ocp = om.get("compareToPreviousPrice") or {}
        _, osign = DIR.get(str(ocp.get("code") or ocp.get("name") or ""), (None, 1))
        q["nxt"] = {
            "price": num(om.get("overPrice")),
            "change": signed(num(om.get("compareToPreviousClosePrice")), osign),
            "changeRate": signed(num(om.get("fluctuationsRatio")), osign),
            "status": om.get("overMarketStatus"),
            "session": om.get("tradingSessionType"),
        }
    return q


def norm_old(d):
    """구형 API(SERVICE_ITEM) 의 result.areas[0].datas[i]"""
    state, sign = DIR.get(str(d.get("rf")), ("flat", 0))
    price = num(d.get("nv"))
    return {
        "code": d.get("cd"), "name": d.get("nm"), "price": price,
        "change": signed(num(d.get("cv")), sign), "changeRate": signed(num(d.get("cr")), sign),
        "state": state, "open": num(d.get("ov")), "high": num(d.get("hv")), "low": num(d.get("lv")),
        "volume": num(d.get("aq")), "value": num(d.get("aa")), "prevClose": num(d.get("sv")),
        "marketStatus": d.get("ms"), "tradedAt": None, "nxt": None,
    }


def fetch_one_new(code):
    data = http_get(NEW_STOCK.format(code=code))
    datas = data.get("datas") or []
    return norm_new(datas[0]) if datas else None


def fetch_quotes(codes):
    errors = []
    out = {}
    # 1) 신형 API (종목별 병렬)
    for code, res in zip(codes, _pool.map(_safe(fetch_one_new), codes)):
        if isinstance(res, dict):
            out[code] = res
        elif res is not None:
            errors.append(f"{code}: {res}")
    # 2) 실패한 종목은 구형 API로 재시도
    missing = [c for c in codes if c not in out]
    if missing:
        try:
            data = http_get(OLD_STOCK.format(codes=",".join(missing)))
            for d in data["result"]["areas"][0]["datas"]:
                q = norm_old(d)
                out[q["code"]] = q
        except Exception as e:  # noqa
            errors.append(f"legacy: {e}")
    return [out[c] for c in codes if c in out], errors


def _safe(fn):
    def w(*a):
        try:
            return fn(*a)
        except Exception as e:  # noqa
            return str(e)
    return w


def fetch_indices():
    res = {}
    for code in ("KOSPI", "KOSDAQ"):
        try:
            data = http_get(NEW_INDEX.format(code=code))
            d = (data.get("datas") or [None])[0]
            if d:
                q = norm_new(d)
                q["code"], q["name"] = code, code
                res[code] = q
        except Exception as e:  # noqa
            res[code] = {"code": code, "error": str(e)}
    return res


# ---------------------------------------------------------------- 종목 상세 (전문가 패널)
# 일봉: fchart XML (FinanceDataReader 등에서 널리 쓰는 경로)  <item data="날짜|시가|고가|저가|종가|거래량" />
# 지표: m.stock.naver.com integration (PER/PBR/52주/외인소진율, 투자자별 매매동향)  [추정: 필드명 변동 가능]
FCHART = "https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count={count}&requestType=0"
INTEGRATION = "https://m.stock.naver.com/api/stock/{code}/integration"
INFO_KEYS = {  # 내부키: (네이버 code 후보, 한글 key 후보)
    "per": (["per"], ["PER"]), "pbr": (["pbr"], ["PBR"]), "eps": (["eps"], ["EPS"]), "bps": (["bps"], ["BPS"]),
    "div": (["dividendYieldRatio", "dividendYield"], ["배당수익률"]),
    "mcap": (["marketValue"], ["시총", "시가총액"]),
    "foreignRate": (["foreignRate", "foreignerRate"], ["외인소진율", "외국인소진율"]),
    "hi52": (["highPriceOf52Weeks"], ["52주 최고"]), "lo52": (["lowPriceOf52Weeks"], ["52주 최저"]),
    "estPer": (["cnsPer"], ["추정PER"]), "estEps": (["cnsEps"], ["추정EPS"]),
}


def parse_bars(xml_text):
    import re
    bars = []
    for m in re.finditer(r'data="([^"]+)"', xml_text):
        f = m.group(1).split("|")
        if len(f) >= 6 and f[0].isdigit():
            try:
                bars.append({"d": f[0], "o": float(f[1]), "h": float(f[2]), "l": float(f[3]),
                             "c": float(f[4]), "v": float(f[5])})
            except ValueError:
                pass
    return bars


def parse_integration(d):
    info, raw_text, flows = {}, {}, []
    for it in d.get("totalInfos") or []:
        if not isinstance(it, dict):
            continue
        code, key, val = str(it.get("code") or ""), str(it.get("key") or ""), it.get("value")
        for k, (codes, keys) in INFO_KEYS.items():
            if k not in info and (code in codes or key in keys):
                raw_text[k] = val
                info[k] = num(str(val).replace("배", "").replace("원", "")) if k != "mcap" else None
    info["text"] = raw_text
    for it in (d.get("dealTrendInfos") or [])[:10]:
        if isinstance(it, dict):
            flows.append({"date": it.get("bizdate"), "foreign": num(it.get("foreignerPureBuyQuant")),
                          "inst": num(it.get("organPureBuyQuant")), "indiv": num(it.get("individualPureBuyQuant")),
                          "foreignRate": it.get("foreignerHoldRatio")})
    return info, flows


FRGN = "https://finance.naver.com/item/frgn.naver?code={code}&page={page}"
# 연간 재무(매출·영업이익·ROE·부채비율·EPS 등 최근 3~4년 + 추정 1~2년). 투자 대가 원탁회의(advisor-engine.js)가 사용  [추정: 필드명 변동 가능]
FINANCE = "https://m.stock.naver.com/api/stock/{code}/finance/annual"


def parse_finance(d):
    """{financeInfo:{trTitleList:[{key,title,isConsensus}], rowList:[{title, columns:{key:{value}}}]}}
    → {periods:[{key,title,est}], rows:{제목:[값...]}} (값은 숫자 또는 None, periods 순서와 같음)"""
    fi = d.get("financeInfo") if isinstance(d, dict) and isinstance(d.get("financeInfo"), dict) else d
    if not isinstance(fi, dict):
        return None
    titles = [t for t in (fi.get("trTitleList") or []) if isinstance(t, dict) and t.get("key")]
    if not titles:
        return None
    periods = [{"key": str(t["key"]), "title": str(t.get("title") or t["key"]),
                "est": str(t.get("isConsensus") or "N").upper() == "Y"} for t in titles]
    rows = {}
    for r in fi.get("rowList") or []:
        if not isinstance(r, dict) or not r.get("title"):
            continue
        cols = r.get("columns") or {}
        vals = []
        for p in periods:
            c = cols.get(p["key"])
            vals.append(num(str(c.get("value"))) if isinstance(c, dict) and c.get("value") is not None else None)
        rows[str(r["title"]).strip()] = vals
    return {"periods": periods, "rows": rows} if rows else None


def parse_frgn(html):
    """외국인·기관 순매매 표 (finance.naver.com 종목 > 외국인·기관). 행: 날짜, 종가, 전일비, 등락률, 거래량,
    기관 순매매, 외국인 순매매, 외국인 보유주수, 보유율  [추정: 페이지 구조 변동 가능]"""
    import re
    rows = []
    for tr in re.split(r"<tr", html):
        m = re.search(r"(\d{4}\.\d{2}\.\d{2})", tr)
        if not m:
            continue
        cells = [re.sub(r"<[^>]+>|&nbsp;|\s+", "", c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        cells = [c for c in cells if c != ""]
        if len(cells) < 9:
            continue
        rate = num(cells[-1])
        if rate is None or rate > 100:
            continue
        rows.append({"date": m.group(1).replace(".", ""), "close": num(cells[1]), "volume": num(cells[-5]),
                     "inst": num(cells[-4]), "foreign": num(cells[-3]), "holdRate": rate})
    return rows


def fetch_detail(code):
    out = {"ok": True, "code": code, "bars": [], "info": {}, "flows": [], "errors": []}
    try:
        out["bars"] = parse_bars(http_get(FCHART.format(code=code, count=260), as_json=False, cache_sec=300))
    except Exception as e:  # noqa
        out["errors"].append(f"chart: {e}")
    try:
        out["info"], out["flows"] = parse_integration(http_get(INTEGRATION.format(code=code), cache_sec=60))
    except Exception as e:  # noqa
        out["errors"].append(f"info: {e}")
    try:
        out["fin"] = parse_finance(http_get(FINANCE.format(code=code), cache_sec=3600))
    except Exception as e:  # noqa
        out["errors"].append(f"fin: {e}")
    # 외국인·기관 일별 순매매 (최근 약 40거래일). 성공하면 flows 를 이 데이터로 교체
    frgn = []
    for page in (1, 2):
        try:
            frgn += parse_frgn(http_get(FRGN.format(code=code, page=page), as_json=False, cache_sec=120))
        except Exception as e:  # noqa
            out["errors"].append(f"frgn p{page}: {e}")
            break
    seen, uniq = set(), []
    for r in frgn:
        if r["date"] not in seen:
            seen.add(r["date"]); uniq.append(r)
    if uniq:
        out["flows"] = uniq
        out["flowSource"] = "frgn"
    out["ok"] = bool(out["bars"]) or bool(out["info"])
    return out


def fetch_fund(code):
    """투자 대가 픽 스크리닝용: 지표(PER/PBR/EPS/BPS/배당) + 연간 재무만. 일봉·수급은 받지 않아 가볍다"""
    out = {"code": code, "info": {}, "fin": None, "errors": []}
    try:
        out["info"], _ = parse_integration(http_get(INTEGRATION.format(code=code), cache_sec=600))
    except Exception as e:  # noqa
        out["errors"].append(f"info: {e}")
    try:
        out["fin"] = parse_finance(http_get(FINANCE.format(code=code), cache_sec=3600))
    except Exception as e:  # noqa
        out["errors"].append(f"fin: {e}")
    return out


def search(q):
    items = []
    try:
        data = http_get(SEARCH.format(q=urllib.parse.quote(q)))
        for it in data.get("items", []):
            if isinstance(it, dict):
                if it.get("nationCode") not in (None, "KOR"):
                    continue
                items.append({"code": it.get("code"), "name": it.get("name"),
                              "market": it.get("typeName") or it.get("typeCode") or ""})
            elif isinstance(it, list):  # 아주 옛 형식 대비
                for row in it:
                    if isinstance(row, list) and len(row) >= 2:
                        items.append({"code": str(row[0][0] if isinstance(row[0], list) else row[0]),
                                      "name": str(row[1][0] if isinstance(row[1], list) else row[1]),
                                      "market": ""})
    except Exception:
        pass
    # 6자리 코드를 직접 입력한 경우 시세 API로 이름 확인
    if not items and q.isdigit() and len(q) == 6:
        qs, _ = fetch_quotes([q])
        if qs:
            items.append({"code": q, "name": qs[0]["name"], "market": ""})
    return items[:10]


# ---------------------------------------------------------- 미국→한국 연동 예측 (uslink.py)
import uslink  # noqa: E402

DATA = os.path.join(HERE, "data")
_engines = {}


def engine(demo):
    if demo not in _engines:
        src = uslink.DemoSource() if demo else uslink.DataSource(http_get, parse_bars, os.path.join(DATA, "cache"))
        ext = uslink.DemoExt(src) if demo else uslink.ExtSignals(http_get, os.path.join(DATA, "ext"))
        _engines[demo] = uslink.Engine(src, DATA, demo=demo, ext=ext)
    return _engines[demo]


def uslink_codes(qs):
    codes = [c.strip() for c in qs.get("codes", [""])[0].split(",") if c.strip()]
    codes = [c for c in codes if c.isdigit() and len(c) == 6][:30]
    names = {}
    for kv in qs.get("names", [""])[0].split(","):
        if ":" in kv:
            c, n = kv.split(":", 1)
            names[c.strip()] = n.strip()[:20]
    base = [c for c, _, _ in uslink.KR_UNIVERSE]
    return list(dict.fromkeys(codes + base)), names, codes


# ------------------------------------------------------------- HTTP server
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=STATIC, **kw)

    def end_headers(self):
        # 화면 파일(html/js)을 브라우저가 오래 들고 있지 않게: 파일을 덮어쓴 뒤 새로 고침만 하면 새 버전이 보이도록 매번 확인(no-cache)
        if "/api/" not in self.path:
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, fmt, *args):  # 조용히
        first = str(args[0]) if args else ""
        if "/api/" not in first:
            super().log_message(fmt, *args)

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    # GitHub Pages 화면(대가 픽 등)이 같은 PC 의 server.py 를 보조 데이터 경로로 쓸 수 있게 허용 (이 주소만)
    PAGES_ORIGINS = ("https://cncnature.github.io",)

    def _cors(self):
        o = self.headers.get("Origin", "")
        if o in self.PAGES_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Vary", "Origin")

    def do_OPTIONS(self):  # 브라우저 사설망 접근(Private Network Access) 사전 확인
        self.send_response(204)
        self._cors()
        if self.headers.get("Origin", "") in self.PAGES_ORIGINS:
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/api/quotes":
                codes = [c.strip() for c in qs.get("codes", [""])[0].split(",") if c.strip()]
                codes = [c for c in codes if c.isalnum() and len(c) <= 12][:40]
                quotes, errors = fetch_quotes(codes) if codes else ([], [])
                want_idx = qs.get("indices", ["1"])[0] == "1"
                return self._json({"ok": bool(quotes) or not codes, "source": "naver",
                                   "time": int(time.time() * 1000), "quotes": quotes,
                                   "indices": fetch_indices() if want_idx else None,
                                   "errors": errors})
            if u.path == "/api/yahoo":
                # 미국 시세 원본(PC 직접 + Worker 중 더 최근 것). Pages 화면이 같은 PC 의 server.py 를 두 번째 경로로 쓸 때 사용
                sym = qs.get("sym", [""])[0].strip()
                iv = "15m" if qs.get("iv", ["1d"])[0] == "15m" else "1d"
                import re as _re
                if not _re.fullmatch(r"[A-Za-z0-9^=.\-]{1,12}", sym):
                    return self._json({"ok": False, "error": "bad symbol"}, 400)
                src = engine(False).src
                return self._json(src.yahoo(sym, rng="5d" if iv == "15m" else "2y", iv=iv, ttl=120 if iv == "15m" else 600))
            if u.path == "/api/fund":
                codes = [c.strip() for c in qs.get("codes", [""])[0].split(",") if c.strip()]
                codes = [c for c in codes if c.isalnum() and len(c) == 6][:20]
                items = {r["code"]: r for r in _pool.map(fetch_fund, codes)}
                return self._json({"ok": any(r["info"] or r["fin"] for r in items.values()), "items": items})
            if u.path == "/api/search":
                q = qs.get("q", [""])[0].strip()[:30]
                return self._json({"ok": True, "items": search(q) if q else []})
            if u.path == "/api/detail":
                code = qs.get("code", [""])[0].strip()[:12]
                if not (code.isalnum() and len(code) == 6):
                    return self._json({"ok": False, "error": "bad code"}, 400)
                return self._json(fetch_detail(code))
            if u.path == "/api/raw":
                # 진단용: 네이버 원본 응답을 그대로 보여줌 (필드 확인용). kind=quote|info|chart
                code = qs.get("code", ["005930"])[0].strip()[:12]
                kind = qs.get("kind", ["quote"])[0]
                if not code.isalnum():
                    return self._json({"ok": False, "error": "bad code"}, 400)
                if kind == "info":
                    return self._json({"ok": True, "url": INTEGRATION.format(code=code), "raw": http_get(INTEGRATION.format(code=code))})
                if kind == "fin":
                    raw = http_get(FINANCE.format(code=code))
                    return self._json({"ok": True, "url": FINANCE.format(code=code), "parsed": parse_finance(raw), "raw": raw})
                if kind == "frgn":
                    t = http_get(FRGN.format(code=code, page=1), as_json=False)
                    return self._json({"ok": True, "parsed": parse_frgn(t)[:5], "raw_tail": t[-4000:]})
                if kind == "chart":
                    t = http_get(FCHART.format(code=code, count=5), as_json=False)
                    return self._json({"ok": True, "url": FCHART.format(code=code, count=5), "raw": t[:3000]})
                return self._json({"ok": True, "url": NEW_STOCK.format(code=code),
                                   "raw": http_get(NEW_STOCK.format(code=code))})
            if u.path == "/api/uslink":
                demo = qs.get("demo", ["0"])[0] == "1"
                codes, names, mine = uslink_codes(qs)
                res = engine(demo).run(codes, force=qs.get("force", ["0"])[0] == "1", names=names)
                return self._json(dict(res, mine=mine))
            if u.path == "/api/uslink/pair":
                demo = qs.get("demo", ["0"])[0] == "1"
                code, sym = qs.get("kr", [""])[0][:6], qs.get("us", [""])[0][:12]
                if not (code.isdigit() and len(code) == 6 and sym in uslink.US_TICKERS):
                    return self._json({"ok": False, "error": "bad pair"}, 400)
                return self._json(engine(demo).pair(code, sym))
            if u.path == "/api/ping":
                return self._json({"ok": True, "server": "stock-announcer", "version": 2, "uslink": True})
        except Exception as e:  # noqa
            return self._json({"ok": False, "error": str(e)}, 502)
        return super().do_GET()


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError as e:
        print(f"[오류] 포트 {PORT}을(를) 열 수 없습니다: {e}")
        print(f"이미 실행 중이면 브라우저에서 http://localhost:{PORT} 를 여세요.")
        print("다른 포트로 실행: python server.py 9000")
        sys.exit(1)
    url = f"http://localhost:{PORT}"
    print("=" * 52)
    print("  주가 아나운서 로컬 서버가 시작되었습니다")
    print(f"  브라우저에서 열기:  {url}")
    print("  종료: Ctrl + C")
    print("=" * 52)
    if "--no-browser" not in sys.argv:
        try:
            import webbrowser
            threading.Timer(0.8, lambda: webbrowser.open(url)).start()
        except Exception:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n종료합니다.")


if __name__ == "__main__":
    main()
