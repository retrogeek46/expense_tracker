"""Small local text classifier, trained only on categories you chose yourself."""
import logging
from threading import Lock

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Category, Transaction

log = logging.getLogger(__name__)
MIN_LABELS, MIN_PER_CLASS, THRESHOLD = 50, 5, 0.75
_model = None
_trained_on = None
_lock = Lock()


def _features(narration: str, merchant: str) -> str:
    from ..ingest.normalize import merchant_key
    return f"{merchant} {merchant_key(narration)}".lower()


def train(db: Session) -> bool:
    """Retrain if labels changed. Kept in memory: it takes well under a second."""
    global _model, _trained_on
    where = (Transaction.category_source == "manual", Transaction.kind.in_(["expense", "refund"]),
             Transaction.category_id.is_not(None), Transaction.deleted_at.is_(None))
    stamp = db.execute(select(func.count(), func.max(Transaction.updated_at)).where(*where)).one()
    if tuple(stamp) == _trained_on:
        return False
    rows = db.execute(select(Transaction.narration, Transaction.merchant, Transaction.category_id)
                      .join(Category, Category.id == Transaction.category_id)
                      .where(*where, Category.type == "expense")).all()
    counts: dict[int, int] = {}
    for r in rows:
        counts[r[2]] = counts.get(r[2], 0) + 1
    rows = [r for r in rows if counts[r[2]] >= MIN_PER_CLASS]
    model = None
    if len(rows) >= MIN_LABELS and len({r[2] for r in rows}) >= 2:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        model = make_pipeline(TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True),
                              LogisticRegression(C=10, max_iter=1000, class_weight="balanced"))
        model.fit([_features(n, m) for n, m, _ in rows], [c for *_, c in rows])
    with _lock:
        _model, _trained_on = model, tuple(stamp)
    log.info("classifier: %d labels, %s", len(rows), "ready" if model else "not enough data yet")
    return True


def top(narration: str, merchant: str, n: int = 3) -> list[tuple[int, float]]:
    """Best guesses however weak, for the Review page."""
    with _lock:
        model = _model
    if model is None:
        return []
    probs = model.predict_proba([_features(narration, merchant)])[0]
    return [(int(model.classes_[i]), round(float(probs[i]), 2)) for i in probs.argsort()[::-1][:n] if probs[i] >= 0.1]


def predict(narration: str, merchant: str) -> tuple[int, float] | None:
    with _lock:
        model = _model
    if model is None:
        return None
    probs = model.predict_proba([_features(narration, merchant)])[0]
    i = int(probs.argmax())
    return (int(model.classes_[i]), float(probs[i])) if probs[i] >= THRESHOLD else None
