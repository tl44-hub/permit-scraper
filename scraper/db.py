import aiosqlite, datetime, hashlib, json, csv, os, re

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
  source_id TEXT, record_id TEXT, category TEXT, jurisdiction TEXT,
  address TEXT, event_date TEXT, status TEXT, description TEXT,
  party TEXT, amount TEXT, url TEXT, raw_json TEXT, content_hash TEXT,
  first_seen TEXT, last_seen TEXT, updated_at TEXT,
  PRIMARY KEY (source_id, record_id)
);
CREATE INDEX IF NOT EXISTS idx_cat ON records(category, first_seen);
"""

COLS = ["source_id", "record_id", "category", "jurisdiction", "address", "event_date",
        "status", "description", "party", "amount", "url"]


def slug(s):
    """'San Francisco, CA' -> 'san-francisco-ca' (used for per-city folder names)."""
    return re.sub(r"[^a-z0-9]+", "-", (s or "unknown").lower()).strip("-") or "unknown"


def csv_safe(v):
    """Stop text like '=HYPERLINK(...)' from running as a formula when a customer opens a CSV in Excel."""
    if isinstance(v, str) and (v[:1] in ("=", "+", "@") or re.match(r"^-[A-Za-z(]", v)):
        return "'" + v
    return v


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


async def open_db(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = await aiosqlite.connect(path)
    await db.executescript(SCHEMA)
    return db


async def upsert(db, rec):
    """Returns 'new', 'changed' or 'same'. Keeps first_seen so history survives across runs."""
    ts = now()
    h = hashlib.sha1(json.dumps([rec[c] for c in COLS], sort_keys=True).encode()).hexdigest()
    cur = await db.execute("SELECT content_hash FROM records WHERE source_id=? AND record_id=?",
                           (rec["source_id"], rec["record_id"]))
    row = await cur.fetchone()
    if row is None:
        await db.execute(
            f"INSERT INTO records ({','.join(COLS)},raw_json,content_hash,first_seen,last_seen,updated_at) "
            f"VALUES ({','.join('?'*len(COLS))},?,?,?,?,?)",
            [rec[c] for c in COLS] + [rec["raw_json"], h, ts, ts, ts])
        return "new"
    if row[0] != h:
        sets = ",".join(f"{c}=?" for c in COLS[2:])
        await db.execute(f"UPDATE records SET {sets},raw_json=?,content_hash=?,last_seen=?,updated_at=? "
                         "WHERE source_id=? AND record_id=?",
                         [rec[c] for c in COLS[2:]] + [rec["raw_json"], h, ts, ts, rec["source_id"], rec["record_id"]])
        return "changed"
    await db.execute("UPDATE records SET last_seen=? WHERE source_id=? AND record_id=?",
                     (ts, rec["source_id"], rec["record_id"]))
    return "same"


async def export_csv(db, out_dir, run_started):
    """Raw CSVs, one folder per city: by_city/<city>/<category>_all.csv and <category>_new_this_run.csv."""
    cur = await db.execute("SELECT DISTINCT jurisdiction, category FROM records")
    for jur, cat in await cur.fetchall():
        folder = os.path.join(out_dir, "by_city", slug(jur))
        os.makedirs(folder, exist_ok=True)
        for name, where, args in [
            (f"{cat}_all.csv", "jurisdiction=? AND category=?", (jur, cat)),
            (f"{cat}_new_this_run.csv", "jurisdiction=? AND category=? AND first_seen>=?", (jur, cat, run_started)),
        ]:
            cur2 = await db.execute(
                f"SELECT {','.join(COLS)},first_seen FROM records WHERE {where} ORDER BY event_date DESC", args)
            rows = await cur2.fetchall()
            with open(os.path.join(folder, name), "w", newline="", encoding="utf-8-sig") as f:  # Excel-friendly
                w = csv.writer(f)
                w.writerow(COLS + ["first_seen"])
                w.writerows([[csv_safe(v) for v in r] for r in rows])
