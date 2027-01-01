import base64
import re

from tex_tools import count_braces_balance, parse_todo_hinh, strip_latex_comments

TIKZ_REWRITE_PROMPT = r"""
Bạn là chuyên gia vẽ hình Toán học bằng TikZ (LaTeX Việt Nam, gói tikz / tkz-euclide / tkz-tab).
Hãy nhìn ảnh trang đề thi PDF đính kèm và vẽ lại ĐÚNG hình/đồ thị được mô tả dưới đây bằng mã TikZ gọn gàng, chính xác tỷ lệ và nhãn điểm.

MÔ TẢ HÌNH CẦN VẼ LẠI:
{description}

QUY TẮC NGHIÊM NGẶT:
- Chỉ trả về DUY NHẤT một khối \begin{{tikzpicture}} ... \end{{tikzpicture}} hoàn chỉnh, biên dịch được ngay.
- KHÔNG thêm lời giải thích, KHÔNG thêm cặp dấu ```latex.
- Nếu đây là ảnh chụp thực tế / bản vẽ quá phức tạp không thể vẽ lại trung thực bằng TikZ (ví dụ ảnh phong cảnh, người, máy móc 3D phức tạp), trả về đúng 1 từ: SKIP
""".strip()


def render_pdf_page_png(pdf_bytes: bytes, page_number: int, dpi: int = 200) -> bytes | None:
    """Render 1 trang PDF (1-indexed) ra PNG trong RAM bằng PyMuPDF."""
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return None

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        if page_number < 1 or page_number > doc.page_count:
            return None
        page = doc[page_number - 1]
        zoom = dpi / 72.0
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        return pix.tobytes("png")
    finally:
        doc.close()


def _is_valid_tikz_block(code: str) -> bool:
    clean = strip_latex_comments(code)
    opens = len(re.findall(r"\\begin\{tikzpicture\}", clean))
    closes = len(re.findall(r"\\end\{tikzpicture\}", clean))
    if opens < 1 or opens != closes:
        return False
    return count_braces_balance(clean) == 0


def refine_todo_figures(
    pdf_bytes: bytes,
    latex_code: str,
    generate_with_image_fn,
    max_figures: int = 5,
    dpi: int = 200,
) -> tuple[str, int, int]:
    """
    Với mỗi comment % TODO_HINH: Trang X - mô tả:
      - Render trang X thành ảnh PNG nét cao trong RAM
      - Gọi AI lượt 2 để vẽ lại riêng khối tikzpicture
      - Thay thế nếu code TikZ hợp lệ và cân bằng ngoặc
    Trả về: (latex_mới, số_hình_đã_thay, số_hình_đã_thử)
    """
    todo_items = parse_todo_hinh(latex_code)
    if not todo_items:
        return latex_code, 0, 0

    try:
        import fitz  # noqa: F401
    except ImportError:
        print("  -> Chưa cài PyMuPDF (fitz), bỏ qua lượt 2 vẽ lại hình % TODO_HINH.", flush=True)
        return latex_code, 0, 0

    page_cache: dict[int, bytes | None] = {}
    replaced = 0
    attempted = 0
    updated_code = latex_code

    # Duyệt ngược từ cuối file để không lệch offset nếu thay thế theo vị trí
    for item in reversed(todo_items[:max_figures]):
        page_no = item["page"]
        desc = item["description"] or "Hình vẽ / đồ thị trong câu hỏi"
        if not page_no:
            continue

        if page_no not in page_cache:
            page_cache[page_no] = render_pdf_page_png(pdf_bytes, page_no, dpi=dpi)
        png_bytes = page_cache[page_no]
        if not png_bytes:
            continue

        attempted += 1
        print(f"  -> [Lượt 2 hình] Đang vẽ lại hình trang {page_no}: {desc[:60]}", flush=True)
        b64_png = base64.b64encode(png_bytes).decode("utf-8")
        prompt = TIKZ_REWRITE_PROMPT.format(description=desc)
        try:
            reply = generate_with_image_fn(prompt, b64_png, mime_type="image/png")
        except Exception as e:
            print(f"     Lượt 2 hình trang {page_no} lỗi ({e}), giữ nguyên TODO_HINH.", flush=True)
            continue

        cleaned = re.sub(r"^\s*```(?:latex|tex)?\s*", "", reply.strip(), flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```\s*$", "", cleaned).strip()

        if not cleaned or cleaned.upper() == "SKIP":
            print(f"     Trang {page_no}: giữ TODO_HINH (AI đánh dấu SKIP).", flush=True)
            continue

        match = re.search(r"(\\begin\{tikzpicture\}.*\\end\{tikzpicture\})", cleaned, flags=re.DOTALL)
        if not match:
            print(f"     Trang {page_no}: không thấy khối tikzpicture hợp lệ, giữ TODO_HINH.", flush=True)
            continue

        tikz_block = match.group(1).strip()
        if not _is_valid_tikz_block(tikz_block):
            print(f"     Trang {page_no}: khối tikzpicture lệch ngoặc/env, giữ TODO_HINH.", flush=True)
            continue

        note = f"% [Auto-TikZ từ trang {page_no}] {desc}\n{tikz_block}"
        updated_code = updated_code[:item["start"]] + note + updated_code[item["end"]:]
        replaced += 1
        print(f"     Trang {page_no}: đã thay thế TODO_HINH bằng TikZ!", flush=True)

    return updated_code, replaced, attempted
