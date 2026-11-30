"""Default choice lists for the docs domain."""

from typing import Final, Tuple

Choice = Tuple[str, str]
ChoiceList = Tuple[Choice, ...]

DOCUMENT_CONFIDENTIALITY_CHOICES: Final[ChoiceList] = (
    ("", "Unspecified"),
    ("public", "Public"),
    ("internal", "Internal"),
    ("restricted", "Restricted"),
    ("confidential", "Confidential"),
    ("secret", "Secret"),
)
