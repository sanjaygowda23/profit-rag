"""Step D: Streamlit UI with a per-query and per-session token counter.

    streamlit run app.py
"""
from html import escape

import streamlit as st

import llm_client
from drive_helper import DataError, DriveStore, LocalStore
from pipeline import answer, rs
from query_parser import ParseError, clear_llm_cache

st.set_page_config(page_title="Profit RAG", page_icon="◆", layout="centered")

ss = st.session_state
ss.setdefault("session_tokens", 0)
ss.setdefault("history", [])
ss.setdefault("last", None)       # ("ok", Answer, source) | ("error", message, tokens tuple)

EXAMPLES = ["First week of the year", "10 Mar to 20 Mar", "Q1",
            "New Year's Day to Republic Day", "31 Feb"]

# ---------------------------------------------------------------- style
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600&family=JetBrains+Mono:wght@400;500&display=swap');
:root { --ink:#111113; --muted:#71717A; --faint:#A1A1AA; --line:#E6E6E1; --card:#FFFFFF;
        --accent:#0E7C66; --accent-soft:#E8F3EF; --danger:#B42318; --danger-soft:#FDF1EF; }
html, body, .stApp, .stApp p, .stApp div, .stApp span, .stApp input, .stApp button, .stApp label, .stApp summary, .stApp h1 { font-family:'Inter', system-ui, sans-serif; }
.stApp [data-testid="stIconMaterial"], .stApp .material-symbols-rounded { font-family:'Material Symbols Rounded' !important; }
.stApp { background:#FAFAF8; }
[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stDecoration"], footer, #MainMenu { display:none !important; }
.block-container { max-width:720px; padding-top:3.5rem; padding-bottom:5rem; }

/* header */
.brand { display:flex; align-items:center; gap:.55rem; font-weight:600; font-size:.95rem; letter-spacing:-.01em; }
.brand-mark { width:10px; height:10px; background:var(--accent); transform:rotate(45deg); border-radius:2px; }
.brand-sub { color:var(--faint); font-weight:400; }
.hero { margin:3.2rem 0 1.6rem; }
.hero .title { font-size:2.6rem; line-height:1.1; font-weight:500; letter-spacing:-.035em; color:var(--ink); }
.hero .title .dim { color:var(--faint); }
.hero p { color:var(--muted); font-size:.98rem; margin:.9rem 0 0; max-width:34rem; }

/* input row */
[data-testid="stForm"] { border:none; padding:0; background:transparent; }
[data-testid="stTextInput"] div[data-baseweb="input"] { border-radius:14px; border:1px solid var(--line); background:var(--card); }
[data-testid="stTextInput"] div[data-baseweb="input"]:focus-within { border-color:var(--ink); }
[data-testid="stTextInput"] div[data-baseweb="base-input"], [data-testid="stTextInput"] input { background:var(--card); }
[data-testid="stTextInputRootElement"] { height:52px; }
[data-testid="stTextInput"] input { height:100%; font-size:1rem; padding-left:1rem; }
[data-testid="stFormSubmitButton"] button { height:52px; min-height:52px; border-radius:14px; background:var(--ink); border:1px solid var(--ink); color:#fff; font-weight:500; }
[data-testid="stFormSubmitButton"] button:hover { background:#000; border-color:#000; color:#fff; }

/* example chips */
[data-testid="stButtonGroup"] button { border-radius:999px; font-size:.8rem; color:var(--muted); background:transparent; border-color:var(--line); padding:.15rem .8rem; min-height:0; }
[data-testid="stButtonGroup"] button:hover { color:var(--ink); border-color:var(--faint); }

/* result card */
.card { background:var(--card); border:1px solid var(--line); border-radius:18px; padding:2rem 2rem 1.6rem; margin-top:2.2rem; }
.eyebrow { font-size:.72rem; letter-spacing:.12em; text-transform:uppercase; color:var(--faint); font-weight:500; }
.amount { font-size:3.6rem; font-weight:500; letter-spacing:-.045em; line-height:1.05; margin:.35rem 0 .5rem; color:var(--ink); font-variant-numeric:tabular-nums; }
.amount small { font-size:1.4rem; color:var(--faint); font-weight:400; letter-spacing:0; margin-right:.35rem; }
.range { color:var(--muted); font-size:.95rem; }
.badge { display:inline-block; font-size:.75rem; padding:.18rem .6rem; border-radius:999px; background:var(--accent-soft); color:var(--accent); font-weight:500; margin-left:.5rem; vertical-align:1px; }
.badge.llm { background:#F1F0FB; color:#4B3FB5; }
.stats { display:grid; grid-template-columns:repeat(4, 1fr); margin-top:1.7rem; border-top:1px solid var(--line); }
.stats div { padding:1rem 0 0; }
.stats div + div { padding-left:1.1rem; border-left:1px solid var(--line); }
.stats span { display:block; font-size:.72rem; color:var(--faint); text-transform:uppercase; letter-spacing:.08em; }
.stats b { display:block; font-weight:500; font-size:1.15rem; margin-top:.25rem; font-family:'JetBrains Mono', monospace; color:var(--ink); }
.session { color:var(--faint); font-size:.8rem; margin-top:1.3rem; }
.session b { color:var(--muted); font-weight:500; }

.card.error { border-color:#F3D2CD; background:var(--danger-soft); padding:1.3rem 1.5rem; }
.card.error .eyebrow { color:var(--danger); }
.card.error p { margin:.4rem 0 0; color:#7A271A; }

/* expanders + footer */
[data-testid="stExpander"] details { border:none; border-top:1px solid var(--line); border-radius:0; }
[data-testid="stExpander"] summary { padding-left:0; color:var(--muted); font-size:.88rem; }
.sum { font-family:'JetBrains Mono', monospace; font-size:.78rem; color:var(--muted); margin-top:.5rem; }
.foot { color:var(--faint); font-size:.78rem; margin-top:3.5rem; text-align:center; }
</style>
""", unsafe_allow_html=True)


@st.cache_resource(show_spinner="Connecting to data source…")
def get_store(source: str):
    return DriveStore() if source == "drive" else LocalStore()


def use_example():
    ex = ss.get("example")
    if ex:
        ss.q = ex
        ss.pending = ex
    ss.example = None


# ---------------------------------------------------------------- header + settings
left, right = st.columns([4, 1.3], vertical_alignment="center")
with right:
    with st.popover("Settings", icon=":material/tune:", width="stretch"):
        source = st.radio("Data source", ["drive", "local"], horizontal=True,
                          format_func=lambda s: "Google Drive" if s == "drive" else "Local (offline)")
        if llm_client.is_configured():
            st.caption(f"LLM fallback · {llm_client.provider()} · `{llm_client.model_name()}`")
        else:
            st.caption("LLM fallback · not configured (rules only)")
        try:
            _store = get_store(source)
            st.caption(f"Files cached · {_store.cached_count} / 365")
            if _store.cached_count < 365 and st.button("Preload all files", width="stretch"):
                with st.spinner("Downloading all 365 files…"):
                    _store.get_profits(1, 365)
                st.rerun()
            if _store.cached_count and st.button("Clear cache (re-read files)", width="stretch"):
                _store.clear_cache()
                st.rerun()
        except Exception as e:
            st.warning(f"Data source not ready: {e}")
        if st.button("Clear LLM answer cache", width="stretch"):
            clear_llm_cache()
            st.toast("LLM answer cache cleared")
        if st.button("Reset session", width="stretch"):
            ss.session_tokens, ss.history, ss.last = 0, [], None
            st.rerun()

with left:
    where = "Google Drive" if source == "drive" else "local files"
    st.markdown(f'<div class="brand"><div class="brand-mark"></div>Profit RAG'
                f'<span class="brand-sub">· {where} · 365 Excel files</span></div>',
                unsafe_allow_html=True)

st.markdown("""
<div class="hero">
  <div class="title">Profit for any date range.<br><span class="dim">Exact, and almost free.</span></div>
  <p>Ask in plain English. Rules or a small LLM turn the question into dates,
     the matching Excel files are retrieved, and Python adds them up.</p>
</div>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------- input
with st.form("ask", border=False):
    c1, c2 = st.columns([5, 1], vertical_alignment="bottom")
    query = c1.text_input("Question", key="q", label_visibility="collapsed",
                          placeholder="Total profit for the first week of the year?")
    submitted = c2.form_submit_button("Ask", width="stretch")

st.pills("Examples", EXAMPLES, key="example", on_change=use_example, label_visibility="collapsed")

run_query = ss.pop("pending", None) or (query if submitted else None)

if run_query:
    try:
        store = get_store(source)
        with st.spinner(f"Reading files from {where}…"):
            a = answer(run_query, store)
    except ParseError as e:
        ss.session_tokens += e.total_tokens
        ss.history.append((run_query, "—", e.total_tokens))
        ss.last = ("error", str(e), (e.input_tokens, e.output_tokens))
    except DataError as e:
        ss.last = ("error", f"Data problem: {e}", (0, 0))
    except Exception as e:  # Drive / network errors
        ss.last = ("error", f"Unexpected error: {e}", (0, 0))
    else:
        ss.session_tokens += a.parse.total_tokens
        ss.history.append((run_query, rs(a.total), a.parse.total_tokens))
        ss.last = ("ok", a, store.source)

# ---------------------------------------------------------------- result
session_line = (f'<div class="session">Session · <b>{ss.session_tokens} tokens</b> '
                f'across <b>{len(ss.history)}</b> quer{"y" if len(ss.history) == 1 else "ies"}</div>')

if ss.last and ss.last[0] == "error":
    _, msg, (inp, out) = ss.last
    tok = f" · {inp + out} tokens (in {inp} / out {out})" if inp + out else ""
    st.markdown(f'<div class="card error"><div class="eyebrow">Can\'t answer that{tok}</div>'
                f'<p>{escape(msg)}</p></div>{session_line}', unsafe_allow_html=True)

elif ss.last:
    _, a, src = ss.last
    p = a.parse
    amount = f"{a.total:,}"
    badge = {"rules": '<span class="badge">Rules · 0 tokens</span>',
             "cache": '<span class="badge">Cached LLM answer · 0 tokens</span>'}.get(
        p.method, f'<span class="badge llm">LLM · {escape(llm_client.model_name())}</span>')
    est = "~" if p.estimated else ""
    st.markdown(f"""
<div class="card">
  <div class="eyebrow">Total profit</div>
  <div class="amount"><small>Rs.</small>{amount}</div>
  <div class="range">{escape(a.range_label)} · {a.days} day{'s' if a.days != 1 else ''}{badge}</div>
  <div class="stats">
    <div><span>Parsed by</span><b>{ {'rules': 'Rules', 'cache': 'Cache'}.get(p.method, 'LLM') }</b></div>
    <div><span>Input tok</span><b>{est}{p.input_tokens}</b></div>
    <div><span>Output tok</span><b>{est}{p.output_tokens}</b></div>
    <div><span>Total tok</span><b>{est}{p.total_tokens}</b></div>
  </div>
</div>{session_line}
""", unsafe_allow_html=True)

    if rows := a.breakdown:
        unit = {"month": "Month", "week": "Week", "quarter": "Quarter"}[p.group]
        st.markdown(f'<div class="eyebrow" style="margin-top:1.6rem">{unit}-wise · {len(rows)} '
                    f'{unit.lower()}{"s" if len(rows) != 1 else ""}</div>', unsafe_allow_html=True)
        st.dataframe([{unit: name, "Days": e - s + 1, "Profit": total} for name, s, e, total in rows],
                     hide_index=True, width="stretch", height=min(36 * (len(rows) + 1) + 3, 520),
                     column_config={"Profit": st.column_config.ProgressColumn(
                         "Profit (Rs.)", format="localized", min_value=0, max_value=max(r[3] for r in rows))})

    with st.expander(f"Retrieved {a.days} file{'s' if a.days != 1 else ''} from "
                     f"{'Google Drive' if src == 'drive' else 'local folder'}"):
        st.dataframe([{"File": r.file_name, "Date": r.date, "Profit (Rs.)": r.profit,
                       "Source": r.source} for r in a.records],
                     hide_index=True, width="stretch",
                     column_config={"Source": st.column_config.LinkColumn(
                         "Source", display_text="Open ↗" if src == "drive" else None)})
        terms = " + ".join(str(r.profit) for r in a.records[:10]) + (" + …" if a.days > 10 else "")
        st.markdown(f'<div class="sum">Python: {terms} = {a.total:,}</div>', unsafe_allow_html=True)

if ss.history:
    with st.expander(f"History · {len(ss.history)}"):
        st.dataframe([{"Query": q, "Answer": ans, "Tokens": t} for q, ans, t in reversed(ss.history)],
                     hide_index=True, width="stretch")

st.markdown('<div class="foot">The LLM reads the question. Python does the maths.</div>',
            unsafe_allow_html=True)
