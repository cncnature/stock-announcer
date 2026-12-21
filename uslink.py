# -*- coding: utf-8 -*-
"""
미국 → 한국 연동 예측 엔진 (US→KR Overnight Link Engine)
-------------------------------------------------------
* 표준 라이브러리만 사용 (numpy 없음). server.py 가 import 해서 /api/uslink* 로 제공.
* 아이디어(요약)
  1) 시간 정렬: 한국 거래일 D 의 등락은 "D 이전에 끝난 가장 최근 미국 정규장" 과 짝을 짓는다.
     (미국 장 마감 06:00 KST(서머타임 05:00) → 한국 장 시작 09:00 KST)
  2) 연동 종목 자동 발굴: 한국 종목마다 미국 종목/ETF 수십 개와의 '다음날' 수익률 상관을 계산해
     통계적으로 유의하고(|t|>2) 기간을 둘로 나눠도 부호가 유지되는(안정성) 미국 종목을 고른다.
     테마상 연관(사전지식)은 가점만 주고, 숫자가 받쳐주지 않으면 '테마 주장 미검증' 으로 표시한다.
  3) 확률 모형: [연동 종목 합성신호, 미국 시장, 반도체지수, VIX 변화, 원/달러, 자기 전일 수익률]
     6개 특징으로 L2 로지스틱 회귀(IRLS) → P(종가 상승), P(시가 갭 상승).
  4) 정직한 검증: 마지막 60거래일은 학습에 쓰지 않고(종목 선택 포함) 적중률·Brier 점수·기준선 대비
     개선도(skill)를 함께 보여준다. 매일의 사전 예측은 data/uslink_log.json 에 남겨 실제 결과로 채점.
  5) 선물 보정: 미국 정규장 마감 이후 S&P500/나스닥100 선물의 움직임을 시장 특징에 더한다.
* 이 결과는 과거 통계에 근거한 참고치이며 투자 권유가 아니다.

[주의] 데이터 출처는 Yahoo Finance chart API(비공식, 미국·선물·환율)와 네이버 fchart(국내 일봉)이다.
       둘 다 공개 문서가 없는 경로라 형식이 바뀌면 동작이 멈출 수 있다.
"""
import bisect
import json
import math
import os
import random
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))

# ------------------------------------------------------------------ 유니버스
THEMES = {
    "semi": "반도체·AI칩", "hbm": "HBM·메모리", "power": "AI전력·원전", "ev": "2차전지·EV",
    "bigtech": "빅테크·플랫폼", "bio": "바이오·비만약", "defense": "방산·우주", "ship": "조선·LNG",
    "energy": "정유·에너지", "fin": "금융", "auto": "자동차", "robot": "로봇", "crypto": "가상자산",
    "apple": "애플 공급망", "steel": "철강·소재",
}

# 미국 쪽 후보 (Yahoo 심볼: (이름, 테마들))
US_TICKERS = {
    "NVDA": ("엔비디아", ["semi", "hbm"]), "AMD": ("AMD", ["semi"]), "MU": ("마이크론", ["hbm", "semi"]),
    "AVGO": ("브로드컴", ["semi"]), "TSM": ("TSMC", ["semi"]), "ASML": ("ASML", ["semi"]),
    "AMAT": ("어플라이드", ["semi"]), "LRCX": ("램리서치", ["semi"]), "SMH": ("반도체ETF", ["semi", "hbm"]),
    "GEV": ("GE버노바", ["power"]), "CEG": ("컨스텔레이션", ["power"]), "VST": ("비스트라", ["power"]),
    "ETN": ("이튼", ["power"]), "SMR": ("뉴스케일", ["power"]), "OKLO": ("오클로", ["power"]),
    "TSLA": ("테슬라", ["ev", "robot", "auto"]), "ALB": ("앨버말", ["ev"]), "LIT": ("리튬·배터리ETF", ["ev"]),
    "AAPL": ("애플", ["apple", "bigtech"]), "MSFT": ("마이크로소프트", ["bigtech"]),
    "GOOGL": ("알파벳", ["bigtech"]), "META": ("메타", ["bigtech"]), "AMZN": ("아마존", ["bigtech"]),
    "LLY": ("일라이릴리", ["bio"]), "NVO": ("노보노디스크", ["bio"]), "XBI": ("바이오ETF", ["bio"]),
    "LMT": ("록히드마틴", ["defense"]), "NOC": ("노스롭", ["defense"]), "RKLB": ("로켓랩", ["defense"]),
    "ITA": ("방산ETF", ["defense"]), "LNG": ("셰니어", ["ship", "energy"]), "XOM": ("엑슨모빌", ["energy"]),
    "JPM": ("JP모건", ["fin"]), "GM": ("GM", ["auto"]), "F": ("포드", ["auto"]),
    "ISRG": ("인튜이티브", ["robot"]), "COIN": ("코인베이스", ["crypto"]), "MSTR": ("스트래티지", ["crypto"]),
    "BTC-USD": ("비트코인", ["crypto"]), "NUE": ("뉴코어", ["steel"]), "FCX": ("프리포트", ["steel"]),
}
# 시장 전체 특징
MARKET = {"^GSPC": "S&P500", "^IXIC": "나스닥", "^SOX": "필라델피아 반도체", "^VIX": "VIX", "KRW=X": "원/달러"}
FUTURES = {"ES=F": "S&P500 선물", "NQ=F": "나스닥100 선물"}

# 한국 쪽 기본 유니버스 (코드, 이름, 테마)
KR_UNIVERSE = [
    ("005930", "삼성전자", ["semi", "hbm", "apple"]), ("000660", "SK하이닉스", ["hbm", "semi"]),
    ("042700", "한미반도체", ["hbm", "semi"]), ("058470", "리노공업", ["semi"]), ("039030", "이오테크닉스", ["semi"]),
    ("034020", "두산에너빌리티", ["power"]), ("267260", "HD현대일렉트릭", ["power"]), ("010120", "LS ELECTRIC", ["power"]),
    ("298040", "효성중공업", ["power"]), ("052690", "한전기술", ["power"]),
    ("373220", "LG에너지솔루션", ["ev"]), ("006400", "삼성SDI", ["ev"]), ("247540", "에코프로비엠", ["ev"]),
    ("086520", "에코프로", ["ev"]), ("003670", "포스코퓨처엠", ["ev", "steel"]),
    ("005380", "현대차", ["auto"]), ("000270", "기아", ["auto"]), ("012330", "현대모비스", ["auto"]),
    ("035420", "NAVER", ["bigtech"]), ("035720", "카카오", ["bigtech"]),
    ("207940", "삼성바이오로직스", ["bio"]), ("068270", "셀트리온", ["bio"]), ("196170", "알테오젠", ["bio"]),
    ("012450", "한화에어로스페이스", ["defense"]), ("079550", "LIG넥스원", ["defense"]), ("064350", "현대로템", ["defense"]),
    ("047810", "한국항공우주", ["defense"]),
    ("329180", "HD현대중공업", ["ship"]), ("042660", "한화오션", ["ship", "defense"]), ("010140", "삼성중공업", ["ship"]),
    ("096770", "SK이노베이션", ["energy", "ev"]), ("010950", "S-Oil", ["energy"]),
    ("105560", "KB금융", ["fin"]), ("055550", "신한지주", ["fin"]),
    ("011070", "LG이노텍", ["apple"]), ("009150", "삼성전기", ["apple", "semi"]),
    ("277810", "레인보우로보틱스", ["robot"]), ("005490", "POSCO홀딩스", ["steel", "ev"]),
    ("039490", "키움증권", ["fin", "crypto"]),
]
KR_NAME = {c: n for c, n, _ in KR_UNIVERSE}
KR_THEME = {c: t for c, _, t in KR_UNIVERSE}

HALF_LIVES = (None, 250, 120)   # 표본 가중 반감기(거래일). None = 2년 균등


def decay(n, hl):
    if not hl:
        return [1.0] * n
    k = math.log(2) / hl
    w = [math.exp(-k * (n - 1 - i)) for i in range(n)]
    m = n / sum(w)                     # 평균 가중 = 1 (정규화 강도 유지)
    return [v * m for v in w]


FEATURES = ["연동종목 합성", "미국 시장", "반도체지수", "VIX 변화", "원/달러", "자기 전일"]
ENGINE_VERSION = 5   # static/uslink-engine.js 의 ENGINE_VERSION 과 맞출 것
TEST_DAYS = 60
MIN_ROWS = 160      # 이보다 짧으면 '신규 상장(신뢰도 낮음)' 모드: 축소 모형 + 대리 종목 혼합
MIN_OWN = 40        # 이보다 짧으면 자체 모형 없이 대리 종목만
IPO_SKIP = 5        # 상장 직후 거래일(공모가 대비 급등락)은 학습에서 제외

