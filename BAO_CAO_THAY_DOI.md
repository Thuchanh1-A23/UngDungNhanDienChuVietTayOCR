# Báo cáo cải tiến hệ thống OCR tiếng Việt

Phạm vi: đọc toàn bộ mã nguồn, sửa trực tiếp, kiểm thử. **Môi trường làm việc không có PaddleOCR, VietOCR, torch, trọng số mô hình và không có mạng**, nên
toàn bộ phần OCR thật và AI thật **chưa được chạy**. Mục D liệt kê rõ cái gì đã/chưa kiểm thử.

---

## A. Hiện trạng ban đầu và vấn đề đã xử lý

| # | Phát hiện ở mã gốc | Xử lý |
|---|---|---|
| 1 | Chữ viết tay chỉ có ở *Nhận diện nhanh* và người dùng phải tự chọn; *Xử lý hàng loạt* (`pipeline.py`) luôn chạy mô hình chữ in → hai chế độ cho kết quả khác nhau | Bỏ lựa chọn. `ocr_engine.recognize_page` là **một** điểm vào cho cả hai chế độ; điều phối chữ in/viết tay theo **từng dòng** (`script_classifier.py`, `recognize_routed`) |
| 2 | Trọng số `models/viethtr.pth` không có trong gói | Không giả vờ: thiếu thì giao diện báo rõ, dòng viết tay vẫn đọc bằng mô hình chữ in nhưng **không bao giờ được tô xanh**; có hướng dẫn huấn luyện (README, mục *Chữ viết tay*) |
| 3 | Kiểm tra bằng AI chỉ gửi dòng đáng nghi (lọc ở trình duyệt), chỉ trả `changes/warnings`; dòng không lỗi không có trạng thái; không có độ phủ | Viết lại: `ai_review.review_all`. **Mọi dòng** đều có trạng thái; kiểm tra độ phủ, hỏi lại dòng AI bỏ sót, không bao giờ báo hoàn tất khi còn dòng "chưa kiểm tra được" |
| 4 | Trang duyệt tài liệu (batch) **không có** Kiểm tra bằng AI | Thêm, dùng chung module giao diện `static/js/aireview.js`; kết quả lưu riêng trong CSDL |
| 5 | Một nhóm AI lỗi → chỉ báo lỗi chung; không thử lại theo nhóm; không tiến độ | Công việc nền có tiến độ theo dòng; thử lại **chỉ các dòng lỗi**, giữ kết quả đã có |
| 6 | Hậu xử lý tự đổi chữ: tự viết hoa đầu câu (bật sẵn); sửa theo từ điển chữ viết tay (mặc định `strict`) | Cả hai **tắt mặc định** (`OCR_FIX_SENTENCE_CASE`, `HW_POSTPROCESS`); thêm văn bản *nguyên bản* `raw` từng dòng; test khẳng định không đổi O/0, I/l/1, `_`, dấu câu |
| 7 | Chỉ hai lớp văn bản (OCR / bản nháp), "khôi phục" không phân biệt nguyên bản và sau hậu xử lý | Ba lớp: `ocr_text` (nguyên bản, bất biến) · `pp_text` (kết quả OCR ban đầu, nơi *Khôi phục* quay về) · `draft_text`/`final_text`. Migration tự thêm cột cho CSDL cũ |
| 8 | Xuất: nhanh chỉ TXT/PDF; batch chỉ DOCX/XLSX/JSON; DOCX mỗi dòng một đoạn; JSON không có tọa độ | Cả hai chế độ xuất TXT/DOCX/PDF/JSON (+ Excel tổng hợp cho batch). DOCX dựng tiêu đề/đoạn/danh sách. JSON có nguyên bản, từng dòng + khung + độ tin cậy + loại chữ + kết quả AI |
| 9 | Mặc định tải lên là `auto` → có thể suy luận "Hóa đơn" (không phục vụ OCR tổng quát) | Mặc định **"Văn bản chung"**; trích trường thành tùy chọn (module giữ nguyên, không xóa) |
| 10 | Tiền xử lý luôn áp một hướng, không so với ảnh gốc | Ở chế độ *Tự động*, nếu độ tin cậy chung < 88% thì đọc thêm bản ít xử lý nhất và giữ bản đáng tin hơn (`preprocess_choice`) |
| 11 | `eval_data/` trống; README ghi 127 test (thực tế 185) | Sinh 57 ảnh in tổng hợp có Ground Truth chính xác; README cập nhật |

