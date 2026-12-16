# RECEIPT-03: request and response bodies of the receipt storage API.
# The owner, the organization and the audit users are never in a body: they
# come from the authorized actor. Merchant and notes are personal data and
# are never echoed in an error.

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, StrictInt

MAX_INT_VALUE = 2147483647


def format_money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


Money = Annotated[Decimal, PlainSerializer(format_money, return_type=str)]


class ReceiptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expense_date: date
    amount: Money
    category: str
    cost_class: str | None = None
    # A visit or a client, never both; with a visit the client comes from it
    visit_id: StrictInt | None = Field(default=None, gt=0, le=MAX_INT_VALUE)
    client_id: StrictInt | None = Field(default=None, gt=0, le=MAX_INT_VALUE)
    merchant: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=500)


class ReceiptCreateResponse(BaseModel):
    id: int
    created: bool


class ReceiptUpdate(BaseModel):
    # Only the sent fields change. null removes the cost class, the merchant
    # or the notes.
    model_config = ConfigDict(extra="forbid")

    expense_date: date | None = None
    amount: Decimal | None = None
    category: str | None = None
    cost_class: str | None = None
    merchant: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=500)


class ReceiptVisitLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visit_id: StrictInt = Field(gt=0, le=MAX_INT_VALUE)


class ReceiptClientLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: StrictInt | None = Field(gt=0, le=MAX_INT_VALUE)


class ReceiptResponse(BaseModel):
    id: int
    expense_date: date
    amount: Decimal
    category: str
    cost_class: str | None
    visit_id: int | None
    client_id: int | None
    has_file: bool
    merchant: str | None
    notes: str | None


class ReceiptPageKey(BaseModel):
    expense_date: date
    id: int


class ReceiptTotals(BaseModel):
    count: int
    sum: Money
    customer_sum: Money
    company_sum: Money


class ReceiptListResponse(BaseModel):
    items: list[ReceiptResponse]
    next_after: ReceiptPageKey | None
    totals: ReceiptTotals


class ReceiptFileResponse(BaseModel):
    has_file: bool


class ReceiptNotFoundResponse(BaseModel):
    detail: Literal["Receipt not found"]


class ReceiptFileNotFoundResponse(BaseModel):
    detail: Literal["Receipt file not found"]
