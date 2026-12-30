"""Robuster CSV-Import (gängige Tracking-Apps) – nur Standardbibliothek."""
import csv
import io
import re
from datetime import datetime, timezone

from db import inj_key, weight_key, pen_for_date, fnum

LBS_TO_KG = 0.45359237

# Zielfelder -> (Anzeigename, Synonyme normalisiert: klein, ohne Umlaute/Sonderzeichen)
FIELDS = {
    "datetime": ("Datum + Uhrzeit (kombiniert)", ["datetime", "timestamp", "zeitstempel", "datumzeit", "datumuhrzeit",
                                                  "createdat", "loggedat", "takenat", "recordedat", "datetimeutc",
                                                  "dateandtime", "datetimelocal", "injectedat", "time stamp"]),
    "date": ("Datum", ["date", "datum", "day", "tag", "shotdate", "injectiondate", "entrydate", "logdate",
                       "weighdate", "weightdate", "dateofinjection", "dosedate", "injektionsdatum"]),
    "time": ("Uhrzeit", ["time", "uhrzeit", "zeit", "shottime", "injectiontime", "timeofday"]),
    "type": ("Typ / Art des Eintrags", ["type", "typ", "kind", "category", "kategorie", "entrytype", "art",
                                       "eintrag", "eintragstyp", "logtype", "recordtype", "metric"]),
    "value": ("Wert (bei Typ-Spalte)", ["value", "wert", "amount", "menge", "measurement", "reading"]),
    "medication": ("Medikament", ["medication", "medikament", "drug", "med", "medicine", "wirkstoff", "product",
                                  "brand", "medicationname", "praeparat"]),
    "dose": ("Dosis (mg)", ["dose", "dosis", "dosage", "dosierung", "dosemg", "amountmg", "shotdose", "mg",
                            "doseamount", "dosisinmg", "dosagemg", "strength"]),
    "site": ("Injektionsstelle", ["injectionsite", "site", "location", "injektionsstelle", "stelle", "spritzstelle",
                                  "bodylocation", "injectionlocation", "area", "koerperstelle", "bodypart",
                                  "einstichstelle", "shotsite", "injectionarea"]),
    "weight": ("Gewicht", ["weight", "gewicht", "bodyweight", "koerpergewicht", "weightkg", "weightlbs",
                           "weightlb", "gewichtkg", "gewichtinkg", "weightinkg", "weightinlbs", "mass"]),
    "unit": ("Einheit (kg/lbs/mg)", ["unit", "einheit", "weightunit", "units", "doseunit", "gewichtseinheit"]),
    "notes": ("Notizen", ["notes", "note", "notizen", "notiz", "comment", "comments", "kommentar", "bemerkung",
                          "bemerkungen", "description", "beschreibung"]),
    "calories": ("Kalorien (kcal)", ["calories", "kalorien", "kcal", "energy", "energie", "caloriesconsumed"]),
    "protein": ("Protein (g)", ["protein", "proteing", "eiweiss", "eiweissg", "proteingrams"]),
    "water": ("Wasser (ml)", ["water", "wasser", "waterml", "wasserml", "hydration", "waterintake"]),
    "waist": ("Taillenumfang (cm)", ["waist", "taille", "bauchumfang", "taillenumfang", "waistcm", "waistcircumference"]),
    "hip": ("Hüftumfang (cm)", ["hip", "hips", "huefte", "hueftumfang", "hipcm"]),
    "chest": ("Brustumfang (cm)", ["chest", "brust", "brustumfang", "chestcm"]),
    "arm": ("Oberarm (cm)", ["arm", "oberarm", "upperarm", "armcm", "biceps", "bizeps"]),
    "thigh": ("Oberschenkel (cm)", ["thigh", "oberschenkel", "oberschenkelumfang", "thighcm"]),
    "bodyfat": ("Körperfett (%)", ["bodyfat", "koerperfett", "bodyfatpct", "bodyfatpercent", "fat", "kfa",
                                   "bodyfatpercentage", "fettanteil"]),
}
# Reihenfolge für "enthält"-Suche (spezifische Felder zuerst)
CONTAINS_ORDER = ["site", "datetime", "dose", "weight", "medication", "bodyfat", "calories", "protein", "water",
                  "waist", "hip", "chest", "thigh", "notes", "date", "time", "type", "unit", "value", "arm"]

