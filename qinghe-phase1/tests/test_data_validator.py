"""课程包质控样例，使用标准库 unittest 执行。"""

from pathlib import Path
import unittest

from data_validator import load_event


DATA = Path(__file__).parent / "data"


class DataValidationTests(unittest.TestCase):
    def test_normal(self):
        frame, issues = load_event(DATA / "event1_正常.csv")
        self.assertEqual(issues, [])
        self.assertEqual(len(frame), 40)

    def test_missing(self):
        _, issues = load_event(DATA / "event1_缺测.csv")
        missing = [item for item in issues if item.startswith("缺测")]
        self.assertEqual(len(missing), 2)
        self.assertTrue(any("P_白沙" in item and "空值" in item for item in missing))
        self.assertTrue(any("-999" in item for item in missing))

    def test_negative(self):
        _, issues = load_event(DATA / "event1_负值.csv")
        negative = [item for item in issues if item.startswith("负值")]
        self.assertEqual(len(negative), 1)
        self.assertIn("P_龙潭", negative[0])
        self.assertIn("-2.5", negative[0])

    def test_disordered(self):
        _, issues = load_event(DATA / "event1_乱序.csv")
        self.assertTrue(any(item.startswith("乱序") and "时间回退" in item for item in issues))
        self.assertTrue(any(item.startswith("乱序") and "间隔" in item for item in issues))

    def test_strict_failure(self):
        with self.assertRaises(ValueError):
            load_event(DATA / "event1_缺测.csv", strict=True)
