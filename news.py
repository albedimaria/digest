"""
Raccolta notizie candidate da feed RSS gratuiti (Google News RSS + feed liberi).

Sostituisce il grounding Google Search di Gemini, che da nov 2026 non è più
nel free tier. Gemini riceve solo questa lista e sceglie: gli URL vengono
dai feed, mai dal modello.

Fonti per profilo (campo opzionale "sources" in profiles.json):
  {"topic": "Colombia", "q": "Colombia cultura", "lang": "es-CO"}   → Google News search
  {"topic": "AI", "feed": "https://hnrss.org/frontpage?points=150"} → feed RSS qualsiasi
Senza "sources", una query Google News in inglese per ogni riga "- Tema: ..." degli interessi.
"""

import re
import html
import urllib.parse
from datetime import datetime, timedelta, timezone

import feedparser

PER_SOURCE = 6        # candidati max per fonte
MAX_TOTAL  = 60       # candidati max passati al modello
UA         = "Mozilla/5.0 (digest RSS reader)"

# lang → parametri Google News (hl, gl, ceid)
GN_LOCALES = {
    "en":    ("en-US", "US", "US:en"),
    "it":    ("it", "IT", "IT:it"),
    "es":    ("es", "ES", "ES:es"),
    "es-CO": ("es-419", "CO", "CO:es-419"),
    "es-MX": ("es-419", "MX", "MX:es-419"),
}


def google_news_url(query: str, lang: str, days: int) -> str:
    hl, gl, ceid = GN_LOCALES.get(lang, GN_LOCALES["en"])
    q = f"{query} when:{days}d"
    return ("https://news.google.com/rss/search?"
            + urllib.parse.urlencode({"q": q, "hl": hl, "gl": gl, "ceid": ceid}))


def sources_for(profile: dict) -> list[dict]:
    if profile.get("sources"):
        return profile["sources"]
    out = []
    for line in (profile.get("interests") or "").splitlines():
        line = line.strip().lstrip("-").strip()
        if not line:
            continue
        topic = line.split(":")[0].strip()
        out.append({"topic": topic, "q": topic, "lang": "en"})
    return out


def _clean(text: str, limit: int = 280) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _published(entry) -> datetime | None:
    t = entry.get("published_parsed") or entry.get("updated_parsed")
    return datetime(*t[:6], tzinfo=timezone.utc) if t else None


def collect(profile: dict, days: int = 2) -> list[dict]:
    """Lista di candidati {id, topic, title, source, url, summary, date}."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    seen, out = set(), []
    for src in sources_for(profile):
        url = src.get("feed") or google_news_url(src["q"], src.get("lang", "en"), days)
        try:
            feed = feedparser.parse(url, agent=UA)
        except Exception as e:
            print(f"  ⚠ feed fallito ({src.get('topic')}): {e}")
            continue
        n = 0
        for e in feed.entries:
            if n >= PER_SOURCE:
                break
            pub = _published(e)
            if pub and pub < cutoff:
                continue
            title  = _clean(e.get("title", ""), 200)
            source = _clean((e.get("source") or {}).get("title", "")
                            or feed.feed.get("title", ""), 60)
            # Google News mette " - Testata" in coda al titolo
            if source and title.endswith(" - " + source):
                title = title[: -len(" - " + source)]
            key = title.lower()
            link = e.get("link", "")
            if not title or not link or key in seen:
                continue
            seen.add(key)
            summary = _clean(e.get("summary", ""))
            if summary.lower().startswith(title.lower()[:40]) or "Comments URL" in summary:
                summary = ""   # Google News ripete il titolo, HN solo link e punti
            out.append({
                "topic": src.get("topic", ""), "title": title, "source": source,
                "url": link, "summary": summary,
                "date": pub.strftime("%Y-%m-%d") if pub else "",
            })
            n += 1
        print(f"  · {src.get('topic')}: {n} candidati")
    out = out[:MAX_TOTAL]
    for i, c in enumerate(out, 1):
        c["id"] = i
    return out


def format_candidates(cands: list[dict]) -> str:
    lines = []
    for c in cands:
        line = f"[{c['id']}] ({c['topic']}) {c['title']} — {c['source']} {c['date']}"
        if c["summary"]:
            line += f"\n     {c['summary']}"
        lines.append(line)
    return "\n".join(lines)


def _match(it: dict, cands: list[dict]) -> dict | None:
    """Candidato per id; se manca o non vale, il candidato col titolo più simile (≥ 0.5)."""
    import difflib
    by_id = {c["id"]: c for c in cands}
    try:
        return by_id[int(str(it.get("id")).strip("[] "))]
    except (TypeError, ValueError, KeyError):
        pass
    title = (it.get("title") or "").lower()
    best, score = None, 0.0
    for c in cands:
        r = difflib.SequenceMatcher(None, title, c["title"].lower()).ratio()
        if r > score:
            best, score = c, r
    return best if score >= 0.5 else None


def attach_links(items: list, cands: list[dict]) -> list:
    """Mette url/source del candidato scelto; scarta le voci che non corrispondono a nessun candidato."""
    out = []
    for it in items:
        c = _match(it, cands)
        if not c:
            print(f"  ⚠ scartata (nessun candidato): {it.get('title', '')[:80]}")
            continue
        it["url"] = c["url"]
        it["source"] = c["source"] or it.get("source", "")
        it.setdefault("topic", c["topic"])
        out.append(it)
    return out