MONTHS = {
    "jan": 1, "januar": 1, "january": 1, "jaenner": 1, "feb": 2, "februar": 2, "february": 2,
    "mar": 3, "maerz": 3, "march": 3, "mrz": 3, "apr": 4, "april": 4, "may": 5, "mai": 5,
    "jun": 6, "juni": 6, "june": 6, "jul": 7, "juli": 7, "july": 7, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9, "oct": 10, "okt": 10, "oktober": 10, "october": 10,
    "nov": 11, "november": 11, "dec": 12, "dez": 12, "dezember": 12, "december": 12,
}


def norm(text):
    t = (text or "").strip().lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    return re.sub(r"[^a-z0-9]", "", t)


# ---------------------------------------------------------------- Datei lesen
def decode(raw):
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16"), "UTF-16"
    for enc, label in (("utf-8-sig", "UTF-8"), ("cp1252", "Windows-1252"), ("latin-1", "ISO-8859-1")):
        try:
            text = raw.decode(enc)
            if enc == "utf-8-sig" and raw.startswith(b"\xef\xbb\xbf"):
                label = "UTF-8 (mit BOM)"
            return text, label
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "UTF-8 (fehlerhaft)"


def detect_delimiter(text):
    sample = "\n".join(text.splitlines()[:20])
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        first = text.splitlines()[0] if text.splitlines() else ""
        counts = {d: first.count(d) for d in (",", ";", "\t", "|")}
        return max(counts, key=counts.get) if max(counts.values()) > 0 else ","


def header_unit(header):
    h = (header or "").lower()
    if re.search(r"\blbs?\b|pound|\(lb", h) or "lbs" in h:
        return "lbs"
    if "kg" in h:
        return "kg"
    return None


def auto_mapping(headers):
    mapping, used = {}, set()
    normed = [norm(h) for h in headers]
    # 1) exakte Treffer
    for field, (_label, syns) in FIELDS.items():
        for i, n in enumerate(normed):
            if i not in used and n in syns:
                mapping[field] = i
                used.add(i)
                break
    # 2) "enthält"-Treffer
    for field in CONTAINS_ORDER:
        if field in mapping:
            continue
        for i, n in enumerate(normed):
            if i in used or not n:
                continue
            if any(len(s) >= 3 and s in n for s in FIELDS[field][1]):
                mapping[field] = i
                used.add(i)
                break
    return mapping


def analyze(raw):
    text, encoding = decode(raw)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    delim = detect_delimiter(text)
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
    if not rows:
        raise ValueError("Die Datei enthält keine Daten.")
    headers = [h.strip() for h in rows[0]]
    data = rows[1:]
    mapping = auto_mapping(headers)
    date_col = mapping.get("datetime", mapping.get("date"))
    order = detect_date_order([r[date_col] for r in data if date_col is not None and len(r) > date_col])
    return {
        "encoding": encoding,
        "delimiter": {",": "Komma (,)", ";": "Semikolon (;)", "\t": "Tabulator", "|": "Senkrechter Strich (|)"}.get(delim, delim),
        "delim_char": delim,
        "headers": headers,
        "rows": data,
        "mapping": mapping,
        "date_order": order,
        "weight_unit_hint": next((header_unit(headers[i]) for f, i in mapping.items() if f == "weight"), None),
    }