Đã xem và **giữ nguyên** (hoạt động tốt, không sửa): phân quyền Admin/User/Reviewer, băm mật khẩu, khóa đăng nhập sai 5 lần, cookie HttpOnly/SameSite, kiểm tra Origin, CSP,
xử lý PDF nhiều trang, hàng đợi batch (lỗi một tài liệu không dừng cả lô), tiền xử lý ảnh, nhận lại ký hiệu `< > =`, CER/WER.

## B. File thay đổi

**Mới:** `script_classifier.py`, `static/js/aireview.js`, `tools/make_synthetic_eval.py`, `tools/classify_check.py`, `eval_data/{images,ground_truth,manifest.csv}` (57 ảnh tổng hợp),
`tests/test_routing.py`, `tests/test_ai_full.py`, `tests/test_export_ai_docs.py`, `tests/test_js_security.py`, `tests/test_migration.py`.

**Sửa:** `ocr_engine.py` (điều phối, `recognize_page`, nguyên bản, so sánh tiền xử lý) · `pipeline.py` · `app.py` (`/api/ai/*`, `/api/export-text`; bỏ `/api/ai-review`) · `api_docs.py` (AI cho tài liệu, quyết định, xuất) ·
`ai_review.py` · `exporters.py` · `db.py` (migration) · `templates/{index,review,documents}.html` · `static/js/{script,review,documents}.js` · `static/css/app.css` · README · test cũ cập nhật theo API mới.

**Loại bỏ:** lựa chọn "Chữ in / Chữ viết tay" ở giao diện; endpoint `/api/ai-review` và hàm `ai_review.review` (thay bằng bản toàn bộ dòng); lọc dòng tin cậy cao ở trình duyệt.
`/api/export-pdf` được giữ làm bí danh tương thích.

## C. Cài đặt và chạy

```bat
pip install -r requirements.txt          :: không thêm thư viện mới cho ứng dụng
python app.py                            :: hoặc run.bat; lần đầu tải model vài phút
set GEMINI_API_KEY=...                   :: (tùy chọn) bật Kiểm tra bằng AI
```
- **Chữ viết tay:** cần `models/viethtr.pth` (`python tools/prepare_viethtr.py` → `python train_handwriting.py`, nên dùng GPU). Chưa có thì ứng dụng vẫn chạy, có cảnh báo.
- Kiểm thử: `python -m unittest discover -s tests` (252 test, không cần model); giao diện thật: `pip install playwright && playwright install chromium && python tests/e2e_browser.py` (95 kiểm tra).
- Biến cấu hình mới: xem bảng trong README (`OCR_AI_CHUNK`, `OCR_AI_SEND_IMAGES`, `OCR_FIX_SENTENCE_CASE`, `HW_POSTPROCESS`, `OCR_AB_*`, `SCRIPT_*_SCORE`).
- CSDL cũ được nâng cấp tại chỗ khi khởi động (thêm cột `pp_text`, `ai_review`); không xóa/đổi dữ liệu. Tài liệu cũ chưa có `pp_text` vẫn khôi phục về `ocr_text`.
- **Hãy đổi mật khẩu mặc định `admin / Admin@123`** (hoặc đặt `OCR_ADMIN_PASSWORD` trước lần chạy đầu).

## D. Kết quả kiểm thử

