import os
import re
import json
import base64
import requests
from datetime import datetime, timezone, timedelta
from bs4 import BeautifulSoup
from email.utils import parsedate_to_datetime

# ================= CẤU HÌNH =================
FEED_URL = "https://toanmath.com/feed"
START_DATE = datetime(2026, 12, 28, 0, 0, 0, tzinfo=timezone(timedelta(hours=7)))
KEYWORD = "đề thi"
MAX_FILES_PER_RUN = 3

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = "gemini-2.5-flash"

PDF_DIR = "downloads/pdfs"
TEX_DIR = "downloads/latex"
STATE_FILE = "processed.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
}

LATEX_PROMPT = r"""
Hãy chuyển toàn bộ đề thi trong file PDF này sang mã LaTeX sử dụng gói lệnh ex_test.
Yêu cầu định dạng nghiêm ngặt:
- Dùng môi trường \begin{ex} ... \end{ex} cho mỗi câu hỏi, tự động gắn mã ID6 (chương trình GDPT 2018) ở đầu mỗi câu dạng %[Mã ID6].
- Trắc nghiệm 4 phương án dùng \choice; Đúng/Sai dùng \choiceTF; Trả lời ngắn dùng \shortans{}.
- Hệ phương trình/bất phương trình dùng \heva{...}.
- Dùng \, làm dấu phân cách hàng nghìn, hàng triệu (ví dụ: 10\,000).
- Dùng \mathrm{e} cho số Euler, \mathrm{P} cho xác suất, \mathrm{d} cho khoảng cách.
- Nếu có hình vẽ hoặc đồ thị, để sẵn khung \begin{tikzpicture} ... \end{tikzpicture} với mô tả ngắn gọn hoặc vẽ lại bằng TikZ nếu đơn giản.
- Chỉ xuất mã LaTeX thuần túy, không thêm lời giải thích hay dấu ```latex ở đầu/cuối.
"""

# ================= HÀM HỖ TRỢ =================
def load_processed():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []

def save_processed(data):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def sanitize_filename(name):
    name = re.sub(r'[\\/*?:"<>|]', "", name)
    name = re.sub(r"\s+", "_", name.strip())
    return name[:100]

def get_recent_exam_posts():
    resp = requests.get(FEED_URL, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.content, "xml")
    posts = []

    for item in soup.find_all("item"):
        title = item.title.text.strip() if item.title else ""
        link = item.link.text.strip() if item.link else ""
        pub_date_str = item.pubDate.text.strip() if item.pubDate else ""

        if not title or not link or not pub_date_str:
            continue

        # Lọc theo từ khóa "đề thi" (không phân biệt hoa thường)
        if KEYWORD not in title.lower():
            continue

        # Lọc bài đăng từ ngày START_DATE trở đi
        pub_date = parsedate_to_datetime(pub_date_str)
        if pub_date < START_DATE:
            continue

        posts.append({"title": title, "link": link, "date": pub_date_str})
    return posts

def find_pdf_download_url(post_url):
    resp = requests.get(post_url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    # 1. Ưu tiên link .pdf trực tiếp
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if ".pdf" in href.lower():
            return href

    # 2. Nếu là link Google Drive thì đổi sang link tải trực tiếp
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        match = re.search(r"drive\.google\.com/file/d/([a-zA-Z0-9_-]+)", href)
        if match:
            file_id = match.group(1)
            return f"[https://drive.google.com/uc?export=download&id=](https://drive.google.com/uc?export=download&id=){file_id}"

    return None

def convert_pdf_to_latex(pdf_bytes):
    if not GEMINI_API_KEY:
        raise ValueError("Chưa cấu hình GEMINI_API_KEY trong GitHub Secrets!")

    endpoint = f"[https://generativelanguage.googleapis.com/v1beta/models/](https://generativelanguage.googleapis.com/v1beta/models/){GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")

    payload = {
        "contents": [{
            "parts": [
                {"text": LATEX_PROMPT},
                {
                    "inline_data": {
                        "mime_type": "application/pdf",
                        "data": b64_pdf
                    }
                }
            ]
        }],
        "generationConfig": {"temperature": 0.1}
    }

    resp = requests.post(endpoint, json=payload, timeout=180)
    resp.raise_for_status()
    data = resp.json()

    text = data["candidates"][0]["content"]["parts"][0]["text"]
    text = re.sub(r"^```latex\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"```\s*$", "", text)
    return text.strip()

# ================= CHẠY CHÍNH =================
def main():
    os.makedirs(PDF_DIR, exist_ok=True)
    os.makedirs(TEX_DIR, exist_ok=True)

    processed = load_processed()
    posts = get_recent_exam_posts()
    new_posts = [p for p in posts if p["link"] not in processed]

    if not new_posts:
        print("Không có đề thi mới nào kể từ ngày 28/12/2026.")
        return

    print(f"Tìm thấy {len(new_posts)} đề thi mới.")
    count = 0

    for post in new_posts:
        if count >= MAX_FILES_PER_RUN:
            break

        print(f"Đang kiểm tra: {post['title']}")
        try:
            pdf_url = find_pdf_download_url(post["link"])
            if not pdf_url:
                print("  -> Không tìm thấy link PDF trong bài này.")
                processed.append(post["link"])
                save_processed(processed)
                continue

            print(f"  -> Đang tải PDF: {pdf_url}")
            pdf_resp = requests.get(pdf_url, headers=HEADERS, timeout=60)
            pdf_resp.raise_for_status()

            # Kiểm tra đúng định dạng PDF
            if not pdf_resp.content.startswith(b"%PDF"):
                print("  -> File tải về không phải PDF hợp lệ (có thể bị giới hạn tải).")
                continue

            base_name = sanitize_filename(post["title"])
            pdf_path = os.path.join(PDF_DIR, f"{base_name}.pdf")
            tex_path = os.path.join(TEX_DIR, f"{base_name}.tex")

            with open(pdf_path, "wb") as f:
                f.write(pdf_resp.content)
            print(f"  -> Đã lưu PDF: {pdf_path}")

            print("  -> Đang gọi Gemini API chuyển sang LaTeX...")
            latex_code = convert_pdf_to_latex(pdf_resp.content)
            with open(tex_path, "w", encoding="utf-8") as f:
                f.write(latex_code)
            print(f"  -> Đã xuất LaTeX: {tex_path}")

            processed.append(post["link"])
            save_processed(processed)
            count += 1

        except Exception as e:
            print(f"  -> Lỗi khi xử lý bài này: {e}")

if __name__ == "__main__":
    main()
