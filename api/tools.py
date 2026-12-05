# api/tools.py — FINAL FIXED (with bust_faq_cache)
import re
import sqlite3
import os
import time
import threading

from database import connect

# ---------- TTL cache ----------
_FAQ_CACHE = {"data": None, "ts": 0.0}
_FAQ_TTL = 60
_cache_lock = threading.Lock()
_conn_lock = threading.Lock()
def _query(sql, parameters=(), one=False):
    conn = connect()
    try:
        cursor = conn.execute(sql, parameters)
        return cursor.fetchone() if one else cursor.fetchall()
    finally:
        conn.close()


def bust_faq_cache():
    """Call after admin writes so search sees fresh data."""
    with _cache_lock:
        _FAQ_CACHE["data"] = None
        _FAQ_CACHE["ts"] = 0.0


def _detect_language(text):
    value = (text or "").lower()
    if re.search(r"用英语|用英文|in english|answer in english", value):
        return "en"
    if re.search(r"用中文|用汉语|in chinese|in mandarin|中文回答", value):
        return "cn"
    # English programme names and acronyms commonly occur in Chinese questions.
    return "cn" if re.search(r"[\u4e00-\u9fff]",value) else "en"


def _get_all_faqs():
    with _cache_lock:
        if _FAQ_CACHE["data"] is not None and (time.time() - _FAQ_CACHE["ts"] < _FAQ_TTL):
            return _FAQ_CACHE["data"]
    try:
        with _conn_lock:
            rows = _query("SELECT * FROM faqs")
        data = [dict(r) for r in rows]
    except Exception as e:
        print("DB Error in _get_all_faqs:", e)
        return []
    with _cache_lock:
        _FAQ_CACHE["data"] = data
        _FAQ_CACHE["ts"] = time.time()
    return data


def _auto_keywords(question, question_cn, answer, answer_cn):
    text = " ".join(filter(None, [question or "", question_cn or "",
                                    answer or "", answer_cn or ""]))
    tokens = re.findall(r"[\w\u4e00-\u9fff]{2,}", text.lower())
    stops = {"the", "is", "a", "an", "of", "to", "and", "or", "in", "on", "for",
             "what", "how", "when", "where", "who", "why", "which", "does", "do",
             "are", "was", "were", "be", "with", "from", "this", "that", "it",
             "as", "at", "by", "can", "will", "there", "their", "have", "has"}
    uniq, seen = [], set()
    for t in tokens:
        if t in stops or t in seen:
            continue
        seen.add(t)
        uniq.append(t)
        if len(uniq) >= 15:
            break
    return ",".join(uniq)


def _tokenize_query(q):
    """English words ≥2 letters; Chinese: 2-char n-grams + full runs."""
    words = set(re.findall(r"[A-Za-z]{2,}", q))
    cjk_runs = re.findall(r"[\u4e00-\u9fff]+", q)
    for run in cjk_runs:
        if len(run) >= 2:
            for i in range(len(run) - 1):
                words.add(run[i:i+2])
        elif len(run) == 1:
            words.add(run)
    return words


def search_faq(query, lang=None):
    if not lang:
        lang = _detect_language(query)

    q = (query or "").lower().strip()
    if not q:
        return {"results": [], "lang": lang, "found": False}

    scored = []
    for faq in _get_all_faqs():
        aliases = [alias.strip().lower() for alias in (faq["keywords"] or "").split(",") if alias.strip()]
        score = 0
        for alias in aliases:
            if re.search(r"[a-z]", alias):
                matched = re.search(r"(?<![a-z])" + re.escape(alias) + r"(?![a-z])", q)
            else:
                matched = alias in q
            if matched:
                score += len(alias) + 10
        if q in {(faq["question"] or "").lower(), (faq["question_cn"] or "").lower()}:
            score += 100
        if score:
            scored.append((score, faq))

    scored.sort(key=lambda x: x[0], reverse=True)

    results, seen = [], set()
    for s, faq in scored[:5]:
        if faq["id"] in seen:
            continue
        seen.add(faq["id"])
        results.append({
            "id": faq["id"],
            "category": faq["category"] if lang == "en" else (faq.get("category_cn") or faq["category"]),
            "question": faq["question"] if lang == "en" else (faq.get("question_cn") or faq["question"]),
            "answer": faq["answer"] if lang == "en" else (faq.get("answer_cn") or faq["answer"]),
            "score": s,
        })

    return {"results": results, "lang": lang, "found": len(results) > 0}


def get_faq_by_id(faq_id, lang="en"):
    try:
        faq_id = int(faq_id)
    except (TypeError, ValueError):
        return {"error": "Invalid FAQ id"}
    try:
        with _conn_lock:
            r = _query("SELECT * FROM faqs WHERE id=?", (faq_id,), one=True)
    except Exception as e:
        return {"error": f"DB error: {e}"}
    if not r:
        return {"error": "FAQ not found"}
    f = dict(r)
    return {
        "id": f["id"],
        "category": f["category"] if lang == "en" else (f.get("category_cn") or f["category"]),
        "question": f["question"] if lang == "en" else (f.get("question_cn") or f["question"]),
        "answer": f["answer"] if lang == "en" else (f.get("answer_cn") or f["answer"]),
    }


def get_all_categories():
    try:
        with _conn_lock:
            rows = _query("""
                SELECT category, category_cn, COUNT(*) as cnt
                FROM faqs
                GROUP BY category, category_cn
            """)
    except Exception as e:
        return {"categories": [], "error": str(e)}
    return {"categories": [{"en": r[0], "cn": r[1] or r[0], "count": r[2]} for r in rows]}