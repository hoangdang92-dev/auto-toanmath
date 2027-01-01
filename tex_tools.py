from collections import Counter
import re

# Ký tự Unicode toán học phổ biến sót lại -> lệnh LaTeX
UNICODE_MATH_MAP = {
    "≤": r"\leq ",
    "≥": r"\geq ",
    "≠": r"\neq ",
    "≈": r"\approx ",
    "≡": r"\equiv ",
    "∈": r"\in ",
    "∉": r"\notin ",
    "⊂": r"\subset ",
    "⊃": r"\supset ",
    "⊆": r"\subseteq ",
    "⊇": r"\supseteq ",
    "∪": r"\cup ",
    "∩": r"\cap ",
    "∅": r"\varnothing ",
    "∀": r"\forall ",
    "∃": r"\exists ",
    "∞": r"\infty ",
    "⇔": r"\Leftrightarrow ",
    "⇒": r"\Rightarrow ",
    "→": r"\rightarrow ",
    "←": r"\leftarrow ",
    "±": r"\pm ",
    "×": r"\times ",
    "÷": r"\div ",
    "⊥": r"\perp ",
    "∥": r"\parallel ",
    "∠": r"\angle ",
    "π": r"\pi ",
    "α": r"\alpha ",
    "β": r"\beta ",
    "γ": r"\gamma ",
    "δ": r"\delta ",
    "Δ": r"\Delta ",
    "φ": r"\varphi ",
    "ω": r"\omega ",
    "√": r"\sqrt ",
    "ℝ": r"\mathbb{R}",
    "ℤ": r"\mathbb{Z}",
    "ℕ": r"\mathbb{N}",
    "ℚ": r"\mathbb{Q}",
}

REAL_WORLD_KEYWORDS = (
    "thực tế", "chi phí", "lợi nhuận", "doanh thu", "lãi suất", "ngân hàng",
    "tiết kiệm", "vận tốc", "quãng đường", "gia tốc", "thời gian", "bể nước",
    "thửa ruộng", "cây cầu", "nhà máy", "sản phẩm", "nghìn đồng", "triệu đồng",
    "tỉ đồng", "tỷ đồng", "km/h", "m/s", "kilômét", "mô hình", "chiều cao của",
    "dân số", "vi khuẩn", "nồng độ", "bệnh nhân", "xét nghiệm", "bóng rổ",
    "bắn súng", "đồng xu", "xúc xắc", "số tiền", "thuê xe", "khách hàng",
)

MATH_SPAN_RE = re.compile(
    r"(\\\[.*?\\\]|\\\(.*?\\\)|\$\$.*?\$\$|\$(?:\\.|[^$\\])+\$)",
    re.DOTALL,
)
TODO_HINH_RE = re.compile(
    r"^[ \t]*%[ \t]*TODO_HINH[ \t]*:[ \t]*(?:[Tt]rang[ \t]*(\d+)[ \t]*[-–:]?[ \t]*)?(.*)$",
    re.MULTILINE,
)


def split_code_and_comment(line: str) -> tuple[str, str]:
    i = 0
    while i < len(line):
        if line[i] == "%":
            backslashes = 0
            j = i - 1
            while j >= 0 and line[j] == "\\":
                backslashes += 1
                j -= 1
            if backslashes % 2 == 0:
                return line[:i], line[i:]
        i += 1
    return line, ""


def strip_latex_comments(text: str) -> str:
    return "\n".join(split_code_and_comment(line)[0] for line in text.splitlines())


def count_braces_balance(text: str) -> int:
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    return depth


def _format_thousands(num_str: str) -> str:
    parts = []
    while len(num_str) > 3:
        parts.append(num_str[-3:])
        num_str = num_str[:-3]
    parts.append(num_str)
    return r"\,".join(reversed(parts))


