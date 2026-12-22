(() => {
  const $ = (id) => document.getElementById(id);
  const MAX_IMAGE = 10 * 1024 * 1024; // khớp giới hạn ở backend
  const MAX_PDF = 20 * 1024 * 1024;   // PDF nhiều trang làm đầu vào OCR (khớp backend)
  const EXT_RE = /\.(png|jpe?g|webp)$/i;
  const PDF_RE = /\.pdf$/i;
  const BAD_TYPE_MSG = "Chỉ hỗ trợ file ảnh PNG, JPG, JPEG, WEBP hoặc PDF.";

  const dropzone = $("dropzone"), input = $("fileInput"), preview = $("preview"), previewImg = $("previewImg");
  const ocrBtn = $("ocrBtn"), btnText = $("ocrBtnText"), progress = $("progress"), progressBar = progress.firstElementChild;
  const alertBox = $("alert"), statusBox = $("status");
  const results = $("results"), resultText = $("resultText"), badge = $("editedBadge");

  const imgTools = $("imgTools"), autoBox = $("autoOrient"), enhanceSel = $("enhanceMode");
  const cancelBtn = $("cancelBtn"), reflowBox = $("reflowText");
  const rotBtns = [$("rotLeft"), $("rotRight"), $("rotReset")];
  const LV = { green: "Tốt", yellow: "Cần chú ý", red: "Kém" };
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const levelOf = (pct) => (pct >= 90 ? "green" : pct >= 75 ? "yellow" : "red");
  const imgQuality = $("imgQuality"), aiPanel = $("aiPanel");
  let lineInfo = [];      // thông tin từng dòng OCR gốc: {text, conf, level, bad}
  let paraInfo = [];      // các đoạn văn (nhiều dòng đã nối): {text, conf} - để AI Review biết độ tin cậy của đoạn
  let aiAvailable = false, aiBusy = false, aiProvider = "AI";

  let file = null;        // file đang chọn
  let previewUrl = null;  // URL ảnh xem trước
  let objectUrl = null;   // object URL (chỉ dùng cho ảnh)
  let baseUrl = null;     // ảnh xem trước gốc (chưa xoay)
  let rotation = 0;       // góc xoay thủ công theo chiều kim đồng hồ: 0 / 90 / 180 / 270
  let busy = false;       // đang OCR
  let loading = false;    // (giữ cờ cho các kiểm tra chặn thao tác)
  let token = 0;          // đổi file giữa chừng thì bỏ qua kết quả cũ
  let abortCtl = null;    // dùng để dừng yêu cầu OCR đang chạy
  let cancelled = false;  // người dùng bấm "Dừng"
  let firstImgClass = ""; // (không còn dùng)

  // PDF nhiều trang: PDF được tải lên một lần, sau đó OCR/xem từng trang theo doc_id
  let pdf = null;                 // {docId, pages} khi đang chọn PDF
  let pageNo = 1;                 // trang đang xem trước (đếm từ 1)
  const pageBlobs = new Map();    // số trang -> object URL của ảnh trang
  let parts = [];                 // kết quả từng trang: {page, text, lines, quality, ...} hoặc {page, failed, message}
  let viewIdx = 0;                // trang đang xem trong phần kết quả

  // Kết quả OCR: tách riêng bản gốc và bản đang chỉnh sửa
  let original = "";      // KẾT QUẢ OCR GỐC - không bao giờ bị sửa bởi thao tác chỉnh sửa
  let edited = "";        // nội dung hiện tại trong ô chỉnh sửa (dùng cho sao chép / xuất file)

  // ---------- Thông báo / trạng thái ----------
  const showAlert = (msg, type = "error") => {
    alertBox.textContent = msg;
    alertBox.className = `alert ${type}`;
    alertBox.hidden = false;
  };
  const clearAlert = () => { alertBox.hidden = true; };
  const setStatus = (text, kind = "idle") => {
    statusBox.textContent = text;
    statusBox.className = `status ${kind}`;
  };
  let toastTimer;
  const toast = (msg) => {
    const t = $("toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 2200);
  };
  // Đồng hồ: hiện số giây đã chờ ở thanh trạng thái để người dùng biết máy vẫn đang chạy
  let timerId = null, t0 = 0, baseStatus = "";
  const tick = () => { const sec = Math.floor((Date.now() - t0) / 1000); setStatus(sec >= 3 ? `${baseStatus} (${sec} giây)` : baseStatus, "working"); };
  const working = (text) => { baseStatus = text; tick(); };
  const startTimer = () => { t0 = Date.now(); clearInterval(timerId); timerId = setInterval(tick, 1000); };
  const stopTimer = () => { clearInterval(timerId); timerId = null; };

  const setProgress = (pct) => { // pct = null -> chạy vô định; số -> thanh tiến trình theo trang
    progress.hidden = pct === false;
    progress.classList.toggle("determinate", typeof pct === "number");
    progressBar.style.width = typeof pct === "number" ? `${pct}%` : "";
  };

  const ICON = { green: "🟢", yellow: "🟡", red: "🔴" };
  let lastQ = null, lastAdvice = null, lastLabel = "";

  // Quality Score = chất lượng ẢNH ĐẦU VÀO (không phải OCR Confidence, càng không phải Accuracy)
  function showQuality(q, label, advice) {
    lastQ = q; lastAdvice = advice || null; lastLabel = label || "";
    previewImg.className = q ? `lv-${q.level}` : "";
    if (!q) { imgQuality.hidden = true; return; }
    imgQuality.className = `qbox ${q.level}`;
    imgQuality.replaceChildren();
    const head = el("b", null, `${ICON[q.level]} Quality Score${label ? ` (${label})` : ""}: ${q.score}%`);
    imgQuality.append(head, document.createTextNode(` — ${advice ? advice.title : `Chất lượng ảnh ${LV[q.level].toLowerCase()}`}`));
    imgQuality.append(el("p", "qsum", advice ? advice.summary : (q.issues.length ? "Ảnh có vấn đề có thể ảnh hưởng kết quả OCR." : "Ảnh có chất lượng tốt, phù hợp để nhận diện.")));
    if (q.issues.length) {
      const ul = el("ul");
      q.issues.forEach((i) => ul.append(el("li", null, `${i.label}: ${i.message}`)));
      imgQuality.append(ul);
    }
    if (advice && advice.suggestions.length) {
      const p = el("p", "qsug"); p.append(el("b", null, "Đề xuất: "), document.createTextNode(advice.suggestions.join(" ")));
      imgQuality.append(p);
    }
    const mode = enhanceSel.value;
    let plan = "";
    if (mode === "off") plan = "Đang tắt xử lý ảnh — ảnh được giữ nguyên trước khi nhận diện.";
    else if (mode === "strong") plan = "Chế độ mạnh: cân bằng ánh sáng, tăng tương phản và chuyển thành bản scan đen trắng trước khi nhận diện.";
    else if (advice) plan = advice.plan.length ? `Hệ thống sẽ tự: ${advice.plan.map((x) => x.text.toLowerCase()).join(", ")}.` : advice.plan_note;
    if (plan) { const p = el("p", "qplan"); p.append(el("b", null, "Xử lý trước khi nhận diện: "), document.createTextNode(plan)); imgQuality.append(p); }
    if (advice && mode === "auto" && advice.recommend_strong) imgQuality.append(el("p", "qplan", "Nếu kết quả chưa tốt, hãy thử chế độ “Tăng cường mạnh”."));
    if (advice && advice.recapture) imgQuality.append(el("p", "qplan", "Có vấn đề xử lý phần mềm không khắc phục hết được: nên chụp/quét lại nếu có thể."));
    imgQuality.append(el("p", "qfoot", "Quality Score chỉ đánh giá ảnh đầu vào, không phải độ chính xác của kết quả OCR. Ảnh gốc luôn được giữ nguyên."));
    imgQuality.hidden = false;
  }
  enhanceSel.addEventListener("change", () => { if (lastQ) showQuality(lastQ, lastLabel, lastAdvice); });

  // Ô kết quả tự giãn theo nội dung (tối đa 80% chiều cao màn hình, quá nữa thì cuộn trong ô)
  function fitResult() {
    if (resultText.hidden) return;
    resultText.style.height = "auto";
    const max = window.innerHeight * 0.8;
    resultText.style.height = Math.min(resultText.scrollHeight + 2, max) + "px";
  }
  window.addEventListener("resize", fitResult);

  const baseName = () => (file ? file.name.replace(/\.[^.]+$/, "") : "ket_qua").replace(/[\\/:*?"<>|]+/g, "_") || "ket_qua";
  const suffix = () => (edited !== original ? "edited" : "ocr");

  // ---------- Chỉnh ảnh (có xem trước) ----------
  const ADJ_IDS = { brightness: "adjBrightness", contrast: "adjContrast", sharpen: "adjSharpen", angle: "adjAngle" };
  const adjBw = $("adjBw"), adjInvert = $("adjInvert"), adjResetBtn = $("adjReset");
  const adjInputs = [...Object.values(ADJ_IDS).map($), adjBw, adjInvert];
  const cap1 = (k) => k[0].toUpperCase() + k.slice(1);
  let adjSeq = 0, adjTimer = null, adjUrl = null, smallCache = { url: null, blob: null };

  function adjValues() {
    const v = {};
    for (const [k, id] of Object.entries(ADJ_IDS)) v[k] = Number($(id).value);
    v.bw = adjBw.checked; v.invert = adjInvert.checked;
    return v;
  }
  const adjIsDefault = () => { const v = adjValues(); return !(v.brightness || v.contrast || v.sharpen || v.angle || v.bw || v.invert); };
  function appendAdj(body) {   // gửi cùng yêu cầu OCR / xem trước; máy chủ bỏ qua giá trị mặc định
    const v = adjValues();
    for (const k of Object.keys(ADJ_IDS)) body.append(`adj_${k}`, v[k]);
    body.append("adj_bw", v.bw ? "adaptive" : "off");
    if (v.invert) body.append("adj_invert", "1");
  }
  function syncAdjUi() {
    const v = adjValues();
    for (const k of Object.keys(ADJ_IDS)) {
      const out = $(`v${cap1(k)}`);
      out.textContent = k === "angle" ? `${v[k] > 0 ? "+" : ""}${v[k]}°` : (v[k] > 0 && k !== "sharpen" ? `+${v[k]}` : String(v[k]));
      out.parentElement.classList.toggle("changed", v[k] !== 0);
    }
    const def = adjIsDefault();
    adjResetBtn.disabled = def || busy;
    $("adjState").textContent = def ? "" : "· đã chỉnh";
  }
  // Ảnh gửi đi xem trước đã thu nhỏ (≤1000px) nên rất nhẹ; máy chủ dùng đúng hàm hiệu chỉnh sẽ chạy khi OCR
  function smallBlob(src) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => {
        const k = Math.min(1, 1000 / Math.max(img.naturalWidth, img.naturalHeight));
        const w = Math.max(1, Math.round(img.naturalWidth * k)), h = Math.max(1, Math.round(img.naturalHeight * k));
        const c = document.createElement("canvas");
        c.width = w; c.height = h;
        const ctx = c.getContext("2d");
        ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, w, h);
        ctx.drawImage(img, 0, 0, w, h);
        c.toBlob((b) => (b ? resolve(b) : reject(new Error("toBlob"))), "image/jpeg", 0.9);
      };
      img.onerror = reject;
      img.src = src;
    });
  }
  async function refreshAdjPreview() {
    const box = $("adjPreviewBox"), img = $("adjImg"), my = token, seq = ++adjSeq;
    if (!file || !previewUrl || adjIsDefault()) { box.hidden = true; return; }
    box.hidden = false; img.classList.add("stale"); $("adjBusy").textContent = "· đang cập nhật";
    try {
      if (smallCache.url !== previewUrl) {
        const blob = await smallBlob(previewUrl);
        if (my !== token) return;
        smallCache = { url: previewUrl, blob };
      }
      const body = new FormData();
      body.append("image", smallCache.blob, "preview.jpg");
      appendAdj(body);
      const res = await fetch("/api/adjust-preview", { method: "POST", body });
      if (!res.ok) throw new Error("preview");
      const blob = await res.blob();
      if (seq !== adjSeq || my !== token) return;
      const url = URL.createObjectURL(blob);
      if (adjUrl) URL.revokeObjectURL(adjUrl);
      adjUrl = url; img.src = url;
      img.classList.remove("stale"); $("adjBusy").textContent = "";
    } catch {
      if (seq === adjSeq && my === token) $("adjBusy").textContent = "· không tạo được ảnh xem trước";
    }
  }
  const scheduleAdjPreview = () => { clearTimeout(adjTimer); adjTimer = setTimeout(refreshAdjPreview, 300); };
  function onAdjChange() {
    syncAdjUi();
    scheduleAdjPreview();
    if (!results.hidden && !busy) setStatus("Đã chỉnh ảnh. Nhấn “Nhận diện chữ” để nhận diện lại.", "idle");
  }
  adjInputs.forEach((e) => { e.addEventListener("input", onAdjChange); e.addEventListener("change", onAdjChange); });
  function resetAdjust() {
    for (const id of Object.values(ADJ_IDS)) $(id).value = 0;
    adjBw.checked = false; adjInvert.checked = false;
    clearTimeout(adjTimer); adjSeq++;
    if (adjUrl) { URL.revokeObjectURL(adjUrl); adjUrl = null; }
    smallCache = { url: null, blob: null };
    $("adjPreviewBox").hidden = true;
    syncAdjUi();
  }
  adjResetBtn.addEventListener("click", () => { if (busy) return; resetAdjust(); if (!results.hidden) setStatus("Đã đặt lại ảnh. Nhấn “Nhận diện chữ” để nhận diện lại.", "idle"); });

  syncAdjUi();

  // ---------- PDF nhiều trang: xem trước từng trang ----------
  async function pageBlobUrl(n) {
    if (pageBlobs.has(n)) return pageBlobs.get(n);
    const my = token;
    const res = await fetch(`/api/pdf-page?doc_id=${encodeURIComponent(pdf.docId)}&page=${n}`);
    if (!res.ok) {
      const j = await res.json().catch(() => null);
      throw new Error(j && j.message ? j.message : "Không xem trước được trang này.");
    }
    const url = URL.createObjectURL(await res.blob());
    if (my !== token || !pdf) { URL.revokeObjectURL(url); throw new Error("stale"); }
    pageBlobs.set(n, url);
    return url;
  }
  function updatePager() {
    const show = !!pdf && pdf.pages > 1;
    $("pager").hidden = !show;
    if (!show) return;
    $("pageInfo").textContent = `Trang ${pageNo}/${pdf.pages}`;
    $("pagePrev").disabled = busy || pageNo <= 1;
    $("pageNext").disabled = busy || pageNo >= pdf.pages;
  }
  async function loadPreviewPage(n, my = token) {
    if (!pdf) return;
    pageNo = n; updatePager();
    showQuality(null);
    let base;
    try { base = await pageBlobUrl(n); } catch (e) { if (my === token && e.message !== "stale") showAlert(e.message); return; }
    if (my !== token || pageNo !== n) return;
    baseUrl = base;
    try { previewUrl = rotation ? await rotatedUrl(baseUrl, rotation) : baseUrl; } catch { previewUrl = baseUrl; }
    if (my !== token || pageNo !== n) return;
    previewImg.src = previewUrl; previewImg.hidden = false;
    scheduleAdjPreview();
    try {
      const body = new FormData(); body.append("doc_id", pdf.docId); body.append("page", n);
      const r = await fetch("/api/quality", { method: "POST", body });
      const j = await r.json();
      if (my === token && pageNo === n && j.success) showQuality(j.quality, pdf.pages > 1 ? `trang ${n}` : "", j.advice);
    } catch { /* bỏ qua */ }
  }
  $("pagePrev").addEventListener("click", () => { if (pdf && !busy && pageNo > 1) loadPreviewPage(pageNo - 1); });
  $("pageNext").addEventListener("click", () => { if (pdf && !busy && pageNo < pdf.pages) loadPreviewPage(pageNo + 1); });

  // "1-3, 5" -> [1,2,3,5]; rỗng = tất cả các trang; sai định dạng/ngoài phạm vi -> null
  function parsePages(text, total) {
    const t = text.trim();
    if (!t) return Array.from({ length: total }, (_, i) => i + 1);
    const set = new Set();
    for (const piece of t.split(/[,;\s]+/).filter(Boolean)) {
      const m = /^(\d{1,4})(?:-(\d{1,4}))?$/.exec(piece);
      if (!m) return null;
      const a = Number(m[1]), b = m[2] ? Number(m[2]) : a;
      if (a < 1 || b < a || b > total) return null;
      for (let k = a; k <= b; k++) set.add(k);
    }
    return [...set].sort((x, y) => x - y);
  }
  $("pageRange").addEventListener("input", (e) => { e.target.classList.toggle("invalid", !!pdf && !parsePages(e.target.value, pdf.pages)); });

  // ---------- Chọn / xóa file ----------
  async function setFile(f) {
    if (!f || busy || loading) return;
    clearAlert();
    const isPdf = PDF_RE.test(f.name) || f.type === "application/pdf";
    if (isPdf) {
      if (f.size === 0) return showAlert("File rỗng hoặc không đọc được.");
      if (f.size > MAX_PDF) return showAlert("File PDF quá lớn, vui lòng chọn file nhỏ hơn 20 MB.");
    } else {
      if (!EXT_RE.test(f.name)) return showAlert(BAD_TYPE_MSG);
      if (f.type && !/^image\/(png|jpeg|webp)$/.test(f.type)) return showAlert(BAD_TYPE_MSG);
      if (f.size === 0) return showAlert("File rỗng hoặc không đọc được.");
      if (f.size > MAX_IMAGE) return showAlert("Ảnh quá lớn, vui lòng chọn ảnh dưới 10 MB.");
    }

    resetFile();
    const my = ++token;
    file = f;
    $("fileName").textContent = f.name;
    dropzone.hidden = true;
    preview.hidden = false;

    if (isPdf) {   // PDF nhiều trang: gửi lên một lần, sau đó làm việc theo từng trang
      loading = true;
      $("fileMeta").textContent = "PDF · đang đọc...";
      setStatus("Đang đọc file PDF...", "working");
      try {
        const body = new FormData(); body.append("file", f);
        const res = await fetch("/api/pdf-open", { method: "POST", body });
        const j = await res.json().catch(() => null);
        if (my !== token) return;
        if (!j || !j.success) { loading = false; resetFile(true); return showAlert(j ? j.message : "Không thể kết nối tới máy chủ."); }
        pdf = { docId: j.doc_id, pages: j.pages };
      } catch {
        if (my !== token) return;
        loading = false; resetFile(true);
        return showAlert("Không thể kết nối tới máy chủ.");
      }
      loading = false;
      $("pdfRow").hidden = false;
      $("pageTotal").textContent = `(PDF có ${pdf.pages} trang)`;
      $("fileMeta").textContent = `PDF · ${pdf.pages} trang · sẵn sàng nhận diện`;
      imgTools.hidden = false; updateRotUi();
      setStatus(pdf.pages > 1 ? `Đã tải PDF ${pdf.pages} trang. Nhấn “Nhận diện chữ” để nhận diện tất cả các trang (hoặc nhập phạm vi trang).` : "Đã tải PDF. Nhấn “Nhận diện chữ” để bắt đầu.", "idle");
      ocrBtn.disabled = false;
      await loadPreviewPage(1, my);
      return;
    }

    objectUrl = previewUrl = baseUrl = URL.createObjectURL(f);
    previewImg.src = previewUrl; previewImg.hidden = false;
    imgTools.hidden = false; updateRotUi();
    $("fileMeta").textContent = "Ảnh · sẵn sàng nhận diện";
    setStatus("Đã tải file. Nhấn “Nhận diện chữ” để bắt đầu.", "idle");
    ocrBtn.disabled = false;
    try { // kiểm tra chất lượng ảnh (không chặn việc OCR nếu lỗi)
      const body = new FormData(); body.append("file", f);
      const r = await fetch("/api/quality", { method: "POST", body });
      const j = await r.json();
      if (my === token && j.success) showQuality(j.quality, "", j.advice);
    } catch { /* bỏ qua */ }
  }

  // Đưa giao diện về trạng thái chưa có file (giữ nguyên thông báo lỗi nếu keepAlert)
  function resetFile(keepAlert = false) {
    token++;
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    pageBlobs.forEach((u) => URL.revokeObjectURL(u));
    pageBlobs.clear();
    file = previewUrl = objectUrl = baseUrl = null;
    pdf = null; pageNo = 1; parts = []; viewIdx = 0;
    $("pdfRow").hidden = true; $("pageRange").value = ""; $("pageRange").classList.remove("invalid");
    $("resPager").hidden = true; $("resPageTag").textContent = "";
    updatePager();
    rotation = 0;
    firstImgClass = "";
    imgTools.hidden = true;
    $("processedBox").hidden = true;
    original = edited = "";
    resultText.value = ""; fitResult();
    loading = false;
    previewImg.hidden = true;
    resetAdjust();
    showQuality(null);
    lineInfo = []; paraInfo = [];
    if (window.__aiReset) window.__aiReset();
    dropzone.hidden = false;
    preview.hidden = true;
    results.hidden = true;
    ocrBtn.disabled = true;
    setProgress(false);
    setStatus("Chưa có file", "idle");
    if (!keepAlert) clearAlert();
  }

  dropzone.addEventListener("click", () => input.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); }
  });
  input.addEventListener("change", () => { setFile(input.files[0]); input.value = ""; });
  $("removeBtn").addEventListener("click", () => { if (!busy) resetFile(); });

  // Kéo thả (chặn trình duyệt tự mở file khi thả ra ngoài vùng upload)
  ["dragover", "drop"].forEach((ev) => window.addEventListener(ev, (e) => e.preventDefault()));
  ["dragenter", "dragover"].forEach((ev) => dropzone.addEventListener(ev, () => dropzone.classList.add("dragover")));
  ["dragleave", "drop"].forEach((ev) => dropzone.addEventListener(ev, () => dropzone.classList.remove("dragover")));
  dropzone.addEventListener("drop", (e) => setFile(e.dataTransfer.files[0]));

  // Dán ảnh từ clipboard (ví dụ ảnh chụp màn hình) bằng Ctrl+V; dán chữ bình thường vào ô kết quả không bị ảnh hưởng
  window.addEventListener("paste", (e) => {
    const item = [...(e.clipboardData ? e.clipboardData.items : [])].find((it) => it.kind === "file" && it.type.startsWith("image/"));
    if (!item) return;
    e.preventDefault();
    const blob = item.getAsFile();
    const ext = { "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp" }[blob && blob.type];
    if (!ext) return showAlert(BAD_TYPE_MSG);
    setFile(new File([blob], `anh-dan-${Date.now()}.${ext}`, { type: blob.type }));
  });

  // ---------- Xoay ảnh ----------
  function updateRotUi() {
    $("rotInfo").textContent = rotation ? `Đã xoay ${rotation}° theo chiều kim đồng hồ` : "";
    $("rotReset").hidden = !rotation;
  }

  // Vẽ ảnh xoay vào canvas (tối đa 1600px) và trả về data URL để xem trước
  function rotatedUrl(src, deg) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => {
        const k = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
        const w = Math.round(img.naturalWidth * k), h = Math.round(img.naturalHeight * k);
        const swap = deg % 180 !== 0;
        const c = document.createElement("canvas");
        c.width = swap ? h : w; c.height = swap ? w : h;
        const ctx = c.getContext("2d");
        ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, c.width, c.height); // ảnh PNG trong suốt -> nền trắng
        ctx.translate(c.width / 2, c.height / 2);
        ctx.rotate((deg * Math.PI) / 180);
        ctx.drawImage(img, -w / 2, -h / 2, w, h);
        resolve(c.toDataURL("image/jpeg", 0.88));
      };
      img.onerror = reject;
      img.src = src;
    });
  }

  async function rotateBy(delta) {
    if (!file || busy || loading || !baseUrl) return;
    const my = token, next = (((rotation + delta) % 360) + 360) % 360;
    try {
      const url = next === 0 ? baseUrl : await rotatedUrl(baseUrl, next);
      if (my !== token) return;
      rotation = next;
      previewUrl = url;
      previewImg.src = url;
      updateRotUi();
      scheduleAdjPreview();
      if (!results.hidden) setStatus("Ảnh đã xoay. Nhấn “Nhận diện chữ” để nhận diện lại.", "idle");
    } catch {
      showAlert("Không thể xoay ảnh xem trước. Vui lòng thử lại.");
    }
  }
  reflowBox.addEventListener("change", () => { if (!results.hidden) setStatus("Đã đổi cách ngắt dòng. Nhấn “Nhận diện chữ” để áp dụng.", "idle"); });
  $("rotLeft").addEventListener("click", () => rotateBy(-90));
  $("rotRight").addEventListener("click", () => rotateBy(90));
  $("rotReset").addEventListener("click", () => rotateBy(-rotation));

  // ---------- Gọi OCR ----------
  function setBusy(state) {
    busy = state;
    rotBtns.concat([autoBox, enhanceSel, reflowBox, $("pageRange")], adjInputs).forEach((e) => { e.disabled = state; });
    cancelBtn.hidden = !state;
    cancelBtn.disabled = false;
    ocrBtn.disabled = state || !file;
    ocrBtn.classList.toggle("loading", state);
    btnText.textContent = state ? "Đang nhận diện..." : "🔍 Nhận diện chữ";
    $("removeBtn").disabled = state;
    syncAdjUi(); updatePager();
  }

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // OCR một ảnh (hoặc một trang PDF). Trả về {ok, ...kết quả} hoặc {ok:false, message}
  async function ocrImage(page) {
    for (let attempt = 0; attempt < 6; attempt++) {
      if (cancelled) return { aborted: true };
      const body = new FormData();
      if (pdf) { body.append("doc_id", pdf.docId); body.append("page", page); } else body.append("file", file);
      body.append("rotation", rotation);
      body.append("auto_orient", autoBox.checked ? "1" : "0");
      body.append("enhance", enhanceSel.value);
      body.append("lang", $("langMode").value);
      body.append("reflow", reflowBox.checked ? "1" : "0");
      body.append("want_preview", "1");
      appendAdj(body);
      let res, json;
      try {
        res = await fetch("/api/ocr", { method: "POST", body, signal: abortCtl && abortCtl.signal });
      } catch (e) {
        if (e && e.name === "AbortError") return { aborted: true };
        return { ok: false, message: "Không thể kết nối tới máy chủ." };
      }
      try { json = await res.json(); } catch { json = null; }
      if (!json) return { ok: false, message: `Máy chủ trả về phản hồi không hợp lệ (mã ${res.status}).` };
      if (res.status === 429) { await sleep(1500); continue; } // máy chủ đang bận -> thử lại
      if (json.success) return { ok: true, ...json };
      if (res.status === 422) return { ok: false, empty: true, message: json.message, quality: json.quality, advice: json.advice };
      return { ok: false, message: json.message };
    }
    return { ok: false, message: "Hệ thống đang bận. Vui lòng thử lại sau ít giây." };
  }

  async function runOcr() {
    if (!file) return showAlert("Vui lòng chọn một ảnh trước khi nhận diện.");
    if (busy || loading) return; // chặn bấm nhiều lần
    let pages = [1];
    if (pdf) {
      pages = parsePages($("pageRange").value, pdf.pages);
      if (!pages) { $("pageRange").classList.add("invalid"); return showAlert(`Phạm vi trang không hợp lệ. Nhập số trang từ 1 đến ${pdf.pages}, ví dụ: 1-3, 5 (để trống = tất cả).`); }
    }
    const my = token, multi = pages.length > 1;
    cancelled = false;
    abortCtl = new AbortController();
    setBusy(true);
    clearAlert();
    results.hidden = true;
    ai.reset();
    startTimer();
    const got = [];     // kết quả từng trang theo thứ tự (kể cả trang lỗi)
    try {
      for (let k = 0; k < pages.length; k++) {
        if (cancelled) break;
        const pg = pages[k];
        working(multi ? `Đang nhận diện trang ${pg} (${k + 1}/${pages.length})...` : "Đang nhận diện văn bản...");
        setProgress(multi ? Math.round((k / pages.length) * 100) : null);
        const r = await ocrImage(pg);
        if (my !== token) return;
        if (r.aborted) break;
        if (!r.ok) { got.push({ page: pg, failed: true, message: r.message, empty: !!r.empty, quality: r.quality || null, advice: r.advice || null }); continue; }
        got.push({ page: pg, text: r.text, lines: r.lines || [], processed: r.processed_preview || null, size: r.image_size || null, quality: r.quality, quality_after: r.quality_after || null,
          advice: r.input_advice || null, notes: r.notes || [], ms: r.elapsed_ms || 0, cached: !!r.cached, level: r.level, confidence: r.confidence,
          bad: r.bad_words || 0, paras: r.paragraphs || [], hwModel: !!r.handwriting_model, choice: r.preprocess_choice || null, rot: rotation, img: pdf ? null : previewUrl });
      }
      if (my !== token) return;
      const okParts = got.filter((p) => !p.failed);
      if (!okParts.length) {
        if (cancelled) { setStatus("Đã dừng.", "warn"); return; }
        const f = got[0];
        if (f && f.quality && !pdf) showQuality(f.quality, "", f.advice);
        setStatus("Không thể xử lý file. Vui lòng thử lại.", "error");
        return showAlert(f ? (multi ? `${f.message} (trang ${f.page})` : f.message) : "Không thể xử lý file. Vui lòng thử lại.", f && f.empty ? "warn" : "error");
      }
      parts = got;
      original = parts.map((p) => (multi ? `=== Trang ${p.page} ===\n` : "") + (p.text || "")).join(multi ? "\n\n" : "");
      edited = original;
      lineInfo = parts.flatMap((p) => (p.lines || []).map((l) => ({ ...l, page: p.page })));
      paraInfo = parts.flatMap((p) => p.paras || []);
      renderResults();
      const failed = got.filter((p) => p.failed);
      if (cancelled) setStatus(`Đã dừng — giữ kết quả ${okParts.length}/${pages.length} trang đã xong.`, "warn");
      else setStatus(multi ? `Nhận diện hoàn tất ${okParts.length}/${pages.length} trang` : "Nhận diện hoàn tất", failed.length ? "warn" : "done");
      if (failed.length) showAlert(`Không nhận diện được trang ${failed.map((p) => p.page).join(", ")}: ${failed[0].message}`, "warn");
    } catch {
      setStatus("Không thể xử lý file. Vui lòng thử lại.", "error");
      showAlert("Không thể xử lý file. Vui lòng thử lại.");
    } finally {
      stopTimer();
      abortCtl = null;
      if (my === token) { setBusy(false); setProgress(false); } else { setBusy(false); }
    }
  }
  ocrBtn.addEventListener("click", runOcr);
  cancelBtn.addEventListener("click", () => {
    cancelled = true;
    cancelBtn.disabled = true;
    if (abortCtl) abortCtl.abort(); // trang đang xử lý dở sẽ bị bỏ, các trang đã xong được giữ lại
    baseStatus = "Đang dừng..."; tick();
  });
  window.addEventListener("beforeunload", (e) => { if (busy) { e.preventDefault(); e.returnValue = ""; } });

  // ---------- Hiển thị & chỉnh sửa kết quả ----------
  function updateBadge() {
    badge.hidden = edited === original;
    renderLayout();
  }

  const confOf = (lines) => {
    let num = 0, den = 0;
    lines.forEach((l) => { if (l.conf != null) { const n = Math.max(1, l.text.length); num += l.conf * n; den += n; } });
    return den ? Math.round((num / den) * 10) / 10 : null;
  };
  const avgOf = (a) => Math.round(a.reduce((x, y) => x + y, 0) / a.length);
  const worst = (lv) => (lv.includes("red") ? "red" : lv.includes("yellow") ? "yellow" : "green");

  function renderResults() {
    resultText.value = edited;
    setTab("layout");
    updateBadge();
    renderSummary();
    renderOverlay();
    showResultPage(0);
    results.hidden = false;
    fitResult();
    results.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // Xem ảnh gốc / ảnh sau xử lý / chip màu của MỘT trang trong kết quả
  async function showResultPage(i) {
    const p = parts[i];
    if (!p) return;
    viewIdx = i;
    const multi = parts.length > 1;
    $("resPager").hidden = !multi;
    $("resInfo").textContent = `Trang ${p.page} (${i + 1}/${parts.length})`;
    $("resPrev").disabled = i === 0;
    $("resNext").disabled = i === parts.length - 1;
    $("resPageTag").textContent = pdf ? `· trang ${p.page}` : "";
    document.querySelectorAll(".pagetable tr.pg").forEach((tr, k) => tr.classList.toggle("current", k === i));
    const img = $("resultImg");
    img.className = p.quality ? `lv-${p.quality.level}` : "";
    showProcessed(p);
    renderPageChips(p);
    const my = token;
    try {
      let url = p.img;
      if (pdf) { url = await pageBlobUrl(p.page); if (p.rot) url = await rotatedUrl(url, p.rot); }
      if (my !== token || viewIdx !== i) return;
      if (url) img.src = url;
    } catch { /* ảnh xem lại không tải được: bỏ qua, văn bản vẫn dùng bình thường */ }
  }
  $("resPrev").addEventListener("click", () => showResultPage(viewIdx - 1));
  $("resNext").addEventListener("click", () => showResultPage(viewIdx + 1));

  function renderPageChips(p) {
    const pq = $("pageQuality");
    pq.replaceChildren();
    if (p.failed) { pq.append(el("span", "chip red", `Trang ${p.page}: không nhận diện được`)); return; }
    if (p.quality) pq.append(el("span", `chip ${p.quality.level}`, `${ICON[p.quality.level]} Đầu vào · Quality ${p.quality.score}%`));
    if (p.quality_after) pq.append(el("span", `chip ${p.quality_after.level}`, `➜ sau xử lý ${p.quality_after.score}%`));
    if (p.confidence != null) { const lv = p.level || levelOf(p.confidence); pq.append(el("span", `chip ${lv}`, `${ICON[lv]} Đầu ra · OCR Confidence ${p.confidence}%`)); }
  }

  // Ảnh sau xử lý + danh sách việc hệ thống đã làm (ảnh gốc ở khung trên luôn giữ nguyên)
  function showProcessed(part) {
    const notes = $("processedNotes"), pp = part && part.processed;
    $("processedBox").hidden = !pp;
    notes.replaceChildren();
    if (!pp) { $("ovLayer").replaceChildren(); return; }
    const pimg = $("processedImg");
    if (pimg.getAttribute("src") !== pp) pimg.src = pp; // đổi trang -> onload sẽ vẽ lại khung
    renderOverlay();
    (part.notes && part.notes.length ? part.notes : ["Ảnh đủ tốt nên được giữ nguyên, không cần xử lý thêm."]).forEach((t) => notes.append(el("li", null, t)));
  }

  function tile(cls, name, val, pct, cap) {
    const t = el("div", `tile ${cls}`);
    t.append(el("div", "tname", name), el("div", "tval", val));
    if (pct != null) {
      const bar = el("div", "bar"), fill = el("i", cls);
      fill.style.width = `${Math.max(0, Math.min(100, pct))}%`;
      bar.append(fill); t.append(bar);
    }
    t.append(el("p", "tcap", cap || ""));
    return t;
  }

  // ĐẦU VÀO: Quality Score (ảnh gốc → sau xử lý)  ➜  ĐẦU RA: OCR Confidence.
  // Màu: xanh = tốt, vàng = cần chú ý, đỏ = kém. Quality ≠ Confidence (xem chú thích bên dưới bảng).
  function renderSummary() {
    const box = $("summary");
    box.replaceChildren();
    const okp = parts.filter((p) => !p.failed);
    const count = { green: 0, yellow: 0, red: 0 };
    lineInfo.forEach((l) => { count[l.level]++; });
    const overall = confOf(lineInfo);
    const lvl = overall == null ? "yellow" : levelOf(overall);

    // --- Đầu vào
    const inTiles = el("div", "tiles");
    const qs = okp.filter((x) => x.quality), qa = okp.filter((x) => x.quality_after);
    let sb = null;
    if (qs.length) {
      sb = avgOf(qs.map((x) => x.quality.score));
      const ql = worst(qs.map((x) => x.quality.level));
      const cap = qs.length === 1 ? (qs[0].advice ? qs[0].advice.summary : LV[ql]) : `Trung bình ${qs.length} trang · ${qs.filter((x) => x.quality.level !== "green").length} trang cần chú ý`;
      inTiles.append(tile(ql, `${ICON[ql]} Ảnh gốc`, `${sb}%`, sb, cap));
    } else {
      inTiles.append(tile("none", "Ảnh gốc", "—", null, "Chưa có điểm chất lượng cho ảnh này."));
    }
    if (qa.length && sb != null) {
      const sa = avgOf(qa.map((x) => x.quality_after.score)), la = worst(qa.map((x) => x.quality_after.level)), diff = sa - sb;
      const t = tile(la, `${ICON[la]} Sau khi xử lý`, `${sa}%`, sa,
        diff > 0 ? "Xử lý ảnh giúp ảnh dễ đọc hơn." : diff < 0 ? "Ảnh sau xử lý kém hơn ảnh gốc: thử đổi chế độ xử lý hoặc chỉnh tay." : "Xử lý không làm thay đổi điểm chất lượng.");
      t.querySelector(".tval").append(el("span", `tdelta ${diff > 0 ? "up" : diff < 0 ? "down" : "same"}`, diff > 0 ? `▲ +${diff}` : diff < 0 ? `▼ ${diff}` : "＝"));
      inTiles.append(t);
    } else {
      inTiles.append(tile("none", "Sau khi xử lý", "—", null, "Chưa có điểm chất lượng sau xử lý."));
    }

    // --- Đầu ra
    const cCap = { green: "Model khá tự tin về kết quả này.", yellow: "Nên kiểm tra các dòng vàng/đỏ ở danh sách bên dưới.", red: "Nhiều dòng kém chắc chắn: hãy đối chiếu với ảnh gốc." }[lvl];
    const cTile = tile(overall == null ? "none" : lvl, `${overall == null ? "" : ICON[lvl] + " "}OCR Confidence`, overall == null ? "—" : `${overall}%`, overall,
      overall == null ? "" : `${cCap} (Độ tự tin của model, không phải độ đúng thật.)`);
    const outTiles = el("div", "tiles");
    outTiles.append(cTile);

    const col = (cls, title, sub, tiles) => {
      const c = el("div", `iocol ${cls}`), hd = el("div", "iohead");
      hd.append(el("b", null, title), el("span", null, sub));
      c.append(hd, tiles);
      return c;
    };
    const panel = el("div", "iopanel");
    panel.append(col("in", "ĐẦU VÀO", "chất lượng ảnh (Quality Score)", inTiles), el("div", "ioarrow", "➜"), col("out", "ĐẦU RA", "độ tin cậy của kết quả", outTiles));
    panel.querySelector(".ioarrow").setAttribute("aria-hidden", "true");
    box.append(panel);

    // --- Loại chữ phát hiện tự động (không còn bắt người dùng chọn trước) + lựa chọn xử lý ảnh
    const sc = { printed: 0, handwriting: 0, unknown: 0 };
    lineInfo.forEach((l) => { if (sc[l.script] != null) sc[l.script]++; });
    const scp = el("p", "scriptline", `Loại chữ tự nhận diện: ${sc.printed} dòng chữ in · ${sc.handwriting} dòng chữ viết tay · ${sc.unknown} dòng chưa rõ.`);
    box.append(scp);
    if (sc.handwriting + sc.unknown > 0 && okp.length && !okp.some((p) => p.hwModel)) {
      box.append(el("p", "why warnline", "⚠ Chưa có mô hình chữ viết tay (models/viethtr.pth): các dòng viết tay được đọc bằng mô hình chữ in nên có thể sai nhiều. Hãy kiểm tra kỹ các dòng này."));
    }
    const orig = okp.filter((p) => p.choice && p.choice.used === "off");
    if (orig.length) box.append(el("p", "why", `Đã so sánh với ảnh gốc: ${orig.length} trang dùng ảnh ít xử lý vì cho kết quả đáng tin hơn ảnh đã xử lý tự động.`));

    // --- Phân bố màu các dòng
    const total = lineInfo.length;
    if (total) {
      const wrap = el("div", "distwrap"), bar = el("div", "distbar");
      bar.setAttribute("role", "img");
      bar.setAttribute("aria-label", `${count.green} dòng tốt, ${count.yellow} dòng cần xem, ${count.red} dòng nghi sai`);
      ["green", "yellow", "red"].forEach((k) => {
        if (!count[k]) return;
        const seg = el("i", k);
        seg.style.width = `${(count[k] / total) * 100}%`;
        seg.title = `${count[k]} dòng ${{ green: "tốt", yellow: "cần xem", red: "nghi sai" }[k]}`;
        bar.append(seg);
      });
      const cap = el("div", "distcap");
      cap.append(el("span", null, `Độ tin cậy của ${total} dòng`), el("span", null, `${count.green} tốt · ${count.yellow} cần xem · ${count.red} nghi sai`));
      wrap.append(cap, bar);
      box.append(wrap);
    }

    // --- Bảng từng trang (PDF nhiều trang)
    if (parts.length > 1) {
      const wrap = el("div", "tablewrap"), tb = el("table", "pagetable"), head = el("tr");
      ["Trang", "Đầu vào (chất lượng ảnh)", "Sau xử lý", "Đầu ra (OCR Confidence)", "Dòng cần xem"].forEach((h) => head.append(el("th", null, h)));
      tb.append(head);
      parts.forEach((p, i) => {
        const tr = el("tr", "pg");
        tr.tabIndex = 0;
        tr.title = "Bấm để xem ảnh và kết quả của trang này";
        if (p.failed) {
          const c0 = el("td", "red", `Trang ${p.page}`), c1 = el("td", "fail", `Không nhận diện được: ${p.message}`);
          c1.colSpan = 4;
          tr.append(c0, c1);
        } else {
          const lvOut = p.confidence == null ? null : (p.level || levelOf(p.confidence));
          const lvs = [p.quality && p.quality.level, lvOut].filter(Boolean);
          const cell = (lv, text) => { const td = el("td"); td.append(lv ? el("span", `chip ${lv}`, `${ICON[lv]} ${text}`) : el("span", "muted", "—")); return td; };
          const c0 = el("td", lvs.length ? worst(lvs) : "", `Trang ${p.page}`);
          const redN = p.lines.filter((l) => l.level === "red").length, yelN = p.lines.filter((l) => l.level === "yellow").length;
          const flag = el("td", null, redN || yelN ? `${redN} đỏ · ${yelN} vàng` : "Không có");
          tr.append(c0, cell(p.quality && p.quality.level, p.quality ? `${p.quality.score}%` : ""), cell(p.quality_after && p.quality_after.level, p.quality_after ? `${p.quality_after.score}%` : ""),
            cell(lvOut, p.confidence == null ? "" : `${p.confidence}%`), flag);
        }
        const go = () => { showResultPage(i); $("resultImg").scrollIntoView({ behavior: "smooth", block: "center" }); };
        tr.addEventListener("click", go);
        tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
        tb.append(tr);
      });
      wrap.append(tb);
      box.append(wrap);
    }

    const chips = el("div", "chips");
    const bad = okp.reduce((a, x) => a + x.bad, 0);
    if (bad) chips.append(el("span", "chip", `Từ nghi sai chính tả/dấu: ${bad}`));
    const ms = okp.reduce((a, x) => a + x.ms, 0);
    chips.append(el("span", "chip", `⏱ ${(ms / 1000).toFixed(1)} giây${okp.every((x) => x.cached) ? " (từ bộ nhớ đệm)" : ""}`));
    if (parts.length > 1) chips.append(el("span", "chip", `📄 ${okp.length}/${parts.length} trang đã nhận diện`));
    [...new Set(okp.flatMap((x) => x.notes))].forEach((n) => chips.append(el("span", "chip", `🛠 ${n}`)));
    box.append(chips);

    const leg = el("p", "iolegend");
    leg.append(el("span", null, "Đầu vào: 🟢 ảnh tốt · 🟡 có vấn đề nhẹ · 🔴 ảnh kém"), el("span", null, "Đầu ra: 🟢 ≥ 90% · 🟡 75–90% · 🔴 < 75%"));
    box.append(leg, el("p", "muted tilenote", "Quality Score cho biết ảnh dễ hay khó đọc (kèm điểm sau xử lý để biết xử lý có giúp ích không); OCR Confidence cho biết model tự tin đến đâu (không phải độ đúng thật)."));
  }

  // ---------- Khung + % độ tin cậy vẽ trực tiếp lên ảnh ----------
  const SVGNS = "http://www.w3.org/2000/svg";
  const LV_COLOR = { green: "#16a34a", yellow: "#eab308", red: "#dc2626" };

  // Số dòng cùng nội dung đứng trước dòng li của trang pi (= chỉ số 0-based, đếm theo thứ tự các trang)
  function nthOf(pi, li) {
    const text = parts[pi].lines[li].text;
    let n = 0;
    for (let a = 0; a <= pi; a++) {
      const ls = parts[a].lines || [], end = a === pi ? li : ls.length;
      for (let b = 0; b < end; b++) if (ls[b].text === text) n++;
    }
    return n;
  }

  function highlightLine(pi, li, on) {
    document.querySelectorAll(`[data-pi="${pi}"][data-li="${li}"]`).forEach((n) => n.classList.toggle("hl", on));
  }

  function renderOverlay() {
    const svg = $("ovLayer"), img = $("processedImg"), p = parts[viewIdx];
    svg.replaceChildren();
    const W = p && p.size ? p.size[0] : 0, H = p && p.size ? p.size[1] : 0;
    if (!p || !p.lines || !W || !H || !$("showOverlay").checked || !img.clientWidth) { svg.style.display = "none"; return; }
    svg.style.display = "";
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    const only = $("onlyBad").checked;
    const px = (n) => n / (img.clientWidth / W);   // đổi px trên màn hình -> đơn vị toạ độ ảnh, để chữ luôn đọc được dù ảnh to hay nhỏ
    p.lines.forEach((l, li) => {
      if (!l.box || (only && l.level === "green")) return;
      const col = LV_COLOR[l.level] || LV_COLOR.green;
      const [x0, y0, x1, y1] = l.box;
      // cỡ nhãn theo chiều cao dòng chữ trên màn hình (8–12px) để không che chữ khi dòng nhỏ
      const fs = px(Math.max(8, Math.min(12, (y1 - y0) / px(1) * 0.85))), pad = fs * 0.2, lh = fs + pad * 2;
      const g = document.createElementNS(SVGNS, "g");
      g.setAttribute("class", "ovline");
      g.dataset.pi = viewIdx; g.dataset.li = li;
      const tip = document.createElementNS(SVGNS, "title");
      tip.textContent = `${l.conf == null ? "—" : Math.round(l.conf) + "%"} · ${l.script === "handwriting" ? "chữ viết tay · " : l.script === "printed" ? "chữ in · " : ""}${l.text}${l.bad.length ? `\n⚠ Từ nghi sai: ${l.bad.join(", ")}` : ""}`;
      const r = document.createElementNS(SVGNS, "rect");
      r.setAttribute("class", "ovbox");
      r.setAttribute("x", x0); r.setAttribute("y", y0);
      r.setAttribute("width", Math.max(1, x1 - x0)); r.setAttribute("height", Math.max(1, y1 - y0));
      r.setAttribute("fill", col); r.setAttribute("fill-opacity", ".12");
      r.setAttribute("stroke", col); r.setAttribute("stroke-width", px(2));
      const label = (l.conf == null ? "—" : `${Math.round(l.conf)}%`) + (l.bad.length ? " ⚠" : "") + (l.script === "handwriting" ? " ✍" : "");
      const lw = label.length * fs * 0.64 + pad * 2;
      // nhãn đặt cạnh khung, canh giữa theo chiều dọc: bên phải -> bên trái -> (hết chỗ) phía trên
      const gap = px(3), cy = (y0 + y1) / 2 - lh / 2;
      let lx, ly = Math.max(0, Math.min(cy, H - lh));
      if (x1 + gap + lw <= W) lx = x1 + gap;
      else if (x0 - gap - lw >= 0) lx = x0 - gap - lw;
      else { lx = Math.max(0, Math.min(x0, W - lw)); ly = y0 - lh >= 0 ? y0 - lh : y0; }
      const bg = document.createElementNS(SVGNS, "rect");
      bg.setAttribute("x", lx); bg.setAttribute("y", ly); bg.setAttribute("width", lw); bg.setAttribute("height", lh);
      bg.setAttribute("fill", col); bg.setAttribute("rx", px(3));
      const t = document.createElementNS(SVGNS, "text");
      t.setAttribute("x", lx + pad); t.setAttribute("y", ly + pad + fs * 0.85); t.setAttribute("font-size", fs);
      t.textContent = label;
      g.append(tip, r, bg, t);
      g.addEventListener("click", () => selectInEditor(l.text, nthOf(viewIdx, li)));
      g.addEventListener("mouseenter", () => highlightLine(viewIdx, li, true));
      g.addEventListener("mouseleave", () => highlightLine(viewIdx, li, false));
      svg.append(g);
    });
  }
  { // vẽ lại khi ảnh tải xong, đổi kích thước (cửa sổ, ẩn/hiện khung kết quả) hoặc bật/tắt hiển thị
    const pimg = $("processedImg");
    pimg.addEventListener("load", renderOverlay);
    let raf = 0;
    const again = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(renderOverlay); };
    if ("ResizeObserver" in window) new ResizeObserver(again).observe(pimg); else window.addEventListener("resize", again);
    $("showOverlay").addEventListener("change", renderOverlay);
  }

  $("onlyBad").addEventListener("change", renderOverlay);

  function selectInEditor(text, nth = 0) {
    setTab("edit");
    const v = resultText.value;
    let i = -1;
    for (let k = 0, from = 0; k <= nth; k++) { i = v.indexOf(text, from); if (i < 0) break; from = i + Math.max(1, text.length); }
    if (i < 0) i = v.indexOf(text); // dòng trùng đã bị sửa/xóa bớt -> chọn lần xuất hiện đầu tiên
    if (i < 0) return toast("Dòng này đã được chỉnh sửa");
    resultText.focus();
    resultText.setSelectionRange(i, i + text.length);
    const before = v.slice(0, i).split("\n").length - 1, total = v.split("\n").length;
    resultText.scrollTop = Math.max(0, (before / total) * resultText.scrollHeight - resultText.clientHeight / 2);
  }

  // ---------- Xem kết quả theo bố cục trong ảnh / chỉnh sửa văn bản ----------
  const layoutView = $("layoutView");
  let tab = "layout";
  function setTab(name) {
    tab = name;
    const edit = name === "edit";
    $("tabLayout").classList.toggle("active", !edit); $("tabLayout").setAttribute("aria-selected", String(!edit));
    $("tabEdit").classList.toggle("active", edit); $("tabEdit").setAttribute("aria-selected", String(edit));
    resultText.hidden = !edit;
    layoutView.hidden = edit;
    $("layoutHint").hidden = edit;
    if (edit) fitResult(); else renderLayout();
  }
  $("tabLayout").addEventListener("click", () => setTab("layout"));
  $("tabEdit").addEventListener("click", () => setTab("edit"));

  // Dựng bản xem theo bố cục từ nội dung đang có trong ô chỉnh sửa; thông tin căn lề lấy từ lineInfo theo thứ tự dòng.
  // Số dòng chữ khác số dòng OCR (đang nối đoạn, hoặc bạn đã thêm/xóa dòng) thì căn trái hết để không gán sai căn lề.
  function renderLayout() {
    if (!layoutView || layoutView.hidden) return;
    layoutView.replaceChildren();
    const rows = resultText.value.split("\n");
    const isHead = (t) => /^=== Trang \d+ ===$/.test(t.trim());
    const textRows = rows.filter((t) => t.trim() && !isHead(t));
    if (!textRows.length) { layoutView.append(el("span", "empty", "Chưa có nội dung.")); return; }
    const useMeta = textRows.length === lineInfo.length && lineInfo.every((l) => l.align);
    const seen = new Map();
    let k = 0, prevBlank = true;
    rows.forEach((t) => {
      if (isHead(t)) { layoutView.append(el("span", "pghead", t.trim().replace(/=/g, "").trim())); prevBlank = true; return; }
      if (!t.trim()) { if (!prevBlank) layoutView.append(el("span", "sp")); prevBlank = true; return; }
      prevBlank = false;
      const m = useMeta ? lineInfo[k] : null;
      k++;
      const cls = ["ln"];
      if (m) {
        if (m.align !== "left") cls.push(m.align);
        else if (m.indent) cls.push(`in${Math.min(3, m.indent)}`);
        if (m.big) cls.push("big");
      }
      const d = el("span", cls.join(" "), t.trim());
      const nth = seen.get(t) || 0; seen.set(t, nth + 1);
      d.title = "Bấm để sửa dòng này";
      d.addEventListener("click", () => selectInEditor(t, nth));
      layoutView.append(d);
    });
  }

  // Mọi thao tác gõ / dán / xóa đều chỉ cập nhật bản "edited", KHÔNG đụng tới "original"
  resultText.addEventListener("input", () => { edited = resultText.value; badge.hidden = edited === original; fitResult(); });

  function setEdited(v) { edited = v; resultText.value = v; updateBadge(); fitResult(); }

  // ---------- Sao chép ----------
  async function copyText() {
    const text = resultText.value;
    if (!text) return showAlert("Không có nội dung để sao chép.", "warn");
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      try { // dự phòng cho trình duyệt không cho dùng Clipboard API
        setTab("edit");
        resultText.focus(); resultText.select();
        if (!document.execCommand("copy")) throw new Error();
        resultText.setSelectionRange(text.length, text.length);
      } catch {
        return showAlert("Trình duyệt không cho phép sao chép. Hãy chọn văn bản rồi nhấn Ctrl+C.");
      }
    }
    clearAlert();
    toast("Đã sao chép văn bản");
  }
  $("copyBtn").addEventListener("click", copyText);

  // ---------- Xóa / Khôi phục ----------
  $("clearBtn").addEventListener("click", () => {
    if (!resultText.value) return toast("Nội dung đang trống");
    if (!confirm("Bạn có chắc muốn xóa nội dung hiện tại?\n(Kết quả OCR ban đầu vẫn được giữ, có thể khôi phục.)")) return;
    setEdited("");
    resultText.focus();
    toast("Đã xóa nội dung");
  });

  $("restoreBtn").addEventListener("click", () => {
    if (!original) return showAlert("Chưa có kết quả OCR để khôi phục.", "warn");
    if (edited === original) return toast("Nội dung đang là kết quả OCR ban đầu");
    if (edited && !confirm("Khôi phục sẽ thay thế nội dung bạn đã chỉnh sửa bằng kết quả OCR ban đầu. Tiếp tục?")) return;
    setEdited(original);
    toast("Đã khôi phục kết quả OCR");
  });

  // ---------- Tải file ----------
  function download(blob, name) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.rel = "noopener";
    a.style.display = "none";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000); // để trình duyệt kịp ghi file (thu hồi quá sớm làm tải về bị hỏng/không chạy)
  }

  // Xuất TXT / DOCX / PDF / JSON: dùng chung một endpoint với chế độ Quản lý tài liệu; luôn xuất VĂN BẢN ĐANG HIỂN THỊ
  // (bản bạn đã chỉnh/chấp nhận). Đề xuất AI chưa chấp nhận không bao giờ nằm trong file xuất.
  const EXPORT_MIME = { txt: "text/plain", docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document", pdf: "application/pdf", json: "application/json" };
  let exporting = false;
  async function exportAs(fmt, btn) {
    if (exporting) return;
    if (!resultText.value.trim()) return showAlert(`Không có nội dung để xuất ${fmt.toUpperCase()}.`, "warn");
    exporting = true;
    const label = btn.textContent;
    btn.disabled = true; btn.textContent = `Đang tạo ${fmt.toUpperCase()}...`;
    try {
      const body = { text: resultText.value, format: fmt, filename: baseName() };
      if (fmt === "json" || fmt === "docx") {          // docx cần vị trí dòng để nối đoạn và căn lề
        body.raw_text = original;
        body.lines = lineInfo.map((l, i) => ({ id: i, text: l.text, raw: l.raw, conf: l.conf, level: l.level, script: l.script, engine: l.engine, box: l.box }));
        body.confidence = confOf(lineInfo);
        const p0 = parts.find((p) => !p.failed);
        body.image_size = p0 ? p0.size : null;
      }
      const res = await fetch("/api/export-text", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!res.ok) {
        const json = await res.json().catch(() => null);
        throw new Error(json && json.message ? json.message : `Máy chủ không tạo được file (mã ${res.status}).`);
      }
      const buf = await res.arrayBuffer();
      if (fmt === "pdf") {
        const head = new TextDecoder("latin1").decode(new Uint8Array(buf, 0, Math.min(5, buf.byteLength)));
        if (!head.startsWith("%PDF")) throw new Error("File PDF nhận về không hợp lệ. Hãy khởi động lại ứng dụng rồi thử lại.");
      }
      download(new Blob([buf], { type: EXPORT_MIME[fmt] }), `${baseName()}_${suffix()}.${fmt}`);
      clearAlert();
    } catch (e) {
      showAlert(e && e.message && !/Failed to fetch|NetworkError/i.test(e.message) ? e.message : `Không thể tạo file ${fmt.toUpperCase()} (không kết nối được máy chủ). Hãy kiểm tra ứng dụng còn đang chạy rồi thử lại.`);
    } finally {
      exporting = false; btn.disabled = false; btn.textContent = label;
    }
  }
  document.querySelectorAll("[data-export]").forEach((b) => b.addEventListener("click", () => exportAs(b.dataset.export, b)));

  // ---------- Kiểm tra bằng AI: rà soát TOÀN BỘ dòng (giao diện + logic chung trong aireview.js) ----------
  // Luồng: OCR -> bấm Kiểm tra bằng AI -> AI trả trạng thái cho TỪNG dòng (kể cả dòng không lỗi) -> bạn chấp nhận/từ chối từng đề xuất.
  // "original" (OCR nguyên bản) không bao giờ bị ghi đè; chấp nhận một đề xuất chỉ sửa đúng dòng đó và khôi phục được.
  fetch("/api/config").then((r) => r.json()).then((j) => { aiAvailable = !!j.ai_available; aiProvider = j.ai_provider || "AI"; }).catch(() => {});

  const aiLines = () => lineInfo.map((l, i) => ({ i, text: l.text, conf: l.conf, script: l.script || null, box: l.box || null, page: l.page || null })).filter((l) => l.text.trim());
  const pageImgs = new Map();   // trang -> ảnh đã xử lý (để cắt vùng từng dòng khi đối chiếu)

  const ai = AIReview.mount(aiPanel, {
    toast,
    available: () => aiAvailable,
    getLines: aiLines,
    confirm: (n) => confirm(`Chỉ NỘI DUNG VĂN BẢN (không gồm ảnh) của toàn bộ ${n} dòng sẽ được gửi tới dịch vụ ${aiProvider} để kiểm tra từ dòng đầu đến dòng cuối. Văn bản OCR của bạn sẽ không bị tự động thay đổi. Tiếp tục?`),
    setBusy: (b) => { const btn = $("aiBtn"); btn.disabled = b; btn.textContent = b ? "🤖 AI đang kiểm tra..." : "🤖 Kiểm tra bằng AI"; },
    start: (lines, postJson) => postJson("/api/ai/start", { lines }),
    applyChange: (before, after, occ) => {
      const nv = AIReview.applyToText(resultText.value, before, after, occ);
      if (nv == null) return false;
      setEdited(nv);
      return true;
    },
    localFlags: () => lineInfo.filter((l) => l.level !== "green" && l.text.trim()),
    focusLine: (v) => {
      const pi = Math.max(0, parts.findIndex((p) => p.page === v.page));
      const li = (parts[pi] && parts[pi].lines || []).findIndex((l) => l.text === v.before && JSON.stringify(l.box) === JSON.stringify(v.box));
      showResultPage(pi);
      const box = $("processedBox");
      if (box) box.scrollIntoView({ behavior: "smooth", block: "center" });
      if (li >= 0) { setTimeout(() => { highlightLine(pi, li, true); setTimeout(() => highlightLine(pi, li, false), 2500); }, 250); }
      else selectInEditor(v.before, 0);
    },
    lineCrop: (v) => {
      const p = parts.find((x) => x.page === v.page);
      if (!p || !p.processed || !p.size || !v.box) return null;
      let img = pageImgs.get(p.page);
      if (!img) { img = new Image(); img.src = p.processed; pageImgs.set(p.page, img); }
      if (!img.complete || !img.naturalWidth) return null;
      const k = img.naturalWidth / p.size[0], [x0, y0, x1, y1] = v.box.map((n) => n * k), pad = 6;
      const sx = Math.max(0, x0 - pad), sy = Math.max(0, y0 - pad), sw = Math.min(img.naturalWidth - sx, x1 - x0 + 2 * pad), sh = Math.min(img.naturalHeight - sy, y1 - y0 + 2 * pad);
      if (sw < 4 || sh < 4) return null;
      const c = document.createElement("canvas"), scale = Math.min(3, 420 / sw);
      c.width = Math.round(sw * scale); c.height = Math.round(sh * scale);
      c.getContext("2d").drawImage(img, sx, sy, sw, sh, 0, 0, c.width, c.height);
      return c.toDataURL("image/png");
    },
  });
  $("aiBtn").addEventListener("click", () => { if (!resultText.value.trim()) return showAlert("Không có nội dung để kiểm tra.", "warn"); ai.run(); });
  window.__aiReset = () => ai.reset();
})();
