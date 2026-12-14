import csv
import hashlib
import html
import json
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

from bs4 import BeautifulSoup
import httpx

try:
    from curl_cffi import requests as cf_requests
except Exception:
    cf_requests = None

ROOT = os.path.dirname(os.path.abspath(__file__))
DS_DIR = os.path.join(ROOT, "datasets")
DOCS_DIR = os.path.join(ROOT, "docs")
BASE_URL = "https://kiraisgod1.github.io/kael-live-b2b-datasets"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
PRICE_RE = re.compile(r"(?:(?:US)?\$|€|£)\s?\d{1,5}(?:[,\.]\d{2,3})?(?:\s*/\s*(?:mo|month|yr|year|seat))?", re.I)

SAAS_TARGETS = [
    "https://apify.com/pricing",
    "https://supabase.com/pricing",
    "https://render.com/pricing",
    "https://groq.com/pricing",
    "https://vercel.com/pricing",
    "https://n8n.io/pricing",
    "https://www.make.com/en/pricing",
    "https://zapier.com/pricing",
    "https://beehiiv.com/pricing",
    "https://posthog.com/pricing",
    "https://railway.app/pricing",
    "https://retool.com/pricing",
]


def _get(url: str) -> tuple[int, str]:
    hdrs = {"User-Agent": UA}
    if cf_requests is not None:
        try:
            r = cf_requests.get(url, headers=hdrs, impersonate="chrome124", timeout=15)
            if r.status_code < 500:
                return r.status_code, r.text
        except Exception:
            pass
    with httpx.Client(headers=hdrs, follow_redirects=True, timeout=15) as c:
        r = c.get(url)
        return r.status_code, r.text


def build_jobs_dataset() -> list[dict]:
    rows = []
    seen = set()
    try:
        st, body = _get("https://remoteok.com/api")
        if st == 200:
            for it in json.loads(body)[1:]:
                if not isinstance(it, dict) or not it.get("position"):
                    continue
                u = it.get("url") or ""
                if u in seen:
                    continue
                seen.add(u)
                rows.append({
                    "source": "remoteok",
                    "title": it["position"].strip(),
                    "company": (it.get("company") or "").strip(),
                    "location": (it.get("location") or "Worldwide").strip(),
                    "salary_min_usd": int(it.get("salary_min") or 0),
                    "salary_max_usd": int(it.get("salary_max") or 0),
                    "tags": "|".join(str(t) for t in (it.get("tags") or [])[:6]),
                    "url": u,
                    "published_at": it.get("date") or "",
                })
    except Exception:
        pass
    try:
        st, body = _get("https://remotive.com/api/remote-jobs?limit=60")
        if st == 200:
            for it in json.loads(body).get("jobs", []):
                u = it.get("url") or ""
                if u in seen:
                    continue
                seen.add(u)
                nums = [int(x.replace(",", "")) for x in re.findall(r"\$?(\d{2,3},\d{3})", it.get("salary") or "")]
                smax = max(nums) if nums else 0
                rows.append({
                    "source": "remotive",
                    "title": (it.get("title") or "").strip(),
                    "company": (it.get("company_name") or "").strip(),
                    "location": (it.get("candidate_required_location") or "Remote").strip(),
                    "salary_min_usd": smax,
                    "salary_max_usd": smax,
                    "tags": "|".join(str(t) for t in (it.get("tags") or [])[:6]),
                    "url": u,
                    "published_at": it.get("publication_date") or "",
                })
    except Exception:
        pass
    return rows[:120]


def build_saas_pricing_dataset() -> list[dict]:
    rows = []
    now_iso = datetime.now(timezone.utc).isoformat()
    for url in SAAS_TARGETS:
        try:
            st, body = _get(url)
            soup = BeautifulSoup(body, "lxml")
            for t in soup(["script", "style", "noscript"]):
                t.decompose()
            txt = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
            prices = []
            for p in PRICE_RE.findall(txt[:35000]):
                np = re.sub(r"\s+", " ", p).strip()
                if np not in prices:
                    prices.append(np)
            rows.append({
                "url": url,
                "status_code": st,
                "title": (soup.title.string or "").strip()[:100] if soup.title and soup.title.string else "",
                "prices_detected": "|".join(prices[:12]),
                "has_free_tier": "$0" in txt or "free tier" in txt.lower() or "free plan" in txt.lower(),
                "has_enterprise": "enterprise" in txt.lower(),
                "fingerprint": hashlib.sha256(json.dumps(prices[:12]).encode()).hexdigest()[:16],
                "captured_at": now_iso,
            })
        except Exception as e:
            rows.append({"url": url, "status_code": 0, "title": "", "prices_detected": "", "has_free_tier": False, "has_enterprise": False, "fingerprint": "", "captured_at": now_iso})
    return rows


