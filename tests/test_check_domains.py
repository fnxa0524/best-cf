import importlib.util, pathlib, unittest

spec = importlib.util.spec_from_file_location(
    "check_domains", pathlib.Path(__file__).parent.parent / "scripts" / "check_domains.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class SelectTest(unittest.TestCase):
    def test_fixed_not_counted_and_dead_dropped(self):
        results = {d: 50.0 for d in mod.FIXED}
        results[mod.FIXED[0]] = None
        results.update({f"d{i}.example": float(i) for i in range(15)})
        fixed_ok, top = mod.select(results)
        self.assertEqual(len(fixed_ok), 6)
        self.assertNotIn(mod.FIXED[0], fixed_ok)
        self.assertEqual(top, [f"d{i}.example" for i in range(10)])

    def test_fixed_excluded_from_top(self):
        results = {mod.FIXED[0]: 1.0, "a.example": 2.0}
        fixed_ok, top = mod.select(results)
        self.assertEqual(fixed_ok, [mod.FIXED[0]])
        self.assertEqual(top, ["a.example"])


if __name__ == "__main__":
    unittest.main()
