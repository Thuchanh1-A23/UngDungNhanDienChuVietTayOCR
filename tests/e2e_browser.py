"""Kiểm thử giao diện bằng Chromium (Playwright). Chạy: python tests/e2e_browser.py  (cần: pip install playwright)"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

import helpers

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 5077
FIX = tempfile.mkdtemp(prefix="ocr_e2e_")  # dữ liệu mẫu tự tạo, không phụ thuộc file ngoài
for name, data in (("anh.png", helpers.png_bytes()), ("anh2.png", helpers.png_bytes(text="Anh khac")), ("tai-lieu.pdf", b"%PDF-1.4 fake"), ("so.pdf", helpers.pdf_bytes(2)), ("scan.pdf", helpers.pdf_bytes(2, scanned=True))):
    with open(os.path.join(FIX, name), "wb") as f:
        f.write(data)
URL = f"http://127.0.0.1:{PORT}"
results = []


def check(name, cond, extra=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))


def login(ctx, port):
    """Đăng nhập admin mặc định cho ngữ cảnh trình duyệt (cookie phiên dùng chung cho mọi trang của ngữ cảnh)."""
    r = ctx.request.post(f"http://127.0.0.1:{port}/api/login", data={"username": "admin", "password": "Admin@123"})
    assert r.ok, r.text()


def start_server(port, ai=False):
    env = dict(os.environ, E2E_AI="on" if ai else "off")
    srv = subprocess.Popen([sys.executable, os.path.join(HERE, "e2e_server.py"), str(port)], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    return srv


def feature_checks(p, ai):
    """Quality Score / Confidence / Accuracy tách bạch, AI chỉ đề xuất, OCR gốc không bị ghi đè."""
    port = PORT + (2 if ai else 1)
    srv = start_server(port, ai)
    try:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1200, "height": 900})
        login(ctx, port)
        page = ctx.new_page()
        problems = []
        page.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        tag = "AI bật: " if ai else "AI tắt: "
        page.goto(f"http://127.0.0.1:{port}")
        page.set_input_files("#fileInput", f"{FIX}/anh.png")
        page.wait_for_selector("#imgQuality:not([hidden])")
        qt = page.inner_text("#imgQuality")
        check(tag + "hộp chất lượng đầu vào ghi rõ Quality Score + đề xuất", "Quality Score" in qt and "Đề xuất" in qt and "không phải độ chính xác" in qt, qt[:200])
        page.select_option("#enhanceMode", "off")
        check(tag + "đổi chế độ xử lý -> kế hoạch xử lý đổi theo", "giữ nguyên" in page.inner_text("#imgQuality"))
        page.select_option("#enhanceMode", "auto")
        page.click("#ocrBtn")
        page.wait_for_selector("#results:not([hidden])")
        tiles = page.inner_text("#summary")
        check(tag + "hai chỉ số tách bạch, không còn Accuracy", all(k in tiles for k in ("Quality Score", "OCR Confidence")) and "Accuracy" not in tiles, tiles[:300])
        check(tag + "ảnh gốc + ảnh sau xử lý + việc đã làm", page.is_visible("#resultImg") and page.is_visible("#processedImg") and "tương phản" in page.inner_text("#processedNotes"))
        original = page.input_value("#resultText")

        # Không còn lựa chọn loại chữ; loại chữ được tự nhận diện và hiển thị
        check(tag + "không còn ô chọn Chữ in / Chữ viết tay", page.locator("#textType").count() == 0 and "Chữ viết tay (thử nghiệm)" not in page.content())
        summ = page.inner_text("#summary")
        check(tag + "hiển thị loại chữ tự nhận diện + cảnh báo thiếu mô hình viết tay", "Loại chữ tự nhận diện: 3 dòng chữ in · 1 dòng chữ viết tay" in summ and "Chưa có mô hình chữ viết tay" in summ, summ[-400:])

        # Kiểm tra bằng AI: rà soát TOÀN BỘ dòng
        page.click("#aiBtn")
        page.wait_for_selector("#aiPanel:not([hidden])")
        if not ai:
            page.wait_for_selector("#aiPanel p.down")
            panel = page.inner_text("#aiPanel")
            check(tag + "báo AI không khả dụng, OCR giữ nguyên", "AI kiểm tra hiện không khả dụng. Kết quả OCR vẫn được giữ nguyên." in panel, panel[:200])
            check(tag + "nói rõ chưa dòng nào được AI kiểm tra", "Chưa dòng nào được AI kiểm tra" in panel)
            check(tag + "vẫn liệt kê dòng cần kiểm tra cục bộ", "Gợi ý kiểm tra cục bộ" in panel)
            check(tag + "nội dung không đổi", page.input_value("#resultText") == original)
        else:
            page.wait_for_selector("#aiPanel .aihead:has-text('Đã kiểm tra 4/4 dòng')", timeout=15000)
            panel = page.inner_text("#aiPanel")
            check(tag + "báo hoàn tất chỉ khi đủ 4/4 dòng", "Đã kiểm tra 4/4 dòng, từ đầu đến cuối" in panel and "CHƯA hoàn tất" not in panel, panel[:300])
            counts = page.locator("#aiPanel .aicount").all_inner_texts()
            joined = " | ".join(c.replace("\n", " ") for c in counts)
            check(tag + "bộ đếm: tổng/đã kiểm tra/ok/xem xét/đề xuất/chưa kiểm tra", all(k in joined for k in ("4 Tổng số dòng", "4 Đã kiểm tra", "1 Không phát hiện vấn đề", "1 Cần xem xét", "2 Có đề xuất sửa", "0 Chưa kiểm tra được")), joined)
            check(tag + "nói rõ AI chỉ đối chiếu văn bản, không giả vờ xem ảnh", "không xem ảnh gốc" in panel)
            check(tag + "CHƯA có gì bị thay đổi khi AI chỉ đề xuất", page.input_value("#resultText") == original)
            page.click("#aiPanel .aifilter:text-is('Tất cả')")
            check(tag + "xem được TẤT CẢ 4 dòng, kể cả dòng không lỗi", page.locator("#aiPanel .airow").count() == 4 and page.locator("#aiPanel .airow.st-ok").count() == 1)
            check(tag + "mỗi dòng có trạng thái", page.locator("#aiPanel .airow .aibadge").count() == 4)
            check(tag + "dòng chữ viết tay được gắn nhãn", page.locator("#aiPanel .airow .sc-handwriting").count() == 1)
            # chấp nhận từng đề xuất: chỉ đúng dòng đó đổi
            page.locator("#aiPanel .airow", has_text="Dòng cuối").locator("button", has_text="Chấp nhận").click()
            after = page.input_value("#resultText")
            check(tag + "bấm Chấp nhận -> chỉ đúng dòng đó đổi", "Dòng cuối cùng" in after and "Dòng chắc chắn\n" in after and after.count("Dòng trùng") == 2, after)
            check(tag + "có huy hiệu 'Đã chỉnh sửa'", page.is_visible("#editedBadge"))
            # chọn nhiều đề xuất chủ động rồi chấp nhận
            check(tag + "đề xuất bằng chứng yếu KHÔNG được chọn sẵn", "Chọn các đề xuất an toàn (0)" in page.inner_text("#aiPanel .aibulk"))
            page.locator("#aiPanel .airow", has_text="Dòng chắc chắn").locator("input[type=checkbox]").check()   # người dùng chủ động chọn
            page.locator("#aiPanel .aibulk button:has-text('Chấp nhận 1 đề xuất đã chọn')").click()
            bulk = page.input_value("#resultText")
            check(tag + "chấp nhận nhiều đề xuất đã chọn", "Dòng chắc chắn." in bulk and bulk.count("Dòng trùng") == 2, bulk)
            page.click("#restoreBtn")
            check(tag + "Khôi phục kết quả OCR gốc vẫn hoạt động", page.input_value("#resultText") == original)
            # Từ chối: không đổi văn bản
            page.click("#aiBtn")
            page.wait_for_selector("#aiPanel .aihead:has-text('Đã kiểm tra 4/4 dòng')", timeout=15000)
            page.locator("#aiPanel .airow", has_text="Dòng cuối").locator("button", has_text="Từ chối").click()
            check(tag + "Từ chối giữ nguyên văn bản", page.input_value("#resultText") == original and "Đã từ chối" in page.inner_text("#aiPanel"))
            # xuất file đủ 4 định dạng
            for fmt, magic in (("txt", None), ("docx", b"PK"), ("pdf", b"%PDF"), ("json", b"{")):
                with page.expect_download(timeout=15000) as dl:
                    page.click(f"[data-export={fmt}]")
                data = open(dl.value.path(), "rb").read()
                ok = dl.value.suggested_filename.endswith("." + fmt) and (magic is None or data.startswith(magic)) and len(data) > 5
                check(tag + f"xuất {fmt.upper()} tải được file hợp lệ", ok, dl.value.suggested_filename)
                if fmt == "txt":
                    check(tag + "TXT đúng văn bản đang hiển thị", data.decode("utf-8").strip() == original.strip())
                if fmt == "json":
                    import json as _j
                    d = _j.loads(data)["documents"][0]
                    check(tag + "JSON có dòng + khung + loại chữ + nguyên bản", d["pages"][0]["lines"][2]["script"] == "handwriting" and len(d["pages"][0]["lines"][0]["box"]) == 4 and d["ocr_raw_text"] == original, str(d)[:200])
        real = [m for m in problems if "favicon" not in m.lower() and "503" not in m and "502" not in m]
        check(tag + "không lỗi console", not real, "; ".join(real)[:300])
        b.close()
    finally:
        srv.terminate()


def review_checks(p):
    """Trang Quản lý tài liệu / Duyệt: cùng cơ chế AI; lỗi giữa chừng -> không báo hoàn tất -> thử lại; văn bản gốc không đổi."""
    port = PORT + 3
    srv = start_server(port, ai=True)
    os.environ["E2E_AI_FAIL"] = "1"
    srv.terminate()
    srv = subprocess.Popen([sys.executable, os.path.join(HERE, "e2e_server.py"), str(port)], env=dict(os.environ, E2E_AI="on", E2E_AI_FAIL="1"),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    try:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1300, "height": 900})
        login(ctx, port)
        tag = "Duyệt tài liệu: "
        up = ctx.request.post(f"http://127.0.0.1:{port}/api/docs/upload", multipart={
            "files": {"name": "tai-lieu.png", "mimeType": "image/png", "buffer": open(f"{FIX}/anh.png", "rb").read()}, "auto_ocr": "1"})
        did = up.json()["ids"][0]
        for _ in range(60):
            d = ctx.request.get(f"http://127.0.0.1:{port}/api/docs/{did}").json()["doc"]
            if d["status"] == "ocr_done":
                break
            time.sleep(0.3)
        check(tag + "tải lên + OCR xong, loại mặc định là văn bản chung", d["status"] == "ocr_done" and d["doc_type"] == "generic", d["status"] + d["doc_type"])
        text0, raw0 = d["text"], d["ocr_text"]
        page = ctx.new_page()
        problems = []
        page.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.on("dialog", lambda dlg: dlg.accept())
        page.goto(f"http://127.0.0.1:{port}/review/{did}")
        page.wait_for_selector("#aiBtn:not([hidden])")
        check(tag + "có nút Kiểm tra bằng AI", True)
        exp = page.locator(".exp").all_inner_texts()
        check(tag + "xuất đủ TXT/DOCX/PDF/JSON", all(any(k in e for e in exp) for k in ("TXT", "DOCX", "PDF", "JSON")), str(exp))
        page.click("#aiBtn")
        page.wait_for_selector("#aiPanel p.down", timeout=15000)
        check(tag + "AI lỗi hoàn toàn: báo rõ, không báo hoàn tất", "quá tải" in page.inner_text("#aiPanel") and "Đã kiểm tra" not in page.inner_text("#aiPanel").split("Chưa dòng nào")[0], page.inner_text("#aiPanel")[:200])
        check(tag + "có nút thử lại", page.locator("#aiPanel button:has-text('Thử lại')").count() == 1)
        page.click("#aiPanel button:has-text('Thử lại')")
        page.wait_for_selector("#aiPanel .aihead:has-text('Đã kiểm tra 4/4 dòng')", timeout=15000)
        check(tag + "thử lại thành công: hoàn tất 4/4 dòng", True)
        check(tag + "văn bản trong ô chưa bị đổi", page.input_value("#text") == text0)
        page.click("#aiPanel .aifilter:text-is('Tất cả')")
        check(tag + "xem đủ 4 dòng với trạng thái", page.locator("#aiPanel .airow").count() == 4)
        page.locator("#aiPanel .airow", has_text="Dòng cuối").locator("button", has_text="Chấp nhận").click()
        t1 = page.input_value("#text")
        check(tag + "chấp nhận -> chỉ đúng dòng đó đổi", "Dòng cuối cùng" in t1 and "Dòng chắc chắn\n" in t1)
        page.click("#save")
        page.wait_for_timeout(800)
        page.reload()
        page.wait_for_selector("#aiPanel .aihead:has-text('Đã kiểm tra 4/4 dòng')", timeout=15000)
        page.click("#aiPanel .aifilter:text-is('Tất cả')")
        check(tag + "tải lại trang vẫn thấy kết quả AI đã lưu + quyết định", "Đã chấp nhận" in page.inner_text("#aiPanel"))
        d = ctx.request.get(f"http://127.0.0.1:{port}/api/docs/{did}").json()["doc"]
        check(tag + "OCR nguyên bản không bị ghi đè; bản nháp có chỉnh sửa", d["ocr_text"] == raw0 and "Dòng cuối cùng" in d["text"])
        page.click("#restore")
        page.wait_for_timeout(800)
        d = ctx.request.get(f"http://127.0.0.1:{port}/api/docs/{did}").json()["doc"]
        check(tag + "khôi phục về kết quả OCR ban đầu", d["text"] == text0 == d["baseline_text"])
        for fmt in ("txt", "docx", "pdf", "json"):
            with page.expect_download(timeout=15000) as dl:
                page.click(f".exp[data-fmt={fmt}]")
            data = open(dl.value.path(), "rb").read()
            check(tag + f"xuất {fmt.upper()}", dl.value.suggested_filename.endswith("." + fmt) and len(data) > 5, dl.value.suggested_filename)
        real = [m for m in problems if "favicon" not in m.lower() and "503" not in m and "502" not in m]
        check(tag + "không lỗi console", not real, "; ".join(real)[:300])
        b.close()
    finally:
        srv.terminate()
        os.environ.pop("E2E_AI_FAIL", None)


def register_checks(p):
    """Trang đăng nhập: chuyển sang Đăng ký, báo lỗi rõ, tạo tài khoản, vào hệ thống với vai trò Người dùng."""
    port = PORT + 4
    srv = start_server(port)
    try:
        b = p.chromium.launch()
        page = b.new_context(viewport={"width": 1200, "height": 900}).new_page()
        tag = "Đăng ký: "
        problems = []
        page.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.goto(f"http://127.0.0.1:{port}/login")
        check(tag + "mặc định là form đăng nhập, có liên kết Đăng ký", page.is_visible("#toRegister") and not page.is_visible("#confirm"))
        page.click("#toRegister")
        check(tag + "chuyển sang form đăng ký (thêm Họ tên, Nhập lại mật khẩu)", page.is_visible("#confirm") and page.is_visible("#fullName") and page.inner_text("#loginBtn") == "Đăng ký")
        page.fill("#username", "sv_browser"); page.fill("#password", "matkhau1"); page.fill("#confirm", "khac")
        page.click("#loginBtn")
        page.wait_for_selector("#msg:not([hidden])")
        check(tag + "báo lỗi khi nhập lại mật khẩu không khớp", "không khớp" in page.inner_text("#msg"), page.inner_text("#msg"))
        page.fill("#username", "admin"); page.fill("#confirm", "matkhau1")
        page.click("#loginBtn")
        page.wait_for_function("document.getElementById('msg').textContent.includes('tồn tại')") if False else page.wait_for_selector("#msg:has-text('tồn tại')")
        check(tag + "không cho đăng ký trùng tên 'admin'", True)
        page.fill("#username", "sv_browser"); page.fill("#fullName", "Sinh Viên Thử")
        page.click("#loginBtn")
        page.wait_for_url(f"http://127.0.0.1:{port}/documents", timeout=10000)
        body = page.inner_text("body")
        check(tag + "đăng ký xong vào thẳng hệ thống, hiện đúng tên và vai trò Người dùng", "Sinh Viên Thử" in body and "Người dùng" in body, body[:200])
        check(tag + "người dùng mới không thấy mục Quản trị", page.locator("a[href='/admin']").count() == 0)
        real = [m for m in problems if "favicon" not in m.lower() and "401" not in m and "409" not in m]
        check(tag + "không lỗi console", not real, "; ".join(real)[:200])
        b.close()
    finally:
        srv.terminate()


def main():
    srv = subprocess.Popen([sys.executable, os.path.join(HERE, "e2e_server.py"), str(PORT)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(URL + "/api/health", timeout=1); break
            except Exception:
                time.sleep(0.2)
        with sync_playwright() as p:
            b = p.chromium.launch()
            ctx = b.new_context(viewport={"width": 1200, "height": 900})
            login(ctx, PORT)
            page = ctx.new_page()
            problems = []
            page.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e: problems.append(str(e)))
            page.goto(URL)

            # 1) ảnh
            page.set_input_files("#fileInput", f"{FIX}/anh.png")
            page.wait_for_selector("#imgQuality:not([hidden])")
            check("ảnh: hiện đánh giá chất lượng", True)
            check("ảnh thường: không hiện phân trang/ô chọn trang PDF", page.is_hidden("#pager") and page.is_hidden("#pdfRow"))
            check("ô chọn file nhận cả ảnh lẫn PDF", "pdf" in (page.get_attribute("#fileInput", "accept") or ""))
            check("ảnh: tuỳ chọn nối dòng có nhưng TẮT mặc định (đúng từng dòng như ảnh)", page.is_visible("#reflowText") and not page.is_checked("#reflowText"))
            page.click("#ocrBtn")
            check("ảnh: nút Dừng hiện khi đang chạy", page.is_visible("#cancelBtn"))
            check("ảnh: tuỳ chọn nối dòng bị khoá khi đang chạy", page.is_disabled("#reflowText"))
            page.wait_for_selector("#results:not([hidden])")
            check("ảnh: có kết quả", "Dòng chắc chắn" in page.input_value("#resultText"))
            check("ảnh: nút Dừng ẩn sau khi xong", page.is_hidden("#cancelBtn"))

            # 2) bấm dòng trùng nội dung -> chọn đúng lần xuất hiện thứ 2
            rows = page.locator("#ovLayer g.ovline")
            rows.nth(2).click()  # "Dòng trùng" lần 2
            sel = page.evaluate("(() => { const t = document.getElementById('resultText'); return [t.selectionStart, t.selectionEnd]; })()")
            full = page.input_value("#resultText")
            check("dòng trùng: chọn đúng lần thứ 2", sel[0] == full.rfind("Dòng trùng"), str(sel))

            # 3) Xuất PDF: phải tải được file PDF thật
            with page.expect_download(timeout=15000) as dl:
                page.click("#pdfBtn")
            path = dl.value.path()
            head = open(path, "rb").read(5)
            check("xuất PDF: tải được file .pdf hợp lệ", dl.value.suggested_filename.endswith(".pdf") and head == b"%PDF-", f"{dl.value.suggested_filename} {head!r}")
            check("xuất PDF: nút trở lại bình thường", page.is_enabled("#pdfBtn") and "PDF" in page.inner_text("#pdfBtn"))

            # 4) PDF làm đầu vào: PDF hỏng bị từ chối; PDF scan nhiều trang được OCR từng trang
            page.click("#removeBtn")
            page.set_input_files("#fileInput", f"{FIX}/tai-lieu.pdf")
            page.wait_for_selector("#alert:not([hidden])")
            check("PDF hỏng: báo lỗi rõ ràng", "PDF" in page.inner_text("#alert"), page.inner_text("#alert"))
            check("PDF hỏng: quay về trạng thái chưa có file", page.is_hidden("#preview") and page.is_visible("#dropzone"))

            reqs = []
            page.on("request", lambda r: reqs.append(r.post_data or "") if r.url.endswith("/api/ocr") and r.method == "POST" else None)
            page.set_input_files("#fileInput", f"{FIX}/scan.pdf")
            page.wait_for_selector("#pager:not([hidden])")
            check("PDF nhiều trang: hiện phân trang + ô chọn trang", "Trang 1/2" in page.inner_text("#pageInfo") and page.is_visible("#pdfRow"))
            page.wait_for_selector("#imgQuality:not([hidden])")
            check("PDF: có Quality Score của trang đang xem", "trang 1" in page.inner_text("#imgQuality"))
            page.click("#pageNext")
            page.wait_for_selector("#pageInfo:has-text('2/2')")
            check("PDF: sang trang 2 xem trước", page.is_disabled("#pageNext") and page.is_enabled("#pagePrev"))

            # --- Hiệu chỉnh ảnh thủ công
            check("hiệu chỉnh: ban đầu mặc định, nút đặt lại bị khoá", page.is_disabled("#adjReset") and page.is_hidden("#adjPreviewBox"))
            page.click("#adjustBox summary")
            page.fill("#adjBrightness", "30")
            page.dispatch_event("#adjBrightness", "input")
            page.check("#adjBw")
            page.wait_for_selector("#adjPreviewBox:not([hidden])")
            page.wait_for_selector("#adjBusy:empty", state="attached")
            check("hiệu chỉnh: hiện ảnh xem trước từ máy chủ", page.evaluate("document.getElementById('adjImg').naturalWidth") > 0)
            check("hiệu chỉnh: hiện giá trị đã chỉnh và mở khoá nút đặt lại", page.inner_text("#vBrightness") == "+30" and page.is_enabled("#adjReset"))
            page.fill("#pageRange", "9")
            page.click("#ocrBtn")
            check("PDF: phạm vi trang sai bị chặn, không gọi OCR", "Phạm vi trang không hợp lệ" in page.inner_text("#alert") and not reqs)
            page.fill("#pageRange", "")
            page.click("#ocrBtn")
            page.wait_for_selector("#results:not([hidden])", timeout=30000)
            check("PDF: OCR đủ 2 trang", "2/2 trang" in page.inner_text("#status"), page.inner_text("#status"))
            check("PDF: văn bản có tiêu đề từng trang", "=== Trang 1 ===" in page.input_value("#resultText") and "=== Trang 2 ===" in page.input_value("#resultText"))
            check("PDF: mỗi trang một yêu cầu, đều mang hiệu chỉnh", len(reqs) == 2 and all("adj_brightness" in r and "30" in r and "adaptive" in r for r in reqs) and "doc_id" in reqs[0])
            check("PDF: bảng đầu vào → đầu ra có 2 dòng theo trang", page.locator("#summary .pagetable tr.pg").count() == 2)
            check("PDF: có 2 cột ĐẦU VÀO / ĐẦU RA tô màu", page.locator("#summary .iocol.in .tile.yellow, #summary .iocol.in .tile.green").count() >= 1 and page.locator("#summary .iocol.out .tile.yellow, #summary .iocol.out .tile.green, #summary .iocol.out .tile.red").count() >= 1)
            check("đầu vào: có điểm SAU xử lý so với trước", "Sau khi xử lý" in page.inner_text("#summary") and page.locator("#summary .tdelta").count() == 1)
            page.click("#summary .pagetable tr.pg >> nth=1")
            check("bấm hàng trang 2: chuyển xem trang 2", "Trang 2" in page.inner_text("#resInfo") and page.locator("#summary .pagetable tr.pg.current").count() == 1)
            check("trang kết quả: chip màu đầu vào/đầu ra", page.locator("#pageQuality .chip.yellow, #pageQuality .chip.green").count() >= 2)
            page.click("#adjReset")
            check("hiệu chỉnh: đặt lại về mặc định", page.input_value("#adjBrightness") == "0" and page.is_hidden("#adjPreviewBox") and page.is_disabled("#adjReset"))
            page.click("#removeBtn")
            check("xóa file: dọn sạch trạng thái PDF", page.is_hidden("#pager") and page.is_hidden("#results") and page.input_value("#pageRange") == "")

            # 4b) Dừng giữa chừng khi đang nhận diện ảnh
            page.set_input_files("#fileInput", f"{FIX}/anh2.png")   # ảnh khác để không trúng bộ nhớ đệm (kết quả tức thì)
            page.wait_for_selector("#imgQuality:not([hidden])")
            page.click("#ocrBtn")
            page.click("#cancelBtn")
            page.wait_for_selector("#status:has-text('Đã dừng')", timeout=15000)
            check("dừng: báo đã dừng, nút OCR dùng lại được", page.is_enabled("#ocrBtn"))

            # 5) dán ảnh từ clipboard
            page.click("#removeBtn")
            page.evaluate("""async () => {
              const c = document.createElement('canvas'); c.width = 300; c.height = 200;
              c.getContext('2d').fillRect(10, 10, 100, 50);
              const blob = await new Promise(r => c.toBlob(r, 'image/png'));
              const dt = new DataTransfer(); dt.items.add(new File([blob], 'image.png', {type: 'image/png'}));
              window.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));
            }""")
            page.wait_for_selector("#previewImg:not([hidden])", timeout=5000)
            check("dán ảnh: hiện xem trước", "anh-dan-" in page.inner_text("#fileName"))

            # 6) file sai loại
            page.click("#removeBtn")
            open(f"{FIX}/bad.txt", "w").write("x")
            page.set_input_files("#fileInput", f"{FIX}/bad.txt")
            check("file sai loại: báo lỗi", page.is_visible("#alert"))

            real = [m for m in problems if "favicon" not in m.lower() and "422" not in m and "400" not in m]   # 422/400 = PDF scan làm Ground Truth / PDF hỏng bị từ chối (đúng thiết kế)
            check("không có lỗi/cảnh báo console (kể cả CSP)", not real, "; ".join(real)[:300])
            b.close()
            feature_checks(p, ai=False)
            feature_checks(p, ai=True)
            review_checks(p)
            register_checks(p)
    finally:
        srv.terminate()
    print(f"\n{sum(results)}/{len(results)} đạt")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
