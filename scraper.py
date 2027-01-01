import argparse
import base64
import hashlib
import json
import os
import re
import smtplib
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from analytics import atomic_write_text, save_stats_and_analytics_md
from export_feed import build_and_save_feeds
from pdf_figures import refine_todo_figures
from sources import get_enabled_sources, normalize_drive_url
from tex_tools import (
    detect_grade_and_type,
    format_latex,
    format_matrix_oneliner,
    validate_latex,
)

# ================= CẤU HÌNH =================
GEMINI_API_BASE = "https://generativelanguage.googleapis.com"
VN_TZ = timezone(timedelta(hours=7))

DEFAULT_MAX_FILES = int(os.environ.get("MAX_FILES_PER_RUN", "3") or "3")
MAX_RETRIES_PER_POST = 3
INLINE_PDF_LIMIT_BYTES = 10 * 1024 * 1024  # >10MB chuyển sang Gemini File API
REFINE_FIGURES_ENABLED = os.environ.get("REFINE_FIGURES", "1").strip() != "0"

GEMINI_MODEL_OVERRIDE = os.environ.get("GEMINI_MODEL", "").strip()
EMAIL_SENDER = os.environ.get("EMAIL_SENDER", "").strip()
EMAIL_PASSWORD = os.environ.get("EMAIL_PASSWORD", "").strip()
EMAIL_RECEIVER = os.environ.get("EMAIL_RECEIVER", "").strip()

ENABLED_SOURCE_NAMES = [
    s.strip() for s in os.environ.get("EXAM_SOURCES", "").split(",") if s.strip()
] or None

BASE_DIR = "downloads"
INDEX_FILE = os.path.join(BASE_DIR, "index.md")
STATE_FILE = "processed.json"
CACHE_DIR = ".cache_parts"
RUN_REPORT_FILE = "run_report.json"
ID6_CATALOG_FILE = "id6_catalog.txt"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    )
}

LATEX_PROMPT_TEMPLATE = r"""
Bạn là một chuyên gia soạn thảo tài liệu Toán học bằng LaTeX tại Việt Nam (chuẩn nhóm Toán và LaTeX, gói lệnh ex_test).
Hãy chuyển toàn bộ đề thi trong file PDF này sang mã LaTeX hoàn chỉnh kèm LỜI GIẢI CHI TIẾT cho từng câu.

YÊU CẦU NGHIÊM NGẶT VỀ CẤU TRÚC & ĐỊNH DẠNG:
1. Cấu trúc gói ex_test thuần:
   - Giữ nguyên phân chia các phần của đề (PHẦN I. Trắc nghiệm nhiều phương án lựa chọn, PHẦN II. Trắc nghiệm đúng sai, PHẦN III. Trả lời ngắn) bằng lệnh \textbf{...}.
   - Mỗi câu hỏi đặt trong môi trường \begin{ex}%[Mã ID6] ... \loigiai{...} \end{ex}.
   - Tuyệt đối KHÔNG dùng các lệnh tùy biến ngoài chuẩn như \nhancau.
   - BẮT BUỘC gán mã ID6 hợp lệ lấy CHÍNH XÁC từ BẢNG DANH MỤC ID6 bên dưới, đặt ngay sau \begin{ex} dưới dạng %[Mã ID6] (ví dụ: %[2D1H2-2]). Không tự bịa mã ngoài danh mục!
   - Quy ước thay dấu ? trong danh mục bằng mức độ: N = Nhận biết, H = Thông hiểu, V = Vận dụng, C = Vận dụng cao.

2. Ba dạng câu hỏi và cách đánh dấu đáp án:
   - Trắc nghiệm 4 phương án: dùng \choice, bắt buộc đặt \True ngay trước ĐÚNG 1 phương án đúng.
   - Trắc nghiệm Đúng/Sai: dùng \choiceTF, đặt \True ngay trước các mệnh đề đúng. Trong phần \loigiai{...}, bắt buộc dùng môi trường \begin{itemchoice} \itemch ... \end{itemchoice} với đúng 4 mục \itemch để giải thích rõ từng ý a), b), c), d) là Đúng hay Sai.
   - Trả lời ngắn: dùng \shortans{kết quả} (chỉ ghi số gọn gàng theo chuẩn phiếu tô, tối đa 4 ký tự nếu đề yêu cầu chuẩn THPT, số thập phân dùng dấu phẩy `,`).

3. Lời giải chi tiết (\loigiai{...}):
   - Nếu PDF đã có sẵn lời giải: trích xuất và chuẩn hóa lại cho mạch lạc, đúng cú pháp LaTeX.
   - Nếu PDF chỉ có đề (chưa có lời giải): tự giải chi tiết, chính xác từng bước và TỰ KIỂM TRA LẠI phép tính để kết quả khớp tuyệt đối với đáp án \True hoặc \shortans{}.

4. Quy chuẩn trình bày Toán học:
   - Hệ phương trình / hệ BPT (ngoặc nhọn "và"): dùng \heva{... & ... \\ ... & ...}.
   - Tuyển / nhiều trường hợp (ngoặc vuông "hoặc"): dùng \hoac{... & ... \\ ... & ...}.
   - Dấu phân cách hàng nghìn, hàng triệu: dùng \, (ví dụ: 10\,000; 2\,500\,000).
   - Số thập phân theo chuẩn Việt Nam dùng dấu phẩy đặt trong ngoặc nhọn: 0{,}5; 1{,}25 (riêng trong \shortans{} viết gọn 0,5).
   - Ký hiệu chuẩn: \mathrm{e} cho số Euler, \mathrm{P} cho xác suất, \mathrm{d} cho khoảng cách và vi phân (ví dụ: \mathrm{d}x).
   - Bảng biến thiên / bảng xét dấu: vẽ bằng gói tkz-tab đặt trong môi trường \begin{tikzpicture} ... \end{tikzpicture}.
   - Hình vẽ hình học, đồ thị hàm số: vẽ lại bằng TikZ (\begin{tikzpicture}...\end{tikzpicture}) gọn gàng, rõ nhãn điểm.
   - Nếu hình thực tế / ảnh chụp / đồ thị quá phức tạp cần render lại lượt 2, chèn dòng chú thích chuẩn:
     % TODO_HINH: Trang X - mô tả ngắn nội dung hình gốc

5. Quy tắc xuất kết quả:
   - Chỉ xuất mã LaTeX thuần túy, đầy đủ từ câu đầu đến câu cuối, không bỏ sót câu nào.
   - KHÔNG thêm lời chào, lời giải thích, preamble (\documentclass...) hay cặp dấu ```latex ở đầu và cuối.

================ BẢNG DANH MỤC ID6 CHÍNH THỨC (CTST - GDPT 2018) ================
<<ID6_CATALOG>>
===============================================================================
""".strip()


