#!/usr/bin/env python3
"""Write a spec for any table automatically, so no one has to hand-write spec.json.

Two modes:
  rules  free and instant. Looks at column types, cardinality and names.
  ai     asks Claude to write the spec, validates it by building it, retries on error.
         Falls back to rules if anything fails.

CLI:
  python scripts/auto_spec.py data.csv --out world.html [--ai] [--domain city] [--currency "$"]
"""
import argparse, json, os, re, sys
from pathlib import Path
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_world import build, render, load, numeric, DOMAINS  # noqa: E402
from profile_data import KEYWORDS  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SLOTS = ["fixtures", "movers", "terminals", "actors"]
RESERVED = {"min", "max", "abs", "records", "margin", "uniq", "avg_health"}

MONEY = re.compile(r"sales|revenue|price|cost|amount|profit|income|spend|fee|salary|rent|mrr|arr|fare|charge|budget|tip|value", re.I)
PCTNAME = re.compile(r"rate|pct|percent|ratio|share|margin|churn|retention|discount|yield|conversion", re.I)
MEANISH = re.compile(r"rate|pct|percent|ratio|share|score|rating|age|temp|price|discount|latency|duration|days|wait|time|length|stay|weight|height|margin|churn|retention|yield|conversion", re.I)
LOW_GOOD = re.compile(r"churn|defect|error|fail|delay|late|wait|latency|downtime|readmission|complaint|cancel|reject|scrap|mortality|emission|cost|days|duration|stay", re.I)
HIGH_GOOD = re.compile(r"profit|margin|retention|yield|return|score|satisf|rating|pass|conversion|uptime|efficiency|capacity|growth|nps|income", re.I)
BIG = re.compile(r"sales|revenue|amount|total|spend|income|quantity|qty|count|volume|units|output|production", re.I)
IDNAME = re.compile(r"(^|[\s_\-])(id|uuid|key)$|^id$", re.I)
NOTMEASURE = re.compile(r"postal|zip|phone|pincode|row.?id|index", re.I)
IDPREF = re.compile(r"order|transaction|invoice|visit|admission|patient|customer|user|session|ticket", re.I)


def slug(name, used):
    s = re.sub(r"\W+", "_", str(name).strip().lower()).strip("_") or "col"
    if s[0].isdigit(): s = "c_" + s
    if s in RESERVED or s in used: s = s + "_c"
    while s in used: s += "x"
    used.add(s)
    return s


def classify(df):
    """Split columns into measures, dimensions and id-like columns."""
    n = len(df); measures, dims, ids = [], [], []
    for c in df.columns:
        s = df[c]; nun = s.nunique(dropna=True); name = str(c)
        if nun < 2 or s.dtype == bool and nun < 2: continue
        if pd.api.types.is_datetime64_any_dtype(s): continue
        is_num = pd.api.types.is_numeric_dtype(s) and s.dtype != bool
        if not is_num and s.dtype == object:
            is_num = numeric(s.head(5000)).notna().mean() > 0.9 and nun > 12
        if not is_num and re.search(r"date|time", name, re.I): continue
        if NOTMEASURE.search(name) or (IDNAME.search(name) and nun / max(n, 1) > 0.3):
            ids.append((c, nun)); continue
        if is_num:
            if nun > 12 or pd.api.types.is_float_dtype(s): measures.append(c)
            elif 2 <= nun <= 60: dims.append((c, nun))
        elif 2 <= nun <= 60: dims.append((c, nun))
        elif nun / max(n, 1) > 0.5: ids.append((c, nun))
    return {"measures": measures, "dims": dims, "ids": ids}


def one_to_one(df, a, b):
    d = df[[a, b]].head(200000).drop_duplicates()
    return len(d) == d[a].nunique() == d[b].nunique()


def assign_slots(df, dims, forced=None):
    nun = dict(dims); free = [c for c, _ in dims]; chosen = {}
    forced = forced or {}
    for k, v in forced.items():
        if v: chosen[k] = v
    taken = list(chosen.values())
    free = [c for c in free if c not in taken and not any(one_to_one(df, c, t) for t in taken)]
    rules = {"fixtures": [(4, 12, 7), (3, 60, 7)], "movers": [(4, 12, 6), (3, 60, 6)],
             "terminals": [(2, 5, 3)], "actors": [(2, 5, 3), (2, 8, 4)]}
    for slot in SLOTS:
        if slot in forced: continue
        for lo, hi, ideal in rules[slot]:
            ok = [c for c in free if lo <= nun[c] <= hi]
            if ok:
                c = min(ok, key=lambda x: abs(nun[x] - ideal))
                chosen[slot] = c; taken.append(c)
                free = [x for x in free if x != c and not one_to_one(df, x, c)]
                break
    return chosen


