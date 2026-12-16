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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from app.core.constants import ContributionStatus, ReceivingAccountStatus
from app.db.base import Base


# A wisher's Easy Split vendor: where Cashfree settles their share of contributions.
# Full account numbers and PAN are never stored; Cashfree keeps them, we keep masked parts.
class ReceivingAccount(Base):
    __tablename__ = "receiving_accounts"

    __table_args__ = (
        # One active receiving account per user
        Index(
            "uq_receiving_accounts_active_user",
            "user_id",
            unique=True,
            postgresql_where=Column("is_active").is_(True)
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    provider = Column(String(30), nullable=False)
    vendor_id = Column(String(50), unique=True, nullable=False)

    account_holder = Column(String(100), nullable=False)
    instrument_type = Column(String(10), nullable=False)
    account_last4 = Column(String(4))
    bank_ifsc = Column(String(11))
    vpa_masked = Column(String(255))
    pan_last4 = Column(String(4), nullable=False)

    status = Column(
        String(20),
        default=ReceivingAccountStatus.PENDING,
        server_default=ReceivingAccountStatus.PENDING,
        nullable=False
    )
    # Raw provider status (IN_BANK_VALIDATION, ACTIVE, ...); NULL until the provider confirms
    provider_status = Column(String(40))
    status_reason = Column(Text)

    is_active = Column(Boolean, default=True, server_default="true", nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)
    removed_at = Column(DateTime)


# One contributor paying towards one wish. The money goes through a Cashfree PG order
# whose split sends recipient_amount to the wisher's vendor account.
class Contribution(Base):
    __tablename__ = "contributions"

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_contributions_amount_positive"),
        CheckConstraint(
            "recipient_amount + commission_amount = amount",
            name="ck_contributions_split_adds_up"
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    # Kept (as NULL) if the wish or wishlist is deleted: payment records must survive
    item_id = Column(Integer, ForeignKey("items.id", ondelete="SET NULL"), index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="SET NULL"), index=True)
    item_name = Column(String(255), nullable=False)

    contributor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    recipient_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    receiving_account_id = Column(Integer, ForeignKey("receiving_accounts.id"), nullable=False)
    vendor_id = Column(String(50), nullable=False)

    amount = Column(Numeric(12, 2), nullable=False)
    commission_amount = Column(Numeric(12, 2), nullable=False)
    recipient_amount = Column(Numeric(12, 2), nullable=False)
    currency = Column(String(3), default="INR", server_default="INR", nullable=False)

    message = Column(String(280))
    is_anonymous = Column(Boolean, default=False, server_default="false", nullable=False)

    provider = Column(String(30), nullable=False)
    order_id = Column(String(50), unique=True, nullable=False)
    cf_order_id = Column(String(40))
    # Short-lived and order-scoped (not a credential); lets the contributor reopen checkout
    payment_session_id = Column(Text)
    order_expires_at = Column(DateTime(timezone=True), nullable=False)

    status = Column(
        String(20),
        default=ContributionStatus.CREATED,
        server_default=ContributionStatus.CREATED,
        nullable=False,
        index=True
    )
    cf_payment_id = Column(String(40))
    payment_group = Column(String(30))
    bank_reference = Column(String(60))
    failure_reason = Column(Text)
    # Order creation timed out: the order may or may not exist at the provider
    needs_reconciliation = Column(Boolean, default=False, server_default="false", nullable=False)
    # Latest provider order payload, redacted
    provider_response = Column(JSONB)

    paid_at = Column(DateTime)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)