def _normalize_math_body(body: str) -> tuple[str, int]:
    fixes = 0
    orig = body

    # Mũi tên ASCII và dấu ba chấm
    body = re.sub(r"<=>", r"\\Leftrightarrow ", body)
    body = re.sub(r"(?<![<>=])=>", r"\\Rightarrow ", body)
    body = re.sub(r"(?<!\.)\.\.\.(?!\.)", r"\\ldots ", body)

    # Số thập phân kiểu Mỹ trong công thức toán: 0.5 -> 0{,}5
    body = re.sub(r"(?<![\\a-zA-Z0-9.])(\d+)\.(\d+)(?![0-9.])", r"\1{,}\2", body)

    # Dấu cách hàng nghìn: 10 000 -> 10\,000
    body = re.sub(r"\b(\d{1,3}(?: \d{3})+)\b", lambda m: m.group(1).replace(" ", r"\,"), body)

    # Số nguyên >= 5 chữ số viết liền trong toán: 10000 -> 10\,000 (tránh năm 2026)
    body = re.sub(r"(?<![\\,{.\d])(\d{5,})(?![.,}\d])", lambda m: _format_thousands(m.group(1)), body)

    # Ký hiệu vi phân chuẩn \mathrm{d}x, \mathrm{d}t, \mathrm{d}u, \mathrm{d}y
    body = re.sub(r"(?<![\\a-zA-Z])d([xtuy])\b(?=\s*(?:$|[,;.)\]}=+\\-]|\\))", r"\\mathrm{d}\1", body)

    # Số Euler \mathrm{e}^ và xác suất \mathrm{P}(
    body = re.sub(r"(?<![\\a-zA-Z])e\^(?=\{|[0-9a-zA-Z\\-])", r"\\mathrm{e}^", body)
    body = re.sub(r"(?<![\\a-zA-Z])P\s*\(", r"\\mathrm{P}(", body)

    if body != orig:
        fixes += 1
    return body, fixes


def _format_unicode_in_code(text: str) -> tuple[str, int]:
    fixes = 0
    for ch, cmd in UNICODE_MATH_MAP.items():
        if ch in text:
            fixes += text.count(ch)
            stripped_cmd = cmd.rstrip()
            if cmd.endswith(" "):
                text = re.sub(
                    re.escape(ch) + r"(?=[a-zA-Z0-9])",
                    lambda _m, c=cmd: c,
                    text,
                )
                text = text.replace(ch, stripped_cmd)
            else:
                text = text.replace(ch, cmd)
    return text, fixes


def _normalize_shortans_blocks(text: str) -> tuple[str, int]:
    fixes = 0

    def repl(match):
        nonlocal fixes
        prefix, val = match.group(1), match.group(2)
        new_val = val.strip().replace("{,}", ",").replace("$", "")
        new_val = re.sub(r"(\d)\.(\d)", r"\1,\2", new_val)
        new_val = new_val.replace(r"\,", "")
        if new_val != val:
            fixes += 1
        return f"{prefix}{{{new_val}}}"

    out = re.sub(r"(\\shortans(?:\[[^\]]*\])?)\{((?:[^{}]|\{[^{}]*\})*)\}", repl, text)
    return out, fixes


def _extract_balanced_arg(text: str, start_idx: int) -> tuple[str, int] | tuple[None, int]:
    if start_idx >= len(text) or text[start_idx] != "{":
        return None, start_idx
    depth = 0
    i = start_idx
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start_idx + 1:i], i + 1
        i += 1
    return None, start_idx