def fmt_val(v, fmt, cur="$"):
    if v is None: return "n/a"
    def compact(x):
        a = abs(x)
        for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
            if a >= div: return f"{x / div:.1f}{suf}"
        return f"{x:.0f}" if a >= 100 else f"{x:.2f}".rstrip("0").rstrip(".")
    if fmt == "pct": return f"{v:.1f}%"
    if fmt == "money": return ("-" if v < 0 else "") + cur + compact(abs(v))
    return compact(v)


def add_story(spec, df):
    """Write a story from the built numbers only. Never invents anything."""
    spec.pop("story", None)
    data = build(df, spec); h = data["health"]
    if not h: return spec
    slot = data["slots"].get("fixtures") or next(iter(data["slots"].values()), None)
    if not slot: return spec
    items = [i for i in slot["items"] if i.get("health") is not None]
    if len(items) < 2: return spec
    ov = data["overall"].get(h["key"]); cur = data["currency"]
    seq = h["mode"] == "sequential"
    if seq or h["good"] == "high": worst = min(items, key=lambda i: i["health"]); word = "lowest"
    else: worst = max(items, key=lambda i: i["health"]); word = "highest"
    if seq:
        worst = max(items, key=lambda i: i["health"]); word = "highest"
    txt = f"{worst['name']} has the {word} {h['label'].lower()} at {fmt_val(worst['health'], h['fmt'], cur)}, against {fmt_val(ov, h['fmt'], cur)} overall."
    spec["story"] = {"kind": "good" if seq else "bad", "title": "Standout" if seq else "Weakest spot", "text": txt}
    return spec


def summarize(df, spec, data=None):
    """Plain-language lines about what was chosen and what was left out."""
    data = data or build(df, spec); out = []
    out.append(f"Kit: {data['domain']}")
    for k, s in data["slots"].items():
        dim = spec["slots"][k]["dimension"]; total = df[dim].nunique()
        shown = len(s["items"])
        line = f"{k}: {dim} ({shown} shown"
        line += f", {total - shown} left out)" if total > shown else ")"
        out.append(line)
    h = data["health"]
    if h:
        out.append(f"Color shows: {h['label']}" + (f" ({'higher' if h['good'] == 'high' else 'lower'} is better)" if h["mode"] == "diverging" else " (no good or bad, darker = more)"))
    return out


# ---------------- rules ----------------

