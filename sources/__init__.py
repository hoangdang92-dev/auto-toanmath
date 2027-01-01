from .base import BaseExamSource, ExamPost
from .toanmath import ToanMathSource, normalize_drive_url

ALL_SOURCES: dict[str, BaseExamSource] = {
    "toanmath": ToanMathSource(),
}


def get_enabled_sources(names: list[str] | None = None) -> list[BaseExamSource]:
    if not names:
        return list(ALL_SOURCES.values())
    return [ALL_SOURCES[n] for n in names if n in ALL_SOURCES]


def find_source_for_url(url: str) -> BaseExamSource | None:
    if "toanmath.com" in url.lower():
        return ALL_SOURCES["toanmath"]
    return None


__all__ = [
    "ALL_SOURCES",
    "BaseExamSource",
    "ExamPost",
    "ToanMathSource",
    "find_source_for_url",
    "get_enabled_sources",
    "normalize_drive_url",
]
