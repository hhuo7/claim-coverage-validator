"""Replace personal data the reasoning does not need before text goes to an LLM."""

import re
from dataclasses import dataclass, field

_LABELS: tuple[tuple[str, str], ...] = (
    (r"Policy\s*Holder|Policyholder", "[HOLDER]"),
    (r"Date of Birth", "[DOB]"),
    (r"Address", "[ADDRESS]"),
)


@dataclass(frozen=True)
class Pseudonymized:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)

    def hide(self, value: str) -> str:
        for placeholder, original in self.mapping.items():
            value = value.replace(original, placeholder)
        return value

    def restore(self, value: str) -> str:
        for placeholder, original in self.mapping.items():
            value = value.replace(placeholder, original)
        return value


def pseudonymize(text: str) -> Pseudonymized:
    mapping: dict[str, str] = {}
    for label, placeholder in _LABELS:
        match = re.search(rf"^(?:{label})\s*:\s*(.+)$", text, flags=re.IGNORECASE | re.MULTILINE)
        if match and match.group(1).strip():
            mapping[placeholder] = match.group(1).strip()
    hidden = text
    for placeholder, original in mapping.items():
        hidden = hidden.replace(original, placeholder)
    return Pseudonymized(hidden, mapping)
