from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.constants import (
    AllocationLineStatus,
    BeneficiaryVerificationStatus,
    PayoutStatus,
)
from app.db.base import Base


# A user's payout destination registered with the provider.
# Full account numbers are never stored: Cashfree keeps them, we keep last 4 + a fingerprint.
class PayoutBeneficiary(Base):
    __tablename__ = "payout_beneficiaries"

    __table_args__ = (
        # One active payout destination per user
        Index(
            "uq_payout_beneficiaries_active_user",
            "user_id",
            unique=True,
            postgresql_where=Column("is_active").is_(True)
        ),
        # The same bank account / VPA cannot be active for two users
        Index(
            "uq_payout_beneficiaries_active_fingerprint",
            "instrument_fingerprint",
            unique=True,
            postgresql_where=Column("is_active").is_(True)
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    provider = Column(String(30), nullable=False)
    provider_beneficiary_id = Column(String(50), unique=True, nullable=False)

    beneficiary_name = Column(String(100), nullable=False)
    instrument_type = Column(String(10), nullable=False)
    account_last4 = Column(String(4))
    bank_ifsc = Column(String(11))
    vpa_masked = Column(String(255))
    instrument_fingerprint = Column(String(64), nullable=False)

    # Raw provider value (e.g. VERIFIED); None until the provider confirms creation
    provider_status = Column(String(30))
    verification_status = Column(
        String(20),
        default=BeneficiaryVerificationStatus.PENDING,
        nullable=False
    )
    failure_reason = Column(String(255))
    is_active = Column(Boolean, default=True, nullable=False)

    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )


# Immutable record of how a received payment is divided
class PaymentAllocation(Base):
    __tablename__ = "payment_allocations"

    __table_args__ = (
        CheckConstraint("gross_amount > 0", name="ck_allocation_gross_positive"),
        CheckConstraint("commission_amount >= 0", name="ck_allocation_commission"),
    )

    id = Column(Integer, primary_key=True, index=True)
    payment_reference = Column(String(100), unique=True, nullable=False)
    gross_amount = Column(Numeric(12, 2), nullable=False)
    currency = Column(String(3), default="INR", nullable=False)
    commission_amount = Column(Numeric(12, 2), nullable=False)
    rule_snapshot = Column(JSONB, nullable=False)
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)

    lines = relationship(
        "PaymentAllocationLine",
        back_populates="allocation",
        order_by="PaymentAllocationLine.id"
    )


class PaymentAllocationLine(Base):
    __tablename__ = "payment_allocation_lines"

    __table_args__ = (
        UniqueConstraint(
            "allocation_id", "recipient_user_id", name="uq_allocation_recipient"
        ),
        CheckConstraint("amount > 0", name="ck_allocation_line_positive"),
    )

    id = Column(Integer, primary_key=True, index=True)
    allocation_id = Column(
        Integer, ForeignKey("payment_allocations.id"), nullable=False, index=True
    )
    recipient_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount = Column(Numeric(12, 2), nullable=False)
    payout_status = Column(
        String(20), default=AllocationLineStatus.UNPAID, nullable=False
    )
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    allocation = relationship("PaymentAllocation", back_populates="lines")


class PayoutTransaction(Base):
    __tablename__ = "payout_transactions"

    __table_args__ = (
        # Each retry is a new attempt; two payouts for the same attempt are impossible
        UniqueConstraint(
            "allocation_line_id", "attempt", name="uq_payout_line_attempt"
        ),
        CheckConstraint("amount > 0", name="ck_payout_amount_positive"),
    )

    id = Column(Integer, primary_key=True, index=True)
    internal_transaction_id = Column(String(36), unique=True, nullable=False)

    provider = Column(String(30), nullable=False)
    # Our transfer_id sent to the provider, and the provider's own reference
    provider_transfer_id = Column(String(40), unique=True, nullable=False)
    provider_reference = Column(String(64), index=True)

    beneficiary_id = Column(
        Integer, ForeignKey("payout_beneficiaries.id"), nullable=False, index=True
    )
    allocation_line_id = Column(
        Integer, ForeignKey("payment_allocation_lines.id"), index=True
    )
    attempt = Column(Integer, default=1, nullable=False)

    amount = Column(Numeric(12, 2), nullable=False)
    currency = Column(String(3), default="INR", nullable=False)
    transfer_mode = Column(String(20))

    status = Column(String(20), default=PayoutStatus.INITIATED, nullable=False, index=True)
    provider_status = Column(String(30))
    provider_status_code = Column(String(60))
    failure_reason = Column(String(255))
    utr = Column(String(64))
    # Set when the provider's answer was lost (timeout / 5xx); never retry until resolved
    needs_reconciliation = Column(Boolean, default=False, nullable=False)
    provider_response = Column(JSONB)

    initiated_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    beneficiary = relationship("PayoutBeneficiary")
    allocation_line = relationship("PaymentAllocationLine")


class PayoutStatusHistory(Base):
    __tablename__ = "payout_status_history"

    id = Column(Integer, primary_key=True, index=True)
    payout_id = Column(
        Integer, ForeignKey("payout_transactions.id"), nullable=False, index=True
    )
    from_status = Column(String(20))
    to_status = Column(String(20), nullable=False)
    provider_status = Column(String(30))
    provider_status_code = Column(String(60))
    # api | poll | webhook
    source = Column(String(20), nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)


class WebhookEvent(Base):
    __tablename__ = "webhook_events"

    id = Column(Integer, primary_key=True, index=True)
    provider = Column(String(30), nullable=False)
    # Providers send no event id, so the SHA-256 of the raw body identifies a delivery
    dedupe_key = Column(String(64), unique=True, nullable=False)
    event_type = Column(String(60))
    provider_transfer_id = Column(String(40), index=True)
    payload = Column(JSONB)
    processing_status = Column(String(20), nullable=False)
    error = Column(Text)
    received_at = Column(DateTime, server_default=func.now(), nullable=False)
    processed_at = Column(DateTime)