### Đã kiểm thử thật (có chạy, có kết quả)
| Nội dung | Kết quả |
|---|---|
| Toàn bộ test Python | **252/252 đạt**. Các test cũ không liên quan tới API đã thay vẫn đạt nguyên vẹn; test của API AI cũ (`review`, `/api/ai-review`) được thay bằng test cho API mới |
| Giao diện thật bằng Chromium (OCR và AI giả) | **88/88 đạt**: không còn ô chọn loại chữ; hiển thị loại chữ; AI toàn bộ dòng (4/4), bộ đếm, lọc, xem đủ mọi dòng; chấp nhận/từ chối/chọn nhiều; khôi phục; xuất TXT/DOCX/PDF/JSON mở được; trang duyệt: lỗi AI → thử lại → hoàn tất → lưu → tải lại vẫn thấy; không lỗi console/CSP |
| AI: độ phủ, thứ tự, không trùng, không sót | 61 dòng/3 nhóm đủ 61 phán quyết đúng thứ tự, mỗi dòng gửi đúng một lần; dòng AI "quên" → hỏi lại → `Chưa kiểm tra được`; phản hồi cụt → tự chia nhóm |
| AI: bảo toàn văn bản | Dữ liệu đầu vào và văn bản gốc không đổi sau khi kiểm tra; bản AI viết lại quá nhiều bị loại; đổi số/ký hiệu `<>=%+_/\[]` bị gắn cờ rủi ro; đề xuất không vào file xuất |
| AI: lỗi giữa chừng | Một nhóm lỗi giữ nguyên các nhóm khác, không báo hoàn tất, báo đúng vị trí dòng; thử lại chỉ chạy các dòng đó; lỗi toàn bộ không ghi đè kết quả đã lưu |
| Điều phối chữ in/viết tay (logic) | Dòng chữ in không tốn lượt chạy mô hình viết tay; dòng "chưa rõ" chạy cả hai và chọn bản tốt hơn; thiếu trọng số → lỗi rõ khi ép, cảnh báo khi tự động |
| Không tự đổi ký tự | `O0 I1l _a-` và dấu câu giữ nguyên; `raw_text` luôn bằng nguyên bản |
| Xuất file | Đọc ngược PDF bằng pdfium: khớp nguyên văn tiếng Việt và ký tự đặc biệt; DOCX và TXT đủ ký tự; tên file không bị chèn đường dẫn/header |
| Bảo mật endpoint mới | Chưa đăng nhập → 401; job AI chỉ chủ sở hữu (và admin) xem được; đầu vào sai/trùng id/quá dài bị từ chối |
| Migration CSDL | CSDL cũ nâng cấp, chạy lại nhiều lần an toàn, giữ dữ liệu |
| Bộ phân loại loại chữ (trên **ảnh in tổng hợp**) | 199 dòng chữ in (gồm mờ/nhiễu/nghiêng/JPEG/thiếu sáng): 0 dòng bị nhận nhầm là viết tay, 79% "in", 21% "chưa rõ" (sẽ đọc bằng cả hai mô hình) |
| Tiền xử lý trên 57 ảnh tổng hợp | 0 lỗi, TB 0,12 giây/ảnh; **Quality Score** (không phải độ chính xác OCR) tăng ở mọi nhóm; không ảnh nào xấu đi > 5 điểm |
| Công cụ `evaluate.py` | Với đầu ra OCR *giả lập*: "hoàn hảo" → CER 0%, "bỏ dấu" → CER 1,9%. Chỉ chứng minh phép tính đúng, **không phải chất lượng OCR** |

### CHƯA kiểm thử được (không có điều kiện trong môi trường này)
- **Chất lượng OCR thật** (PaddleOCR/VietOCR): không có con số CER/WER nào của hệ thống được đo. Không có số liệu về dấu tiếng Việt, ký tự đặc biệt, bố cục, bảng biểu trên ảnh thật.
- **Chữ viết tay và tài liệu hỗn hợp trên dữ liệu thật**: không có trọng số, không có ảnh viết tay thật. Bộ phân loại chỉ được thử trên chữ in tổng hợp và chữ "giả viết tay" tự vẽ (chỉ kiểm tra cơ chế); **ngưỡng chưa được hiệu chỉnh trên chữ viết tay thật**.
- **Gọi Gemini/Claude thật**: AI luôn được giả lập. Chất lượng đề xuất của AI thật, giới hạn tốc độ, và **chế độ gửi ảnh cắt từng dòng** (đã viết, đã kiểm tra payload) chưa được thử với dịch vụ thật.
- So sánh hai engine OCR độc lập: dự án chỉ có một pipeline OCR (PaddleOCR phát hiện + VietOCR/VietHTR đọc), không có engine độc lập thứ hai nên không so sánh được.
- Tải nặng nhiều người dùng đồng thời, PDF rất lớn, hết bộ nhớ.
- Mở file DOCX trong Microsoft Word thật (chỉ đọc lại bằng python-docx).

