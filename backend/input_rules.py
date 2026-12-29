"""Shared request constraints. Provider identities and existing logins stay separate."""
import re
import unicodedata
from typing import Annotated

from pydantic import (
    AfterValidator,
    BeforeValidator,
    EmailStr,
    Field,
    StrictStr,
    StringConstraints,
)


def clean_name(value: str) -> str:
    value = value.strip()
    need_letter = True
    for char in value:
        category = unicodedata.category(char)[0]
        if category == "L":
            need_letter = False
        elif category == "M" and not need_letter:
            continue
        elif char in " '-\u2019\u2010\u2011" and not need_letter:
            need_letter = True
        else:
            raise ValueError("Use letters with spaces, hyphens or apostrophes.")
    if need_letter or len(value) > 100:
        raise ValueError("Enter a full name up to 100 characters.")
    return value


def raw_address(value):
    if isinstance(value, str) and re.search(r"[\s<>]", value):
        raise ValueError("Enter an email without spaces or display names.")
    return value


def address_policy(value: str) -> str:
    domain = value.rsplit("@", 1)[1].lower()
    suffix = domain.rsplit(".", 1)[-1]
    if len(suffix) < 2 or any(unicodedata.category(c)[0] not in "LM" for c in suffix):
        raise ValueError("Enter a valid domain ending.")
    # A project-specific typo rule, not a DNS or mailbox check.
    if re.fullmatch(r"[0-9]+gmail\.com", domain):
        raise ValueError("Check the spelling of gmail.com.")
    return value.lower()


FullName = Annotated[StrictStr, AfterValidator(clean_name)]
DeliveryEmail = Annotated[EmailStr, BeforeValidator(raw_address), AfterValidator(address_policy)]
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
RecordId = Annotated[int, Field(ge=1, le=2147483647)]
