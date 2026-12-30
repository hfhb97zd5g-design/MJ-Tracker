"""Umfassende Integrationstests für glp1_tracker (Quick-Eingabe, Statistiken, API)."""
import os
import unittest
import tempfile
import json

# Setze temporäre Test-Datenbank
test_dir = tempfile.mkdtemp()
os.environ["DATA_DIR"] = test_dir
os.environ["DB_PATH"] = os.path.join(test_dir, "test_tracker.db")

import db
import app
from app import app as flask_app


class TestAppIntegration(unittest.TestCase):
    def setUp(self):
        flask_app.config["TESTING"] = True
        self.client = flask_app.test_client()
        with flask_app.app_context():
            db.init_db()

    def tearDown(self):
        # Lösche Testdaten
        with flask_app.app_context():
            con = db.get_db()
            con.execute("DELETE FROM weights")
            con.execute("DELETE FROM injections")
            con.execute("DELETE FROM pens")
            con.execute("DELETE FROM daily")
            con.execute("DELETE FROM measurements")
            con.commit()

    def test_navigation_and_pages_load(self):
        """Prüfe, ob Dashboard, /quick und /stats sauber mit HTTP 200 laden."""
        # Dashboard
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Schnell-Eintrag", r.data)
        self.assertIn(b"Statistiken", r.data)

        # Quick
        r = self.client.get("/quick")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Kombi", r.data)
        self.assertIn(b"Nur Gewicht", r.data)
        self.assertIn(b"Nur Injektion", r.data)
        self.assertIn(b"inputmode=\"decimal\"", r.data)

        # Stats
        r = self.client.get("/stats")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Statistiken & Auswertungen", r.text)
        self.assertIn("chart.umd.min.js", r.text)
        # Keine externen CDN-Skripte
        self.assertNotIn("cdn.jsdelivr", r.text)
        self.assertNotIn("cdnjs.cloudflare", r.text)

    def test_quick_save_weight_only(self):
        """Prüfe das Speichern von ausschließlich Gewicht über /quick."""
        r = self.client.post("/quick", data={
            "mode": "weight",
            "ts": "2026-12-30T08:30",
            "weight": "84.5",
            "weight_notes": "Morgens nüchtern"
        }, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Gewicht 84.5 kg", r.data)

        with flask_app.app_context():
            rows = db.get_db().execute("SELECT * FROM weights").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["weight_kg"], 84.5)
            self.assertEqual(rows[0]["notes"], "Morgens nüchtern")
            self.assertEqual(rows[0]["source"], "schnell")

    def test_quick_save_injection_only(self):
        """Prüfe das Speichern von ausschließlich Injektion über /quick."""
        r = self.client.post("/quick", data={
            "mode": "inj",
            "ts": "2026-12-30T09:00",
            "dose_mg": "5.0",
            "site": "Bauch rechts",
            "inj_notes": "Dosis 5mg planmäßig"
        }, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Injektion 5.0 mg (Bauch rechts)", r.data)

        with flask_app.app_context():
            rows = db.get_db().execute("SELECT * FROM injections").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["dose_mg"], 5.0)
            self.assertEqual(rows[0]["site"], "Bauch rechts")
            self.assertEqual(rows[0]["source"], "schnell")

    def test_quick_save_combined_with_optional_measurements(self):
        """Prüfe Kombi-Eintrag mit optionalen Tageswerten & Maßen."""
        r = self.client.post("/quick", data={
            "mode": "both",
            "ts": "2026-12-30T08:00",
            "weight": "83.9",
            "dose_mg": "7.5",
            "site": "Oberschenkel links",
            "calories": "1950",
            "protein_g": "120",
            "water_ml": "2800",
            "waist_cm": "91.5"
        }, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Gewicht 83.9 kg", r.data)
        self.assertIn(b"Injektion 7.5 mg (Oberschenkel links)", r.data)
        self.assertIn(b"Tageswerte", r.data)
        self.assertIn(b"Taille 91.5 cm", r.data)

        with flask_app.app_context():
            con = db.get_db()
            w_rows = con.execute("SELECT * FROM weights").fetchall()
            i_rows = con.execute("SELECT * FROM injections").fetchall()
            d_rows = con.execute("SELECT * FROM daily").fetchall()
            m_rows = con.execute("SELECT * FROM measurements").fetchall()

            self.assertEqual(len(w_rows), 1)
            self.assertEqual(len(i_rows), 1)
            self.assertEqual(len(d_rows), 1)
            self.assertEqual(len(m_rows), 1)

            self.assertEqual(d_rows[0]["calories"], 1950)
            self.assertEqual(d_rows[0]["protein_g"], 120)
            self.assertEqual(m_rows[0]["waist_cm"], 91.5)

    def test_quick_dedup_prevention(self):
        """Prüfe, dass doppeltes Absenden keine doppelten Datensätze anlegt."""
        # 1. Absenden
        self.client.post("/quick", data={
            "mode": "both",
            "ts": "2026-12-30T10:00",
            "weight": "82.0",
            "dose_mg": "5.0",
            "site": "Bauch links"
        })
        # 2. Absenden (identischer Zeitstempel und Werte)
        r2 = self.client.post("/quick", data={
            "mode": "both",
            "ts": "2026-12-30T10:00",
            "weight": "82.0",
            "dose_mg": "5.0",
            "site": "Bauch links"
        }, follow_redirects=True)
        self.assertIn(b"bereits vorhanden", r2.data)

        with flask_app.app_context():
            con = db.get_db()
            w_rows = con.execute("SELECT * FROM weights").fetchall()
            i_rows = con.execute("SELECT * FROM injections").fetchall()
            self.assertEqual(len(w_rows), 1)
            self.assertEqual(len(i_rows), 1)

    def test_stats_page_and_api_filters(self):
        """Prüfe die Statistikseite und /api/stats mit verschiedenen Zeitfiltern."""
        # Testdaten anlegen
        with flask_app.app_context():
            con = db.get_db()
            # Gewichtsverlauf über 60 Tage
            con.execute("INSERT INTO weights(ts,weight_kg,source,dedup_key) VALUES ('2026-11-01T08:00', 92.0, 'test', 'w1')")
            con.execute("INSERT INTO weights(ts,weight_kg,source,dedup_key) VALUES ('2026-11-15T08:00', 90.5, 'test', 'w2')")
            con.execute("INSERT INTO weights(ts,weight_kg,source,dedup_key) VALUES ('2026-12-01T08:00', 89.0, 'test', 'w3')")
            con.execute("INSERT INTO weights(ts,weight_kg,source,dedup_key) VALUES ('2026-12-15T08:00', 87.5, 'test', 'w4')")
            con.execute("INSERT INTO weights(ts,weight_kg,source,dedup_key) VALUES ('2026-12-29T08:00', 86.0, 'test', 'w5')")

            # Injektionen
            con.execute("INSERT INTO injections(ts,dose_mg,site,medication,source,dedup_key) VALUES ('2026-11-01T09:00', 2.5, 'Bauch links', 'Mounjaro', 'test', 'i1')")
            con.execute("INSERT INTO injections(ts,dose_mg,site,medication,source,dedup_key) VALUES ('2026-11-08T09:00', 2.5, 'Bauch rechts', 'Mounjaro', 'test', 'i2')")
            con.execute("INSERT INTO injections(ts,dose_mg,site,medication,source,dedup_key) VALUES ('2026-11-15T09:00', 5.0, 'Oberschenkel links', 'Mounjaro', 'test', 'i3')")
            con.execute("INSERT INTO injections(ts,dose_mg,site,medication,source,dedup_key) VALUES ('2026-11-22T09:00', 5.0, 'Oberschenkel rechts', 'Mounjaro', 'test', 'i4')")
            con.execute("INSERT INTO injections(ts,dose_mg,site,medication,source,dedup_key) VALUES ('2026-11-29T09:00', 5.0, 'Bauch links', 'Mounjaro', 'test', 'i5')")
            con.commit()

        # HTML-Filter testen
        for rk in ["30d", "90d", "6m", "1y", "all"]:
            r = self.client.get(f"/stats?range={rk}")
            self.assertEqual(r.status_code, 200)

        # JSON-API testen
        r_api = self.client.get("/api/stats?range=90d")
        self.assertEqual(r_api.status_code, 200)
        data = json.loads(r_api.data)

        self.assertEqual(data["range_key"], "90d")
        self.assertEqual(data["kpis"]["current_weight"], 86.0)
        self.assertAlmostEqual(data["kpis"]["all_time_low"], 86.0)
        self.assertAlmostEqual(data["kpis"]["all_time_high"], 92.0)
        self.assertIsNotNone(data["kpis"]["pace_per_week"])
        self.assertEqual(data["injections"]["total_shots_all"], 5)
        self.assertEqual(data["injections"]["current_dose"], 5.0)
        self.assertGreater(data["injections"]["current_level"], 0.0)

        # Einstichstellen-Verteilung
        sites = data["charts"]["sites"]
        self.assertGreater(len(sites), 0)
        # Wochentage entfernt
        self.assertNotIn("weekdays", data["charts"])

        # Etappen-Fortschritt in API
        self.assertIn("milestones", data)
        self.assertTrue(data["milestones"]["valid"])
        self.assertEqual(len(data["milestones"]["stages"]), 8)

        # Prüfe HTML auf Etappen-Fortschritt und keine Wochentagsmuster
        r_html = self.client.get("/stats")
        self.assertIn("Etappen-Fortschritt", r_html.text)
        self.assertIn("Alle 8 Etappenziele anzeigen", r_html.text)
        self.assertNotIn("Wochentags-Muster beim Wiegen", r_html.text)
        self.assertNotIn("chartWeekdays", r_html.text)

    def test_settings_bmi_30_suggestion_and_manual_goal_precedence(self):
        """Prüfe Einstellungen auf automatischen BMI-30-Vorschlag und manuelle Ziel-Priorität."""
        # 1. GET /settings mit Standardgröße (175 cm)
        r = self.client.get("/settings")
        self.assertEqual(r.status_code, 200)
        # 175 cm -> 30.0 * (1.75^2) = 91.875 -> 91.9 kg
        self.assertIn("Adipositas verlassen ab", r.text)
        self.assertIn("91.9", r.text)

        # 2. Manuelles Ziel setzen (z. B. 75 kg)
        r_post = self.client.post("/settings", data={
            "height_cm": "175",
            "start_weight_kg": "100",
            "goal_weight_kg": "75.0",
            "dose_mg": "5",
            "interval_days": "7",
            "unit": "kg"
        }, follow_redirects=True)
        self.assertEqual(r_post.status_code, 200)

        # Zielgewicht bleibt manuell 75.0 kg und wurde nicht überschrieben
        with flask_app.app_context():
            s = db.get_settings(db.get_db())
            self.assertEqual(s["goal_weight_kg"], "75.0")


if __name__ == "__main__":
    unittest.main()
