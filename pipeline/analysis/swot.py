"""SWOT built from explicit rules on the results tables.

Why rules and not a black box: every point is reproducible, explainable in one sentence and linked
to the articles that justify it (evidence). Thresholds are deliberately simple.

    S  Strength     : something where the company is measurably better than its competitors
    W  Weakness     : something where it is measurably worse
    O  Opportunity  : a weakness of the competitors / a rising subject the company does not occupy
    T  Threat       : a competitor that gains visibility, is better perceived or is cheaper
"""
MIN_DOCS = 2          # an aspect needs at least 2 documents per entity to be compared
GAP = 0.15            # sentiment difference (on a -1..1 scale) considered meaningful


def _ev(evidence_rows, entity, aspect=None, label=None, n=3):
    out = []
    for r in evidence_rows:
        if r.get("entity") != entity:
            continue
        if aspect is not None and r.get("aspect") != aspect:
            continue
        if label and r.get("sentiment_label") != label:
            continue
        out.append({"title": r.get("title") or r.get("url"), "url": r.get("url"),
                    "record_id": r.get("record_id")})
        if len(out) >= n:
            break
    return out


def _item(q, title, detail, metric, evidence):
    return {"quadrant": q, "title": title, "detail": detail, "metric": metric, "evidence": evidence}


