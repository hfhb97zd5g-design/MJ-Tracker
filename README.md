# MJ-Tracker

Schlichte, selbstgehostete Web-App (Flask + SQLite) zur persönlichen Dokumentation von Gewicht, Injektionen, Maßen und Etappen-Fortschritten – lokal im eigenen Netzwerk, ohne Cloud-Zwang.

> **Hinweis:** Kein Medizinprodukt – dient ausschließlich der persönlichen Dokumentation.

## Voraussetzungen

- Python 3.9 oder neuer
- Optional: Raspberry Pi / Linux-Server mit systemd für den Dauerbetrieb

## Installation & Start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python app.py
# oder für den Produktivbetrieb:
gunicorn wsgi:app
```

Danach ist die App im Browser erreichbar (Standard: http://localhost:5000).

## Daten & Konfiguration

Alle Daten werden lokal in data/tracker.db gespeichert. Der Speicherort lässt sich über die Umgebungsvariablen DATA_DIR oder DB_PATH anpassen. Der Ordner data/ ist über .gitignore ausgeschlossen, damit keine persönlichen Daten im Repository landen.

## Tests ausführen

```bash
.venv/bin/python -m unittest
```

## Lizenz

MIT – siehe [LICENSE](LICENSE).
