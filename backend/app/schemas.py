"""Request bodies. Amounts arrive in rupees ("1234.50") and become paise here."""
from datetime import date as Date
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from .config import get_settings
from .ingest.normalize import rupees, to_paise


def _positive(v: Any) -> int:
    p = to_paise(v)
    if p <= 0:
        raise ValueError("must be greater than zero")
    return p


Rupees = Annotated[int, BeforeValidator(_positive), Field(json_schema_extra={"type": "string", "example": "1234.50"})]
Direction = Literal["debit", "credit"]
Kind = Literal["expense", "income", "transfer", "refund", "investment"]
TransferType = Literal["", "card_payment", "self", "cash_withdrawal", "emi_conversion", "emi_principal"]
Text = Annotated[str, Field(max_length=1000)]


CategoryIds = Annotated[list[int], Field(max_length=10, description="Several categories share the amount evenly")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TxnIn(Body):
    account_id: int
    date: Date
    amount: Rupees
    direction: Direction = "debit"
    narration: Text = ""
    merchant: str | None = Field(None, max_length=120)
    ref: str = Field("", max_length=60)
    kind: Kind | None = None
    transfer_type: TransferType | None = None
    category_id: int | None = None
    category_ids: CategoryIds | None = None
    notes: Text = ""
    tags: list[Annotated[str, Field(max_length=60)]] = []


class BulkIn(Body):
    transactions: list[dict] = Field(min_length=1, max_length=5000)
    mode: Literal["atomic", "partial"] = "atomic"
    dry_run: bool = False
    on_duplicate: Literal["skip", "create"] = "skip"


class TxnPatch(Body):
    version: int | None = Field(None, description="Version you loaded; a stale one returns 409")
    account_id: int | None = None
    date: Date | None = None
    amount: Rupees | None = None
    direction: Direction | None = None
    narration: Text | None = None
    merchant: str | None = Field(None, max_length=120)
    kind: Kind | None = None
    transfer_type: TransferType | None = None
    category_id: int | None = None
    category_ids: CategoryIds | None = None
    notes: Text | None = None
    tags: list[Annotated[str, Field(max_length=60)]] | None = None
    emi_plan_id: int | None = None

    def changes(self) -> dict:
        nullable = {"category_id", "emi_plan_id"}
        return {k: v for k, v in self.model_dump(exclude_unset=True, exclude={"version"}).items() if v is not None or k in nullable}


class Filter(Body):
    account_id: int | None = None
    category_id: int | None = Field(None, description="0 = uncategorized")
    kind: Kind | None = None
    direction: Direction | None = None
    tag_id: int | None = None
    import_id: int | None = None
    source: Literal["manual", "import", "sms"] | None = None
    category_source: str | None = None
    provisional: bool | None = None
    merchant_key: str | None = None
    start: Date | None = None
    end: Date | None = None
    min_amount: Rupees | None = None
    max_amount: Rupees | None = None
    q: str | None = Field(None, max_length=200)
    deleted: bool = False
    needs_review: bool = Field(False, description="Uncategorized, or less certain than REVIEW_BELOW")


class Selection(Body):
    ids: list[int] | None = Field(None, max_length=5000)
    filter: Filter | None = None

    @model_validator(mode="after")
    def one_of(self):
        if (self.ids is None) == (self.filter is None):
            raise ValueError("give either ids or filter")
        if self.filter is not None and not self.filter.model_dump(exclude_defaults=True):
            raise ValueError("an empty filter would select everything")
        return self


class BulkSet(Body):
    category_id: int | None = None
    category_ids: CategoryIds | None = None
    kind: Kind | None = None
    notes: Text | None = None
    merchant: str | None = Field(None, max_length=120)
    account_id: int | None = None


class BulkPatch(Selection):
    set: BulkSet = BulkSet()
    add_tags: list[str] = []
    remove_tags: list[str] = []


class SplitIn(Body):
    category_id: int | None
    amount: Rupees
    note: str = Field("", max_length=200)


class SplitsIn(Body):
    splits: list[SplitIn] = Field(max_length=50)


class MergeIn(Body):
    duplicate_id: int = Field(description="Removed; this transaction keeps its tags and fills in missing details")


class RowPatch(Body):
    date: Date | None = None
    amount: Rupees | None = None
    direction: Direction | None = None
    narration: Text | None = None
    ref: str | None = Field(None, max_length=60)
    decision: Literal["import", "duplicate", "merge", "skip"] | None = None
    merge_into: int | None = None


class Columns(Body):
    date: int
    narration: int
    debit: int | None = None
    credit: int | None = None
    amount: int | None = None
    drcr: int | None = None
    ref: int | None = None
    balance: int | None = None


class MappingIn(Body):
    sheet: int = 0
    header_row: int = Field(ge=-1, description="0-based; -1 if there is no header")
    columns: Columns
    date_format: str | None = Field(None, examples=["%d/%m/%Y"])
    sign: Literal["debit_positive", "credit_positive"] | None = None
    save_as: str | None = Field(None, max_length=100)

    def mapping(self) -> dict:
        d = self.model_dump(exclude={"save_as"}, exclude_none=True)
        return d


class AccountIn(Body):
    name: str = Field(min_length=1, max_length=100)
    type: Literal["bank", "card", "cash"]
    institution: str = Field("", max_length=50)
    last4: str = Field("", pattern=r"^\d{0,6}$")
    pdf_password: str | None = Field(None, max_length=100, description="Stored encrypted, never returned. Empty string clears it.")
    archived: bool = False


class CategoryIn(Body):
    name: str = Field(min_length=1, max_length=80)
    type: Literal["expense", "income", "investment"] = "expense"
    parent_id: int | None = None


class RuleIn(Body):
    name: str = Field("", max_length=100)
    priority: int = 100
    enabled: bool = True
    match_type: Literal["contains", "regex", "vpa", "merchant"] = "contains"
    pattern: str = Field(min_length=2, max_length=200)
    account_id: int | None = None
    min_amount: Rupees | None = None
    max_amount: Rupees | None = None
    category_id: int | None = None
    set_kind: Kind | None = None
    tag_id: int | None = None

    @model_validator(mode="after")
    def valid(self):
        import re
        if self.match_type == "regex":
            try:
                re.compile(self.pattern)
            except re.error as e:
                raise ValueError(f"invalid regex: {e}") from None
            if re.search(r"\([^)]*[+*][^)]*\)[+*{]", self.pattern):
                raise ValueError("nested repeats can hang; simplify the regex")
        if self.category_id is None and self.set_kind is None and self.tag_id is None:
            raise ValueError("a rule must set a category, kind or tag")
        return self


class ProfileIn(Body):
    name: str = Field(min_length=1, max_length=100)


class TagIn(Body):
    name: str = Field(min_length=1, max_length=60)


class BudgetIn(Body):
    category_id: int
    monthly_limit: Rupees


class EmiIn(Body):
    account_id: int
    description: str = Field(min_length=1, max_length=200)
    principal: Rupees
    months: int | None = Field(None, ge=1, le=120)
    start_date: Date
    purchase_txn_id: int | None = None
    conversion_txn_id: int | None = None


class TransferIn(Body):
    from_transaction_id: int
    to_transaction_id: int


class SmsIn(Body):
    sender: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=2000)
    received_at: datetime | int | float | str = Field(description="ISO time, or Unix seconds/milliseconds (Tasker's %TIMES)")


