"""Unit-Tests für stats_calc.py (Zero-Division, Edge Cases, KPIs, Filter)."""
import unittest
from datetime import datetime, timedelta
import stats_calc


class TestStatsCalc(unittest.TestCase):
    def setUp(self):
        self.settings = {
            "height_cm": "180",
            "start_weight_kg": "95.0",
            "goal_weight_kg": "75.0",
            "interval_days": "7",
            "late_tolerance_days": "1",
            "half_life_days": "5",
            "absorption_half_life_days": "0.5",
            "bioavailability_pct": "80",
            "dose_mg": "5",
            "pen_shelf_days": "30",
        }
        self.now = datetime(2026, 12, 30, 10, 0, 0)

    def test_empty_data(self):
        """Prüfe leere Eingaben auf Division durch Null oder Exceptions."""
        res = stats_calc.compute_all_stats([], [], [], self.settings, "all", self.now)
        self.assertIsNone(res["kpis"]["current_weight"])
        self.assertIsNone(res["kpis"]["bmi"])
        self.assertIsNone(res["kpis"]["pace_per_week"])
        self.assertIsNone(res["kpis"]["trend_slope_per_week"])
        self.assertEqual(res["injections"]["total_shots_all"], 0)
        self.assertEqual(res["injections"]["current_level"], 0.0)
        self.assertEqual(len(res["charts"]["weights"]), 0)
        self.assertEqual(len(res["charts"]["levels"]), 0)

    def test_single_weight_and_injection(self):
        """Prüfe Verhalten bei nur einem einzigen Datenpunkt."""
        weights = [{"id": 1, "ts": "2026-12-25T08:00", "weight_kg": 90.0, "notes": ""}]
        injs = [{"id": 1, "ts": "2026-12-25T09:00", "dose_mg": 5.0, "site": "Bauch links", "pen_id": 1, "notes": ""}]
        pens = [{"id": 1, "name": "Pen 1", "strength_mg": 15, "total_mg": 60, "start_date": "2026-12-25", "end_date": None}]

        res = stats_calc.compute_all_stats(weights, injs, pens, self.settings, "all", self.now)
        kpis = res["kpis"]
        self.assertEqual(kpis["current_weight"], 90.0)
        self.assertEqual(kpis["total_lost"], 5.0)  # 95 - 90
        self.assertEqual(kpis["rem_to_goal"], 15.0)  # 90 - 75
        self.assertAlmostEqual(kpis["bmi"], 27.8, places=1)
        self.assertEqual(kpis["bmi_cat"], "Übergewicht (Präadipositas)")
        self.assertIsNone(kpis["pace_per_week"])  # Braucht >= 2 Punkte
        self.assertGreater(res["injections"]["current_level"], 0.0)
        self.assertEqual(res["injections"]["active_pen"]["left_mg"], 55.0)

    def test_multiple_weights_and_trend(self):
        """Prüfe Trendberechnung, gleitende Durchschnitte und Intervalltreue."""
        weights = [
            {"id": 1, "ts": "2026-12-01T08:00", "weight_kg": 95.0, "notes": ""},
            {"id": 2, "ts": "2026-12-08T08:00", "weight_kg": 94.0, "notes": ""},
            {"id": 3, "ts": "2026-12-15T08:00", "weight_kg": 93.0, "notes": ""},
            {"id": 4, "ts": "2026-12-22T08:00", "weight_kg": 92.0, "notes": ""},
            {"id": 5, "ts": "2026-12-29T08:00", "weight_kg": 91.0, "notes": ""},
        ]
        injs = [
            {"id": 1, "ts": "2026-12-01T09:00", "dose_mg": 2.5, "site": "Bauch links", "pen_id": 1, "notes": ""},
            {"id": 2, "ts": "2026-12-08T09:00", "dose_mg": 2.5, "site": "Bauch rechts", "pen_id": 1, "notes": ""},
            {"id": 3, "ts": "2026-12-15T09:00", "dose_mg": 5.0, "site": "Oberschenkel links", "pen_id": 1, "notes": ""},
            {"id": 4, "ts": "2026-12-22T09:00", "dose_mg": 5.0, "site": "Oberschenkel rechts", "pen_id": 1, "notes": ""},
            {"id": 5, "ts": "2026-12-29T09:00", "dose_mg": 5.0, "site": "Bauch links", "pen_id": 1, "notes": ""},
        ]
        pens = [{"id": 1, "name": "Pen 1", "strength_mg": 15, "total_mg": 60, "start_date": "2026-12-01", "end_date": None}]

        res = stats_calc.compute_all_stats(weights, injs, pens, self.settings, "all", self.now)
        kpis = res["kpis"]
        inj_kpis = res["injections"]

        # 4 kg abgenommen in 28 Tagen = -1.0 kg / Woche
        self.assertAlmostEqual(kpis["pace_per_week"], -1.0, places=1)
        self.assertAlmostEqual(kpis["trend_slope_per_week"], -1.0, places=1)
        self.assertIsNotNone(kpis["estimated_goal_date"])
        self.assertEqual(kpis["all_time_low"], 91.0)
        self.assertEqual(kpis["all_time_high"], 95.0)
        self.assertEqual(kpis["all_time_span"], 4.0)

        # Intervall-Treue (jeweils exakt 7 Tage Abstand)
        self.assertEqual(inj_kpis["avg_interval_days"], 7.0)
        self.assertEqual(inj_kpis["fidelity_pct"], 100.0)

        # Titrations-Historie (von 2.5 auf 5.0 mg)
        self.assertEqual(len(inj_kpis["dose_history"]), 2)
        self.assertEqual(inj_kpis["dose_history"][0]["dose_mg"], 2.5)
        self.assertEqual(inj_kpis["dose_history"][1]["dose_mg"], 5.0)

        # Einstichstellen
        sites = res["charts"]["sites"]
        bauch_li = next(s for s in sites if s["site"] == "Bauch links")
        self.assertEqual(bauch_li["count"], 2)

    def test_weekday_pattern_removed(self):
        """Prüfe, dass Wochentagsmuster aus charts entfernt wurden."""
        res = stats_calc.compute_all_stats([], [], [], self.settings, "all", self.now)
        self.assertNotIn("weekdays", res["charts"])

    def test_milestones_eight_equal_stages_and_tracking(self):
        """Prüfe 8 gleichmäßige Stufen, Etappenerreichung und Kennzahlen."""
        settings = dict(self.settings)
        settings["start_weight_kg"] = "100.0"
        settings["goal_weight_kg"] = "80.0"

        weights = [
            {"id": 1, "ts": "2026-12-01T08:00", "weight_kg": 100.0, "notes": ""},
            {"id": 2, "ts": "2026-12-08T08:00", "weight_kg": 97.0, "notes": ""},   # <= 97.5 (Stufe 1 erreicht)
            {"id": 3, "ts": "2026-12-15T08:00", "weight_kg": 94.5, "notes": ""},   # <= 95.0 (Stufe 2 erreicht)
            {"id": 4, "ts": "2026-12-22T08:00", "weight_kg": 93.5, "notes": ""},   # Noch 1.0 kg bis Stufe 3 (92.5)
        ]

        res = stats_calc.compute_all_stats(weights, [], [], settings, "all", self.now)
        ms = res["milestones"]

        self.assertTrue(ms["valid"])
        self.assertEqual(ms["total_stages"], 8)
        self.assertEqual(len(ms["stages"]), 8)

        # 8 Stufen mit je 2.5 kg Schrittweite
        expected_targets = [97.5, 95.0, 92.5, 90.0, 87.5, 85.0, 82.5, 80.0]
        actual_targets = [s["target_weight"] for s in ms["stages"]]
        self.assertEqual(actual_targets, expected_targets)

        # Letzte Stufe ist exakt Zielgewicht
        self.assertEqual(ms["stages"][-1]["target_weight"], 80.0)
        self.assertTrue(ms["stages"][-1]["is_last"])

        # Stufen 1 und 2 erreicht
        self.assertTrue(ms["stages"][0]["reached"])
        self.assertEqual(ms["stages"][0]["reached_date"], "08.12.2026")
        self.assertEqual(ms["stages"][0]["fill_pct"], 100.0)

        self.assertTrue(ms["stages"][1]["reached"])
        self.assertEqual(ms["stages"][1]["reached_date"], "15.12.2026")
        self.assertEqual(ms["stages"][1]["fill_pct"], 100.0)

        # Stufe 3 ist aktuell
        self.assertFalse(ms["stages"][2]["reached"])
        self.assertTrue(ms["stages"][2]["is_current"])
        # Von 95.0 bis 92.5 (Spanne 2.5 kg). Aktuell 93.5 -> Fortschritt 1.5 kg -> 60.0%
        self.assertAlmostEqual(ms["stages"][2]["fill_pct"], 60.0, places=1)

        # Kennzahlen
        self.assertEqual(ms["stages_reached_count"], 2)
        self.assertEqual(ms["current_stage_num"], 3)
        self.assertEqual(ms["current_stage_target"], 92.5)
        self.assertEqual(ms["remaining_kg_current_stage"], 1.0)
        self.assertEqual(ms["total_lost_kg"], 6.5)
        self.assertEqual(ms["total_progress_pct"], 32.5)
        self.assertEqual(ms["remaining_kg_goal"], 13.5)

    def test_milestones_fallbacks_and_edge_cases(self):
        """Prüfe Fallbacks für leere Daten, Start <= Ziel und fehlende Werte."""
        # 1. Keine Daten
        res_empty = stats_calc.compute_all_stats([], [], [], self.settings, "all", self.now)
        self.assertFalse(res_empty["milestones"]["valid"])
        self.assertIn("Noch keine", res_empty["milestones"]["fallback_message"])

        # 2. Start <= Ziel
        invalid_settings = dict(self.settings)
        invalid_settings["start_weight_kg"] = "75.0"
        invalid_settings["goal_weight_kg"] = "80.0"
        weights = [{"id": 1, "ts": "2026-12-01T08:00", "weight_kg": 75.0, "notes": ""}]
        res_inv = stats_calc.compute_all_stats(weights, [], [], invalid_settings, "all", self.now)
        self.assertFalse(res_inv["milestones"]["valid"])
        self.assertIn("unter dem Zielgewicht", res_inv["milestones"]["fallback_message"])

    def test_bmi_30_goal_suggestion_and_precedence(self):
        """Prüfe automatische BMI-30-Berechnung und Priorität des manuellen Ziels."""
        # Größe 180 cm -> BMI 30: 30 * (1.8^2) = 97.2 kg
        settings = dict(self.settings)
        settings["height_cm"] = "180"
        settings["start_weight_kg"] = "110.0"
        settings["goal_weight_kg"] = "75.0"  # Manuelles Ziel

        weights = [{"id": 1, "ts": "2026-12-01T08:00", "weight_kg": 105.0, "notes": ""}]
        res = stats_calc.compute_all_stats(weights, [], [], settings, "all", self.now)

        # BMI 30 KPI
        self.assertEqual(res["kpis"]["bmi_30_weight"], 97.2)
        self.assertIn("97,2", res["kpis"]["bmi_30_hint"])

        # Manuelles Ziel (75.0 kg) hat Vorrang vor BMI 30 (97.2 kg)
        self.assertEqual(res["kpis"]["goal_weight"], 75.0)
        self.assertEqual(res["milestones"]["goal_weight"], 75.0)
        self.assertTrue(res["milestones"]["goal_is_manual"])

        # Kein manuelles Ziel, aber Startgewicht > BMI 30 -> Vorschlag wird als Ziel verwendet
        settings_no_goal = dict(settings)
        settings_no_goal["goal_weight_kg"] = ""
        res_sug = stats_calc.compute_all_stats(weights, [], [], settings_no_goal, "all", self.now)
        self.assertEqual(res_sug["milestones"]["goal_weight"], 97.2)
        self.assertFalse(res_sug["milestones"]["goal_is_manual"])
        self.assertTrue(res_sug["milestones"]["valid"])

        # Startgewicht bereits unter BMI 30 (z. B. Start 90 kg bei BMI 30 = 97.2 kg) ohne manuelles Ziel
        settings_under_bmi30 = dict(settings_no_goal)
        settings_under_bmi30["start_weight_kg"] = "90.0"
        res_under = stats_calc.compute_all_stats([{"id": 1, "ts": "2026-12-01T08:00", "weight_kg": 88.0, "notes": ""}], [], [], settings_under_bmi30, "all", self.now)
        self.assertFalse(res_under["milestones"]["valid"])
        self.assertIn("Zielgewicht", res_under["milestones"]["fallback_message"])


if __name__ == "__main__":
    unittest.main()
