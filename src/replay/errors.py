"""What an export raises."""

from __future__ import annotations


class ExportError(Exception):
    """The export cannot go on: nothing is recorded, or the output is not free to use."""


class SecretFound(ExportError):
    """A secret in a file of a package. Says where and what kind, never what."""

    def __init__(
        self, file: str, kind: str, offset: int, place: str, advice: str | None = None
    ) -> None:
        super().__init__(file, kind, offset, place)
        self.file = file
        self.kind = kind
        self.offset = offset
        self.place = place
        self.advice = advice

    def __str__(self) -> str:
        if self.advice:
            return f"A {self.kind} was found in {self.file} ({self.place}). {self.advice}"
        return (
            f"A {self.kind} was found in {self.file} ({self.place}, {self.offset} characters "
            "into the file). The package was not written: look at the run's record, not at "
            "this message, for what it is."
        )
