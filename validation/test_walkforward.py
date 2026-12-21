"""하네스와 DemoSource(link) 변경의 빠른 단위 시험. 실행: python -m unittest discover -s validation -p "test_*.py" -v"""
import os
import random
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import uslink  # noqa: E402
import walkforward as wf  # noqa: E402


class TestDemoLink(unittest.TestCase):
    def test_default_is_one(self):
        a, b = uslink.DemoSource(), uslink.DemoSource(link=1.0)
        for c in a.K:
            self.assertEqual(a.K[c].c, b.K[c].c)
            self.assertEqual(a.K[c].o, b.K[c].o)

    def test_zero_removes_link(self):
        a, z = uslink.DemoSource(), uslink.DemoSource(link=0.0)
        self.assertTrue(any(a.K[c].c != z.K[c].c for c in a.K))
        # 미국 쪽 자료는 link 와 무관해야 한다
        for s in a.U:
            self.assertEqual(a.U[s].c, z.U[s].c)


class TestHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src, cls.U, cls.K = wf.build_demo(7, 1.0)
        cls.eng = uslink.Engine(cls.src, "", demo=True)

    def test_no_leak_when_future_is_poisoned(self):
        codes = list(self.K)[:2]
        T = sorted(self.K[codes[0]].dates)[-40]
        r = wf.pit_check(self.eng, self.K, self.U, [T], codes)
        self.assertGreater(r["checked"], 0)
        self.assertEqual(r["mismatch"], 0, r["detail"])

    def test_pit_check_detects_a_leaky_engine(self):
        """일부러 '넘겨받은 자료의 예측일 종가'를 읽는 엔진을 만들어, 누설 시험이 실제로 잡아내는지 확인한다."""
        eng = self.eng
        orig = eng._stock

        def leaky(code, K, U, target, sess, fut, kr_open):
            st = orig(code, K, U, target, sess, fut, kr_open)
            if st and not st.get("needProxy"):
                st["pUp"] += K.c.get(target, 0) % 7   # 예측일 이후 값이 들어오면 결과가 달라진다
            return st

        eng._stock = leaky
        try:
            codes = list(self.K)[:2]
            T = sorted(self.K[codes[0]].dates)[-40]
            r = wf.pit_check(eng, self.K, self.U, [T], codes)
            self.assertGreater(r["mismatch"], 0)
        finally:
            eng._stock = orig

    def test_bootstrap_mean_inside_interval_and_deterministic(self):
        rng = random.Random(1)
        x = [rng.gauss(1, 2) for _ in range(40)]
        a = wf.block_boot_lower(x, random.Random(5))
        b = wf.block_boot_lower(x, random.Random(5))
        self.assertEqual(a, b)
        self.assertLess(a["lo"], a["mean"])
        self.assertGreater(a["hi"], a["mean"])

    def test_bootstrap_needs_enough_dates(self):
        self.assertIsNone(wf.block_boot_lower([1.0] * 5, random.Random(1)))

    def test_one_record_has_outcome_and_baseline(self):
        c = list(self.K)[0]
        T = sorted(self.K[c].dates)[-30]
        Ut = {s: wf.trunc(v, T) for s, v in self.U.items()}
        r = wf.predict_one(self.eng, c, self.K[c], Ut, T, self.U)
        self.assertIsNotNone(r)
        self.assertIn(r["y"], (0, 1))
        self.assertTrue(0 < r["p"] < 1)
        self.assertTrue(0 <= r["bp"] <= 1)


def synth(oracle, seed=3, nd=60, nc=6):
    """합성 기록: oracle=True 면 확률이 정답을 아는 경우, False 면 정답과 무관한 확률"""
    rnd = random.Random(seed)
    recs = []
    for i in range(nd):
        T = f"2026{(i // 28) + 1:02d}{(i % 28) + 1:02d}"
        for c in range(nc):
            y = 1 if rnd.random() < .5 else 0
            p = (0.8 if y else 0.2) if oracle else rnd.uniform(.2, .8)
            recs.append({"T": T, "code": f"C{c}", "p": p, "pg": p, "bp": .5, "y": y, "yg": y,
                         "gapr": rnd.gauss(0, .01), "ret": rnd.gauss(0, .015), "intra": rnd.gauss(0, .012),
                         "grade": rnd.choice("ABC"), "n": 400, "sp": rnd.gauss(0, .01),
                         "skill": rnd.gauss(0, 3), "oacc": 50 + rnd.gauss(0, 5)})
    return recs


