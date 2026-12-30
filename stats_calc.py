"""GLP-1 Tracker – Berechnungslogik für Statistiken, Trends & Pharmakokinetik."""
import math
from datetime import datetime, timedelta

from db import fnum

def parse_dt(val):
    if not val:
        return None
    val = str(val).strip().replace(" ", "T")
    try:
        if len(val) == 10:
            return datetime.fromisoformat(val + "T00:00")
        return datetime.fromisoformat(val[:16])
    except ValueError:
        return None


def level_at_t(injs, t, hl, abs_hl, f):
    """Geschätzter Wirkstoffspiegel (mg) – Ein-Kompartiment-Modell mit Absorption."""
    ke = math.log(2) / max(hl, 0.1)
    ka = math.log(2) / max(abs_hl, 0.01)
    if abs(ka - ke) < 1e-6:
        ka += 1e-4
    total = 0.0
    for dt_inj, dose in injs:
        dt = (t - dt_inj).total_seconds() / 86400.0
        if dt >= 0:
            total += dose * f * (ka / (ka - ke)) * (math.exp(-ke * dt) - math.exp(-ka * dt))
    return max(0.0, total)


def get_range_cutoff(range_key, now_dt):
    """Gibt das Startdatum für den gewählten Filter zurück oder None für 'all'."""
    rk = (range_key or "all").lower().strip()
    if rk == "30d":
        return now_dt - timedelta(days=30)
    elif rk == "90d":
        return now_dt - timedelta(days=90)
    elif rk == "6m":
        return now_dt - timedelta(days=182)
    elif rk == "1y":
        return now_dt - timedelta(days=365)
    return None


def bmi_category(bmi):
    if bmi is None:
        return ""
    if bmi < 18.5:
        return "Untergewicht"
    elif bmi < 25.0:
        return "Normalgewicht"
    elif bmi < 30.0:
        return "Übergewicht (Präadipositas)"
    elif bmi < 35.0:
        return "Adipositas Grad I"
    elif bmi < 40.0:
        return "Adipositas Grad II"
    else:
        return "Adipositas Grad III"


def linear_regression(points):
    """Lineare Regression (Least Squares). points = [(x_days, y_weight)]."""
    n = len(points)
    if n < 2:
        return None, None
    sum_x = sum(p[0] for p in points)
    sum_y = sum(p[1] for p in points)
    sum_xy = sum(p[0] * p[1] for p in points)
    sum_xx = sum(p[0] * p[0] for p in points)
    denominator = (n * sum_xx - sum_x * sum_x)
    if abs(denominator) < 1e-9:
        return 0.0, sum_y / n
    slope = (n * sum_xy - sum_x * sum_y) / denominator
    intercept = (sum_y - slope * sum_x) / n
    return slope, intercept