def _prettify_choice_lines(text: str) -> tuple[str, int]:
    r"""Đưa \choice{A}{B}{C}{D} viết trên 1 dòng thành nhiều dòng dễ đọc."""
    fixes = 0
    pattern = re.compile(r"(\\choice(?:TF)?(?:\[[^\]]*\])?)[ \t]*(?=\{)")
    out = []
    pos = 0
    while True:
        m = pattern.search(text, pos)
        if not m:
            out.append(text[pos:])
            break
        out.append(text[pos:m.start()])
        cmd = m.group(1)
        idx = m.end()
        args = []
        ok = True
        for _ in range(4):
            while idx < len(text) and text[idx] in " \t":
                idx += 1
            arg, next_idx = _extract_balanced_arg(text, idx)
            if arg is None:
                ok = False
                break
            args.append(arg.strip())
            idx = next_idx

        if ok and "\n" not in text[m.start():idx]:
            fixes += 1
            out.append(cmd + "\n" + "\n".join(f"{{{a}}}" for a in args))
            pos = idx
        else:
            out.append(text[m.start():m.end()])
            pos = m.end()
    return "".join(out), fixes


def format_latex(latex_code: str) -> tuple[str, int]:
    """Auto-formatter chuẩn Toán Việt Nam / ex_test (0 tốn token API)."""
    fixes = 0
    lines = latex_code.replace("\r\n", "\n").replace("\r", "\n").splitlines()

    in_tikz = False
    in_itemchoice = False
    processed_lines = []

    for line in lines:
        code, comment = split_code_and_comment(line)

        if r"\begin{tikzpicture}" in code:
            in_tikz = True
        if r"\begin{itemchoice}" in code:
            in_itemchoice = True

        # Unicode -> LaTeX (ngoài comment)
        code, u_fixes = _format_unicode_in_code(code)
        fixes += u_fixes

        if in_itemchoice:
            new_code, n = re.subn(r"\\item(?![a-zA-Z])", r"\\itemch", code)
            if n:
                fixes += n
                code = new_code

        # Không đụng regex toán học bên trong tikzpicture hoặc dòng chứa \shortans
        if not in_tikz and r"\shortans" not in code:
            def math_repl(m):
                nonlocal fixes
                span = m.group(0)
                if span.startswith("$$") and span.endswith("$$"):
                    inner, f = _normalize_math_body(span[2:-2])
                    fixes += f
                    return f"$${inner}$$"
                if span.startswith(r"\[") and span.endswith(r"\]"):
                    inner, f = _normalize_math_body(span[2:-2])
                    fixes += f
                    return rf"\[{inner}\]"
                if span.startswith(r"\(") and span.endswith(r"\)"):
                    inner, f = _normalize_math_body(span[2:-2])
                    fixes += f
                    return rf"\({inner}\)"
                if span.startswith("$") and span.endswith("$"):
                    inner, f = _normalize_math_body(span[1:-1])
                    fixes += f
                    return f"${inner}$"
                return span

            code = MATH_SPAN_RE.sub(math_repl, code)

        if r"\end{itemchoice}" in code:
            in_itemchoice = False
        if r"\end{tikzpicture}" in code:
            in_tikz = False

        # Bỏ khoảng trắng thừa cuối dòng
        combined = (code + comment).rstrip()
        processed_lines.append(combined)

    text = "\n".join(processed_lines)
    text, sa_fixes = _normalize_shortans_blocks(text)
    fixes += sa_fixes
    text, ch_fixes = _prettify_choice_lines(text)
    fixes += ch_fixes

    # Gom tối đa 1 dòng trống liên tiếp
    new_text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if new_text != text.strip():
        fixes += 1
    return new_text, fixes


def parse_todo_hinh(latex_code: str) -> list[dict]:
    items = []
    for m in TODO_HINH_RE.finditer(latex_code):
        page_str = m.group(1)
        desc = (m.group(2) or "").strip()
        items.append({
            "raw_line": m.group(0),
            "page": int(page_str) if page_str else None,
            "description": desc,
            "start": m.start(),
            "end": m.end(),
        })
    return items


ESSAY_HEADER_RE = re.compile(r"\\textbf\{[^}]*PHẦN\s+[IVX0-9]+[^}]*\}", re.IGNORECASE)


