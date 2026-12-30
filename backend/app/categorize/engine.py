"""First match wins: manual > your rules > merchant memory > built-in > classifier > LLM queue."""
import re
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..models import Category, LlmJob, Rule, Tag, Transaction, TransactionTag
from . import classifier, seed_rules

CATEGORISABLE = {"expense", "income", "refund", "investment"}
# How sure each source is. A guess from the classifier brings its own probability.
MANUAL, RULE, MEMORY, KNOWN_MERCHANT, KEYWORD = 1.0, 1.0, 0.95, 0.95, 0.7
LLM_CAP = 0.75  # models overstate their own certainty, so their answers always go to review
TAG_APPLY, TAG_SUGGEST = 0.8, 0.4


def ensure_seed(db: Session):
    if db.scalar(select(Category.id).limit(1)) is None:
        db.add_all(Category(slug=s, name=n, type=t) for s, n, t in seed_rules.CATEGORIES)
        db.flush()


def category_types(kind: str) -> set[str]:
    return {"income": {"income"}, "investment": {"investment"}}.get(kind, {"expense"})


@dataclass
class Context:
    """Lookups shared across a batch so a 1,000-row import does not run 1,000 queries each."""
    slugs: dict[str, int]
    types: dict[int, str]
    rules: list[Rule]
    memory: dict[tuple[str, str], int]


def build_context(db: Session) -> Context:
    cats = db.scalars(select(Category)).all()
    memory: dict[tuple[str, str], int] = {}
    rows = db.execute(
        select(Transaction.merchant_key, Transaction.kind, Transaction.category_id)
        .where(Transaction.category_source == "manual", Transaction.category_id.is_not(None),
               Transaction.merchant_key != "", Transaction.deleted_at.is_(None))
        .order_by(Transaction.updated_at, Transaction.id))
    for key, kind, cat in rows:
        memory[(key, _side(kind))] = cat  # latest wins
    return Context(
        slugs={c.slug: c.id for c in cats}, types={c.id: c.type for c in cats},
        rules=list(db.scalars(select(Rule).where(Rule.enabled).order_by(Rule.priority, Rule.id))), memory=memory)


def _side(kind: str) -> str:
    return "expense" if kind == "refund" else kind  # a refund belongs to the category it was bought in


def rule_matches(rule: Rule, t: Transaction) -> bool:
    if rule.account_id and rule.account_id != t.account_id:
        return False
    if rule.min_amount is not None and t.amount < rule.min_amount:
        return False
    if rule.max_amount is not None and t.amount > rule.max_amount:
        return False
    p = rule.pattern
    if rule.match_type == "contains":
        return p.lower() in f"{t.narration} {t.merchant}".lower()
    if rule.match_type == "regex":
        return bool(re.search(p, t.narration, re.I))
    if rule.match_type == "vpa":
        return t.vpa == p.lower()
    return t.merchant_key == p.upper()


def categorize(db: Session, t: Transaction, ctx: Context | None = None, queue_llm: bool = True) -> None:
    """Sets category on `t`. Never touches a manual choice. `t` must be flushed (needs an id)."""
    ctx = ctx or build_context(db)
    if t.category_source == "manual" or t.splits:
        _drop_job(db, t)
        return

    def put(cat_id, source, confidence=None):
        t.category_id, t.category_source, t.category_confidence = cat_id, source, confidence
        _drop_job(db, t)

    for rule in ctx.rules:
        if not rule_matches(rule, t):
            continue
        if rule.set_kind and t.kind_source != "manual":
            t.kind, t.kind_source = rule.set_kind, "rule"
            t.transfer_type = t.transfer_type if rule.set_kind == "transfer" else ""
        if rule.tag_id and all(x.id != rule.tag_id for x in t.tags):
            add_auto_tag(db, t, rule.tag_id, "rule", RULE)
        if rule.category_id and t.kind in CATEGORISABLE:
            return put(rule.category_id, "rule", RULE)
        if rule.set_kind == "transfer":
            break

    if t.kind not in CATEGORISABLE:
        return put(None, "none")
    allowed = category_types(t.kind)
    mem = ctx.memory.get((t.merchant_key, _side(t.kind)))
    if mem and ctx.types.get(mem) in allowed:
        return put(mem, "memory", MEMORY)
    hit = seed_rules.match(f"{t.narration} {t.merchant}", t.kind)
    if hit and hit[1] in ctx.slugs:
        # "Swiggy" is certain; a bare keyword such as RENT or MEDICAL is only likely.
        sure = hit[0] or t.kind in ("income", "investment") or hit[1] == "fees-interest"
        return put(ctx.slugs[hit[1]], "seed", KNOWN_MERCHANT if sure else KEYWORD)
    if t.kind in {"expense", "refund"}:
        guess = classifier.predict(t.narration, t.merchant)
        if guess and ctx.types.get(guess[0]) in allowed:
            return put(guess[0], "classifier", guess[1])
    if t.category_source == "llm" and t.category_id:
        return  # keep an earlier suggestion; nothing better was found
    t.category_id, t.category_source, t.category_confidence = None, "none", None
    if queue_llm and t.kind != "investment" and t.merchant:
        if not db.scalar(select(LlmJob.id).where(LlmJob.transaction_id == t.id)):
            db.add(LlmJob(transaction_id=t.id))


def add_auto_tag(db: Session, t: Transaction, tag_id: int, source: str, confidence: float):
    t.tags.append(db.get(Tag, tag_id))
    db.flush()
    db.execute(update(TransactionTag).where(TransactionTag.transaction_id == t.id, TransactionTag.tag_id == tag_id)
               .values(source=source, confidence=confidence))
    db.expire(t, ["tag_links"])


def tag_guesses(db: Session, t: Transaction) -> list[tuple[int, str, float]]:
    """How often you gave this merchant's last 20 transactions each tag: (tag id, name, confidence)."""
    if not t.merchant_key:
        return []
    recent = db.scalars(select(Transaction.id).where(
        Transaction.merchant_key == t.merchant_key, Transaction.id != t.id, Transaction.deleted_at.is_(None))
        .order_by(Transaction.date.desc(), Transaction.id.desc()).limit(20)).all()
    if not recent:
        return []
    rows = db.execute(select(Tag.id, Tag.name, func.count()).join(TransactionTag, TransactionTag.tag_id == Tag.id).where(
        TransactionTag.transaction_id.in_(recent), TransactionTag.source == "manual").group_by(Tag.id))
    have = {x.id for x in t.tags}
    # +1 keeps a short history humble: 3 of 3 is 0.75, not certain.
    out = [(i, n, round(c / (len(recent) + 1), 2)) for i, n, c in rows if i not in have]
    return sorted((g for g in out if g[2] >= TAG_SUGGEST), key=lambda g: -g[2])


def auto_tag(db: Session, t: Transaction):
    """Only when a transaction first arrives, so a tag you remove never returns."""
    for tag_id, _, conf in tag_guesses(db, t):
        if conf >= TAG_APPLY:
            add_auto_tag(db, t, tag_id, "memory", conf)


def _drop_job(db: Session, t: Transaction):
    if t.id:
        db.query(LlmJob).filter_by(transaction_id=t.id).delete(synchronize_session=False)


def recategorize_all(db: Session) -> int:
    ctx, changed = build_context(db), 0
    for t in db.scalars(select(Transaction).where(
            Transaction.deleted_at.is_(None), Transaction.category_source != "manual")):
        before = (t.category_id, t.kind, len(t.tags))
        categorize(db, t, ctx)
        changed += before != (t.category_id, t.kind, len(t.tags))
    db.flush()
    return changed
