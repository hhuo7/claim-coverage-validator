class WrongDocumentTypeError(Exception):
    def __init__(self, expected: str, found: str) -> None:
        super().__init__(f"Expected a {expected} document, but this looks like a {found}.")


class SegmentationError(Exception):
    """No clauses could be found in the policy."""


class DocumentTooLargeError(Exception):
    """The document is over the size or length budget."""
