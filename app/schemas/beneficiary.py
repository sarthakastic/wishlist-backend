from pydantic import BaseModel, ConfigDict, Field, model_validator

# Limits follow Cashfree's Create Beneficiary V2 rules
NAME_PATTERN = r"^[A-Za-z][A-Za-z ]*$"
ACCOUNT_NUMBER_PATTERN = r"^[0-9A-Za-z]{9,18}$"
IFSC_PATTERN = r"^[A-Za-z]{4}0[A-Za-z0-9]{6}$"
VPA_PATTERN = r"^[A-Za-z0-9._-]{2,}@[A-Za-z0-9.]{2,}$"
PHONE_PATTERN = r"^[6-9][0-9]{9}$"


class BeneficiaryCreate(BaseModel):
    """Either a bank account (number + IFSC) or a UPI VPA, not both."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=100, pattern=NAME_PATTERN)
    bank_account_number: str | None = Field(default=None, pattern=ACCOUNT_NUMBER_PATTERN)
    bank_ifsc: str | None = Field(default=None, pattern=IFSC_PATTERN)
    vpa: str | None = Field(default=None, max_length=100, pattern=VPA_PATTERN)
    # 10-digit Indian mobile number, without +91
    phone: str | None = Field(default=None, pattern=PHONE_PATTERN)

    @model_validator(mode="after")
    def one_instrument(self):
        has_bank = bool(self.bank_account_number or self.bank_ifsc)

        if has_bank and self.vpa:
            raise ValueError("Provide either a bank account or a UPI ID, not both")
        if not has_bank and not self.vpa:
            raise ValueError("Provide a bank account (number and IFSC) or a UPI ID")
        if has_bank and not (self.bank_account_number and self.bank_ifsc):
            raise ValueError("Bank account number and IFSC are both required")

        if self.bank_ifsc:
            self.bank_ifsc = self.bank_ifsc.upper()
        if self.vpa:
            self.vpa = self.vpa.lower()
        self.name = " ".join(self.name.split())
        return self