# ================= HTTP SESSION & MULTI-KEY GEMINI =================
def create_session():
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=2,
        status_forcelist=[500, 502, 503, 504],
        allowed_methods=["GET", "POST", "DELETE"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(HEADERS)
    return session


def collect_gemini_api_keys() -> list[str]:
    """Gom nhiều key theo thứ tự từ GEMINI_API_KEYS và GEMINI_API_KEY[_2.._10]."""
    raw_keys: list[str] = []
    multi = os.environ.get("GEMINI_API_KEYS", "")
    if multi:
        for part in re.split(r"[\s,;]+", multi):
            if part.strip():
                raw_keys.append(part.strip())

    env_names = ["GEMINI_API_KEY"] + [f"GEMINI_API_KEY_{i}" for i in range(2, 11)]
    for name in env_names:
        val = os.environ.get(name, "").strip()
        if val:
            raw_keys.append(val)

    unique: list[str] = []
    for k in raw_keys:
        if k not in unique:
            unique.append(k)
    return unique


def mask_key(key: str, idx: int) -> str:
    tail = key[-4:] if len(key) >= 4 else "****"
    return f"key#{idx + 1}(...{tail})"


class GeminiKeyPool:
    """Quản lý xoay vòng nhiều GEMINI_API_KEY khi hết quota / dính 429."""

    def __init__(self, keys: list[str]):
        self.keys = keys
        self.idx = 0

    def has_keys(self) -> bool:
        return bool(self.keys)

    def current(self) -> tuple[str, str]:
        return self.keys[self.idx], mask_key(self.keys[self.idx], self.idx)

    def rotate(self) -> bool:
        if len(self.keys) <= 1:
            return False
        self.idx = (self.idx + 1) % len(self.keys)
        return True

    def iter_keys_from_current(self):
        for offset in range(len(self.keys)):
            i = (self.idx + offset) % len(self.keys)
            yield i, self.keys[i], mask_key(self.keys[i], i)

    def is_key_rotation_error(self, status_code: int, body_text: str) -> bool:
        if status_code in (429, 403):
            return True
        lower = (body_text or "").lower()
        return any(tok in lower for tok in ("resource_exhausted", "quota", "rate limit", "api_key_invalid"))


def gemini_headers(api_key: str, extra: dict | None = None) -> dict:
    headers = {"x-goog-api-key": api_key}
    if extra:
        headers.update(extra)
    return headers


# ================= ID6 CATALOG =================
def load_id6_catalog(path: str = ID6_CATALOG_FILE) -> tuple[str, set[str], dict[str, str]]:
    if not os.path.exists(path):
        print(f"Cảnh báo: Không tìm thấy {path}, AI sẽ tự đoán ID6.", flush=True)
        return "", set(), {}

    with open(path, "r", encoding="utf-8") as f:
        text = f.read().strip()

    valid_patterns: set[str] = set()
    descriptions: dict[str, str] = {}
    code_re = re.compile(r"^([012][DHC][0-9]\?[1-7]-[0-9])\s*\|\s*(.*)$")
    for line in text.splitlines():
        m = code_re.match(line.strip())
        if m:
            valid_patterns.add(m.group(1))
            descriptions[m.group(1)] = m.group(2).strip()

    print(f"Đã nạp {len(valid_patterns)} mã dạng bài ID6 từ {path}.", flush=True)
    return text, valid_patterns, descriptions


# ================= STATE, CACHE TẠM & INDEX =================
def load_processed() -> dict:
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except json.JSONDecodeError:
        print("File processed.json lỗi cú pháp, khởi tạo lại dict rỗng.", flush=True)
        return {}

    if isinstance(raw, list):
        migrated = {}
        for url in raw:
            if isinstance(url, str):
                migrated[url] = {
                    "title": "",
                    "link": url,
                    "pdf_url": "",
                    "tex_path": "",
                    "status": "done",
                    "attempts": 1,
                    "model": "",
                    "warnings_count": 0,
                    "date": "",
                    "updated_at": "",
                }
        return migrated

    return raw if isinstance(raw, dict) else {}


def save_processed(data: dict) -> None:
    atomic_write_text(STATE_FILE, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def cache_path_for_key(cache_key: str) -> str:
    digest = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:16]
    return os.path.join(CACHE_DIR, f"{digest}.json")


def load_partial_cache(cache_key: str) -> dict | None:
    path = cache_path_for_key(cache_key)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_partial_cache(cache_key: str, model: str, chunks: list[str], now_iso: str) -> None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    payload = {"model": model, "chunks": chunks, "updated_at": now_iso}
    atomic_write_text(cache_path_for_key(cache_key), json.dumps(payload, ensure_ascii=False))


def clear_partial_cache(cache_key: str) -> None:
    path = cache_path_for_key(cache_key)
    if os.path.exists(path):
        try:
            os.unlink(path)
        except OSError:
            pass


def sanitize_slug(name: str, unique_seed: str = "") -> str:
    normalized = unicodedata.normalize("NFD", name)
    no_accents = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    no_accents = no_accents.replace("đ", "d").replace("Đ", "D")
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", no_accents).strip("_").lower()
    slug = slug[:80].rstrip("_") or "de_thi"
    if unique_seed:
        digest = hashlib.md5(unique_seed.encode("utf-8")).hexdigest()[:6]
        slug = f"{slug}_{digest}"
    return slug


def should_process(link: str, processed: dict) -> bool:
    entry = processed.get(link)
    if not entry:
        return True
    status = entry.get("status", "")
    if status in ("done", "no_pdf"):
        return False
    return int(entry.get("attempts", 0)) < MAX_RETRIES_PER_POST


def update_index_markdown(processed: dict) -> None:
    os.makedirs(BASE_DIR, exist_ok=True)
    done_items = [
        v for v in processed.values()
        if isinstance(v, dict) and v.get("status") == "done" and v.get("tex_path")
    ]
    done_items.sort(key=lambda x: (x.get("date", ""), x.get("updated_at", "")), reverse=True)

    lines = [
        "# Danh sách đề thi Toán đã chuyển sang LaTeX (`ex_test`)",
        "",
        "Repository này chỉ lưu file `.tex` và link gốc. Xem thống kê xu hướng tại [analytics.md](./analytics.md).",
        "",
        f"Tổng số đề đã xử lý: **{len(done_items)}**",
        "",
        "| Ngày | Khối / Loại | Tên đề | Ma trận (N/H/V/C) | Thẻ | Link gốc | File `.tex` | Cảnh báo |",
        "| --- | --- | --- | :---: | --- | --- | --- | :---: |",
    ]
    for item in done_items:
        date_str = item.get("date", "")
        grade = item.get("grade", "")
        exam_type = item.get("exam_type", "")
        meta_col = " / ".join(x for x in (grade, exam_type) if x) or "-"
        title = (item.get("title") or "Đề thi").replace("|", "\\|")
        orig_link = item.get("link", "")
        tex_path = item.get("tex_path", "").replace("\\", "/")
        rel_tex = tex_path.removeprefix(f"{BASE_DIR}/")
        warnings_count = int(item.get("warnings_count", 0))
        lv = (item.get("matrix") or {}).get("levels") or {}
        lv_col = f"{lv.get('N', 0)}/{lv.get('H', 0)}/{lv.get('V', 0)}/{lv.get('C', 0)}" if lv else "-"
        tags_col = " ".join(f"`{t}`" for t in (item.get("tags") or [])) or "-"

        orig_md = f"[Bài viết]({orig_link})" if orig_link else ""
        tex_md = f"[{os.path.basename(rel_tex)}](./{rel_tex})"
        warn_md = "OK" if warnings_count == 0 else str(warnings_count)
        lines.append(
            f"| {date_str} | {meta_col} | {title} | {lv_col} | {tags_col} | {orig_md} | {tex_md} | {warn_md} |"
        )

    atomic_write_text(INDEX_FILE, "\n".join(lines) + "\n")


# ================= TẢI PDF =================
def is_valid_pdf(content: bytes) -> bool:
    return b"%PDF" in content[:1024]


def download_pdf_bytes(session, pdf_url: str) -> tuple[bytes, str]:
    normalized_url, drive_id = normalize_drive_url(pdf_url)
    resp = session.get(normalized_url, timeout=90, allow_redirects=True)
    resp.raise_for_status()

    if is_valid_pdf(resp.content):
        return resp.content, resp.url

    if drive_id and b"text/html" in resp.headers.get("Content-Type", "").encode().lower():
        soup = BeautifulSoup(resp.text, "html.parser")
        form = soup.find("form", id="download-form")
        if form and form.get("action"):
            params = {
                inp.get("name"): inp.get("value", "")
                for inp in form.find_all("input")
                if inp.get("name")
            }
            resp2 = session.get(form["action"], params=params, timeout=120, allow_redirects=True)
            resp2.raise_for_status()
            if is_valid_pdf(resp2.content):
                return resp2.content, resp2.url

        fallback_url = f"https://drive.usercontent.google.com/download?id={drive_id}&export=download&confirm=t"
        resp3 = session.get(fallback_url, timeout=120, allow_redirects=True)
        resp3.raise_for_status()
        if is_valid_pdf(resp3.content):
            return resp3.content, resp3.url

    raise ValueError("File tải về không phải PDF hợp lệ (có thể bị khóa/trang HTML/link lỗi).")


# ================= GEMINI API (XOAY VÒNG KEY + CACHE CHUNK) =================
def get_available_models(session, api_key: str) -> list[str]:
    url = f"{GEMINI_API_BASE}/v1beta/models"
    resp = session.get(url, headers=gemini_headers(api_key), timeout=30)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")

    skip_keywords = (
        "tts", "image", "imagen", "veo", "embedding", "aqa", "audio",
        "live", "transcribe", "computer-use", "robotics", "nano-banana", "customtools",
    )
    models = []
    for m in resp.json().get("models", []):
        methods = m.get("supportedGenerationMethods", [])
        name = m.get("name", "").replace("models/", "")
        if "generateContent" in methods and "gemini" in name:
            if not any(kw in name for kw in skip_keywords):
                models.append(name)

    preferred = []
    if GEMINI_MODEL_OVERRIDE:
        preferred.append(GEMINI_MODEL_OVERRIDE)
    preferred.extend([
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
        "gemini-3.8-flash",
        "gemini-pro-latest",
    ])

    ordered = []
    for m in preferred:
        if m in models and m not in ordered:
            ordered.append(m)
    others = [m for m in models if m not in ordered]
    return ordered + others


def upload_pdf_via_file_api(session, api_key: str, pdf_bytes: bytes, display_name: str = "exam.pdf"):
    start_url = f"{GEMINI_API_BASE}/upload/v1beta/files"
    init_headers = gemini_headers(api_key, {
        "X-Goog-Upload-Protocol": "resumable",
        "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(len(pdf_bytes)),
        "X-Goog-Upload-Header-Content-Type": "application/pdf",
        "Content-Type": "application/json",
    })
    init_resp = session.post(
        start_url,
        headers=init_headers,
        json={"file": {"display_name": display_name}},
        timeout=60,
    )
    if init_resp.status_code != 200:
        raise RuntimeError(f"Lỗi khởi tạo Gemini File API (HTTP {init_resp.status_code}): {init_resp.text[:300]}")

    upload_url = init_resp.headers.get("X-Goog-Upload-URL")
    if not upload_url:
        raise RuntimeError("Không nhận được X-Goog-Upload-URL từ Gemini File API.")

    upload_resp = session.post(
        upload_url,
        headers={
            "Content-Length": str(len(pdf_bytes)),
            "X-Goog-Upload-Offset": "0",
            "X-Goog-Upload-Command": "upload, finalize",
        },
        data=pdf_bytes,
        timeout=180,
    )
    if upload_resp.status_code != 200:
        raise RuntimeError(f"Lỗi upload PDF (HTTP {upload_resp.status_code}): {upload_resp.text[:300]}")

    file_info = upload_resp.json().get("file", {})
    file_name = file_info.get("name", "")
    file_uri = file_info.get("uri", "")
    state = file_info.get("state", "ACTIVE")

    for _ in range(15):
        if state == "ACTIVE":
            break
        if state == "FAILED":
            raise RuntimeError("Gemini File API báo xử lý PDF thất bại.")
        time.sleep(2)
        poll_resp = session.get(f"{GEMINI_API_BASE}/v1beta/{file_name}", headers=gemini_headers(api_key), timeout=30)
        if poll_resp.status_code == 200:
            info = poll_resp.json()
            state = info.get("state", state)
            file_uri = info.get("uri", file_uri)

    if state != "ACTIVE" or not file_uri:
        raise RuntimeError(f"PDF trên Gemini File API chưa sẵn sàng (state={state}).")

    print(f"  -> Đã upload PDF lớn ({len(pdf_bytes) / 1024 / 1024:.1f} MB) qua File API: {file_name}", flush=True)
    return file_name, file_uri


def delete_uploaded_file(session, api_key: str, file_name: str) -> None:
    if not file_name:
        return
    try:
        session.delete(f"{GEMINI_API_BASE}/v1beta/{file_name}", headers=gemini_headers(api_key), timeout=30)
    except Exception:
        pass


def extract_response_text(candidate: dict) -> str:
    parts = candidate.get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts if not p.get("thought") and p.get("text"))


