"""检验分模块数值、全流程水量闭合与留场隔离。"""

from math import fsum
import unittest

from phase1 import BALANCE_FIELDS, HOLDOUT, TRAINING, load_basin, load_events, load_parameter_specs
from phase1 import loss_function, metrics
from xaj_model import BALANCE_TOL, evaporate, muskingum_coefficients, route_linear
from xaj_model import saturation_runoff, simulate, split_sources


class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.basin, weights = load_basin()
        _, cls.params, _ = load_parameter_specs()
        cls.events = load_events((*TRAINING, HOLDOUT), weights)

    def test_three_layer_evaporation(self):
        evaporation, wu, wl, wd = evaporate(0, 5, 1, 0.2, 1.5, 60, 0.15)
        self.assertAlmostEqual(evaporation, 1.6)
        self.assertAlmostEqual(wu + wl + wd, 1.1)
        self.assertAlmostEqual(wd, 1.1)

    def test_saturation_runoff(self):
        r, fraction = saturation_runoff(36, 80, 100, 0.3)
        self.assertAlmostEqual(r, 16.3544180212)
        self.assertAlmostEqual(fraction, r / 36)
        self.assertEqual(saturation_runoff(0, 80, 100, 0.3), (0, 0))

    def test_source_split_with_overflow(self):
        rs, ri, rg, s = split_sources(20, 0.4, 34, 35, 1.5, 0.35, 0.1)
        self.assertEqual(s, 35)
        self.assertTrue(all(value > 0 for value in (rs, ri, rg)))
        self.assertAlmostEqual(rs + ri + rg + s, 54)

    def test_linear_reservoir(self):
        self.assertAlmostEqual(route_linear(60, 10, 0.8), 20)

    def test_linear_reservoir_impulse_recedes_exponentially(self):
        recession = self.params["CS"]
        inflow = 60.0
        outflow = route_linear(inflow, 0.0, recession)
        self.assertAlmostEqual(outflow, (1 - recession) * inflow)
        released = outflow
        for step in range(1, 7):
            outflow = route_linear(0.0, outflow, recession)
            self.assertAlmostEqual(outflow, (1 - recession) * inflow * recession ** step)
            released += outflow
        remaining = outflow * recession / (1 - recession)
        self.assertAlmostEqual(released + remaining, inflow)

    def test_muskingum(self):
        c0, c1, c2 = muskingum_coefficients(6, 0.3, 6)
        self.assertAlmostEqual(c0, 1 / 6)
        self.assertAlmostEqual(c1, 2 / 3)
        self.assertAlmostEqual(c2, 1 / 6)
        self.assertAlmostEqual(fsum((c0, c1, c2)), 1)

    def test_water_balance_for_every_event(self):
        for event in self.events:
            with self.subTest(event=event.name):
                result = simulate(event.p, event.em, self.params, event.state, self.basin)
                self.assertEqual(len(result["Q"]), 40)
                self.assertGreaterEqual(min(result["Q"]), 0)
                for field in BALANCE_FIELDS:
                    values = [step[field] for step in result["steps"]]
                    self.assertLessEqual(max(map(abs, values)), BALANCE_TOL)
                    self.assertLessEqual(abs(fsum(values)), BALANCE_TOL)

    def test_dry_zero_state_produces_no_water(self):
        states = dict.fromkeys(self.events[0].state, 0.0)
        result = simulate([0.0] * 8, [0.0] * 8, self.params, states, self.basin)
        self.assertEqual(result["Q"], [0.0] * 8)
        for row in result["steps"]:
            for key in ("E_mm", "R_mm", "W_pervious_mm", "S_pervious_mm", *BALANCE_FIELDS):
                self.assertAlmostEqual(row[key], 0.0)

    def test_extreme_rain_respects_storage_bounds_and_closes(self):
        params = self.params
        wm = sum(params[key] for key in ("WUM", "WLM", "WDM"))
        result = simulate([0.0, 500.0, 300.0, 0.0], [0.0] * 4,
                          params, self.events[0].state, self.basin)
        for row in result["steps"]:
            self.assertGreaterEqual(row["W_pervious_mm"], 0.0)
            self.assertLessEqual(row["W_pervious_mm"], wm + BALANCE_TOL)
            self.assertGreaterEqual(row["S_pervious_mm"], 0.0)
            self.assertLessEqual(row["S_pervious_mm"], params["SM"] + BALANCE_TOL)
            self.assertGreaterEqual(min(row[key] for key in ("Q", "RS_mm", "RI_mm", "RG_mm")), 0)
            self.assertLessEqual(max(abs(row[key]) for key in BALANCE_FIELDS), BALANCE_TOL)

    def test_thiessen_recomputed_rain_matches_pack(self):
        for event in self.events:
            with self.subTest(event=event.name):
                maximum_difference = max(abs(p - checked) for p, checked in zip(event.p, event.rain_check))
                self.assertLessEqual(maximum_difference, 0.2)

    def test_nonzero_impervious_area_closes(self):
        event = self.events[0]
        result = simulate([40], [0], {**self.params, "IM": 0.2}, event.state, self.basin)
        row = result["steps"][0]
        self.assertAlmostEqual(row["RIM_mm"], 8)
        self.assertAlmostEqual(row["balance_soil_mm"], 0)
        self.assertAlmostEqual(row["balance_total_mm"], 0)

    def test_objective_rejects_holdout(self):
        with self.assertRaises(ValueError):
            loss_function(self.events, self.basin)

    def test_perfect_forecast_scores(self):
        event = self.events[-1]
        scores = metrics(event, event.observed)
        self.assertEqual(scores["DC"], 1)
        self.assertEqual(scores["RMSE_m3s"], 0)
