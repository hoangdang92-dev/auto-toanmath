import os
import re
import json
import time
import base64
import smtplib
import requests
from email.message import EmailMessage
from datetime import datetime, timezone, timedelta
from bs4 import BeautifulSoup

# ================= CẤU HÌNH =================
HOME_URL = "https://toanmath.com/"
VN_TZ = timezone(timedelta(hours=7))

INCLUDE_KEYWORDS = ["đề kiểm tra", "đề thi", "đề khảo sát"]
EXCLUDE_KEYWORDS = ["bộ đề", "đề cương", "chuyên đề", "tuyển tập", "tổng hợp"]
MAX_FILES_PER_RUN = 10

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
EMAIL_SENDER = os.environ.get("EMAIL_SENDER", "")
EMAIL_PASSWORD = os.environ.get("EMAIL_PASSWORD", "")
EMAIL_RECEIVER = os.environ.get("EMAIL_RECEIVER", "")

BASE_DIR = "downloads"
STATE_FILE = "processed.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
}

LATEX_PROMPT = r"""
Bạn là một chuyên gia soạn thảo tài liệu Toán học bằng LaTeX tại Việt Nam (chuẩn cộng đồng Toán và LaTeX, gói lệnh ex_test).
Hãy chuyển toàn bộ đề thi trong file PDF này sang mã LaTeX hoàn chỉnh kèm LỜI GIẢI CHI TIẾT cho từng câu.

YÊU CẦU NGHIÊM NGẶT VỀ CẤU TRÚC & ĐỊNH DẠNG:
1. Cấu trúc gói ex_test thuần:
   - Giữ nguyên phân chia các phần của đề (PHẦN I. Trắc nghiệm nhiều phương án lựa chọn, PHẦN II. Trắc nghiệm đúng sai, PHẦN III. Trả lời ngắn) bằng lệnh \textbf{...}.
   - Mỗi câu hỏi đặt trong môi trường \begin{ex}%[Mã ID6] ... \loigiai{...} \end{ex}.
   - Tuyệt đối KHÔNG dùng các lệnh tùy biến ngoài chuẩn như \nhancau.
   - Tự động gán mã ID6 chuẩn chương trình GDPT 2018 (ví dụ: %[2D1H2-2]) ở ngay sau \begin{ex}.

2. Ba dạng câu hỏi và cách đánh dấu đáp án:
   - Trắc nghiệm 4 phương án: dùng \choice, bắt buộc đặt \True ngay trước phương án đúng.
   - Trắc nghiệm Đúng/Sai: dùng \choiceTF, đặt \True ngay trước các mệnh đề đúng. Trong phần \loigiai{...}, bắt buộc dùng môi trường \begin{itemchoice} \itemch ... \end{itemchoice} để giải thích rõ từng ý a), b), c), d) là Đúng hay Sai.
   - Trả lời ngắn: dùng \shortans{kết quả} (chỉ ghi số gọn gàng theo chuẩn phiếu tô).
   - Trong các cặp ngoặc {...} phương án, cuối câu mệnh đề không thêm dấu .  

3. Lời giải chi tiết (\loigiai{...}):
   - Nếu PDF đã có sẵn lời giải: trích xuất và chuẩn hóa lại cho mạch lạc, đúng cú pháp LaTeX.
   - Nếu PDF chỉ có đề (chưa có lời giải): tự giải chi tiết, chính xác từng bước và kiểm tra kỹ phép tính để kết quả khớp tuyệt đối với đáp án \True hoặc \shortans{}.

4. Quy chuẩn trình bày Toán học:
   - Hệ phương trình, hệ bất phương trình: dùng \heva{...}.
   - Dấu phân cách hàng nghìn, hàng triệu: dùng \, (ví dụ: 10\,000; 2\,500\,000).
   - Số thập phân theo chuẩn Việt Nam dùng dấu phẩy đặt trong ngoặc nhọn: 0{,}5; 1{,}25.
   - Ký hiệu chuẩn: \mathrm{e} cho số Euler, \mathrm{P} cho xác suất, \mathrm{d} cho khoảng cách và vi phân (ví dụ: \mathrm{d}x).
   - Bảng biến thiên / bảng xét dấu: vẽ bằng gói tkz-tab đặt trong môi trường \begin{tikzpicture} ... \end{tikzpicture}.
   - Hình vẽ hình học, đồ thị hàm số: cố gắng vẽ lại bằng TikZ (\begin{tikzpicture}...\end{tikzpicture}) gọn gàng, rõ nhãn điểm; nếu hình thực tế quá phức tạp thì để khung chú thích ngắn gọn.

5. Quy tắc xuất kết quả:
   - Chỉ xuất mã LaTeX thuần túy, đầy đủ từ câu đầu đến câu cuối, không bỏ sót câu nào.
   - KHÔNG thêm lời chào, lời giải thích hay cặp dấu ```latex ở đầu và cuối.
"""

