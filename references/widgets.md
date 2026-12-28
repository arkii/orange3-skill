# Widget cookbook

Names, channels and the settings worth touching for the analyses people actually run in Orange.
Verified against Orange 3.41 / Orange3-Text 1.18. For anything not listed:
`orange3_cli.py describe "<widget>"` (channels, defaults, named constants) and
`orange3_cli.py widgets -s <keyword>`.

## Contents
- Data preparation
- Supervised learning (classification / regression)
- Evaluation
- Unsupervised learning (clustering, projection)
- Visualisation
- Text mining (incl. Chinese)
- Python Script recipes

## Data preparation

| Widget | In → Out | Useful settings / spec keys |
|---|---|---|
| File | – → Data | `file` / `dataset`. CSV headers may carry Orange type flags, but `roles` in Select Columns is clearer |
| Select Columns | Data → Data | `roles = { target, metas, ignore, features }` |
| Select Rows | Data → Matching Data, Unmatched Data, Data | `conditions = [[col, op, value...]]` |
| Data Sampler | Data → Data Sample, Remaining Data | `sampling_type = "FixedProportion"`, `sampleSizePercentage = 70`, `stratify = true`, `use_seed = true`. Random — not for time-ordered data |
| Impute | Data → Data | default method is "average/most frequent"; for leakage-free pipelines feed imputation to learners via Preprocess → Preprocessor instead |
| Preprocess | Data → Preprocessor, Preprocessed Data | `storedsettings = { name = "", preprocessors = [["orange.preprocess.impute", {}], ["orange.preprocess.scale", { method = 2 }]] }` (scale `method`: 0 center, 1 scale by SD, 2 standardize, 3 to [0,1], 4 to [-1,1]). Wire `Preprocessor` → learner `Preprocessor` to fit it on training rows only |
| Continuize / Discretize | Data → Data | one-hot encoding / binning |
| Formula | Data → Data | new columns from expressions (set in GUI; or use Python Script) |
| Column Statistics | Data → ... | quick per-column distribution and missing values (formerly Feature Statistics) |
| Rank | Data → Reduced Data, Scores | feature scoring (info gain, ReliefF, ...) |
| Merge Data / Concatenate / Group by / Pivot Table | | joins, stacking, aggregation (RFM can be computed with Group by, or more reliably in Python Script) |

## Supervised learning

All learners: inputs `Data` (to train a Model) and `Preprocessor`; outputs `Learner`, `Model`.
Feed `Learner` into Test and Score.

| Widget | Settings worth setting |
|---|---|
| Logistic Regression | `penalty_type` (0 = L1, 1 = L2, 2 = none), `C_index` (index into a C grid; default 61 → C = 1), `class_weight = true` for imbalanced targets. Extra output `Coefficients` |
| Tree | `max_depth`, `min_leaf`, `min_internal`, `limit_depth = true` |
| Random Forest | `n_estimators`, `use_random_state = true` (reproducible), `class_weight = true`, `max_depth` + `use_max_depth = true` |
| Gradient Boosting | `method_index` (0 = scikit-learn, others = xgboost/catboost if installed) |
| SVM, kNN, Naive Bayes, Neural Network, AdaBoost | defaults are reasonable for coursework |
| Linear Regression | for numeric targets (scores switch to MSE/RMSE/MAE/R2) |

Logistic Regression does not standardize features, so a small C over-shrinks small-scale columns (one
real case: AUC 0.738 unscaled vs 0.766 standardized). Connect a Preprocess node to its `Preprocessor`
input. A connected Preprocessor *replaces* the learner's built-in ones, including imputation, so put
impute before scale or the learner fails with "Input X contains NaN". Tree and Gradient Boosting have no
class-weight setting: on rare targets they may predict only the majority class at the 0.5 threshold.

Class imbalance (e.g. fraud ≈ 10%): accuracy is misleading. Report AUC, recall, precision, F1;
`class_weight = true` where available; read the Confusion Matrix per class. Threshold tuning is not
a widget — do it in Python Script on `Predictions` output (probability columns) or outside Orange.

## Evaluation

| Widget | In → Out | Notes |
|---|---|---|
| Test and Score | Data, Test Data, Learner (multi), Preprocessor → Evaluation Results, Predictions | `resampling`: `"cross_validation"` (+ `n_folds` index into [2,3,5,10,20], `cv_stratified`), `"random_sampling"`, `"leave_one_out"`, `"test_on_train"`, `"test_on_test"` (needs Test Data). JSON report `scores`: AUC, CA, F1, Prec, Recall, MCC, Spec, LogLoss per model. Prec/Recall are averaged over classes unless `class_selection` (context) targets one class |
| Confusion Matrix | Evaluation Results → Selected Data | JSON `confusion_matrices` per model, rows = actual, cols = predicted |
| ROC Analysis | Evaluation Results | screenshot; AUC numbers come from Test and Score |
| Predictions | Data, Predictors → Predictions | apply trained Models to new rows (e.g. score the latest year to build a risk list) |
| Calibration Plot, Performance Curve | Evaluation Results | lift / precision-recall style curves |

Pattern — rule-based hold-out (e.g. train ≤ 2018, test 2019–2021):
`Select Rows(conditions=[["year","<=",2018]])` → `Matching Data`→Test and Score.Data,
`Unmatched Data`→Test and Score.Test Data, learners → Learner, `resampling="test_on_test"`.
If later years must be excluded entirely, chain a second Select Rows on Unmatched Data.

Pattern — score an unlabeled period: learner `Data` input ← training rows, learner `Model` →
Predictions.Predictors, Predictions.Data ← rows to score; Predictions output carries probabilities.

