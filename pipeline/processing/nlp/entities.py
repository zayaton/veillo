"""Entities, competitor mentions, aspects and topics.

* Named entities: spaCy statistical NER (en_core_web_sm / fr_core_news_md).
  Labels are unified: ORG, PER, LOC, PRODUCT, MISC.
* Competitor mentions: a regular expression built from the names + aliases typed by the expert,
  with word boundaries, case- and accent-insensitive ("Société Générale" matches "societe generale").
* Aspects: noun phrases (spaCy noun_chunks = dependency-parse based) such as "battery life" or
  "délai de livraison", cleaned of determiners and stop words.
* Topics: lexicon matching on accent-folded text (EN + FR word stems per topic).
"""
import re

from pipeline.processing.nlp.preprocess import fold

_spacy = {}
SPACY_MODELS = {"en": "en_core_web_sm", "fr": "fr_core_news_md"}
LABELS = {"ORG": "ORG", "PERSON": "PER", "PER": "PER", "GPE": "LOC", "LOC": "LOC",
          "PRODUCT": "PRODUCT", "MISC": "MISC", "NORP": "MISC", "EVENT": "MISC", "FAC": "LOC",
          "WORK_OF_ART": "PRODUCT"}

TOPIC_LEXICON = {
    "pricing": ["price", "pricing", "prix", "tarif", "discount", "remise", "promo", "cheap", "cher",
                "cost", "cout", "subscription", "abonnement", "offer", "offre", "euro", "dollar",
                "dirham", "soldes", "rabais"],
    "product": ["launch", "lanc", "product", "produit", "feature", "fonctionnalit", "release",
                "nouveau", "nouvelle", "innovation", "model", "modele", "version", "gamme",
                "service", "platform", "plateforme", "technolog", "app"],
    "market": ["market", "marche", "share", "part de", "growth", "croissance", "demand", "demande",
               "consumer", "consommat", "customer", "client", "sector", "secteur", "industry",
               "competition", "concurren"],
    "people": ["ceo", "hire", "hiring", "recrut", "appoint", "nomm", "director", "directeur",
               "employee", "salarie", "layoff", "licenci", "job", "emploi", "talent", "staff"],
    "partnership": ["partner", "partenaria", "acqui", "rachat", "rachete", "merger", "fusion",
                    "deal", "accord", "alliance", "agreement", "collaborat", "joint venture"],
    "legal": ["lawsuit", "proces", "fine", "amende", "regulat", "reglement", "recall", "rappel",
              "breach", "fuite", "investigation", "enquete", "court", "tribunal", "sanction",
              "complaint", "plainte", "strike", "greve", "scandal"],
    "finance": ["revenue", "chiffre d'affaires", "profit", "benefice", "earnings", "resultat",
                "quarter", "trimestre", "loss", "perte", "investment", "investissement", "ipo",
                "bourse", "stock", "action", "dividend", "funding", "levee"],
}
_topic_res = {t: re.compile(r"\b(" + "|".join(re.escape(w) for w in words) + r")", re.I)
              for t, words in TOPIC_LEXICON.items()}


def spacy_model(lang):
    if lang not in _spacy:
        import spacy
        nlp = spacy.load(SPACY_MODELS[lang], disable=["textcat"])
        nlp.max_length = 200_000
        _spacy[lang] = nlp
    return _spacy[lang]


def build_matcher(entities):
    """entities = [(canonical name, [aliases])] -> list of (name, compiled regex)."""
    out = []
    for name, aliases in entities:
        variants = {fold(v).strip() for v in [name] + list(aliases or []) if v and v.strip()}
        if not variants:
            continue
        pat = r"(?<![a-z0-9])(" + "|".join(re.escape(v) for v in sorted(variants, key=len,
                                                                          reverse=True)) + r")(?![a-z0-9])"
        out.append((name, re.compile(pat)))
    return out


def find_mentions(text, matcher):
    folded = fold(text)
    return [name for name, rx in matcher if rx.search(folded)]


def named_entities(doc, limit=40):
    out = []
    seen = set()
    for ent in doc.ents:
        label = LABELS.get(ent.label_)
        txt = ent.text.strip()
        if not label or len(txt) < 2 or len(txt) > 60:
            continue
        key = (label, txt.lower())
        if key not in seen:
            seen.add(key)
            out.append(f"{label}:{txt}")
        if len(out) >= limit:
            break
    return out


# Nouns too generic to be an "aspect" of a company (time words, vague words, web-page words).
GENERIC_ASPECTS = {
    "year", "years", "month", "week", "day", "today", "time", "times", "season", "people", "person",
    "thing", "things", "way", "lot", "part", "kind", "type", "number", "order", "orders", "page",
    "site", "website", "cookie", "cookies", "account", "link", "click", "news", "article", "story",
    "company", "brand", "market", "item", "items", "option", "options", "information", "detail",
    "annee", "an", "mois", "semaine", "jour", "temps", "fois", "chose", "personne", "gens", "facon",
    "partie", "type", "nombre", "commande", "page", "site", "article", "entreprise", "marque", "marche",
}


def aspects(doc, max_aspects=25):
    """Noun phrases -> aspect candidates (lemmatised, without determiners / stop words)."""
    out = []
    seen = set()
    try:
        chunks = list(doc.noun_chunks)
    except (NotImplementedError, ValueError):
        chunks = []
    for ch in chunks:
        toks = [t for t in ch if not t.is_stop and not t.is_punct and not t.like_num
                and t.pos_ in ("NOUN", "ADJ", "PROPN", "ADP") and len(t.text) > 1]
        while toks and toks[0].pos_ == "ADP":
            toks = toks[1:]
        while toks and toks[-1].pos_ == "ADP":
            toks = toks[:-1]
        if not toks or len(toks) > 4 or not any(t.pos_ == "NOUN" for t in toks):
            continue
        if any(t.pos_ == "PROPN" for t in toks):   # names are entities, not aspects
            continue
        term = " ".join(t.lemma_.lower() if t.pos_ == "NOUN" else t.text.lower() for t in toks)
        if len(term) < 4 or term in seen or fold(term) in GENERIC_ASPECTS:
            continue
        seen.add(term)
        out.append((term, ch.sent.text if ch.sent is not None else ch.text))
        if len(out) >= max_aspects:
            break
    return out


def topics(text):
    folded = fold(text)
    found = []
    for t, rx in _topic_res.items():
        if len(rx.findall(folded)) >= 2:
            found.append(t)
    return found