def generate_with_image(session, key_pool: GeminiKeyPool, model_name: str, prompt: str, b64_img: str, mime_type: str = "image/png") -> str:
    endpoint = f"{GEMINI_API_BASE}/v1beta/models/{model_name}:generateContent"
    payload = {
        "contents": [{
            "role": "user",
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": mime_type, "data": b64_img}},
            ],
        }],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 8192},
    }
    last_err = ""
    for k_idx, api_key, label in key_pool.iter_keys_from_current():
        resp = session.post(
            endpoint,
            headers=gemini_headers(api_key, {"Content-Type": "application/json"}),
            json=payload,
            timeout=120,
        )
        if resp.status_code == 200:
            key_pool.idx = k_idx
            cands = resp.json().get("candidates") or []
            if not cands:
                raise RuntimeError("Không có candidate cho lượt vẽ lại hình.")
            return extract_response_text(cands[0])
        last_err = f"[{label}][{model_name}] HTTP {resp.status_code}: {resp.text[:200]}"
        if key_pool.is_key_rotation_error(resp.status_code, resp.text):
            continue
        break
    raise RuntimeError(last_err)


def _convert_with_single_key(
    session,
    key_pool: GeminiKeyPool,
    api_key: str,
    key_label: str,
    pdf_bytes: bytes,
    prompt_text: str,
    cache_key: str,
    now_iso: str,
) -> tuple[str, str]:
    models_to_try = get_available_models(session, api_key)
    if not models_to_try:
        raise RuntimeError(f"[{key_label}] Không tìm thấy model Gemini khả dụng.")
    print(f"  -> [{key_label}] Model ưu tiên: {models_to_try[:5]}", flush=True)

    uploaded_file_name = None
    try:
        if len(pdf_bytes) > INLINE_PDF_LIMIT_BYTES:
            uploaded_file_name, file_uri = upload_pdf_via_file_api(session, api_key, pdf_bytes)
            pdf_part = {"file_data": {"mime_type": "application/pdf", "file_uri": file_uri}}
        else:
            b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
            pdf_part = {"inline_data": {"mime_type": "application/pdf", "data": b64_pdf}}

        cached = load_partial_cache(cache_key)
        last_error = ""
        last_status = 0
        last_body = ""

        for model in models_to_try[:5]:
            endpoint = f"{GEMINI_API_BASE}/v1beta/models/{model}:generateContent"
            contents = [{"role": "user", "parts": [{"text": prompt_text}, pdf_part]}]
            saved_chunks: list[str] = []

            if cached and cached.get("model") == model and cached.get("chunks"):
                saved_chunks = list(cached["chunks"])
                print(f"  -> Khôi phục {len(saved_chunks)} phần từ cache tạm ({model}).", flush=True)
                for idx_c, ch in enumerate(saved_chunks):
                    contents.append({"role": "model", "parts": [{"text": ch}]})
                    if idx_c == len(saved_chunks) - 1:
                        contents.append({
                            "role": "user",
                            "parts": [{
                                "text": (
                                    "Bạn vừa bị ngắt giữa chừng do giới hạn độ dài. Hãy viết tiếp chính xác "
                                    "từ ký tự cuối cùng vừa dừng cho đến hết đề thi, KHÔNG lặp lại phần đã viết "
                                    "và KHÔNG thêm lời giải thích."
                                )
                            }],
                        })

            model_ok = True
            start_part = len(saved_chunks) + 1
            for part_idx in range(start_part, 7):
                payload = {
                    "contents": contents,
                    "generationConfig": {"temperature": 0.1, "maxOutputTokens": 65536},
                }
                resp = session.post(
                    endpoint,
                    headers=gemini_headers(api_key, {"Content-Type": "application/json"}),
                    json=payload,
                    timeout=300,
                )
                if resp.status_code != 200:
                    last_status = resp.status_code
                    last_body = resp.text[:300]
                    last_error = f"[{key_label}][{model}] HTTP {resp.status_code}: {last_body}"
                    print(f"  -> {model} thất bại ({resp.status_code})", flush=True)
                    model_ok = False
                    if key_pool.is_key_rotation_error(resp.status_code, resp.text):
                        raise QuotaOrAuthError(last_error)
                    break

                data = resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    feedback = data.get("promptFeedback", {})
                    last_error = f"[{key_label}][{model}] Không có candidate (promptFeedback={feedback})"
                    model_ok = False
                    break

                candidate = candidates[0]
                finish_reason = candidate.get("finishReason", "STOP")
                chunk = extract_response_text(candidate)
                if part_idx == 1:
                    chunk = re.sub(r"^\s*```(?:latex|tex)?\s*", "", chunk, flags=re.IGNORECASE)

                saved_chunks.append(chunk)
                save_partial_cache(cache_key, model, saved_chunks, now_iso)
                print(
                    f"  -> [{key_label}][{model}] Phần {part_idx} xong "
                    f"(finishReason={finish_reason}, {len(chunk)} ký tự)",
                    flush=True,
                )

                if finish_reason != "MAX_TOKENS" or not chunk.strip():
                    break

                print("  -> Đề dài bị cắt ngang, đang yêu cầu viết tiếp...", flush=True)
                contents.append({"role": "model", "parts": [{"text": chunk}]})
                contents.append({
                    "role": "user",
                    "parts": [{
                        "text": (
                            "Bạn vừa bị ngắt giữa chừng do giới hạn độ dài. Hãy viết tiếp chính xác "
                            "từ ký tự cuối cùng vừa dừng cho đến hết đề thi, KHÔNG lặp lại phần đã viết "
                            "và KHÔNG thêm lời giải thích."
                        )
                    }],
                })

            final_latex = re.sub(r"\s*```\s*$", "", "".join(saved_chunks)).strip()
            if model_ok and final_latex:
                clear_partial_cache(cache_key)
                print(f"  -> Hoàn tất bằng {model} ({len(final_latex)} ký tự)", flush=True)
                return final_latex, model

        if key_pool.is_key_rotation_error(last_status, last_body):
            raise QuotaOrAuthError(last_error)
        raise RuntimeError(last_error or f"[{key_label}] Tất cả model Gemini đều thất bại.")
    finally:
        if uploaded_file_name:
            delete_uploaded_file(session, api_key, uploaded_file_name)


