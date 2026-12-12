"""Sentiment: positive / neutral / negative + a score in [-1, 1].

The models are trained ONCE by training/train_sentiment.py (TF-IDF + Logistic Regression) and saved
in models/. Here we only load them (once per Spark executor process) and predict.

    score = P(positive) - P(negative)                       (in [-1, 1])
    English model: 3 classes (Financial PhraseBank has a real 'neutral' class)
    French model:  2 classes (Allocine is positive/negative only), so
                   label = neutral when max(P) < NEUTRAL_THRESHOLD (0.6)

If a model file is missing, VADER (lexicon + rules) is used as a fallback.
"""
import os

import joblib

from pipeline import config

MODELS_DIR = os.environ.get("MODELS_DIR", os.path.join(os.path.dirname(__file__), "..", "..", "..",
                                                       "models"))
_models = {}
_vader = None


def _load(lang):
    if lang not in _models:
        path = os.path.join(MODELS_DIR, f"sentiment_{lang}.pkl")
        _models[lang] = joblib.load(path) if os.path.exists(path) else None
    return _models[lang]


def _vader_scores(texts):
    global _vader
    if _vader is None:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
        _vader = SentimentIntensityAnalyzer()
    out = []
    for t in texts:
        c = _vader.polarity_scores(t)["compound"]
        out.append((("positive" if c >= 0.05 else "negative" if c <= -0.05 else "neutral"), c))
    return out


def predict(texts, lang):
    """Returns a list of (label, score) for a batch of texts of the same language."""
    if not texts:
        return []
    bundle = _load(lang)
    if bundle is None:
        return _vader_scores(texts)
    pipe = bundle["pipeline"]
    classes = list(pipe.classes_)
    proba = pipe.predict_proba(texts)
    i_pos = classes.index("positive")
    i_neg = classes.index("negative")
    out = []
    for row in proba:
        score = float(row[i_pos] - row[i_neg])
        best = classes[int(row.argmax())]
        if "neutral" not in classes and row.max() < config.NEUTRAL_THRESHOLD:
            best = "neutral"
        out.append((best, round(score, 4)))
    return out
