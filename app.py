"""GLP-1 Tracker – Flask-App (Start: `python app.py` oder `gunicorn wsgi:app`)."""
import json
import math
import os
from datetime import datetime, timedelta

from flask import (Flask, Response, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)

import db
import importer
import stats_calc
from db import fnum, get_db, get_settings, save_setting

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "glp1-tracker-local-key")
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
app.teardown_appcontext(db.close_db)
db.init_db()

SITES = ["Bauch links", "Bauch rechts", "Oberschenkel links", "Oberschenkel rechts",
         "Oberarm links", "Oberarm rechts", "Gesäß links", "Gesäß rechts"]
_IMPORT_CACHE = {}


def now_local():
    return datetime.now().replace(microsecond=0)


def parse_ts(value):
    value = (value or "").strip().replace(" ", "T")
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%dT%H:%M")
    except ValueError:
        return None


def level_at(injs, t, hl, abs_hl, f):
    """Geschätzter Wirkstoffspiegel (mg) – Ein-Kompartiment-Modell mit Absorption."""
    ke, ka = math.log(2) / max(hl, 0.1), math.log(2) / max(abs_hl, 0.01)
    if abs(ka - ke) < 1e-6:
        ka += 1e-4
    total = 0.0
    for ts, dose in injs:
        dt = (t - ts).total_seconds() / 86400
        if dt >= 0:
            total += dose * f * ka / (ka - ke) * (math.exp(-ke * dt) - math.exp(-ka * dt))
    return total


@app.context_processor
def inject_globals():
    return {"nav_settings": get_settings(get_db()), "sites": SITES}


# ------------------------------------------------------------------ Dashboard
@app.route("/")
def dashboard():
    con = get_db()
    s = get_settings(con)
    weights = con.execute("SELECT * FROM weights ORDER BY ts").fetchall()
    injs = con.execute("SELECT * FROM injections ORDER BY ts").fetchall()
    last_w = weights[-1] if weights else None
    start_w = fnum(s["start_weight_kg"]) or (weights[0]["weight_kg"] if weights else None)
    goal = fnum(s["goal_weight_kg"])
    h = fnum(s["height_cm"])
    bmi = round(last_w["weight_kg"] / ((h / 100) ** 2), 1) if last_w and h else None
    lost = round(start_w - last_w["weight_kg"], 1) if start_w and last_w else None
    to_goal = round(last_w["weight_kg"] - goal, 1) if goal and last_w else None

    interval = fnum(s["interval_days"], 7)
    next_due = status = None
    if injs:
        last = datetime.fromisoformat(injs[-1]["ts"])
        next_due = last + timedelta(days=interval)
        diff = (next_due - now_local()).total_seconds() / 86400
        tol = fnum(s["late_tolerance_days"], 1)
        status = "überfällig" if diff < -tol else ("fällig" if diff <= 0 else "geplant")
    pen = db.active_pen(con)
    pen_info = None
    if pen:
        used = con.execute("SELECT COALESCE(SUM(dose_mg),0) u FROM injections WHERE pen_id=?", (pen["id"],)).fetchone()["u"]
        pen_info = {"name": pen["name"] or "Pen #%d" % pen["id"], "used": used, "total": pen["total_mg"],
                    "left": max(pen["total_mg"] - used, 0)}
    return render_template("dashboard.html", s=s, last_w=last_w, bmi=bmi, lost=lost, to_goal=to_goal,
                           next_due=next_due, status=status, pen=pen_info, n_inj=len(injs),
                           last_inj=injs[-1] if injs else None)


@app.route("/api/chart")
def api_chart():
    con = get_db()
    s = get_settings(con)
    weights = [{"x": r["ts"], "y": r["weight_kg"]} for r in con.execute("SELECT ts, weight_kg FROM weights ORDER BY ts")]
    rows = con.execute("SELECT ts, dose_mg FROM injections ORDER BY ts").fetchall()
    injs = [(datetime.fromisoformat(r["ts"]), r["dose_mg"]) for r in rows]
    levels = []
    if injs:
        start = injs[0][0] - timedelta(days=1)
        end = max(now_local(), injs[-1][0]) + timedelta(days=fnum(s["interval_days"], 7))
        hl, ahl = fnum(s["half_life_days"], 5), fnum(s["absorption_half_life_days"], 0.5)
        f = fnum(s["bioavailability_pct"], 80) / 100
        step = max(int((end - start).days / 300), 1) * 6  # Stunden
        t = start
        while t <= end:
            levels.append({"x": t.strftime("%Y-%m-%dT%H:%M"), "y": round(level_at(injs, t, hl, ahl, f), 3)})
            t += timedelta(hours=step)
    return jsonify(weights=weights, levels=levels,
                   injections=[{"x": r["ts"], "y": r["dose_mg"]} for r in rows],
                   goal=fnum(s["goal_weight_kg"]))