class QuotaOrAuthError(RuntimeError):
    pass


def convert_pdf_to_latex(
    session,
    key_pool: GeminiKeyPool,
    pdf_bytes: bytes,
    prompt_text: str,
    cache_key: str,
    now_iso: str,
) -> tuple[str, str]:
    if not key_pool.has_keys():
        raise ValueError("Chưa cấu hình GEMINI_API_KEY (hoặc GEMINI_API_KEYS) trong Secrets!")

    last_err = ""
    for k_idx, api_key, key_label in key_pool.iter_keys_from_current():
        try:
            latex_text, model = _convert_with_single_key(
                session, key_pool, api_key, key_label, pdf_bytes, prompt_text, cache_key, now_iso
            )
            key_pool.idx = k_idx
            return latex_text, model
        except QuotaOrAuthError as e:
            last_err = str(e)
            print(f"  -> {key_label} hết quota / bị giới hạn, xoay sang key tiếp theo...", flush=True)
            continue
        except Exception as e:
            last_err = str(e)
            if key_pool.is_key_rotation_error(0, last_err):
                print(f"  -> {key_label} lỗi quota/key, xoay sang key tiếp theo...", flush=True)
                continue
            raise
    raise RuntimeError(last_err or "Tất cả GEMINI_API_KEY đều thất bại.")