class SmsBatch(Body):
    messages: list[SmsIn] = Field(min_length=1, max_length=500)


class SmsResolve(Body):
    action: Literal["create", "ignore"]
    account_id: int | None = None
    date: Date | None = None
    amount: Rupees | None = None
    direction: Direction | None = None
    merchant: str | None = Field(None, max_length=120)


class LoginIn(Body):
    password: str = Field(max_length=200)


class TokenIn(Body):
    name: str = Field(min_length=1, max_length=60)
    scope: Literal["full", "sms"]


class DismissIn(Body):
    mute_merchant: bool = False


class RecurringPatch(Body):
    status: Literal["active", "ignored"]


class CommitIn(Body):
    accept_mismatch: bool = False


class RevertIn(Body):
    force: bool = False


def confidence(t) -> float | None:
    """The weakest link: how sure we are of the category and of every tag. None where no category applies."""
    if t.kind == "transfer":
        return min((x.confidence for x in t.tag_links), default=None)
    own = 1.0 if t.splits else (t.category_confidence or 0.0) if t.category_id else 0.0
    return min([own, *(x.confidence for x in t.tag_links)])


def txn_out(t) -> dict:
    sure = confidence(t)
    return dict(
        confidence=sure, needs_review=sure is not None and sure < get_settings().review_below,
        tag_details=[dict(name=x.tag.name, source=x.source, confidence=x.confidence) for x in sorted(t.tag_links, key=lambda x: x.tag.name)],
        id=t.id, account_id=t.account_id, date=t.date, amount=rupees(t.amount), amount_paise=t.amount, direction=t.direction,
        narration=t.narration, merchant=t.merchant, merchant_key=t.merchant_key, vpa=t.vpa, ref=t.ref, kind=t.kind,
        transfer_type=t.transfer_type, category_id=t.category_id, category_source=t.category_source,
        category_confidence=t.category_confidence, notes=t.notes, source=t.source, provisional=t.provisional,
        import_id=t.import_id, emi_plan_id=t.emi_plan_id, version=t.version, deleted=t.deleted_at is not None,
        tags=[x.name for x in t.tags],
        splits=[dict(category_id=s.category_id, amount=rupees(s.amount), amount_paise=s.amount, note=s.note) for s in t.splits])
