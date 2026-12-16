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


class InstrumentType:
    BANK = "bank"
    UPI = "upi"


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
