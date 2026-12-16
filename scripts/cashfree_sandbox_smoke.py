"""Sandbox smoke test for the Cashfree Payouts V2 integration.

Uses Cashfree's published test bank details and refuses to run unless
CASHFREE_ENV=TEST, so it can never move real money. It does not touch the database.

    venv/bin/python -m scripts.cashfree_sandbox_smoke            # beneficiary only
    venv/bin/python -m scripts.cashfree_sandbox_smoke --transfer # also a 1.00 INR test transfer

Test data: https://www.cashfree.com/docs/payouts/payouts/integrations/data-to-test
"""
import argparse
import secrets
import sys
import time
from decimal import Decimal

from app.core.config import settings
from app.integrations.cashfree import build_cashfree_provider
from app.integrations.payout_provider import BeneficiaryInput, ProviderError, TransferInput

# "Success" row of Cashfree's Payouts test data
TEST_ACCOUNT = "026291800001191"
TEST_IFSC = "YESB0000262"


def step(label: str, func):
    try:
        result = func()
    except ProviderError as error:
        print(f"FAIL {label}: http={error.http_status} code={error.code} "
              f"unknown_outcome={error.outcome_unknown}")
        return None
    print(f"OK   {label}: {result}")
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--transfer", action="store_true", help="send a 1.00 INR sandbox transfer")
    args = parser.parse_args()

    if settings.CASHFREE_ENV != "TEST":
        print("Refusing to run: CASHFREE_ENV must be TEST")
        return 2

    provider = build_cashfree_provider()
    suffix = secrets.token_hex(4)
    beneficiary_id = f"wsh_smoke_{suffix}"

    try:
        created = step("create beneficiary", lambda: provider.create_beneficiary(BeneficiaryInput(
            beneficiary_id=beneficiary_id,
            name="Wisho Sandbox Test",
            bank_account_number=TEST_ACCOUNT,
            bank_ifsc=TEST_IFSC,
            email="sandbox@example.com"
        )))
        if created is None:
            # Already registered under another id from an earlier run: reuse it
            created = step("find existing beneficiary by bank", lambda: provider.find_beneficiary_by_bank(
                TEST_ACCOUNT, TEST_IFSC
            ))
            if created is None:
                return 1
            beneficiary_id = created.beneficiary_id

        step("get beneficiary", lambda: provider.get_beneficiary(beneficiary_id))

        if args.transfer:
            transfer_id = f"wsh_smoke_{suffix}"
            sent = step("initiate 1.00 INR transfer", lambda: provider.initiate_transfer(TransferInput(
                transfer_id=transfer_id,
                beneficiary_id=beneficiary_id,
                amount=Decimal("1.00"),
                remarks="Wisho sandbox test"
            )))
            for _ in range(5):
                time.sleep(3)
                status = step("transfer status", lambda: provider.get_transfer(transfer_id))
                if sent is None or (status and status.status not in ("INITIATED", "PENDING")):
                    break

        if created.beneficiary_id.startswith("wsh_smoke_"):
            step("remove beneficiary", lambda: provider.remove_beneficiary(beneficiary_id))
    finally:
        provider.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