def _find_essay_positions(latex_code: str) -> list[tuple[int, bool]]:
    """Trả về danh sách (offset, is_essay) mỗi khi gặp tiêu đề PHẦN ..."""
    markers = []
    for m in ESSAY_HEADER_RE.finditer(latex_code):
        markers.append((m.start(), "tự luận" in m.group(0).lower()))
    return markers


def _is_in_essay_section(pos: int, markers: list[tuple[int, bool]]) -> bool:
    current = False
    for m_pos, is_essay in markers:
        if m_pos > pos:
            break
        current = is_essay
    return current


def build_exam_matrix(
    ex_blocks: list[tuple[str, str]],
    id6_descriptions: dict[str, str] | None = None,
    essay_flags: list[bool] | None = None,
) -> dict:
    levels = Counter()
    chapters = Counter()
    qtypes = Counter()
    id6_counts = Counter()

    for idx, (full_block, inner) in enumerate(ex_blocks):
        inner_clean = strip_latex_comments(inner)
        is_essay = essay_flags[idx] if essay_flags and idx < len(essay_flags) else False
        if re.search(r"\\choiceTF\b", inner_clean):
            qtypes["Đúng/Sai"] += 1
        elif re.search(r"\\shortans\b", inner_clean):
            qtypes["Trả lời ngắn"] += 1
        elif re.search(r"\\choice\b", inner_clean):
            qtypes["TN 4 PA"] += 1
        elif is_essay:
            qtypes["Tự luận"] += 1
        else:
            qtypes["Khác"] += 1

        m = re.search(r"\\begin\{ex\}\s*%\[([012][DHC][0-9])([NHVC])([1-7]-[0-9])\]", full_block)
        if m:
            ch, lvl, tail = m.group(1), m.group(2), m.group(3)
            chapters[ch] += 1
            levels[lvl] += 1
            id6_counts[f"{ch}{lvl}{tail}"] += 1
        else:
            levels["?"] += 1

    return {
        "total": len(ex_blocks),
        "levels": {k: levels.get(k, 0) for k in ("N", "H", "V", "C", "?")},
        "chapters": dict(sorted(chapters.items())),
        "question_types": dict(qtypes),
        "id6_counts": dict(id6_counts.most_common()),
    }


def detect_exam_tags(latex_code: str, id6_descriptions: dict[str, str] | None = None) -> list[str]:
    tags = []
    lower_code = latex_code.lower()
    if "tkztab" in lower_code:
        tags.append("#co-bbt")
    tikz_blocks = re.findall(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}", latex_code, flags=re.DOTALL)
    if any("tkztab" not in b.lower() for b in tikz_blocks):
        tags.append("#co-hinh")
    if "TODO_HINH" in latex_code:
        tags.append("#todo-hinh")

    is_real_world = any(kw in lower_code for kw in REAL_WORLD_KEYWORDS)
    if not is_real_world and id6_descriptions:
        for m in re.finditer(r"\\begin\{ex\}\s*%\[([012][DHC][0-9])[NHVC]([1-7]-[0-9])\]", latex_code):
            pat = f"{m.group(1)}?{m.group(2)}"
            if "thực tế" in id6_descriptions.get(pat, "").lower():
                is_real_world = True
                break
    if is_real_world:
        tags.append("#toan-thuc-te")
    if "tự luận" in lower_code:
        tags.append("#tu-luan")
    return tags


