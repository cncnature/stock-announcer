#!/usr/bin/env python3
"""걷기(walk-forward) 검증 하네스 — uslink.py 엔진을 '과거의 매일 아침'에 돌려 보고 정직하게 채점한다.

표준 라이브러리만 쓴다. 엔진 수식은 건드리지 않고 Engine._stock() 을 그대로 호출한다.

무엇을 확인하나
  1. 시점 누설 시험  : 예측일 이후 자료를 잘라 내거나 망가뜨려도 예측값이 소수점까지 같아야 한다.
  2. 걷기 검증       : 과거 여러 날짜 T 에서 '그날 아침까지의 자료만으로' 예측 → 실제 결과와 비교.
                       기준선 = 직전 250거래일 상승 비율(많은 쪽을 고르는 단순 규칙).
  3. 신뢰구간        : 날짜 단위 이동 블록 부트스트랩(종목은 같은 날 함께 움직이므로 날짜가 독립 단위).
                       시험이 3개라 단측 유의수준 0.05/3 으로 보정.
  4. 무신호 대조     : 미국→한국 연동이 0인 가상 시장에서는 '실력 없음'이 나와야 한다.
  5. 등급 검증       : 엔진이 매기는 A/B 등급이 정말 다음날 적중률을 가르는가.
  6. 보류 구간표     : 확신이 낮은 날을 빼면 적중률이 오르는 대신 몇 %를 포기하는가 + 비용 뒤 수익.

가상(데모) 데이터 결과는 '엔진이 거짓 실력을 만들지 않는가/누설이 없는가'만 보여 준다.
실제 시장 실력은 --real (실데이터, 인터넷 필요) 로만 알 수 있다.

사용법
  python validation/walkforward.py --quick            # 1분 이내 스모크
  python validation/walkforward.py                    # 가상 데이터 전체 (신호 있음 + 무신호)
  python validation/walkforward.py --real             # 실데이터 (사용자 PC, 야후/네이버 접속 필요)
"""
import argparse
import json
import math
import os
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import uslink  # noqa: E402

ALPHA = 0.05 / 3          # 시험 3개(정확도 우위·Brier 이득·등급 분리) 보정한 단측 유의수준
BASE_WIN = 250            # 기준선: 직전 250거래일 상승 비율
BLOCK = 5                 # 부트스트랩 블록 길이(거래일)
BOOT = 2000
COST = 0.0027             # 왕복 비용 가정: 거래세 0.20%(코스닥 기준 상한) + 수수료 0.015%×2 + 슬리피지 약 0.04%
THRESHOLDS = (0.0, 0.05, 0.10, 0.15, 0.20)

# ---------------------------------------------------------------- 데이터 준비
_G = {}


def build_demo(seed, link):
    src = uslink.DemoSource(seed=seed, link=link)
    codes = [c for c, _, _ in uslink.KR_UNIVERSE]
    us_syms = list(uslink.US_TICKERS) + list(uslink.MARKET)
    U, K = src.fetch_all(us_syms, codes)
    return src, U, K


def _init_worker(seed, link, ncodes):
    src, U, K = build_demo(seed, link)
    _set(src, U, K, ncodes)


def _set(src, U, K, ncodes=None):
    _G["eng"] = uslink.Engine(src, "", demo=True)
    _G["U"] = U
    codes = list(K)
    _G["K"] = {c: K[c] for c in (codes[:ncodes] if ncodes else codes)}


def trunc(ser, before):
    """before(YYYYMMDD) 이전 자료만 남긴 새 Series"""
    return uslink.Series([(d, ser.o[d], ser.c[d]) for d in ser.dates if d < before], ser.meta)


def poison(ser, frm, k=3.0):
    """frm 이후 값을 k 배로 망가뜨린 새 Series (과거는 그대로)"""
    return uslink.Series([(d, ser.o[d] * (k if d >= frm else 1), ser.c[d] * (k if d >= frm else 1)) for d in ser.dates],
                         ser.meta)


# ---------------------------------------------------------------- 한 날짜·한 종목
def ols(X, y):
    """최소제곱 (정규방정식, 가우스 소거). X 의 첫 열은 상수항 1."""
    k = len(X[0])
    A = [[sum(r[i] * r[j] for r in X) + (1e-9 if i == j else 0.0) for j in range(k)] for i in range(k)]
    b = [sum(r[i] * v for r, v in zip(X, y)) for i in range(k)]
    for c in range(k):
        m = max(range(c, k), key=lambda r: abs(A[r][c]))
        A[c], A[m], b[c], b[m] = A[m], A[c], b[m], b[c]
        for r in range(c + 1, k):
            f_ = A[r][c] / A[c][c]
            for j in range(c, k):
                A[r][j] -= f_ * A[c][j]
            b[r] -= f_ * b[c]
    w = [0.0] * k
    for c in range(k - 1, -1, -1):
        w[c] = (b[c] - sum(A[c][j] * w[j] for j in range(c + 1, k))) / A[c][c]
    return w


def beta_baselines(Kt, Ut, sess, win=250):
    """종목별 단순 베타 기준선(그날 아침까지의 자료만 사용). 반환: 갭·종가 수익률 예측(%)
       1요인 = 어젯밤 S&P 등락만, 2요인 = S&P + 필라델피아 반도체지수. 직전 win 거래일 최소제곱."""
    spx, sox = Ut.get("^GSPC"), Ut.get("^SOX")
    if not spx or not sox or not sess:
        return None
    kd = Kt.dates
    rows = []
    for i in range(max(1, len(kd) - win), len(kd)):
        d, pv = kd[i], kd[i - 1]
        ss = spx.last_before(d)
        a = spx.ret(ss) if ss else None
        b = sox.ret(ss) if ss else None
        o = Kt.o.get(d) or 0
        if a is None or b is None or not o or not Kt.c.get(pv):
            continue
        rows.append((a, b, (o / Kt.c[pv] - 1) * 100, (Kt.c[d] / Kt.c[pv] - 1) * 100))
    if len(rows) < 60:
        return None
    aT, bT = spx.ret(sess), sox.ret(sess)
    if aT is None or bT is None:
        return None
    out = {"sox": bT}
    for nm, col in (("g", 2), ("r", 3)):
        y = [r[col] for r in rows]
        w1 = ols([[1.0, r[0]] for r in rows], y)
        w2 = ols([[1.0, r[0], r[1]] for r in rows], y)
        out["b1" + nm] = w1[0] + w1[1] * aT
        out["b2" + nm] = w2[0] + w2[1] * aT + w2[2] * bT
    return out


