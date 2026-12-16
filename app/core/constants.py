# Plain string constants (not Enum) so values are stored in the DB unchanged


class WorkspaceRole:
    OWNER = "owner"
    EDITOR = "editor"
    VIEWER = "viewer"


class WorkspaceVisibility:
    PUBLIC = "public"
    PRIVATE = "private"


class ItemStatus:
    PENDING = "pending"
    FINISHED = "finished"


class BeneficiaryVerificationStatus:
    PENDING = "pending"
    VERIFIED = "verified"
    FAILED = "failed"
    REMOVED = "removed"


class InstrumentType:
    BANK = "bank"
    UPI = "upi"


# Internal payout states; provider statuses are mapped onto these
class PayoutStatus:
    INITIATED = "INITIATED"
    PENDING = "PENDING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    REVERSED = "REVERSED"

    IN_FLIGHT = (INITIATED, PENDING)
    RETRYABLE = (FAILED, REVERSED)


class AllocationLineStatus:
    UNPAID = "unpaid"
    IN_PROGRESS = "in_progress"
    PAID = "paid"
    FAILED = "failed"


class WebhookProcessingStatus:
    PROCESSED = "processed"
    IGNORED = "ignored"
    FAILED = "failed"


# Wisher's Easy Split vendor ("receiving account"), mapped from Cashfree's vendor status
class ReceivingAccountStatus:
    PENDING = "pending"
    ACTIVE = "active"
    FAILED = "failed"


class ContributionStatus:
    # Order created, waiting for the contributor to pay
    CREATED = "CREATED"
    PAID = "PAID"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
