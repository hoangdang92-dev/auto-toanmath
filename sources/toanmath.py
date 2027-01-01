import re
import time
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from .base import BaseExamSource, ExamPost

BASE_SITE = "https://toanmath.com"
HOME_URL = f"{BASE_SITE}/"
POST_URL_RE = re.compile(r"^https://toanmath\.com/\d{4}/\d{2}/[^\"'#?]+\.html$")

INCLUDE_KEYWORDS = [
    "đề kiểm tra",
    "đề thi",
    "đề khảo sát",
    "đề kscl",
    "đề cuối học kì",
    "đề cuối học kỳ",
    "đề cuối kì",
    "đề cuối kỳ",
    "đề giữa học kì",
    "đề giữa học kỳ",
    "đề giữa kì",
    "đề giữa kỳ",
    "đề học kì",
    "đề học kỳ",
    "đề minh họa",
    "đề tham khảo",
    "đề học sinh giỏi",
    "đề hsg",
]
EXCLUDE_KEYWORDS = ["bộ đề", "đề cương", "chuyên đề", "tuyển tập", "tổng hợp", "giáo án", "lý thuyết"]
MULTI_EXAM_RE = re.compile(r"^\s*\d+\s+đề\b", re.IGNORECASE)


def normalize_drive_url(href: str) -> tuple[str, str | None]:
    m = re.search(r"drive\.google\.com/file/d/([a-zA-Z0-9_-]+)", href)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}", m.group(1)
    if "drive.google.com" in href and "id=" in href:
        qs = parse_qs(urlparse(href).query)
        file_ids = qs.get("id")
        if file_ids:
            return f"https://drive.google.com/uc?export=download&id={file_ids[0]}", file_ids[0]
    return href, None


def match_exam_title(title: str) -> bool:
    title_lower = title.lower().strip()
    if MULTI_EXAM_RE.search(title_lower):
        return False
    return (
        any(kw in title_lower for kw in INCLUDE_KEYWORDS)
        and not any(kw in title_lower for kw in EXCLUDE_KEYWORDS)
    )


class ToanMathSource(BaseExamSource):
    name = "toanmath"

    def fetch_recent_posts(self, session) -> list[ExamPost]:
        # toanmath.com/feed hiện chuyển hướng về HTML trang chủ nên quét thẳng trang chủ là ổn định nhất.
        print(f"[{self.name}] Đang quét trang chủ: {HOME_URL}", flush=True)
        resp = session.get(HOME_URL, timeout=30)
        print(f"[{self.name}] Mã phản hồi trang chủ: {resp.status_code}", flush=True)
        resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")
        posts: list[ExamPost] = []
        all_titles: list[str] = []
        seen: set[str] = set()

        for a in soup.find_all("a", href=True):
            href = urljoin(HOME_URL, a["href"].strip()).split("#", 1)[0]
            if not POST_URL_RE.match(href):
                continue

            title = a.get_text(" ", strip=True) or (a.get("title") or "").strip()
            if len(title) < 15 or href in seen:
                continue
            seen.add(href)
            all_titles.append(title)

            if match_exam_title(title):
                print(f"  - Khớp bộ lọc: {title}", flush=True)
                posts.append(ExamPost(source=self.name, title=title, link=href))

        print(f"[{self.name}] Tổng bài tìm thấy: {len(all_titles)} | Khớp bộ lọc: {len(posts)}", flush=True)
        if not posts and all_titles:
            print("  -> Một số tiêu đề mẫu chưa khớp bộ lọc:", flush=True)
            for sample in all_titles[:5]:
                print(f"     * {sample}", flush=True)
        return posts

    def find_pdf_url(self, session, post_url: str) -> str | None:
        time.sleep(2)  # Tránh HTTP 429 trên toanmath.com
        resp = session.get(post_url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        container = soup.select_one("article .entry-content, .entry-content, article") or soup
        candidates: list[tuple[int, str, str]] = []

        for a in container.find_all("a", href=True):
            raw_href = a["href"].strip()
            if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:")):
                continue
            href = urljoin(post_url, raw_href)
            label = (a.get_text(" ", strip=True) + " " + (a.get("title") or "")).lower()
            href_lower = href.lower()

            score = 0
            if ".pdf" in urlparse(href_lower).path or ".pdf" in href_lower:
                score += 50
            elif "drive.google.com/file/d/" in href_lower or ("drive.google.com" in href_lower and "id=" in href_lower):
                href, _ = normalize_drive_url(href)
                score += 35
            else:
                continue

            if any(kw in label for kw in ("đề thi", "đề kiểm tra", "lời giải", "đáp án", "tải xuống", "download", "tải về")):
                score += 20
            if any(kw in href_lower for kw in ("de-thi", "de-kiem-tra", "de-khao-sat", "dap-an", "loi-giai", "toanmath-pdf")):
                score += 10
            if any(kw in label or kw in href_lower for kw in ("ma-tran", "ma trận", "dac-ta", "đặc tả", "ban-dac-ta")):
                score -= 30

            candidates.append((score, href, label.strip()))

        if not candidates:
            for iframe in container.find_all("iframe", src=True):
                qs = parse_qs(urlparse(iframe["src"]).query)
                for val in qs.get("file", []):
                    embedded_url = unquote(val).strip()
                    if ".pdf" in embedded_url.lower():
                        candidates.append((40, urljoin(post_url, embedded_url), "iframe-embed"))

        if not candidates:
            return None

        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
