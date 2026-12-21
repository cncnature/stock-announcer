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


if __name__ == "__main__":
    unittest.main()
