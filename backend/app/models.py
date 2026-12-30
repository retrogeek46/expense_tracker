"""Schema. All money is integer paise; `amount` is always positive and `direction`
says which way it moved. On a card, a purchase is a debit and a payment is a credit."""
from datetime import date as Date
from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .config import utcnow
from .db import Base

PK = dict(primary_key=True)


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(**PK)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    type: Mapped[str] = mapped_column(String(10))  # bank | card | cash
    institution: Mapped[str] = mapped_column(String(50), default="")
    last4: Mapped[str] = mapped_column(String(8), default="")
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    pdf_password_enc: Mapped[str | None] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(**PK)
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    type: Mapped[str] = mapped_column(String(12), default="expense")  # expense | income | investment
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))


class Import(Base):
    __tablename__ = "imports"
    id: Mapped[int] = mapped_column(**PK)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    file_type: Mapped[str] = mapped_column(String(10), default="")
    parser: Mapped[str] = mapped_column(String(50), default="")
    # needs_mapping | needs_review | committed | discarded | reverted | failed
    status: Mapped[str] = mapped_column(String(20))
    message: Mapped[str] = mapped_column(Text, default="")
    period_start: Mapped[Date | None]
    period_end: Mapped[Date | None]
    opening_balance: Mapped[int | None]
    closing_balance: Mapped[int | None]
    reconciliation: Mapped[str] = mapped_column(String(12), default="unverified")  # ok | mismatch | unverified
    reconciliation_diff: Mapped[int | None]
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    mapping: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    committed_at: Mapped[datetime | None]
    account: Mapped[Account] = relationship()


class ImportRow(Base):
    __tablename__ = "import_rows"
    __table_args__ = (UniqueConstraint("import_id", "row_no"),)
    id: Mapped[int] = mapped_column(**PK)
    import_id: Mapped[int] = mapped_column(ForeignKey("imports.id", ondelete="CASCADE"), index=True)
    row_no: Mapped[int]
    raw: Mapped[list] = mapped_column(JSON)      # cells exactly as read; never modified
    parsed: Mapped[dict | None] = mapped_column(JSON)
    corrections: Mapped[dict | None] = mapped_column(JSON)
    # new | duplicate | merge | flagged | error | skipped
    status: Mapped[str] = mapped_column(String(12))
    message: Mapped[str] = mapped_column(Text, default="")
    decided: Mapped[bool] = mapped_column(default=False)
    target_txn_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"))
    txn_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"))
    snapshot: Mapped[dict | None] = mapped_column(JSON)  # target before a merge, for revert


class ImportProfile(Base):
    __tablename__ = "import_profiles"
    id: Mapped[int] = mapped_column(**PK)
    name: Mapped[str] = mapped_column(String(100))
    header_signature: Mapped[str] = mapped_column(String(64), unique=True)
    mapping: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class TransactionTag(Base):
    __tablename__ = "transaction_tags"
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    source: Mapped[str] = mapped_column(String(12), default="manual", server_default="manual")  # manual | rule | memory
    confidence: Mapped[float] = mapped_column(default=1.0, server_default="1")
    tag: Mapped["Tag"] = relationship(viewonly=True)


class Tag(Base):
    __tablename__ = "tags"
    id: Mapped[int] = mapped_column(**PK)
    name: Mapped[str] = mapped_column(String(60), unique=True)


class Split(Base):
    __tablename__ = "transaction_splits"
    id: Mapped[int] = mapped_column(**PK)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"), index=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    amount: Mapped[int]
    note: Mapped[str] = mapped_column(String(200), default="")


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (Index("ix_txn_account_date", "account_id", "date"),)
    id: Mapped[int] = mapped_column(**PK)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    date: Mapped[Date] = mapped_column(index=True)
    amount: Mapped[int]
    direction: Mapped[str] = mapped_column(String(6))  # debit | credit
    narration: Mapped[str] = mapped_column(Text, default="")
    merchant: Mapped[str] = mapped_column(String(120), default="")
    merchant_key: Mapped[str] = mapped_column(String(120), default="", index=True)
    vpa: Mapped[str] = mapped_column(String(120), default="")
    ref: Mapped[str] = mapped_column(String(60), default="")
    # expense | income | transfer | refund | investment
    kind: Mapped[str] = mapped_column(String(12))
    kind_source: Mapped[str] = mapped_column(String(8), default="auto")  # auto | rule | manual
    # card_payment | self | cash_withdrawal | emi_conversion | emi_principal | ""
    transfer_type: Mapped[str] = mapped_column(String(20), default="")
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), index=True)
    # none | manual | rule | memory | seed | classifier | llm
    category_source: Mapped[str] = mapped_column(String(12), default="none")
    category_confidence: Mapped[float | None]
    notes: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(10))  # manual | import | sms
    provisional: Mapped[bool] = mapped_column(default=False)
    import_id: Mapped[int | None] = mapped_column(ForeignKey("imports.id"), index=True)
    emi_plan_id: Mapped[int | None] = mapped_column(index=True)
    # Identity as printed by the bank. Kept when you edit the row, so a later
    # overlapping statement is still recognised as a duplicate.
    fingerprint: Mapped[str] = mapped_column(String(64), default="", index=True)
    ref_key: Mapped[str] = mapped_column(String(120), default="", index=True)
    user_edited: Mapped[bool] = mapped_column(default=False)
    version: Mapped[int] = mapped_column(default=1)
    deleted_at: Mapped[datetime | None] = mapped_column(index=True)
    deleted_reason: Mapped[str] = mapped_column(String(10), default="")  # user | revert | merged
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    account: Mapped[Account] = relationship()
    category: Mapped[Category | None] = relationship()
    splits: Mapped[list[Split]] = relationship(cascade="all, delete-orphan", order_by=Split.id)
    tags: Mapped[list[Tag]] = relationship(secondary="transaction_tags", order_by=Tag.name)
    tag_links: Mapped[list[TransactionTag]] = relationship(viewonly=True)

    @property
    def signed(self) -> int:
        return self.amount if self.direction == "credit" else -self.amount


