"""Wash Rate Analysis module. All money is USD. Only creates its own wr_* tables."""
import io, sqlite3
import pandas as pd
import streamlit as st

UNITS = ["KC Washing", "Windy Washing", "Vogra Washing"]
KEY = ["month", "unit", "sewing_unit", "buyer", "style", "color", "wash_type"]
CATS = ["Without R&D Cost", "ERP Rate Missing", "Below Actual Cost", "Below 10%",
        "10% Margin", "20% Margin", "30% Margin"]   # also the worst-first order

def db(path):
    c = sqlite3.connect(path, timeout=30)
    c.executescript(f"""
    CREATE TABLE IF NOT EXISTS wr_plan(id INTEGER PRIMARY KEY, {",".join(k+" TEXT NOT NULL" for k in KEY)},
      qty REAL, rnd REAL, erp REAL, chem REAL, remarks TEXT, UNIQUE({",".join(KEY)}));
    CREATE TABLE IF NOT EXISTS wr_bulk(id INTEGER PRIMARY KEY, plan_id INTEGER, qty REAL, cost REAL,
      remarks TEXT, by_user TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS wr_audit(id INTEGER PRIMARY KEY, plan_id INTEGER, field TEXT, old TEXT,
      new TEXT, by_user TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);""")
    return c

def unit_name(x):
    s = str(x).strip().lower()
    return next((u for u in UNITS if s.startswith(u.split()[0].lower())), None)

def read_plan(file):
    raw = pd.read_excel(file, header=None)
    h = next(i for i, r in raw.iterrows() if "Washing Factory" in [str(v).strip() for v in r])
    d = raw.iloc[h+1:].copy()
    d.columns = [str(v).strip() for v in raw.iloc[h]]
    d = d[["Month", "Washing Factory", "Sewing Unit", "Buyer", "Style", "Color", "Wash Type", "Wash Plan"]]
    d.columns = KEY + ["qty"]
    d = d.dropna(subset=["style"])
    d["month"] = pd.to_datetime(d.month, errors="coerce").dt.strftime("%Y-%m")
    d["unit"] = d.unit.map(unit_name)
    d["qty"] = pd.to_numeric(d.qty, errors="coerce")
    for k in KEY[2:]:
        d[k] = d[k].fillna("").astype(str).str.strip()
    bad = d[d.month.isna() | d.unit.isna() | d.qty.isna()]
    good = d.drop(bad.index).groupby(KEY, as_index=False).qty.sum()   # split lines are added together
    return good, bad

def category(rnd, erp):
    if pd.isna(rnd) or rnd <= 0: return CATS[0]
    if pd.isna(erp) or erp <= 0: return CATS[1]
    r = erp / rnd + 1e-9          # targets = cost x 1.1 / 1.2 / 1.3, as in the workbook
    return CATS[2 + (r >= 1) + (r >= 1.1) + (r >= 1.2) + (r >= 1.3)]

def analyse(d):
    d = d.copy()
    for c in ["qty", "rnd", "erp", "chem"]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d["status"] = [category(a, b) for a, b in zip(d.rnd, d.erp)]
    for p in (10, 20, 30):
        d[f"target_{p}"] = d.rnd * (1 + p/100)
    d["profit_on_cost_pct"] = (d.erp / d.rnd - 1) * 100
    d["loss_per_dzn"] = (d.rnd - d.erp).clip(lower=0)
    d["total_loss"] = d.loss_per_dzn / 12 * d.qty
    return d

def summary(d, label):
    s = (d.assign(o=d.status.map(CATS.index)).sort_values("o")
          .drop_duplicates(["month", "unit", "style", "color"]))   # one count per style-colour, worst case
    n, priced = len(s), d[d.erp > 0]
    out = {"Unit": label, "Total Style (Color wise)": n, "Total Buyer": d.buyer.str.lower().nunique()}
    for c in CATS:
        k = int((s.status == c).sum())
        out[c] = f"{k} ({k/n:.1%})" if n else "0"
    out["Potential Loss (USD)"] = f"${d.total_loss.sum():,.2f}"
    out["Avg Wash Rate / DZN"] = (f"${(priced.erp*priced.qty).sum()/priced.qty.sum():,.2f}"
                                  if priced.qty.sum() else "Pending")
    out["Remarks Entered"] = int(d.remarks.fillna("").ne("").sum())
    return out

def to_excel(sheets):
    b = io.BytesIO()
    with pd.ExcelWriter(b, engine="openpyxl") as w:
        for name, f in sheets.items():
            f.to_excel(w, sheet_name=name, index=False)
    return b.getvalue()

