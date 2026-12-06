"""Upload any CSV or Excel file, get an interactive 3D world.

Run:  streamlit run app.py
"""
import os, sys, tempfile
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
from build_world import build, render, load, DOMAINS  # noqa: E402
from auto_spec import make_spec, classify, apply_slots, summarize, SLOTS  # noqa: E402

st.set_page_config(page_title="Data World 3D", layout="wide")
st.title("Upload data, get a 3D world")

with st.sidebar:
    st.header("Options")
    currency = st.text_input("Currency symbol", "$")
    domain = st.selectbox("World style", ["auto"] + DOMAINS)
    use_ai = st.checkbox("Let Claude design the mapping", help="Sends column names and a few sample values to the Anthropic API.")
    key = st.text_input("Anthropic API key", type="password", value=os.environ.get("ANTHROPIC_API_KEY", "")) if use_ai else None
    st.caption("The 3D page loads three.js from a CDN, so viewers need internet.")


@st.cache_data(show_spinner="Reading file...")
def read(name, raw):
    with tempfile.NamedTemporaryFile(delete=False, suffix=Path(name).suffix) as t:
        t.write(raw); p = t.name
    try: return load(p)
    finally: os.unlink(p)


f = st.file_uploader("CSV, Excel, JSON or Parquet", type=["csv", "tsv", "xlsx", "xls", "json", "parquet"])
if not f:
    st.info("Drop a file with at least one number column and one category column (2 to 60 distinct values).")
    st.stop()

raw = f.getvalue()
try: df = read(f.name, raw)
except BaseException as e:
    st.error(f"Could not read the file: {e}"); st.stop()
df.columns = [str(c).strip() for c in df.columns]
st.caption(f"{len(df):,} rows, {len(df.columns)} columns")

name = Path(f.name).stem.replace("_", " ").replace("-", " ").title()
ck = (f.name, len(raw), currency, domain, use_ai)
if st.session_state.get("ck") != ck:
    logs = []
    try:
        with st.spinner("Designing the world..."):
            st.session_state.spec = make_spec(df, name, None if domain == "auto" else domain, currency, use_ai, key or None, log=logs.append)
        st.session_state.logs = logs; st.session_state.ck = ck
    except Exception as e:
        st.error(str(e)); st.stop()
spec = st.session_state.spec

with st.expander("Change what each part of the world shows"):
    dims = [c for c, _ in classify(df)["dims"]]
    opts = ["(none)"] + dims
    labels = {"fixtures": "Shelves, racks, beds (main things)", "movers": "Vehicles (places or flows)",
              "terminals": "Desks, bays (process steps)", "actors": "People (groups)"}
    picks = {}
    cols = st.columns(4)
    for i, k in enumerate(SLOTS):
        cur = spec["slots"].get(k, {}).get("dimension")
        idx = opts.index(cur) if cur in opts else 0
        v = cols[i].selectbox(labels[k], opts, index=idx, key=f"slot_{k}_{st.session_state.ck}")
        picks[k] = None if v == "(none)" else v
    if any(picks[k] != spec["slots"].get(k, {}).get("dimension") for k in SLOTS):
        try: spec = apply_slots(spec, df, picks)
        except Exception as e: st.error(str(e)); st.stop()

try:
    data = build(df, spec)
    html = render(data)
except SystemExit as e:
    st.error(f"Could not build: {e}"); st.stop()

for line in st.session_state.get("logs", []): st.warning(line)
with st.expander("What was chosen, and what was left out", expanded=True):
    for line in summarize(df, spec, data): st.write("- " + line)
    if data.get("story"): st.write(f"- Story: {data['story']['text']}")

c1, c2 = st.columns([1, 1])
c1.download_button("Download the 3D world (HTML)", html, f"{Path(f.name).stem}-3d.html", "text/html")
import json
c2.download_button("Download spec.json", json.dumps(spec, indent=2), "spec.json", "application/json")
components.html(html, height=780, scrolling=False)