YAHOO = "https://{host}/v8/finance/chart/{sym}?range={rng}&interval={iv}&includePrePost=false"


# 두 번째 미국 시세 경로: Cloudflare Worker 의 /api/yahoo (Cloudflare 서버가 Yahoo 에서 받음).
# PC 직접 수신과 Worker 수신을 둘 다 받아 '더 최근 시각(meta.regularMarketTime)'의 응답을 쓴다 → PC 화면과 휴대폰 화면이 같은 값으로 수렴.
# 환경변수 USLINK_ALT 로 바꾸거나 빈 값("")으로 끌 수 있다.
ALT_YAHOO_BASE = os.environ.get("USLINK_ALT", "https://stock-announcer.cncnature.workers.dev").rstrip("/")
_alt_pool = ThreadPoolExecutor(max_workers=6)


def yahoo_time(d):
    """Yahoo chart 응답의 마지막 시세 시각(초). 없으면 0"""
    try:
        r = d["chart"]["result"][0]
        return int((r.get("meta") or {}).get("regularMarketTime") or (r.get("timestamp") or [0])[-1] or 0)
    except Exception:
        return 0


def pick_fresher(direct, alt):
    """둘 중 시세 시각이 더 늦은 것. 같으면 직접 받은 것. 한쪽만 있으면 그것. (uslink-engine.js pickFresher 와 같은 규칙)
    반환: (데이터, 'pc'|'worker')"""
    if alt is None or yahoo_time(alt) == 0:
        return direct, "pc"
    if direct is None or yahoo_time(direct) == 0:
        return alt, "worker"
    return (alt, "worker") if yahoo_time(alt) > yahoo_time(direct) else (direct, "pc")


def us_hot(ts=None):
    """미국 정규장(동부 09:25~16:20, 평일)이면 True. 서머타임: 3월 둘째 일요일 ~ 11월 첫째 일요일 (휴장일은 무시)
    Windows 기본 Python 엔 시간대 DB(tzdata)가 없을 수 있어 직접 계산한다. worker.js usHot() 과 같은 규칙."""
    t = datetime.fromtimestamp(time.time() if ts is None else ts, tz=timezone.utc)

    def nth_sunday(y, m, n):
        d = datetime(y, m, 1, tzinfo=timezone.utc)
        return d.day + ((6 - d.weekday()) % 7) + 7 * (n - 1)
    y = t.year
    dst_on = datetime(y, 3, nth_sunday(y, 3, 2), 7, tzinfo=timezone.utc)    # 02:00 EST = 07:00 UTC
    dst_off = datetime(y, 11, nth_sunday(y, 11, 1), 6, tzinfo=timezone.utc)  # 02:00 EDT = 06:00 UTC
    et = t + timedelta(hours=-4 if dst_on <= t < dst_off else -5)
    mins = et.hour * 60 + et.minute
    return et.weekday() < 5 and 9 * 60 + 25 <= mins < 16 * 60 + 20


def kst_now():
    return datetime.now(KST)