# ------------------------------------------------------------------ Schnell-Eingabe (Mobil)
@app.route("/quick", methods=["GET", "POST"])
def quick():
    con = get_db()
    s = get_settings(con)
    if request.method == "POST":
        ts = parse_ts(request.form.get("ts")) or now_local().strftime("%Y-%m-%dT%H:%M")
        mode = request.form.get("mode", "both")
        saved_parts = []

        # 1. Gewicht
        if mode in ("both", "weight") and request.form.get("weight"):
            kg = fnum(request.form.get("weight"))
            if kg and s["unit"] == "lbs":
                kg *= importer.LBS_TO_KG
            if kg and 20 <= kg <= 400:
                kg = round(kg, 2)
                notes = request.form.get("weight_notes", "").strip()
                cur = con.execute(
                    "INSERT OR IGNORE INTO weights(ts,weight_kg,notes,source,dedup_key) VALUES (?,?,?,?,?)",
                    (ts, kg, notes, "schnell", db.weight_key(ts, kg)))
                con.commit()
                if cur.rowcount:
                    saved_parts.append(f"Gewicht {kg} {s['unit']}")
                else:
                    saved_parts.append(f"Gewicht {kg} {s['unit']} (bereits vorhanden)")
            elif kg:
                flash("Ungültiges Gewicht angegeben (20–400 kg).", "err")

        # 2. Injektion
        if mode in ("both", "inj") and request.form.get("dose_mg"):
            dose = fnum(request.form.get("dose_mg"))
            if dose and dose > 0:
                site = request.form.get("site", "").strip()
                notes = request.form.get("inj_notes", "").strip()
                pen_id = db.pen_for_date(con, ts)
                cur = con.execute(
                    "INSERT OR IGNORE INTO injections(ts,dose_mg,site,medication,pen_id,notes,source,dedup_key) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (ts, dose, site, s["medication"], pen_id, notes, "schnell", db.inj_key(ts, dose)))
                con.commit()
                site_txt = f" ({site})" if site else ""
                if cur.rowcount:
                    saved_parts.append(f"Injektion {dose} mg{site_txt}")
                else:
                    saved_parts.append(f"Injektion {dose} mg{site_txt} (bereits vorhanden)")
            elif dose is not None:
                flash("Bitte eine gültige Dosis angeben.", "err")

        # 3. Optionale Tageswerte
        cal = fnum(request.form.get("calories"))
        prot = fnum(request.form.get("protein_g"))
        wat = fnum(request.form.get("water_ml"))
        if cal is not None or prot is not None or wat is not None:
            d_str = ts[:10]
            con.execute(
                "INSERT INTO daily(date,calories,protein_g,water_ml) VALUES (?,?,?,?) "
                "ON CONFLICT(date) DO UPDATE SET "
                "calories=COALESCE(excluded.calories, daily.calories), "
                "protein_g=COALESCE(excluded.protein_g, daily.protein_g), "
                "water_ml=COALESCE(excluded.water_ml, daily.water_ml)",
                (d_str, cal, prot, wat))
            con.commit()
            saved_parts.append("Tageswerte")

        # 4. Optionale Messung
        waist = fnum(request.form.get("waist_cm"))
        if waist is not None:
            d_str = ts[:10]
            con.execute(
                "INSERT INTO measurements(date,waist_cm) VALUES (?,?) "
                "ON CONFLICT(date) DO UPDATE SET waist_cm=excluded.waist_cm",
                (d_str, waist))
            con.commit()
            saved_parts.append(f"Taille {waist} cm")

        if saved_parts:
            flash(f"Gespeichert: {', '.join(saved_parts)}.", "ok")
        else:
            flash("Keine Werte zum Speichern eingegeben.", "err")

        return redirect(url_for("quick"))

    weights = con.execute("SELECT * FROM weights ORDER BY ts DESC LIMIT 1").fetchall()
    last_w = weights[0] if weights else None
    injs = con.execute("SELECT * FROM injections ORDER BY ts DESC LIMIT 1").fetchall()
    last_inj = injs[0] if injs else None

    last_site = last_inj["site"] if last_inj else ""
    nxt = SITES[(SITES.index(last_site) + 1) % len(SITES)] if last_site in SITES else SITES[0]

    return render_template(
        "quick.html",
        s=s,
        now=now_local().strftime("%Y-%m-%dT%H:%M"),
        last_w=last_w,
        last_inj=last_inj,
        next_site=nxt
    )


# ------------------------------------------------------------------ Statistiken
@app.route("/stats")
def stats():
    con = get_db()
    s = get_settings(con)
    range_key = request.args.get("range", "all").strip().lower()
    if range_key not in ("30d", "90d", "6m", "1y", "all"):
        range_key = "all"

    weights_rows = con.execute("SELECT * FROM weights ORDER BY ts").fetchall()
    injs_rows = con.execute("SELECT * FROM injections ORDER BY ts").fetchall()
    pens_rows = con.execute("SELECT * FROM pens ORDER BY start_date DESC, id DESC").fetchall()

    stats_data = stats_calc.compute_all_stats(weights_rows, injs_rows, pens_rows, s, range_key=range_key)

    return render_template(
        "stats.html",
        s=s,
        current_range=range_key,
        kpis=stats_data["kpis"],
        injs=stats_data["injections"],
        charts=stats_data["charts"],
        milestones=stats_data["milestones"],
        stats_json=json.dumps(stats_data)
    )


@app.route("/api/stats")
def api_stats():
    con = get_db()
    s = get_settings(con)
    range_key = request.args.get("range", "all").strip().lower()
    if range_key not in ("30d", "90d", "6m", "1y", "all"):
        range_key = "all"

    weights_rows = con.execute("SELECT * FROM weights ORDER BY ts").fetchall()
    injs_rows = con.execute("SELECT * FROM injections ORDER BY ts").fetchall()
    pens_rows = con.execute("SELECT * FROM pens ORDER BY start_date DESC, id DESC").fetchall()

    stats_data = stats_calc.compute_all_stats(weights_rows, injs_rows, pens_rows, s, range_key=range_key)
    return jsonify(stats_data)


# ------------------------------------------------------------------ Injektionen
@app.route("/injections", methods=["GET", "POST"])
def injections():
    con = get_db()
    s = get_settings(con)
    if request.method == "POST":
        ts = parse_ts(request.form.get("ts")) or now_local().strftime("%Y-%m-%dT%H:%M")
        dose = fnum(request.form.get("dose_mg"))
        if not dose or dose <= 0:
            flash("Bitte eine gültige Dosis angeben.", "err")
        else:
            cur = con.execute(
                "INSERT OR IGNORE INTO injections(ts,dose_mg,site,medication,pen_id,notes,source,dedup_key) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (ts, dose, request.form.get("site", ""), s["medication"], db.pen_for_date(con, ts),
                 request.form.get("notes", ""), "manuell", db.inj_key(ts, dose)))
            con.commit()
            flash("Injektion gespeichert." if cur.rowcount else "Diese Injektion existiert bereits.", "ok")
        return redirect(url_for("injections"))
    rows = con.execute("SELECT i.*, p.name AS pen FROM injections i LEFT JOIN pens p ON p.id=i.pen_id "
                       "ORDER BY ts DESC").fetchall()
    last_site = rows[0]["site"] if rows else ""
    nxt = SITES[(SITES.index(last_site) + 1) % len(SITES)] if last_site in SITES else SITES[0]
    return render_template("injections.html", rows=rows, s=s, now=now_local().strftime("%Y-%m-%dT%H:%M"), next_site=nxt)


