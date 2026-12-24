"""The dashboard assistant ("Ask Veillo"): answers the expert's questions about one run, in chat.

Same rule as the chart planner: "the LLM explains, Spark computes".

    1. context()  takes the results tables of the run (already computed by Spark job 2, read from
                  MongoDB) and keeps a small, rounded extract of each one (the free Groq tier allows
                  about 8 000 tokens per minute, so the prompt must stay small);
    2. answer()   sends the project, that extract, the last messages of the conversation and the
                  question to Groq (ask_groq of chart_planner: same models, same retries);
    3. the model must answer in JSON: {"answer": "...", "used": ["share_of_voice", ...]}, where
                  "used" names the tables it read, so the page can show where the answer comes from.

The model only sees the numbers we send: it cannot browse the web or query MongoDB.
"""
import json
import re

from pipeline.analysis.chart_planner import PlannerError, ask_groq

MAX_HISTORY = 6        # previous messages sent back to the model (3 questions + 3 answers)
MAX_QUESTION = 600     # characters

# table -> (what it is, for the model; how many rows we send)
TABLES = {
    "kpis": ("headline numbers of the run: articles read, sources, news, products, mentions", 1),
    "share_of_voice": ("per brand: mentions, share of the conversation (0..1), positive/neutral/negative counts, "
                       "net_sentiment (-1..+1)", 10),
    "trends": ("per brand: weekly mentions trend (slope, + = growing), last week count, zscore, spike = sudden peak", 10),
    "rising_keywords": ("words growing fastest: count in the last 30 days vs the 30 before", 10),
    "distinctive_keywords": ("words typical of one brand (TF-IDF)", 20),
    "aspect_matrix": ("per brand and subject (price, service, comfort...): articles and avg_sentiment (-1..+1)", 25),
    "topics": ("per brand and topic: articles and avg_sentiment", 25),
    "price_index": ("per brand: products, typical (median) price, index_vs_company: the company = 100, 272 means "
                    "2.7 times the company's price (more expensive), 80 means 20% cheaper", 10),
    "price_matches": ("similar products: company price vs competitor price, gap_pct", 6),
    "price_changes": ("products whose price changed since the previous collection", 6),
    "swot": ("strengths (S), weaknesses (W), opportunities (O), threats (T) found by rules", 12),
    "alerts": ("alerts raised by the expert's rules (critical, warning, info)", 10),
    "sources": ("websites and publishers that write the most, with their tone", 8),
    "social": ("social media posts per platform and brand, engagement, sentiment", 10),
}
DROP = {"url", "record_id", "evidence", "is_company", "currency_symbol"}

SYSTEM = """You are "Veillo", the assistant of a competitive-intelligence dashboard. The user is \
{company}'s expert; the competitors are {competitors}. Our Big Data pipeline (crawling, Spark NLP, \
Spark SQL) already computed the RESULTS below for the update of {date}.

Rules:
- Answer ONLY from the RESULTS. Never invent a number, a product or a fact. If the results do not \
contain the answer, say so plainly and say which page or source could help (e.g. add shop pages, \
wait for the next update).
- You only help with this market: the brands, their prices, what people and the press say, the \
dashboard and how to read it. For any other request (recipes, homework, code, general knowledge...), \
answer in one sentence that you only answer questions about this market, and suggest 2 questions you can answer.
- Plain language for a business manager: short sentences, no jargon (say "share of the conversation", \
"opinion", "articles and posts"). Opinion scores go from -1 to +1: say them as words or as a balance \
from -100 to +100 (0.14 -> +14), never as decimals.
- Round numbers the way people speak (36%, about 370 articles).
- Prices: compare them the right way round. A competitor at index 272 is 2.7 times more expensive than \
the company (the company is about 63% cheaper); never write "172% cheaper".
- Be concise: at most 8 sentences or 6 bullet points, unless the user asks for a longer text \
(an email, a report...). Bullet points start with "- ". You may put key words in **bold**.
- Answer in the language of the user's question (French if they write French).
- "used": the names of the RESULTS tables you relied on (e.g. ["share_of_voice", "swot"]).
Answer with JSON only: {{"answer": "...", "used": ["..."]}}"""

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}, "used": {"type": "array", "items": {"type": "string"}}},
    "required": ["answer", "used"],
    "additionalProperties": False,
}