# ================= HEADER, EMAIL, SUMMARY & PR REPORT =================
def build_tex_header(
    post,
    pdf_url: str,
    date_str: str,
    model: str,
    grade: str,
    exam_type: str,
    auto_fixes: int,
    refined_figs: int,
    validation: dict,
) -> str:
    stats = validation["stats"]
    matrix_line = format_matrix_oneliner(validation["matrix"])
    tags_str = " ".join(validation["tags"]) or "(không có)"
    lines = [
        "% ====================================================================",
        f"% Tiêu đề    : {post.title}",
        f"% Nguồn      : {post.source}",
        f"% Link gốc   : {post.link}",
        f"% PDF nguồn  : {pdf_url}",
        f"% Khối/Loại  : {grade} / {exam_type}",
        f"% Thẻ        : {tags_str}",
        f"% Ngày tạo   : {date_str} (Asia/Ho_Chi_Minh)",
        f"% Model AI   : {model}",
        f"% Số câu     : {stats['total_ex']} | Hình TODO còn lại: {stats['todo_hinh']} | TikZ lượt 2: {refined_figs}",
        f"% Auto-fix   : {auto_fixes} chỗ (0 tốn token) | Cảnh báo: {stats['warnings_count']}",
        f"% Ma trận    : {matrix_line}",
    ]
    for w in validation["warnings"][:15]:
        lines.append(f"% [CANH BAO] {w}")
    lines.append("% ====================================================================")
    return "\n".join(lines) + "\n\n"


