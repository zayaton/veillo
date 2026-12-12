"""Trains the two sentiment models ONCE (run before the first analysis).

    English: Financial PhraseBank (Malo et al.) - 4,846 sentences from financial news, labelled
             positive / neutral / negative by finance experts (we use the >=50% agreement version).
             Close to our use case: business news, and it has a real NEUTRAL class.
    French:  Allociné (Blard) - 200,000 movie reviews, positive / negative.
             No good French business-news dataset is freely available, so we accept a DOMAIN SHIFT
             (movie reviews -> company news) and measure it honestly in the report.

Model = TF-IDF + Logistic Regression
    TF-IDF:  w(t, d) = tf(t, d) * idf(t),   idf(t) = ln((1 + N) / (1 + df(t))) + 1,  vectors L2-normalised
             word 1-grams AND 2-grams, so negations like "not good" / "pas terrible" become features.
             sublinear_tf: tf -> 1 + ln(tf), so a word repeated 10 times does not weigh 10 times more.
    Logistic regression: a linear model over the TF-IDF dimensions that outputs probabilities
             (softmax over the classes). Fast, robust with many sparse features, interpretable.
Evaluation: stratified 80/20 split, accuracy, macro F1, confusion matrix.
English baseline: VADER (lexicon + rules, no training), evaluated on the same test set.

Usage (inside the worker container):   python -m training.train_sentiment
Outputs: models/sentiment_en.pkl, models/sentiment_fr.pkl, models/metrics.json
"""
import io
import json
import os
import time
import zipfile

import joblib
import pandas as pd
import requests
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "datasets")
MODELS = os.path.join(HERE, "..", "models")
UA = {"User-Agent": "VeilloBot/1.0 (educational project)"}

FPB_URL = ("https://huggingface.co/datasets/takala/financial_phrasebank/resolve/main/data/"
           "FinancialPhraseBank-v1.0.zip")
ALLOCINE_URLS = {
    split: "https://huggingface.co/datasets/tblard/allocine/resolve/refs%2Fconvert%2Fparquet/"
           f"allocine/{split}/0000.parquet" for split in ("train", "validation", "test")}


def download(url, path):
    if os.path.exists(path):
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    print("downloading", url)
    r = requests.get(url, headers=UA, timeout=300)
    r.raise_for_status()
    with open(path, "wb") as f:
        f.write(r.content)
    return path


def load_english():
    z = download(FPB_URL, os.path.join(DATA, "FinancialPhraseBank-v1.0.zip"))
    with zipfile.ZipFile(z) as zf:
        name = next(n for n in zf.namelist() if n.endswith("Sentences_50Agree.txt"))
        raw = zf.read(name).decode("latin-1")
    rows = []
    for line in raw.splitlines():
        if "@" in line:
            text, label = line.rsplit("@", 1)
            rows.append((text.strip(), label.strip()))
    return pd.DataFrame(rows, columns=["text", "label"])


def load_french(max_rows=120_000):
    frames = []
    for split, url in ALLOCINE_URLS.items():
        p = download(url, os.path.join(DATA, f"allocine_{split}.parquet"))
        frames.append(pd.read_parquet(p))
    df = pd.concat(frames, ignore_index=True)
    df = df.rename(columns={"review": "text"})
    df["label"] = df["label"].map({1: "positive", 0: "negative"})
    return df.sample(n=min(max_rows, len(df)), random_state=42)[["text", "label"]]


def make_pipeline(max_features):
    return Pipeline([
        ("tfidf", TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_df=0.9, sublinear_tf=True,
                                  max_features=max_features, strip_accents=None, lowercase=True)),
        ("clf", LogisticRegression(max_iter=2000, C=4.0, class_weight="balanced")),
    ])


def evaluate(name, y_true, y_pred, labels):
    rep = {"accuracy": round(accuracy_score(y_true, y_pred), 4),
           "macro_f1": round(f1_score(y_true, y_pred, average="macro"), 4),
           "labels": labels,
           "confusion_matrix": confusion_matrix(y_true, y_pred, labels=labels).tolist()}
    print(f"\n== {name}: accuracy {rep['accuracy']:.3f}  macro-F1 {rep['macro_f1']:.3f}")
    print(classification_report(y_true, y_pred, labels=labels, digits=3))
    return rep


def train(lang, df, max_features):
    labels = sorted(df["label"].unique())
    x_tr, x_te, y_tr, y_te = train_test_split(df["text"], df["label"], test_size=0.2,
                                              stratify=df["label"], random_state=42)
    t0 = time.time()
    pipe = make_pipeline(max_features).fit(x_tr, y_tr)
    metrics = {"dataset_size": len(df), "train": len(x_tr), "test": len(x_te),
               "train_seconds": round(time.time() - t0, 1),
               "model": evaluate(f"TF-IDF + LogReg ({lang})", y_te, pipe.predict(x_te), labels)}
    if lang == "en":
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
        v = SentimentIntensityAnalyzer()

        def vader(t):
            c = v.polarity_scores(t)["compound"]
            return "positive" if c >= 0.05 else "negative" if c <= -0.05 else "neutral"
        metrics["vader_baseline"] = evaluate("VADER baseline (en)", y_te, [vader(t) for t in x_te], labels)
    # top features per class: what the model actually learned (nice for the report)
    vec, clf = pipe.named_steps["tfidf"], pipe.named_steps["clf"]
    feats = vec.get_feature_names_out()
    top = {}
    for i, c in enumerate(clf.classes_):
        coefs = clf.coef_[i] if clf.coef_.shape[0] > 1 else (clf.coef_[0] if c == clf.classes_[1] else -clf.coef_[0])
        top[c] = [feats[j] for j in coefs.argsort()[-15:][::-1]]
    metrics["top_features"] = top
    pipe.fit(df["text"], df["label"])        # final model on all data
    os.makedirs(MODELS, exist_ok=True)
    joblib.dump({"pipeline": pipe, "lang": lang, "metrics": metrics}, os.path.join(MODELS, f"sentiment_{lang}.pkl"),
                compress=3)
    return metrics


def main():
    all_metrics = {}
    all_metrics["en"] = train("en", load_english(), 50_000)
    all_metrics["fr"] = train("fr", load_french(), 200_000)
    with open(os.path.join(MODELS, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump(all_metrics, f, indent=2, ensure_ascii=False)
    print("\nModels saved in", os.path.abspath(MODELS))


if __name__ == "__main__":
    main()