def calculate_milestones(parsed_weights, start_w, manual_goal_w, current_w, height_cm=None):
    """Berechnet den 8-Stufen-Etappenfortschritt.

    Teilt die Differenz (Startgewicht - Zielgewicht) in 8 gleiche Etappen (je 12,5%).
    Die letzte Etappe entspricht exakt dem Zielgewicht.
    Ein manuell gesetztes goal_weight_kg hat IMMER Vorrang vor einem BMI-30-Vorschlag.
    """
    bmi_30_weight = None
    if height_cm and height_cm > 0:
        bmi_30_weight = round(30.0 * ((height_cm / 100.0) ** 2), 1)

    effective_goal = None
    goal_is_manual = False
    if manual_goal_w is not None:
        effective_goal = manual_goal_w
        goal_is_manual = True
    elif bmi_30_weight is not None and start_w is not None and start_w > bmi_30_weight:
        effective_goal = bmi_30_weight
        goal_is_manual = False

    # Absicherung gegen ungültige / fehlende Werte
    if not parsed_weights or current_w is None:
        return {
            "valid": False,
            "fallback_message": "Noch keine Gewichtseinträge vorhanden.",
            "stages": [],
            "current_stage_num": None,
            "current_stage_target": None,
            "stages_reached_count": 0,
            "total_stages": 8,
            "remaining_kg_current_stage": None,
            "total_lost_kg": None,
            "total_progress_pct": None,
            "remaining_kg_goal": None,
            "start_weight": start_w,
            "goal_weight": effective_goal,
            "goal_is_manual": goal_is_manual,
            "bmi_30_weight": bmi_30_weight,
        }

    if start_w is None:
        return {
            "valid": False,
            "fallback_message": "Bitte trage ein Startgewicht in den Einstellungen ein.",
            "stages": [],
            "current_stage_num": None,
            "current_stage_target": None,
            "stages_reached_count": 0,
            "total_stages": 8,
            "remaining_kg_current_stage": None,
            "total_lost_kg": None,
            "total_progress_pct": None,
            "remaining_kg_goal": None,
            "start_weight": None,
            "goal_weight": effective_goal,
            "goal_is_manual": goal_is_manual,
            "bmi_30_weight": bmi_30_weight,
        }

    if effective_goal is None:
        return {
            "valid": False,
            "fallback_message": "Bitte definiere ein Zielgewicht in den Einstellungen.",
            "stages": [],
            "current_stage_num": None,
            "current_stage_target": None,
            "stages_reached_count": 0,
            "total_stages": 8,
            "remaining_kg_current_stage": None,
            "total_lost_kg": round(start_w - current_w, 2),
            "total_progress_pct": None,
            "remaining_kg_goal": None,
            "start_weight": start_w,
            "goal_weight": None,
            "goal_is_manual": False,
            "bmi_30_weight": bmi_30_weight,
        }

    if start_w <= effective_goal:
        return {
            "valid": False,
            "fallback_message": "Das Startgewicht liegt bereits bei oder unter dem Zielgewicht.",
            "stages": [],
            "current_stage_num": None,
            "current_stage_target": None,
            "stages_reached_count": 0,
            "total_stages": 8,
            "remaining_kg_current_stage": None,
            "total_lost_kg": round(start_w - current_w, 2),
            "total_progress_pct": 100.0 if current_w <= effective_goal else 0.0,
            "remaining_kg_goal": max(0.0, round(current_w - effective_goal, 2)),
            "start_weight": start_w,
            "goal_weight": effective_goal,
            "goal_is_manual": goal_is_manual,
            "bmi_30_weight": bmi_30_weight,
        }

    total_diff = start_w - effective_goal
    step = total_diff / 8.0

    raw_stages = []
    for i in range(1, 9):
        if i == 8:
            target_weight = round(effective_goal, 2)
        else:
            target_weight = round(start_w - (step * i), 2)

        first_reached = next((w for w in parsed_weights if w["weight_kg"] <= target_weight), None)
        reached = first_reached is not None
        reached_date = first_reached["dt"].strftime("%d.%m.%Y") if first_reached else None
        reached_ts = first_reached["ts"] if first_reached else None

        raw_stages.append({
            "num": i,
            "pct_step": round(i * 12.5, 1),
            "target_weight": target_weight,
            "reached": reached,
            "reached_date": reached_date,
            "reached_ts": reached_ts,
            "rem_kg": max(0.0, round(current_w - target_weight, 2)),
            "is_last": (i == 8),
        })

    stages_reached = sum(1 for s in raw_stages if s["reached"])
    if stages_reached < 8:
        current_stage_num = stages_reached + 1
    else:
        current_stage_num = 8

    stages = []
    for s in raw_stages:
        num = s["num"]
        is_curr = (num == current_stage_num)
        if s["reached"]:
            fill_pct = 100.0
        elif num > current_stage_num:
            fill_pct = 0.0
        else:
            prev_bound = start_w if num == 1 else raw_stages[num - 2]["target_weight"]
            stage_span = prev_bound - s["target_weight"]
            progress = prev_bound - current_w
            if stage_span > 0:
                fill_pct = max(0.0, min(100.0, round((progress / stage_span) * 100.0, 1)))
            else:
                fill_pct = 0.0

        stages.append({
            **s,
            "fill_pct": fill_pct,
            "is_current": is_curr,
        })

    cur_target = stages[current_stage_num - 1]["target_weight"]
    remaining_kg_current = max(0.0, round(current_w - cur_target, 2))
    total_lost_kg = round(start_w - current_w, 2)
    total_progress_pct = round(max(0.0, min(100.0, ((start_w - current_w) / total_diff) * 100.0)), 1)
    remaining_kg_goal = max(0.0, round(current_w - effective_goal, 2))

    return {
        "valid": True,
        "fallback_message": "",
        "start_weight": start_w,
        "goal_weight": effective_goal,
        "goal_is_manual": goal_is_manual,
        "total_stages": 8,
        "stages_reached_count": stages_reached,
        "current_stage_num": current_stage_num,
        "current_stage_target": cur_target,
        "remaining_kg_current_stage": remaining_kg_current,
        "total_lost_kg": total_lost_kg,
        "total_progress_pct": total_progress_pct,
        "remaining_kg_goal": remaining_kg_goal,
        "bmi_30_weight": bmi_30_weight,
        "stages": stages,
    }