# ================= HÀM HỖ TRỢ =================
def load_processed():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except json.JSONDecodeError:
            print("File processed.json bị lỗi cú pháp, tự động đặt lại danh sách rỗng.", flush=True)
    return []

def save_processed(data):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def sanitize_filename(name):
    name = re.sub(r'[\\/*?:"<>|]', "", name)
    name = re.sub(r"\s+", "_", name.strip())
    return name[:100]

def get_recent_exam_posts():
    print(f"Đang quét trực tiếp trang chủ: {HOME_URL}", flush=True)
    resp = requests.get(HOME_URL, headers=HEADERS, timeout=30)
    print(f"Mã phản hồi trang chủ: {resp.status_code}", flush=True)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    posts = []
    seen_links = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith("/"):
            href = "[https://toanmath.com](https://toanmath.com)" + href

        if not href.startswith("[https://toanmath.com/](https://toanmath.com/)"):
            continue
        if any(x in href for x in ["/category/", "/tag/", "/page/", "#", "/author/", "/wp-"]):
            continue
        if href.rstrip("/") == "[https://toanmath.com](https://toanmath.com)":
            continue

        title = a.get_text(" ", strip=True) or (a.get("title") or "").strip()
        if len(title) < 15 or href in seen_links:
            continue
        seen_links.add(href)

        title_lower = title.lower()
        is_included = any(kw in title_lower for kw in INCLUDE_KEYWORDS)
        is_excluded = any(kw in title_lower for kw in EXCLUDE_KEYWORDS)

        if is_included and not is_excluded:
            print(f"  - Khớp bộ lọc: {title}", flush=True)
            posts.append({"title": title, "link": href})

    return posts

def find_pdf_download_url(post_url):
    resp = requests.get(post_url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if ".pdf" in href.lower():
            return href

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        match = re.search(r"drive\.google\.com/file/d/([a-zA-Z0-9_-]+)", href)
        if match:
            file_id = match.group(1)
            return f"[https://drive.google.com/uc?export=download&id=](https://drive.google.com/uc?export=download&id=){file_id}"

    return None

def get_available_models(api_key):
    url = f"[https://generativelanguage.googleapis.com/v1beta/models?key=](https://generativelanguage.googleapis.com/v1beta/models?key=){api_key}"
    resp = requests.get(url, timeout=30)
    if resp.status_code != 200:
        raise RuntimeError(f"Lỗi lấy danh sách model (HTTP {resp.status_code}): {resp.text[:300]}")

    skip_keywords = ["tts", "image", "transcribe", "computer-use", "robotics", "nano-banana", "customtools"]
    models = []

    for m in resp.json().get("models", []):
        methods = m.get("supportedGenerationMethods", [])
        name = m.get("name", "").replace("models/", "")
        if "generateContent" in methods and "gemini" in name:
            if not any(kw in name for kw in skip_keywords):
                models.append(name)

    preferred = [
        "gemini-flash-latest",
        "gemini-3.5-flash",
        "gemini-3-flash-preview",
        "gemini-3.6-flash",
        "gemini-3.1-flash-lite",
        "gemini-pro-latest",
        "gemini-2.5-pro"
    ]

    ordered = [m for m in preferred if m in models]
    others = [m for m in models if m not in ordered]
    final_list = ordered + others

    print(f"  -> Danh sách model ưu tiên (đã lọc): {final_list[:8]}", flush=True)