def rules_spec(df, name="Data", domain=None, currency="$", slots=None):
    info = classify(df); meas = info["measures"]; dims = info["dims"]
    if not dims: raise ValueError("No category columns found (2 to 60 distinct values). A 3D world needs at least one.")
    used = set(); metrics = []

    def add(m): metrics.append(m); return m["key"]

    rec = add({"key": "records", "label": "Records", "agg": "rows", "fmt": "int"})
    meas_sorted = sorted(meas, key=lambda c: (0 if BIG.search(str(c)) else 1, 0 if MONEY.search(str(c)) else 1))
    keys = {}  # column -> metric key
    for c in meas_sorted[:4]:
        s = numeric(df[c]); mx, mn = s.max(), s.min(); nm = str(c)
        ratey = bool(MEANISH.search(nm))
        d = {"key": slug(c, used), "label": nm, "agg": "mean" if ratey else "sum", "col": c}
        if ratey and mn >= 0 and mx <= 1.0 and PCTNAME.search(nm): d.update(mult=100, fmt="pct")
        elif ratey and PCTNAME.search(nm) and mx <= 100: d["fmt"] = "pct"
        elif MONEY.search(nm): d["fmt"] = "money"
        else: d["fmt"] = "num" if not ratey else "dec"
        if ratey: d["label"] = "Avg " + nm
        keys[c] = add(d)
    uid = None
    if info["ids"]:
        pref = [c for c, _ in info["ids"] if IDPREF.search(str(c))] or [info["ids"][0][0]]
        uid = add({"key": "uniq", "label": "Unique " + str(pref[0]), "agg": "nunique", "col": pref[0], "fmt": "int"})

    primary = next((keys[c] for c in meas_sorted if c in keys and metrics_agg(metrics, keys[c]) == "sum"), None) or next(iter(keys.values()), rec)
    plabel = next(m["label"] for m in metrics if m["key"] == primary).lower()

    # health metric
    health = None
    prof = next((c for c in keys if re.search(r"profit|net|gain", str(c), re.I) and metrics_agg(metrics, keys[c]) == "sum"), None)
    rev = next((c for c in keys if re.search(r"sales|revenue|turnover", str(c), re.I) and metrics_agg(metrics, keys[c]) == "sum"), None)
    if prof and rev and prof != rev:
        hk = add({"key": "margin", "label": "Margin", "expr": f"{keys[prof]}/{keys[rev]}*100", "fmt": "pct"})
        health = {"metric": hk, "good": "high", "goodText": "Healthy", "badText": "Losing money"}
    else:
        for c in sorted(keys, key=lambda c: 0 if PCTNAME.search(str(c)) else 1):
            nm = str(c); m = next(x for x in metrics if x["key"] == keys[c])
            if m["agg"] == "mean" and (LOW_GOOD.search(nm) or HIGH_GOOD.search(nm)):
                low = bool(LOW_GOOD.search(nm)) and not HIGH_GOOD.search(nm)
                health = {"metric": keys[c], "good": "low" if low else "high"}; break
        if not health:
            for c in meas:
                nm = str(c)
                if c in keys and metrics_agg(metrics, keys[c]) == "mean": continue
                if LOW_GOOD.search(nm) or HIGH_GOOD.search(nm):
                    low = bool(LOW_GOOD.search(nm)) and not HIGH_GOOD.search(nm)
                    mk = add({"key": slug("avg_" + nm, used), "label": "Avg " + nm, "agg": "mean", "col": c,
                              "fmt": "money" if MONEY.search(nm) else "dec"})
                    health = {"metric": mk, "good": "low" if low else "high"}; break
    if not health:
        if primary != rec:
            hk = add({"key": "avg_health", "label": "Avg per record", "expr": f"{primary}/records", "fmt": "money" if next(m for m in metrics if m["key"] == primary)["fmt"] == "money" else "dec"})
        else: hk = rec
        health = {"metric": hk, "good": "high", "mode": "sequential"}

    kp = []
    for k in (primary, health["metric"], rec, uid, *keys.values()):
        if k and k not in kp: kp.append(k)
    kpis = kp[:4]; card = kp[:4]

    chosen = assign_slots(df, dims, slots)
    sl = {}
    base = {"size": primary, "sizeLabel": plabel}
    for k, col in chosen.items():
        o = {"dimension": col, "label": str(col), **base}
        if k == "fixtures": o.update(top=8, rank_by=primary)
        elif k == "movers": o.update(top=6, speed=rec)
        elif k == "terminals": o["card"] = card
        elif k == "actors": o.update(people=17, card=card)
        sl[k] = o

    dom = domain
    if not dom:
        names = " ".join(str(c).lower() for c in df.columns)
        sc = {d: sum(w in names for w in ws.split()) for d, ws in KEYWORDS.items()}
        dom = max(sc, key=sc.get) if max(sc.values()) > 0 else "city"
    spec = {"title": name, "subtitle": f"{len(df):,} rows, {len(df.columns)} columns", "domain": dom, "currency": currency,
            "metrics": metrics, "kpis": kpis, "health": health, "card": card, "slots": sl}
    return add_story(spec, df)


def metrics_agg(metrics, key):
    return next((m.get("agg") for m in metrics if m["key"] == key), None)


# ---------------- ai ----------------

def profile_text(df):
    lines = []
    for c in df.columns:
        s = df[c]; nun = s.nunique(dropna=True)
        extra = ""
        sn = numeric(s)
        if sn.notna().mean() > 0.9 and nun > 2: extra = f" min={sn.min():.4g} max={sn.max():.4g}"
        lines.append(f"- {c!r} dtype={s.dtype} unique={nun}{extra} sample={[str(x) for x in s.dropna().unique()[:4]]}")
    return "\n".join(lines)