def render(username, role, unit=None, db_path="wash_rate.db"):
    """role: 'admin', 'head_office', 'rnd', 'store' or 'unit_head', taken from YOUR login code."""
    ho = role in ("admin", "head_office")
    if not ho and (role not in ("rnd", "store", "unit_head") or unit not in UNITS):
        st.error("You do not have access to Wash Rate Analysis."); return
    con = db(db_path)
    st.header("Wash Rate Analysis (USD)")

    if ho:
        with st.expander("Import monthly wash plan"):
            f = st.file_uploader("Wash plan (.xlsx)", type="xlsx", key="wr_file")
            if f:
                good, bad = read_plan(f)
                st.write(f"{len(good)} rows ready, {len(bad)} rejected. Existing rows are skipped.")
                st.dataframe(good)
                if len(bad): st.dataframe(bad)
                if st.button("Save import", key="wr_save"):
                    before = con.total_changes
                    with con:
                        con.executemany(f"INSERT OR IGNORE INTO wr_plan({','.join(KEY)},qty) VALUES({','.join('?'*8)})",
                                        good[KEY+["qty"]].values.tolist())
                    st.success(f"{con.total_changes-before} new rows saved.")

    d = pd.read_sql("SELECT * FROM wr_plan", con)
    if not ho: d = d[d.unit == unit]                 # access filter before anything is shown
    if d.empty: st.info("No plan imported yet."); return
    month = st.selectbox("Month", sorted(d.month.unique(), reverse=True), key="wr_month")
    d = d[d.month == month]
    if ho:
        pick = st.selectbox("Unit", ["All Units"] + UNITS, key="wr_unit")
        if pick != "All Units": d = d[d.unit == pick]
    for col in ["buyer", "style", "color", "wash_type"]:
        sel = st.multiselect(col.replace("_", " ").title(), sorted(d[col].unique()), key="wr_"+col)
        if sel: d = d[d[col].isin(sel)]
    if d.empty: st.info("No matching rows."); return
    d = analyse(d)

    total = summary(d, "Consolidated" if d.unit.nunique() > 1 else d.unit.iloc[0])
    cols = st.columns(4)
    for i, (k, v) in enumerate(list(total.items())[1:]):
        cols[i % 4].metric(k, v)
    units = pd.DataFrame([summary(g, u) for u, g in d.groupby("unit")])
    st.subheader("Unit-wise Summary"); st.dataframe(units, hide_index=True)
    st.bar_chart(d.status.value_counts())
    st.subheader("Style-wise Details")

    editable = {"admin": ["rnd", "chem", "erp", "remarks"], "rnd": ["rnd", "chem", "remarks"]}.get(role, [])
    view = d.set_index("id")
    if editable:
        new = st.data_editor(view, disabled=[c for c in view if c not in editable], key="wr_edit")
        if st.button("Save changes", key="wr_upd"):
            with con:
                for c in editable:
                    for i in view.index:
                        a, b = view.at[i, c], new.at[i, c]
                        if (pd.isna(a) and pd.isna(b)) or a == b: continue
                        b = None if pd.isna(b) else b
                        con.execute(f"UPDATE wr_plan SET {c}=? WHERE id=?", (b, int(i)))
                        con.execute("INSERT INTO wr_audit(plan_id,field,old,new,by_user) VALUES(?,?,?,?,?)",
                                    (int(i), c, str(a), str(b), username))
            st.rerun()
    else:
        st.dataframe(view)

    if role in ("store", "admin"):
        with st.form("wr_bulk_form", clear_on_submit=True):
            st.write("Actual bulk cost (a correction is a new entry; history is kept)")
            pid = st.selectbox("Style line", view.index, format_func=lambda i: " | ".join(str(view.at[i, k]) for k in KEY[1:]))
            q = st.number_input("Actual bulk quantity", min_value=0)
            cost = st.number_input("Actual bulk cost, total USD", min_value=0.0)
            note = st.text_input("Remarks")
            if st.form_submit_button("Save") and q > 0 and cost > 0:
                with con:
                    con.execute("INSERT INTO wr_bulk(plan_id,qty,cost,remarks,by_user) VALUES(?,?,?,?,?)",
                                (int(pid), q, cost, note, username))
                st.success("Saved.")

    bulk = pd.read_sql("SELECT * FROM wr_bulk", con)
    bulk = d[["id"]+KEY].merge(bulk.rename(columns={"id": "entry", "plan_id": "id"}), on="id")
    st.subheader("Actual Bulk Cost History"); st.dataframe(bulk, hide_index=True)
    buyers = pd.DataFrame([summary(g, f"{u} / {b}") for (u, b), g in d.groupby(["unit", "buyer"])])
    st.download_button("Download Excel", to_excel({
        "Executive Summary": pd.DataFrame(total.items(), columns=["Particulars", "Value"]).astype(str),
        "Unit-wise Summary": units, "Style-wise Details": d, "Buyer-wise Analysis": buyers,
        "Loss Analysis": d[d.total_loss > 0].sort_values("total_loss", ascending=False),
        "Actual Bulk Cost": bulk}), f"wash_rate_{month}.xlsx", key="wr_dl")
