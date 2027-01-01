"""Xuất downloads/bank_feed.json tương thích trực tiếp với schema QuestionItem của DangMath."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re

from analytics import atomic_write_text, save_stats_and_analytics_md
from tex_tools import detect_grade_and_type, validate_latex

VN_TZ = timezone(timedelta(hours=7))
BASE_DIR = "downloads"
STATE_FILE = "processed.json"
ID6_CATALOG_FILE = "id6_catalog.txt"
BANK_FEED_FILE = os.path.join(BASE_DIR, "bank_feed.json")

ID6_RE = re.compile(
    r"(?:%\s*(?:ID\s*:\s*)?)?\[?\s*([0126789][CDHKVTL][0-9A-Z][NHVC][0-9A-Z]\s*-\s*\d{1,2})\s*\]?",
    re.IGNORECASE,
)
EX_BLOCK_RE = re.compile(
    r"(\\begin\{(ex|bt|vd|cau)\}[\s\S]*?\\end\{\2\})",
    re.IGNORECASE,
)


def _detect_dangmath_type(tex: str) -> str:
    if re.search(r"\\choiceTF\b", tex):
        return "TF"
    if re.search(r"\\shortans\b", tex):
        return "TLN"
    if re.search(r"\\choice\b", tex):
        return "ABCD"
    return "OTHER"


def _parse_id6(block: str) -> dict:
    m = ID6_RE.search(block)
    if not m:
        return {
            "full": "CHUA_GAN_ID",
            "chapter": "Chưa gắn ID",
            "lesson": "Chưa gắn ID",
            "level": "",
        }
    id_code = re.sub(r"\s+", "", m.group(1)).upper()
    return {
        "full": id_code,
        "chapter": id_code[:3],
        "lesson": f"{id_code[:3]}?{id_code[4]}",
        "level": id_code[3],
    }


def _stable_uid(tex_path: str, index: int, block: str) -> str:
    digest = hashlib.sha1(f"{tex_path}|{index}|{block[:200]}".encode("utf-8")).hexdigest()[:12]
    return f"atm_{digest}"


def _load_id6_meta(path: str = ID6_CATALOG_FILE) -> tuple[set[str], dict[str, str]]:
    if not os.path.exists(path):
        return set(), {}
    valid = set()
    desc = {}
    code_re = re.compile(r"^([012][DHC][0-9]\?[1-7]-[0-9])\s*\|\s*(.*)$")
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            m = code_re.match(line.strip())
            if m:
                valid.add(m.group(1))
                desc[m.group(1)] = m.group(2).strip()
    return valid, desc


def parse_questions_from_tex(raw_tex: str, source_name: str, tex_path: str) -> list[dict]:
    clean = raw_tex.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    items = []
    for idx, m in enumerate(EX_BLOCK_RE.finditer(clean), 1):
        block = m.group(1).strip()
        id_info = _parse_id6(block)
        items.append({
            "uid": _stable_uid(tex_path, idx, block),
            "source": source_name,
            "tex": block,
            "id": id_info["full"],
            "chapter": id_info["chapter"],
            "lesson": id_info["lesson"],
            "level": id_info["level"],
            "type": _detect_dangmath_type(block),
            "aiStatus": "idle",
            "aiSuggestedId": "",
            "aiReason": "",
        })
    return items


def build_and_save_feeds(processed: dict, output_path: str = BANK_FEED_FILE) -> dict:
    done_items = [
        v for v in processed.values()
        if isinstance(v, dict) and v.get("status") == "done" and v.get("tex_path")
    ]
    done_items.sort(key=lambda x: (x.get("date", ""), x.get("updated_at", "")), reverse=True)

    questions: list[dict] = []
    exams: list[dict] = []

    for item in done_items:
        tex_path = item["tex_path"].replace("\\", "/")
        if not os.path.exists(tex_path):
            continue
        with open(tex_path, "r", encoding="utf-8") as f:
            raw_tex = f.read()

        title = item.get("title") or os.path.basename(tex_path)
        source_label = os.path.basename(tex_path)
        parsed = parse_questions_from_tex(raw_tex, source_label, tex_path)
        questions.extend(parsed)

        exams.append({
            "uid": hashlib.sha1(tex_path.encode("utf-8")).hexdigest()[:12],
            "title": title,
            "grade": item.get("grade", ""),
            "examType": item.get("exam_type", ""),
            "tags": item.get("tags") or [],
            "date": item.get("date", ""),
            "link": item.get("link", ""),
            "pdfUrl": item.get("pdf_url", ""),
            "texPath": tex_path,
            "warningsCount": int(item.get("warnings_count", 0)),
            "questionCount": len(parsed),
            "matrix": item.get("matrix") or {},
        })

    payload = {
        "app": "DangMath",
        "source": "auto-toanmath",
        "version": 1,
        "updatedAt": datetime.now(VN_TZ).isoformat(timespec="seconds"),
        "totalExams": len(exams),
        "totalQuestions": len(questions),
        "exams": exams,
        "questions": questions,
    }
    atomic_write_text(output_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return payload


def backfill_processed_and_rebuild() -> None:
    """Chạy độc lập: cập nhật metadata/warnings mới (nhận diện tự luận) và xuất bank_feed.json."""
    if not os.path.exists(STATE_FILE):
        print("Không tìm thấy processed.json", flush=True)
        return

    with open(STATE_FILE, "r", encoding="utf-8") as f:
        processed = json.load(f)

    valid_id6, id6_desc = _load_id6_meta()
    updated = 0
    for item in processed.values():
        if not isinstance(item, dict) or item.get("status") != "done":
            continue
        tex_path = (item.get("tex_path") or "").replace("\\", "/")
        if not tex_path or not os.path.exists(tex_path):
            continue
        with open(tex_path, "r", encoding="utf-8") as f:
            raw_tex = f.read()

        val = validate_latex(raw_tex, valid_id6, id6_desc)
        grade, exam_type = detect_grade_and_type(item.get("title") or os.path.basename(tex_path), val["matrix"])

        item["grade"] = grade
        item["exam_type"] = exam_type
        item["tags"] = val["tags"]
        item["matrix"] = val["matrix"]
        item["total_ex"] = val["stats"]["total_ex"]
        item["todo_hinh"] = val["stats"]["todo_hinh"]
        item["warnings_count"] = val["stats"]["warnings_count"]
        updated += 1

    atomic_write_text(STATE_FILE, json.dumps(processed, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    stats = save_stats_and_analytics_md(processed)
    feed = build_and_save_feeds(processed)

    # Cập nhật downloads/index.md bằng hàm sẵn có của scraper nếu import được
    try:
        import scraper
        scraper.update_index_markdown(processed)
    except Exception:
        pass

    print(
        f"Đã cập nhật {updated} đề | Đề sạch: {stats['clean_exams']}/{stats['total_exams']} "
        f"({stats['clean_rate_pct']}%) | bank_feed.json: {feed['totalQuestions']} câu / {feed['totalExams']} đề.",
        flush=True,
    )


if __name__ == "__main__":
    backfill_processed_and_rebuild()
