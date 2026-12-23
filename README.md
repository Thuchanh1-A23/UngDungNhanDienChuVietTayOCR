# OCR-Web: Nhận diện văn bản tiếng Việt

Ứng dụng web (Python + Flask) chuyển **ảnh và PDF scan** thành văn bản. OCR chạy trên máy của bạn.

## Tính năng

- Đọc chữ in tiếng Việt và tiếng Anh; chữ viết tay cần thêm mô hình (xem bên dưới).
- Nhận diện nhanh một file, hoặc xử lý nhiều file theo lô có quy trình duyệt.
- Xem khung chữ và độ tin cậy trên ảnh, sửa trực tiếp.
- Xuất TXT, DOCX, PDF, JSON (thêm Excel cho lô).
- AI rà soát lỗi (tùy chọn, dùng Gemini hoặc Claude).

**Đầu vào:** PNG, JPG, JPEG, WEBP (tối đa 10 MB); PDF (tối đa 20 MB, 50 trang).

## Cài đặt

Cần Python 3.10–3.12, khoảng 3 GB trống và Internet ở lần chạy đầu để tải mô hình. GPU không bắt buộc.

```bat
cd OCR-Web
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

- Linux/macOS: thay lệnh kích hoạt bằng `source venv/bin/activate`.
- Windows: sau khi cài xong, các lần sau chỉ cần bấm `run.bat`.
- Nếu báo thiếu `paddlepaddle`, hãy cài thêm theo hướng dẫn của PaddleOCR.

Mở http://127.0.0.1:5000 và đăng nhập bằng `admin` / `Admin@123`.

> **Đổi mật khẩu ngay sau lần đăng nhập đầu tiên.**

## Cách dùng

**Nhận diện nhanh** (trang `/`, không lưu tài liệu vào hệ thống):

1. Chọn, kéo thả hoặc dán (Ctrl+V) ảnh/PDF.
2. Bấm **Nhận diện**.
3. Sửa kết quả, rồi sao chép hoặc xuất file.

**Xử lý theo lô** (trang `/documents`):

1. Tải nhiều file và đặt tên lô.
2. Mở từng tài liệu để đối chiếu, sửa và **Gửi duyệt**.
3. Người duyệt bấm **Duyệt** hoặc **Từ chối**.

| Vai trò | Quyền |
|---|---|
| Admin | Toàn quyền, quản lý tài khoản (`/admin`) |
| Reviewer | Xem mọi tài liệu, sửa, duyệt |
| User | Làm việc với tài liệu của mình |

## Tùy chọn

**Bật AI:** lấy key tại https://aistudio.google.com/apikey, đặt biến rồi chạy lại ứng dụng.

```bat
set GEMINI_API_KEY=key_cua_ban
python app.py
```

Khi dùng AI, **văn bản được gửi ra dịch vụ bên ngoài**. AI chỉ đề xuất, bạn quyết định có sửa hay không.

**Biến môi trường thường dùng:**

| Biến | Ý nghĩa |
|---|---|
| `OCR_PORT` | Đổi cổng (mặc định 5000) |
| `OCR_HOST` | Đặt `0.0.0.0` để máy khác trong mạng LAN truy cập |
| `OCR_DEVICE` | `cpu` hoặc `cuda` |
| `OCR_ALLOW_REGISTER` | `0` để tắt tự đăng ký tài khoản |
| `ANTHROPIC_API_KEY` | Dùng Claude làm AI dự phòng |

**Chữ viết tay:** tải `viethtr.pth` (khoảng 150 MB) ở mục **Releases** của repo, đặt vào `models/viethtr.pth`, rồi khởi động lại ứng dụng. Thiếu file này, chữ viết tay được đọc bằng mô hình chữ in nên dễ sai.

## Kiểm thử và đánh giá

```bat
python -m unittest discover -s tests
python evaluate.py --only-gt
```

Lệnh đầu kiểm tra logic hệ thống. Lệnh sau đo tỉ lệ lỗi CER/WER trên bộ ảnh trong `eval_data/`.

## Hạn chế

- Kết quả OCR có thể sai, nhất là với ảnh mờ, nghiêng hoặc chữ viết tay. Hãy đối chiếu lại số liệu quan trọng.
- Bảng và bố cục nhiều cột có thể bị đọc sai thứ tự; việc ghép hàng chỉ áp dụng khi nhận ra dòng tiêu đề bảng hàng hóa.
