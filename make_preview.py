"""
make_preview.py - Builds ONE self-contained web page (preview.html) from your CSV files.

The page opens in any browser, works offline, and can be emailed to buyers. It has a
search box, filters, click-to-sort columns and a download button. It embeds only the rows
you allow (a sample), so you are not handing over the whole dataset.

Usage (all options are optional except --table):
    python make_preview.py --title "Pet Supplies Price & Stock Data" \\
        --table "Products=data/dataset/sample.csv" \\
        --table "Price comparison=data/dataset/price_comparison.csv:50" \\
        --output data/dataset/preview.html --contact "you@example.com"

  --table "Tab name=path/to/file.csv[:max_rows]"   repeat for each tab (default max_rows is 100)
  --hide image_url,usd_rate                        columns to leave out of the page
  --note "Text shown under the title"
Uses only the Python standard library.
"""
import argparse
import csv
import html
import json
import os
import re
import sys
from datetime import datetime, timezone

DEFAULT_MAX_ROWS = 100
DEFAULT_HIDE = {"image_url", "usd_rate", "rate_date", "brand_key", "mpn_key", "gtin", "product_group_id", "part_id"}
NO_FILTER = {"product_name", "description", "mpn", "sku", "distributor_sku", "scraped_at", "run_date"}
SHOP_COLUMNS = ("shop", "distributor", "site")


def label_for(key):
    text = key.replace("__", " \u00b7 ").replace("_", " ").strip()
    text = re.sub(r"\busd\b", "USD", text, flags=re.I)
    text = re.sub(r"\bmpn\b", "MPN", text, flags=re.I)
    text = re.sub(r"\bsku\b", "SKU", text, flags=re.I)
    text = re.sub(r"\bpct\b", "%", text, flags=re.I)
    return text[:1].upper() + text[1:]


def to_number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def sample_rows(rows, limit, fieldnames):
    """Keep the first `limit` rows if the file is sorted by spread; otherwise pick evenly spaced rows."""
    if len(rows) <= limit:
        return rows
    if "spread_pct" in fieldnames:
        return rows[:limit]
    step = len(rows) / limit
    return [rows[int(i * step)] for i in range(limit)]


def build_table(name, path, limit, hide):
    if not os.path.exists(path):
        print(f"Skipping tab {name!r}: {path} not found")
        return None
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        fieldnames = [c for c in (reader.fieldnames or []) if c not in hide]
        all_rows = list(reader)
    if not all_rows:
        print(f"Skipping tab {name!r}: {path} has no rows")
        return None
    rows = sample_rows(all_rows, limit, reader.fieldnames or [])

    columns = []
    for key in fieldnames:
        values = [r.get(key, "") for r in rows]
        non_empty = [v for v in values if v not in ("", None)]
        if not non_empty:
            continue                                         # drop columns that are empty in the sample
        numeric = sum(to_number(v) is not None for v in non_empty) / len(non_empty) >= 0.9
        is_link = "url" in key.lower() or all(str(v).startswith("http") for v in non_empty)
        distinct = len(set(non_empty))
        kind = "link" if is_link else "number" if numeric else "text"
        columns.append({"key": key, "label": label_for(key), "type": kind,
                        "filter": kind == "text" and key not in NO_FILTER and "__" not in key and 2 <= distinct <= 12})
    keys = [c["key"] for c in columns]
    out_rows = []
    for r in rows:
        row = []
        for c in columns:
            v = r.get(c["key"], "")
            row.append(to_number(v) if c["type"] == "number" and v != "" else v)
        out_rows.append(row)

    shop_col = next((k for k in SHOP_COLUMNS if k in keys), None)
    shops = len({r[keys.index(shop_col)] for r in out_rows}) if shop_col else None
    return {"name": name, "columns": columns, "rows": out_rows, "total": len(all_rows), "shops": shops}


PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>__TITLE__</title>
<style>
:root{--bg:#f7f7f5;--surface:#ffffff;--text:#1f2328;--muted:#5d6670;--line:#e1e4e8;--accent:#1b5fd1;--accent-soft:#e8f0fd;--good:#17693a;--bad:#a4261b;
  box-sizing:border-box;padding-top:env(safe-area-inset-top,0px);padding-bottom:env(safe-area-inset-bottom,0px);color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#15181c;--surface:#1d2127;--text:#e8eaed;--muted:#a0a8b1;--line:#2d333b;--accent:#6ea2f5;--accent-soft:#1f2c42;--good:#5fd08a;--bad:#ff8a80;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#15181c;--surface:#1d2127;--text:#e8eaed;--muted:#a0a8b1;--line:#2d333b;--accent:#6ea2f5;--accent-soft:#1f2c42;--good:#5fd08a;--bad:#ff8a80;color-scheme:dark}
*{box-sizing:border-box}
html{scroll-padding-top:env(safe-area-inset-top,0px)}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:28px 20px 40px}
h1{margin:0 0 4px;font-size:26px;letter-spacing:-.01em}
.sub{color:var(--muted);margin:0 0 18px}
.stats{display:flex;flex-wrap:wrap;gap:10px;margin:0 0 20px}
.stat{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:10px 14px}
.stat b{display:block;font-size:20px}.stat span{color:var(--muted);font-size:13px}
.tabs{display:flex;gap:6px;margin:0 0 14px;flex-wrap:wrap}
.tab{border:1px solid var(--line);background:var(--surface);color:var(--text);padding:8px 14px;border-radius:999px;cursor:pointer;font:inherit}
.tab[aria-selected="true"]{background:var(--accent);border-color:var(--accent);color:#fff}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 10px}
input[type=search],select{font:inherit;color:var(--text);background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:8px 10px;min-width:0}
input[type=search]{flex:1 1 220px}
button.act{font:inherit;color:var(--accent);background:transparent;border:1px solid var(--line);border-radius:8px;padding:8px 12px;cursor:pointer}
.count{color:var(--muted);font-size:13px;margin:0 0 8px}
.scroll{overflow-x:auto;border:1px solid var(--line);border-radius:12px;background:var(--surface);max-height:70vh}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{padding:9px 12px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap;vertical-align:top}
td.wrapcell{white-space:normal;min-width:240px;max-width:420px}
th{position:sticky;top:0;background:var(--surface);cursor:pointer;user-select:none;font-weight:600;z-index:1}
th.num,td.num{text-align:right;font-variant-numeric:tabular-nums}
th .arrow{color:var(--accent);margin-left:4px}
tr:hover td{background:var(--accent-soft)}
a{color:var(--accent)}
.good{color:var(--good);font-weight:600}.bad{color:var(--bad);font-weight:600}
.foot{color:var(--muted);font-size:13px;margin-top:22px}
.empty{padding:28px;text-align:center;color:var(--muted)}
</style>
</head>
<body>
<div class="wrap">
  <h1>__TITLE__</h1>
  <p class="sub">__NOTE__</p>
  <div class="stats" id="stats"></div>
  <div class="tabs" id="tabs" role="tablist"></div>
  <div id="panel"></div>
  <p class="foot">__FOOT__</p>
</div>
<script type="application/json" id="data">__DATA__</script>
<script>
(function () {
  var DATA = JSON.parse(document.getElementById("data").textContent);
  var tabsEl = document.getElementById("tabs"), panel = document.getElementById("panel"), statsEl = document.getElementById("stats");
  var state = {};

  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]; }); }
  function fmt(v, col) {
    if (v === "" || v === null || v === undefined) return "";
    if (col.type === "number") {
      var money = /price|cost/i.test(col.key), pct = /pct/.test(col.key);
      if (pct) return Number(v).toFixed(1) + "%";
      if (money) return Number(v).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 4});
      return Number(v).toLocaleString();
    }
    return String(v);
  }
  function cell(v, col) {
    if (v === "" || v === null || v === undefined) return "<td></td>";
    if (col.type === "link") return '<td><a href="' + esc(v) + '" target="_blank" rel="noopener noreferrer">View</a></td>';
    if (col.type === "number") return '<td class="num">' + esc(fmt(v, col)) + "</td>";
    var classes = [];
    if (/^in stock$/i.test(v)) classes.push("good"); else if (/^out of stock$/i.test(v)) classes.push("bad");
    if (/name|description/i.test(col.key)) classes.push("wrapcell");
    return "<td" + (classes.length ? ' class="' + classes.join(" ") + '"' : "") + ">" + esc(v) + "</td>";
  }

  function visibleRows(t) {
    var s = state[t.name], q = s.q.toLowerCase();
    var rows = t.rows.filter(function (r) {
      for (var f in s.filters) { if (s.filters[f] && String(r[f]) !== s.filters[f]) return false; }
      if (!q) return true;
      for (var i = 0; i < r.length; i++) { if (String(r[i]).toLowerCase().indexOf(q) !== -1) return true; }
      return false;
    });
    if (s.sort !== null) {
      var i = s.sort, dir = s.dir, num = t.columns[i].type === "number";
      rows = rows.slice().sort(function (a, b) {
        var x = a[i], y = b[i];
        if (x === "" || x === null) return 1; if (y === "" || y === null) return -1;
        if (num) return (x - y) * dir;
        return String(x).localeCompare(String(y), undefined, {numeric: true}) * dir;
      });
    }
    return rows;
  }

  function toCSV(t, rows) {
    function q(v) { v = (v === null || v === undefined) ? "" : String(v); return /[",\\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }
    var lines = [t.columns.map(function (c) { return q(c.label); }).join(",")];
    rows.forEach(function (r) { lines.push(r.map(q).join(",")); });
    return "\\ufeff" + lines.join("\\r\\n");
  }

  function render(t) {
    var s = state[t.name], rows = visibleRows(t);
    var h = '<div class="bar"><input type="search" id="q" placeholder="Search this table\\u2026" value="' + esc(s.q) + '" aria-label="Search">';
    t.columns.forEach(function (c, i) {
      if (!c.filter) return;
      var opts = {}; t.rows.forEach(function (r) { if (r[i] !== "") opts[r[i]] = 1; });
      h += '<select data-f="' + i + '" aria-label="Filter by ' + esc(c.label) + '"><option value="">' + esc(c.label) + ": all</option>";
      Object.keys(opts).sort().forEach(function (o) { h += '<option value="' + esc(o) + '"' + (s.filters[i] === o ? " selected" : "") + ">" + esc(o) + "</option>"; });
      h += "</select>";
    });
    h += '<button class="act" id="reset">Reset</button><button class="act" id="dl">Download CSV</button></div>';
    h += '<p class="count">Showing ' + rows.length + " of " + t.rows.length + " sample rows</p>";
    if (!rows.length) h += '<div class="scroll"><div class="empty">No rows match your search.</div></div>';
    else {
      h += '<div class="scroll"><table><thead><tr>';
      t.columns.forEach(function (c, i) {
        var arrow = s.sort === i ? '<span class="arrow">' + (s.dir === 1 ? "\\u25B2" : "\\u25BC") + "</span>" : "";
        h += '<th data-s="' + i + '" class="' + (c.type === "number" ? "num" : "") + '">' + esc(c.label) + arrow + "</th>";
      });
      h += "</tr></thead><tbody>";
      rows.forEach(function (r) { h += "<tr>" + r.map(function (v, i) { return cell(v, t.columns[i]); }).join("") + "</tr>"; });
      h += "</tbody></table></div>";
    }
    panel.innerHTML = h;
    var qEl = document.getElementById("q");
    qEl.addEventListener("input", function () { s.q = qEl.value; var pos = qEl.selectionStart; render(t); var n = document.getElementById("q"); n.focus(); n.setSelectionRange(pos, pos); });
    Array.prototype.forEach.call(panel.querySelectorAll("select"), function (el) { el.addEventListener("change", function () { s.filters[el.getAttribute("data-f")] = el.value; render(t); }); });
    Array.prototype.forEach.call(panel.querySelectorAll("th"), function (el) { el.addEventListener("click", function () { var i = Number(el.getAttribute("data-s")); if (s.sort === i) s.dir = -s.dir; else { s.sort = i; s.dir = 1; } render(t); }); });
    document.getElementById("reset").addEventListener("click", function () { state[t.name] = {q: "", filters: {}, sort: null, dir: 1}; render(t); });
    document.getElementById("dl").addEventListener("click", function () {
      try {
        var blob = new Blob([toCSV(t, rows)], {type: "text/csv;charset=utf-8"});
        var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = t.name.toLowerCase().replace(/[^a-z0-9]+/g, "_") + "_sample.csv";
        document.body.appendChild(a); a.click(); document.body.removeChild(a);
      } catch (e) { alert("Your browser blocked the download. Try opening this file directly in Chrome, Edge or Safari."); }
    });
  }

  function show(i) {
    var t = DATA.tables[i];
    Array.prototype.forEach.call(tabsEl.children, function (b, j) { b.setAttribute("aria-selected", j === i ? "true" : "false"); });
    render(t);
  }

  var totals = {rows: 0, shops: 0};
  DATA.tables.forEach(function (t, i) {
    state[t.name] = {q: "", filters: {}, sort: null, dir: 1};
    var b = document.createElement("button"); b.className = "tab"; b.setAttribute("role", "tab"); b.textContent = t.name;
    b.addEventListener("click", function () { show(i); }); tabsEl.appendChild(b);
    totals.shops = Math.max(totals.shops, t.shops || 0);
  });
  function stat(n, l) { return '<div class="stat"><b>' + esc(n) + "</b><span>" + esc(l) + "</span></div>"; }
  var sh = DATA.tables.map(function (t) { return stat(t.total.toLocaleString(), "Total rows \u00b7 " + t.name); }).join("");
  statsEl.innerHTML = sh + (totals.shops ? stat(totals.shops, "shops covered") : "") + stat(DATA.updated, "last updated");
  show(0);
})();
</script>
</body>
</html>
"""


def main():
    parser = argparse.ArgumentParser(description="Build a self-contained buyer preview page from CSV files")
    parser.add_argument("--title", default="Data preview")
    parser.add_argument("--note", default="A sample of the data, in an easy-to-search view. Ask about the full dataset.")
    parser.add_argument("--table", action="append", default=[], help='"Tab name=path.csv[:max_rows]"')
    parser.add_argument("--hide", default="", help="comma-separated extra columns to leave out")
    parser.add_argument("--contact", default="", help="contact line shown at the bottom")
    parser.add_argument("--output", default="preview.html")
    args = parser.parse_args()

    hide = DEFAULT_HIDE | {c.strip() for c in args.hide.split(",") if c.strip()}
    tables = []
    for spec in args.table:
        name, _, rest = spec.partition("=")
        path, _, limit = rest.rpartition(":") if re.search(r":\d+$", rest) else (rest, "", "")
        table = build_table(name.strip(), path.strip(), int(limit) if limit else DEFAULT_MAX_ROWS, hide)
        if table:
            tables.append(table)
    if not tables:
        print("No tables could be built; no preview page was written.")
        sys.exit(0)

    updated = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    payload = {"tables": tables, "updated": updated}
    data_json = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    foot = "This page shows a sample only. Prices and stock were as displayed by each shop at the time of collection and can change."
    if args.contact:
        foot += " Contact: " + html.escape(args.contact)
    page = (PAGE.replace("__TITLE__", html.escape(args.title)).replace("__NOTE__", html.escape(args.note))
            .replace("__FOOT__", foot).replace("__DATA__", data_json))
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(page)
    print(f"Wrote {args.output}: " + ", ".join(f"{t['name']} ({len(t['rows'])} of {t['total']} rows)" for t in tables))


if __name__ == "__main__":
    main()
