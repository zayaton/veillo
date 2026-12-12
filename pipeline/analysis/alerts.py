"""Alert rules chosen by the expert in the project form. Alerts are shown in the interface only.

    price_gap       a competitor's median price is more than X% below the company's
    sentiment_drop  the average sentiment of the last 4 weeks dropped by more than Y points vs the
                    4 weeks before (for the company: critical, for a competitor: info = opportunity)
    mention_spike   the last week's mentions are more than 2 standard deviations above the usual
                    level (z-score > 2)
    rising_keyword  a keyword at least tripled in the last 30 days
    negative_press  more than 40% of the company's mentions are negative
    price_cut       (price history) a competitor lowered a product's price by more than half the
                    price_gap threshold since the previous collection
"""
SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _alert(severity, rule, entity, message, evidence=None):
    return {"severity": severity, "rule": rule, "entity": entity, "message": message,
            "evidence": evidence or []}


def _ev(R, entity, label=None, n=3):
    out = []
    for r in R.get("evidence", []):
        if r["entity"] == entity and (label is None or r["sentiment_label"] == label):
            out.append({"title": r.get("title") or r.get("url"), "url": r.get("url"),
                        "record_id": r.get("record_id")})
        if len(out) >= n:
            break
    return out


def evaluate(project, R):
    rules = project.get("alerts") or {}
    company = (project.get("company") or {}).get("name")
    out = []

    gap = rules.get("price_gap")
    if gap:
        for p in R.get("price_index", []):
            idx = p.get("index_vs_company")
            if p["entity"] != company and idx is not None and idx < 100 - float(gap):
                out.append(_alert("critical", "price_gap", p["entity"],
                                  f"{p['entity']} is {100 - idx:.0f}% cheaper than you "
                                  f"(typical price {p['median_price']} {p.get('currency') or ''}, "
                                  f"{p['products']} products compared)."))
        for m in R.get("price_matches", []):
            if m["gap_pct"] < -float(gap):
                out.append(_alert("warning", "price_gap", m["entity"],
                                  f"“{m['competitor_product']}” at {m['entity']} costs "
                                  f"{-m['gap_pct']:.0f}% less than your “{m['company_product']}”."))

        for c in R.get("price_changes", []):
            if c["entity"] != company and c["change_pct"] is not None and c["change_pct"] <= -float(gap) / 2:
                out.append(_alert("warning", "price_cut", c["entity"],
                                  f"{c['entity']} cut the price of “{c['product_name']}” by {-c['change_pct']:.0f}% "
                                  f"({c['previous_price']} → {c['price']} {c.get('currency') or ''}) "
                                  "since the last update.",
                                  [{"title": c["product_name"], "url": c["url"]}]))

    drop = rules.get("sentiment_drop")
    if drop:
        series = {}
        for r in R.get("sentiment_timeline", []):
            series.setdefault(r["entity"], []).append(r)
        for ent, rows in series.items():
            rows = sorted(rows, key=lambda r: r["week"])
            if len(rows) < 4:
                continue
            recent = rows[-4:] if len(rows) >= 8 else rows[len(rows) // 2:]
            before = rows[-8:-4] if len(rows) >= 8 else rows[:len(rows) // 2]
            a = sum(r["avg_sentiment"] for r in recent) / len(recent)
            b = sum(r["avg_sentiment"] for r in before) / len(before)
            if b - a >= float(drop):
                sev = "critical" if ent == company else "info"
                msg = (f"Opinion about {ent} dropped from {100 * b:+.0f} to {100 * a:+.0f} (on a scale of −100 to +100)."
                       + ("" if ent == company else " A possible opportunity for you."))
                out.append(_alert(sev, "sentiment_drop", ent, msg, _ev(R, ent, "negative")))

    if rules.get("mention_spike"):
        for t in R.get("trends", []):
            if t.get("spike"):
                out.append(_alert("warning", "mention_spike", t["entity"],
                                  f"{t['entity']} was suddenly talked about much more: {t['last_count']} articles last week, "
                                  "far above the usual level.", _ev(R, t["entity"])))

    if rules.get("rising_keyword"):
        for r in R.get("rising_keywords", [])[:5]:
            if r["growth"] >= 2 and r["count"] >= 5:
                out.append(_alert("info", "rising_keyword", None,
                                  f"“{r['keyword']}” is rising: {r['prev_count']} → {r['count']} "
                                  "times in the last 30 days."))

    for s in R.get("share_of_voice", []):
        if s["entity"] == company and s["mentions"] >= 5 and s["negative"] / s["mentions"] > 0.4:
            out.append(_alert("warning", "negative_press", company,
                              f"{100 * s['negative'] / s['mentions']:.0f}% of what is said about {company} "
                              "is negative.", _ev(R, company, "negative")))

    out.sort(key=lambda a: SEVERITY_ORDER[a["severity"]])
    return out