def _round(v):
    if isinstance(v, float):
        return round(v, 3)
    if isinstance(v, dict):
        return {k: _round(x) for k, x in v.items() if k not in DROP}
    if isinstance(v, list):
        return [_round(x) for x in v]
    return v


def context(R):
    """A small, rounded extract of every results table the assistant may use."""
    out = {}
    for name, (desc, limit) in TABLES.items():
        rows = R.get(name) or []
        if name == "aspect_matrix":          # the most discussed subjects first
            rows = sorted(rows, key=lambda r: -(r.get("docs") or 0))
        if rows:
            out[name] = {"about": desc, "rows": _round(rows[:limit])}
    return out


def messages(project, R, question, history=None, report=None):
    company = (project.get("company") or {}).get("name") or "the company"
    competitors = ", ".join(c["name"] for c in project.get("competitors", [])) or "none"
    kpis = (R.get("kpis") or [{}])[0]
    info = {"project": project.get("name"), "domain": project.get("domain"), "goal": project.get("goal"),
            "region": project.get("region"), "time_range": [kpis.get("date_min"), kpis.get("date_max")]}
    results = context(R)
    if report:   # the latest weekly report (Spark job 3), already summarised by the dashboard
        results["latest_report"] = {"about": "the latest weekly report: highlights and alerts", "rows": report}
    system = SYSTEM.format(company=company, competitors=competitors, date=str(kpis.get("date_max") or "")[:10])
    msgs = [{"role": "system", "content": system},
            {"role": "user", "content": "PROJECT\n" + json.dumps(info, ensure_ascii=False, default=str)
                + "\n\nRESULTS\n" + json.dumps(results, ensure_ascii=False, default=str)},
            {"role": "assistant", "content": '{"answer": "I have read the results. What do you want to know?", "used": []}'}]
    for m in (history or [])[-MAX_HISTORY:]:
        if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            msgs.append({"role": m["role"], "content": m["content"][:2000]})
    lang = _language(question)
    msgs.append({"role": "user", "content": question[:MAX_QUESTION] + f"\n\n(Answer in {lang}, in plain words.)"})
    return msgs


FRENCH = {"le", "la", "les", "de", "des", "est", "qui", "quoi", "que", "quel", "quelle", "pourquoi", "comment", "mon", "ma",
          "mes", "nos", "notre", "et", "du", "pour", "sur", "une", "un", "ce", "cette", "résume", "explique", "moins", "plus",
          "moi", "donne", "fais", "écris", "dis", "je", "tu", "nous", "vous", "il", "elle", "avec", "dans", "pas"}


def _language(text):
    """French or English, from the words of the question (the model sometimes answers in English)."""
    words = set(re.findall(r"[a-zàâçéèêëîïôûùüÿœ]+", text.lower()))
    return "French" if len(words & FRENCH) >= 2 or re.search(r"[éèêàâçùûîôœ]", text.lower()) else "English"


def answer(project, R, question, history=None, report=None):
    """Returns {"answer", "used", "model"} or {"error"} (Groq unreachable, no key...)."""
    question = (question or "").strip()
    if not question:
        return {"error": "Ask a question first."}
    if not R:
        return {"error": "This market has no results yet: launch an update first."}
    try:
        raw, model = ask_groq(messages(project, R, question, history, report), timeout=60, schema=SCHEMA,
                              schema_name="assistant_answer", required_key="used", reasoning="low",
                              max_tokens=1500)
    except PlannerError as e:
        msg = str(e)
        if "GROQ_API_KEY" in msg:
            return {"error": "The assistant needs a Groq key: put your free key (console.groq.com) "
                             "in GROQ_API_KEY in the .env file, then restart Veillo."}
        return {"error": "Groq could not answer right now (" + msg[:160] + "). Try again in a minute."}
    # some models escape the line breaks inside the JSON string: turn a literal "\n" back into a new line
    text = str(raw.get("answer") or "").replace("\\n", "\n").strip()
    if not text:
        return {"error": "The assistant gave an empty answer. Try asking differently."}
    used = [u for u in (str(x) for x in raw.get("used") or []) if u in TABLES or u == "latest_report"]
    return {"answer": text, "used": used, "model": model}