def send_email_notification(today_str: str, new_exams: list[dict]) -> None:
    if not (EMAIL_SENDER and EMAIL_PASSWORD and EMAIL_RECEIVER):
        print("Chưa cấu hình đủ Secrets Email -> Bỏ qua bước gửi mail.", flush=True)
        return

    msg = EmailMessage()
    msg["Subject"] = f"[ToanMath Auto] {len(new_exams)} đề thi LaTeX mới ({today_str})"
    msg["From"] = EMAIL_SENDER
    msg["To"] = EMAIL_RECEIVER

    lines = [f"Hệ thống đã tự động chuyển đổi {len(new_exams)} đề thi mới ngày {today_str} (chỉ lưu .tex và link gốc):\n"]
    for idx, exam in enumerate(new_exams, 1):
        stats = exam["validation"]["stats"]
        lines.append(f"{idx}. [{exam['grade']} - {exam['exam_type']}] {exam['title']}")
        lines.append(f"   - Link gốc: {exam['link']}")
        lines.append(f"   - File .tex: {exam['tex_path']}")
        lines.append(f"   - Ma trận: {format_matrix_oneliner(exam['validation']['matrix'])}")
        lines.append(f"   - Thẻ: {' '.join(exam['validation']['tags']) or '-'}")
        lines.append(
            f"   - Model: {exam['model']} | Số câu: {stats['total_ex']} | "
            f"TikZ lượt 2: {exam['refined_figures']} | TODO hình: {stats['todo_hinh']} | "
            f"Cảnh báo: {stats['warnings_count']}"
        )
        for w in exam["validation"]["warnings"][:5]:
            lines.append(f"     * {w}")
        lines.append("")
    lines.append("Các file .tex đã được đính kèm bên dưới.")
    msg.set_content("\n".join(lines), charset="utf-8")

    for exam in new_exams:
        with open(exam["tex_path"], "rb") as f:
            msg.add_attachment(
                f.read(),
                maintype="text",
                subtype="plain",
                filename=os.path.basename(exam["tex_path"]),
            )
            msg.get_payload()[-1].set_param("charset", "utf-8")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(EMAIL_SENDER, EMAIL_PASSWORD)
        smtp.send_message(msg)
    print(f"Đã gửi email tới {EMAIL_RECEIVER}.", flush=True)


