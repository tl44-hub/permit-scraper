import csv, os, re, datetime, logging, yaml
from .db import slug, csv_safe

log = logging.getLogger("scraper")

COLS = ["source_id", "record_id", "category", "jurisdiction", "address", "event_date",
        "status", "description", "party", "amount", "url", "first_seen"]
CURRENCY = {"estimated_cost"}                                   # columns shown as $1,234,567 in Excel
WRAP = {"details", "description", "latest_description", "other_descriptions"}   # long-text columns
CITY_MAP = {}     # e.g. {"CHICAGO": "Chicago, IL"}: an address ending in that city is filed under that city


def money(s):
    try:
        return float(re.sub(r"[^0-9.]", "", s or "") or 0)
    except ValueError:
        return 0.0


def split_addr(a):
    """Clean an address. Returns (address, city_found_at_end_or_None)."""
    a = re.sub(r"[.,#]", " ", (a or "").upper())
    a = re.sub(r"\s+", " ", a).strip()
    a = re.sub(r"\s+\d{5}(-\d{4})?$", "", a)                 # trailing ZIP
    for city, jur in CITY_MAP.items():
        if a.endswith(" " + city):
            return a[: -len(city) - 1], jur
    return a, None


def good_addr(a):
    """Junk filter: a usable lead needs a street number and a street name."""
    return bool(re.match(r"^\d+\w*\s+\S+", a))


def date_days_ago(n):
    return (datetime.date.today() - datetime.timedelta(days=n)).isoformat()


def write_xlsx(path, header, rows, sheet):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = sheet[:31]
    ws.append(header)
    for r in rows:
        ws.append(list(r))
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3864")
        c.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"                       # header row stays visible while scrolling
    ws.auto_filter.ref = ws.dimensions           # filter buttons on every column
    for i, h in enumerate(header, 1):
        letter = get_column_letter(i)
        longest = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:500]])
        ws.column_dimensions[letter].width = 60 if h in WRAP else min(max(longest + 2, 10), 45)
        for cell in ws[letter][1:]:
            if h in CURRENCY:
                cell.number_format = '"$"#,##0'
            if h in WRAP:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
            if isinstance(cell.value, str) and cell.value.startswith("="):
                cell.data_type = "s"             # text, never a formula
    wb.save(path)


def write_table(base, header, rows, sheet):
    """Writes <base>.csv (for systems) and <base>.xlsx (for people)."""
    os.makedirs(os.path.dirname(base), exist_ok=True)
    with open(base + ".csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows([[csv_safe(v) for v in r] for r in rows])
    try:
        write_xlsx(base + ".xlsx", header, rows, sheet)
    except Exception as e:
        log.warning("could not write %s.xlsx (%s). Is openpyxl listed in requirements.txt?", base, e)


async def fetch(db, category):
    cur = await db.execute(f"SELECT {','.join(COLS)} FROM records WHERE category=?", (category,))
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in await cur.fetchall()]


def up(items):
    return [str(x).upper() for x in items]