@app.route("/injections/<int:i>/delete", methods=["POST"])
def injection_delete(i):
    get_db().execute("DELETE FROM injections WHERE id=?", (i,))
    get_db().commit()
    return redirect(url_for("injections"))


# ------------------------------------------------------------------ Gewicht
@app.route("/weights", methods=["GET", "POST"])
def weights():
    con = get_db()
    s = get_settings(con)
    if request.method == "POST":
        ts = parse_ts(request.form.get("ts")) or now_local().strftime("%Y-%m-%dT%H:%M")
        kg = fnum(request.form.get("weight"))
        if kg and s["unit"] == "lbs":
            kg *= importer.LBS_TO_KG
        if not kg or not 20 <= kg <= 400:
            flash("Bitte ein plausibles Gewicht angeben.", "err")
        else:
            kg = round(kg, 2)
            con.execute("INSERT OR IGNORE INTO weights(ts,weight_kg,notes,source,dedup_key) VALUES (?,?,?,?,?)",
                        (ts, kg, request.form.get("notes", ""), "manuell", db.weight_key(ts, kg)))
            con.commit()
            flash("Gewicht gespeichert.", "ok")
        return redirect(url_for("weights"))
    rows = con.execute("SELECT * FROM weights ORDER BY ts DESC").fetchall()
    return render_template("weights.html", rows=rows, s=s, now=now_local().strftime("%Y-%m-%dT%H:%M"))