# ------------------------------------------------------------------ 작은 선형대수
def solve(A, b):
    """가우스 소거 (부분 피벗). A: n x n, b: n"""
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[p][c]) < 1e-12:
            return [0.0] * n
        M[c], M[p] = M[p], M[c]
        for r in range(c + 1, n):
            f = M[r][c] / M[c][c]
            if f:
                for k in range(c, n + 1):
                    M[r][k] -= f * M[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (M[r][n] - sum(M[r][k] * x[k] for k in range(r + 1, n))) / M[r][r]
    return x


def sigmoid(z):
    if z < -35:
        return 1e-15
    if z > 35:
        return 1 - 1e-15
    return 1.0 / (1.0 + math.exp(-z))


def standardize(X):
    m = len(X[0])
    mu = [sum(r[j] for r in X) / len(X) for j in range(m)]
    sd = []
    for j in range(m):
        v = sum((r[j] - mu[j]) ** 2 for r in X) / max(1, len(X) - 1)
        sd.append(math.sqrt(v) or 1.0)
    return mu, sd


def zrow(r, mu, sd):
    return [1.0] + [(r[j] - mu[j]) / sd[j] for j in range(len(r))]


def fit_logit(X, y, lam=2.0, iters=8, wts=None):
    """L2 로지스틱 회귀 (IRLS / 뉴턴법). X: 원 특징, y: 0/1, wts: 표본 가중(최근 가중용). 반환 (계수, mu, sd)"""
    mu, sd = standardize(X)
    Z = [zrow(r, mu, sd) for r in X]
    k = len(Z[0])
    b = [0.0] * k
    wts = wts or [1.0] * len(Z)
    for _ in range(iters):
        H = [[0.0] * k for _ in range(k)]
        g = [0.0] * k
        for z, t, sw in zip(Z, y, wts):
            s = sum(bi * zi for bi, zi in zip(b, z))
            p = sigmoid(s)
            w = sw * p * (1 - p)
            e = sw * (t - p)
            for i in range(k):
                zi = z[i]
                g[i] += zi * e
                wz = w * zi
                Hi = H[i]
                for j in range(i, k):
                    Hi[j] += wz * z[j]
        for i in range(k):
            for j in range(i):
                H[i][j] = H[j][i]
            if i:
                H[i][i] += lam
                g[i] -= lam * b[i]
        step = solve(H, g)
        b = [bi + si for bi, si in zip(b, step)]
        if max(abs(s) for s in step) < 1e-6:
            break
    return b, mu, sd


def fit_ridge(X, y, lam=5.0):
    mu, sd = standardize(X)
    Z = [zrow(r, mu, sd) for r in X]
    k = len(Z[0])
    A = [[0.0] * k for _ in range(k)]
    c = [0.0] * k
    for z, t in zip(Z, y):
        for i in range(k):
            c[i] += z[i] * t
            for j in range(k):
                A[i][j] += z[i] * z[j]
    for i in range(1, k):
        A[i][i] += lam
    return solve(A, c), mu, sd


def predict(model, r):
    b, mu, sd = model
    return sum(bi * zi for bi, zi in zip(b, zrow(r, mu, sd)))


def corr_beta(xs, ys):
    n = len(xs)
    if n < 20:
        return 0.0, 0.0, 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx <= 0 or syy <= 0:
        return 0.0, 0.0, 0.0
    r = sxy / math.sqrt(sxx * syy)
    beta = sxy / sxx
    t = r * math.sqrt((n - 2) / max(1e-9, 1 - r * r))
    return r, beta, t


def logit(p):
    p = min(1 - 1e-6, max(1e-6, p))
    return math.log(p / (1 - p))


def fit_platt(samples, lam=8.0, iters=12):
    """확률 보정: p' = σ(a + b·logit(p)). samples: [(p, y, w)]. (a,b)를 (0,1) 쪽으로 당기는 L2 (자료가 적으면 거의 그대로)"""
    a, b = 0.0, 1.0
    for _ in range(iters):
        g0 = g1 = h00 = h01 = h11 = 0.0
        for p, y, w in samples:
            x = logit(p)
            q = sigmoid(a + b * x)
            e = w * (y - q)
            v = w * q * (1 - q)
            g0 += e
            g1 += e * x
            h00 += v
            h01 += v * x
            h11 += v * x * x
        g0 -= lam * a
        g1 -= lam * (b - 1)
        h00 += lam
        h11 += lam
        det = h00 * h11 - h01 * h01
        if abs(det) < 1e-12:
            break
        da = (h11 * g0 - h01 * g1) / det
        db = (h00 * g1 - h01 * g0) / det
        a, b = a + da, b + db
        if abs(da) + abs(db) < 1e-7:
            break
    return a, max(0.2, min(2.5, b))


def fit_offset(samples, a, b, lam=12.0):
    """종목별 치우침 보정: 전체 보정 뒤에도 남는 체계적 과대/과소 예측을 절편 하나로 (강하게 0 쪽으로 당김)"""
    c = 0.0
    for _ in range(8):
        g = h = 0.0
        for p, y, w in samples:
            q = sigmoid(a + b * logit(p) + c)
            g += w * (y - q)
            h += w * q * (1 - q)
        c += (g - lam * c) / (h + lam)
    return max(-1.0, min(1.0, c))


def brier(samples, fn=lambda p: p):
    tw = sum(w for _, _, w in samples)
    return sum(w * (fn(p) - y) ** 2 for p, y, w in samples) / tw if tw else None


def reliability(samples, fn=lambda p: p, bins=(0, .35, .45, .5, .55, .65, 1.01)):
    out = []
    for lo, hi in zip(bins, bins[1:]):
        sel = [(fn(p), y, w) for p, y, w in samples if lo <= fn(p) < hi]
        tw = sum(w for _, _, w in sel)
        if tw:
            out.append({"lo": lo * 100, "hi": min(hi, 1) * 100, "n": len(sel),
                        "pred": sum(q * w for q, _, w in sel) / tw * 100, "real": sum(y * w for _, y, w in sel) / tw * 100})
    return out

# ------------------------------------------------------------------ 외부 신호 (사용자의 다른 앱)
# AI Trade Desk / 퀀텀의 신 이 GitHub Pages 에 매일 올리는 JSON 을 종목 신호로 쓴다.
# 과거 시점 복원: 두 저장소의 커밋 기록에서 '그 시각에 공개돼 있던' 파일을 되살린다(커밋 시각 = 공개 시각).
# 예측일 D 에는 D 09:00 KST 전에 커밋된 가장 최근 스냅숏(5일 이내)만 쓴다 → 미래 정보 누수 없음.
EXT_SOURCES = [   # (키, 저장소, 경로, 라벨)
    ("atd", "ai-trade-desk", "docs/data/latest.json"),
    ("qg", "quantum-god", "docs/data/latest.json"),
    ("hy", "quantum-god", "docs/data/hyean.json"),
]
EXT_KEYS = {
    "atd_h5": "AI Trade Desk · 외국인 보유율 상위 그룹",
    "atd_pick": "AI Trade Desk · 검증 통과 후보",
    "qg_veto": "퀀텀의 신 · 악재 공시 거부 목록",
    "qg_hyean": "퀀텀의 신 · 혜안 카드 점수",
}
EXT_MIN_EVENTS = 20     # 신호가 켜진 표본이 이보다 적으면 '기록 중'
EXT_MAX_CODES = 80      # 신호에 나온 종목 중 계산에 함께 넣는 최대 수
EXT_MIN_GAIN = 0.3      # 교차검증 Brier 개선이 이 % 이상일 때만 켠다 (잡음 신호가 우연히 켜지는 것 방지)


def ext_extract(kind, d):
    """원본 JSON → {종목코드: {신호키: 값}}"""
    sig = {}
    try:
        if kind == "atd":
            for p in ((d.get("h5") or {}).get("picks") or []):
                sig.setdefault(str(p["code"]), {"_name": p.get("name")})["atd_h5"] = 1.0
            for p in (d.get("picks") or []):
                sig.setdefault(str(p["code"]), {"_name": p.get("name")})["atd_pick"] = 1.0
        elif kind == "qg":
            for c in (d.get("veto") or {}):
                sig.setdefault(str(c), {})["qg_veto"] = 1.0
        elif kind == "hy":
            for c in (d.get("cards") or []):
                sig.setdefault(str(c["code"]), {"_name": c.get("name")})["qg_hyean"] = float(c.get("score") or 0) / 10
    except Exception:
        pass
    return sig


def ext_for_day(archive, d):
    """예측일 d(YYYYMMDD) 아침 9시 전에 공개된 최신 스냅숏을 소스별로 합친다"""
    lim = d + "0900"
    lo = (datetime.strptime(d, "%Y%m%d") - timedelta(days=5)).strftime("%Y%m%d") + "0900"
    out, seen = {}, set()
    for snap in archive:                        # 최신순
        if snap["src"] in seen or not (lo <= snap["t"] < lim):
            continue
        seen.add(snap["src"])
        for c, kv in snap["sig"].items():
            out.setdefault(c, {}).update(kv)
    return out


class ExtSignals:
    API = "https://api.github.com/repos/cncnature/{repo}/commits?path={path}&per_page=100"
    RAW = "https://raw.githubusercontent.com/cncnature/{repo}/{sha}/{path}"

    def __init__(self, http_get, cache_dir):
        self.http_get = http_get
        self.dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        self.errors = []

    def archive(self):
        snaps = []
        for kind, repo, path in EXT_SOURCES:
            try:
                commits = self.http_get(self.API.format(repo=repo, path=path), timeout=10, cache_sec=1800)
            except Exception as e:  # noqa
                self.errors.append(f"{repo} 커밋 목록: {e}")
                continue
            for cm in commits[:60]:
                sha = cm["sha"]
                t = datetime.strptime(cm["commit"]["committer"]["date"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                tk = t.astimezone(KST).strftime("%Y%m%d%H%M")
                fp = os.path.join(self.dir, f"{kind}_{sha[:12]}.json")
                try:
                    with open(fp, encoding="utf-8") as f:
                        sig = json.load(f)
                except Exception:
                    try:
                        sig = ext_extract(kind, self.http_get(self.RAW.format(repo=repo, sha=sha, path=path), timeout=10, cache_sec=60))
                        with open(fp, "w", encoding="utf-8") as f:
                            json.dump(sig, f)
                    except Exception as e:  # noqa
                        self.errors.append(f"{repo}@{sha[:7]}: {e}")
                        continue
                snaps.append({"src": kind, "t": tk, "sig": sig})
        snaps.sort(key=lambda x: x["t"], reverse=True)
        return snaps


def ext_codes(archive, limit=EXT_MAX_CODES):
    seen = []
    for snap in archive:
        for c, kv in snap["sig"].items():
            if kv.get("_name") and c not in KR_NAME:
                KR_NAME[c] = kv["_name"]
            if c not in seen and len(c) == 6 and c.isdigit():
                seen.append(c)
    return seen[:limit]


def ext_layer(stocks, live, archive, target, lam=5.0):
    """외부 신호 검증·적용 계층.
    표본 = (종목, 날짜, 교정 전 확률 p, 실제 상승 y, 그날 아침 신호 x). 표본 외 예측(최근 60일) + 실전 사전예측.
    모형 y ~ σ(logit p + Σ β_k x_k) — 우리 모형이 이미 아는 것 위에 신호가 '더' 알려주는지만 본다.
    신호마다 날짜 2분할 교차검증으로 Brier 가 좋아질 때만 켠다(아니면 β=0, 자동 꺼짐)."""
    keys = list(EXT_KEYS)
    day_sig = {}
    rows = []
    for st in stocks:
        o = st.get("_oos") or {}
        for d, (p, y, _) in zip(o.get("dates", []), o.get("up", [])):
            rows.append((d, st["code"], p, y))
    for c, lst in live.items():
        for d, pu, yu, _, _ in lst:
            rows.append((d, c, pu, yu))
    S = []
    for d, c, p, y in rows:
        if d not in day_sig:
            day_sig[d] = ext_for_day(archive, d)
        x = day_sig[d].get(c, {})
        S.append((d, p, y, [x.get(k, 0.0) for k in keys]))
    covered = sorted({d for d in day_sig if day_sig[d]})
    report = {"days": len(covered), "from": covered[0] if covered else None, "to": covered[-1] if covered else None,
              "snapshots": len(archive), "signals": []}

    def fit(samples, idx):
        b = [0.0] * len(idx)
        for _ in range(10):
            g = [0.0] * len(idx)
            H = [[0.0] * len(idx) for _ in idx]
            for _, p, y, x in samples:
                z = logit(p) + sum(bj * x[k] for bj, k in zip(b, idx))
                q = sigmoid(z)
                for i, ki in enumerate(idx):
                    g[i] += (y - q) * x[ki]
                    for j, kj in enumerate(idx):
                        H[i][j] += q * (1 - q) * x[ki] * x[kj]
            for i in range(len(idx)):
                g[i] -= lam * b[i]
                H[i][i] += lam
            step = solve(H, g)
            b = [bi + si for bi, si in zip(b, step)]
            if max((abs(v) for v in step), default=0) < 1e-7:
                break
        return b

    def brier_with(samples, idx, b):
        return sum((sigmoid(logit(p) + sum(bj * x[k] for bj, k in zip(b, idx))) - y) ** 2 for _, p, y, x in samples)

    dates = sorted({r[0] for r in S})
    folds = [set(dates[0::2]), set(dates[1::2])]
    enabled = []
    for k, key in enumerate(keys):
        on = [r for r in S if r[3][k]]
        n = len(on)
        info = {"key": key, "name": EXT_KEYS[key], "n": n, "days": len({r[0] for r in on})}
        if n:
            info["real"] = sum(r[2] for r in on) / n * 100
            info["model"] = sum(r[1] for r in on) / n * 100
            trend = {}
            for d, p, y, x in on:
                t = trend.setdefault(d, [0, 0, 0.0])
                t[0] += 1
                t[1] += y
                t[2] += p
            info["trend"] = [{"date": d, "n": v[0], "real": v[1] / v[0] * 100, "model": v[2] / v[0] * 100} for d, v in sorted(trend.items())][-30:]
        if n < EXT_MIN_EVENTS:
            info["status"] = "기록 중"
            info["beta"] = 0.0
            report["signals"].append(info)
            continue
        before = after = 0.0
        for f in (0, 1):
            tr = [r for r in S if r[0] in folds[f]]
            te = [r for r in S if r[0] in folds[1 - f]]
            b = fit(tr, [k])
            before += brier_with(te, [k], [0.0])
            after += brier_with(te, [k], b)
        info["cvGain"] = (1 - after / before) * 100 if before else 0.0
        if info["cvGain"] >= EXT_MIN_GAIN:
            enabled.append(k)
            info["status"] = "사용 중"
        else:
            info["status"] = "효과 없음 · 꺼짐"
            info["beta"] = 0.0
        report["signals"].append(info)
    betas = dict(zip(enabled, fit(S, enabled))) if enabled else {}
    for info in report["signals"]:
        k = keys.index(info["key"])
        if k in betas:
            info["beta"] = betas[k]
    today = ext_for_day(archive, target)
    report["todayCount"] = len(today)
    for st in stocks:
        x = today.get(st["code"], {})
        st["ext"] = {k: v for k, v in x.items() if k in EXT_KEYS}
        adj = sum(betas.get(keys.index(k), 0.0) * v for k, v in st["ext"].items())
        st["extAdj"] = 0.0
        if adj:
            before_p = st["pUp"]
            st["pUp"] = sigmoid(logit(st["pUp"] / 100) + adj) * 100
            st["extAdj"] = st["pUp"] - before_p
    return report


# ------------------------------------------------------------------ 데이터 계층
class Series:
    """일봉 시계열: dates(YYYYMMDD 오름차순), o/c dict"""
    __slots__ = ("dates", "o", "c", "meta")

    def __init__(self, rows, meta=None):
        rows = sorted({d: (o, c) for d, o, c in rows if c}.items())
        self.dates = [d for d, _ in rows]
        self.o = {d: v[0] for d, v in rows}
        self.c = {d: v[1] for d, v in rows}
        self.meta = meta or {}

    def ret(self, d):
        """d 일의 종가 대비 전일 종가 수익률"""
        i = bisect.bisect_left(self.dates, d)
        if i <= 0 or i >= len(self.dates) or self.dates[i] != d:
            return None
        p = self.c[self.dates[i - 1]]
        return self.c[d] / p - 1 if p else None

    def last_before(self, d):
        """d 보다 앞선 가장 최근 날짜"""
        i = bisect.bisect_left(self.dates, d)
        return self.dates[i - 1] if i > 0 else None


class DataSource:
    def __init__(self, http_get, parse_bars, cache_dir):
        self.http_get = http_get
        self.parse_bars = parse_bars
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        self.pool = ThreadPoolExecutor(max_workers=6)
        self.errors = []
        self.used = {}   # 미국 시세를 어느 경로(pc/worker)에서 받았는지 횟수 (이번 계산에서 새로 받은 것만)

    # 디스크 캐시: 반복 실행·재시작 시 Yahoo/네이버 호출을 줄인다
    def _disk(self, key, ttl, fn):
        path = os.path.join(self.cache_dir, urllib.parse.quote(key, safe="") + ".json")
        try:
            if time.time() - os.path.getmtime(path) < ttl:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        data = fn()
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except Exception:
            pass
        return data

    def yahoo(self, sym, rng="2y", iv="1d", ttl=600):
        # 미국 정규장 중(+마감 뒤 20분)에는 값이 계속 바뀌므로 캐시를 60초로 줄인다.
        # 10분 캐시면 PC(server.py)와 휴대폰(Worker)이 서로 다른 시각의 스냅숏을 써서 결과가 1~3%p 달라진다.
        if us_hot():
            ttl = min(ttl, 60)

        def direct():
            last = None
            for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
                try:
                    url = YAHOO.format(host=host, sym=urllib.parse.quote(sym, safe=""), rng=rng, iv=iv)
                    return self.http_get(url, timeout=10, cache_sec=30)
                except Exception as e:  # noqa
                    last = e
            raise last

        def alt():   # Worker 는 1d=2y, 15m=5d 범위만 중계
            if not ALT_YAHOO_BASE or (rng, iv) not in (("2y", "1d"), ("5d", "15m")):
                return None
            d = self.http_get(f"{ALT_YAHOO_BASE}/api/yahoo?sym={urllib.parse.quote(sym, safe='')}" + ("&iv=15m" if iv == "15m" else ""),
                              timeout=8, cache_sec=30)
            return d if isinstance(d, dict) and d.get("chart") else None

        def get():
            fa = _alt_pool.submit(alt)
            d_err = None
            try:
                d = direct()
            except Exception as e:  # noqa
                d, d_err = None, e
            try:
                a = fa.result(timeout=12)
            except Exception:
                a = None
            if d is None and a is None:
                raise d_err or ValueError(f"{sym}: no data")
            data, src = pick_fresher(d, a)
            nm = "PC 서버" if src == "pc" else "Worker"
            self.used[nm] = self.used.get(nm, 0) + 1
            return data
        return self._disk(f"y_{sym}_{rng}_{iv}", ttl, get)

    def us_series(self, sym):
        d = self.yahoo(sym)
        res = (d.get("chart") or {}).get("result") or []
        if not res:
            raise ValueError(f"{sym}: no data")
        r = res[0]
        meta = r.get("meta") or {}
        off = int(meta.get("gmtoffset") or 0)
        ts = r.get("timestamp") or []
        q = ((r.get("indicators") or {}).get("quote") or [{}])[0]
        adj = (((r.get("indicators") or {}).get("adjclose") or [{}])[0]).get("adjclose")
        rows = []
        for i, t in enumerate(ts):
            c, o = (q.get("close") or [None])[i], (q.get("open") or [None])[i]
            if c is None:
                continue
            f = (adj[i] / c) if adj and adj[i] and c else 1.0   # 분할·배당 수정
            day = datetime.fromtimestamp(t + off, tz=timezone.utc).strftime("%Y%m%d")
            rows.append((day, (o or c) * f, c * f))
        return Series(rows, meta)

    def kr_series(self, code):
        url = f"https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count=520&requestType=0"
        try:
            bars = self._disk(f"n_{code}", 600, lambda: self.parse_bars(self.http_get(url, as_json=False, cache_sec=30)))
            if len(bars) > 50:
                return Series([(b["d"], b["o"], b["c"]) for b in bars])
        except Exception as e:  # noqa
            self.errors.append(f"naver {code}: {e}")
        for suf in (".KS", ".KQ"):   # 네이버가 막히면 Yahoo 로 대체
            try:
                s = self.us_series(code + suf)
                if len(s.dates) > 50:
                    return s
            except Exception:
                pass
        raise ValueError(f"{code}: no KR data")

    def fetch_all(self, us_syms, kr_codes):
        def us(s):
            try:
                return s, self.us_series(s)
            except Exception as e:  # noqa
                self.errors.append(f"{s}: {e}")
                return s, None

        def kr(c):
            try:
                return c, self.kr_series(c)
            except Exception as e:  # noqa
                self.errors.append(f"{c}: {e}")
                return c, None
        U = {s: v for s, v in self.pool.map(us, us_syms) if v}
        K = {c: v for c, v in self.pool.map(kr, kr_codes) if v}
        return U, K

    def futures_drift(self, sym, us_close_ts):
        """미국 정규장 마감 시각 이후 선물 변화율(%)"""
        try:
            d = self.yahoo(sym, rng="5d", iv="15m", ttl=120)
            r = d["chart"]["result"][0]
            ts = r.get("timestamp") or []
            cl = r["indicators"]["quote"][0]["close"]
            base = None
            for t, c in zip(ts, cl):
                if c is not None and t <= us_close_ts:
                    base = c
            last = r["meta"].get("regularMarketPrice") or next((c for c in reversed(cl) if c), None)
            if base and last:
                return last / base - 1, r["meta"].get("regularMarketTime")
        except Exception as e:  # noqa
            self.errors.append(f"{sym} 15m: {e}")
        return None, None


# ------------------------------------------------------------------ 데모 데이터 (네트워크 없이 전 과정 검증)
class DemoSource(DataSource):
    def __init__(self, seed=7, link=1.0):
        # link: 미국→한국 연동 강도 배율. 1.0 = 기존 데모 그대로, 0.0 = 연동이 전혀 없는 '무신호 시장'
        #       (validation/walkforward.py 가 엔진이 없는 실력을 만들어 내지 않는지 시험할 때 쓴다)
        self.errors = []
        rnd = random.Random(seed)
        start = datetime(2024, 12, 2)
        days = []
        d = start
        while len(days) < 520:
            if d.weekday() < 5:
                days.append(d.strftime("%Y%m%d"))
            d += timedelta(days=1)
        self.days = days
        tk = list(THEMES)
        F = {t: [rnd.gauss(0, 0.012) for _ in days] for t in tk}
        mkt = [rnd.gauss(0.0004, 0.009) for _ in days]
        self.U = {}
        for s, (_, th) in US_TICKERS.items():
            r = [mkt[i] * 1.1 + sum(F[t][i] for t in th) / len(th) * 1.4 + rnd.gauss(0, 0.012) for i in range(len(days))]
            self.U[s] = self._mk(r, rnd)
        self.U["^GSPC"] = self._mk(mkt, rnd)
        self.U["^IXIC"] = self._mk([m * 1.25 + F["bigtech"][i] * .3 for i, m in enumerate(mkt)], rnd)
        self.U["^SOX"] = self._mk([m * 1.6 + F["semi"][i] * 1.2 for i, m in enumerate(mkt)], rnd)
        self.U["^VIX"] = self._mk([-m * 5 + rnd.gauss(0, .03) for m in mkt], rnd, 16)
        self.U["KRW=X"] = self._mk([-m * .25 + rnd.gauss(0, .003) for m in mkt], rnd, 1400)
        self.K = {}
        for c, _, th in KR_UNIVERSE:
            load = rnd.uniform(.35, .75)
            cl, op = [], []
            for i in range(len(days)):
                us = mkt[i] + sum(F[t][i] for t in th) / len(th)   # 같은 날짜의 미국 세션 → 다음 한국 영업일
                gap = load * us * 0.9 * link + rnd.gauss(0, .004)
                intr = load * us * 0.15 * link + rnd.gauss(0, .014)
                op.append(gap)
                cl.append(gap + intr)
            self.K[c] = self._mk(cl, rnd, 50000, op, kr_shift=True)

    def _mk(self, rets, rnd, p0=100.0, gaps=None, kr_shift=False):
        rows, p = [], p0
        for i, d in enumerate(self.days):
            o = p * (1 + (gaps[i] if gaps else rets[i] * .3))
            p = p * (1 + rets[i])
            dd = d
            if kr_shift:   # 한국 날짜 = 미국 날짜 다음 영업일
                dt = datetime.strptime(d, "%Y%m%d") + timedelta(days=1)
                while dt.weekday() >= 5:
                    dt += timedelta(days=1)
                dd = dt.strftime("%Y%m%d")
            rows.append((dd, o, p))
        return Series(rows, {"regularMarketPrice": p})

    def fetch_all(self, us_syms, kr_codes):
        return ({s: self.U[s] for s in us_syms if s in self.U},
                {c: self.K[c] for c in kr_codes if c in self.K})

    def futures_drift(self, sym, us_close_ts):
        return (0.0021 if sym == "ES=F" else 0.0034), None


class DemoExt:
    """데모용 외부 신호: atd_h5 = 효과 없는 고정 목록, qg_veto = 다음날 하락을 일부 맞히도록 심은 신호, qg_hyean = 잡음"""
    def __init__(self, demo_src, seed=11):
        self.src, self.seed, self.errors = demo_src, seed, []

    def archive(self):
        rnd = random.Random(self.seed)
        codes = [c for c, _, _ in KR_UNIVERSE]
        fixed = codes[:8]
        snaps = []
        kd = self.src.K[codes[0]].dates
        for i in range(len(kd) - 70, len(kd) + 1):
            d = kd[i] if i < len(kd) else None
            if d is None:
                continue
            t = (datetime.strptime(d, "%Y%m%d") - timedelta(days=1)).strftime("%Y%m%d") + "2000"
            veto, hy = {}, {}
            for c in codes:
                ser = self.src.K[c]
                r = ser.ret(d)
                if r is not None and ((r < -0.005 and rnd.random() < .5) or rnd.random() < .04):
                    veto[c] = {"qg_veto": 1.0}
            for c in rnd.sample(codes, 5):
                hy[c] = {"qg_hyean": rnd.randint(5, 9) / 10}
            snaps.append({"src": "atd", "t": t, "sig": {c: {"atd_h5": 1.0} for c in fixed}})
            snaps.append({"src": "qg", "t": t, "sig": veto})
            snaps.append({"src": "hy", "t": t, "sig": hy})
        snaps.sort(key=lambda x: x["t"], reverse=True)
        return snaps


# ------------------------------------------------------------------ 엔진
class Engine:
    def __init__(self, src, data_dir, demo=False, ext=None):
        self.ext = ext
        self.src = src
        self.data_dir = data_dir
        self.demo = demo
        self.lock = threading.Lock()
        self.cache = {}

    # 한국 대상 거래일(예측할 날) 과 대응되는 미국 정규장 상태
    def target_day(self, now):
        if self.demo:
            d = datetime.strptime(self.src.days[-1], "%Y%m%d") + timedelta(days=1)
            while d.weekday() >= 5:
                d += timedelta(days=1)
            return d.strftime("%Y%m%d"), False
        d = now
        after_close = (now.hour, now.minute) >= (15, 30)
        if after_close or d.weekday() >= 5:
            d = d + timedelta(days=1)
            while d.weekday() >= 5:
                d += timedelta(days=1)
        return d.strftime("%Y%m%d"), (not after_close and now.weekday() < 5 and now.hour >= 9)

    def run(self, codes, force=False, names=None):
        for c, n in (names or {}).items():
            if n and c not in KR_NAME:
                KR_NAME[c] = n
        key = ",".join(sorted(codes))
        with self.lock:
            hit = self.cache.get(key)
            if hit and not force and time.time() - hit[0] < (3600 if self.demo else 300):
                return hit[1]
            self.src.errors = []
            if hasattr(self.src, "used"):
                self.src.used = {}
            res = self._run(codes)
            self.cache[key] = (time.time(), res)
            return res

    def _run(self, codes):
        t0 = time.time()
        now = kst_now()
        target, kr_open = self.target_day(now)
        us_syms = list(US_TICKERS) + list(MARKET)
        archive = []
        if self.ext:
            try:
                archive = self.ext.archive()
            except Exception as e:  # noqa
                self.src.errors.append(f"외부 신호: {e}")
        ext_only = [c for c in ext_codes(archive) if c not in codes]
        codes = list(codes) + ext_only
        U, K = self.src.fetch_all(us_syms, codes)
        spx = U.get("^GSPC")
        if not spx or not K:
            return {"ok": False, "error": "미국 또는 한국 시세 기록을 받지 못했습니다.", "errors": self.src.errors[:20]}

        # 이번 예측에 쓰는 미국 세션: target 보다 앞선 최근 날짜
        sess = spx.last_before(target)
        meta = spx.meta or {}
        reg = ((meta.get("currentTradingPeriod") or {}).get("regular") or {})
        now_ts = time.time()
        us_live = bool(reg.get("start") and reg.get("start") <= now_ts < reg.get("end", 0))
        provisional = us_live and sess == spx.dates[-1]
        # 그 세션의 미국 정규장 마감(16:00 현지) 시각 → 이후 선물 변화 = 장 마감 뒤 새 정보
        close_ts = None
        if sess and not provisional:
            off = int(meta.get("gmtoffset") or -18000)
            close_ts = int(datetime.strptime(sess + "16", "%Y%m%d%H").replace(tzinfo=timezone.utc).timestamp()) - off
        drift = {}
        if close_ts and not self.demo:
            for f in FUTURES:
                v, _ = self.src.futures_drift(f, close_ts)
                if v is not None:
                    drift[f] = v
        elif self.demo:
            for f in FUTURES:
                drift[f] = self.src.futures_drift(f, 0)[0]
        fut = (sum(drift.values()) / len(drift)) if drift else 0.0

        # 어젯밤 미국 등락
        last_us = {}
        for s, ser in U.items():
            d = ser.last_before(target)
            r = ser.ret(d) if d else None
            if r is not None:
                last_us[s] = {"ret": r * 100, "date": d, "stale": d != sess}
        themes = self._themes(last_us)

        stocks, young, skipped = [], [], {}
        for c in codes:
            ser = K.get(c)
            if not ser:
                skipped[c] = "국내 일봉을 받지 못함 (네이버 응답 실패 또는 거래정지·상장폐지)"
                continue
            try:
                st = self._stock(c, ser, U, target, sess, fut, kr_open)
                if st and (st.get("needProxy") or st.get("young")):
                    young.append(st)
                elif st:
                    stocks.append(st)
                else:
                    skipped[c] = "학습 가능한 거래일이 없음"
            except Exception as e:  # noqa
                self.src.errors.append(f"{c} model: {e}")
                skipped[c] = f"계산 오류: {e}"
        base_stocks = list(stocks)
        for st in young:
            try:
                b = self._proxy_blend(st, K, base_stocks, target)
                if b:
                    stocks.append(b)
                else:
                    skipped[st["code"]] = f"기록이 {st['n']}거래일뿐이고 같이 움직인 대리 종목도 찾지 못함"
            except Exception as e:  # noqa
                self.src.errors.append(f"{st['code']} proxy: {e}")
                skipped[st["code"]] = f"계산 오류: {e}"
        log = self._load_log()
        calib = self._calibrate(stocks, log, K, target)
        ext = None
        if archive:
            try:
                ext = ext_layer(stocks, self._live_samples(log, K, target), archive, target)
                ext["errors"] = (self.ext.errors if self.ext else [])[:5]
            except Exception as e:  # noqa
                self.src.errors.append(f"외부 신호 계층: {e}")
        for st in stocks:
            if st["code"] in ext_only:
                st["extOnly"] = True
        stocks.sort(key=lambda s: -s["pUp"])
        for i, s in enumerate(stocks):
            s["rank"] = i + 1
            s.pop("_oos", None)
        track = self._log(log, target, sess, provisional, now, stocks, K)
        return {
            "ok": True, "demo": self.demo, "generatedAt": now.strftime("%Y-%m-%d %H:%M:%S KST"),
            "elapsed": round(time.time() - t0, 2), "target": target, "usSession": sess,
            "usLive": us_live, "provisional": provisional, "usAsOf": meta.get("regularMarketTime"), "usSources": dict(getattr(self.src, "used", {}) or {}), "krOpen": kr_open,
            "futures": {k: {"name": FUTURES[k], "drift": v * 100} for k, v in drift.items()},
            "market": {s: dict(last_us[s], name=n) for s, n in MARKET.items() if s in last_us},
            "usMovers": sorted(({"sym": s, "name": US_TICKERS[s][0], "themes": US_TICKERS[s][1], **last_us[s]}
                                for s in US_TICKERS if s in last_us), key=lambda x: -x["ret"]),
            "themes": themes, "stocks": stocks, "track": track, "calib": calib, "ext": ext, "extKeys": EXT_KEYS,
            "features": FEATURES, "themeNames": THEMES, "errors": self.src.errors[:20], "engineVersion": ENGINE_VERSION,
            "skipped": [{"code": c, "name": KR_NAME.get(c, c), "reason": r} for c, r in skipped.items()],
        }

    def _themes(self, last_us):
        out = []
        for k, label in THEMES.items():
            mem = [s for s, (_, th) in US_TICKERS.items() if k in th and s in last_us]
            if not mem:
                continue
            avg = sum(last_us[s]["ret"] for s in mem) / len(mem)
            out.append({"key": k, "name": label, "ret": avg,
                        "members": sorted(({"sym": s, "name": US_TICKERS[s][0], "ret": last_us[s]["ret"]} for s in mem),
                                          key=lambda x: -x["ret"]),
                        "kr": [c for c, _, th in KR_UNIVERSE if k in th]})
        out.sort(key=lambda x: -x["ret"])
        return out

    # 한 종목: 정렬 → 연동종목 선택 → 로지스틱 학습/검증 → 오늘 확률
    def _stock(self, code, K, U, target, sess, fut, kr_open):
        rows = []
        kd = [d for d in K.dates if d < target]
        prev_s = None
        for i in range(2, len(kd)):
            d, p1, p2 = kd[i], kd[i - 1], kd[i - 2]
            s = U["^GSPC"].last_before(d)
            if not s or s == prev_s:          # 미국 휴장 등으로 같은 세션이 겹치면 제외
                prev_s = s
                continue
            prev_s = s
            row = {"d": d, "s": s, "gap": K.o[d] / K.c[p1] - 1, "cl": K.c[d] / K.c[p1] - 1,
                   "intra": K.c[d] / K.o[d] - 1 if K.o[d] else 0, "own": K.c[p1] / K.c[p2] - 1, "us": {}}
            for sym, ser in U.items():
                r = ser.ret(s) if s in ser.c else None
                if r is not None:
                    row["us"][sym] = r
            if "^GSPC" in row["us"]:
                rows.append(row)
        if len(K.dates) < 500 and len(rows) > IPO_SKIP:   # 기록이 2년이 안 되면 신규 상장으로 보고 첫 며칠 제외
            rows = rows[IPO_SKIP:]
        rows = rows[-480:]
        n_rows = len(rows)
        if n_rows < MIN_OWN:
            return {"code": code, "needProxy": True, "n": n_rows}
        young = n_rows < MIN_ROWS
        test_days = TEST_DAYS if n_rows >= 200 else max(15, n_rows // 4)
        max_drv = 1 if young else 3
        train, test = rows[:-test_days], rows[-test_days:]

        def select(rs):
            cand = []
            ys = [r["cl"] for r in rs]
            half = len(rs) // 2
            for sym in US_TICKERS:
                xs = [r["us"].get(sym, 0.0) for r in rs]
                if sum(1 for r in rs if sym in r["us"]) < len(rs) * .8:
                    continue
                r, beta, t = corr_beta(xs, ys)
                r1, _, _ = corr_beta(xs[:half], ys[:half])
                r2, _, _ = corr_beta(xs[half:], ys[half:])
                prior = bool(set(US_TICKERS[sym][1]) & set(KR_THEME.get(code, [])))
                stable = (r1 > 0) == (r2 > 0) and abs(r1) > .05 and abs(r2) > .05
                # 자기 교정 ①: 최근 60일 상관이 전체 대비 크게 꺾였으면 '연동 해제(디커플링)' 로 보고 제외
                rr, _, _ = corr_beta(xs[-60:], ys[-60:])
                fz = lambda v: math.atanh(max(-.999, min(.999, v)))
                decoupled = r > .1 and abs(t) > 2 and rr < r * .5 and (fz(r) - fz(rr)) * math.sqrt(57) > 2.0
                score = abs(r) + (.04 if prior else 0) + (.02 if stable else -.05) - (.15 if decoupled else 0)
                cand.append({"sym": sym, "name": US_TICKERS[sym][0], "corr": r, "beta": beta, "t": t,
                             "prior": prior, "stable": stable, "score": score, "r1": r1, "r2": r2,
                             "recent": rr, "decoupled": decoupled})
            cand.sort(key=lambda x: -x["score"])
            top = [c for c in cand if c["corr"] > 0 and abs(c["t"]) > 2 and not c["decoupled"]][:max_drv] or cand[:1]
            return top, cand

        def feats(r, drivers, mkt_add=0.0):
            comp = sum(dv["beta"] * r["us"].get(dv["sym"], 0.0) for dv in drivers) / max(1, len(drivers))
            u = r["us"]
            mkt = (u.get("^GSPC", 0) + u.get("^IXIC", u.get("^GSPC", 0))) / 2 + mkt_add
            vix = math.log(1 + u["^VIX"]) if u.get("^VIX") not in (None, -1) else 0.0
            return [comp, mkt, u.get("^SOX", 0.0), vix, u.get("KRW=X", 0.0), r["own"]]

        # (1) 표본 외 검증: 학습 구간만으로 종목 선택 + 학습 → 마지막 60일 채점
        #     자기 교정 ②: 최근 데이터에 더 큰 가중을 주는 반감기 후보 중 표본 외 Brier 가 가장 낮은 것을 고른다
        drv_tr, _ = select(train)
        Xtr = [feats(r, drv_tr) for r in train]
        yu_tr = [1 if r["cl"] > 0 else 0 for r in train]
        yg_tr = [1 if r["gap"] > 0 else 0 for r in train]
        base = sum(yu_tr) / len(train)
        Xte = [feats(r, drv_tr) for r in test]
        yu_te = [1 if r["cl"] > 0 else 0 for r in test]
        yg_te = [1 if r["gap"] > 0 else 0 for r in test]
        best = None
        for hl in HALF_LIVES:
            w = decay(len(train), hl)
            m_up = fit_logit(Xtr, yu_tr, wts=w)
            pu = [sigmoid(predict(m_up, x)) for x in Xte]
            bs = sum((p - y) ** 2 for p, y in zip(pu, yu_te))
            if best is None or bs < best[0] - 1e-9:
                best = (bs, hl, m_up, pu)
        brier_up, half_life, m_up, pu = best
        m_gap = fit_logit(Xtr, yg_tr, wts=decay(len(train), half_life))
        pg = [sigmoid(predict(m_gap, x)) for x in Xte]
        brier_ref = sum((base - y) ** 2 for y in yu_te)
        hits = sum((p > .5) == (y == 1) for p, y in zip(pu, yu_te))
        hi = [(p, y) for p, y in zip(pu, yu_te) if abs(p - .5) >= .1]
        ghits = sum((p > .5) == (y == 1) for p, y in zip(pg, yg_te))
        nt = len(test)
        test_up = sum(yu_te) / nt
        oos = {"n": nt, "acc": hits / nt * 100, "gapAcc": ghits / nt * 100,
               "naive": max(test_up, 1 - test_up) * 100, "brier": brier_up / nt,
               "skill": (1 - brier_up / brier_ref) * 100 if brier_ref else 0.0,
               "hiN": len(hi), "hiAcc": (sum((p > .5) == (y == 1) for p, y in hi) / len(hi) * 100) if hi else None,
               "halfLife": half_life}
        oos_samples = {"up": [(p, y, 1.0) for p, y in zip(pu, yu_te)], "gap": [(p, y, 1.0) for p, y in zip(pg, yg_te)],
                       "dates": [r["d"] for r in test]}

        # (2) 전체 기간으로 다시 선택·학습 → 오늘 예측
        drivers, cand = select(rows)
        X = [feats(r, drivers) for r in rows]
        W8 = decay(len(rows), half_life)
        M_up = fit_logit(X, [1 if r["cl"] > 0 else 0 for r in rows], wts=W8)
        M_gap = fit_logit(X, [1 if r["gap"] > 0 else 0 for r in rows], wts=W8)
        L_cl = fit_ridge(X, [r["cl"] * 100 for r in rows])
        L_gap = fit_ridge(X, [r["gap"] * 100 for r in rows])

        # 오늘 특징
        now_us = {}
        for sym, ser in U.items():
            v = ser.ret(sess) if sess in ser.c else None
            if v is not None:
                now_us[sym] = v
        kprev = [d for d in K.dates if d < target]
        own = K.c[kprev[-1]] / K.c[kprev[-2]] - 1 if len(kprev) > 1 else 0.0
        xr = {"us": now_us, "own": own}
        x = feats(xr, drivers, mkt_add=fut)
        x0 = feats(xr, drivers)
        zU = predict(M_up, x)
        p_up = sigmoid(zU)
        p_gap = sigmoid(predict(M_gap, x))
        b, mu, sd = M_up
        contrib = [{"f": FEATURES[j], "raw": x[j] * 100, "z": b[j + 1] * (x[j] - mu[j]) / sd[j]} for j in range(len(x))]

        # 대표 연동 종목 구간별 조건부 확률 (가장 직관적인 근거 표)
        top = drivers[0]
        buckets = [(-99, -3), (-3, -1), (-1, 1), (1, 3), (3, 99)]
        cond = []
        for lo, hi in buckets:
            sel = [r for r in rows if lo <= r["us"].get(top["sym"], 0) * 100 < hi]
            if sel:
                cond.append({"lo": lo, "hi": hi, "n": len(sel),
                             "pUp": sum(1 for r in sel if r["cl"] > 0) / len(sel) * 100,
                             "pGap": sum(1 for r in sel if r["gap"] > 0) / len(sel) * 100,
                             "avg": sum(r["cl"] for r in sel) / len(sel) * 100})
        cur_top = now_us.get(top["sym"])
        # 갭 상승일 장중 흐름: 시가에 따라붙으면 손해인지
        gu = [r["intra"] for r in rows if r["gap"] > .005]
        intra = {"n": len(gu), "avg": (sum(gu) / len(gu) * 100) if gu else None,
                 "fadePct": (sum(1 for v in gu if v < 0) / len(gu) * 100) if gu else None}

        today = None
        if target in K.c and kprev:
            today = {"ret": (K.c[target] / K.c[kprev[-1]] - 1) * 100,
                     "gap": (K.o[target] / K.c[kprev[-1]] - 1) * 100}
        skill = oos["skill"]
        grade = "A" if skill >= 4 and oos["acc"] >= 56 else "B" if skill >= 1 else "C"
        if young:
            grade = "N"
        return {
            "code": code, "name": KR_NAME.get(code, code), "themes": KR_THEME.get(code, []),
            "pUp": p_up * 100, "pGap": p_gap * 100, "pUpNoFut": sigmoid(predict(M_up, x0)) * 100,
            "expRet": predict(L_cl, x), "expGap": predict(L_gap, x),
            "drivers": [dict(d, ret=(now_us.get(d["sym"], 0) * 100)) for d in drivers],
            "themeChecks": [c for c in cand if c["prior"]][:6],
            "contrib": contrib, "oos": oos, "grade": grade, "cond": cond,
            "condNow": cur_top * 100 if cur_top is not None else None,
            "intraday": intra, "today": today, "n": len(rows), "lastClose": K.c[kprev[-1]] if kprev else None,
            "decoupled": [{"sym": c["sym"], "name": c["name"], "corr": c["corr"], "recent": c["recent"]}
                          for c in cand if c["decoupled"]][:4],
            "_oos": oos_samples, "young": {"n": n_rows} if young else None,
        }

    # 신규 상장 종목: 한국 장에서 가장 같이 움직인 기존 종목(대리 종목)의 확률을 빌려 섞는다
    def _proxy_blend(self, st, K, base_stocks, target):
        ser = K[st["code"]]
        n = st["n"]
        best = None
        mine = [d for d in ser.dates if d < target][1:]
        for b in base_stocks:
            bs = K.get(b["code"])
            if not bs or b["code"] == st["code"]:
                continue
            xs, ys = [], []
            for d in mine[-120:]:
                rb, ra = bs.ret(d), ser.ret(d)
                if rb is not None and ra is not None:
                    xs.append(ra)
                    ys.append(rb)
            r, _, _ = corr_beta(xs, ys)
            if len(xs) >= 20 and (best is None or r > best[0]):
                best = (r, b, len(xs))
        if not best:
            return None
        r, b, m = best
        w = n / (n + MIN_ROWS) if not st.get("needProxy") else 0.0
        info = {"n": n, "w": w * 100, "proxy": {"code": b["code"], "name": b["name"], "corr": r, "days": m}}
        if st.get("needProxy"):
            kprev = [d for d in ser.dates if d < target]
            today = None
            if target in ser.c and kprev:
                today = {"ret": (ser.c[target] / ser.c[kprev[-1]] - 1) * 100, "gap": (ser.o[target] / ser.c[kprev[-1]] - 1) * 100}
            st = {"code": st["code"], "name": KR_NAME.get(st["code"], st["code"]), "themes": KR_THEME.get(st["code"], []),
                  "pUp": b["pUp"], "pGap": b["pGap"], "pUpNoFut": b["pUpNoFut"], "expRet": b["expRet"], "expGap": b["expGap"],
                  "drivers": b["drivers"], "themeChecks": [], "contrib": b["contrib"],
                  "oos": {"n": 0, "acc": None, "gapAcc": None, "naive": None, "brier": None, "skill": 0.0,
                          "hiN": 0, "hiAcc": None, "halfLife": None},
                  "grade": "N", "cond": [], "condNow": None, "intraday": {"n": 0, "avg": None, "fadePct": None},
                  "today": today, "n": n, "lastClose": ser.c[kprev[-1]] if kprev else None, "decoupled": [],
                  "_oos": {"up": [], "gap": [], "dates": []}}
        else:
            for k in ("pUp", "pGap", "pUpNoFut", "expRet", "expGap"):
                st[k] = w * st[k] + (1 - w) * b[k]
        st["young"] = info
        return st

    # ------------------------------------------------------------ 예측 기록 · 자기 교정
    def _log_path(self):
        return os.path.join(self.data_dir, "uslink_log_demo.json" if self.demo else "uslink_log.json")

    def _load_log(self):
        try:
            with open(self._log_path(), encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    @staticmethod
    def _outcome(ser, d):
        if not ser or d not in ser.c:
            return None
        pd = ser.last_before(d)
        if not pd:
            return None
        return (1 if ser.c[d] > ser.c[pd] else 0), (1 if ser.o[d] > ser.c[pd] else 0)

    def _live_samples(self, log, K, target):
        """채점 가능한 실전 사전예측 → 보정 자료. 교정 전(raw) 확률을 써야 순환이 생기지 않는다."""
        out = {}
        for d, ent in log.items():
            if d >= target:
                continue
            for c, v in ent.get("p", {}).items():
                if len(v) < 4:          # 예전 형식(교정 전 값 없음)은 건너뜀
                    continue
                o = self._outcome(K.get(c), d)
                if o:
                    out.setdefault(c, []).append((d, v[2] / 100, o[0], v[3] / 100, o[1]))
        return out

    def _calibrate(self, stocks, log, K, target):
        """자기 교정 ③: 표본 외 예측(최근 60일, 모든 종목)과 실전 사전예측 채점 결과로
        확률 보정 곡선(Platt)과 종목별 치우침(절편)을 학습해 오늘 확률에 적용한다.
        실전 기록은 가중 LIVE_W 배 (쌓일수록 실전 성적이 교정을 주도)."""
        LIVE_W = 3.0
        live = self._live_samples(log, K, target)
        S = {"up": [], "gap": []}
        per = {}
        days_up = {}
        for st in stocks:
            o = st["_oos"]
            for key in ("up", "gap"):
                S[key] += o[key]
                per.setdefault((st["code"], key), []).extend(o[key])
            for d, (p, y, _) in zip(o["dates"], o["up"]):
                days_up.setdefault(d, []).append((p, y, 1.0))
        n_live = 0
        for c, rows in live.items():
            for d, pu, yu, pg, yg in rows:
                S["up"].append((pu, yu, LIVE_W))
                S["gap"].append((pg, yg, LIVE_W))
                per.setdefault((c, "up"), []).append((pu, yu, LIVE_W))
                per.setdefault((c, "gap"), []).append((pg, yg, LIVE_W))
                days_up.setdefault(d, []).append((pu, yu, LIVE_W))
                n_live += 1
        if len(S["up"]) < 200:
            for st in stocks:
                st["pUpRaw"], st["pGapRaw"] = st["pUp"], st["pGap"]
            return {"on": False, "reason": "보정 자료 부족", "nOos": len(S["up"]), "nLive": n_live}

        # 정직한 평가: 날짜 기준 2-fold (짝수 날로 학습 → 홀수 날 채점, 반대도) — 같은 자료로 맞추고 채점하지 않음
        dates = sorted(days_up)
        folds = [set(dates[0::2]), set(dates[1::2])]
        before = after = tw = 0.0
        for k in (0, 1):
            fit = [x for d in dates if d in folds[k] for x in days_up[d]]
            ev = [x for d in dates if d in folds[1 - k] for x in days_up[d]]
            a, b = fit_platt(fit)
            for p, y, w in ev:
                before += w * (p - y) ** 2
                after += w * (sigmoid(a + b * logit(p)) - y) ** 2
                tw += w
        cv = {"before": before / tw, "after": after / tw, "gain": (1 - after / before) * 100 if before else 0}

        res = {"on": True, "nOos": len(S["up"]) - n_live, "nLive": n_live, "liveW": LIVE_W, "cv": cv}
        for key in ("up", "gap"):
            a, b = fit_platt(S[key])
            f = (lambda a_, b_: (lambda p: sigmoid(a_ + b_ * logit(p))))(a, b)
            res[key] = {"a": a, "b": b, "brierRaw": brier(S[key]), "brierCal": brier(S[key], f),
                        "relRaw": reliability(S[key]), "relCal": reliability(S[key], f)}
        # 교정 강도가 실제로 도움이 안 되면(2-fold 에서 악화) 보정 곡선은 끈다
        use_curve = cv["after"] <= cv["before"]
        res["curveUsed"] = use_curve
        moved = []
        for st in stocks:
            st["pUpRaw"], st["pGapRaw"] = st["pUp"], st["pGap"]
            for key, fld in (("up", "pUp"), ("gap", "pGap")):
                a, b = (res[key]["a"], res[key]["b"]) if use_curve else (0.0, 1.0)
                c = fit_offset(per.get((st["code"], key), []), a, b)
                st[fld] = sigmoid(a + b * logit(st[fld] / 100) + c) * 100
                if key == "up":
                    st["calibOffset"] = c
                    live_n = len(live.get(st["code"], []))
                    st["liveN"] = live_n
            if abs(st["pUp"] - st["pUpRaw"]) >= 3:
                moved.append({"code": st["code"], "name": st["name"], "raw": st["pUpRaw"], "cal": st["pUp"],
                              "offset": st["calibOffset"]})
        moved.sort(key=lambda m: -abs(m["cal"] - m["raw"]))
        res["moved"] = moved[:8]
        hl = {}
        for st in stocks:
            k = str(st["oos"].get("halfLife") or "균등")
            hl[k] = hl.get(k, 0) + 1
        res["halfLives"] = hl
        res["decoupled"] = sum(1 for st in stocks if st.get("decoupled"))
        return res

    def _log(self, log, target, sess, provisional, now, stocks, K):
        """사전 예측 저장(교정 후·교정 전 모두) + 실제 결과 채점"""
        ex_ante = (not provisional) and (self.demo or now.strftime("%Y%m%d") < target or now.hour < 9)
        if ex_ante and stocks:
            log[target] = {"session": sess, "at": now.strftime("%m-%d %H:%M"),
                           "p": {s["code"]: [round(s["pUp"], 1), round(s["pGap"], 1),
                                             round(s.get("pUpRaw", s["pUp"]), 1), round(s.get("pGapRaw", s["pGap"]), 1)]
                                 for s in stocks}}
            try:
                os.makedirs(self.data_dir, exist_ok=True)
                with open(self._log_path(), "w", encoding="utf-8") as f:
                    json.dump(log, f, ensure_ascii=False)
            except Exception:
                pass
        days, n, h, hg, top3n, top3h, hraw = [], 0, 0, 0, 0, 0, 0
        for d in sorted(log):
            if d > target:
                continue
            dn = dh = 0
            ranked = sorted(log[d]["p"].items(), key=lambda kv: -kv[1][0])
            for i, (c, v) in enumerate(ranked):
                o = self._outcome(K.get(c), d)
                if not o:
                    continue
                up, gup = o
                dn += 1
                dh += (v[0] > 50) == (up == 1)
                hg += (v[1] > 50) == (gup == 1)
                hraw += ((v[2] if len(v) > 2 else v[0]) > 50) == (up == 1)
                if i < 3:
                    top3n += 1
                    top3h += up
            if dn:
                n += dn
                h += dh
                days.append({"date": d, "n": dn, "acc": dh / dn * 100})
        return {"days": days[-20:], "n": n, "acc": (h / n * 100) if n else None,
                "accRaw": (hraw / n * 100) if n else None,
                "gapAcc": (hg / n * 100) if n else None,
                "top3Up": (top3h / top3n * 100) if top3n else None, "logged": len(log)}

    # 쌍 상세: 산점도 + 60일 이동 상관
    def pair(self, code, sym):
        U, K = self.src.fetch_all(["^GSPC", sym], [code])
        if sym not in U or code not in K:
            return {"ok": False, "error": "데이터 없음"}
        spx, us, kr = U["^GSPC"], U[sym], K[code]
        pts = []
        for i in range(1, len(kr.dates)):
            d = kr.dates[i]
            s = spx.last_before(d)
            r = us.ret(s) if s else None
            if r is None:
                continue
            pts.append([round(r * 100, 3), round((kr.c[d] / kr.c[kr.dates[i - 1]] - 1) * 100, 3),
                        round((kr.o[d] / kr.c[kr.dates[i - 1]] - 1) * 100, 3), d])
        pts = pts[-480:]
        roll = []
        for i in range(60, len(pts) + 1, 5):
            w = pts[i - 60:i]
            r, _, _ = corr_beta([p[0] for p in w], [p[1] for p in w])
            roll.append([w[-1][3], round(r, 3)])
        r, beta, t = corr_beta([p[0] for p in pts], [p[1] for p in pts])
        rg, bg, _ = corr_beta([p[0] for p in pts], [p[2] for p in pts])
        return {"ok": True, "code": code, "name": KR_NAME.get(code, code), "sym": sym,
                "usName": US_TICKERS.get(sym, (sym,))[0], "points": pts[-250:], "rolling": roll,
                "corr": r, "beta": beta, "t": t, "gapCorr": rg, "gapBeta": bg, "n": len(pts)}