### Hạn chế và lỗi còn tồn tại
1. **Bảng biểu và nhiều cột chưa được dựng lại**: OCR đọc theo hàng; hai cột cùng độ cao bị đọc xen kẽ. Xuất DOCX không tạo bảng thật.
2. **Dòng hỗn hợp** (chữ in và chữ viết tay trên cùng một dòng) được đọc bằng một mô hình duy nhất cho cả dòng.
3. AI mặc định **không xem ảnh**; "kiểm tra đối chiếu ảnh" chỉ xảy ra khi bật `OCR_AI_SEND_IMAGES=1` và chỉ ở Quản lý tài liệu. Giao diện luôn ghi rõ chế độ đang dùng.
4. Kiểm tra AI ở chế độ nhanh nằm trong bộ nhớ máy chủ: khởi động lại máy chủ giữa chừng thì mất tiến độ (chế độ Quản lý tài liệu thì kết quả đã lưu vào CSDL).
5. Bộ `eval_data/` chỉ có 57 ảnh **in tổng hợp**; **chưa đạt** yêu cầu 50 ảnh đa dạng *bao gồm* chữ viết tay, hỗn hợp và ảnh chụp thật. Đã có công cụ và hướng dẫn để bổ sung (`eval_data/README.md`, `tools/classify_check.py`).
6. Mức "chắc chắn" của AI là tự khai của mô hình, không được hiệu chỉnh; độ tin cậy của VietOCR và VietHTR không so sánh trực tiếp được (hệ thống chỉ dùng chúng để chọn trong nội bộ một dòng, kèm cờ từ vô nghĩa).

## D2. Đối chiếu Nhận diện nhanh và Xử lý hàng loạt (`tests/test_equivalence.py`)

Cùng một ảnh (sạch, nghiêng, nhiều dòng) và cùng một PDF 3 trang được chạy qua cả hai luồng, bằng mã OCR thật của dự án (chỉ thay bộ phát hiện/đọc chữ bằng bản giả có kết quả phụ thuộc nội dung ảnh).
- **Giống hệt:** văn bản, văn bản nguyên bản, từng dòng (chữ, độ tin cậy, mức màu, loại chữ, khung), kích thước ảnh, lựa chọn tiền xử lý, cách ghép văn bản nhiều trang, tham số truyền cho engine.
- **Lỗi tìm thấy và đã sửa:** độ tin cậy chung của tài liệu **nhiều trang** bị lệch (nhanh 84,3% so với batch 84,4%) do hai công thức trọng số khác nhau. Nay cả hai dùng `ocr_engine.overall_confidence`.
- **Khác nhau có chủ đích:** Nhận diện nhanh cho chỉnh tay (xoay, chế độ xử lý ảnh, độ sáng/tương phản, nối đoạn); Xử lý hàng loạt luôn chạy mặc định. Chỉnh tay trong chế độ nhanh thì kết quả sẽ khác batch. Trang không có chữ: nhanh báo lỗi 422, batch ghi trang rỗng và vẫn tiếp tục.
- Với **mô hình thật** chưa kiểm chứng được; nhưng vì cùng một hàm, cùng ảnh và cùng tham số nên kết quả phải trùng.

## D3. Đăng ký tài khoản
Thêm `/api/register` + form ngay trên trang đăng nhập: vai trò luôn là *user* (không nhận vai trò từ client), chặn trùng tên không phân biệt hoa/thường (không mạo danh `Admin`), giới hạn 5 lần/giờ/IP, mật khẩu băm, tự đăng nhập sau khi đăng ký, ghi lịch sử, tắt được bằng `OCR_ALLOW_REGISTER=0`. Đã kiểm thử bằng 10 test và 7 kiểm tra trong trình duyệt.

## E. Bàn giao
Toàn bộ mã nguồn đã sửa nằm trong thư mục dự án; không thêm phụ thuộc runtime; không xóa module nào ngoài các mục ở phần B. Cần bổ sung để đạt kết quả đầy đủ:
`models/viethtr.pth` (chữ viết tay), `GEMINI_API_KEY` (kiểm tra AI), ảnh thật + Ground Truth vào `eval_data/`, rồi chạy `python evaluate.py --only-gt` để có số liệu CER/WER thật.