class TransferLink(Base):
    __tablename__ = "transfer_links"
    __table_args__ = (UniqueConstraint("from_txn_id", "to_txn_id"),)
    id: Mapped[int] = mapped_column(**PK)
    from_txn_id: Mapped[int] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"), index=True)
    to_txn_id: Mapped[int] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(20))    # card_payment | self
    status: Mapped[str] = mapped_column(String(10))  # auto | manual | rejected
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class CardStatement(Base):
    __tablename__ = "card_statements"
    id: Mapped[int] = mapped_column(**PK)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    import_id: Mapped[int | None] = mapped_column(ForeignKey("imports.id", ondelete="CASCADE"))
    period_start: Mapped[Date | None]
    period_end: Mapped[Date]
    due_date: Mapped[Date | None]
    previous_balance: Mapped[int | None]
    purchases: Mapped[int] = mapped_column(default=0)
    fees: Mapped[int] = mapped_column(default=0)
    credits: Mapped[int] = mapped_column(default=0)
    total_due: Mapped[int | None]
    minimum_due: Mapped[int | None]


class Allocation(Base):
    """Derived; rebuilt by reconcile.settlement. item_txn_id NULL = balance owed before tracking began."""
    __tablename__ = "settlement_allocations"
    id: Mapped[int] = mapped_column(**PK)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    source_txn_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"), index=True)
    item_txn_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"), index=True)
    amount: Mapped[int]


class Rule(Base):
    __tablename__ = "rules"
    id: Mapped[int] = mapped_column(**PK)
    name: Mapped[str] = mapped_column(String(100), default="")
    priority: Mapped[int] = mapped_column(default=100)
    enabled: Mapped[bool] = mapped_column(default=True)
    match_type: Mapped[str] = mapped_column(String(10))  # contains | regex | vpa | merchant
    pattern: Mapped[str] = mapped_column(String(200))
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    min_amount: Mapped[int | None]
    max_amount: Mapped[int | None]
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"))
    set_kind: Mapped[str | None] = mapped_column(String(12))
    tag_id: Mapped[int | None] = mapped_column(ForeignKey("tags.id", ondelete="SET NULL"))


class LlmJob(Base):
    __tablename__ = "llm_jobs"
    id: Mapped[int] = mapped_column(**PK)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(10), default="queued", index=True)  # queued | done | failed
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str] = mapped_column(String(300), default="")
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class SmsMessage(Base):
    __tablename__ = "sms_messages"
    id: Mapped[int] = mapped_column(**PK)
    dedupe_hash: Mapped[str] = mapped_column(String(64), unique=True)
    sender: Mapped[str] = mapped_column(String(40))
    text: Mapped[str] = mapped_column(Text)
    received_at: Mapped[datetime]  # local wall-clock time
    # transaction | declined | reminder | bill | review | ignored
    status: Mapped[str] = mapped_column(String(12))
    message: Mapped[str] = mapped_column(String(300), default="")
    parsed: Mapped[dict] = mapped_column(JSON, default=dict)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Budget(Base):
    __tablename__ = "budgets"
    id: Mapped[int] = mapped_column(**PK)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"), unique=True)
    monthly_limit: Mapped[int]


class RecurringSeries(Base):
    __tablename__ = "recurring_series"
    id: Mapped[int] = mapped_column(**PK)
    merchant_key: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    interval_days: Mapped[int]
    amount: Mapped[int]
    last_date: Mapped[Date]
    next_date: Mapped[Date]
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | ended | ignored


class EmiPlan(Base):
    __tablename__ = "emi_plans"
    id: Mapped[int] = mapped_column(**PK)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    description: Mapped[str] = mapped_column(String(200))
    principal: Mapped[int]
    months: Mapped[int | None]
    start_date: Mapped[Date]
    purchase_txn_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"))
    conversion_txn_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(10), default="manual")  # manual | auto


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(**PK)
    key: Mapped[str] = mapped_column(String(200), unique=True)  # makes each alert fire once
    type: Mapped[str] = mapped_column(String(30))
    severity: Mapped[str] = mapped_column(String(10), default="info")  # info | warning | critical
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(String(500), default="")
    merchant_key: Mapped[str] = mapped_column(String(120), default="")
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    delivered_at: Mapped[datetime | None]
    dismissed_at: Mapped[datetime | None]


class MutedMerchant(Base):
    __tablename__ = "muted_merchants"
    merchant_key: Mapped[str] = mapped_column(String(120), primary_key=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(**PK)
    entity: Mapped[str] = mapped_column(String(30))
    entity_id: Mapped[int]
    action: Mapped[str] = mapped_column(String(30))
    changes: Mapped[dict] = mapped_column(JSON, default=dict)
    at: Mapped[datetime] = mapped_column(default=utcnow)
    __table_args__ = (Index("ix_audit_entity", "entity", "entity_id"),)


class ApiToken(Base):
    __tablename__ = "api_tokens"
    id: Mapped[int] = mapped_column(**PK)
    name: Mapped[str] = mapped_column(String(60))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scope: Mapped[str] = mapped_column(String(10))  # full | sms
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    revoked_at: Mapped[datetime | None]


class UserSession(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    csrf: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime]


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_keys"
    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int]
    response: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
