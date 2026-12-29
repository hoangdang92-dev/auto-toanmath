import os
import re
import json
import base64
import smtplib
import requests
import xml.etree.ElementTree as ET
from email.message import EmailMessage
from datetime import datetime, timezone, timedelta
from bs4 import BeautifulSoup
from email.utils import parsedate_to_datetime

# ================= CẤU HÌNH =================
FEED_URL = "https://toanmath.com/feed"
VN_TZ = timezone(timedelta(hours=7))
# Tạm để ngày 20 để test cho hiện thư mục downloads; chạy xong đổi lại thành 28
START_DATE = datetime(2026, 12, 20, 0, 0, 0, tzinfo=VN_TZ)
INCLUDE_KEYWORDS = ["đề kiểm tra", "đề thi", "đề khảo sát", "đề cuối kỳ", "đề học kỳ"]
EXCLUDE_KEYWORDS = ["bộ đề", "đề cương", "chuyên đề", "tuyển tập", "tổng hợp"]

MAX_FILES_PER_RUN = 2

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = "gemini-2.5-flash"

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
    home_url = "https://toanmath.com/"
    print(f"Đang quét trực tiếp trang chủ: {home_url}", flush=True)
    resp = requests.get(home_url, headers=HEADERS, timeout=30)
    print(f"Mã phản hồi trang chủ: {resp.status_code}", flush=True)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    posts = []
    seen_links = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith("/"):
            href = "https://toanmath.com" + href

        if not href.startswith("https://toanmath.com/"):
            continue

        # Bỏ qua link danh mục, thẻ, phân trang, bình luận
        if any(x in href for x in ["/category/", "/tag/", "/page/", "#", "/author/", "/wp-"]):
            continue
        if href.rstrip("/") == "https://toanmath.com":
            continue

        title = a.get_text(" ", strip=True) or (a.get("title") or "").strip()
        if len(title) < 15:
            continue

        if href in seen_links:
            continue
        seen_links.add(href)

        title_lower = title.lower()
        is_included = any(kw in title_lower for kw in INCLUDE_KEYWORDS)
        is_excluded = any(kw in title_lower for kw in EXCLUDE_KEYWORDS)

        if is_included and not is_excluded:
            print(f"  - Khớp bộ lọc: {title} | {href}", flush=True)
            posts.append({"title": title, "link": href, "date": ""})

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
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
    resp = requests.get(url, timeout=30)
    if resp.status_code != 200:
        raise RuntimeError(f"Lỗi lấy danh sách model (HTTP {resp.status_code}): {resp.text[:300]}")

    models = []
    for m in resp.json().get("models", []):
        methods = m.get("supportedGenerationMethods", [])
        name = m.get("name", "").replace("models/", "")
        if "generateContent" in methods and "gemini" in name:
            models.append(name)

    print(f"  -> Các model khả dụng với Key của bạn: {models}", flush=True)
    # Ưu tiên chọn các bản flash mới nhất trước
    flash_models = sorted([m for m in models if "flash" in m], reverse=True)
    other_models = sorted([m for m in models if "flash" not in m], reverse=True)
    return flash_models + other_models

def convert_pdf_to_latex(pdf_bytes):
    api_key = GEMINI_API_KEY.strip()
    if not api_key:
        raise ValueError("Chưa cấu hình GEMINI_API_KEY trong GitHub Secrets!")

    models_to_try = get_available_models(api_key)
    if not models_to_try:
        raise RuntimeError("Không tìm thấy model Gemini nào khả dụng cho API Key này.")

    # Ưu tiên gemini-2.5-flash vì hỗ trợ xuất tới 65.536 token (ít bị cắt ngang hơn 2.0)
    models_to_try.sort(key=lambda m: (0 if "2.5-flash" in m else 1, m))

    b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
    last_error = ""

    for model in models_to_try[:5]:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        
        contents = [{
            "role": "user",
            "parts": [
                {"text": LATEX_PROMPT},
                {
                    "inline_data": {
                        "mime_type": "application/pdf",
                        "data": b64_pdf
                    }
                }
            ]
        }]

        full_text = ""
        model_ok = True

        # Tự động nối tiếp tối đa 5 lần nếu bị cắt ngang (MAX_TOKENS)
        for part_idx in range(1, 6):
            payload = {
                "contents": contents,
                "generationConfig": {
                    "temperature": 0.1,
                    "maxOutputTokens": 65536
                }
            }

            resp = requests.post(endpoint, json=payload, timeout=300)
            if resp.status_code != 200:
                last_error = f"[{model}] HTTP {resp.status_code}: {resp.text[:300]}"
                print(f"  -> Thử {model} thất bại ({resp.status_code}), chuyển model khác...", flush=True)
                model_ok = False
                break

            data = resp.json()
            candidate = data["candidates"][0]
            finish_reason = candidate.get("finishReason", "STOP")
            chunk = candidate.get("content", {}).get("parts", [{}])[0].get("text", "")

            # Dọn sạch markdown nếu model lỡ chèn vào
            chunk = re.sub(r"^```latex\s*", "", chunk, flags=re.IGNORECASE)
            chunk = re.sub(r"```\s*$", "", chunk)
            full_text += chunk

            print(f"  -> [{model}] Phần {part_idx} xong (trạng thái: {finish_reason}, độ dài: {len(chunk)} ký tự)", flush=True)

            if finish_reason != "MAX_TOKENS":
                break

            # Nếu bị cắt ngang, lưu lại phần vừa viết và yêu cầu viết tiếp
            print("  -> Đề dài bị ngắt giữa chừng, đang tự động yêu cầu viết tiếp...", flush=True)
            contents.append({"role": "model", "parts": [{"text": chunk}]})
            contents.append({
                "role": "user",
                "parts": [{
                    "text": "Bạn vừa bị ngắt giữa chừng do giới hạn độ dài. Hãy viết tiếp chính xác từ ký tự cuối cùng vừa dừng cho đến hết đề thi, KHÔNG lặp lại phần đã viết và KHÔNG thêm lời giải thích."
                }]
            })

        if model_ok and full_text.strip():
            print(f"  -> Hoàn tất chuyển đổi bằng model: {model} (tổng {len(full_text)} ký tự)", flush=True)
            return full_text.strip()

    raise RuntimeError(last_error)


    last_error = ""
    for model in models_to_try[:5]:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        resp = requests.post(endpoint, json=payload, timeout=300)
        if resp.status_code == 200:
            print(f"  -> Chuyển đổi thành công bằng model: {model}", flush=True)
            data = resp.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            text = re.sub(r"^```latex\s*", "", text, flags=re.IGNORECASE)
            text = re.sub(r"```\s*$", "", text)
            return text.strip()
        else:
            last_error = f"[{model}] HTTP {resp.status_code}: {resp.text[:300]}"
            print(f"  -> Thử {model} thất bại ({resp.status_code}), chuyển model khác...", flush=True)

    raise RuntimeError(last_error)


