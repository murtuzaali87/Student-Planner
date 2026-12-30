import os, sqlite3
from datetime import date, datetime, timedelta
from flask import Flask, g, jsonify, request

app = Flask(__name__)
DB = os.environ.get("PLANNER_DB", os.path.join(app.root_path, "planner.db"))

# field: (type, required, default, min, max)
TABLES = {
    "tasks": {"title": (str, True, ""), "course": (str, False, ""), "due": ("date", True, ""),
              "hours": (float, False, 1, .25, 100), "importance": (int, False, 2, 1, 3),
              "done": (int, False, 0, 0, 1)},
    "courses": {"name": (str, True, ""), "credits": (float, True, 3, 0, 30),
                "grade": (float, False, None, 0, 10)},
    "classes": {"title": (str, True, ""), "day": (int, True, 0, 0, 6),
                "start": ("time", True, ""), "end": ("time", True, ""), "room": (str, False, "")},
    "notes": {"title": (str, True, ""), "body": (str, False, "")},
}

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close(_):
    if "db" in g:
        g.pop("db").close()

def init():
    con = sqlite3.connect(DB)
    for name, fields in TABLES.items():
        cols = ", ".join(f'"{f}"' for f in fields)
        extra = ", done_at TEXT" if name == "tasks" else ""
        con.execute(f"CREATE TABLE IF NOT EXISTS {name} (id INTEGER PRIMARY KEY, {cols}{extra})")
    con.execute("CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY, day TEXT, minutes INTEGER)")
    con.commit()
    con.close()

def clean(table, data, partial=False):
    if not isinstance(data, dict):
        raise ValueError("Send a JSON object")
    out = {}
    for f, (kind, required, default, *rng) in TABLES[table].items():
        if partial and f not in data:
            continue
        v = data.get(f, default)
        if v in ("", None):
            if required:
                raise ValueError(f"{f} is required")
            v = default
        elif kind == "date":
            v = date.fromisoformat(str(v)).isoformat()
        elif kind == "time":
            v = datetime.strptime(str(v), "%H:%M").strftime("%H:%M")
        else:
            v = kind(v.strip() if isinstance(v, str) else v)
            if rng and not rng[0] <= v <= rng[1]:
                raise ValueError(f"{f} must be between {rng[0]} and {rng[1]}")
        out[f] = v
    if table == "classes" and "start" in out and "end" in out and out["end"] <= out["start"]:
        raise ValueError("end must be after start")
    return out

@app.errorhandler(ValueError)
@app.errorhandler(TypeError)
def bad(e):
    return jsonify(error=str(e)), 400

def rows(sql, args=()):
    return [dict(r) for r in db().execute(sql, args)]

def ranked_tasks():
    tasks = rows("SELECT * FROM tasks")
    for t in tasks:
        days = (date.fromisoformat(t["due"]) - date.today()).days
        t["days"] = days
        t["score"] = t["importance"] * 10 + max(0, 30 - days * 4) + min(t["hours"], 10) + (40 if days < 0 else 0)
    return sorted(tasks, key=lambda t: (t["done"], -t["score"]))

@app.get("/")
def home():
    return app.send_static_file("index.html")

@app.route("/api/<table>", methods=["GET", "POST"])
def collection(table):
    if table not in TABLES:
        return jsonify(error="Not found"), 404
    if request.method == "GET":
        return jsonify(ranked_tasks() if table == "tasks" else rows(f"SELECT * FROM {table} ORDER BY id DESC"))
    item = clean(table, request.get_json())
    cols = ",".join(f'"{c}"' for c in item)
    marks = ",".join("?" * len(item))
    cur = db().execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", list(item.values()))
    db().commit()
    return jsonify(id=cur.lastrowid), 201

@app.route("/api/<table>/<int:i>", methods=["PATCH", "DELETE"])
def one(table, i):
    if table not in TABLES:
        return jsonify(error="Not found"), 404
    if request.method == "DELETE":
        cur = db().execute(f"DELETE FROM {table} WHERE id=?", (i,))
    else:
        item = clean(table, request.get_json(), partial=True)
        if not item:
            raise ValueError("Nothing to update")
        if "done" in item:
            item["done_at"] = date.today().isoformat() if item["done"] else None
        sets = ",".join(f'"{c}"=?' for c in item)
        cur = db().execute(f"UPDATE {table} SET {sets} WHERE id=?", [*item.values(), i])
    db().commit()
    return (jsonify(ok=True), 200) if cur.rowcount else (jsonify(error="Not found"), 404)

@app.post("/api/sessions")
def session():
    minutes = int(request.get_json()["minutes"])
    if not 1 <= minutes <= 240:
        raise ValueError("minutes must be 1 to 240")
    db().execute("INSERT INTO sessions (day, minutes) VALUES (?,?)", (date.today().isoformat(), minutes))
    db().commit()
    return jsonify(ok=True), 201

@app.get("/api/dashboard")
def dashboard():
    tasks = ranked_tasks()
    courses = rows("SELECT * FROM courses")
    graded = [c for c in courses if c["grade"] is not None]
    weight = sum(c["credits"] for c in graded)
    active = {r["d"] for r in rows("SELECT done_at d FROM tasks WHERE done=1 UNION SELECT day FROM sessions")}
    day, streak = date.today(), 0
    if day.isoformat() not in active:
        day -= timedelta(1)
    while day.isoformat() in active:
        streak, day = streak + 1, day - timedelta(1)
    today = date.today()
    return jsonify(
        tasks=tasks, streak=streak,
        gpa=round(sum(c["grade"] * c["credits"] for c in graded) / weight, 2) if weight else None,
        credits=sum(c["credits"] for c in graded if c["grade"] >= 4),
        focus=rows("SELECT COALESCE(SUM(minutes),0) m FROM sessions WHERE day=?", (today.isoformat(),))[0]["m"],
        classes=rows('SELECT * FROM classes WHERE day=? ORDER BY "start"', (today.weekday(),)))

@app.get("/api/plan")
def plan():
    per_day = float(request.args.get("hours", 3))
    if not .5 <= per_day <= 16:
        raise ValueError("hours must be 0.5 to 16")
    todo = sorted((t for t in ranked_tasks() if not t["done"]), key=lambda t: (t["due"], -t["importance"]))
    left = {t["id"]: t["hours"] for t in todo}
    days, late = [], {}
    for n in range(7):
        d = (date.today() + timedelta(n)).isoformat()
        free, blocks = per_day, []
        for t in todo:
            cap = left[t["id"]] if t["due"] <= d else 2
            h = min(free, left[t["id"]], cap)
            if h > 0:
                blocks.append({"title": t["title"], "hours": round(h, 2)})
                left[t["id"]] -= h
                free -= h
        days.append({"date": d, "blocks": blocks})
        for t in todo:
            if left[t["id"]] > 0 and (t["due"] == d or (n == 0 and t["due"] < d)):
                late[t["id"]] = t["title"]
    return jsonify(days=days, at_risk=list(late.values()))

init()
if __name__ == "__main__":
    app.run(port=5000)