def build_markdown_report(today_str: str, completed_exams: list[dict], skipped_or_failed: list[str]) -> str:
    lines = [f"### ToanMath Auto — {today_str}", ""]
    if completed_exams:
        lines.extend([
            "| Khối / Loại | Đề thi | Ma trận (N/H/V/C) | Thẻ | Model | Auto-fix | TikZ L2 | Cảnh báo | Link gốc |",
            "| --- | --- | :---: | --- | --- | :---: | :---: | :---: | --- |",
        ])
        for ex in completed_exams:
            st = ex["validation"]["stats"]
            lv = ex["validation"]["matrix"]["levels"]
            lv_col = f"{lv['N']}/{lv['H']}/{lv['V']}/{lv['C']}"
            tags_col = " ".join(f"`{t}`" for t in ex["validation"]["tags"]) or "-"
            lines.append(
                f"| {ex['grade']} / {ex['exam_type']} | {ex['title']} | {lv_col} | {tags_col} | "
                f"`{ex['model']}` | {ex['auto_fixes']} | {ex['refined_figures']} | "
                f"{st['warnings_count']} | [Mở bài]({ex['link']}) |"
            )
        lines.append("")
        for ex in completed_exams:
            if ex["validation"]["warnings"]:
                lines.append(f"**Cảnh báo cho `{os.path.basename(ex['tex_path'])}`:**")
                for w in ex["validation"]["warnings"][:10]:
                    lines.append(f"- {w}")
                lines.append("")
    else:
        lines.append("Không có đề thi mới được chuyển đổi trong lượt chạy này.")

    if skipped_or_failed:
        lines.extend(["", "**Bỏ qua / lỗi:**"])
        for msg in skipped_or_failed:
            lines.append(f"- {msg}")
    return "\n".join(lines) + "\n"


