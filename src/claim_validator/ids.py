"""Public ids: a type prefix plus the UUID in Crockford base32, e.g. pol_01jf3k8m2q7x9v4n6c5t0r1h8w.

Storage keeps plain UUIDs; only the API speaks prefixed ids, so a claim id passed
where a policy id belongs is rejected instead of producing a confusing 404.
"""

import uuid
from typing import Annotated, Final

from pydantic import BeforeValidator, PlainSerializer, WithJsonSchema

_ALPHABET: Final = "0123456789abcdefghjkmnpqrstvwxyz"
_DECODE: Final = {c: i for i, c in enumerate(_ALPHABET)} | {"i": 1, "l": 1, "o": 0}
_LENGTH: Final = 26

PREFIXES: Final = {"policy": "pol", "claim": "clm", "validation": "val"}


def format_id(resource: str, value: uuid.UUID) -> str:
    number = value.int
    chars = []
    for _ in range(_LENGTH):
        number, digit = divmod(number, 32)
        chars.append(_ALPHABET[digit])
    return f"{PREFIXES[resource]}_{''.join(reversed(chars))}"


def parse_id(resource: str, text: str) -> uuid.UUID:
    prefix = PREFIXES[resource]
    head, sep, body = text.strip().lower().partition("_")
    if not sep or head != prefix:
        other = next((r for r, p in PREFIXES.items() if p == head), None)
        hint = f" (that is a {other} id)" if other and sep else ""
        raise ValueError(f"expected a {resource} id starting with '{prefix}_'{hint}")
    if len(body) != _LENGTH or any(c not in _DECODE for c in body):
        raise ValueError(f"'{text}' is not a valid {resource} id")
    number = 0
    for c in body:
        number = number * 32 + _DECODE[c]
    if number >> 128:
        raise ValueError(f"'{text}' is not a valid {resource} id")
    return uuid.UUID(int=number)


def _parser(resource: str) -> BeforeValidator:
    def parse(value: object) -> uuid.UUID:
        if isinstance(value, uuid.UUID):
            return value
        if not isinstance(value, str):
            raise ValueError(f"expected a {resource} id string")
        return parse_id(resource, value)

    return BeforeValidator(parse)


def _serializer(resource: str) -> PlainSerializer:
    return PlainSerializer(lambda v: format_id(resource, v), return_type=str)


def _schema(resource: str) -> WithJsonSchema:
    prefix = PREFIXES[resource]
    return WithJsonSchema(
        {
            "type": "string",
            "pattern": f"^{prefix}_[0-9a-hjkmnp-tv-z]{{{_LENGTH}}}$",
            "examples": [f"{prefix}_01jf3k8m2q7x9v4n6c5t0r1h8w"],
        }
    )


PolicyId = Annotated[uuid.UUID, _parser("policy"), _serializer("policy"), _schema("policy")]
ClaimId = Annotated[uuid.UUID, _parser("claim"), _serializer("claim"), _schema("claim")]
ValidationId = Annotated[
    uuid.UUID, _parser("validation"), _serializer("validation"), _schema("validation")
]
