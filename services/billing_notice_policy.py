"""Evaluación sin escrituras de avisos y decisiones financieras."""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

ARGENTINA = ZoneInfo("America/Argentina/Buenos_Aires")
INVALID_POLICY = "Política inválida"


@dataclass(frozen=True)
class NoticePolicy:
    offsets: tuple[int, ...] = (-5, 0, 3, 7)
    grace_days: int = 7
    suspend_automatically: bool = False
    reactivate_automatically: bool = False
    version: int = 1

    def __post_init__(self) -> None:
        if not 0 <= self.grace_days <= 365 or self.version < 1:
            raise ValueError(INVALID_POLICY)
        if not self.offsets or len(set(self.offsets)) != len(self.offsets):
            raise ValueError(INVALID_POLICY)
        if any(abs(offset) > 365 for offset in self.offsets):
            raise ValueError(INVALID_POLICY)


@dataclass(frozen=True)
class Obligation:
    charge_id: int
    due_at: datetime
    outstanding_cents: int


@dataclass(frozen=True)
class ExceptionRule:
    starts_at: datetime
    ends_at: datetime | None = None
    charge_id: int | None = None
    protect_suspension: bool = True
    suppress_notices: bool = False
    extended_due_at: datetime | None = None


@dataclass(frozen=True)
class NoticeCandidate:
    charge_id: int
    offset: int
    due_at: datetime
    scheduled_at: datetime
    policy_version: int


@dataclass(frozen=True)
class Decision:
    notices: tuple[NoticeCandidate, ...]
    suspend: bool
    reactivate: bool
    reason: str


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Se requiere fecha con zona horaria")
    return value.astimezone(UTC)


def _active(rule: ExceptionRule, now: datetime) -> bool:
    return _utc(rule.starts_at) <= now and (rule.ends_at is None or now < _utc(rule.ends_at))


def _scheduled(due: datetime, offset: int) -> datetime:
    day = _utc(due).astimezone(ARGENTINA).date() + timedelta(days=offset)
    return datetime.combine(day, time(9), ARGENTINA).astimezone(UTC)


def _evaluate_obligation(
    obligation: Obligation, active: tuple[ExceptionRule, ...], policy: NoticePolicy, now: datetime
) -> tuple[list[NoticeCandidate], bool]:
    applicable = tuple(r for r in active if r.charge_id in (None, obligation.charge_id))
    extensions = [r.extended_due_at for r in applicable if r.extended_due_at is not None]
    due = max(_utc(d) for d in (obligation.due_at, *extensions))
    notices = []
    if not any(r.suppress_notices for r in applicable):
        notices = [
            NoticeCandidate(
                obligation.charge_id, offset, due, _scheduled(due, offset), policy.version
            )
            for offset in policy.offsets
        ]
    protected = any(r.protect_suspension and r.extended_due_at is None for r in applicable)
    return notices, not protected and now >= due + timedelta(days=policy.grace_days)


def evaluate(
    obligations: tuple[Obligation, ...],
    rules: tuple[ExceptionRule, ...],
    policy: NoticePolicy,
    now: datetime,
    *,
    financial_data_complete: bool,
    pending_payment: bool,
    financial_suspension: bool,
    administrative_restriction: bool,
) -> Decision:
    """Propone acciones. El coordinador debe revalidarlas bajo bloqueo."""
    instant = _utc(now)
    if not financial_data_complete:
        return Decision((), False, False, "financial_data_unknown")
    active = tuple(rule for rule in rules if _active(rule, instant))
    notices: list[NoticeCandidate] = []
    suspendable = False
    outstanding = False
    for obligation in obligations:
        if obligation.outstanding_cents <= 0:
            continue
        outstanding = True
        candidates, eligible = _evaluate_obligation(obligation, active, policy, instant)
        notices.extend(candidates)
        suspendable = suspendable or eligible
    if pending_payment:
        return Decision(tuple(notices), False, False, "payment_pending")
    if administrative_restriction:
        return Decision(tuple(notices), False, False, "administrative_restriction")
    suspend = policy.suspend_automatically and suspendable and not financial_suspension
    reactivate = policy.reactivate_automatically and financial_suspension and not outstanding
    reason = "no_action"
    if suspend:
        reason = "suspend"
    elif reactivate:
        reason = "reactivate"
    return Decision(tuple(notices), suspend, reactivate, reason)
