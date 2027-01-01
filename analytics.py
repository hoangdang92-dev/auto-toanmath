from collections import Counter
import json
import os
import tempfile

STATS_FILE = "stats.json"
ANALYTICS_MD_FILE = os.path.join("downloads", "analytics.md")


def atomic_write_text(path: str, content: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=".tmp_", suffix=".out")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def compute_analytics(processed: dict) -> dict:
    done_items = [
        v for v in processed.values()
        if isinstance(v, dict) and v.get("status") == "done" and v.get("tex_path")
    ]

    total_questions = 0
    total_todo_hinh = 0
    clean_exams = 0
    levels = Counter()
    chapters = Counter()
    qtypes = Counter()
    id6_counts = Counter()
    grades = Counter()
    exam_types = Counter()
    tags_counter = Counter()
    models = Counter()
    by_month = Counter()
    total_auto_fixes = 0
    total_refined_figs = 0

    for item in done_items:
        matrix = item.get("matrix") or {}
        total_questions += int(item.get("total_ex") or matrix.get("total") or 0)
        total_todo_hinh += int(item.get("todo_hinh", 0))
        total_auto_fixes += int(item.get("auto_fixes", 0))
        total_refined_figs += int(item.get("refined_figures", 0))
        if int(item.get("warnings_count", 0)) == 0:
            clean_exams += 1

        for k, cnt in (matrix.get("levels") or {}).items():
            levels[k] += int(cnt)
        for k, cnt in (matrix.get("chapters") or {}).items():
            chapters[k] += int(cnt)
        for k, cnt in (matrix.get("question_types") or {}).items():
            qtypes[k] += int(cnt)
        for k, cnt in (matrix.get("id6_counts") or {}).items():
            id6_counts[k] += int(cnt)

        if item.get("grade"):
            grades[item["grade"]] += 1
        if item.get("exam_type"):
            exam_types[item["exam_type"]] += 1
        for t in (item.get("tags") or []):
            tags_counter[t] += 1
        if item.get("model"):
            models[item["model"]] += 1
        date_str = item.get("date", "")
        if len(date_str) >= 7:
            by_month[date_str[:7]] += 1

    return {
        "total_exams": len(done_items),
        "clean_exams": clean_exams,
        "clean_rate_pct": round((clean_exams / len(done_items) * 100), 1) if done_items else 0.0,
        "total_questions": total_questions,
        "total_todo_hinh": total_todo_hinh,
        "total_auto_fixes": total_auto_fixes,
        "total_refined_figures": total_refined_figs,
        "levels": {k: levels.get(k, 0) for k in ("N", "H", "V", "C", "?")},
        "question_types": dict(qtypes.most_common()),
        "grades": dict(grades.most_common()),
        "exam_types": dict(exam_types.most_common()),
        "tags": dict(tags_counter.most_common()),
        "chapters": dict(sorted(chapters.items())),
        "top_id6": dict(id6_counts.most_common(20)),
        "models": dict(models.most_common()),
        "by_month": dict(sorted(by_month.items(), reverse=True)),
    }


def save_stats_and_analytics_md(
    processed: dict,
    stats_path: str = STATS_FILE,
    md_path: str = ANALYTICS_MD_FILE,
) -> dict:
    stats = compute_analytics(processed)
    atomic_write_text(stats_path, json.dumps(stats, ensure_ascii=False, indent=2) + "\n")

    lv = stats["levels"]
    lines = [
        "# Thống kê xu hướng đề thi Toán (`ex_test`)",
        "",
        f"- Tổng số đề đã xử lý: **{stats['total_exams']}**",
        f"- Đề sạch (0 cảnh báo): **{stats['clean_exams']}** ({stats['clean_rate_pct']}%)",
        f"- Tổng số câu hỏi: **{stats['total_questions']}**",
        f"- Tổng lỗi nhỏ auto-format bằng Python: **{stats['total_auto_fixes']}**",
        f"- Hình `TODO_HINH` đã tự vẽ lại (lượt 2): **{stats['total_refined_figures']}**",
        f"- Hình `TODO_HINH` còn cần xem tay: **{stats['total_todo_hinh']}**",
        "",
        "## Phân bố mức độ (`N / H / V / C`)",
        "",
        "| Nhận biết (N) | Thông hiểu (H) | Vận dụng (V) | Vận dụng cao (C) | Chưa rõ (?) |",
        "| :---: | :---: | :---: | :---: | :---: |",
        f"| {lv['N']} | {lv['H']} | {lv['V']} | {lv['C']} | {lv['?']} |",
        "",
        "## Phân loại đề & gắn thẻ",
        "",
    ]

    if stats["grades"]:
        lines.append("- **Khối lớp:** " + ", ".join(f"{k}: {v}" for k, v in stats["grades"].items()))
    if stats["exam_types"]:
        lines.append("- **Loại đề:** " + ", ".join(f"{k}: {v}" for k, v in stats["exam_types"].items()))
    if stats["question_types"]:
        lines.append("- **Dạng câu hỏi:** " + ", ".join(f"{k}: {v}" for k, v in stats["question_types"].items()))
    if stats["tags"]:
        lines.append("- **Thẻ tự động:** " + ", ".join(f"`{k}` ({v})" for k, v in stats["tags"].items()))
    if stats["models"]:
        lines.append("- **Model AI đã dùng:** " + ", ".join(f"`{k}` ({v})" for k, v in stats["models"].items()))

    if stats["chapters"]:
        lines.extend(["", "## Thống kê theo chương", "", "| Chương | Số câu |", "| :---: | :---: |"])
        for ch, cnt in stats["chapters"].items():
            lines.append(f"| `{ch}` | {cnt} |")

    if stats["top_id6"]:
        lines.extend(["", "## Top 20 mã ID6 xuất hiện nhiều nhất", "", "| Mã ID6 | Số câu |", "| :---: | :---: |"])
        for code, cnt in stats["top_id6"].items():
            lines.append(f"| `{code}` | {cnt} |")

    if stats["by_month"]:
        lines.extend(["", "## Số đề theo tháng", "", "| Tháng | Số đề |", "| :---: | :---: |"])
        for mo, cnt in stats["by_month"].items():
            lines.append(f"| {mo} | {cnt} |")

    atomic_write_text(md_path, "\n".join(lines) + "\n")
    return stats