def predict_one(eng, code, K, Ut, T, U):
    """T(한국 거래일) 아침까지의 자료로 예측하고 실제 결과를 붙여 돌려준다. 계산 불가면 None.
    엔진에는 항상 'T 이전 자료만 잘라 낸 것'(Kt, Ut)을 넘긴다 = 실제 운영 때와 같은 조건.
    (엔진의 신규 상장 판정이 len(K.dates) 를 쓰므로 미래가 섞인 자료를 넘기면 학습 행 수가 달라진다.)
    실제 결과(y)와 기준선만 전체 자료(K, U)에서 읽는다."""
    kd = K.dates
    if T not in K.c:
        return None
    i = kd.index(T)
    if i < 3:
        return None
    prev = kd[i - 1]
    sess = U["^GSPC"].last_before(T)
    Kt = trunc(K, T)
    st = eng._stock(code, Kt, Ut, T, sess, 0.0, False)
    if not st or st.get("needProxy") or st.get("young"):
        return None
    bb = beta_baselines(Kt, Ut, sess) or {}
    hist = [K.c[kd[j]] / K.c[kd[j - 1]] - 1 for j in range(max(1, i - BASE_WIN), i)]
    bp = sum(1 for r in hist if r > 0) / len(hist) if hist else 0.5
    o = K.o.get(T) or 0
    sp = Ut["^GSPC"].ret(sess) if sess else None      # 어젯밤 S&P500 등락 (잘린 자료에서 읽음)
    return {"T": T, "code": code, "p": st["pUp"] / 100, "pg": st["pGap"] / 100, "bp": bp,
            "y": 1 if K.c[T] / K.c[prev] - 1 > 0 else 0,
            "yg": 1 if (o / K.c[prev] - 1 > 0) else 0,
            "gapr": (o / K.c[prev] - 1) if o else 0.0, "ret": K.c[T] / K.c[prev] - 1,
            "intra": (K.c[T] / o - 1) if o else 0.0, "grade": st["grade"], "n": st["n"],
            "sp": sp, "skill": st["oos"]["skill"], "oacc": st["oos"]["acc"],
            "go": bool(o), "eg": st["expGap"], "er": st["expRet"], "semi": "semi" in uslink.KR_THEME.get(code, []),
            "sox": bb.get("sox"), "b1g": bb.get("b1g"), "b1r": bb.get("b1r"), "b2g": bb.get("b2g"), "b2r": bb.get("b2r")}


def task(T):
    eng, K, U = _G["eng"], _G["K"], _G["U"]
    Ut = {s: trunc(v, T) for s, v in U.items()}
    out = []
    for c, ser in K.items():
        try:
            r = predict_one(eng, c, ser, Ut, T, U)
        except Exception as e:  # noqa
            r = None
            out.append({"err": f"{c} {T}: {e}"})
        if r:
            out.append(r)
    return out


# ---------------------------------------------------------------- 시점 누설 시험
PIT_KEYS = ("pUp", "pGap", "pUpNoFut", "expRet", "expGap", "grade", "n", "lastClose")


def with_future(ser, T, k, factor=3.0):
    """T 이전 자료 + (T 이후 처음 k 개 날짜를 factor 배로 오염시킨 행). k 는 len(K.dates)<500 판정이 바뀌지 않게 잡는다."""
    rows = [(d, ser.o[d], ser.c[d]) for d in ser.dates if d < T]
    rows += [(d, ser.o[d] * factor, ser.c[d] * factor) for d in ser.dates if d >= T][:k]
    return uslink.Series(rows, ser.meta)


def pit_check(eng, K, U, targets, codes):
    """(1) 예측일 이후 값을 3배로 오염시켜도 예측이 소수점까지 같은가 (진짜 누설 시험)
    (2) 참고: 전체 자료를 그대로 넘기면 달라지는가 (엔진의 len(K.dates)<500 규칙 때문 — 운영에선 미래가 없어 무해)"""
    bad, n, full_diff, full_n = [], 0, 0, 0
    for T in targets:
        sess = U["^GSPC"].last_before(T)
        Ut = {s: trunc(v, T) for s, v in U.items()}
        Up = {s: poison(v, T) for s, v in U.items()}           # 미국 쪽은 길이 규칙이 없으므로 전부 오염
        for c in codes:
            ser = K[c]
            Kt = trunc(ser, T)
            base = eng._stock(c, Kt, Ut, T, sess, 0.0, False)
            if not base or base.get("needProxy"):
                continue
            ln = len(Kt.dates)
            k = 5 if ln >= 500 else max(0, min(5, 499 - ln))
            other = eng._stock(c, with_future(ser, T, k), Up, T, sess, 0.0, False)
            n += 1
            for key in PIT_KEYS:
                if base[key] != other[key]:
                    bad.append(f"{c} {T}: {key} {base[key]} != {other[key]}")
            for key in ("acc", "brier", "skill", "gapAcc"):
                if base["oos"][key] != other["oos"][key]:
                    bad.append(f"{c} {T}: oos.{key} 다름")
            full = eng._stock(c, ser, U, T, sess, 0.0, False)
            full_n += 1
            if full and any(full[key] != base[key] for key in ("pUp", "n")):
                full_diff += 1
    return {"checked": n, "mismatch": len(bad), "detail": bad[:10], "fullDiff": full_diff, "fullN": full_n}


