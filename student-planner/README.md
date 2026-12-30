# Student Planner
Flask + SQLite + plain HTML/JS. Python 3.9+.

    pip install -r requirements.txt
    python app.py

Open http://127.0.0.1:5000. The database (planner.db) is created on first run.

- Priority: ranked from due date, importance and hours.
- Study plan: rule-based scheduler (earliest deadline first), no API key needed.
- GPA: credit-weighted, 10-point scale.
- Single user, for local use: there is no login, so don't deploy it publicly as is.
