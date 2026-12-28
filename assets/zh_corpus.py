# ruff: noqa: E402, F821  (Orange injects `in_data`; the config block must stay on top)
# Orange "Python Script" widget body: turn a table with Chinese text into a Corpus.
#
# Orange3-Text has no Chinese word segmenter; its default tokenizer splits on
# punctuation, so a whole clause becomes one "word". This script stores real word
# tokens on the corpus, and Preprocess Text / Bag of Words / Word Cloud downstream
# then work on those words (Preprocess Text must not contain a Tokenization step,
# or it will re-tokenize the raw text).
#
# Configure the three names below, paste into a Python Script widget (or reference
# it with `script_file` in an orange3_cli build spec) and connect: File -> this -> Preprocess Text.

TEXT_COLUMN = "评论原文"  # raw text shown in Corpus Viewer / used by embeddings
TOKENS_COLUMN = "Text"  # space-separated words; set to None to segment with jieba
TITLE_COLUMN = None  # optional id/title column, e.g. "客户编号"
CLASS_COLUMN = None  # optional label column to keep as target when it is not already the class, e.g. "整体态度"

import numpy as np
from Orange.data import DiscreteVariable, Domain, StringVariable
from orangecontrib.text import Corpus


def _segment(texts):
    try:
        import jieba
    except ImportError as exc:
        raise RuntimeError(
            "No TOKENS_COLUMN given and jieba is not installed. Install it into Orange's "
            "Python (Options > Add-ons > Add more... > jieba) or pre-segment the text."
        ) from exc
    return [[w for w in jieba.lcut(t) if w.strip()] for t in texts]


def _column_text(table, name):
    """Column values as text; discrete columns are stored as indices, so decode them."""
    var = table.domain[name]
    return [var.str_val(v) for v in table.get_column(var)]


out_data = None
if in_data is not None:
    names = [v.name for v in in_data.domain.variables + in_data.domain.metas]
    for col in (TEXT_COLUMN, TOKENS_COLUMN, TITLE_COLUMN, CLASS_COLUMN):
        if col is not None and col not in names:
            raise ValueError(f"column {col!r} not found; available: {names}")

    texts = _column_text(in_data, TEXT_COLUMN)
    keep = [i for i, t in enumerate(texts) if t.strip() and t not in ("?", "nan")]  # "?" = missing
    texts = [texts[i] for i in keep]
    if TOKENS_COLUMN:
        raw_tokens = _column_text(in_data, TOKENS_COLUMN)
        tokens = [raw_tokens[i].split() for i in keep]
    else:
        tokens = _segment(texts)

    meta_vars = [StringVariable(TEXT_COLUMN), StringVariable("tokens")]
    meta_rows = [[t, " ".join(k)] for t, k in zip(texts, tokens, strict=True)]
    if TITLE_COLUMN:
        titles = _column_text(in_data, TITLE_COLUMN)
        meta_vars.append(StringVariable(TITLE_COLUMN))
        for row, i in zip(meta_rows, keep, strict=True):
            row.append(titles[i])

    class_vars, y = in_data.domain.class_vars, (in_data.Y[keep] if in_data.domain.class_vars else None)
    if CLASS_COLUMN and CLASS_COLUMN not in [v.name for v in class_vars]:
        labels = _column_text(in_data, CLASS_COLUMN)
        labels = [labels[i] for i in keep]
        target = DiscreteVariable(CLASS_COLUMN, values=sorted(set(labels)))
        class_vars, y = (target,), np.array([target.values.index(v) for v in labels], dtype=float)
    domain = Domain([], class_vars, metas=meta_vars)
    corpus = Corpus.from_numpy(
        domain,
        np.empty((len(texts), 0)),
        y,
        metas=np.array(meta_rows, dtype=object),
        text_features=[meta_vars[0]],
        language="zh",
    )
    corpus.store_tokens(tokens)
    if TITLE_COLUMN:
        corpus.set_title_variable(meta_vars[-1])
    out_data = corpus
    print(f"documents kept: {len(texts)} / {len(in_data)}; vocabulary: {len({w for doc in tokens for w in doc})}")