# ---------------------------------------------------------------- Werte parsen
def parse_num(value, allow_thousands=False):
    if value is None:
        return None
    s = str(value).strip().replace("\u00a0", "").replace(" ", "")
    m = re.search(r"-?\d+(?:[.,]\d+)*", s)
    if not m:
        return None
    n = m.group(0)
    if "," in n and "." in n:
        if n.rfind(",") > n.rfind("."):
            n = n.replace(".", "").replace(",", ".")
        else:
            n = n.replace(",", "")
    elif "," in n:
        parts = n.split(",")
        if allow_thousands and len(parts[-1]) == 3 and len(parts) >= 2:
            n = n.replace(",", "")
        elif len(parts) == 2:
            n = n.replace(",", ".")
        else:
            n = n.replace(",", "")
    elif n.count(".") > 1:
        n = n.replace(".", "")
    try:
        return float(n)
    except ValueError:
        return None


TIME_RE = re.compile(r"(?<!\d)(\d{1,2})[:h](\d{2})(?::(\d{2})(?:\.\d+)?)?\s*(uhr)?\s*([ap]\.?\s?m\.?)?(?![\d])", re.I)
NUM_DATE_RE = re.compile(r"(\d{1,4})\s*([./\-])\s*(\d{1,2})\s*[./\-]\s*(\d{2,4})")


def detect_date_order(values):
    """Erkennt TT/MM vs. MM/TT anhand aller Werte der Spalte."""
    first_gt12 = second_gt12 = False
    sep = None
    for v in values[:2000]:
        m = NUM_DATE_RE.search(str(v))
        if not m or len(m.group(1)) == 4:
            continue
        a, b = int(m.group(1)), int(m.group(3))
        sep = sep or m.group(2)
        if a > 12:
            first_gt12 = True
        if b > 12:
            second_gt12 = True
    if first_gt12 and not second_gt12:
        return "DMY"
    if second_gt12 and not first_gt12:
        return "MDY"
    if sep == "/":
        return "MDY"  # US-Datumsformat
    return "DMY"


def _year(y):
    y = int(y)
    return y + 2000 if y < 100 else y


