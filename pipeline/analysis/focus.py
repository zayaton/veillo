"""What matters to the expert, written FOR THEIR INDUSTRY (teacher's request, 2026-12-16).

The project form used to offer the same 6 priorities and 7 topics to everyone. A telecom expert
does not care about the same things as a running-shoes brand manager, so Groq now reads the
industry + goal (+ context, company, competitors) and proposes:

    priorities   "What matters most to you?"   e.g. "Network quality & 5G coverage"
                 each one is also linked to the 6 BASE objectives (reputation, pricing, launches,
                 market, risks, corporate): the expert never sees that link, but the indicator
                 suggestions and the alerts keep working with it.
    topics       "Topics you care about"       e.g. "5G" with its words in English AND French
                 (5g, réseau, couverture, antenne, débit...). Spark job 2 tags every article
                 with these topics using the words: plain keyword matching, like the base topics,
                 only the word lists are now made for each project.

If Groq is down (no key, quota...), the old fixed lists are offered, so the form always works.
"""
import json
import re

from storage.schemas import OBJECTIVES, TOPICS

BASE_TOPIC_WORDS = None   # filled lazily from the processing lexicon (avoids importing spaCy here)
MAX_PRIORITIES = 8
MAX_TOPICS = 10

SYSTEM = """You help a competitive-intelligence expert set up the monitoring of their market.
From their industry, goal and context, propose:
1. "priorities": {np} things that matter most to someone with THIS goal in THIS industry. Short labels
   (2 to 6 words), concrete and specific to the industry (not generic like "Brand reputation").
   For each, "base": one or two of these ids it relates to: {bases}.
2. "topics": {nt} subjects that articles and posts about this market talk about. Short labels (1 to 3 words).
   For each, "words": 6 to 12 lowercase words or short phrases that reveal the topic in a text, in
   English AND French (word stems are fine, e.g. "tarif" also matches "tarifs"). Prefer single words and
   two-word phrases that journalists really write; avoid words too common to mean anything alone
   (site, service, offer, new, client). No company names. Use the regulators and terms of the region.
   "base": the closest id among: {topic_bases}.
Write the labels in {lang}. Answer with JSON only:
{{"priorities": [{{"label": "...", "base": ["..."]}}], "topics": [{{"label": "...", "words": ["..."], "base": "..."}}]}}"""

SCHEMA = {
    "type": "object",
    "properties": {
        "priorities": {"type": "array", "items": {"type": "object", "properties": {
            "label": {"type": "string"}, "base": {"type": "array", "items": {"type": "string"}}},
            "required": ["label", "base"]}},
        "topics": {"type": "array", "items": {"type": "object", "properties": {
            "label": {"type": "string"}, "words": {"type": "array", "items": {"type": "string"}},
            "base": {"type": "string"}}, "required": ["label", "words", "base"]}},
    },
    "required": ["priorities", "topics"],
}


def _base_words():
    global BASE_TOPIC_WORDS
    if BASE_TOPIC_WORDS is None:
        from pipeline.processing.nlp.entities import TOPIC_LEXICON
        BASE_TOPIC_WORDS = TOPIC_LEXICON
    return BASE_TOPIC_WORDS


def defaults():
    """The fixed lists (used when Groq can't answer, and for projects made before this change)."""
    return {"source": "default", "error": None,
            "priorities": [{"label": label, "base": [k]} for k, label in OBJECTIVES.items()],
            "topics": [{"label": label, "words": _base_words().get(k, [])[:12], "base": k}
                       for k, label in TOPICS.items()]}


def _clean_label(s, n=60):
    s = re.sub(r"\s+", " ", str(s or "")).strip(" .-–:")
    return s[:1].upper() + s[1:n] if s else ""


def _clean_words(words, label):
    out, seen = [], set()
    for w in list(words or []) + [label]:
        w = re.sub(r"\s+", " ", str(w or "")).strip().lower()
        if 2 <= len(w) <= 40 and w not in seen:
            seen.add(w)
            out.append(w)
    return out[:16]


def clean(raw):
    """Keeps a Groq answer (or a form submission) safe: labels, word lists, known base ids."""
    pri, seen = [], set()
    for p in (raw or {}).get("priorities") or []:
        if not isinstance(p, dict):
            continue
        label = _clean_label(p.get("label"))
        base = [b for b in (p.get("base") or []) if b in OBJECTIVES][:2] if isinstance(p.get("base"), list) else []
        if label and label.lower() not in seen:
            seen.add(label.lower())
            pri.append({"label": label, "base": base or ["market"], "on": bool(p.get("on", True)),
                        "mine": bool(p.get("mine"))})
    top, seen = [], set()
    for t in (raw or {}).get("topics") or []:
        if not isinstance(t, dict):
            continue
        label = _clean_label(t.get("label"), 40)
        if label and label.lower() not in seen:
            seen.add(label.lower())
            top.append({"label": label, "words": _clean_words(t.get("words"), label),
                        "base": t.get("base") if t.get("base") in TOPICS else "market",
                        "on": bool(t.get("on", True)), "mine": bool(t.get("mine"))})
    return {"priorities": pri[:12], "topics": top[:14]}


def _language(info):
    from pipeline.analysis.chart_planner import _goal_language
    return _goal_language({"goal": info.get("goal"), "domain": info.get("domain")})


def suggest(info):
    """info = {domain, goal, context, company, competitors, keywords, region}. Never raises."""
    if not (info.get("domain") or info.get("goal")):
        return defaults()
    from pipeline.analysis import chart_planner
    messages = [
        {"role": "system", "content": SYSTEM.format(np=6, nt=8, bases=", ".join(OBJECTIVES),
                                                    topic_bases=", ".join(TOPICS), lang=_language(info))},
        {"role": "user", "content": "PROJECT\n" + json.dumps(info, ensure_ascii=False)},
    ]
    try:
        raw, model = chart_planner.ask_groq(messages, timeout=40, schema=SCHEMA, schema_name="focus",
                                            required_key="priorities", reasoning="low", max_tokens=3000)
    except chart_planner.PlannerError as e:
        out = defaults()
        out["error"] = str(e)[:300]
        return out
    out = clean(raw)
    if len(out["priorities"]) < 3 or len(out["topics"]) < 3:
        d = defaults()
        d["error"] = "Groq's answer was too short"
        return d
    out["priorities"] = out["priorities"][:MAX_PRIORITIES]
    out["topics"] = out["topics"][:MAX_TOPICS]
    out.update(source="groq", model=model, error=None)
    return out


# ------------------------------------------------------------------ used by the project and Spark
def chosen_topics(project):
    """[{label, words, base}] the expert kept. Older projects: None (Spark keeps the base topics)."""
    defs = project.get("topic_defs")
    if not defs:
        return None
    return [d for d in defs if d.get("label") and d.get("words")]


def topic_labels(project):
    """{tag: label} for the dashboard: the project's own topics, or the base ones."""
    defs = chosen_topics(project)
    if defs:
        return {d["label"]: d["label"] for d in defs}
    return dict(TOPICS)


def regex_of(words):
    """One Java/Python-compatible regex for a topic: a word must START at a word boundary, so the
    stem 'tarif' matches 'tarifs' and 'tarifaire' but not 'starif'. Accents are folded on both sides."""
    from pipeline.processing.nlp.preprocess import fold
    alts = sorted({re.escape(fold(w)) for w in words if w}, key=len, reverse=True)
    return r"(^|[^\p{L}\p{N}])(" + "|".join(alts) + ")" if alts else None