class TestAnalyse(unittest.TestCase):
    def test_oracle_is_detected(self):
        a = wf.analyse(synth(True))
        self.assertGreater(a["tests"]["accLift"]["lo"], 0)
        self.assertGreater(a["tests"]["accVsSpx"]["lo"], 0)     # S&P 단독 규칙(무작위)보다 낫다고 나와야 함

    def test_noise_is_not_called_skill(self):
        a = wf.analyse(synth(False))
        self.assertLessEqual(a["tests"]["accVsSpx"]["lo"], 0)
        for r in a["abstain"]:
            if r["netLo"] is not None:
                self.assertLessEqual(r["netLo"], 0)             # 비용 뒤 수익 하한이 0을 넘으면 안 됨
        for ru in a["rules"]:
            if ru["test"]:
                self.assertLessEqual(ru["test"]["lo"], 0, ru["name"])   # 무관한 규칙은 '가려냄'이 나오면 안 됨

    def test_track_record_uses_only_earlier_days(self):
        recs = synth(True)
        wf.analyse(recs)
        first = sorted({r["T"] for r in recs})[:8]
        self.assertTrue(all(r["trk"] is None for r in recs if r["T"] in first))
        self.assertTrue(any(r["trk"] is not None for r in recs))

    def test_costs_make_zero_edge_negative(self):
        a = wf.analyse(synth(False))
        r0 = a["abstain"][0]
        self.assertLess(r0["net"], 0)                           # 장중 평균 0 이면 비용 뒤는 음수


class TestSummary(unittest.TestCase):
    def test_gate_counts(self):
        a = wf.analyse(synth(True))
        a.update({"label": "x", "targets": ["20260101", "20260301"], "pit": {"mismatch": 0}})
        sm = wf.summary_of(a)
        self.assertEqual(sm["gate"]["total"], 3)
        self.assertTrue(sm["gate"]["vsSpx"] and sm["gate"]["brier"])
        n = wf.analyse(synth(False))
        n.update({"label": "x", "targets": ["20260101", "20260301"], "pit": {"mismatch": 0}})
        self.assertEqual(wf.summary_of(n)["gate"]["passed"], 0)       # 잡음만 있으면 관문 0개


def synth_mag(eng_noise, base_noise, seed=5, nd=80, nc=6):
    """정답 = 갭 크기. 엔진 예측 = 정답 + 잡음(eng_noise), 기준선 = 정답 + 잡음(base_noise)"""
    rnd = random.Random(seed)
    recs = []
    for i in range(nd):
        T = f"2026{(i // 28) + 1:02d}{(i % 28) + 1:02d}"
        for c in range(nc):
            g = rnd.gauss(0, 1.5)
            recs.append({"T": T, "code": f"C{c}", "gapr": g / 100, "ret": g / 100, "go": True,
                         "eg": g + rnd.gauss(0, eng_noise), "er": g + rnd.gauss(0, eng_noise),
                         "b1g": g + rnd.gauss(0, base_noise), "b1r": g + rnd.gauss(0, base_noise),
                         "b2g": g + rnd.gauss(0, base_noise), "b2r": g + rnd.gauss(0, base_noise)})
    return recs


class TestMagnitude(unittest.TestCase):
    def test_ols_recovers_coefficients(self):
        rnd = random.Random(2)
        X = [[1.0, rnd.gauss(0, 1), rnd.gauss(0, 1)] for _ in range(300)]
        y = [0.5 + 2.0 * r[1] - 1.5 * r[2] for r in X]
        w = wf.ols(X, y)
        for got, want in zip(w, (0.5, 2.0, -1.5)):
            self.assertAlmostEqual(got, want, places=6)

    def test_better_engine_is_detected(self):
        r = wf.skill_vs(synth_mag(0.3, 1.0), "g", "2", random.Random(1), wf.MAG_ALPHA)
        self.assertGreater(r["mse"]["lo"], 0)
        self.assertGreater(r["mae"]["lo"], 0)

    def test_equal_engine_is_not_called_better(self):
        r = wf.skill_vs(synth_mag(1.0, 1.0), "g", "2", random.Random(1), wf.MAG_ALPHA)
        self.assertLessEqual(r["mse"]["lo"], 0)

    def test_worse_engine_is_negative(self):
        r = wf.skill_vs(synth_mag(1.5, 0.5), "g", "1", random.Random(1), wf.MAG_ALPHA)
        self.assertLess(r["mse"]["mean"], 0)

    def test_baselines_use_only_past_and_are_finite(self):
        src, U, K = wf.build_demo(7, 1.0)
        c = list(K)[0]
        T = sorted(K[c].dates)[-30]
        Ut = {s: wf.trunc(v, T) for s, v in U.items()}
        sess = U["^GSPC"].last_before(T)
        b = wf.beta_baselines(wf.trunc(K[c], T), Ut, sess)
        self.assertIsNotNone(b)
        for k in ("b1g", "b2g", "b1r", "b2r"):
            self.assertTrue(abs(b[k]) < 50)
        # 미래를 오염시켜도 같은 값
        Up = {s: wf.poison(v, T) for s, v in U.items()}
        b2 = wf.beta_baselines(wf.trunc(K[c], T), {s: wf.trunc(v, T) for s, v in Up.items()}, sess)
        self.assertEqual(b, b2)


if __name__ == "__main__":
    unittest.main()