@app.route("/weights/<int:i>/delete", methods=["POST"])
def weight_delete(i):
    get_db().execute("DELETE FROM weights WHERE id=?", (i,))
    get_db().commit()
    return redirect(url_for("weights"))


# ------------------------------------------------------------------ Pens
@app.route("/pens", methods=["GET", "POST"])
def pens():
    con = get_db()
    s = get_settings(con)
    if request.method == "POST":
        con.execute("INSERT INTO pens(name,strength_mg,total_mg,start_date,end_date,notes) VALUES (?,?,?,?,?,?)",
                    (request.form.get("name", ""), fnum(request.form.get("strength_mg"), 15),
                     fnum(request.form.get("total_mg"), 60),
                     request.form.get("start_date") or now_local().strftime("%Y-%m-%d"),
                     request.form.get("end_date") or None, request.form.get("notes", "")))
        con.commit()
        flash("Pen gespeichert.", "ok")
        return redirect(url_for("pens"))
    rows = con.execute("SELECT p.*, COALESCE((SELECT SUM(dose_mg) FROM injections WHERE pen_id=p.id),0) AS used "
                       "FROM pens p ORDER BY start_date DESC, id DESC").fetchall()
    return render_template("pens.html", rows=rows, s=s, today=now_local().strftime("%Y-%m-%d"))


@app.route("/pens/<int:i>/end", methods=["POST"])
def pen_end(i):
    get_db().execute("UPDATE pens SET end_date=? WHERE id=?", (now_local().strftime("%Y-%m-%d"), i))
    get_db().commit()
    return redirect(url_for("pens"))


@app.route("/pens/<int:i>/delete", methods=["POST"])
def pen_delete(i):
    get_db().execute("DELETE FROM pens WHERE id=?", (i,))
    get_db().commit()
    return redirect(url_for("pens"))


# ------------------------------------------------------------------ Tageswerte & Messungen
@app.route("/daily", methods=["GET", "POST"])
def daily():
    con = get_db()
    if request.method == "POST":
        d = request.form.get("date") or now_local().strftime("%Y-%m-%d")
        con.execute("INSERT INTO daily(date,calories,protein_g,water_ml) VALUES (?,?,?,?) "
                    "ON CONFLICT(date) DO UPDATE SET calories=excluded.calories, protein_g=excluded.protein_g, "
                    "water_ml=excluded.water_ml",
                    (d, fnum(request.form.get("calories")), fnum(request.form.get("protein_g")),
                     fnum(request.form.get("water_ml"))))
        con.commit()
        flash("Tageswerte gespeichert.", "ok")
        return redirect(url_for("daily"))
    rows = con.execute("SELECT * FROM daily ORDER BY date DESC LIMIT 200").fetchall()
    return render_template("daily.html", rows=rows, today=now_local().strftime("%Y-%m-%d"))


@app.route("/daily/<date>/delete", methods=["POST"])
def daily_delete(date):
    get_db().execute("DELETE FROM daily WHERE date=?", (date,))
    get_db().commit()
    return redirect(url_for("daily"))