def write_github_summary(md_report: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    with open(summary_path, "a", encoding="utf-8") as f:
        f.write(md_report)


def write_run_report(today_str: str, completed_exams: list[dict], md_report: str) -> None:
    has_warnings = any(ex["validation"]["stats"]["warnings_count"] > 0 for ex in completed_exams)
    has_todo_hinh = any(ex["validation"]["stats"]["todo_hinh"] > 0 for ex in completed_exams)
    labels = []
    if completed_exams:
        if has_warnings:
            labels.append("needs-fix")
        if has_todo_hinh:
            labels.append("todo-hinh")
        if not has_warnings and not has_todo_hinh:
            labels.append("ready")

    report = {
        "date": today_str,
        "count": len(completed_exams),
        "new_tex_files": [ex["tex_path"].replace("\\", "/") for ex in completed_exams],
        "labels": labels,
        "pr_title": f"Auto: Thêm {len(completed_exams)} đề thi LaTeX ({today_str})",
        "pr_body_md": md_report,
    }
    atomic_write_text(RUN_REPORT_FILE, json.dumps(report, ensure_ascii=False, indent=2) + "\n")


# ================= CHẠY CHÍNH =================
def main():
    parser = argparse.ArgumentParser(description="Auto scrape exams and convert to ex_test LaTeX.")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ quét bài và tìm link PDF, không gọi Gemini hay lưu state.")
    parser.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES, help="Số đề tối đa mỗi lượt chạy.")
    parser.add_argument("--no-refine-figures", action="store_true", help="Tắt lượt 2 render PDF vẽ lại hình TODO_HINH.")
    args = parser.parse_args()

    dry_run = args.dry_run or os.environ.get("DRY_RUN") == "1"
    refine_figures = REFINE_FIGURES_ENABLED and not args.no_refine_figures

    today_str = datetime.now(VN_TZ).strftime("%Y-%m-%d")
    now_iso = datetime.now(VN_TZ).isoformat(timespec="seconds")
    day_dir = os.path.join(BASE_DIR, today_str)

    session = create_session()
    key_pool = GeminiKeyPool(collect_gemini_api_keys())
    if not dry_run:
        print(f"Số GEMINI_API_KEY đã nạp: {len(key_pool.keys)}", flush=True)

    id6_text, valid_id6_patterns, id6_descriptions = load_id6_catalog()
    prompt_text = LATEX_PROMPT_TEMPLATE.replace("<<ID6_CATALOG>>", id6_text or "(Không có bảng danh mục)")

    processed = load_processed()
    sources = get_enabled_sources(ENABLED_SOURCE_NAMES)
    source_map = {s.name: s for s in sources}

    all_posts = []
    for src in sources:
        try:
            all_posts.extend(src.fetch_recent_posts(session))
        except Exception as e:
            print(f"[{src.name}] Lỗi quét bài: {e}", flush=True)

    new_posts = [p for p in all_posts if should_process(p.link, processed)]
    print(f"Tổng số bài cần xử lý mới/retry: {len(new_posts)}", flush=True)

    if not new_posts:
        md = build_markdown_report(today_str, [], [])
        write_github_summary(md)
        write_run_report(today_str, [], md)
        return

    completed_exams = []
    skipped_or_failed = []

    for post in new_posts:
        if len(completed_exams) >= args.max_files:
            break

        src = source_map.get(post.source)
        if not src:
            continue

        link = post.link
        prev = processed.get(link, {})
        attempts = int(prev.get("attempts", 0)) + 1

        print(f"\nĐang xử lý ({attempts}/{MAX_RETRIES_PER_POST}) [{post.source}]: {post.title}", flush=True)
        try:
            pdf_url = src.find_pdf_url(session, link)
            if not pdf_url:
                print("  -> Không tìm thấy link PDF trong bài này.", flush=True)
                skipped_or_failed.append(f"Không có PDF: {post.title}")
                if not dry_run:
                    processed[link] = {
                        "source": post.source,
                        "title": post.title,
                        "link": link,
                        "pdf_url": "",
                        "tex_path": "",
                        "status": "no_pdf",
                        "attempts": attempts,
                        "model": "",
                        "warnings_count": 0,
                        "date": today_str,
                        "updated_at": now_iso,
                    }
                    save_processed(processed)
                continue

            print(f"  -> Tìm thấy PDF: {pdf_url}", flush=True)
            if dry_run:
                continue

            pdf_bytes, final_pdf_url = download_pdf_bytes(session, pdf_url)
            print(f"  -> Tải PDF vào RAM thành công ({len(pdf_bytes) / 1024:.0f} KB, không lưu vào repo).", flush=True)

            print("  -> Đang gọi Gemini API chuyển sang LaTeX...", flush=True)
            raw_latex, used_model = convert_pdf_to_latex(
                session, key_pool, pdf_bytes, prompt_text, cache_key=link, now_iso=now_iso
            )

            # Auto-formatter thuần Python (0 tốn token)
            formatted_latex, auto_fixes = format_latex(raw_latex)
            print(f"  -> Auto-formatter Python: đã chuẩn hóa {auto_fixes} vị trí (0 token).", flush=True)

            # Lượt 2: Render trang chứa % TODO_HINH nét cao -> gửi Gemini vẽ lại TikZ
            refined_figs = 0
            if refine_figures and "TODO_HINH" in formatted_latex:
                formatted_latex, refined_figs, _attempted = refine_todo_figures(
                    pdf_bytes,
                    formatted_latex,
                    lambda p, b64, mime_type="image/png": generate_with_image(
                        session, key_pool, used_model, p, b64, mime_type=mime_type
                    ),
                )
                if refined_figs:
                    formatted_latex, extra_fixes = format_latex(formatted_latex)
                    auto_fixes += extra_fixes

            validation = validate_latex(formatted_latex, valid_id6_patterns, id6_descriptions)
            grade, exam_type = detect_grade_and_type(post.title, validation["matrix"])

            os.makedirs(day_dir, exist_ok=True)
            base_name = sanitize_slug(post.title, unique_seed=link)
            tex_path = os.path.join(day_dir, f"{base_name}.tex")

            header = build_tex_header(
                post, final_pdf_url, today_str, used_model,
                grade, exam_type, auto_fixes, refined_figs, validation,
            )
            atomic_write_text(tex_path, header + formatted_latex + "\n")

            stats = validation["stats"]
            print(
                f"  -> Đã lưu {tex_path} | {grade}/{exam_type} | câu={stats['total_ex']} | "
                f"TikZ L2={refined_figs} | TODO hình={stats['todo_hinh']} | cảnh báo={stats['warnings_count']}",
                flush=True,
            )
            for w in validation["warnings"][:10]:
                print(f"     [WARN] {w}", flush=True)

            processed[link] = {
                "source": post.source,
                "title": post.title,
                "link": link,
                "pdf_url": final_pdf_url,
                "tex_path": tex_path.replace("\\", "/"),
                "status": "done",
                "attempts": attempts,
                "model": used_model,
                "grade": grade,
                "exam_type": exam_type,
                "tags": validation["tags"],
                "matrix": validation["matrix"],
                "total_ex": stats["total_ex"],
                "todo_hinh": stats["todo_hinh"],
                "auto_fixes": auto_fixes,
                "refined_figures": refined_figs,
                "warnings_count": stats["warnings_count"],
                "date": today_str,
                "updated_at": now_iso,
            }
            save_processed(processed)
            update_index_markdown(processed)
            save_stats_and_analytics_md(processed)
            build_and_save_feeds(processed)

            completed_exams.append({
                "title": post.title,
                "link": link,
                "pdf_url": final_pdf_url,
                "tex_path": tex_path,
                "model": used_model,
                "grade": grade,
                "exam_type": exam_type,
                "auto_fixes": auto_fixes,
                "refined_figures": refined_figs,
                "validation": validation,
            })

            time.sleep(5)

        except Exception as e:
            err_msg = str(e)
            print(f"  -> Lỗi: {err_msg}", flush=True)
            skipped_or_failed.append(f"Lỗi `{post.title}`: {err_msg[:150]}")
            if not dry_run:
                processed[link] = {
                    "source": post.source,
                    "title": post.title,
                    "link": link,
                    "pdf_url": prev.get("pdf_url", ""),
                    "tex_path": "",
                    "status": "failed",
                    "attempts": attempts,
                    "last_error": err_msg[:300],
                    "model": "",
                    "warnings_count": 0,
                    "date": today_str,
                    "updated_at": now_iso,
                }
                save_processed(processed)

    if dry_run:
        print("\n[DRY-RUN] Hoàn tất kiểm tra.", flush=True)
        return

    md_report = build_markdown_report(today_str, completed_exams, skipped_or_failed)
    write_github_summary(md_report)
    write_run_report(today_str, completed_exams, md_report)

    if completed_exams:
        try:
            send_email_notification(today_str, completed_exams)
        except Exception as e:
            print(f"Cảnh báo: Gửi email thất bại ({e}), nhưng vẫn giữ kết quả.", flush=True)


if __name__ == "__main__":
    main()
