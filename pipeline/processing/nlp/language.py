"""Language detection: English or French (to choose the right NLP tools).

1. langdetect (a port of Google's language-detection: character n-gram profiles + naive Bayes).
   It is random by default, so we fix the seed to get reproducible results.
2. If langdetect is unsure (< 0.8) we fall back to counting stop words of each language:
   'the, and, of, is' vs 'le, la, les, et, des, est'.
"""
import re

from langdetect import DetectorFactory, detect_langs
from langdetect.lang_detect_exception import LangDetectException

DetectorFactory.seed = 0

EN_SW = {"the", "and", "of", "to", "is", "in", "that", "for", "with", "on", "are", "this", "its",
         "was", "has", "have", "by", "from", "as", "an", "be", "will", "at", "it"}
FR_SW = {"le", "la", "les", "et", "des", "du", "de", "un", "une", "est", "pour", "dans", "que",
         "qui", "sur", "avec", "au", "aux", "par", "ce", "cette", "sont", "pas", "plus", "nous"}
WORD = re.compile(r"[a-zàâçéèêëîïôûùüÿœæ']+", re.I)


def stopword_vote(text):
    words = [w.lower().strip("'") for w in WORD.findall(text[:3000])]
    en = sum(w in EN_SW for w in words)
    fr = sum(w in FR_SW for w in words)
    if en == fr == 0:
        return None
    return "en" if en >= fr else "fr"


def detect(text, hint=None):
    sample = (text or "")[:1500]
    if len(sample) < 25 and hint:
        h = hint[:2].lower()
        if h in ("en", "fr"):
            return h
    try:
        best = detect_langs(sample)[0]
        if best.prob >= 0.8 and best.lang in ("en", "fr"):
            return best.lang
        if best.prob >= 0.8:
            return best.lang          # another language: the processing job drops it
    except LangDetectException:
        pass
    vote = stopword_vote(sample)
    if vote:
        return vote
    h = (hint or "")[:2].lower()
    return h if h in ("en", "fr") else "unknown"
