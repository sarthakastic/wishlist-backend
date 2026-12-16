"""Provider-independent division of a received payment between recipients and the platform.

All arithmetic is done in integer paise, so the parts always add up exactly.
"""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import PaymentAllocation, PaymentAllocationLine, User
from app.schemas import AllocationCreate, AllocationRecipient

PAISE_PER_RUPEE = 100


class AllocationError(ValueError):
    pass


@dataclass(frozen=True)
class AllocationResult:
    gross_amount: Decimal
    commission_amount: Decimal
    # (recipient_user_id, amount) in request order
    lines: list[tuple[int, Decimal]]
    rule: dict


def to_paise(amount: Decimal) -> int:
    paise = amount * PAISE_PER_RUPEE
    if paise != paise.to_integral_value():
        raise AllocationError("Amounts can have at most 2 decimal places")
    return int(paise)


def to_rupees(paise: int) -> Decimal:
    return (Decimal(paise) / PAISE_PER_RUPEE).quantize(Decimal("0.01"))


def calculate_allocation(
    gross_amount: Decimal,
    recipients: list[AllocationRecipient],
    commission_percent: Decimal | None = None
) -> AllocationResult:
    gross = to_paise(gross_amount)
    if gross <= 0:
        raise AllocationError("Payment amount must be positive")

    if all(r.amount is not None for r in recipients):
        shares = [to_paise(r.amount) for r in recipients]
        commission = gross - sum(shares)
        if commission < 0:
            raise AllocationError("Recipient amounts add up to more than the payment")
        rule = {"mode": "amounts"}

    else:
        percent = (
            settings.PLATFORM_COMMISSION_PERCENT
            if commission_percent is None else commission_percent
        )
        if not Decimal(0) <= percent <= Decimal(100):
            raise AllocationError("Commission percent must be between 0 and 100")

        commission = int(
            (Decimal(gross) * percent / 100).to_integral_value(rounding=ROUND_HALF_UP)
        )
        shares = _split_by_weight(
            gross - commission, [r.weight for r in recipients]
        )
        rule = {
            "mode": "weights",
            "commission_percent": str(percent),
            "weights": {str(r.user_id): str(r.weight) for r in recipients},
        }

    if any(share <= 0 for share in shares):
        raise AllocationError("Every recipient must receive more than zero")
    # Invariant: nothing is created or lost
    if sum(shares) + commission != gross:
        raise AllocationError("Allocation does not add up")

    return AllocationResult(
        gross_amount=to_rupees(gross),
        commission_amount=to_rupees(commission),
        lines=[(r.user_id, to_rupees(s)) for r, s in zip(recipients, shares)],
        rule=rule
    )


def _split_by_weight(total: int, weights: list[Decimal]) -> list[int]:
    """Largest-remainder split: floor every share, then hand the leftover paise
    to the largest fractional parts (earlier recipients win ties)."""
    weight_sum = sum(weights)
    exact = [Decimal(total) * w / weight_sum for w in weights]
    shares = [int(x) for x in exact]
    leftover = total - sum(shares)

    by_remainder = sorted(
        range(len(weights)), key=lambda i: (-(exact[i] - shares[i]), i)
    )
    for i in by_remainder[:leftover]:
        shares[i] += 1

    return shares


def serialize_allocation(allocation: PaymentAllocation) -> dict:
    return {
        "id": allocation.id,
        "payment_reference": allocation.payment_reference,
        "gross_amount": allocation.gross_amount,
        "currency": allocation.currency,
        "commission_amount": allocation.commission_amount,
        "rule": allocation.rule_snapshot,
        "created_by_user_id": allocation.created_by_user_id,
        "created_at": allocation.created_at,
        "lines": [
            {
                "id": line.id,
                "recipient_user_id": line.recipient_user_id,
                "amount": line.amount,
                "payout_status": line.payout_status
            }
            for line in allocation.lines
        ]
    }


def create_allocation(
    data: AllocationCreate,
    admin: User,
    db: Session
) -> PaymentAllocation:
    recipient_ids = [r.user_id for r in data.recipients]
    found = {
        user_id for (user_id,) in
        db.query(User.id).filter(User.id.in_(recipient_ids)).all()
    }
    missing = [user_id for user_id in recipient_ids if user_id not in found]
    if missing:
        raise HTTPException(
            status_code=404,
            detail=f"Users not found: {missing}"
        )

    if db.query(PaymentAllocation).filter(
        PaymentAllocation.payment_reference == data.payment_reference
    ).first():
        raise HTTPException(
            status_code=409,
            detail="This payment has already been allocated"
        )

    try:
        result = calculate_allocation(
            data.gross_amount, data.recipients, data.commission_percent
        )
    except AllocationError as error:
        raise HTTPException(status_code=422, detail=str(error))

    allocation = PaymentAllocation(
        payment_reference=data.payment_reference,
        gross_amount=result.gross_amount,
        currency=data.currency,
        commission_amount=result.commission_amount,
        rule_snapshot=result.rule,
        created_by_user_id=admin.id
    )
    allocation.lines = [
        PaymentAllocationLine(recipient_user_id=user_id, amount=amount)
        for user_id, amount in result.lines
    ]

    db.add(allocation)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This payment has already been allocated"
        )

    db.refresh(allocation)
    return allocation


def get_allocation(allocation_id: int, db: Session) -> PaymentAllocation:
    allocation = db.query(PaymentAllocation).filter(
        PaymentAllocation.id == allocation_id
    ).first()

    if not allocation:
        raise HTTPException(
            status_code=404,
            detail="Allocation not found"
        )

    return allocation
