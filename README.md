# HỆ THỐNG CHUYỂN ĐỔI CHỮ VIẾT TAY VÀ TÀI LIỆU SANG VĂN BẢN (OCR TIẾNG VIỆT)

Ứng dụng web (Python + Flask) chuyển **ảnh và PDF scan** thành văn bản tiếng Việt, chạy hoàn toàn trên máy của bạn.
Hệ thống **tự nhận diện chữ in/đánh máy và chữ viết tay** theo từng dòng, giữ vị trí từng dòng trên ảnh để đối chiếu,
có **AI rà soát toàn bộ dòng** sau OCR (tùy chọn), và quản lý nhiều tài liệu theo lô với quy trình duyệt.

- **Phát hiện vùng chữ:** PaddleOCR · **Đọc chữ in:** VietOCR · **Đọc chữ viết tay:** VietHTR (cần trọng số riêng, xem [Chữ viết tay](#chữ-viết-tay))
- **Đầu vào:** PNG, JPG, JPEG, WEBP (≤ 10 MB) và PDF scan (≤ 20 MB, ≤ 50 trang)
- **Đầu ra:** TXT, DOCX, PDF, JSON (và Excel tổng hợp cho một lô)

## Tình trạng hiện tại (đọc trước)

|                                                         | Trạng thái                                                                                                                                      |
| ------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| Toàn bộ chức năng web, phân quyền, lô, duyệt, xuất file | Đã kiểm thử: 252 test Python + 95 kiểm tra giao diện thật (Chromium), **chạy với bộ OCR/AI giả lập**                                            |
| Hai chế độ (nhanh và theo lô) cho cùng kết quả          | Đã kiểm thử bằng đối chiếu trực tiếp (`tests/test_equivalence.py`)                                                                              |
| **Độ chính xác OCR thật (CER/WER)**                     | **Chưa đo**: cần cài mô hình và chạy `evaluate.py` (xem [Đo độ chính xác](#đo-độ-chính-xác))                                                    |
| **Chữ viết tay**                                        | **Chưa có trọng số `models/viethtr.pth` trong gói.** Thiếu thì dòng viết tay đọc bằng mô hình chữ in, độ chính xác thấp (giao diện có cảnh báo) |
| Gọi Gemini/Claude thật                                  | Chưa thử; mới kiểm thử bằng giả lập                                                                                                             |
| Bảng biểu, nhiều cột                                    | Chưa dựng lại cấu trúc bảng/cột                                                                                                                 |

## Cài đặt

**Yêu cầu:** Python 3.10–3.12 (khuyến nghị), khoảng 3 GB trống cho thư viện và mô hình, Internet ở lần chạy đầu để tải mô hình.
GPU NVIDIA là tùy chọn (nhanh hơn nhiều); không có thì chạy bằng CPU.

```bat
cd OCR-Web
python -m venv venv
venv\Scripts\activate            :: Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
python app.py                    :: hoặc bấm run.bat (Windows)
```

Mở http://127.0.0.1:5000. Lần đầu khởi động cần tải mô hình (vài phút), các lần sau chạy ngay.
`run.bat` tự tìm `venv`/`.venv` trong thư mục dự án và chỉ mở trình duyệt khi máy chủ đã sẵn sàng.

**Đăng nhập lần đầu:** `admin` / `Admin@123`. **Hãy đổi mật khẩu ngay** (nút *Đổi mật khẩu*), hoặc đặt `OCR_ADMIN_PASSWORD` trước lần chạy đầu tiên.

**Đăng ký tài khoản:** ở trang đăng nhập bấm *Đăng ký* (tên đăng nhập 3–40 ký tự gồm chữ, số, `. _ - @`; mật khẩu ≥ 6 ký tự). Tài khoản tự đăng ký luôn có vai trò **Người dùng**; chỉ Admin mới nâng lên Người duyệt/Admin được (ở `/admin`).
Mỗi địa chỉ IP đăng ký tối đa 5 tài khoản/giờ. Nếu mở ứng dụng cho nhiều người trong mạng và không muốn ai cũng tự tạo được tài khoản, đặt `OCR_ALLOW_REGISTER=0` rồi khởi động lại (khi đó Admin tạo tài khoản ở `/admin`).

**Bật kiểm tra bằng AI (tùy chọn):** lấy key miễn phí tại https://aistudio.google.com/apikey rồi đặt trước khi chạy:

```bat
set GEMINI_API_KEY=AIzaSy_xxxxxxxx
python app.py
```

Kiểm tra kết nối AI tại http://127.0.0.1:5000/api/ai-check. Không có key thì mọi chức năng OCR vẫn chạy bình thường.

> Nếu `paddleocr` báo thiếu `paddlepaddle` khi chạy, hãy cài thêm theo hướng dẫn của PaddleOCR.
> Muốn dùng GPU: cài bản `torch` có CUDA; ứng dụng tự dùng GPU (xem dòng "Thiết bị chạy VietOCR" khi khởi động).

## Hướng dẫn sử dụng

### 1. Nhận diện nhanh (trang `/`)

Dành cho một tài liệu, không lưu vào hệ thống.

1. Kéo thả hoặc chọn ảnh/PDF (hoặc dán ảnh bằng Ctrl+V). Với PDF có thể chọn trang (vd `1-3, 5`).
2. Xem điểm **Quality Score** của ảnh và các cảnh báo; có thể chỉnh sáng, tương phản, xoay nhẹ... (tùy chọn).
3. Bấm **Nhận diện**. **Không cần chọn loại chữ**: hệ thống tự phân biệt chữ in và chữ viết tay.
4. Xem kết quả: văn bản, khung chữ màu trên ảnh (xanh = tin cậy cao, vàng = cần xem, đỏ = dễ sai; ✍ = dòng viết tay), độ tin cậy từng dòng. Bấm một khung để nhảy tới đúng dòng trong ô chỉnh sửa.
5. Chỉnh sửa trực tiếp, **Khôi phục** về kết quả OCR ban đầu, **Sao chép**, hoặc **Xuất** TXT / DOCX / PDF / JSON.

### 2. Quản lý tài liệu và xử lý hàng loạt (trang `/documents`)

1. Tải nhiều ảnh/PDF cùng lúc, đặt tên **lô** (hoặc chọn lô có sẵn). Mặc định mẫu là "Văn bản chung"; chỉ chọn mẫu khác (vd Hóa đơn) nếu cần trích xuất trường.
2. Các tài liệu được nhận dạng nền theo hàng đợi. Một tài liệu lỗi không làm dừng cả lô. Trạng thái: *Chờ nhận dạng → Đang nhận dạng → Đã nhận dạng → Chờ duyệt → Đã duyệt / Bị từ chối*.
3. Mở tài liệu (`/review/<id>`): ảnh bên trái, văn bản bên phải. Sửa, **Lưu bản nháp**, **Kiểm tra bằng AI**, **Gửi duyệt**.
4. Người duyệt bấm **Duyệt** (văn bản trở thành bản *đã xác nhận*) hoặc **Từ chối** kèm lý do. Tài liệu đã duyệt muốn sửa lại thì bấm **Mở lại để sửa**.
5. Chọn tài liệu rồi **Xuất** TXT / DOCX / PDF / JSON / Excel (có thể chỉ xuất bản đã duyệt). Mọi thao tác được ghi ở `/history`.

| Vai trò      | Quyền                                                                                                      |
| ------------ | ---------------------------------------------------------------------------------------------------------- |
| **Admin**    | Toàn quyền: quản lý tài khoản, mẫu trích xuất, xem mọi tài liệu                                            |
| **User**     | Tải lên, nhận dạng, sửa, gửi duyệt, xuất tài liệu **của mình** (vai trò mặc định của tài khoản tự đăng ký) |
| **Reviewer** | Xem mọi tài liệu, sửa, duyệt/từ chối, xem trang đánh giá                                                   |

### 3. Kiểm tra bằng AI (cả hai chế độ)

Một lần bấm là AI rà soát **mọi dòng từ đầu đến cuối**, kể cả dòng tin cậy cao và dòng không có lỗi.

- Mỗi dòng có đúng một trạng thái: *Đã kiểm tra (không phát hiện vấn đề) · Có dấu hiệu cần xem xét · Có đề xuất chỉnh sửa · Không đủ căn cứ để kết luận · Chưa kiểm tra được*, kèm loại lỗi, giải thích, mức chắc chắn.
- Có thanh tiến độ, bộ đếm (tổng / đã kiểm tra / có vấn đề / chưa kiểm tra được) và bộ lọc. "Hoàn tất" chỉ hiện khi **đủ mọi dòng**; nếu còn dòng chưa kiểm tra được thì hiện số lượng, vị trí và nút **Thử lại** (chỉ chạy lại các dòng đó).
- **AI chỉ đề xuất.** Không có gì tự đổi: bấm *Chấp nhận* thì chỉ đúng dòng đó được sửa; có thể tick chọn nhiều đề xuất rồi chấp nhận cùng lúc. Đề xuất đổi **số liệu, mã, ký hiệu đặc biệt** bị gắn cờ rủi ro và không nằm trong lựa chọn hàng loạt. Đề xuất viết lại quá nhiều bị loại.
- "Đã kiểm tra" nghĩa là AI đã xem dòng đó, **không** có nghĩa dòng chắc chắn đúng.
- **Mặc định AI chỉ nhận văn bản** (cùng độ tin cậy và các dòng lân cận), **không xem ảnh**; giao diện nói rõ điều này. Muốn gửi thêm ảnh cắt từng dòng (chỉ ở Quản lý tài liệu) đặt `OCR_AI_SEND_IMAGES=1`; ảnh sẽ được gửi tới dịch vụ AI nên mặc định tắt.
- Ở Quản lý tài liệu, kết quả AI và quyết định chấp nhận/từ chối được lưu **riêng** khỏi văn bản và ghi vào lịch sử.

### 4. Đánh giá chất lượng

- **Quality Score:** ảnh đầu vào dễ hay khó đọc (tính cục bộ).
- **OCR Confidence:** mức tự tin của mô hình. **Không phải độ chính xác thật.**
- **CER / WER** (tỉ lệ sai theo ký tự / theo từ; càng thấp càng tốt) chỉ tính được khi có văn bản đúng làm chuẩn. Hai cách:
  - Trang **`/evaluation`** (menu *Đánh giá mô hình*, cho Admin/Reviewer): lấy các tài liệu **đã duyệt**, coi văn bản người duyệt là chuẩn và so với kết quả máy đọc. Số đo chỉ có ý nghĩa khi người duyệt **thật sự đối chiếu và sửa** trước khi duyệt; duyệt mà không sửa gì sẽ ra CER 0% giả tạo.
  - Công cụ `evaluate.py` trên bộ ảnh có đáp án (xem bên dưới).

## Hai chế độ dùng chung một quy trình OCR

Nhận diện nhanh và Quản lý tài liệu cùng gọi `ocr_engine.recognize_page`: cùng tiền xử lý, cùng điều phối chữ in/viết tay,
cùng hậu xử lý, cùng cấu trúc kết quả, cùng công thức độ tin cậy. Chỉ khác ở cách quản lý tài liệu. Khác biệt có chủ đích duy nhất:
Nhận diện nhanh cho bạn chỉnh tay (xoay, độ sáng, chế độ xử lý ảnh...), còn xử lý theo lô luôn chạy mặc định.

```
Ảnh/PDF → tiền xử lý (chọn phương án phù hợp, có so với ảnh gốc) → phát hiện vùng chữ → phân loại từng dòng (in / viết tay / chưa rõ)
        → đọc bằng mô hình phù hợp → nhận lại ký hiệu < > = → bố cục & thứ tự đọc → kết quả: văn bản + khung + độ tin cậy + loại chữ
```

Ba lớp văn bản, không ghi đè: **(1) OCR nguyên bản** (`ocr_text`, bất biến) → **(2) sau hậu xử lý** (`pp_text`, nơi nút *Khôi phục* quay về) → **(3) bản của người dùng / đã xác nhận** (`draft_text`, `final_text`).
Hậu xử lý **không tự đổi chữ**: không đổi O/0, I/l/1, gạch dưới, dấu câu; tự viết hoa đầu câu và sửa theo từ điển đều tắt mặc định.

## Chữ viết tay

Hệ thống phân loại từng dòng bằng đặc trưng nét chữ (độ đều nét, độ lệch đáy chữ, độ biến thiên chiều cao): dòng chữ in đọc bằng VietOCR,
dòng viết tay bằng VietHTR, dòng chưa rõ đọc bằng **cả hai** rồi chọn kết quả hợp lý hơn. Bộ phân loại là **heuristic**, chưa hiệu chỉnh trên chữ viết tay thật.

Để dùng thật:

1. Có trọng số `models/viethtr.pth`: huấn luyện bằng `python tools/prepare_viethtr.py` rồi `python train_handwriting.py` (nên dùng GPU: Colab/Kaggle/máy NVIDIA),
   hoặc chép trọng số VietOCR đã tinh chỉnh chữ viết tay của bạn vào đúng đường dẫn đó (cấu hình: `models/config/handwriting.yml`).
2. Khởi động lại ứng dụng; `/api/health` trả `handwriting_available: true`.
3. Đo bộ phân loại trên dữ liệu của bạn: `python tools/classify_check.py --printed thu_muc_in --handwriting thu_muc_viet_tay`; chỉnh `SCRIPT_HW_SCORE` / `SCRIPT_PRINT_SCORE` nếu cần.
4. Đo độ chính xác thật: thêm ảnh viết tay + văn bản đúng vào `eval_data/` rồi chạy `evaluate.py`.

## Đo độ chính xác

```bat
python evaluate.py --only-gt                          :: OCR toàn bộ ảnh có đáp án trong eval_data/, tính CER / WER theo từng nhóm
python evaluate.py --ocr-outputs thu_muc_txt          :: so sánh file .txt OCR có sẵn (không cần mô hình)
python tools/make_synthetic_eval.py                   :: tạo lại 57 ảnh in tổng hợp có đáp án chính xác
python tools/degrade.py anh_sach.png --gt anh_sach.txt :: tạo biến thể mờ/tối/nhiễu/nghiêng từ một ảnh sạch
```

Ảnh đặt ở `eval_data/images/<nhóm>/<tên>.png`, văn bản đúng (UTF-8) ở `eval_data/ground_truth/<nhóm>/<tên>.txt`. Báo cáo ở `eval_reports/<thời gian>/summary.md`.
Hiện `eval_data/` có 57 ảnh **in tổng hợp** (ghi rõ trong `manifest.csv`), chỉ để kiểm tra hồi quy.
**Chưa có ảnh chụp thật và chưa có chữ viết tay**; hãy bổ sung (xem `eval_data/README.md`) để có số liệu đáng tin.

## Cấu hình (biến môi trường, đều tùy chọn)

| Biến                                                                     | Ý nghĩa                                                                                                                                |
| ------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| `OCR_HOST`, `OCR_PORT`                                                   | Địa chỉ/cổng (mặc định `127.0.0.1:5000`; `0.0.0.0` để máy khác trong mạng LAN truy cập)                                                |
| `OCR_DEVICE`                                                             | `cpu` hoặc `cuda` (mặc định tự dùng GPU nếu có)                                                                                        |
| `OCR_DATA_DIR`                                                           | Thư mục dữ liệu (SQLite + file tải lên), mặc định `data/`                                                                              |
| `OCR_ADMIN_PASSWORD`                                                     | Mật khẩu admin, chỉ áp dụng khi tạo CSDL lần đầu                                                                                       |
| `OCR_ALLOW_REGISTER` (1)                                                 | `0` = tắt đăng ký tự do ở trang đăng nhập                                                                                              |
| `GEMINI_API_KEY`, `GEMINI_MODEL`                                         | Bật AI bằng Gemini (không cần đặt model, tự tìm model dùng được)                                                                       |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`                                   | Claude làm phương án dự phòng                                                                                                          |
| `OCR_AI_WORKERS` (3), `OCR_AI_CHUNK` (25)                                | Số nhóm dòng gửi AI song song / số dòng mỗi nhóm. Đặt `OCR_AI_WORKERS=1` nếu gói miễn phí hay báo hết lượt                             |
| `OCR_AI_SEND_IMAGES` (0)                                                 | `1` = gửi thêm ảnh cắt từng dòng cho AI (chỉ Quản lý tài liệu). Mặc định tắt vì lý do riêng tư                                         |
| `OCR_AI_DEBUG` (0)                                                       | `1` = ghi văn bản gửi AI và phản hồi thô vào `logs/ai_debug.jsonl` (chứa văn bản của bạn)                                              |
| `OCR_FIX_SENTENCE_CASE` (0)                                              | `1` = tự viết hoa chữ đầu câu. Mặc định tắt                                                                                            |
| `HW_POSTPROCESS` (off)                                                   | `strict`/`loose` = tự sửa chữ viết tay theo từ điển (cần `models/vi_lexicon.json`, tạo bằng `tools/build_lexicon.py`). Có thể sửa nhầm |
| `OCR_AB_PREPROCESS` (1), `OCR_AB_THRESHOLD` (88), `OCR_AB_MARGIN` (0.02) | So sánh ảnh đã xử lý với ảnh gốc khi độ tin cậy chung dưới ngưỡng (%) và chọn bản tốt hơn. `OCR_AB_PREPROCESS=0` để tắt                |
| `SCRIPT_HW_SCORE` (0.50), `SCRIPT_PRINT_SCORE` (0.20)                    | Ngưỡng phân loại chữ viết tay / chữ in                                                                                                 |
| `OCR_DET_MODEL`                                                          | `PP-OCRv5_mobile_det` = bộ phát hiện chữ nhẹ, nhanh hơn (có thể sót chữ nhỏ/mờ). Mặc định `PP-OCRv5_server_det`                        |
| `OCR_DET_MAX_SIDE` (1280)                                                | Ảnh có cạnh dài hơn mức này được thu nhỏ trước khi phát hiện chữ. `0` để tắt                                                           |
| `OCR_MAX_BEAM` (10), `OCR_REFINE_BUDGET` (8 giây)                        | Đọc lại dòng kém chắc chắn bằng beam search (bước chậm); `OCR_MAX_BEAM=0` để tắt                                                       |

API key chỉ đọc từ biến môi trường, không nằm trong mã nguồn.

## Cấu trúc thư mục

| Đường dẫn                                                                  | Vai trò                                                                                                                             |
| -------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `app.py`                                                                   | Flask: API nhận diện nhanh, kiểm tra file tải lên, bộ nhớ đệm, xuất, header bảo mật (CSP)                                           |
| `api_docs.py`, `pipeline.py`, `db.py`, `auth.py`                           | Quản lý tài liệu/lô/duyệt, hàng đợi nhận dạng nền, SQLite (tự nâng cấp cột), đăng nhập và phân quyền                                |
| `ocr_engine.py`                                                            | **Lõi OCR**: phát hiện → xoay/chỉnh nghiêng → điều phối in/viết tay → đọc → nhận lại ký hiệu → bố cục (`recognize_page`)            |
| `script_classifier.py`                                                     | Phân loại từng dòng: chữ in / chữ viết tay / chưa rõ                                                                                |
| `preprocess.py`, `quality.py`, `input_advisor.py`                          | Xử lý ảnh bằng OpenCV, chấm Quality Score, cảnh báo và đề xuất xử lý đầu vào                                                        |
| `layout.py`, `reflow.py`, `symbols.py`, `vi_check.py`, `vi_postprocess.py` | Bố cục (căn giữa/thụt đầu dòng/cách đoạn), nối đoạn tùy chọn, nhận lại `< > =`, kiểm tra âm tiết tiếng Việt, từ điển (tắt mặc định) |
| `ai_review.py`                                                             | AI rà soát toàn bộ dòng: phán quyết từng dòng, kiểm tra độ phủ, công việc nền có tiến độ và thử lại, chặn sửa quá mức               |
| `exporters.py`, `pdf_export.py`, `pdf_pages.py`                            | Xuất TXT/DOCX/PDF/JSON/Excel; xuất PDF; vẽ trang PDF đầu vào                                                                        |
| `extract.py`                                                               | Trích xuất trường theo mẫu (**tùy chọn**, mặc định không dùng)                                                                      |
| `accuracy.py`, `evaluate.py`, `evaluate_handwriting.py`                    | CER / WER / Accuracy; chạy đánh giá cả bộ ảnh                                                                                       |
| `train_handwriting.py`, `tools/`                                           | Huấn luyện chữ viết tay; tạo dữ liệu tổng hợp, làm xấu ảnh, đo bộ phân loại, tạo từ điển                                            |
| `templates/`, `static/`                                                    | Giao diện; `static/js/aireview.js` là giao diện Kiểm tra AI dùng chung cho `/` và `/review/<id>`                                    |
| `eval_data/`                                                               | Bộ ảnh + đáp án để đo CER/WER                                                                                                       |
| `tests/`                                                                   | Kiểm thử (xem bên dưới)                                                                                                             |

## Kiểm thử

```bat
python -m unittest discover -s tests            :: 252 test, không cần mô hình (engine OCR và AI được giả lập)
pip install playwright && playwright install chromium
python tests/e2e_browser.py                      :: 95 kiểm tra giao diện thật (engine OCR và AI giả)
```

Các test này kiểm tra **logic hệ thống** (điều phối, độ phủ AI, bảo toàn văn bản, xuất file, phân quyền, đồng nhất hai chế độ), **không** đo chất lượng của mô hình OCR thật.

## Hạn chế đã biết

- **Chưa có số liệu CER/WER thật**; chữ viết tay cần trọng số riêng (xem trên).
- **Bảng biểu và nhiều cột:** OCR đọc theo hàng, không dựng lại cấu trúc bảng; DOCX không tạo bảng thật; hai cột cùng độ cao bị đọc xen kẽ.
- Một dòng chứa lẫn chữ in và chữ viết tay được đọc bằng **một** mô hình cho cả dòng.
- AI mặc định không xem ảnh; mức "chắc chắn" của AI là tự khai, không được hiệu chỉnh.
- Chưa xử lý ký hiệu dính liền chữ không khoảng trắng (vd `0<n<100`), ký hiệu quá nhỏ/mờ, và `≤ ≥ ≠`.
- Kiểm tra AI ở chế độ nhanh nằm trong bộ nhớ máy chủ: khởi động lại giữa chừng thì mất tiến độ (Quản lý tài liệu thì kết quả đã lưu trong CSDL).
- PDF dùng làm đầu vào ở chế độ nhanh được giữ trong bộ nhớ (tối đa 4 file gần nhất); khởi động lại máy chủ thì phải chọn lại file.
- Chưa kiểm thử tải nặng nhiều người dùng đồng thời.

## Xử lý sự cố

| Hiện tượng                        | Cách xử lý                                                                                                                                                                     |
| --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Chạy chậm                         | Cài `torch` có CUDA nếu có GPU NVIDIA; chỉ CPU thì thử `OCR_DET_MODEL=PP-OCRv5_mobile_det` và/hoặc `OCR_MAX_BEAM=0`; xem thời gian từng bước ở log `OCR ... thời gian (ms)`    |
| "AI kiểm tra hiện không khả dụng" | Chưa đặt `GEMINI_API_KEY` hoặc key hết hạn mức/sai. Mở `/api/ai-check` để chẩn đoán. OCR vẫn dùng bình thường                                                                  |
| AI báo hết lượt                   | Đặt `OCR_AI_WORKERS=1`                                                                                                                                                         |
| Dòng viết tay đọc sai nhiều       | Chưa có `models/viethtr.pth` (xem [Chữ viết tay](#chữ-viết-tay))                                                                                                               |
| Ảnh chụp bị nghiêng/ngược/có bóng | Chế độ xử lý *Tự động* đã cắt tờ giấy, nắn phối cảnh, tự xoay; thử thêm *Chỉnh ảnh* hoặc chụp lại rõ hơn                                                                       |
| "Hệ thống đang bận"               | Mô hình chạy một ảnh mỗi lúc; yêu cầu đến sau được xếp hàng. Thử lại sau ít giây                                                                                               |
| Quên mật khẩu admin               | `OCR_ADMIN_PASSWORD` chỉ có tác dụng khi tạo CSDL mới. Cách đơn giản nhất là xóa thư mục `data/` để tạo lại (**mất toàn bộ tài liệu và tài khoản**); hãy sao lưu trước nếu cần |

## Bảo mật

Mật khẩu được băm; đăng nhập sai 5 lần thì bị khóa 60 giây; cookie phiên `HttpOnly`/`SameSite`; yêu cầu ghi kiểm tra nguồn gốc (Origin); có Content-Security-Policy.
Người dùng chỉ truy cập được tài liệu của mình (Admin/Reviewer xem tất cả). **Đổi mật khẩu mặc định** trước khi mở cho người khác truy cập.
Khi gửi tài liệu nhạy cảm, nhớ rằng Kiểm tra bằng AI gửi **văn bản** tới dịch vụ AI bên ngoài (Gemini/Claude).
