from decimal import Decimal
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class ModelCall(Input):
    kind: Literal['chat', 'summary']
    work_ref: str = Field(pattern=r'^[A-Za-z0-9._:-]{1,200}$')
    request_ref: str | None = Field(default=None, pattern=r'^[A-Za-z0-9._:-]{1,200}$')
    messages: list[dict[str, Any]] = Field(min_length=1)
    max_tokens: int = Field(gt=0, strict=True)
    tools: list[dict[str, Any]] | None = None
    tool_choice: str | dict[str, Any] | None = None
    temperature: float | None = None
    top_p: float | None = None
    response_format: dict[str, Any] | None = None
    stop: str | list[str] | None = None


class CallResult(BaseModel):
    call_id: int
    route: str
    fallback_used: Literal[False]
    attempts: list[dict[str, Any]]
    message: dict[str, Any]
    finish_reason: str | None
    usage: dict[str, Any]
    cost_usd: float | None


class QuoteResult(BaseModel):
    quotes: list[dict[str, Any]]
    allowance: dict[str, Any]


class Funding(BaseModel):
    envelope: dict[str, Any] | None


class Envelope(Input):
    max_usd: Decimal = Field(ge=0, max_digits=14, decimal_places=6)
    max_attempts: int = Field(ge=0, strict=True)
    max_tool_executions: int = Field(ge=0, strict=True)
    minutes: int = Field(gt=0, strict=True)
    reason: str = Field(min_length=1, pattern=r'\S')


class NoticeAmount(Input):
    notice_usd: Decimal = Field(ge=0, max_digits=14, decimal_places=6)


class Stop(Input):
    operation: str = Field(min_length=1, pattern=r'\S')
    reason: str = Field(min_length=1, pattern=r'\S')


class WitnessDisclosure(Input):
    kind: str = Field(min_length=1, max_length=255, pattern=r'^[^\x00-\x1f\x7f]+$')
    record_id: str = Field(min_length=1, max_length=255, pattern=r'^[^\x00-\x1f\x7f]+$')


class WitnessRecord(BaseModel):
    kind: str
    record_id: str
    commit_hash: str


class WitnessRecords(BaseModel):
    records: list[WitnessRecord]


class Health(BaseModel):
    status: Literal['alive']


class Pointer(BaseModel):
    id: int
    being: str
    side: str
    route: str
    fallbacks: list[str]
    set_by: str
    reason: str
    set_at: str


class Pointers(BaseModel):
    being: str
    pointers: dict[str, Pointer]
    analyses: dict[str, dict[str, Pointer]]
    how_to_change: str


class SpendSide(BaseModel):
    today_usd: float
    calls_today: int
    last_hour_usd: float
    ever_usd: float


class Spend(BaseModel):
    being: str
    sides: dict[str, SpendSide]
    today_usd: float
    last_hour_usd: float
    all_beings_today_usd: float
    last_refused_for_credit: str | None
    text: str


class MemoryScope(Input):
    room_id: str | None = Field(default=None, pattern=r'^!.+')
    thread: str | None = Field(default=None, pattern=r'^\$.+')
    sender: str | None = Field(default=None, pattern=r'^@.+')


class MemorySearch(Input):
    query: str = Field(min_length=1, pattern=r'\S')
    count: int = Field(gt=0, strict=True)
    scope: MemoryScope
    operation: str = Field(pattern=r'^[A-Za-z0-9._:-]{1,200}$')
    work_ref: str = Field(pattern=r'^work:[1-9][0-9]*$')


class MemoryTool(Input):
    # Query-only requests retain their existing meaning-search contract.
    mode: Literal['meaning', 'literal', 'span'] = 'meaning'
    query: str | None = None
    count: int = Field(gt=0, strict=True)
    scope: MemoryScope
    before: str | None = None
    event_id: str | None = Field(default=None, pattern=r'^\$.+')
    summary_id: int | None = Field(default=None, gt=0, strict=True)
    operation: str = Field(pattern=r'^[A-Za-z0-9._:-]{1,200}$')
    work_ref: str = Field(pattern=r'^work:[1-9][0-9]*$')


class MemoryResult(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    identity: str = Field(alias='as')
    query: str
    scope: dict[str, Any]
    rooms: dict[str, str]
    found: list[dict[str, Any]]
    indexed: int


class ExactMemoryResult(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    identity: str = Field(alias='as')
    rooms: dict[str, None]


class LiteralMemoryResult(ExactMemoryResult):
    mode: Literal['literal']
    scope: dict[str, Any]
    query: str
    matching: Literal['case-sensitive literal substring']
    matches: list[dict[str, Any]]
    scanned_messages: int
    earlier: str | None
    exhausted: bool
    page_limit: int


class SpanMemoryResult(ExactMemoryResult):
    mode: Literal['span']
    found: list[dict[str, Any]]
    earlier: str | None = None


class SummaryMemoryResult(ExactMemoryResult):
    mode: Literal['span']
    scope: str
    summary: dict[str, Any]
    sources: list[dict[str, Any]]


MemoryToolResult = MemoryResult | LiteralMemoryResult | SpanMemoryResult | SummaryMemoryResult


class ContextResult(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    identity: str = Field(alias='as')
    work_id: int
    situation: dict[str, Any]


class ContextAccess(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    identity: str = Field(alias='as')
    room_id: str


class OutsideIdentity(BaseModel):
    kind: Literal['outside']
    issuer: str
    subject: str
    being: str


class BirthOutside(Input):
    issuer: str
    subject: str


class BirthOrigin(Input):
    room_id: str
    event_id: str
    sender: str
    origin_server_ts: int
    content_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')


class BirthReceipt(Input):
    being: str
    parent: str
    state: Literal['registered']
    inside: str
    outside: str
    room: str
    parent_room: str
    # Births recorded before run modes carry none; they remain unstarted history.
    run_mode: Literal['always'] | None = None
    actor: str
    provenance: BirthOrigin
    outside_identity: BirthOutside