def llm_spec(df, name="Data", domain=None, currency="$", api_key=None, model=None, tries=3, log=None):
    import anthropic
    client = anthropic.Anthropic(api_key=api_key or os.environ.get("ANTHROPIC_API_KEY"))
    model = model or os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
    schema = (ROOT / "references" / "spec-schema.md").read_text()
    domains = (ROOT / "references" / "domains.md").read_text()
    system = ("You write spec.json files for a 3D data-world builder. Reply with ONE JSON object only, no prose, no code fences. "
              "Use column names exactly as given. Metric keys must be lowercase identifiers. Define metrics before using them in expr. "
              "Pick the health metric carefully and set good to high or low correctly. "
              "Do NOT include 'story' or 'notes'; they are generated from the numbers later. "
              f"Domain must be one of {DOMAINS}. Include slots only for columns that fit. Max 4 kpis, exactly 4 card metrics.\n\n"
              f"SPEC FORMAT:\n{schema}\n\nDOMAIN GUIDE:\n{domains}")
    user = f"File: {name}\nRows: {len(df)}\nColumns:\n{profile_text(df)}\n" + (f"Use domain: {domain}\n" if domain else "") + f"Currency: {currency}"
    msgs = [{"role": "user", "content": user}]
    err = None
    for i in range(tries):
        r = client.messages.create(model=model, max_tokens=3000, system=system, messages=msgs)
        txt = "".join(b.text for b in r.content if b.type == "text")
        try:
            spec = json.loads(txt[txt.index("{"): txt.rindex("}") + 1])
            spec.pop("story", None); spec.pop("notes", None); spec.pop("filter", None)
            spec.setdefault("title", name); spec["currency"] = currency
            if domain: spec["domain"] = domain
            build(df, spec)
            return add_story(spec, df)
        except (SystemExit, Exception) as e:  # build() raises SystemExit on bad specs
            err = str(e) or repr(e)
            if log: log(f"AI attempt {i + 1} failed: {err}")
            msgs += [{"role": "assistant", "content": txt}, {"role": "user", "content": f"That spec failed: {err}\nReturn the corrected JSON only."}]
    raise RuntimeError(f"AI spec failed after {tries} tries: {err}")


# ---------------- public ----------------

def make_spec(df, name="Data", domain=None, currency="$", use_ai=False, api_key=None, slots=None, log=None):
    """Return a valid spec for df. `slots` forces columns: {"fixtures": "Col", "movers": None, ...}."""
    spec = None
    if use_ai:
        try: spec = llm_spec(df, name, domain, currency, api_key, log=log)
        except Exception as e:
            if log: log(f"AI unavailable, used rules instead ({e})")
    if spec is None: spec = rules_spec(df, name, domain, currency, None if use_ai else slots)
    if slots and use_ai and spec: spec = apply_slots(spec, df, slots)
    return spec


def apply_slots(spec, df, slots):
    """Force slot columns on an existing spec, then rebuild the story."""
    spec = json.loads(json.dumps(spec)); size = spec["kpis"][0]
    tmpl = next(iter(spec["slots"].values()), {"size": size})
    for k, col in slots.items():
        if not col: spec["slots"].pop(k, None); continue
        o = dict(spec["slots"].get(k) or {"size": tmpl.get("size", size), "sizeLabel": tmpl.get("sizeLabel", "")})
        o["dimension"] = col; o["label"] = str(col)
        spec["slots"][k] = o
    if not spec["slots"]: raise ValueError("At least one slot needs a column.")
    return add_story(spec, df)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data"); ap.add_argument("--out", required=True)
    ap.add_argument("--domain", choices=DOMAINS); ap.add_argument("--currency", default="$")
    ap.add_argument("--ai", action="store_true", help="use Claude (needs ANTHROPIC_API_KEY)")
    ap.add_argument("--spec-out", help="also save the generated spec.json")
    a = ap.parse_args()
    df = load(a.data); name = Path(a.data).stem.replace("_", " ").replace("-", " ").title()
    spec = make_spec(df, name, a.domain, a.currency, a.ai, log=print)
    data = build(df, spec)
    Path(a.out).write_text(render(data))
    if a.spec_out: Path(a.spec_out).write_text(json.dumps(spec, indent=2))
    print("\n".join(summarize(df, spec, data)))
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
