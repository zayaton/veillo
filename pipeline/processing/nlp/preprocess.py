"""Text preprocessing (Web Text Processing course).

Pipeline for one text:  sentences -> tokens -> stop-word removal -> lemmas (base form)

  English: NLTK
      sent_tokenize / word_tokenize (Punkt), pos_tag (averaged perceptron),
      WordNetLemmatizer guided by the POS tag ('better'/ADJ -> 'good', 'running'/VERB -> 'run')
  French: spaCy fr_core_news_md (statistical model: tokenizer, POS tagger, lemmatizer, parser, NER)
      NLTK has no French lemmatizer, spaCy does.

Only content words are kept as keywords: nouns, proper nouns, adjectives, verbs; no stop words,
no numbers, at least 3 characters.
"""
import re
import unicodedata

_nltk_ready = False
_lemmatizer = None
_en_stop = set()
_fr_stop = set()

EXTRA_STOP = {"also", "said", "says", "would", "could", "one", "new", "year", "years", "percent",
              "per", "cent", "may", "like", "get", "use", "make", "made", "including", "via", "us",
              "plus", "selon", "fait", "faire", "être", "avoir", "aussi", "encore", "tout", "tous",
              "cookie", "cookies", "javascript", "click", "cliquez", "site", "page", "read", "lire",
              "http", "https", "www", "com"}
# Words of shop and website interfaces (buttons, menus, legal pages): frequent on crawled pages,
# but they say nothing about the company.
WEB_STOP = {"add", "added", "adding", "cart", "basket", "wishlist", "checkout", "quick", "view", "select",
            "selected", "order", "orders", "account", "login", "sign", "information", "website", "term",
            "terms", "user", "users", "policy", "privacy", "menu", "search", "filter", "sort", "item", "items",
            "shop", "store", "free", "available", "subscribe", "newsletter", "email", "contact", "help",
            "time", "panier", "ajouter", "commande", "compte", "connexion", "rechercher", "boutique",
            "livraison gratuite", "conditions", "politique", "confidentialité"}
EXTRA_STOP |= WEB_STOP
TOKEN_OK = re.compile(r"^[a-zàâçéèêëîïôûùüÿœæ][a-zàâçéèêëîïôûùüÿœæ'\-]+$", re.I)


def fold(s):
    """Lowercase + remove accents: 'Délai' -> 'delai' (for matching, not for display)."""
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def normalize_text(text):
    text = unicodedata.normalize("NFC", text or "")
    text = re.sub(r"[ \t  ]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _init_nltk():
    global _nltk_ready, _lemmatizer, _en_stop, _fr_stop
    if _nltk_ready:
        return
    from nltk.corpus import stopwords
    from nltk.stem import WordNetLemmatizer
    _lemmatizer = WordNetLemmatizer()
    # pages in other languages slip in (a Dutch or German version of a site): their filler words
    # ("hier", "bekijk", "und") must not become keywords either
    foreign = set()
    for lang in ("dutch", "german", "spanish", "italian", "portuguese"):
        foreign |= set(stopwords.words(lang))
    _en_stop = set(stopwords.words("english")) | EXTRA_STOP | foreign
    _fr_stop = set(stopwords.words("french")) | EXTRA_STOP | foreign
    _nltk_ready = True


def _wordnet_pos(tag):
    from nltk.corpus import wordnet
    if tag.startswith("J"):
        return wordnet.ADJ
    if tag.startswith("V"):
        return wordnet.VERB
    if tag.startswith("R"):
        return wordnet.ADV
    return wordnet.NOUN


def english(text):
    """Returns (sentences, keywords) with NLTK."""
    import nltk
    _init_nltk()
    sentences = nltk.sent_tokenize(text)
    keywords = []
    for sent in sentences:
        tagged = nltk.pos_tag(nltk.word_tokenize(sent))
        for word, tag in tagged:
            if not (tag.startswith("N") or tag.startswith("J") or tag.startswith("V")):
                continue
            w = word.lower()
            if w in _en_stop or not TOKEN_OK.match(w) or len(w) < 3:
                continue
            lemma = _lemmatizer.lemmatize(w, _wordnet_pos(tag))
            if lemma not in _en_stop and len(lemma) >= 3:
                keywords.append(lemma)
    return sentences, keywords


def french(doc):
    """Returns (sentences, keywords) from a spaCy French Doc."""
    _init_nltk()
    sentences = [s.text.strip() for s in doc.sents if s.text.strip()]
    keywords = []
    for tok in doc:
        if tok.pos_ not in ("NOUN", "PROPN", "ADJ", "VERB") or tok.is_stop or tok.like_num:
            continue
        lemma = tok.lemma_.lower().strip()
        if len(lemma) >= 3 and TOKEN_OK.match(lemma) and lemma not in _fr_stop:
            keywords.append(lemma)
    return sentences, keywords