def detect_grade_and_type(title: str, matrix: dict | None = None) -> tuple[str, str]:
    t = title.lower()
    if re.search(r"toán\s*10\b|lớp\s*10\b", t):
        grade = "Toán 10"
    elif re.search(r"toán\s*11\b|lớp\s*11\b", t):
        grade = "Toán 11"
    elif re.search(r"toán\s*12\b|lớp\s*12\b", t):
        grade = "Toán 12"
    elif "tn thpt" in t or "tốt nghiệp" in t or "thpt quốc gia" in t:
        grade = "Toán 12 / THPT"
    elif matrix and matrix.get("chapters"):
        dom = Counter()
        for ch, cnt in matrix["chapters"].items():
            dom[ch[0]] += cnt
        top = dom.most_common(1)[0][0]
        grade = {"0": "Toán 10", "1": "Toán 11", "2": "Toán 12"}.get(top, "THPT")
    else:
        grade = "Khác"

    if "giữa học kì 1" in t or "giữa học kỳ 1" in t or "giữa kì 1" in t or "giữa kỳ 1" in t:
        exam_type = "Giữa kì 1"
    elif "cuối học kì 1" in t or "cuối học kỳ 1" in t or "cuối kì 1" in t or "cuối kỳ 1" in t or "học kì 1" in t or "học kỳ 1" in t:
        exam_type = "Cuối kì 1"
    elif "giữa học kì 2" in t or "giữa học kỳ 2" in t or "giữa kì 2" in t or "giữa kỳ 2" in t:
        exam_type = "Giữa kì 2"
    elif "cuối học kì 2" in t or "cuối học kỳ 2" in t or "cuối kì 2" in t or "cuối kỳ 2" in t or "học kì 2" in t or "học kỳ 2" in t:
        exam_type = "Cuối kì 2"
    elif "kscl" in t or "khảo sát" in t:
        exam_type = "KSCL"
    elif "thi thử" in t:
        exam_type = "Thi thử TN THPT"
    elif "học sinh giỏi" in t or "hsg" in t:
        exam_type = "HSG"
    elif "tham khảo" in t or "minh họa" in t:
        exam_type = "Tham khảo / Minh họa"
    else:
        exam_type = "Đề kiểm tra"

    return grade, exam_type