# ---------------------------------------------------------------- 통계
def block_boot_lower(series, rnd, alpha=ALPHA):
    """날짜별 값 series 의 평균에 대한 이동 블록 부트스트랩. (평균, 단측 하한, 단측 상한)"""
    n = len(series)
    if n < 2 * BLOCK:
        return None
    means = []
    nb = math.ceil(n / BLOCK)
    for _ in range(BOOT):
        s = 0.0
        cnt = 0
        for _b in range(nb):
            st = rnd.randrange(0, n - BLOCK + 1)
            seg = series[st:st + BLOCK]
            s += sum(seg)
            cnt += len(seg)
        means.append(s / cnt)
    means.sort()
    lo = means[int(alpha * BOOT)]
    hi = means[min(BOOT - 1, int((1 - alpha) * BOOT))]
    return {"mean": sum(series) / n, "lo": lo, "hi": hi, "n": n}


def mean(xs):
    return sum(xs) / len(xs) if xs else None


def block_boot_pooled(units, rnd, alpha):
    """units: 날짜별 (그룹1 적중 합, 그룹1 건수, 그룹2 적중 합, 그룹2 건수). 날짜를 블록으로 다시 뽑아
    '그룹1 적중률 − 그룹2 적중률'(건수 가중)의 분포를 만든다. 날짜별 차이의 평균보다 작은 묶음의 잡음에 덜 흔들린다."""
    n = len(units)
    if n < 2 * BLOCK:
        return None
    tot = [sum(u[i] for u in units) for i in range(4)]
    if tot[1] == 0 or tot[3] == 0:
        return None
    stats = []
    nb = math.ceil(n / BLOCK)
    for _ in range(BOOT):
        acc = [0, 0, 0, 0]
        for _b in range(nb):
            st = rnd.randrange(0, n - BLOCK + 1)
            for u in units[st:st + BLOCK]:
                for i in range(4):
                    acc[i] += u[i]
        if acc[1] and acc[3]:
            stats.append((acc[0] / acc[1] - acc[2] / acc[3]) * 100)
    if len(stats) < BOOT // 2:
        return None
    stats.sort()
    k = len(stats)
    return {"mean": (tot[0] / tot[1] - tot[2] / tot[3]) * 100, "lo": stats[int(alpha * k)],
            "hi": stats[min(k - 1, int((1 - alpha) * k))], "n": n}


def sep_test(by_d, pred, rnd, alpha):
    """pred(r) 가 True 인 묶음과 False 인 묶음의 적중률 차이. pred 가 None 이면 그 관측은 제외. 날짜 단위 블록 부트스트랩."""
    units, n1, n2, s1, s2 = [], 0, 0, 0.0, 0.0
    for d in sorted(by_d):
        u = [0.0, 0, 0.0, 0]
        for r in by_d[d]:
            v = pred(r)
            if v is None:
                continue
            h = 1.0 if (r["p"] > .5) == (r["y"] == 1) else 0.0
            if v:
                u[0] += h
                u[1] += 1
            else:
                u[2] += h
                u[3] += 1
        units.append(tuple(u))
        s1, n1, s2, n2 = s1 + u[0], n1 + u[1], s2 + u[2], n2 + u[3]
    return {"share": n1 / max(1, n1 + n2) * 100, "acc1": s1 / n1 * 100 if n1 else None,
            "acc2": s2 / n2 * 100 if n2 else None, "n1": n1, "n2": n2,
            "test": block_boot_pooled(units, rnd, alpha)}


# 규칙 비교의 단측 유의수준. 잡음만 있는 합성 기록 300회로 점검했을 때 명목 0.0125 는 실제 거짓 양성이 약 3% 였다
# (예측일 60일·작은 묶음에서 백분위 부트스트랩이 느슨함). 더 엄격한 값으로 보정해 둔다.
RULE_ALPHA = 0.004

RULES = (
    ("엔진 등급 A·B  vs  C", lambda r: (r["grade"] in ("A", "B")) if r["grade"] in ("A", "B", "C") else None),
    ("엔진 표본 외 Brier 이득 > 0  vs  ≤ 0", lambda r: r["skill"] > 0),
    ("확신도 |p−0.5| ≥ 0.10  vs  미만", lambda r: abs(r["p"] - .5) >= .10),
    ("종목 자체 최근 적중률(직전 20회) ≥ 55%  vs  미만", lambda r: None if r.get("trk") is None else r["trk"] >= .55),
)


