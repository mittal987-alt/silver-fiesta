"""
End-to-end text classification pipeline: clean -> TF-IDF -> chi2 feature selection -> model.
Compares Multinomial Naive Bayes, Logistic Regression, Linear SVM.
Usage: python ml_pipeline.py   (needs document_dataset.csv in the same folder)
"""
import time, json
import numpy as np, pandas as pd, joblib
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from sklearn.pipeline import Pipeline
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.feature_selection import SelectKBest, chi2
from sklearn.naive_bayes import MultinomialNB
from sklearn.linear_model import LogisticRegression
from sklearn.svm import LinearSVC
from sklearn.model_selection import GridSearchCV, StratifiedKFold
from sklearn.metrics import accuracy_score, f1_score, classification_report, confusion_matrix, ConfusionMatrixDisplay

SEED = 42
# ------------------------------------------------------------------ 1. CLEANING
from cleaning import clean_text

df = pd.read_csv("document_dataset.csv")
n0 = len(df)
df = df.dropna(subset=["text", "label"]).copy()
df["clean_text"] = df["text"].map(clean_text)
df = df[df["clean_text"].str.len() >= 15]                 # drop empty / unreadable rows
df = df.drop_duplicates("clean_text").reset_index(drop=True)   # global dedupe prevents train/test leakage
print(f"Rows: {n0} -> {len(df)} after cleaning/deduplication")
df[["id", "label", "split", "quality", "difficulty", "language", "clean_text"]].to_csv("document_dataset_clean.csv", index=False)

tr, va, te = (df[df.split == s] for s in ("train", "val", "test"))
X_tr, y_tr = tr.clean_text, tr.label

# ------------------------------------------------------------------ 2. PIPELINES + TUNING
def make_pipe(clf):
    return Pipeline([
        ("tfidf", TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_df=0.95, sublinear_tf=True)),
        ("select", SelectKBest(chi2)),            # feature selection (fit on train folds only)
        ("clf", clf)])

models = {
    "Multinomial NB":      (make_pipe(MultinomialNB()),                              {"clf__alpha": [0.01, 0.1, 0.5, 1.0]}),
    "Logistic Regression": (make_pipe(LogisticRegression(max_iter=2000, random_state=SEED)), {"clf__C": [1, 10, 100]}),
    "Linear SVM":          (make_pipe(LinearSVC(random_state=SEED)),                 {"clf__C": [0.1, 1, 10]}),
}
K_GRID = [100, 300, 1000, 3000, "all"]
cv = StratifiedKFold(5, shuffle=True, random_state=SEED)

results, fitted, preds = [], {}, {}
for name, (pipe, grid) in models.items():
    g = {**grid, "select__k": K_GRID}
    t0 = time.time()
    gs = GridSearchCV(pipe, g, cv=cv, scoring="f1_macro", n_jobs=-1).fit(X_tr, y_tr)
    best = gs.best_estimator_; fitted[name] = best
    p_va, p_te = best.predict(va.clean_text), best.predict(te.clean_text); preds[name] = p_te
    # ablation: same model WITHOUT feature selection (k='all')
    nofs = gs.best_estimator_.set_params(select__k="all").fit(X_tr, y_tr)
    acc_nofs = accuracy_score(te.label, nofs.predict(te.clean_text))
    best.fit(X_tr, y_tr)
    results.append({"model": name, "best_params": json.dumps({k: (v if not isinstance(v, np.generic) else v.item()) for k, v in gs.best_params_.items()}),
                    "cv_macro_f1": round(gs.best_score_, 4),
                    "val_accuracy": round(accuracy_score(va.label, p_va), 4),
                    "test_accuracy": round(accuracy_score(te.label, p_te), 4),
                    "test_macro_f1": round(f1_score(te.label, p_te, average="macro"), 4),
                    "test_acc_no_feature_selection": round(acc_nofs, 4),
                    "train_seconds": round(time.time() - t0, 1)})
    print(f"\n=== {name} ===\n", classification_report(te.label, p_te, digits=3))

res = pd.DataFrame(results); res.to_csv("model_comparison.csv", index=False)
print(res.drop(columns="best_params").to_string(index=False))

# ------------------------------------------------------------------ 3. ROBUSTNESS SLICES (test set)
rows = []
for name, p in preds.items():
    t = te.assign(correct=(te.label.values == p))
    r = {"model": name}
    for col, vals in (("quality", ["clean", "noisy", "very_noisy"]), ("difficulty", ["easy", "medium", "hard"]), ("language", ["en", "hi-en"])):
        for v in vals:
            s = t[t[col] == v]; r[f"{col}={v} (n={len(s)})"] = round(s.correct.mean(), 3) if len(s) else None
    rows.append(r)
slices = pd.DataFrame(rows); slices.to_csv("robustness_slices.csv", index=False); print("\n", slices.T.to_string())

# ------------------------------------------------------------------ 4. FEATURE SELECTION INSIGHT + PLOTS
best_nb = fitted["Multinomial NB"]
vocab = np.array(best_nb.named_steps["tfidf"].get_feature_names_out())[best_nb.named_steps["select"].get_support()]
nb = best_nb.named_steps["clf"]; sel = vocab
top = {c: list(sel[np.argsort(nb.feature_log_prob_[i])[-8:][::-1]]) for i, c in enumerate(nb.classes_)}
pd.DataFrame(top).to_csv("top_features_per_class.csv", index=False); print("\nTop NB features per class:\n", pd.DataFrame(top).to_string(index=False))

fig, ax = plt.subplots(1, 3, figsize=(15, 4.4))
for a, (name, p) in zip(ax, preds.items()):
    ConfusionMatrixDisplay.from_predictions(te.label, p, ax=a, xticks_rotation=45, colorbar=False, cmap="Blues")
    a.set_title(f"{name} ({accuracy_score(te.label, p):.3f})")
plt.tight_layout(); plt.savefig("confusion_matrices.png", dpi=130); plt.close()

# ------------------------------------------------------------------ 5. SAVE BEST MODEL
winner = res.sort_values(["test_macro_f1", "cv_macro_f1"], ascending=False).iloc[0].model
final = fitted[winner]; final.fit(pd.concat([tr, va]).clean_text, pd.concat([tr, va]).label)  # refit on train+val
joblib.dump({"model": final, "cleaner": "clean_text in ml_pipeline.py"}, "best_model.joblib")
print("\nSaved best model:", winner)