@app.route("/measurements", methods=["GET", "POST"])
def measurements():
    con = get_db()
    cols = ["waist_cm", "hip_cm", "chest_cm", "arm_cm", "thigh_cm", "bodyfat_pct"]
    if request.method == "POST":
        d = request.form.get("date") or now_local().strftime("%Y-%m-%d")
        vals = [fnum(request.form.get(c)) for c in cols]
        con.execute("INSERT INTO measurements(date,%s,notes) VALUES (?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(date) DO UPDATE SET %s, notes=excluded.notes" % (
                        ",".join(cols), ",".join("%s=excluded.%s" % (c, c) for c in cols)),
                    [d] + vals + [request.form.get("notes", "")])
        con.commit()
        flash("Messung gespeichert.", "ok")
        return redirect(url_for("measurements"))
    rows = con.execute("SELECT * FROM measurements ORDER BY date DESC").fetchall()
    return render_template("measurements.html", rows=rows, today=now_local().strftime("%Y-%m-%d"))


@app.route("/measurements/<int:i>/delete", methods=["POST"])
def measurement_delete(i):
    get_db().execute("DELETE FROM measurements WHERE id=?", (i,))
    get_db().commit()
    return redirect(url_for("measurements"))


# ------------------------------------------------------------------ Einstellungen
@app.route("/settings", methods=["GET", "POST"])
def settings():
    con = get_db()
    if request.method == "POST":
        for k in db.DEFAULT_SETTINGS:
            if k in request.form:
                save_setting(con, k, request.form[k].strip())
        con.commit()
        flash("Einstellungen gespeichert.", "ok")
        return redirect(url_for("settings"))
    s = get_settings(con)
    h = fnum(s.get("height_cm"))
    bmi_30_weight = round(30.0 * ((h / 100.0) ** 2), 1) if h and h > 0 else None
    return render_template("settings.html", s=s, bmi_30_weight=bmi_30_weight)


# ------------------------------------------------------------------ Import / Export
@app.route("/import", methods=["GET", "POST"])
def import_start():
    if request.method == "POST":
        f = request.files.get("file")
        if not f or not f.filename:
            flash("Bitte eine CSV-Datei auswählen.", "err")
            return redirect(url_for("import_start"))
        try:
            a = importer.analyze(f.read())
        except Exception as exc:
            flash("Datei konnte nicht gelesen werden: %s" % exc, "err")
            return redirect(url_for("import_start"))
        token = os.urandom(8).hex()
        _IMPORT_CACHE[token] = a
        while len(_IMPORT_CACHE) > 5:
            _IMPORT_CACHE.pop(next(iter(_IMPORT_CACHE)))
        return redirect(url_for("import_map", token=token))
    return render_template("import.html")


@app.route("/import/<token>", methods=["GET", "POST"])
def import_map(token):
    a = _IMPORT_CACHE.get(token)
    if not a:
        flash("Import-Sitzung abgelaufen – bitte Datei erneut hochladen.", "err")
        return redirect(url_for("import_start"))
    mapping = dict(a["mapping"])
    options = {"date_order": a["date_order"], "weight_unit": "auto", "assign_pens": True}
    if request.method == "POST":
        mapping = {}
        for field in importer.FIELDS:
            v = request.form.get("map_" + field, "")
            if v.isdigit():
                mapping[field] = int(v)
        options = {"date_order": request.form.get("date_order", "DMY"),
                   "weight_unit": request.form.get("weight_unit", "auto"),
                   "assign_pens": bool(request.form.get("assign_pens")),
                   "medication": request.form.get("medication", "").strip()}
        if request.form.get("action") == "import":
            res = importer.run_import(get_db(), a, mapping, options)
            _IMPORT_CACHE.pop(token, None)
            return render_template("import_result.html", res=res)
    prev = importer.preview_rows(a, mapping, options)
    return render_template("import_map.html", a=a, mapping=mapping, options=options, prev=prev,
                           fields=importer.FIELDS, token=token)


@app.route("/export.csv")
def export_csv():
    return Response(importer.export_rows(get_db()), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=mj_tracker_export.csv"})


@app.errorhandler(413)
def too_large(_e):
    flash("Datei zu groß (max. 10 MB).", "err")
    return redirect(url_for("import_start"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