def compute_all_stats(weights_rows, injs_rows, pens_rows, settings, range_key="all", now_dt=None):
    """Berechnet alle Kennzahlen, Trends und Diagrammdaten."""
    if now_dt is None:
        now_dt = datetime.now().replace(microsecond=0)

    # 1. Daten sortieren & parsen
    parsed_weights = []
    for r in weights_rows:
        dt = parse_dt(r["ts"])
        kg = fnum(r["weight_kg"])
        if dt and kg and 20 <= kg <= 400:
            parsed_weights.append({
                "id": r["id"] if "id" in r.keys() else None,
                "ts": r["ts"],
                "dt": dt,
                "weight_kg": round(kg, 2),
                "notes": r["notes"] if "notes" in r.keys() else ""
            })
    parsed_weights.sort(key=lambda x: x["dt"])

    parsed_injs = []
    for r in injs_rows:
        dt = parse_dt(r["ts"])
        dose = fnum(r["dose_mg"])
        if dt and dose and dose > 0:
            parsed_injs.append({
                "id": r["id"] if "id" in r.keys() else None,
                "ts": r["ts"],
                "dt": dt,
                "dose_mg": round(dose, 2),
                "site": r["site"] if "site" in r.keys() else "",
                "pen_id": r["pen_id"] if "pen_id" in r.keys() else None,
                "notes": r["notes"] if "notes" in r.keys() else ""
            })
    parsed_injs.sort(key=lambda x: x["dt"])

    # 2. Zeitraum-Filter anwenden
    cutoff = get_range_cutoff(range_key, now_dt)
    filtered_weights = [w for w in parsed_weights if cutoff is None or w["dt"] >= cutoff]
    filtered_injs = [i for i in parsed_injs if cutoff is None or i["dt"] >= cutoff]

    # 3. Gewicht-KPIs
    height_cm = fnum(settings.get("height_cm"))
    bmi_30_weight = None
    bmi_30_hint = None
    if height_cm and height_cm > 0:
        bmi_30_weight = round(30.0 * ((height_cm / 100.0) ** 2), 1)
        bmi_30_hint = f"Adipositas verlassen ab {str(bmi_30_weight).replace('.', ',')} kg"

    start_w = fnum(settings.get("start_weight_kg"))
    if start_w is None and parsed_weights:
        start_w = parsed_weights[0]["weight_kg"]

    goal_w = fnum(settings.get("goal_weight_kg"))

    current_w = parsed_weights[-1]["weight_kg"] if parsed_weights else None
    current_w_date = parsed_weights[-1]["dt"].strftime("%d.%m.%Y") if parsed_weights else None

    # Delta zum vorherigen Eintrag
    weight_delta_prev = None
    if len(parsed_weights) >= 2:
        weight_delta_prev = round(parsed_weights[-1]["weight_kg"] - parsed_weights[-2]["weight_kg"], 2)

    total_lost = round(start_w - current_w, 2) if (start_w is not None and current_w is not None) else None
    rem_to_goal = round(current_w - goal_w, 2) if (goal_w is not None and current_w is not None) else None

    # Etappen-Fortschritt (8 gleichmäßige Stufen)
    milestones = calculate_milestones(parsed_weights, start_w, goal_w, current_w, height_cm)

    # BMI
    bmi = None
    bmi_cat = ""
    if current_w and height_cm and height_cm > 0:
        bmi = round(current_w / ((height_cm / 100.0) ** 2), 1)
        bmi_cat = bmi_category(bmi)

    # Tiefstwert (All-Time Low) & Höchstwert (All-Time High)
    all_time_low = None
    all_time_low_date = None
    all_time_high = None
    all_time_high_date = None
    all_time_span = None
    if parsed_weights:
        min_p = min(parsed_weights, key=lambda x: x["weight_kg"])
        max_p = max(parsed_weights, key=lambda x: x["weight_kg"])
        all_time_low = min_p["weight_kg"]
        all_time_low_date = min_p["dt"].strftime("%d.%m.%Y")
        all_time_high = max_p["weight_kg"]
        all_time_high_date = max_p["dt"].strftime("%d.%m.%Y")
        all_time_span = round(all_time_high - all_time_low, 2)

    # Perioden-Tiefstwert & Höchstwert
    period_low = None
    period_low_date = None
    period_high = None
    period_high_date = None
    period_span = None
    if filtered_weights:
        p_min = min(filtered_weights, key=lambda x: x["weight_kg"])
        p_max = max(filtered_weights, key=lambda x: x["weight_kg"])
        period_low = p_min["weight_kg"]
        period_low_date = p_min["dt"].strftime("%d.%m.%Y")
        period_high = p_max["weight_kg"]
        period_high_date = p_max["dt"].strftime("%d.%m.%Y")
        period_span = round(period_high - period_low, 2)

    # Tempo (kg/Woche, kg/Monat) im gefilterten Zeitraum
    pace_per_week = None
    pace_per_month = None
    if len(filtered_weights) >= 2:
        first_fw = filtered_weights[0]
        last_fw = filtered_weights[-1]
        days_diff = (last_fw["dt"] - first_fw["dt"]).total_seconds() / 86400.0
        if days_diff >= 1.0:
            weight_diff = last_fw["weight_kg"] - first_fw["weight_kg"]
            pace_per_week = round((weight_diff / days_diff) * 7.0, 2)
            pace_per_month = round((weight_diff / days_diff) * 30.4375, 2)

    # 4. Trendlinie & Regression
    trend_slope_per_week = None
    estimated_goal_date = None
    trend_line_points = []
    if len(filtered_weights) >= 2:
        t0 = filtered_weights[0]["dt"]
        pts = [((w["dt"] - t0).total_seconds() / 86400.0, w["weight_kg"]) for w in filtered_weights]
        slope, intercept = linear_regression(pts)
        if slope is not None and intercept is not None:
            trend_slope_per_week = round(slope * 7.0, 2)
            for w in filtered_weights:
                days_from_t0 = (w["dt"] - t0).total_seconds() / 86400.0
                reg_val = round(intercept + slope * days_from_t0, 2)
                trend_line_points.append({"x": w["ts"], "y": reg_val})

            # Zielgewicht-Prognose
            if goal_w is not None and current_w is not None and slope < -0.005 and current_w > goal_w:
                days_needed = (goal_w - current_w) / slope
                if 0 < days_needed < 365 * 10:  # Max 10 Jahre
                    target_dt = now_dt + timedelta(days=days_needed)
                    estimated_goal_date = target_dt.strftime("%d.%m.%Y")

    # 5. Gleitende Durchschnitte (7-Tage & 30-Tage)
    ma_7d_points = []
    ma_30d_points = []
    for w in filtered_weights:
        w_dt = w["dt"]
        # Finde alle Punkte in all_weights in den letzten 7 bzw. 30 Tagen vor w_dt
        pts_7 = [x["weight_kg"] for x in parsed_weights if 0 <= (w_dt - x["dt"]).total_seconds() / 86400.0 <= 7]
        pts_30 = [x["weight_kg"] for x in parsed_weights if 0 <= (w_dt - x["dt"]).total_seconds() / 86400.0 <= 30]
        if pts_7:
            ma_7d_points.append({"x": w["ts"], "y": round(sum(pts_7) / len(pts_7), 2)})
        if pts_30:
            ma_30d_points.append({"x": w["ts"], "y": round(sum(pts_30) / len(pts_30), 2)})

    # Aktueller 7-Tage- und 30-Tage-Schnitt
    current_ma_7d = None
    current_ma_30d = None
    if parsed_weights:
        recent_7 = [x["weight_kg"] for x in parsed_weights if 0 <= (now_dt - x["dt"]).total_seconds() / 86400.0 <= 7]
        recent_30 = [x["weight_kg"] for x in parsed_weights if 0 <= (now_dt - x["dt"]).total_seconds() / 86400.0 <= 30]
        if recent_7:
            current_ma_7d = round(sum(recent_7) / len(recent_7), 2)
        if recent_30:
            current_ma_30d = round(sum(recent_30) / len(recent_30), 2)

    # 6. Injektions- & Wirkstoff-Statistiken
    target_interval = fnum(settings.get("interval_days"), 7.0)
    late_tolerance = fnum(settings.get("late_tolerance_days"), 1.0)
    hl = fnum(settings.get("half_life_days"), 5.0)
    abs_hl = fnum(settings.get("absorption_half_life_days"), 0.5)
    bio_pct = fnum(settings.get("bioavailability_pct"), 80.0)
    f = bio_pct / 100.0

    total_shots_all = len(parsed_injs)
    total_shots_period = len(filtered_injs)
    total_mg_all = round(sum(i["dose_mg"] for i in parsed_injs), 2)
    total_mg_period = round(sum(i["dose_mg"] for i in filtered_injs), 2)

    # Dosis-Historie & Titration
    dose_history = []
    prev_dose = None
    for inj in parsed_injs:
        if inj["dose_mg"] != prev_dose:
            dose_history.append({
                "date": inj["dt"].strftime("%d.%m.%Y"),
                "ts": inj["ts"],
                "dose_mg": inj["dose_mg"],
                "prev_dose": prev_dose,
                "change": round(inj["dose_mg"] - (prev_dose or 0), 2) if prev_dose else 0
            })
            prev_dose = inj["dose_mg"]

    current_dose = parsed_injs[-1]["dose_mg"] if parsed_injs else fnum(settings.get("dose_mg"), 5.0)

    # Intervall-Treue
    avg_interval_days = None
    fidelity_pct = None
    min_interval = None
    max_interval = None
    intervals = []
    if len(parsed_injs) >= 2:
        for idx in range(1, len(parsed_injs)):
            diff_days = (parsed_injs[idx]["dt"] - parsed_injs[idx - 1]["dt"]).total_seconds() / 86400.0
            intervals.append(diff_days)
        if intervals:
            avg_interval_days = round(sum(intervals) / len(intervals), 1)
            min_interval = round(min(intervals), 1)
            max_interval = round(max(intervals), 1)
            on_time = [i for i in intervals if abs(i - target_interval) <= late_tolerance]
            fidelity_pct = round((len(on_time) / len(intervals)) * 100.0, 1)

    # Geschätzter Wirkstoffspiegel (Pharmakokinetik)
    inj_tuples = [(i["dt"], i["dose_mg"]) for i in parsed_injs]
    current_level = round(level_at_t(inj_tuples, now_dt, hl, abs_hl, f), 2) if inj_tuples else 0.0

    peak_level = 0.0
    trough_level = 0.0
    level_series = []
    if parsed_injs:
        calc_start = cutoff if cutoff is not None else (parsed_injs[0]["dt"] - timedelta(days=1))
        calc_end = max(now_dt, parsed_injs[-1]["dt"]) + timedelta(days=int(target_interval))
        step_hours = max(1, int((calc_end - calc_start).total_seconds() / 3600.0 / 250.0))
        cur_t = calc_start
        all_levels_in_range = []
        while cur_t <= calc_end:
            val = level_at_t(inj_tuples, cur_t, hl, abs_hl, f)
            all_levels_in_range.append(val)
            level_series.append({"x": cur_t.strftime("%Y-%m-%dT%H:%M"), "y": round(val, 3)})
            cur_t += timedelta(hours=step_hours)
        if all_levels_in_range:
            peak_level = round(max(all_levels_in_range), 2)
            # Talspiegel (Trough): Trough vor der letzten Injektion oder aktuell vor nächster Injektion
            if len(parsed_injs) >= 2:
                # Spiegel kurz vor jeder Injektion (ab Injektion 2)
                troughs = [level_at_t(inj_tuples, i["dt"] - timedelta(minutes=15), hl, abs_hl, f) for i in parsed_injs[1:]]
                trough_level = round(sum(troughs) / len(troughs), 2) if troughs else 0.0
            else:
                trough_level = round(min(all_levels_in_range), 2)

    # Pen-Auslastung & Reichweite
    active_pen_info = None
    if pens_rows:
        active_pen_row = next((p for p in pens_rows if not p["end_date"]), None)
        if not active_pen_row and pens_rows:
            active_pen_row = pens_rows[0]
        if active_pen_row:
            p_id = active_pen_row["id"]
            used_mg = sum(i["dose_mg"] for i in parsed_injs if i["pen_id"] == p_id)
            total_mg = fnum(active_pen_row["total_mg"], 60.0)
            left_mg = max(0.0, total_mg - used_mg)
            # Dosen verbleibend
            eff_dose = current_dose if current_dose and current_dose > 0 else 5.0
            doses_left = int(left_mg / eff_dose) if eff_dose > 0 else 0
            days_reach = round(doses_left * target_interval)
            weeks_reach = round(days_reach / 7.0, 1)

            # Haltbarkeit
            start_date_pen = parse_dt(active_pen_row["start_date"])
            days_open = (now_dt - start_date_pen).days if start_date_pen else 0
            shelf_days = fnum(settings.get("pen_shelf_days"), 30.0)
            shelf_expired = days_open > shelf_days

            active_pen_info = {
                "name": active_pen_row["name"] or f"Pen #{p_id}",
                "strength_mg": active_pen_row["strength_mg"],
                "total_mg": total_mg,
                "used_mg": round(used_mg, 2),
                "left_mg": round(left_mg, 2),
                "doses_left": doses_left,
                "days_reach": days_reach,
                "weeks_reach": weeks_reach,
                "start_date": active_pen_row["start_date"],
                "days_open": days_open,
                "shelf_days": int(shelf_days),
                "shelf_expired": shelf_expired,
                "pct_used": min(100.0, round((used_mg / total_mg) * 100.0, 1)) if total_mg > 0 else 0.0
            }

    # 7. Injektionsstellen-Verteilung & Korrelation
    site_counts = {}
    site_deltas = {}
    for i in parsed_injs:
        s_name = (i["site"] or "Nicht angegeben").strip()
        site_counts[s_name] = site_counts.get(s_name, 0) + 1

    # Durchschnittswirkung/Gewichtsdelta pro Stelle:
    # Für jede Injektion an Stelle S berechnen wir die Gewichtsänderung bis zur nächsten Injektion
    for idx, inj in enumerate(parsed_injs):
        s_name = (inj["site"] or "Nicht angegeben").strip()
        inj_time = inj["dt"]
        next_inj_time = parsed_injs[idx + 1]["dt"] if idx + 1 < len(parsed_injs) else (inj_time + timedelta(days=target_interval))

        # Suche das Gewicht am nächsten zu inj_time (innerhalb ± 3 Tage)
        w_start_cands = [w for w in parsed_weights if abs((w["dt"] - inj_time).total_seconds()) <= 3 * 86400]
        # Suche das Gewicht am nächsten zu next_inj_time (innerhalb ± 3 Tage)
        w_end_cands = [w for w in parsed_weights if abs((w["dt"] - next_inj_time).total_seconds()) <= 3 * 86400]

        if w_start_cands and w_end_cands:
            w_start = min(w_start_cands, key=lambda x: abs((x["dt"] - inj_time).total_seconds()))
            w_end = min(w_end_cands, key=lambda x: abs((x["dt"] - next_inj_time).total_seconds()))
            delta = round(w_end["weight_kg"] - w_start["weight_kg"], 2)
            if s_name not in site_deltas:
                site_deltas[s_name] = []
            site_deltas[s_name].append(delta)

    site_stats_list = []
    for s_name, count in site_counts.items():
        deltas = site_deltas.get(s_name, [])
        avg_d = round(sum(deltas) / len(deltas), 2) if deltas else None
        site_stats_list.append({
            "site": s_name,
            "count": count,
            "pct": round((count / len(parsed_injs)) * 100.0, 1) if parsed_injs else 0.0,
            "avg_delta": avg_d,
            "samples": len(deltas)
        })
    site_stats_list.sort(key=lambda x: x["count"], reverse=True)

    # 8. Kombinierte Timeline (Gewicht vs. Dosis)
    weight_vs_dose = []
    # Alle Gewichte im gefilterten Bereich
    for w in filtered_weights:
        # Finde nächste Dosis am oder vor diesem Datum
        past_injs = [i["dose_mg"] for i in parsed_injs if i["dt"] <= w["dt"]]
        d = past_injs[-1] if past_injs else None
        weight_vs_dose.append({
            "x": w["ts"],
            "weight_kg": w["weight_kg"],
            "dose_mg": d
        })

    return {
        "range_key": range_key,
        "kpis": {
            "current_weight": current_w,
            "current_weight_date": current_w_date,
            "weight_delta_prev": weight_delta_prev,
            "start_weight": start_w,
            "total_lost": total_lost,
            "goal_weight": goal_w,
            "rem_to_goal": rem_to_goal,
            "bmi": bmi,
            "bmi_cat": bmi_cat,
            "height_cm": height_cm,
            "bmi_30_weight": bmi_30_weight,
            "bmi_30_hint": bmi_30_hint,
            "pace_per_week": pace_per_week,
            "pace_per_month": pace_per_month,
            "current_ma_7d": current_ma_7d,
            "current_ma_30d": current_ma_30d,
            "trend_slope_per_week": trend_slope_per_week,
            "estimated_goal_date": estimated_goal_date,
            "all_time_low": all_time_low,
            "all_time_low_date": all_time_low_date,
            "all_time_high": all_time_high,
            "all_time_high_date": all_time_high_date,
            "all_time_span": all_time_span,
            "period_low": period_low,
            "period_low_date": period_low_date,
            "period_high": period_high,
            "period_high_date": period_high_date,
            "period_span": period_span,
        },
        "injections": {
            "total_shots_all": total_shots_all,
            "total_shots_period": total_shots_period,
            "total_mg_all": total_mg_all,
            "total_mg_period": total_mg_period,
            "current_dose": current_dose,
            "target_interval": target_interval,
            "avg_interval_days": avg_interval_days,
            "fidelity_pct": fidelity_pct,
            "min_interval": min_interval,
            "max_interval": max_interval,
            "current_level": current_level,
            "peak_level": peak_level,
            "trough_level": trough_level,
            "dose_history": dose_history,
            "active_pen": active_pen_info,
        },
        "charts": {
            "weights": [{"x": w["ts"], "y": w["weight_kg"]} for w in filtered_weights],
            "ma_7d": ma_7d_points,
            "ma_30d": ma_30d_points,
            "trend": trend_line_points,
            "levels": level_series,
            "injections": [{"x": i["ts"], "y": i["dose_mg"], "site": i["site"]} for i in filtered_injs],
            "sites": site_stats_list,
            "weight_vs_dose": weight_vs_dose,
        },
        "milestones": milestones,
    }