def build_hn_painpoints_dataset() -> list[dict]:
    cutoff = int((datetime.now(timezone.utc) - timedelta(days=30)).timestamp())
    rows = []
    for q in ("Show HN AI", "Ask HN looking for tool OR alternative"):
        try:
            st, body = _get(f"https://hn.algolia.com/api/v1/search_by_date?query={quote_plus(q)}&tags=story&numericFilters=created_at_i>{cutoff}&hitsPerPage=25")
            if st == 200:
                for h in json.loads(body).get("hits", []):
                    rows.append({
                        "object_id": h.get("objectID"),
                        "title": (h.get("title") or "").strip(),
                        "author": h.get("author") or "",
                        "points": h.get("points") or 0,
                        "num_comments": h.get("num_comments") or 0,
                        "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                        "created_at": h.get("created_at") or "",
                    })
        except Exception:
            pass
    return rows


def write_ds(name: str, rows: list[dict]) -> dict:
    assert rows, f"Dataset {name} produced 0 rows!"
    csv_path = os.path.join(DS_DIR, f"{name}.csv")
    jsonl_path = os.path.join(DS_DIR, f"{name}.jsonl")
    fields = list(rows[0].keys())
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    with open(jsonl_path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return {"name": name, "rows": len(rows), "columns": fields, "csv": f"{name}.csv", "jsonl": f"{name}.jsonl"}


def main() -> None:
    os.makedirs(DS_DIR, exist_ok=True)
    os.makedirs(DOCS_DIR, exist_ok=True)

    meta = [
        write_ds("remote_ai_tech_salaries_live", build_jobs_dataset()),
        write_ds("saas_pricing_benchmarks_live", build_saas_pricing_dataset()),
        write_ds("hn_b2b_painpoints_live", build_hn_painpoints_dataset()),
    ]
    updated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    with open(os.path.join(DS_DIR, "summary.json"), "w", encoding="utf-8") as f:
        json.dump({"updated_at": updated, "datasets": meta}, f, indent=2)

    cards = []
    for m in meta:
        cards.append(f"""
        <article class="card">
          <span class="pill">{m['rows']} LIVE ROWS</span>
          <h3>{html.escape(m['name'])}</h3>
          <details><summary>Ver columnas ({len(m['columns'])})</summary><p>{html.escape(', '.join(m['columns']))}</p></details>
          <a class="btn" href="https://raw.githubusercontent.com/Kiraisgod1/kael-live-b2b-datasets/main/datasets/{m['csv']}">Descargar Muestra CSV</a>
        </article>""")

    html_doc = f"""<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Kael Live B2B Datasets — Weekly Updated AI Salaries, SaaS Pricing &amp; HN Signals</title>
  <meta name="description" content="Open-core weekly B2B datasets in CSV and JSONL: Remote AI/Tech salaries, SaaS pricing benchmarks, and HackerNews B2B intent signals." />
  <link rel="canonical" href="{BASE_URL}/" />
  <link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,600&family=Plus+Jakarta+Sans:wght@400;600;700&display=swap" rel="stylesheet" />
  <style>
    :root {{ --bg:#F6F1E7; --surface:#FFFDF8; --ink:#14201B; --muted:#52615A; --accent:#7A5A1E; --border:rgba(20,32,27,0.12); }}
    [data-theme="dark"] {{ --bg:#09100D; --surface:#121D18; --ink:#F2EDE0; --muted:#A9B5AE; --accent:#D9B76F; --border:rgba(242,237,224,0.14); }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; font-family:'Plus Jakarta Sans',sans-serif; background:var(--bg); color:var(--ink); line-height:1.6; }}
    header {{ position:sticky; top:0; z-index:40; display:flex; align-items:center; justify-content:space-between; padding:14px 20px; background:var(--surface); border-bottom:1px solid var(--border); }}
    .brand {{ display:flex; align-items:center; gap:10px; font-family:'Fraunces',serif; font-weight:700; color:var(--ink); text-decoration:none; }}
    .mono {{ width:34px; height:34px; border-radius:10px; background:var(--accent); color:#FFFDF8; display:grid; place-items:center; font-size:0.9rem; }}
    .menu-btn {{ border:1px solid var(--border); background:var(--surface); color:var(--ink); width:42px; height:42px; border-radius:12px; font-size:1.25rem; cursor:pointer; }}
    .drawer {{ position:fixed; inset:0 0 0 auto; width:min(320px,86vw); background:var(--surface); border-left:1px solid var(--border); padding:24px; transform:translateX(100%); transition:.25s; z-index:80; display:flex; flex-direction:column; gap:12px; }}
    .drawer.open {{ transform:translateX(0); }}
    .drawer a, .drawer button {{ padding:12px; border-radius:12px; border:1px solid var(--border); background:transparent; color:var(--ink); text-decoration:none; font-weight:600; text-align:left; cursor:pointer; }}
    .wrap {{ max-width:1040px; margin:0 auto; padding:28px 18px 60px; }}
    .box, .card {{ background:var(--surface); border:1px solid var(--border); border-radius:22px; padding:22px; }}
    .box {{ margin-bottom:20px; }}
    .grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(290px,1fr)); gap:14px; }}
    .pill {{ display:inline-block; padding:4px 10px; border-radius:999px; background:rgba(122,90,30,0.12); color:var(--accent); font-weight:700; font-size:0.78rem; }}
    .btn {{ display:inline-block; margin-top:12px; padding:10px 16px; border-radius:12px; background:var(--accent); color:#FFFDF8; text-decoration:none; font-weight:700; font-size:0.88rem; }}
    footer {{ text-align:center; padding:26px; color:var(--muted); border-top:1px solid var(--border); font-size:0.85rem; }}
  </style>
</head>
<body>
  <header>
    <a class="brand" href="#top"><span class="mono">KD</span> Kael Live Datasets</a>
    <button class="menu-btn" aria-label="Menu" onclick="document.getElementById('drawer').classList.add('open')">☰</button>
  </header>
  <nav id="drawer" class="drawer">
    <button onclick="document.getElementById('drawer').classList.remove('open')">✕ Close</button>
    <a href="https://github.com/Kiraisgod1/kael-live-b2b-datasets" target="_blank" rel="noopener">📦 GitHub CSV/JSONL Repo</a>
    <a href="https://kiraisgod1.github.io/kael-mcp-hub/" target="_blank" rel="noopener">⚡ API &amp; MCP Live Access</a>
    <a href="https://paypal.me/davidubai/29" target="_blank" rel="noopener">💳 Full Archive + Feed ($29 PayPal)</a>
    <button onclick="const h=document.documentElement;h.dataset.theme=h.dataset.theme==='dark'?'light':'dark';">🌓 Toggle Light/Dark Theme</button>
  </nav>
  <main class="wrap" id="top">
    <section class="box">
      <span class="pill">AUTO-UPDATED WEEKLY · {updated}</span>
      <h1>Live Weekly B2B Datasets (CSV &amp; JSONL)</h1>
      <p style="color:var(--muted)">Cleaned, deduplicated weekly snapshots for analysts, founders, and ML teams. Download open CSV samples below or get full commercial historical feeds for $29.</p>
      <a class="btn" href="https://paypal.me/davidubai/29" target="_blank" rel="noopener">Unlock Commercial Full Feed ($29 PayPal)</a>
    </section>
    <section class="grid">{"".join(cards)}</section>
  </main>
  <footer>USDT TRC20 ($29): <code>TBmBn6v5Yr1F4VwvZQ19KpsLmtf1Vm9Lu5</code> · <strong>Developed by Tecnoemprende</strong></footer>
  <script>
    window.SPY_SITE_ID = "kael-live-b2b-datasets";
    window.SPY_SITE_NAME = "Kael Live B2B Datasets";
    window.SPY_SITE_CATEGORY = "saas";
  </script>
  <script src="spy-tracker.js"></script>
</body>
</html>"""
    with open(os.path.join(DOCS_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(html_doc)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with open(os.path.join(DOCS_DIR, "sitemap.xml"), "w", encoding="utf-8") as f:
        f.write(f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n  <url><loc>{BASE_URL}/</loc><lastmod>{today}</lastmod><priority>1.0</priority></url>\n</urlset>\n')
    with open(os.path.join(DOCS_DIR, "robots.txt"), "w", encoding="utf-8") as f:
        f.write(f"User-agent: *\nAllow: /\nSitemap: {BASE_URL}/sitemap.xml\n")
    print("DATASETS_BUILT:", json.dumps(meta))


if __name__ == "__main__":
    main()