async def build_leads(db, out_dir, cfg_path="config/leads.yaml"):
    cfg = yaml.safe_load(open(cfg_path)) if os.path.exists(cfg_path) else {}
    pc, vc, wc = cfg.get("permits", {}), cfg.get("violations", {}), cfg.get("weekly", {})
    today = datetime.date.today().isoformat()
    global CITY_MAP
    CITY_MAP = {str(k).upper(): v for k, v in sorted((wc.get("city_names") or {}).items(),
                                                     key=lambda kv: -len(str(kv[0])))}

    # ---------- 1) Big permits: ONE row per property, per city ----------
    types = up(pc.get("types", ["NEW CONSTRUCTION", "RENOVATION", "ALTERATION", "WRECKING", "DEMOLITION"]))
    skip = up(pc.get("exclude_statuses", ["CANCEL", "REVOK", "VOID", "WITHDRAWN", "EXPIRED", "DISAPPROV", "COMPLETE"]))
    min_cost, since = pc.get("min_cost", 100000), date_days_ago(pc.get("days", 30))
    groups = {}
    for r in await fetch(db, "permit"):
        a, found = split_addr(r["address"])
        if not good_addr(a) or (r["event_date"] or "") < since:
            continue
        if money(r["amount"]) < min_cost:
            continue
        if not any(k in (r["party"] or "").upper() for k in types):
            continue
        if any(k in (r["status"] or "").upper() for k in skip):
            continue
        groups.setdefault((found or r["jurisdiction"], a), []).append(r)
    big = []
    for (j, a), g in groups.items():
        best = max(g, key=lambda r: money(r["amount"]))     # repeats at one address collapse to the biggest
        big.append((j, a, best, len(g)))
    big.sort(key=lambda t: money(t[2]["amount"]), reverse=True)

    # ---------- 2) Open code violations: ONE row per property, per city ----------
    open_words = up(vc.get("open_statuses", ["OPEN"]))
    vsince = date_days_ago(vc.get("days", 30))
    vg = {}
    for r in await fetch(db, "code_violation"):
        a, found = split_addr(r["address"])
        if not good_addr(a) or (r["event_date"] or "") < vsince:
            continue
        if (r["status"] or "").strip().upper() not in open_words:      # exact match, so INACTIVE is not ACTIVE
            continue
        vg.setdefault((found or r["jurisdiction"], a), []).append(r)
    viol = []
    for (j, a), g in vg.items():
        g.sort(key=lambda r: r["event_date"] or "", reverse=True)
        descs = []
        for r in g:
            d = (r["description"] or "").strip()
            if d and d not in descs:            # identical descriptions count once
                descs.append(d)
        viol.append((j, a, g, descs, max(len(descs), 1)))
    viol.sort(key=lambda t: (t[4], t[2][0]["event_date"] or ""), reverse=True)

    # ---------- 3) Upcoming foreclosure auctions: ONE row per property, per city ----------
    pf = {}
    for r in await fetch(db, "preforeclosure"):
        a, found = split_addr(r["address"])
        if not good_addr(a) or (r["event_date"] or "") < today:     # past sales are useless
            continue
        k = (found or r["jurisdiction"], a)
        if k not in pf or r["event_date"] < pf[k]["event_date"]:
            pf[k] = r

    # ---------- 4) Weekly leads: one row per property, nothing sent twice ----------
    await db.execute("CREATE TABLE IF NOT EXISTS delivered (lead_key TEXT PRIMARY KEY, delivered_at TEXT)")
    cur = await db.execute("SELECT lead_key FROM delivered")
    done = {r[0] for r in await cur.fetchall()}
    leads = {}

    def add(j, addr, key, audience, signal, score, detail, rec):
        if key in done:
            return
        L = leads.setdefault((j, addr), {"aud": [], "sig": [], "score": 0, "det": [], "keys": [], "rec": []})
        if audience not in L["aud"]:
            L["aud"].append(audience)
        L["sig"].append(signal); L["score"] += score; L["det"].append(detail)
        L["keys"].append(key); L["rec"].append(rec)

    for j, a, r, n in big:
        c = money(r["amount"])
        add(j, a, f"permit|{r['source_id']}|{r['record_id']}", "builders/contractors",
            f"big permit ${c:,.0f}", 2 + (2 if c >= 1_000_000 else 1 if c >= 500_000 else 0),
            f"{r['party']}: {(r['description'] or '')[:150]}", r["record_id"])
    min_open = wc.get("min_open_violations", 2)
    for j, a, g, d, n in viol:
        if n >= min_open:
            add(j, a, f"distress|{j}|{a}", "wholesalers/investors",
                f"{n} open violations", min(n, 5), f"latest: {(d[0] if d else '')[:150]}", g[0]["record_id"])
    for (j, a), r in pf.items():
        add(j, a, f"foreclosure|{j}|{a}", "wholesalers/investors",
            f"foreclosure auction {r['event_date']}", 4, f"opening bid {r['amount']}", r["record_id"])

    # ---------- write everything, one folder per city (new cities appear automatically) ----------
    cur = await db.execute("SELECT DISTINCT jurisdiction FROM records")
    cities = {r[0] for r in await cur.fetchall()}
    cur = await db.execute("SELECT DISTINCT jurisdiction, category FROM records")
    pairs = {(r[0], r[1]) for r in await cur.fetchall()}      # which categories each city really has
    cities |= {t[0] for t in big} | {t[0] for t in viol} | {j for j, _ in pf} | {j for j, _ in leads}
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d_%H%M%S")
    delivered_now = []
    for city in sorted(c for c in cities if c):
        folder = os.path.join(out_dir, "by_city", slug(city))

        big_rows = [[a, city, r["party"], money(r["amount"]), r["event_date"], r["status"],
                     r["description"], n, r["record_id"], r["first_seen"]] for j, a, r, n in big if j == city]
        if big_rows or (city, "permit") in pairs:
            write_table(os.path.join(folder, "permit_big_projects"),
                        ["address", "jurisdiction", "permit_type", "estimated_cost", "permit_date", "status",
                         "description", "permits_at_address", "source_record", "first_seen"], big_rows, "Big permits")

        viol_rows = [[a, city, n, g[0]["event_date"], (d[0] if d else ""), " | ".join(d[1:4]), g[0]["record_id"]]
                     for j, a, g, d, n in viol if j == city]
        if viol_rows or (city, "code_violation") in pairs:
            write_table(os.path.join(folder, "code_violation_open"),
                        ["address", "jurisdiction", "open_violations", "latest_date", "latest_description",
                         "other_descriptions", "source_record"], viol_rows, "Open violations")

        pf_rows = [[a, city, r["event_date"], r["amount"], r["source_id"], r["record_id"]]
                   for (j, a), r in sorted(pf.items(), key=lambda t: t[1]["event_date"]) if j == city]
        if pf_rows or (city, "preforeclosure") in pairs:
            write_table(os.path.join(folder, "preforeclosure_upcoming"),
                        ["address", "jurisdiction", "sale_date", "opening_bid", "source", "source_record"],
                        pf_rows, "Foreclosure auctions")

        ranked = sorted(((a, L) for (j, a), L in leads.items() if j == city),
                        key=lambda t: (-t[1]["score"], t[0]))[: wc.get("max_leads", 200)]
        header = ["rank", "address", "jurisdiction", "good_for", "signals", "score", "details", "source_records"]
        rows = [[i, a, city, "; ".join(L["aud"]), "; ".join(L["sig"]), L["score"], " | ".join(L["det"]),
                 ",".join(L["rec"])] for i, (a, L) in enumerate(ranked, 1)]
        if rows:   # only write a weekly file when there is something NEW to send
            write_table(os.path.join(folder, "weekly", f"weekly_leads_{stamp}"), header, rows, "Weekly leads")
            write_table(os.path.join(folder, "weekly_leads_latest"), header, rows, "Weekly leads")
            for a, L in ranked:
                delivered_now += L["keys"]

    if delivered_now and wc.get("mark_delivered", True):
        ts = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        for k in delivered_now:
            await db.execute("INSERT OR IGNORE INTO delivered VALUES (?,?)", (k, ts))
        await db.commit()