def analyse(recs):
    by_d = {}
    for r in recs:
        by_d.setdefault(r["T"], []).append(r)
    dates = sorted(by_d)
    hit = lambda p, y, thr=.5: (p > thr) == (y == 1)  # noqa: E731
    # 종목별 '직전 예측들의 적중률' — 같은 종목의 이전 예측일 결과만 사용(그 결과는 이미 알려진 값)
    hist = {}
    for r in sorted(recs, key=lambda r: r["T"]):
        h = hist.setdefault(r["code"], [])
        r["trk"] = (sum(h[-20:]) / len(h[-20:])) if len(h) >= 8 else None
        h.append(1.0 if hit(r["p"], r["y"]) else 0.0)
    acc_diff, brier_gain, grade_sep, spx_diff = [], [], [], []
    for d in dates:
        rs = by_d[d]
        m = mean([1.0 if hit(r["p"], r["y"]) else 0.0 for r in rs])
        b = mean([1.0 if (r["bp"] >= .5) == (r["y"] == 1) else 0.0 for r in rs])
        acc_diff.append((m - b) * 100)
        bm = mean([(r["p"] - r["y"]) ** 2 for r in rs])
        bb = mean([(r["bp"] - r["y"]) ** 2 for r in rs])
        brier_gain.append((1 - bm / bb) * 100 if bb else 0.0)
        ab = [1.0 if hit(r["p"], r["y"]) else 0.0 for r in rs if r["grade"] in ("A", "B")]
        cc = [1.0 if hit(r["p"], r["y"]) else 0.0 for r in rs if r["grade"] == "C"]
        if ab and cc:
            grade_sep.append((mean(ab) - mean(cc)) * 100)
        sp = [r for r in rs if r.get("sp") is not None]
        if sp:
            ms = mean([1.0 if hit(r["p"], r["y"]) else 0.0 for r in sp])
            bs = mean([1.0 if (r["sp"] > 0) == (r["y"] == 1) else 0.0 for r in sp])   # 'S&P 가 올랐으면 오른다' 단독 규칙
            spx_diff.append((ms - bs) * 100)
    rnd = random.Random(20261221)
    spx_acc = [1.0 if (r["sp"] > 0) == (r["y"] == 1) else 0.0 for r in recs if r.get("sp") is not None]
    up_share = mean([r["y"] for r in recs]) * 100
    out = {"nDates": len(dates), "nObs": len(recs), "upShare": up_share,
           "acc": mean([1.0 if hit(r["p"], r["y"]) else 0.0 for r in recs]) * 100,
           "accBase": mean([1.0 if (r["bp"] >= .5) == (r["y"] == 1) else 0.0 for r in recs]) * 100,
           "accSpx": mean(spx_acc) * 100 if spx_acc else None,
           "gapAcc": mean([1.0 if hit(r["pg"], r["yg"]) else 0.0 for r in recs]) * 100,
           "tests": {
               "accLift": block_boot_lower(acc_diff, rnd),
               "brierGain": block_boot_lower(brier_gain, rnd),
               "gradeSep": block_boot_lower(grade_sep, rnd),
               "accVsSpx": block_boot_lower(spx_diff, rnd, 0.05 / 4)}}
    g = {}
    for r in recs:
        g.setdefault(r["grade"], []).append(r)
    out["grades"] = {k: {"n": len(v), "share": len(v) / len(recs) * 100,
                         "acc": mean([1.0 if hit(r["p"], r["y"]) else 0.0 for r in v]) * 100} for k, v in sorted(g.items())}
    out["rules"] = [dict(name=nm, **sep_test(by_d, fn, rnd, RULE_ALPHA)) for nm, fn in RULES]
    rows = []
    a_net = 0.05 / len(THRESHOLDS)
    dec = lambda g: ({"gap": mean([r["gapr"] for r in g]) * 100, "intra": mean([r["intra"] for r in g]) * 100,  # noqa: E731
                      "ret": mean([r["ret"] for r in g]) * 100} if g else None)
    for t in THRESHOLDS:
        sel = [r for r in recs if abs(r["p"] - .5) >= t]
        if not sel:
            continue
        longs = [r for r in sel if r["p"] > .5 + t]
        shorts = [r for r in sel if r["p"] < .5 - t]

        def net_series(side):
            ser = []
            for d in dates:
                gg = [r["intra"] for r in by_d[d] if (r["p"] > .5 + t if side > 0 else r["p"] < .5 - t)]
                if gg:
                    ser.append((side * mean(gg) - COST) * 100)
            return ser
        nl, ns = block_boot_lower(net_series(1), rnd, a_net), block_boot_lower(net_series(-1), rnd, a_net)
        rows.append({"t": t, "cover": len(sel) / len(recs) * 100,
                     "acc": mean([1.0 if hit(r["p"], r["y"]) else 0.0 for r in sel]) * 100,
                     "base": mean([1.0 if (r["bp"] >= .5) == (r["y"] == 1) else 0.0 for r in sel]) * 100,
                     "nLong": len(longs),
                     "gross": mean([r["intra"] for r in longs]) * 100 if longs else None,
                     "net": nl["mean"] if nl else ((mean([r["intra"] for r in longs]) - COST) * 100 if longs else None),
                     "netLo": nl["lo"] if nl else None,
                     "nShort": len(shorts), "shortNet": ns["mean"] if ns else None, "shortLo": ns["lo"] if ns else None,
                     "longDec": dec(longs), "shortDec": dec(shorts)})
    out["abstain"] = rows
    out["mag"] = analyse_mag(recs)
    return out


def boot_units(units, rnd, alpha, stat):
    """날짜별 합계 튜플 units → 블록 부트스트랩. stat(합계 튜플) → 값(또는 None). (평균, 단측 하한, 상한)"""
    n = len(units)
    if n < 2 * BLOCK:
        return None
    k = len(units[0])
    tot = tuple(sum(u[i] for u in units) for i in range(k))
    m = stat(tot)
    if m is None:
        return None
    vals = []
    nb = math.ceil(n / BLOCK)
    for _ in range(BOOT):
        acc = [0.0] * k
        for _b in range(nb):
            st_ = rnd.randrange(0, n - BLOCK + 1)
            for u in units[st_:st_ + BLOCK]:
                for i in range(k):
                    acc[i] += u[i]
        v = stat(tuple(acc))
        if v is not None:
            vals.append(v)
    if len(vals) < BOOT // 2:
        return None
    vals.sort()
    q = len(vals)
    return {"mean": m, "lo": vals[int(alpha * q)], "hi": vals[min(q - 1, int((1 - alpha) * q))], "n": n}


MAG_ALPHA = 0.05 / 4
SUB_ALPHA = 0.05 / 3


def skill_vs(recs, tgt, base, rnd, alpha):
    """tgt: 'g'(갭) 또는 'r'(종가). 엔진 예측오차가 기준선(base='1'|'2')보다 작은지: 1 − 엔진오차/기준선오차 (%).
       MSE(제곱오차)와 MAE(절대오차) 두 가지. 날짜 단위 블록 부트스트랩."""
    ek, bk, ak = ("eg" if tgt == "g" else "er"), "b" + base + tgt, ("gapr" if tgt == "g" else "ret")
    by_d = {}
    for r in recs:
        if r.get(bk) is None or (tgt == "g" and not r["go"]):
            continue
        by_d.setdefault(r["T"], []).append(r)
    mse, mae = [], []
    for d in sorted(by_d):
        e2 = b2 = e1 = b1 = 0.0
        for r in by_d[d]:
            act = r[ak] * 100
            ee, be = r[ek] - act, r[bk] - act
            e2, b2, e1, b1 = e2 + ee * ee, b2 + be * be, e1 + abs(ee), b1 + abs(be)
        mse.append((e2, b2))
        mae.append((e1, b1))
    st = lambda t: (1 - t[0] / t[1]) * 100 if t[1] else None  # noqa: E731
    return {"mse": boot_units(mse, rnd, alpha, st), "mae": boot_units(mae, rnd, alpha, st),
            "nObs": sum(len(v) for v in by_d.values())}