def validate_latex(
    latex_code: str,
    valid_id6_patterns: set[str],
    id6_descriptions: dict[str, str] | None = None,
) -> dict:
    warnings = []
    code_no_comments = strip_latex_comments(latex_code)

    if r"\nhancau" in code_no_comments:
        warnings.append("Có lệnh cấm \\nhancau.")
    if "```" in code_no_comments:
        warnings.append("Còn sót dấu Markdown ``` trong file .tex.")
    if "**" in code_no_comments:
        warnings.append("Có thể còn sót Markdown in đậm **...**.")

    for env in ("ex", "tikzpicture", "itemchoice"):
        opens = len(re.findall(rf"\\begin\{{{env}\}}", code_no_comments))
        closes = len(re.findall(rf"\\end\{{{env}\}}", code_no_comments))
        if opens != closes:
            warnings.append(f"Lệch môi trường {env}: \\begin={opens}, \\end={closes}.")

    brace_diff = count_braces_balance(code_no_comments)
    if brace_diff != 0:
        warnings.append(f"Lệch dấu ngoặc nhọn {{}}: chênh lệch {brace_diff:+d}.")

    essay_markers = _find_essay_positions(latex_code)
    ex_matches = list(re.finditer(r"(\\begin\{ex\}(.*?)\\end\{ex\})", latex_code, flags=re.DOTALL))
    ex_blocks = [(m.group(1), m.group(2)) for m in ex_matches]
    essay_flags = [_is_in_essay_section(m.start(), essay_markers) for m in ex_matches]

    todo_items = parse_todo_hinh(latex_code)
    invalid_id6 = []
    missing_id6 = 0
    missing_loigiai = 0

    for idx, (full_block, inner) in enumerate(ex_blocks, 1):
        id_match = re.search(r"\\begin\{ex\}\s*%\[([^\]]+)\]", full_block)
        if not id_match:
            missing_id6 += 1
        elif valid_id6_patterns:
            raw_id = id_match.group(1).strip()
            pat_match = re.match(r"^([012][DHC][0-9])[NHVC]([1-7]-[0-9])$", raw_id)
            if not pat_match or f"{pat_match.group(1)}?{pat_match.group(2)}" not in valid_id6_patterns:
                invalid_id6.append(f"Câu {idx}: [{raw_id}]")

        inner_clean = strip_latex_comments(inner)
        if r"\loigiai" not in inner_clean:
            missing_loigiai += 1

        has_choice_tf = bool(re.search(r"\\choiceTF\b", inner_clean))
        has_choice = bool(re.search(r"\\choice\b", inner_clean)) and not has_choice_tf
        has_shortans = bool(re.search(r"\\shortans\b", inner_clean))
        is_essay = essay_flags[idx - 1]

        if not (has_choice or has_choice_tf or has_shortans):
            if not is_essay:
                warnings.append(f"Câu {idx}: thiếu \\choice / \\choiceTF / \\shortans.")
        elif has_choice_tf:
            if r"\begin{itemchoice}" not in inner_clean:
                warnings.append(f"Câu {idx} (Đúng/Sai): thiếu môi trường itemchoice trong lời giải.")
            else:
                itemch_count = len(re.findall(r"\\itemch\b", inner_clean))
                if itemch_count != 4:
                    warnings.append(f"Câu {idx} (Đúng/Sai): có {itemch_count} \\itemch (chuẩn là 4).")
        elif has_choice:
            stem = inner_clean.split(r"\loigiai", 1)[0]
            true_count = len(re.findall(r"\\True\b", stem))
            if true_count != 1:
                warnings.append(f"Câu {idx} (TN 4 PA): có {true_count} \\True (chuẩn là 1).")
        elif has_shortans:
            sa_match = re.search(r"\\shortans(?:\[[^\]]*\])?\{((?:[^{}]|\{[^{}]*\})*)\}", inner_clean)
            if sa_match:
                val = sa_match.group(1).strip()
                norm_val = val.replace("{,}", ",").replace(r"\,", "").replace("$", "").strip()
                if len(norm_val) > 4:
                    warnings.append(f"Câu {idx} (TLN): \\shortans{{{val}}} dài > 4 ký tự ({norm_val}).")
                if re.search(r"\d\.\d", norm_val):
                    warnings.append(f"Câu {idx} (TLN): \\shortans{{{val}}} dùng dấu chấm thay vì dấu phẩy.")

    if not ex_blocks:
        warnings.append("Không tìm thấy câu \\begin{ex}...\\end{ex} nào!")
    if missing_id6:
        warnings.append(f"Có {missing_id6} câu thiếu mã %[ID6].")
    if invalid_id6:
        sample = ", ".join(invalid_id6[:8])
        more = f" (+{len(invalid_id6) - 8} câu)" if len(invalid_id6) > 8 else ""
        warnings.append(f"Mã ID6 không khớp danh mục: {sample}{more}.")
    if missing_loigiai:
        warnings.append(f"Có {missing_loigiai} câu thiếu \\loigiai{{...}}.")

    matrix = build_exam_matrix(ex_blocks, id6_descriptions, essay_flags)
    tags = detect_exam_tags(latex_code, id6_descriptions)
    stats = {
        "total_ex": len(ex_blocks),
        "todo_hinh": len(todo_items),
        "warnings_count": len(warnings),
    }
    return {
        "ok": len(warnings) == 0,
        "stats": stats,
        "warnings": warnings,
        "matrix": matrix,
        "tags": tags,
        "todo_items": todo_items,
    }


def format_matrix_oneliner(matrix: dict) -> str:
    lv = matrix.get("levels", {})
    lv_str = f"N:{lv.get('N', 0)} H:{lv.get('H', 0)} V:{lv.get('V', 0)} C:{lv.get('C', 0)}"
    if lv.get("?", 0):
        lv_str += f" ?:{lv['?']}"
    ch_str = ", ".join(f"{k}:{v}" for k, v in matrix.get("chapters", {}).items())
    return f"{lv_str}" + (f" | Chương: {ch_str}" if ch_str else "")
