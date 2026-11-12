import re

from typing import Literal

from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    field_validator,
    model_validator
)


def calculate_cnpj_digit(base: str, weights: list[int]) -> str:

    total = sum(
        (ord(character) - 48) * weight
        for character, weight in zip(base, weights)
    )

    remainder = total % 11

    if remainder < 2:
        return "0"

    return str(11 - remainder)


def validate_cnpj(cnpj: str) -> bool:

    if not re.fullmatch(r"[A-Z0-9]{12}[0-9]{2}", cnpj):
        return False

    first_weights = [
        5, 4, 3, 2, 9, 8,
        7, 6, 5, 4, 3, 2
    ]

    second_weights = [
        6, 5, 4, 3, 2, 9, 8,
        7, 6, 5, 4, 3, 2
    ]

    first_digit = calculate_cnpj_digit(
        cnpj[:12],
        first_weights
    )

    second_digit = calculate_cnpj_digit(
        cnpj[:12] + first_digit,
        second_weights
    )

    return cnpj[-2:] == first_digit + second_digit


class TenantRegistrationIn(BaseModel):

    full_name: str = Field(
        min_length=2,
        max_length=150
    )

    email: EmailStr

    password: str = Field(
        min_length=8,
        max_length=128
    )

    tenant_name: str = Field(
        min_length=2,
        max_length=150
    )

    tenant_type: Literal[
        "accounting_office",
        "direct_company"
    ]

    company_legal_name: str | None = None

    company_cnpj: str | None = None

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):

        return str(value).strip().lower()

    @field_validator("company_cnpj", mode="before")
    @classmethod
    def normalize_cnpj(cls, value):

        if value is None:
            return None

        value = re.sub(r"[./\-\s]", "", str(value))
        value = value.upper()

        if not validate_cnpj(value):
            raise ValueError("CNPJ inválido.")

        return value

    @model_validator(mode="after")
    def validate_registration(self):

        if self.tenant_type == "direct_company":

            if not self.company_legal_name:
                raise ValueError(
                    "Informe a razão social da empresa."
                )

            if not self.company_cnpj:
                raise ValueError(
                    "Informe o CNPJ da empresa."
                )

        return self

class UserPublic(BaseModel):

    id: str
    full_name: str
    email: EmailStr


class TenantPublic(BaseModel):

    id: str
    name: str
    tenant_type: str


class RegistrationOut(BaseModel):

    user: UserPublic
    tenant: TenantPublic
    company: dict | None = None


class LoginIn(BaseModel):

    email: EmailStr

    password: str = Field(
        min_length=1,
        max_length=128
    )


class TokenOut(BaseModel):

    access_token: str

    token_type: str = "bearer"

    expires_in: int