def send_email_notification(today_str, new_exams):
    if not (EMAIL_SENDER and EMAIL_PASSWORD and EMAIL_RECEIVER):
        print("Chưa cấu hình đủ Secrets Email -> Bỏ qua bước gửi mail.", flush=True)
        return

    msg = EmailMessage()
    msg["Subject"] = f"[ToanMath Auto] Có {len(new_exams)} đề thi LaTeX mới ngày {today_str}"
    msg["From"] = EMAIL_SENDER
    msg["To"] = EMAIL_RECEIVER

    lines = [f"Hệ thống đã tự động tải và chuyển đổi {len(new_exams)} đề thi mới ngày {today_str}:\n"]
    for idx, exam in enumerate(new_exams, 1):
        lines.append(f"{idx}. {exam['title']}")
        lines.append(f"   - Link gốc: {exam['link']}")
        lines.append(f"   - Thư mục trên GitHub: {exam['folder']}\n")
    lines.append("Các file .tex đã được đính kèm bên dưới.")
    msg.set_content("\n".join(lines))

    for exam in new_exams:
        with open(exam["tex_path"], "rb") as f:
            msg.add_attachment(f.read(), maintype="text", subtype="plain", filename=os.path.basename(exam["tex_path"]))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(EMAIL_SENDER, EMAIL_PASSWORD)
        smtp.send_message(msg)
    print(f"Đã gửi email tới {EMAIL_RECEIVER}.", flush=True)

# ================= CHẠY CHÍNH =================
def main():
    today_str = datetime.now(VN_TZ).strftime("%Y-%m-%d")
    day_dir = os.path.join(BASE_DIR, today_str)

    processed = load_processed()
    posts = get_recent_exam_posts()
    new_posts = [p for p in posts if p["link"] not in processed]

    print(f"Số bài khớp điều kiện và chưa tải: {len(new_posts)}", flush=True)
    if not new_posts:
        return

    completed_exams = []

    for post in new_posts:
        if len(completed_exams) >= MAX_FILES_PER_RUN:
            break

        print(f"\nĐang xử lý: {post['title']}", flush=True)
        try:
            pdf_url = find_pdf_download_url(post["link"])
            if not pdf_url:
                print("  -> Không tìm thấy link PDF trong bài này.", flush=True)
                continue

            print(f"  -> Đang tải PDF: {pdf_url}", flush=True)
            pdf_resp = requests.get(pdf_url, headers=HEADERS, timeout=60)
            pdf_resp.raise_for_status()

            if not pdf_resp.content.startswith(b"%PDF"):
                print("  -> File tải về không phải PDF hợp lệ.", flush=True)
                continue

            base_name = sanitize_filename(post["title"])
            exam_dir = os.path.join(day_dir, base_name)
            os.makedirs(exam_dir, exist_ok=True)

            pdf_path = os.path.join(exam_dir, f"{base_name}.pdf")
            tex_path = os.path.join(exam_dir, f"{base_name}.tex")

            with open(pdf_path, "wb") as f:
                f.write(pdf_resp.content)
            print(f"  -> Đã lưu PDF: {pdf_path}", flush=True)

            print("  -> Đang gọi Gemini API chuyển sang LaTeX...", flush=True)
            latex_code = convert_pdf_to_latex(pdf_resp.content)
            with open(tex_path, "w", encoding="utf-8") as f:
                f.write(latex_code)
            print(f"  -> Đã xuất LaTeX: {tex_path}", flush=True)

            processed.append(post["link"])
            save_processed(processed)
            completed_exams.append({
                "title": post["title"],
                "link": post["link"],
                "folder": exam_dir,
                "tex_path": tex_path
            })

        except Exception as e:
            print(f"  -> Lỗi: {e}", flush=True)

    if completed_exams:
        send_email_notification(today_str, completed_exams)

if __name__ == "__main__":
    main()