def parse_dt(value, order="DMY"):
    """Gibt ein naives datetime (Ortszeit) zurück oder None."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    if re.fullmatch(r"\d{10}(\.\d+)?|\d{13}", s):
        ts = float(s) / (1000 if len(s) == 13 else 1)
        return datetime.fromtimestamp(ts)
    iso = s.replace("Z", "+00:00")
    if re.match(r"^\d{4}-\d{2}-\d{2}", iso):
        try:
            d = datetime.fromisoformat(iso.replace(" ", "T", 1) if re.match(r"^\d{4}-\d{2}-\d{2} \d", iso) else iso)
            if d.tzinfo:
                d = d.astimezone().replace(tzinfo=None)
            return d.replace(microsecond=0)
        except ValueError:
            pass
    low = s.lower()
    for a, b in (("ä", "ae"), (" at ", " "), (" um ", " ")):
        low = low.replace(a, b)
    hh = mm = ss = 0
    tm = TIME_RE.search(low)
    if tm and not NUM_DATE_RE.fullmatch(tm.group(0).strip()):
        hh, mm, ss = int(tm.group(1)), int(tm.group(2)), int(tm.group(3) or 0)
        ampm = (tm.group(5) or "").replace(".", "").replace(" ", "")
        if ampm == "pm" and hh < 12:
            hh += 12
        if ampm == "am" and hh == 12:
            hh = 0
        low = low[:tm.start()] + " " + low[tm.end():]
    low = re.sub(r"[+-]\d{2}:?\d{2}$|\butc\b|\bgmt\b", "", low).strip()
    try:
        m = NUM_DATE_RE.search(low)
        if m:
            a, b, c = m.group(1), m.group(3), m.group(4)
            if len(a) == 4:
                y, mo, d = int(a), int(b), int(c)
            elif order == "MDY":
                mo, d, y = int(a), int(b), _year(c)
            elif order == "YMD":
                y, mo, d = _year(a), int(b), int(c)
            else:
                d, mo, y = int(a), int(b), _year(c)
            return datetime(y, mo, d, hh, mm, ss)
        words = re.findall(r"[a-z]+", low)
        month = next((MONTHS[w.rstrip(".")] for w in words if w.rstrip(".") in MONTHS), None)
        if month:
            nums = [int(n) for n in re.findall(r"\d+", low)]
            year = next((n for n in nums if n > 31), None)
            day = next((n for n in nums if 1 <= n <= 31 and n != year), None)
            if year and day:
                return datetime(_year(year), month, day, hh, mm, ss)
    except ValueError:
        return None
    return None


SITE_AREAS = [
    (("abdomen", "stomach", "belly", "bauch", "tummy", "abdominal", "navel"), "Bauch"),
    (("thigh", "oberschenkel", "leg", "bein"), "Oberschenkel"),
    (("arm", "oberarm", "upperarm", "tricep"), "Oberarm"),
    (("buttock", "glute", "gesaess", "hip", "huefte", "po"), "Gesäß"),
]


def normalize_site(value):
    if not value:
        return ""
    raw = str(value).strip()
    low = raw.lower().replace("ä", "ae").replace("ß", "ss").replace("-", " ").replace("_", " ")
    words = set(re.findall(r"[a-z]+", low))
    area = next((name for keys, name in SITE_AREAS if any(k in words or (len(k) > 4 and k in low) for k in keys)), None)
    if not area:
        return raw[:60]
    side = "links" if words & {"left", "links", "l", "linke", "linker", "linkes"} else (
        "rechts" if words & {"right", "rechts", "r", "rechte", "rechter", "rechtes"} else "")
    pos = "oben" if words & {"upper", "oben", "top", "obere", "oberer"} else (
        "unten" if words & {"lower", "unten", "bottom", "untere", "unterer"} else "")
    if area == "Oberarm" and pos == "oben":
        pos = ""
    return " ".join(p for p in (area, side, pos) if p)


def classify_type(value):
    t = norm(value)
    if not t:
        return None
    if any(k in t for k in ("weight", "gewicht", "weigh", "waage", "scale")):
        return "weight"
    if any(k in t for k in ("shot", "inject", "dose", "dosis", "spritze", "injektion", "medication", "medikament", "pen")):
        return "injection"
    if any(k in t for k in ("daily", "tageswert", "nutrition", "ernaehrung", "calorie", "kalorie", "food", "water", "wasser")):
        return "daily"
    if any(k in t for k in ("measurement", "messung", "umfang", "koerpermass", "body")):
        return "measurement"
    return None


# ---------------------------------------------------------------- Import
def run_import(con, analysis, mapping, options):
    """mapping: feld -> Spaltenindex; options: weight_unit(auto/kg/lbs), date_order, assign_pens, default_unit."""
    order = options.get("date_order") or analysis.get("date_order") or "DMY"
    unit_choice = options.get("weight_unit", "auto")
    default_unit = options.get("default_unit", "kg")
    assign = options.get("assign_pens", True)
    medication_default = options.get("medication", "")
    headers = analysis["headers"]
    hdr_unit = header_unit(headers[mapping["weight"]]) if "weight" in mapping else None

    res = {"injections": 0, "weights": 0, "daily": 0, "measurements": 0, "duplicates": 0,
           "errors": [], "rows": len(analysis["rows"])}

    def cell(row, field):
        idx = mapping.get(field)
        if idx is None or idx >= len(row):
            return ""
        return row[idx].strip()

    for n, row in enumerate(analysis["rows"], start=2):
        try:
            dt = parse_dt(cell(row, "datetime"), order) if "datetime" in mapping else None
            if dt is None and "date" in mapping:
                dt = parse_dt((cell(row, "date") + " " + cell(row, "time")).strip(), order)
                if dt is None:
                    dt = parse_dt(cell(row, "date"), order)
            if dt is None:
                res["errors"].append("Zeile %d: Datum nicht erkannt (%r)" % (n, cell(row, "datetime") or cell(row, "date")))
                continue
            ts = dt.strftime("%Y-%m-%dT%H:%M")
            rtype = classify_type(cell(row, "type"))
            unit_cell = cell(row, "unit").lower()
            notes = cell(row, "notes")
            med = cell(row, "medication") or medication_default

            # --- Dosis
            dose_raw = cell(row, "dose")
            if not dose_raw and rtype == "injection":
                dose_raw = cell(row, "value")
            if not dose_raw and med and rtype != "weight":
                m = re.search(r"(\d+(?:[.,]\d+)?)\s*mg", med.lower())
                dose_raw = m.group(0) if m else ""
            dose = parse_num(dose_raw)
            if dose is not None and ("mcg" in dose_raw.lower() or "µg" in dose_raw.lower() or "mcg" in unit_cell):
                dose = dose / 1000.0

            # --- Gewicht
            w_raw = cell(row, "weight")
            if not w_raw and rtype == "weight":
                w_raw = cell(row, "value")
            weight = parse_num(w_raw)

            if dose and dose > 0 and rtype in (None, "injection") and dose < 100:
                key = inj_key(ts, dose)
                pen_id = pen_for_date(con, ts) if assign else None
                cur = con.execute(
                    "INSERT OR IGNORE INTO injections(ts, dose_mg, site, medication, pen_id, notes, source, dedup_key) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (ts, round(dose, 3), normalize_site(cell(row, "site")), med, pen_id,
                     notes if not weight else notes, "import", key))
                res["injections" if cur.rowcount else "duplicates"] += 1

            if weight and weight > 0 and rtype in (None, "weight"):
                u = unit_choice
                if u == "auto":
                    wl = w_raw.lower()
                    if "lb" in wl or "pound" in wl or "lb" in unit_cell:
                        u = "lbs"
                    elif "kg" in wl or "kg" in unit_cell:
                        u = "kg"
                    else:
                        u = hdr_unit or default_unit
                kg = weight * LBS_TO_KG if u == "lbs" else weight
                if 20 <= kg <= 400:
                    kg = round(kg, 2)
                    cur = con.execute(
                        "INSERT OR IGNORE INTO weights(ts, weight_kg, notes, source, dedup_key) VALUES (?,?,?,?,?)",
                        (ts, kg, notes if not dose else "", "import", weight_key(ts, kg)))
                    res["weights" if cur.rowcount else "duplicates"] += 1
                else:
                    res["errors"].append("Zeile %d: unplausibles Gewicht %s" % (n, w_raw))

            day = ts[:10]
            cal = parse_num(cell(row, "calories"), True)
            prot = parse_num(cell(row, "protein"))
            wat = parse_num(cell(row, "water"), True)
            if rtype == "daily" and not any(v is not None for v in (cal, prot, wat)):
                cal = None
            if any(v is not None for v in (cal, prot, wat)):
                con.execute(
                    "INSERT INTO daily(date, calories, protein_g, water_ml) VALUES (?,?,?,?) "
                    "ON CONFLICT(date) DO UPDATE SET calories=COALESCE(excluded.calories, calories), "
                    "protein_g=COALESCE(excluded.protein_g, protein_g), water_ml=COALESCE(excluded.water_ml, water_ml)",
                    (day, cal, prot, wat))
                res["daily"] += 1

            meas = {f: parse_num(cell(row, f)) for f in ("waist", "hip", "chest", "arm", "thigh", "bodyfat")}
            if any(v is not None for v in meas.values()):
                con.execute(
                    "INSERT INTO measurements(date, waist_cm, hip_cm, chest_cm, arm_cm, thigh_cm, bodyfat_pct) "
                    "VALUES (?,?,?,?,?,?,?) ON CONFLICT(date) DO UPDATE SET "
                    "waist_cm=COALESCE(excluded.waist_cm, waist_cm), hip_cm=COALESCE(excluded.hip_cm, hip_cm), "
                    "chest_cm=COALESCE(excluded.chest_cm, chest_cm), arm_cm=COALESCE(excluded.arm_cm, arm_cm), "
                    "thigh_cm=COALESCE(excluded.thigh_cm, thigh_cm), bodyfat_pct=COALESCE(excluded.bodyfat_pct, bodyfat_pct)",
                    (day, meas["waist"], meas["hip"], meas["chest"], meas["arm"], meas["thigh"], meas["bodyfat"]))
                res["measurements"] += 1
        except Exception as exc:  # eine defekte Zeile soll nicht den ganzen Import abbrechen
            res["errors"].append("Zeile %d: %s" % (n, exc))
    con.commit()
    return res


def preview_rows(analysis, mapping, options, limit=8):
    """Zeigt, wie die ersten Zeilen interpretiert würden (ohne zu speichern)."""
    order = options.get("date_order") or analysis.get("date_order")
    out = []
    for row in analysis["rows"][:limit]:
        def c(f):
            i = mapping.get(f)
            return row[i].strip() if i is not None and i < len(row) else ""
        dt = parse_dt(c("datetime"), order) if "datetime" in mapping else None
        if dt is None and "date" in mapping:
            dt = parse_dt((c("date") + " " + c("time")).strip(), order) or parse_dt(c("date"), order)
        out.append({
            "datum": dt.strftime("%d.%m.%Y %H:%M") if dt else "❌ nicht erkannt",
            "dosis": parse_num(c("dose") or (c("value") if classify_type(c("type")) == "injection" else "")),
            "stelle": normalize_site(c("site")),
            "gewicht": parse_num(c("weight") or (c("value") if classify_type(c("type")) == "weight" else "")),
        })
    return out


def export_rows(con):
    """Kombinierter Export, den der Import wieder einlesen kann."""
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(["Typ", "Datum", "Dosis_mg", "Injektionsstelle", "Medikament", "Pen", "Gewicht_kg",
                "Kalorien", "Protein_g", "Wasser_ml", "Taille_cm", "Huefte_cm", "Brust_cm", "Oberarm_cm",
                "Oberschenkel_cm", "Koerperfett_pct", "Notizen"])
    def f(v):
        return "" if v is None else str(v).replace(".", ",")
    for r in con.execute("SELECT i.*, p.name AS pen FROM injections i LEFT JOIN pens p ON p.id=i.pen_id ORDER BY ts"):
        w.writerow(["Injektion", r["ts"].replace("T", " "), f(r["dose_mg"]), r["site"] or "", r["medication"] or "",
                    r["pen"] or "", "", "", "", "", "", "", "", "", "", "", r["notes"] or ""])
    for r in con.execute("SELECT * FROM weights ORDER BY ts"):
        w.writerow(["Gewicht", r["ts"].replace("T", " "), "", "", "", "", f(r["weight_kg"]), "", "", "", "", "", "",
                    "", "", "", r["notes"] or ""])
    for r in con.execute("SELECT * FROM daily ORDER BY date"):
        w.writerow(["Tageswerte", r["date"], "", "", "", "", "", f(r["calories"]), f(r["protein_g"]),
                    f(r["water_ml"]), "", "", "", "", "", "", ""])
    for r in con.execute("SELECT * FROM measurements ORDER BY date"):
        w.writerow(["Messung", r["date"], "", "", "", "", "", "", "", "", f(r["waist_cm"]), f(r["hip_cm"]),
                    f(r["chest_cm"]), f(r["arm_cm"]), f(r["thigh_cm"]), f(r["bodyfat_pct"]), r["notes"] or ""])
    return "\ufeff" + out.getvalue()