def corr(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else None


def analyse_mag(recs):
    rnd = random.Random(20261222)
    out = {"main": [], "corr": {}, "subsets": [], "control": {}}
    have = [r for r in recs if r.get("b2g") is not None]
    if not have:
        return None
    for tgt, nm in (("g", "갭(전일 종가→시가)"), ("r", "종가(전일 종가→종가)")):
        for base, bn in (("1", "S&P 1요인 베타"), ("2", "S&P+반도체지수 2요인 베타")):
            out["main"].append({"target": nm, "base": bn, **skill_vs(have, tgt, base, rnd, MAG_ALPHA)})
        ak = "gapr" if tgt == "g" else "ret"
        sel = [r for r in have if (tgt == "r" or r["go"])]
        out["corr"][nm] = {"엔진": corr([r["eg" if tgt == "g" else "er"] for r in sel], [r[ak] * 100 for r in sel]),
                           "1요인": corr([r["b1" + tgt] for r in sel], [r[ak] * 100 for r in sel]),
                           "2요인": corr([r["b2" + tgt] for r in sel], [r[ak] * 100 for r in sel])}
    subs = (("전체", lambda r: True),
            ("반도체지수가 크게 움직인 날 (|SOX| ≥ 2%)", lambda r: r["sox"] is not None and abs(r["sox"]) >= .02),
            ("반도체 종목 × 반도체지수 큰 날", lambda r: r["semi"] and r["sox"] is not None and abs(r["sox"]) >= .02),
            ("S&P 가 크게 움직인 날 (|S&P| ≥ 1%)", lambda r: r.get("sp") is not None and abs(r["sp"]) >= .01),
            ("S&P 가 조용한 날 (|S&P| < 0.5%)", lambda r: r.get("sp") is not None and abs(r["sp"]) < .005))
    for nm, fn in subs:
        sub = [r for r in have if fn(r)]
        dts = len({r["T"] for r in sub})
        row = {"name": nm, "nDates": dts, "nObs": len(sub)}
        if dts >= 2 * BLOCK:
            row["vs2"] = skill_vs(sub, "g", "2", rnd, SUB_ALPHA)
            row["vs1"] = skill_vs(sub, "g", "1", rnd, SUB_ALPHA)
        out["subsets"].append(row)
    # --- ③ S&P 효과를 통제한 확신도·불일치 시험
    by_d = {}
    for r in recs:
        if r.get("sp") is not None:
            by_d.setdefault(r["T"], []).append(r)
    strata = (("|S&P| < 0.5%", lambda v: v < .005), ("0.5% ≤ |S&P| < 1%", lambda v: .005 <= v < .01), ("|S&P| ≥ 1%", lambda v: v >= .01))
    out["control"]["strata"] = []
    for nm, fn in strata:
        sub = {d: [r for r in rs if fn(abs(r["sp"]))] for d, rs in by_d.items()}
        sub = {d: v for d, v in sub.items() if v}
        t = sep_test(sub, lambda r: abs(r["p"] - .5) >= .10, rnd, RULE_ALPHA)
        out["control"]["strata"].append({"name": nm, "nObs": sum(len(v) for v in sub.values()), **t})
    units, wins, tot = [], 0, 0
    for d in sorted(by_d):
        w = n = 0
        for r in by_d[d]:
            if r["sp"] == 0 or abs(r["p"] - .5) < 1e-9:
                continue
            if (r["p"] > .5) != (r["sp"] > 0):                       # 엔진이 'S&P 규칙'과 다르게 예측한 경우만
                n += 1
                w += 1 if (r["p"] > .5) == (r["y"] == 1) else 0
        units.append((float(w), float(n)))
        wins, tot = wins + w, tot + n
    st = lambda t: (t[0] / t[1] - .5) * 100 if t[1] else None  # noqa: E731
    out["control"]["disagree"] = {"n": tot, "winRate": wins / tot * 100 if tot else None,
                                  "test": boot_units(units, rnd, RULE_ALPHA, st)}
    return out


def verdict(a, expect_signal):
    t = a["tests"]
    res = {}
    for k in ("accLift", "brierGain"):
        v = t[k]
        res[k] = None if v is None else (v["lo"] > 0)
    v = t["gradeSep"]
    res["gradeSep"] = None if v is None else (v["lo"] > 0)
    fa = a["grades"].get("A", {}).get("share", 0) + a["grades"].get("B", {}).get("share", 0)
    res["abShare"] = fa
    if expect_signal:
        res["pass"] = bool(res["accLift"] and res["brierGain"])
    else:
        res["pass"] = (not res["accLift"]) and (not res["brierGain"])   # 무신호 시장: 통과 = 실력이 '없다'고 나옴
    return res


# ---------------------------------------------------------------- 실행
def pick_targets(K, n, step):
    ds = sorted(set.intersection(*[set(s.dates) for s in K.values()]))
    ds = ds[-n:]
    return ds[::step]


def run_world(label, seed, link, args, real_ctx=None):
    t0 = time.time()
    if real_ctx:
        src, U, K = real_ctx
        _set(src, U, K, args.stocks)
        targets = pick_targets(_G["K"], args.days, args.step)
        recs = []
        for T in targets:
            recs += task(T)
    else:
        src, U, K = build_demo(seed, link)
        _set(src, U, K, args.stocks)
        targets = pick_targets(_G["K"], args.days, args.step)
        with ProcessPoolExecutor(max_workers=args.workers, initializer=_init_worker,
                                 initargs=(seed, link, args.stocks)) as ex:
            recs = [r for part in ex.map(task, targets) for r in part]
    errs = [r["err"] for r in recs if "err" in r]
    recs = [r for r in recs if "err" not in r]
    pit_t = sorted({targets[0], targets[len(targets) // 2], targets[-1]})
    pit = pit_check(_G["eng"], _G["K"], _G["U"], pit_t, list(_G["K"])[:3])
    a = analyse(recs)
    a.update({"label": label, "link": link, "seed": seed, "targets": [targets[0], targets[-1]], "pit": pit,
              "errors": errs[:5], "sec": round(time.time() - t0, 1)})
    return a


def f(v, d=2, sign=False):
    if v is None:
        return "n/a"
    return f"{v:+.{d}f}" if sign else f"{v:.{d}f}"


def render(results, args):
    L = []
    L.append("# 걷기 검증 결과 (자동 생성)\n")
    L.append(f"- 실행: `python validation/walkforward.py {'--real' if args.real else ''}{' --quick' if args.quick else ''}`")
    L.append(f"- 기준선: 직전 {BASE_WIN}거래일 상승 비율로 많은 쪽을 고르는 규칙 / 신뢰구간: 날짜 단위 이동 블록({BLOCK}일) 부트스트랩 {BOOT}회, 단측 유의수준 0.05/3")
    L.append(f"- 비용 가정(왕복): {COST * 100:.2f}% (거래세 0.20% + 수수료 0.015%×2 + 슬리피지 약 0.04%)\n")
    if not args.real:
        L.append("> **주의: 가상 데이터 결과입니다.** 엔진이 없는 실력을 만들지 않는지, 시점 누설이 없는지만 보여 줍니다. 실제 시장 실력은 `--real` 로만 알 수 있습니다.\n")
    for a in results:
        sig = a["link"] != 0.0 or args.real
        v = verdict(a, sig)
        L.append(f"## {a['label']}\n")
        L.append(f"예측일 {a['nDates']}일 × 종목 → 관측 {a['nObs']}건 ({a['targets'][0]}~{a['targets'][1]}), 소요 {a['sec']}초\n")
        L.append(f"**시점 누설 시험**(예측일 이후 값을 3배로 오염): {a['pit']['checked']}건 비교, 불일치 {a['pit']['mismatch']}건 → {'통과' if a['pit']['mismatch'] == 0 else '실패'}")
        for d in a["pit"]["detail"]:
            L.append(f"  - {d}")
        L.append(f"  - 참고: 미래가 섞인 전체 자료를 그대로 넘겼을 때 결과가 달라진 건수 {a['pit']['fullDiff']}/{a['pit']['fullN']}. 엔진의 신규 상장 판정(기록 500일 미만이면 처음 5일 제외)이 전체 기록 길이를 쓰기 때문입니다. 운영에서는 미래 자료가 없어 무해하지만 백테스트에서는 이 하네스처럼 잘라서 넘겨야 합니다.")
        L.append("")
        L.append(f"방향 적중률 {f(a['acc'])}% / 기준선 {f(a['accBase'])}% / S&P 단독 규칙 {f(a.get('accSpx'))}% / 시가 갭 방향 {f(a['gapAcc'])}% (이 기간 실제 상승일 비율 {f(a.get('upShare'), 1)}%)\n")
        L.append("| 시험 | 평균 | 단측 하한(보정) | 판정 |\n|---|---|---|---|")
        names = {"accLift": "적중률 − 기준선(직전 250일 다수 방향) (%p)", "brierGain": "Brier 이득 (%)", "gradeSep": "A·B 등급 − C 등급 적중률 (%p)",
                 "accVsSpx": "적중률 − S&P 단독 규칙(어젯밤 S&P 가 오르면 오른다) (%p, 보정 0.05/4)"}
        for k in ("accLift", "accVsSpx", "brierGain", "gradeSep"):
            t = a["tests"].get(k)
            if t is None:
                L.append(f"| {names[k]} | n/a | n/a | 표본 부족 |")
            else:
                L.append(f"| {names[k]} | {f(t['mean'], 2, True)} | {f(t['lo'], 2, True)} | {'하한 > 0 (실력 있음)' if t['lo'] > 0 else '하한 ≤ 0 (실력 입증 못함)'} |")
        L.append("")
        L.append("| 등급 | 비중 % | 적중률 % |\n|---|---|---|")
        for k, g in a["grades"].items():
            L.append(f"| {k} | {f(g['share'], 1)} | {f(g['acc'])} |")
        L.append("")
        L.append("**① 확신 컷별: 보류 비율·적중률·비용 뒤 시가→종가 수익** (비용 뒤 하한 = 날짜 단위 부트스트랩, 컷 5개 보정 단측 0.01)\n")
        L.append("| 확신 컷(\\|p−0.5\\|≥) | 판단 비율 % (나머지 보류) | 적중률 % | 같은 날 기준선 % | 매수 건수 | 비용 뒤 평균 % | 비용 뒤 하한 % | 판정 |\n|---|---|---|---|---|---|---|---|")
        for r in a["abstain"]:
            ok = "하한>0" if (r["netLo"] is not None and r["netLo"] > 0) else "입증 못함"
            L.append(f"| {r['t']:.2f} | {f(r['cover'], 1)} | {f(r['acc'])} | {f(r['base'])} | {r['nLong']} | {f(r['net'], 3, True)} | {f(r['netLo'], 3, True)} | {ok} |")
        L.append("")
        L.append("**② 갭(전일 종가→시가)과 장중(시가→종가) 분해** — 신호가 어디에 있는지. 매수 = 확률이 컷 이상으로 높은 묶음, 매도(이론) = 확률이 컷 이상으로 낮은 묶음\n")
        L.append("| 컷 | 묶음 | 건수 | 갭 평균 % | 장중 평균 % | 종가 기준 평균 % | 비용 뒤 평균 % | 비용 뒤 하한 % |\n|---|---|---|---|---|---|---|---|")
        for r in a["abstain"]:
            for nm, dd, n, net, lo in (("매수", r["longDec"], r["nLong"], r["net"], r["netLo"]),
                                      ("매도(이론)", r["shortDec"], r["nShort"], r["shortNet"], r["shortLo"])):
                if dd:
                    L.append(f"| {r['t']:.2f} | {nm} | {n} | {f(dd['gap'], 3, True)} | {f(dd['intra'], 3, True)} | {f(dd['ret'], 3, True)} | {f(net, 3, True)} | {f(lo, 3, True)} |")
        L.append("\n> 갭 평균이 크고 장중 평균이 0 이하라면 신호가 시가에 이미 반영된 것입니다. 시가에 사는 전략은 이미 오른 가격에 사는 셈입니다. 국내 개인의 공매도는 제한적이므로 '매도(이론)'은 비용 포함 참고치일 뿐입니다.\n")
        L.append("**③ 등급·신뢰 규칙 비교** — 어떤 규칙이 실제로 '맞히는 날'과 '못 맞히는 날'을 가르는가 (날짜 단위 블록 부트스트랩, 규칙 4개를 함께 보며 모의 점검으로 보정한 단측 0.004)\n")
        L.append("| 규칙 | 앞 묶음 비중 % | 앞 묶음 적중 % | 뒤 묶음 적중 % | 차이 평균 %p | 차이 하한 %p | 판정 |\n|---|---|---|---|---|---|---|")
        for ru in a["rules"]:
            t = ru["test"]
            if t is None or ru["acc1"] is None or ru["acc2"] is None:
                L.append(f"| {ru['name']} | {f(ru['share'], 1)} | {f(ru['acc1'])} | {f(ru['acc2'])} | n/a | n/a | 표본 부족 |")
            else:
                L.append(f"| {ru['name']} | {f(ru['share'], 1)} | {f(ru['acc1'])} | {f(ru['acc2'])} | {f(t['mean'], 2, True)} | {f(t['lo'], 2, True)} | {'가려냄' if t['lo'] > 0 else '못 가려냄'} |")
        L.append("")
        m = a.get("mag")
        if m:
            L.append("**④ 크기 예측: 엔진이 단순 베타 기준선보다 갭·종가 수익률의 크기를 더 잘 맞히는가** (개선 % = 1 − 엔진 오차/기준선 오차, 양수면 엔진이 낫다. 날짜 단위 블록 부트스트랩, 4개 비교 보정 단측 0.0125)\n")
            L.append("| 대상 | 기준선 | 관측 | 제곱오차 개선 평균 % | 하한 | 절대오차 개선 평균 % | 하한 | 판정 |\n|---|---|---|---|---|---|---|---|")
            for r in m["main"]:
                a1, a2 = r["mse"], r["mae"]
                if a1 and a2:
                    ok = "엔진이 더함" if (a1["lo"] > 0 and a2["lo"] > 0) else ("기준선이 더 정확" if (a1["mean"] < 0 and a2["mean"] < 0) else "입증 못함")
                    L.append(f"| {r['target']} | {r['base']} | {r['nObs']} | {f(a1['mean'], 2, True)} | {f(a1['lo'], 2, True)} | {f(a2['mean'], 2, True)} | {f(a2['lo'], 2, True)} | {ok} |")
                else:
                    L.append(f"| {r['target']} | {r['base']} | {r['nObs']} | n/a | n/a | n/a | n/a | 표본 부족 |")
            L.append("")
            L.append("예측과 실제의 상관(전체 합산): " + " / ".join(
                f"{k} — " + ", ".join(f"{n} {f(v, 3)}" for n, v in d.items()) for k, d in m["corr"].items()) + "\n")
            L.append("**⑤ 종목별 연동이 필요한 날만 따로 보기** (갭 크기, 제곱오차 개선 %, 단측 0.0167)\n")
            L.append("| 부분집합 | 날짜 수 | 관측 | 2요인 대비 평균 % | 하한 | 1요인 대비 평균 % | 하한 |\n|---|---|---|---|---|---|---|")
            for r in m["subsets"]:
                v2, v1 = (r.get("vs2") or {}).get("mse"), (r.get("vs1") or {}).get("mse")
                if v2 and v1:
                    L.append(f"| {r['name']} | {r['nDates']} | {r['nObs']} | {f(v2['mean'], 2, True)} | {f(v2['lo'], 2, True)} | {f(v1['mean'], 2, True)} | {f(v1['lo'], 2, True)} |")
                else:
                    L.append(f"| {r['name']} | {r['nDates']} | {r['nObs']} | 표본 부족 | | | |")
            L.append("")
            c = m["control"]
            L.append("**⑥ S&P 효과를 통제하고 보기**\n")
            L.append("확신도(|p−0.5| ≥ 0.10)가 같은 크기의 S&P 등락 안에서도 적중률을 가르는지:\n")
            L.append("| S&P 등락 크기 | 관측 | 확신 높음 % | 확신 낮음 % | 차이 하한 %p | 판정 |\n|---|---|---|---|---|---|")
            for r in c["strata"]:
                t = r["test"]
                if t is None or r["acc1"] is None or r["acc2"] is None:
                    L.append(f"| {r['name']} | {r['nObs']} | n/a | n/a | n/a | 표본 부족 |")
                else:
                    L.append(f"| {r['name']} | {r['nObs']} | {f(r['acc1'])} | {f(r['acc2'])} | {f(t['lo'], 2, True)} | {'가려냄' if t['lo'] > 0 else '못 가려냄'} |")
            d = c["disagree"]
            if d["winRate"] is not None and d["test"]:
                L.append(f"\n엔진이 'S&P 방향 규칙'과 **다르게** 예측한 {d['n']}건에서 엔진이 맞힌 비율: {f(d['winRate'])}% "
                         f"(50% 대비 {f(d['test']['mean'], 2, True)}%p, 단측 하한 {f(d['test']['lo'], 2, True)}%p → "
                         f"{'엔진이 S&P 규칙에 정보를 더함' if d['test']['lo'] > 0 else '더한다고 입증 못함'})\n")
            else:
                L.append("\n엔진과 S&P 규칙이 다르게 예측한 경우가 부족해 비교하지 못했습니다.\n")
        if sig:
            L.append(f"**종합**: {'통과' if v['pass'] else '미통과'} — 적중률 우위와 Brier 이득의 하한이 모두 0을 넘어야 통과.\n")
        else:
            L.append(f"**종합**: {'통과' if v['pass'] else '실패(가짜 실력 발생)'} — 연동 0 시장에서는 두 하한이 모두 0 이하여야 통과. A·B 등급 비중 {f(v['abShare'], 1)}% 는 우연히 붙은 등급(거짓 양성)입니다.\n")
        if a["errors"]:
            L.append("오류 예시: " + "; ".join(a["errors"]) + "\n")
    L.append("## 해석 시 주의\n")
    L.append("- 비용 뒤 수익이 음수면 '맞히는 것'과 '돈이 되는 것'이 다르다는 뜻입니다. 자동매매 연결 전에는 실데이터에서 비용 뒤 하한이 0을 넘는지 먼저 봐야 합니다.")
    L.append("- 선물 보정(fut)은 과거 값이 없어 0으로 둡니다. 프리마켓 시세도 과거 자료가 없어 이 검증에 포함되지 않습니다(전향 기록 필요).")
    L.append("- 엔진은 가격 범위(p10~p90)를 내놓지 않으므로 범위 포함률은 아직 검증 대상이 아닙니다.")
    L.append("- 종목 수가 많아도 같은 날 종목들은 함께 움직이므로 독립 표본이 아닙니다. 그래서 날짜 단위로 신뢰구간을 계산했습니다.")
    L.append("- 이 문서는 참고 자료이며 투자 자문이 아닙니다.")
    return "\n".join(L) + "\n"


def _mag_summary(m):
    if not m:
        return None
    g2 = next((r for r in m["main"] if r["target"].startswith("갭") and "2요인" in r["base"]), None)
    d = m["control"]["disagree"]
    return {"gapVs2": None if not (g2 and g2["mse"]) else {"mean": round(g2["mse"]["mean"], 2), "lo": round(g2["mse"]["lo"], 2)},
            "disagree": None if d["winRate"] is None or not d["test"] else
            {"n": d["n"], "winRate": round(d["winRate"], 2), "lo": round(d["test"]["lo"], 2)}}


def summary_of(a):
    """사이트 배지·기록용 요약. 관문 3개: (1) S&P 단독 규칙보다 낫다 (2) Brier 이득 하한>0 (3) 비용 뒤 수익 하한>0 인 컷이 있다."""
    from datetime import datetime, timedelta, timezone
    t = a["tests"]
    g1 = bool(t["accVsSpx"] and t["accVsSpx"]["lo"] > 0)
    g2 = bool(t["brierGain"] and t["brierGain"]["lo"] > 0)
    g3 = any(r["netLo"] is not None and r["netLo"] > 0 for r in a["abstain"])
    kst = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
    return {"asOf": kst, "label": a["label"], "period": a["targets"], "nDates": a["nDates"], "nObs": a["nObs"],
            "acc": round(a["acc"], 2), "accBase": round(a["accBase"], 2),
            "accSpx": None if a.get("accSpx") is None else round(a["accSpx"], 2),
            "leakMismatch": a["pit"]["mismatch"],
            "mag": _mag_summary(a.get("mag")),
            "gate": {"passed": int(g1) + int(g2) + int(g3), "total": 3, "vsSpx": g1, "brier": g2, "netOfCost": g3},
            "note": "참고용 통계 검증이며 투자 자문이 아님"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true", help="빠른 스모크 (예측일 8일, 종목 8개)")
    ap.add_argument("--real", action="store_true", help="실데이터 사용 (야후·네이버 접속 필요)")
    ap.add_argument("--days", type=int, default=120, help="최근 며칠 구간에서 예측일을 고를지")
    ap.add_argument("--step", type=int, default=2, help="예측일 간격(거래일)")
    ap.add_argument("--stocks", type=int, default=None, help="종목 수 제한")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=os.path.join(HERE, "RESULTS.md"))
    ap.add_argument("--summary", default=None, help="사이트 배지용 요약 JSON 저장 경로 (첫 번째 세계 기준)")
    args = ap.parse_args()
    if args.quick:
        args.days, args.step, args.stocks = 24, 3, args.stocks or 8
    results = []
    if args.real:
        import server  # noqa: E402  (실데이터 수집기: 야후·네이버)
        src = uslink.DataSource(server.http_get, server.parse_bars, os.path.join(server.DATA, "cache"))
        codes = [c for c, _, _ in uslink.KR_UNIVERSE]
        U, K = src.fetch_all(list(uslink.US_TICKERS) + list(uslink.MARKET), codes)
        if not U.get("^GSPC") or not K:
            sys.exit("실데이터를 받지 못했습니다: " + "; ".join(src.errors[:5]))
        results.append(run_world("실데이터 (연동 있음 여부는 알 수 없음)", 0, 1.0, args, real_ctx=(src, U, K)))
    else:
        results.append(run_world("가상 시장 A — 연동 있음 (link=1.0)", args.seed, 1.0, args))
        results.append(run_world("가상 시장 B — 연동 없음 (link=0.0, 무신호 대조)", args.seed, 0.0, args))
    md = render(results, args)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(md)
    with open(os.path.splitext(args.out)[0] + ".json", "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=1)
    print(md)
    if args.summary:
        with open(args.summary, "w", encoding="utf-8") as fh:
            json.dump(summary_of(results[0]), fh, ensure_ascii=False, indent=1)
    # 종료 코드: 시점 누설이 있으면 항상 1. 가상 시장 판정(실력 있음/없음)은 전체 실행에서만 따진다(--quick 은 표본 부족).
    leak = any(a["pit"]["mismatch"] for a in results)
    wrong = (not args.real and not args.quick) and any(not verdict(a, a["link"] != 0.0)["pass"] for a in results)
    sys.exit(1 if (leak or wrong) else 0)


if __name__ == "__main__":
    main()