def build(project, R):
    company = (project.get("company") or {}).get("name")
    competitors = [c["name"] for c in project.get("competitors", [])]
    sov = {r["entity"]: r for r in R.get("share_of_voice", [])}
    aspects = {}
    for r in R.get("aspect_matrix", []):
        aspects.setdefault(r["aspect"], {})[r["entity"]] = r
    asp_ev = R.get("aspect_evidence", [])
    ev = R.get("evidence", [])
    out = []

    # ---------------- aspects: company vs competitors average
    for aspect, by_ent in aspects.items():
        mine = by_ent.get(company)
        others = [by_ent[c] for c in competitors if c in by_ent and by_ent[c]["docs"] >= MIN_DOCS]
        if mine and mine["docs"] >= MIN_DOCS and others:
            avg_o = sum(o["avg_sentiment"] for o in others) / len(others)
            diff = mine["avg_sentiment"] - avg_o
            if diff >= GAP and mine["avg_sentiment"] > 0:
                out.append(_item("S", f"Better perceived on “{aspect}”",
                                 f"People speak more positively about {company}'s {aspect} than about "
                                 f"its competitors'.", f"{100 * mine['avg_sentiment']:+.0f} vs {100 * avg_o:+.0f}",
                                 _ev(asp_ev, company, aspect)))
            elif diff <= -GAP:
                out.append(_item("W", f"Weaker perception on “{aspect}”",
                                 f"People speak less positively about {company}'s {aspect} than about the competitors'.",
                                 f"{100 * mine['avg_sentiment']:+.0f} vs {100 * avg_o:+.0f}",
                                 _ev(asp_ev, company, aspect)))
        # opportunity: every competitor criticised on an aspect where the company is not
        if len(others) >= 1 and all(o["avg_sentiment"] < -0.1 for o in others) and \
                (not mine or mine["avg_sentiment"] >= 0):
            worst = min(others, key=lambda o: o["avg_sentiment"])
            out.append(_item("O", f"Competitors criticised on “{aspect}”",
                             f"{', '.join(o['entity'] for o in others)} {'gets' if len(others) == 1 else 'get'} negative comments about "
                             f"{aspect}: an argument to put forward.",
                             f"{100 * worst['avg_sentiment']:+.0f}", _ev(asp_ev, worst["entity"], aspect)))

    # ---------------- visibility (share of voice)
    me = sov.get(company)
    rivals = [sov[c] for c in competitors if c in sov]
    if me and rivals:
        leader = max(rivals, key=lambda r: r["share"])
        if me["share"] >= leader["share"]:
            out.append(_item("S", "The most talked-about brand",
                             f"{company} is cited more than any of its competitors.",
                             f"{100 * me['share']:.0f}% of the conversation", _ev(ev, company, label="positive")))
        elif me["share"] < 0.5 * leader["share"]:
            out.append(_item("W", "Low visibility",
                             f"{leader['entity']} is cited more than twice as often as {company}.",
                             f"{100 * me['share']:.0f}% vs {100 * leader['share']:.0f}%",
                             _ev(ev, leader["entity"])))
        avg_net = sum(r["net_sentiment"] for r in rivals) / len(rivals)
        if me["mentions"] >= 3:
            if me["net_sentiment"] - avg_net >= 0.1:
                out.append(_item("S", "Better overall image",
                                 f"People say more good things about {company} than about its competitors.",
                                 f"{100 * me['net_sentiment']:+.0f} vs {100 * avg_net:+.0f}",
                                 _ev(ev, company, label="positive")))
            elif avg_net - me["net_sentiment"] >= 0.1:
                out.append(_item("W", "Worse overall image",
                                 f"People say fewer good things about {company} than about its competitors.",
                                 f"{100 * me['net_sentiment']:+.0f} vs {100 * avg_net:+.0f}",
                                 _ev(ev, company, label="negative")))
        for r in rivals:
            if r["mentions"] >= 3 and r["net_sentiment"] - me["net_sentiment"] >= 0.15:
                out.append(_item("T", f"{r['entity']} is better perceived",
                                 f"What is said about {r['entity']} is clearly more positive than about {company}.",
                                 f"{100 * r['net_sentiment']:+.0f} vs {100 * me['net_sentiment']:+.0f}",
                                 _ev(ev, r["entity"], label="positive")))

    # ---------------- momentum (trends)
    for t in R.get("trends", []):
        if t["entity"] in competitors and (t.get("spike") or ((t.get("slope") or 0) > 0.5 and t["weeks"] >= 4)):
            out.append(_item("T", f"{t['entity']} is gaining attention",
                             f"{t['entity']} is talked about more and more each week"
                             + (", with a sudden peak last week." if t.get("spike") else "."),
                             f"{t.get('slope') or 0:+.1f} articles a week", _ev(ev, t["entity"])))
        if t["entity"] == company and (t.get("slope") or 0) > 0.5 and t["weeks"] >= 4:
            out.append(_item("S", "Growing media presence",
                             f"{company} is talked about more and more each week.",
                             f"{t['slope']:+.1f} articles a week", _ev(ev, company)))

    # ---------------- prices
    for p in R.get("price_index", []):
        idx = p.get("index_vs_company")
        if idx is None or p["entity"] == company:
            continue
        if idx <= 90:
            out.append(_item("T", f"{p['entity']} is cheaper",
                             f"{p['entity']}'s products typically cost {100 - idx:.0f}% less than yours.",
                             f"{idx:.0f} vs your 100", []))
        elif idx >= 110:
            out.append(_item("O", f"Price advantage over {p['entity']}",
                             f"{p['entity']}'s products typically cost {idx - 100:.0f}% more than yours.",
                             f"{idx:.0f} vs your 100", []))

    # ---------------- rising subjects not occupied by the company
    company_kw = {r["keyword"] for r in R.get("distinctive_keywords", []) if r["entity"] == company}
    for r in R.get("rising_keywords", [])[:8]:
        if r["growth"] >= 1 and r["keyword"] not in company_kw:
            out.append(_item("O", f"Rising subject: “{r['keyword']}”",
                             "This word is used much more in the last 30 days and nobody links it "
                             f"to {company} yet.", f"{r['prev_count']} → {r['count']} times", []))
            if sum(1 for o in out if o["quadrant"] == "O" and o["title"].startswith("Rising")) >= 3:
                break

    # ---------------- legal / risk topics with negative tone for the company
    for t in R.get("topics_base") or R.get("topics", []):
        if t["entity"] == company and t["topic"] == "legal" and t["docs"] >= 2 and t["avg_sentiment"] < 0:
            out.append(_item("T", "Legal or reputational risk",
                             f"{t['docs']} articles link {company} to legal trouble or risks, in a "
                             "negative tone.", f"{100 * t['avg_sentiment']:+.0f}", _ev(ev, company, label="negative")))

    # keep the strongest points, and be honest when a quadrant is empty
    final = []
    for q in "SWOT":
        items = [o for o in out if o["quadrant"] == q][:6]
        if not items:
            items = [_item(q, "No strong signal", "Nothing clear shows up here yet. Add more places to look "
                              "or a longer time range.", "", [])]
        final += items
    return final
