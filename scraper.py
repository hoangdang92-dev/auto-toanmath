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
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ================= CẤU HÌNH =================
BASE_SITE = "https://toanmath.com"
HOME_URL = f"{BASE_SITE}/"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com"
VN_TZ = timezone(timedelta(hours=7))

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
MAX_FILES_PER_RUN = 3
MAX_RETRIES_PER_POST = 3
INLINE_PDF_LIMIT_BYTES = 10 * 1024 * 1024  # >10MB chuyển sang Gemini File API

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL_OVERRIDE = os.environ.get("GEMINI_MODEL", "").strip()
EMAIL_SENDER = os.environ.get("EMAIL_SENDER", "").strip()
EMAIL_PASSWORD = os.environ.get("EMAIL_PASSWORD", "").strip()
EMAIL_RECEIVER = os.environ.get("EMAIL_RECEIVER", "").strip()

BASE_DIR = "downloads"
INDEX_FILE = os.path.join(BASE_DIR, "index.md")
STATE_FILE = "processed.json"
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
   - Nếu hình thực tế / ảnh chụp quá phức tạp không thể vẽ lại chính xác bằng TikZ, chèn dòng chú thích chuẩn:
     % TODO_HINH: Trang X - mô tả ngắn nội dung hình gốc

5. Quy tắc xuất kết quả:
   - Chỉ xuất mã LaTeX thuần túy, đầy đủ từ câu đầu đến câu cuối, không bỏ sót câu nào.
   - KHÔNG thêm lời chào, lời giải thích, preamble (\documentclass...) hay cặp dấu ```latex ở đầu và cuối.

================ BẢNG DANH MỤC ID6 CHÍNH THỨC (CTST - GDPT 2018) ================
<<ID6_CATALOG>>
===============================================================================
""".strip()


# ================= HTTP SESSION & ID6 CATALOG =================
def create_session():
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=2,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "POST", "DELETE"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(HEADERS)
    return session


def load_id6_catalog(path=ID6_CATALOG_FILE):
    if not os.path.exists(path):
        print(f"Cảnh báo: Không tìm thấy {path}, AI sẽ tự đoán ID6.", flush=True)
        return "", set()

    with open(path, "r", encoding="utf-8") as f:
        text = f.read().strip()

    valid_patterns = set()
    code_re = re.compile(r"^([012][DHC][0-9]\?[1-7]-[0-9])\s*\|")
    for line in text.splitlines():
        m = code_re.match(line.strip())
        if m:
            valid_patterns.add(m.group(1))

    print(f"Đã nạp {len(valid_patterns)} mã dạng bài ID6 từ {path}.", flush=True)
    return text, valid_patterns


# ================= QUẢN LÝ TRẠNG THÁI & TÊN FILE =================
def load_processed():
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except json.JSONDecodeError:
        print("File processed.json lỗi cú pháp, khởi tạo lại dict rỗng.", flush=True)
        return {}

    # Tương thích ngược nếu processed.json cũ là list URL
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


def save_processed(data):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)


def sanitize_slug(name, unique_seed=""):
    normalized = unicodedata.normalize("NFD", name)
    no_accents = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    no_accents = no_accents.replace("đ", "d").replace("Đ", "D")
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", no_accents).strip("_").lower()
    slug = slug[:80].rstrip("_") or "de_thi"
    if unique_seed:
        digest = hashlib.md5(unique_seed.encode("utf-8")).hexdigest()[:6]
        slug = f"{slug}_{digest}"
    return slug


def should_process(link, processed):
    entry = processed.get(link)
    if not entry:
        return True
    status = entry.get("status", "")
    if status in ("done", "no_pdf"):
        return False
    attempts = int(entry.get("attempts", 0))
    return attempts < MAX_RETRIES_PER_POST


def update_index_markdown(processed):
    os.makedirs(BASE_DIR, exist_ok=True)
    done_items = [
        v for v in processed.values()
        if isinstance(v, dict) and v.get("status") == "done" and v.get("tex_path")
    ]
    done_items.sort(key=lambda x: (x.get("date", ""), x.get("updated_at", "")), reverse=True)

    lines = [
        "# Danh sách đề thi Toán đã chuyển sang LaTeX (`ex_test`)",
        "",
        "Repository này chỉ lưu file `.tex` và link gốc để giữ dung lượng gọn nhẹ.",
        "",
        f"Tổng số đề đã xử lý: **{len(done_items)}**",
        "",
        "| Ngày | Tên đề | Link gốc | PDF nguồn | File `.tex` | Cảnh báo |",
        "| --- | --- | --- | --- | --- | :---: |",
    ]
    for item in done_items:
        date_str = item.get("date", "")
        title = (item.get("title") or "Đề thi").replace("|", "\\|")
        orig_link = item.get("link", "")
        pdf_link = item.get("pdf_url", "")
        tex_path = item.get("tex_path", "").replace("\\", "/")
        rel_tex = tex_path.removeprefix(f"{BASE_DIR}/")
        warnings_count = item.get("warnings_count", 0)

        orig_md = f"[Bài viết]({orig_link})" if orig_link else ""
        pdf_md = f"[Link PDF]({pdf_link})" if pdf_link else ""
        tex_md = f"[{os.path.basename(rel_tex)}](./{rel_tex})"
        warn_md = "OK" if warnings_count == 0 else str(warnings_count)
        lines.append(f"| {date_str} | {title} | {orig_md} | {pdf_md} | {tex_md} | {warn_md} |")

    with open(INDEX_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


# ================= QUÉT BÀI & TẢI PDF =================
def match_exam_title(title):
    title_lower = title.lower().strip()
    if MULTI_EXAM_RE.search(title_lower):
        return False
    return (
        any(kw in title_lower for kw in INCLUDE_KEYWORDS)
        and not any(kw in title_lower for kw in EXCLUDE_KEYWORDS)
    )


def fetch_posts_from_homepage(session):
    print(f"Đang quét trang chủ: {HOME_URL}", flush=True)
    resp = session.get(HOME_URL, timeout=30)
    print(f"Mã phản hồi trang chủ: {resp.status_code}", flush=True)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    posts = []
    all_titles = []
    seen = set()

    # toanmath.com dùng cấu trúc URL bài viết ổn định: /YYYY/MM/<slug>.html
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
            posts.append({"title": title, "link": href})

    print(f"Tổng số bài viết tìm thấy trên trang chủ: {len(all_titles)} | Khớp bộ lọc: {len(posts)}", flush=True)
    if not posts and all_titles:
        print("  -> Một số tiêu đề mẫu chưa khớp bộ lọc:", flush=True)
        for sample in all_titles[:5]:
            print(f"     * {sample}", flush=True)
    return posts


def get_recent_exam_posts(session):
    # Lưu ý: https://toanmath.com/feed hiện chuyển hướng về HTML trang chủ (không phải RSS XML),
    # nên quét trực tiếp trang chủ là ổn định và tiết kiệm request nhất.
    return fetch_posts_from_homepage(session)


def normalize_drive_url(href):
    m = re.search(r"drive\.google\.com/file/d/([a-zA-Z0-9_-]+)", href)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}", m.group(1)
    if "drive.google.com" in href and "id=" in href:
        qs = parse_qs(urlparse(href).query)
        file_ids = qs.get("id")
        if file_ids:
            return f"https://drive.google.com/uc?export=download&id={file_ids[0]}", file_ids[0]
    return href, None


def find_pdf_download_url(session, post_url):
    time.sleep(2)  # Tránh kích hoạt giới hạn tốc độ (HTTP 429)
    resp = session.get(post_url, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    container = soup.select_one("article .entry-content, .entry-content, article") or soup
    candidates = []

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

    # Dự phòng: lấy URL PDF từ khung nhúng wonderplugin-pdf-embed (iframe src=...&file=...)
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


def is_valid_pdf(content):
    return b"%PDF" in content[:1024]


def download_pdf_bytes(session, pdf_url):
    normalized_url, drive_id = normalize_drive_url(pdf_url)
    resp = session.get(normalized_url, timeout=90, allow_redirects=True)
    resp.raise_for_status()

    if is_valid_pdf(resp.content):
        return resp.content, resp.url

    # Xử lý trang xác nhận tải file lớn của Google Drive
    if drive_id and b"text/html" in resp.headers.get("Content-Type", "").encode().lower():
        soup = BeautifulSoup(resp.text, "html.parser")
        form = soup.find("form", id="download-form")
        if form and form.get("action"):
            params = {}
            for inp in form.find_all("input"):
                name = inp.get("name")
                if name:
                    params[name] = inp.get("value", "")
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


# ================= GEMINI API =================
def gemini_headers(api_key, extra=None):
    headers = {"x-goog-api-key": api_key}
    if extra:
        headers.update(extra)
    return headers


def get_available_models(session, api_key):
    url = f"{GEMINI_API_BASE}/v1beta/models"
    resp = session.get(url, headers=gemini_headers(api_key), timeout=30)
    if resp.status_code != 200:
        raise RuntimeError(f"Lỗi lấy danh sách model (HTTP {resp.status_code}): {resp.text[:300]}")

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
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-flash-latest",
        "gemini-pro-latest",
        "gemini-2.0-flash",
    ])

    ordered = []
    for m in preferred:
        if m in models and m not in ordered:
            ordered.append(m)
    others = [m for m in models if m not in ordered]
    final_list = ordered + others
    print(f"  -> Model ưu tiên: {final_list[:6]}", flush=True)
    return final_list


def upload_pdf_via_file_api(session, api_key, pdf_bytes, display_name="exam.pdf"):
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
        raise RuntimeError(f"Lỗi upload PDF lên Gemini File API (HTTP {upload_resp.status_code}): {upload_resp.text[:300]}")

    file_info = upload_resp.json().get("file", {})
    file_name = file_info.get("name", "")
    file_uri = file_info.get("uri", "")
    state = file_info.get("state", "ACTIVE")

    # Chờ file xử lý xong nếu cần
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


def delete_uploaded_file(session, api_key, file_name):
    if not file_name:
        return
    try:
        session.delete(f"{GEMINI_API_BASE}/v1beta/{file_name}", headers=gemini_headers(api_key), timeout=30)
    except Exception:
        pass


def extract_response_text(candidate):
    parts = candidate.get("content", {}).get("parts", [])
    texts = []
    for part in parts:
        # Bỏ qua part suy nghĩ (thinking summary) của Gemini 2.5+
        if part.get("thought"):
            continue
        txt = part.get("text")
        if txt:
            texts.append(txt)
    return "".join(texts)


def convert_pdf_to_latex(session, pdf_bytes, prompt_text):
    if not GEMINI_API_KEY:
        raise ValueError("Chưa cấu hình GEMINI_API_KEY trong Secrets!")

    models_to_try = get_available_models(session, GEMINI_API_KEY)
    if not models_to_try:
        raise RuntimeError("Không tìm thấy model Gemini khả dụng cho API Key này.")

    uploaded_file_name = None
    try:
        if len(pdf_bytes) > INLINE_PDF_LIMIT_BYTES:
            uploaded_file_name, file_uri = upload_pdf_via_file_api(session, GEMINI_API_KEY, pdf_bytes)
            pdf_part = {"file_data": {"mime_type": "application/pdf", "file_uri": file_uri}}
        else:
            b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
            pdf_part = {"inline_data": {"mime_type": "application/pdf", "data": b64_pdf}}

        last_error = ""
        for model in models_to_try[:5]:
            endpoint = f"{GEMINI_API_BASE}/v1beta/models/{model}:generateContent"
            contents = [{
                "role": "user",
                "parts": [{"text": prompt_text}, pdf_part],
            }]

            full_text = ""
            model_ok = True

            for part_idx in range(1, 6):
                payload = {
                    "contents": contents,
                    "generationConfig": {
                        "temperature": 0.1,
                        "maxOutputTokens": 65536,
                    },
                }

                resp = session.post(
                    endpoint,
                    headers=gemini_headers(GEMINI_API_KEY, {"Content-Type": "application/json"}),
                    json=payload,
                    timeout=300,
                )
                if resp.status_code != 200:
                    last_error = f"[{model}] HTTP {resp.status_code}: {resp.text[:300]}"
                    print(f"  -> {model} thất bại ({resp.status_code}), thử model khác...", flush=True)
                    model_ok = False
                    break

                data = resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    feedback = data.get("promptFeedback", {})
                    last_error = f"[{model}] Không có candidate (promptFeedback={feedback})"
                    print(f"  -> {last_error}", flush=True)
                    model_ok = False
                    break

                candidate = candidates[0]
                finish_reason = candidate.get("finishReason", "STOP")
                chunk = extract_response_text(candidate)

                if part_idx == 1:
                    chunk = re.sub(r"^\s*```(?:latex|tex)?\s*", "", chunk, flags=re.IGNORECASE)

                full_text += chunk
                print(
                    f"  -> [{model}] Phần {part_idx} xong "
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

            final_latex = re.sub(r"\s*```\s*$", "", full_text).strip()
            if model_ok and final_latex:
                print(f"  -> Hoàn tất bằng {model} ({len(final_latex)} ký tự)", flush=True)
                return final_latex, model

        raise RuntimeError(last_error or "Tất cả model Gemini đều thất bại.")
    finally:
        if uploaded_file_name:
            delete_uploaded_file(session, GEMINI_API_KEY, uploaded_file_name)


# ================= KIỂM TRA CÚ PHÁP EX_TEST & ID6 =================
def strip_latex_comments(text):
    out_lines = []
    for line in text.splitlines():
        i = 0
        cut = len(line)
        while i < len(line):
            if line[i] == "%":
                backslashes = 0
                j = i - 1
                while j >= 0 and line[j] == "\\":
                    backslashes += 1
                    j -= 1
                if backslashes % 2 == 0:
                    cut = i
                    break
            i += 1
        out_lines.append(line[:cut])
    return "\n".join(out_lines)


def count_braces_balance(text):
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


def validate_latex(latex_code, valid_id6_patterns):
    warnings = []
    code_no_comments = strip_latex_comments(latex_code)

    # Kiểm tra lệnh cấm / Markdown sót
    if r"\nhancau" in code_no_comments:
        warnings.append("Có lệnh cấm \\nhancau.")
    if "```" in code_no_comments:
        warnings.append("Còn sót dấu Markdown ``` trong file .tex.")
    if "**" in code_no_comments:
        warnings.append("Có thể còn sót Markdown in đậm **...**.")

    # Cân bằng môi trường chính
    for env in ("ex", "tikzpicture", "itemchoice"):
        opens = len(re.findall(rf"\\begin\{{{env}\}}", code_no_comments))
        closes = len(re.findall(rf"\\end\{{{env}\}}", code_no_comments))
        if opens != closes:
            warnings.append(f"Lệch môi trường {env}: \\begin={opens}, \\end={closes}.")

    brace_diff = count_braces_balance(code_no_comments)
    if brace_diff != 0:
        warnings.append(f"Lệch dấu ngoặc nhọn {{}}: chênh lệch {brace_diff:+d}.")

    # Kiểm tra từng câu \begin{ex}...\end{ex}
    ex_blocks = re.findall(r"(\\begin\{ex\}(.*?)\\end\{ex\})", latex_code, flags=re.DOTALL)
    todo_hinh = len(re.findall(r"TODO_HINH", latex_code))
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

        if not (has_choice or has_choice_tf or has_shortans):
            warnings.append(f"Câu {idx}: thiếu \\choice / \\choiceTF / \\shortans.")
        elif has_choice_tf:
            if r"\begin{itemchoice}" not in inner_clean:
                warnings.append(f"Câu {idx} (Đúng/Sai): thiếu môi trường itemchoice trong lời giải.")
            else:
                itemch_count = len(re.findall(r"\\itemch\b", inner_clean))
                if itemch_count != 4:
                    warnings.append(f"Câu {idx} (Đúng/Sai): có {itemch_count} \\itemch (chuẩn là 4).")
        elif has_choice:
            # Tách phần đề trước \loigiai để đếm \True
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

    stats = {
        "total_ex": len(ex_blocks),
        "todo_hinh": todo_hinh,
        "warnings_count": len(warnings),
    }
    return {"ok": len(warnings) == 0, "stats": stats, "warnings": warnings}


def build_tex_header(post, pdf_url, date_str, model, validation):
    stats = validation["stats"]
    lines = [
        "% ====================================================================",
        f"% Tiêu đề   : {post['title']}",
        f"% Link gốc  : {post['link']}",
        f"% PDF nguồn : {pdf_url}",
        f"% Ngày tạo  : {date_str} (Asia/Ho_Chi_Minh)",
        f"% Model AI  : {model}",
        f"% Số câu    : {stats['total_ex']} | Hình TODO: {stats['todo_hinh']} | Cảnh báo: {stats['warnings_count']}",
    ]
    for w in validation["warnings"][:15]:
        lines.append(f"% [CANH BAO] {w}")
    lines.append("% ====================================================================")
    return "\n".join(lines) + "\n\n"


# ================= EMAIL & GITHUB SUMMARY =================
def send_email_notification(today_str, new_exams):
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
        lines.append(f"{idx}. {exam['title']}")
        lines.append(f"   - Link gốc: {exam['link']}")
        lines.append(f"   - PDF nguồn: {exam['pdf_url']}")
        lines.append(f"   - File .tex: {exam['tex_path']}")
        lines.append(
            f"   - Model: {exam['model']} | Số câu: {stats['total_ex']} | "
            f"TODO hình: {stats['todo_hinh']} | Cảnh báo: {stats['warnings_count']}"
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
            # Đảm bảo client email hiểu UTF-8 cho nội dung .tex
            msg.get_payload()[-1].set_param("charset", "utf-8")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(EMAIL_SENDER, EMAIL_PASSWORD)
        smtp.send_message(msg)
    print(f"Đã gửi email tới {EMAIL_RECEIVER}.", flush=True)


def write_github_summary(today_str, completed_exams, skipped_or_failed):
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return

    lines = [f"### ToanMath Auto — {today_str}", ""]
    if completed_exams:
        lines.extend([
            "| Đề thi | Model | Số câu | TODO hình | Cảnh báo | Link gốc |",
            "| --- | --- | :---: | :---: | :---: | --- |",
        ])
        for ex in completed_exams:
            st = ex["validation"]["stats"]
            lines.append(
                f"| {ex['title']} | `{ex['model']}` | {st['total_ex']} | "
                f"{st['todo_hinh']} | {st['warnings_count']} | [Mở bài]({ex['link']}) |"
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

    with open(summary_path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


# ================= CHẠY CHÍNH =================
def main():
    parser = argparse.ArgumentParser(description="Auto scrape ToanMath exams and convert to ex_test LaTeX.")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ quét bài và tìm link PDF, không gọi Gemini hay lưu state.")
    args = parser.parse_args()
    dry_run = args.dry_run or os.environ.get("DRY_RUN") == "1"

    today_str = datetime.now(VN_TZ).strftime("%Y-%m-%d")
    now_iso = datetime.now(VN_TZ).isoformat(timespec="seconds")
    day_dir = os.path.join(BASE_DIR, today_str)

    session = create_session()
    id6_text, valid_id6_patterns = load_id6_catalog()
    prompt_text = LATEX_PROMPT_TEMPLATE.replace("<<ID6_CATALOG>>", id6_text or "(Không có bảng danh mục)")

    processed = load_processed()
    posts = get_recent_exam_posts(session)
    new_posts = [p for p in posts if should_process(p["link"], processed)]

    print(f"Số bài khớp điều kiện và cần xử lý: {len(new_posts)}", flush=True)
    if not new_posts:
        write_github_summary(today_str, [], [])
        return

    completed_exams = []
    skipped_or_failed = []

    for post in new_posts:
        if len(completed_exams) >= MAX_FILES_PER_RUN:
            break

        link = post["link"]
        prev = processed.get(link, {})
        attempts = int(prev.get("attempts", 0)) + 1

        print(f"\nĐang xử lý ({attempts}/{MAX_RETRIES_PER_POST}): {post['title']}", flush=True)
        try:
            pdf_url = find_pdf_download_url(session, link)
            if not pdf_url:
                print("  -> Không tìm thấy link PDF trong bài này.", flush=True)
                skipped_or_failed.append(f"Không có PDF: {post['title']}")
                if not dry_run:
                    processed[link] = {
                        "title": post["title"],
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
            latex_body, used_model = convert_pdf_to_latex(session, pdf_bytes, prompt_text)
            validation = validate_latex(latex_body, valid_id6_patterns)

            os.makedirs(day_dir, exist_ok=True)
            base_name = sanitize_slug(post["title"], unique_seed=link)
            tex_path = os.path.join(day_dir, f"{base_name}.tex")

            header = build_tex_header(post, final_pdf_url, today_str, used_model, validation)
            with open(tex_path, "w", encoding="utf-8") as f:
                f.write(header + latex_body + "\n")

            stats = validation["stats"]
            print(
                f"  -> Đã lưu {tex_path} | câu={stats['total_ex']} | "
                f"TODO hình={stats['todo_hinh']} | cảnh báo={stats['warnings_count']}",
                flush=True,
            )
            for w in validation["warnings"][:10]:
                print(f"     [WARN] {w}", flush=True)

            processed[link] = {
                "title": post["title"],
                "link": link,
                "pdf_url": final_pdf_url,
                "tex_path": tex_path.replace("\\", "/"),
                "status": "done",
                "attempts": attempts,
                "model": used_model,
                "warnings_count": stats["warnings_count"],
                "date": today_str,
                "updated_at": now_iso,
            }
            save_processed(processed)
            update_index_markdown(processed)

            completed_exams.append({
                "title": post["title"],
                "link": link,
                "pdf_url": final_pdf_url,
                "tex_path": tex_path,
                "model": used_model,
                "validation": validation,
            })

            time.sleep(5)

        except Exception as e:
            err_msg = str(e)
            print(f"  -> Lỗi: {err_msg}", flush=True)
            skipped_or_failed.append(f"Lỗi `{post['title']}`: {err_msg[:150]}")
            if not dry_run:
                processed[link] = {
                    "title": post["title"],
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

    if completed_exams:
        try:
            send_email_notification(today_str, completed_exams)
        except Exception as e:
            print(f"Cảnh báo: Gửi email thất bại ({e}), nhưng vẫn giữ kết quả để commit.", flush=True)

    write_github_summary(today_str, completed_exams, skipped_or_failed)


if __name__ == "__main__":
    main()