## Unsupervised learning

| Widget | In → Out | Settings |
|---|---|---|
| k-Means | Data → Data (adds Cluster + Silhouette), Centroids | `k`; or `optimize_k = true`, `k_from`, `k_to` (JSON `silhouette_by_k` and chosen `k`); `normalize = true` for features on different scales (must be false for sparse Bag of Words) |
| Hierarchical Clustering | Distances → Selected Data, Data | needs Distances first; `linkage` index into [Single, Average, Weighted, Complete, Ward] |
| Distances | Data → Distances | metric chosen in GUI (Euclidean default; cosine for text) |
| DBSCAN, Louvain Clustering | Data → Data | |
| Silhouette Plot | Data → ... | after k-Means; shows cluster quality |
| PCA | Data → Transformed Data, Components | `ncomponents`, `normalize` |
| t-SNE, MDS | Data / Distances → ... | projections for screenshots |

RFM segmentation recipe: compute Recency/Frequency/Monetary per customer (Python Script or
Group by), optionally log-transform skewed Monetary/Frequency, then k-Means with
`normalize = true`, `optimize_k` over 2–8, and profile clusters with Box Plot (`settings_after_data
= { attribute = "Monetary", group_var = "Cluster" }`) and Pivot Table.

## Visualisation

Plot axes, colours and group-by are context settings → `settings_after_data` with column names:

| Widget | Keys |
|---|---|
| Scatter Plot | `attr_x`, `attr_y`, `attr_color`, `attr_size`, `attr_shape`, `attr_label` |
| Box Plot | `attribute`, `group_var`, `compare = "CompareMeans"` / `"CompareMedians"` |
| Distributions | `var`, `cvar` (split by), `number_of_bins` (plain) |
| Bar Plot, Line Plot, Heat Map, Mosaic Display, Sieve Diagram | inspect with `describe` |
| Tree Viewer | Tree.Model → Tree Viewer, shows the fitted tree |
| Nomogram | Logistic Regression / Naive Bayes Model → effect of each feature |

## Text mining

Requires `Orange3-Text`. Core chain: Corpus (or Python Script building a Corpus) → Preprocess
Text → Bag of Words / Document Embedding → models, k-Means, Word Cloud, Topic Modelling.

| Widget | In → Out | Settings |
|---|---|---|
| Corpus | Data → Corpus | `language`; text columns are context settings (pick in GUI) — for scripted builds prefer `assets/zh_corpus.py` |
| Preprocess Text | Corpus → Corpus | `storedsettings = { name = "", preprocessors = [[ "preprocess.filter", {...} ]] }`. Filter `methods`: 0 stopwords, 1 lexicon, 2 numbers, 3 regexp, 4 document frequency, 6 most frequent tokens, 7 POS tag. For Chinese keep only filters (no `preprocess.tokenize`) so stored tokens survive |
| Bag of Words | Corpus → Corpus | `wlocal = "Count"` / `"Binary"` / `"Sublinear"`, `wglobal = "(None)"`, `"IDF"` (TF-IDF) or `"Smooth IDF"`, `normalization = "L2 (Euclidean)"` |
| Document Embedding | Corpus → Corpus | `embedder` (`harrier`, `minilm`, `e5`, `nomic`, `bge`, `qwen`, `specter`; multilingual SBERT for old files), `language = "zh"`, `aggregator = "Mean"`. Orange3-Text ≥ 1.18 embeds locally after downloading the model from Hugging Face (first run needs internet; `HF_ENDPOINT` mirror in China); older versions sent text to a biolab server |
| Word Cloud | Corpus, Topic → Word Counts | screenshot shows weights table + cloud; renders Chinese |
| Topic Modelling | Corpus → Topics | LDA/LSI/HDP chosen in GUI; outputs per-document topic weights |
| Corpus Viewer, Concordance, Word Enrichment, Sentiment Analysis | | exploration; Sentiment Analysis has no Chinese lexicon |

Example Preprocess Text filter removing Chinese function words:

```toml
settings = { storedsettings = { name = "", preprocessors = [["preprocess.filter", { language = "zh", methods = [3], pattern = "^(的|了|也|我|就|在|都|很|是|有)$", lx_list = [], sw_list = [] }]] } }
```

Four text representations for comparison (bag of words, TF-IDF, Word2Vec, BERT/SBERT):
two Bag of Words nodes (`wglobal` "(None)" vs "IDF"), Word2Vec trained in Python Script
(gensim ships with Orange3-Text; average word vectors per document), and Document Embedding for
SBERT. Feed each into the same downstream (k-Means + Distances(cosine) + MDS, or a learner in
Test and Score) so the comparison is like-for-like.

## Python Script recipes

The widget exposes `in_data` (`in_datas` for several inputs), `in_learner`, `in_classifier`,
`in_object`; assign `out_data`, `out_learner`, `out_classifier`, `out_object`. `print()` output is
returned as `console_tail`.

Round-trip through pandas for feature engineering (roles are lost, so put Select Columns after it):

```python
import numpy as np
from Orange.data.pandas_compat import table_from_frame, table_to_frame

df = table_to_frame(in_data, include_metas=True)
df["log_monetary"] = np.log1p(df["Monetary"])
out_data = table_from_frame(df)
print(df.describe().T.head(10))
```

Heavy feature engineering (lags per company, winsorising, RFM aggregation) is often clearer as a
separate Python step that writes a CSV; the Orange workflow then starts from that CSV and documents
modelling and evaluation, which is what reviewers look at. Say so in the report.
