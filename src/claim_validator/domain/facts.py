"""The catalogue of claim facts the extractor may produce and elements may test."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum


class FactType(StrEnum):
    TEXT = "text"
    BOOL = "bool"
    NUMBER = "number"
    DATE = "date"
    CHOICE = "choice"
    SET = "set"  # derived, never extracted directly


DAMAGE_SUBJECTS: tuple[str, ...] = (
    "insured_vehicle",
    "third_party_property",
    "personal_belongings",
    "person",
)


@dataclass(frozen=True)
class FactSpec:
    name: str
    type: FactType
    description: str
    choices: tuple[str, ...] = field(default=())
    unit: str | None = None
    judgement: bool = False
    """The fact restates a policy concept instead of recording what happened, usually in the
    policyholder's own words. It may support an interpretive judgement but must never decide
    a clause on its own, so the structurer may not test it with a computable leaf."""
    indicates: tuple[str, ...] = field(default=())
    """Facts this one points to when used as an exclusion indicator: it keeps a missing
    observation of those facts open instead of letting the burden of proof clear it."""


def _spec(
    name: str,
    type_: FactType,
    description: str,
    choices: tuple[str, ...] = (),
    unit: str | None = None,
    judgement: bool = False,
    indicates: tuple[str, ...] = (),
) -> FactSpec:
    return FactSpec(name, type_, description, choices, unit, judgement, indicates)


_SPECS = [
    _spec("claim.number", FactType.TEXT, "Claim reference number"),
    _spec("claim.policy_number", FactType.TEXT, "Policy number the claim refers to"),
    _spec("incident.date", FactType.DATE, "Date of the incident"),
    _spec("incident.type", FactType.TEXT, "Incident type as written on the claim"),
    _spec(
        "incident.cause",
        FactType.CHOICE,
        "Normalized cause of the damage",
        ("collision", "fire", "theft", "vandalism", "weather", "other"),
    ),
    _spec("incident.location", FactType.TEXT, "Where the incident happened"),
    _spec(
        "incident.location_type",
        FactType.CHOICE,
        "Kind of location",
        ("public_road", "closed_circuit", "private_property", "unknown"),
    ),
    _spec(
        "incident.intentional", FactType.BOOL, "Damage was caused on purpose by the policyholder"
    ),
    _spec("activity.description", FactType.TEXT, "What the driver was doing at the time"),
    _spec("activity.timed", FactType.BOOL, "Laps or runs were timed"),
    _spec("activity.competitive", FactType.BOOL, "There was a competitive element", judgement=True),
    _spec("third_party.involved", FactType.BOOL, "Another party was involved"),
    _spec("third_party.identified", FactType.BOOL, "The other party is identified"),
    _spec("third_party.insured", FactType.BOOL, "The other party is insured"),
    _spec("third_party.insurer", FactType.TEXT, "Insurer of the other party"),
    _spec("policyholder.at_fault", FactType.BOOL, "The policyholder caused the incident"),
    _spec("police_report.exists", FactType.BOOL, "A police report was made"),
    _spec("police_report.number", FactType.TEXT, "Police report reference"),
    _spec(
        "driver.alcohol_involved",
        FactType.BOOL,
        "Alcohol is mentioned as involved",
        judgement=True,
        indicates=("driver.bac",),
    ),
    _spec("driver.bac", FactType.NUMBER, "Measured blood alcohol content", unit="per_mille"),
    _spec("driver.substances_involved", FactType.BOOL, "Controlled substances were involved"),
    _spec("vehicle.plate", FactType.TEXT, "Licence plate of the damaged insured vehicle"),
    _spec("vehicle.commercial_use", FactType.BOOL, "Vehicle was used for hire or reward"),
    _spec("estimate.total", FactType.NUMBER, "Total estimated damage", unit="EUR"),
]

FACT_CATALOGUE: dict[str, FactSpec] = {s.name: s for s in _SPECS}

# Derived from damage items; elements may test it, the extractor never produces it.
DAMAGE_SUBJECTS_FACT = "damage.subjects"
TESTABLE_FACTS: dict[str, FactSpec] = {
    **FACT_CATALOGUE,
    DAMAGE_SUBJECTS_FACT: FactSpec(
        DAMAGE_SUBJECTS_FACT, FactType.SET, "Subjects of the damage items", DAMAGE_SUBJECTS
    ),
}

FactValue = str | bool | Decimal | date

_TRUE_WORDS = {"true", "yes", "y", "1"}
_FALSE_WORDS = {"false", "no", "n", "0", "none"}


def to_bool(raw: object) -> bool:
    if isinstance(raw, bool):
        return raw
    word = str(raw).strip().lower()
    if word in _TRUE_WORDS:
        return True
    if word in _FALSE_WORDS:
        return False
    raise ValueError(f"not a boolean: {raw!r}")


def to_number(raw: object) -> Decimal:
    if isinstance(raw, bool):
        raise ValueError("boolean is not a number")
    if isinstance(raw, Decimal):
        return raw
    if isinstance(raw, int | float):
        return Decimal(str(raw))
    text = re.sub(r"[^\d.,\-]", "", str(raw))
    if text.count(",") and text.count("."):
        # Both separators: the last one is the decimal point ("1,250.50" or "1.250,50").
        thousands = "," if text.rfind(".") > text.rfind(",") else "."
        text = text.replace(thousands, "").replace(",", ".")
    elif text.count(",") == 1 and len(text.split(",")[1]) != 3:
        text = text.replace(",", ".")
    else:
        text = text.replace(",", "")
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"not a number: {raw!r}") from exc


_DATE_FORMATS = ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%d-%m-%Y", "%d/%m/%Y")


def to_date(raw: object) -> date:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    text = str(raw).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"not a date: {raw!r}")


def coerce(spec: FactSpec, raw: object) -> FactValue:
    """Turn a raw extracted value into the type the catalogue declares."""
    match spec.type:
        case FactType.BOOL:
            return to_bool(raw)
        case FactType.NUMBER:
            return to_number(raw)
        case FactType.DATE:
            return to_date(raw)
        case FactType.CHOICE | FactType.SET:
            word = str(raw).strip().lower()
            if word not in spec.choices:
                raise ValueError(f"{word!r} is not one of {spec.choices}")
            return word
        case FactType.TEXT:
            return str(raw).strip()
