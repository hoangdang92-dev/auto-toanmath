from dataclasses import dataclass


@dataclass
class ExamPost:
    source: str
    title: str
    link: str


class BaseExamSource:
    """Giao diện chuẩn cho từng nguồn đề thi (plugin)."""

    name: str = "base"

    def fetch_recent_posts(self, session) -> list[ExamPost]:
        raise NotImplementedError

    def find_pdf_url(self, session, post_url: str) -> str | None:
        raise NotImplementedError
