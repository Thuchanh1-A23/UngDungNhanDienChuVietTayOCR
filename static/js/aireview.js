/*
 * Giao diện "Kiểm tra bằng AI" cho TOÀN BỘ dòng OCR - dùng chung cho Nhận diện nhanh (script.js) và Duyệt tài liệu (review.js).
 *
 * Nguyên tắc:
 *  - Mọi dòng đều có trạng thái (kể cả dòng không có lỗi). "Đã kiểm tra" nghĩa là AI đã xem dòng đó, KHÔNG phải chắc chắn đúng.
 *  - Không bao giờ tự đổi văn bản: chỉ khi người dùng bấm Chấp nhận (từng dòng, hoặc chọn nhiều đề xuất rồi bấm Chấp nhận) mới sửa ĐÚNG dòng đó.
 *  - Còn dòng chưa kiểm tra được -> không báo hoàn tất, hiện số lượng + vị trí, có nút thử lại chỉ cho các dòng đó.
 *
 *  AIReview.mount(root, opts) -> { run, load }
 *  AIReview.applyToText(text, before, after, occurrence) -> văn bản mới | null   (hàm thuần, có test)
 */
(function (global) {
  "use strict";

  const STATUS = {
    ok: { icon: "✔", label: "Đã kiểm tra", full: "Đã kiểm tra, không phát hiện vấn đề" },
    review: { icon: "⚠", label: "Cần xem xét", full: "Có dấu hiệu cần xem xét" },
    fix: { icon: "✎", label: "Có đề xuất sửa", full: "Có đề xuất chỉnh sửa" },
    unsure: { icon: "?", label: "Chưa đủ căn cứ", full: "Không đủ căn cứ để kết luận" },
    unchecked: { icon: "…", label: "Chưa kiểm tra", full: "Chưa kiểm tra được" },
  };
  const SCRIPT = { printed: "Chữ in", handwriting: "Chữ viết tay", unknown: "Chưa rõ loại chữ" };
  const CERT = { high: "cao", medium: "trung bình", low: "thấp" };
  const FILTERS = [
    ["attention", "Cần chú ý"], ["all", "Tất cả"], ["fix", "Có đề xuất sửa"], ["review", "Cần xem xét"],
    ["unchecked", "Chưa kiểm tra"], ["ok", "Đã kiểm tra"],
  ];
  const PAGE = 100;

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

  /* Thay ĐÚNG dòng `before` bằng `after` trong văn bản. `occurrence`: đây là lần xuất hiện thứ mấy (từ 0) của dòng trùng nội dung.
     Không thấy nguyên dòng (người dùng đã sửa) -> thử một lần xuất hiện DUY NHẤT dưới dạng chuỗi con (văn bản đã nối dòng); không thì trả null (không ghi đè). */
  function applyToText(text, before, after, occurrence) {
    if (typeof text !== "string" || !before || before === after) return null;
    const arr = text.split("\n");
    const hits = [];
    arr.forEach((t, k) => { if (t === before) hits.push(k); });
    if (hits.length) {
      const idx = hits[Math.min(occurrence || 0, hits.length - 1)];
      arr[idx] = after;
      return arr.join("\n");
    }
    const first = text.indexOf(before);
    if (first >= 0 && text.indexOf(before, first + before.length) < 0) return text.slice(0, first) + after + text.slice(first + before.length);
    return null;
  }

  function mount(root, opts) {
    const state = { token: 0, job: null, filter: "attention", shown: PAGE, busy: false, timer: null, selected: new Set(), decisions: new Map(), expanded: new Set(), lines: [], occ: new Map() };
    const toast = opts.toast || (() => {});

    function computeOcc(lines) {
      const seen = new Map(), occ = new Map();
      lines.forEach((l) => { const n = seen.get(l.text) || 0; occ.set(l.i, n); seen.set(l.text, n + 1); });
      return occ;
    }

    async function postJson(url, body) {
      let res, json = null;
      try {
        res = await fetch(url, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
        json = await res.json().catch(() => null);
      } catch { throw { message: "Không kết nối được máy chủ." }; }
      if (res.status === 401) { location.href = "/login?next=" + encodeURIComponent(location.pathname); throw { message: "Cần đăng nhập." }; }
      if (!res.ok || !json || json.success === false) throw { message: (json && json.message) || `Lỗi máy chủ (${res.status}).`, detail: json && json.detail, code: json && json.code };
      return json;
    }

    // ---------------------------------------------------------------- Chạy / thử lại / nạp kết quả đã lưu
    function reset() {
      state.token++; clearTimeout(state.timer);
      state.job = null; state.busy = false; state.selected.clear(); state.decisions.clear(); state.expanded.clear();
      root.hidden = true; root.replaceChildren();
    }

    async function run() {
      if (state.busy) return;
      const lines = opts.getLines();
      if (!lines.length) return toast("Không có nội dung để kiểm tra.");
      if (opts.available && !opts.available()) return renderDown({ message: "AI kiểm tra hiện không khả dụng. Kết quả OCR vẫn được giữ nguyên.", detail: "Chưa cấu hình AI. Hãy đặt biến môi trường GEMINI_API_KEY rồi chạy lại ứng dụng." });
      if (!opts.confirm(lines.length)) return;
      state.lines = lines;
      state.occ = computeOcc(lines);
      state.selected.clear(); state.decisions.clear();
      state.busy = true; opts.setBusy && opts.setBusy(true);
      renderProgress(0, lines.length, "Đang gửi tới AI...");
      try {
        const out = await opts.start(lines, postJson);
        await poll(out.job_id);
      } catch (e) {
        renderDown(e);
      } finally {
        state.busy = false; opts.setBusy && opts.setBusy(false);
      }
    }

    async function retry() {
      if (state.busy || !state.job) return;
      state.busy = true; opts.setBusy && opts.setBusy(true);
      try {
        const out = state.job.job_id && state.job.live
          ? await postJson(`/api/ai/${state.job.job_id}/retry`)
          : await (opts.retry ? opts.retry(postJson) : Promise.reject({ message: "Không thể thử lại." }));
        renderProgress(0, state.job.summary ? state.job.summary.unchecked : 0, "Đang kiểm tra lại các dòng chưa xong...");
        await poll(out.job_id);
      } catch (e) {
        toast(e.message || "Không thể thử lại.");
        render();
      } finally {
        state.busy = false; opts.setBusy && opts.setBusy(false);
      }
    }

    function poll(jobId) {
      const token = state.token;
      return new Promise((resolve, reject) => {
        const tick = async () => {
          if (token !== state.token) return resolve(null);   // đã bắt đầu lại / đóng: bỏ theo dõi
          let json;
          try {
            const res = await fetch(`/api/ai/${jobId}`, { credentials: "same-origin" });
            json = await res.json().catch(() => null);
            if (!res.ok || !json || json.success === false) throw new Error((json && json.message) || `Lỗi máy chủ (${res.status}).`);
          } catch (e) { return reject({ message: e.message || "Mất kết nối khi theo dõi tiến độ." }); }
          json.live = true;
          if (json.state === "running") {
            renderProgress(json.done, json.to_do || json.total, "Đang kiểm tra");
            state.timer = setTimeout(tick, 900);
            return;
          }
          state.job = json;
          if (json.state === "failed") return reject({ message: json.error || "AI không kiểm tra được.", failedJob: json });
          render();
          resolve(json);
        };
        tick();
      });
    }

    async function load() {
      if (!opts.loadSaved) return;
      try {
        const saved = await opts.loadSaved();
        if (!saved || saved.state === "none") return;
        if (saved.state === "running") { state.lines = opts.getLines(); state.occ = computeOcc(state.lines); state.busy = true; opts.setBusy && opts.setBusy(true); try { await poll(saved.job_id); } finally { state.busy = false; opts.setBusy && opts.setBusy(false); } return; }
        state.lines = opts.getLines(); state.occ = computeOcc(state.lines);
        saved.live = false;
        state.job = saved;
        Object.entries(saved.decisions || {}).forEach(([k, v]) => state.decisions.set(Number(k), v));
        render();
      } catch { /* chưa có kết quả đã lưu: bỏ qua */ }
    }

    // ---------------------------------------------------------------- Hiển thị
    function shell() {
      root.hidden = false;
      root.replaceChildren();
    }

    function renderProgress(done, total, msg) {
      shell();
      const box = el("div", "aiprog");
      box.append(el("b", null, `🤖 ${msg}`));
      const p = el("progress"); p.max = Math.max(1, total); p.value = Math.min(done, total);
      p.setAttribute("aria-label", "Tiến độ kiểm tra bằng AI");
      box.append(p, el("span", "why", `${Math.min(done, total)}/${total} dòng đã xử lý trong lần chạy này`));
      root.append(box);
    }

    function renderDown(err) {
      shell();
      const msg = (err && err.message) || "AI kiểm tra hiện không khả dụng. Kết quả OCR vẫn được giữ nguyên.";
      root.append(el("p", "down", `⚠ ${msg}`));
      if (err && err.detail) root.append(el("p", "ainote", err.detail));
      root.append(el("p", "ainote", "Văn bản OCR của bạn không bị thay đổi. Chưa dòng nào được AI kiểm tra."));
      const flags = opts.localFlags ? opts.localFlags() : [];
      if (flags.length) {
        root.append(el("div", "sect", `Gợi ý kiểm tra cục bộ (không dùng AI) — ${flags.length} dòng có độ tin cậy thấp hoặc từ nghi sai`));
        const ul = el("ul", "flaglist");
        flags.slice(0, 30).forEach((l) => {
          const li = el("li", null, `${l.conf == null ? "" : `[${Math.round(l.conf)}%] `}${l.text}`);
          li.addEventListener("click", () => opts.focusLine && opts.focusLine(l));
          ul.append(li);
        });
        root.append(ul);
      }
      if (err && err.failedJob) { state.job = err.failedJob; root.append(retryButton()); }
      root.append(closeButton());
    }

    function retryButton() {
      const b = el("button", "btn-secondary", "↻ Thử lại các dòng chưa kiểm tra");
      b.type = "button";
      b.addEventListener("click", retry);
      return b;
    }
    function closeButton() {
      const b = el("button", "btn-secondary", "Đóng");
      b.type = "button";
      b.addEventListener("click", () => { root.hidden = true; });
      return b;
    }

    function visible(v) {
      const st = v.status, f = state.filter;
      if (f === "all") return true;
      if (f === "attention") return st !== "ok" && !(st === "fix" && state.decisions.has(v.i));
      if (f === "review") return st === "review" || st === "unsure";
      return st === f;
    }

    function render() {
      const job = state.job;
      if (!job) return;
      shell();
      const s = job.summary;
      const lines = job.lines || [];

      // ---- Tình trạng hoàn tất
      const head = el("div", "aihead");
      if (job.complete) head.append(el("b", null, `✔ Đã kiểm tra ${s.checked}/${s.total} dòng, từ đầu đến cuối tài liệu.`));
      else head.append(el("b", "incomplete", `⚠ CHƯA hoàn tất: mới kiểm tra ${s.checked}/${s.total} dòng.`));
      if (job.model) head.append(el("span", "why", `(${job.model})`));
      root.append(head);
      root.append(el("p", "ainote", "AI chỉ đề xuất — chưa có gì bị thay đổi trong văn bản. “Đã kiểm tra” nghĩa là AI đã xem dòng đó, không có nghĩa dòng chắc chắn đúng. Kết quả OCR gốc luôn được giữ và có thể khôi phục."));
      root.append(el("p", "ainote", job.grounding === "text_and_image_crops"
        ? "Đối chiếu: AI nhận cả văn bản và ảnh cắt từng dòng (khi có khung chữ)."
        : "Đối chiếu: AI chỉ nhận VĂN BẢN OCR, độ tin cậy và ngữ cảnh các dòng xung quanh — không xem ảnh gốc. Hãy tự đối chiếu ảnh với các dòng nghi ngờ."));

      if (!job.complete) {
        const ids = job.unchecked_ids || [];
        const warn = el("div", "unchecked-box");
        warn.append(el("div", null, `Chưa kiểm tra được ${ids.length} dòng (dòng ${compactIds(ids.map((n) => n + 1))}).`));
        if (job.error) warn.append(el("div", "why", job.error));
        else if ((job.failed_chunks || [])[0]) warn.append(el("div", "why", job.failed_chunks[0].error));
        warn.append(retryButton());
        root.append(warn);
      }

      // ---- Bộ đếm (là các bộ lọc)
      const counts = el("div", "aicounts");
      [["Tổng số dòng", s.total, "all"], ["Đã kiểm tra", s.checked, null], ["Không phát hiện vấn đề", s.ok, "ok"], ["Cần xem xét", s.review, "review"],
        ["Có đề xuất sửa", s.fix, "fix"], ["Không đủ căn cứ", s.unsure, "review"], ["Chưa kiểm tra được", s.unchecked, "unchecked"]].forEach(([label, n, f]) => {
        const c = el(f ? "button" : "div", `aicount${f === state.filter ? " active" : ""}`);
        if (f) { c.type = "button"; c.addEventListener("click", () => { state.filter = f; state.shown = PAGE; render(); }); }
        c.append(el("b", null, String(n)), el("span", null, label));
        counts.append(c);
      });
      root.append(counts);

      // ---- Bộ lọc
      const bar = el("div", "aifilters");
      FILTERS.forEach(([f, label]) => {
        const b = el("button", `aifilter${f === state.filter ? " active" : ""}`, label);
        b.type = "button";
        b.addEventListener("click", () => { state.filter = f; state.shown = PAGE; render(); });
        bar.append(b);
      });
      root.append(bar);

      // ---- Thao tác hàng loạt (chỉ chọn khi người dùng chủ động)
      const fixes = lines.filter((v) => v.status === "fix" && v.after && !state.decisions.has(v.i));
      if (fixes.length) {
        const bulk = el("div", "aibulk");
        const safe = fixes.filter((v) => !v.risky && !v.weak);
        const pick = el("button", "btn-secondary", `Chọn các đề xuất an toàn (${safe.length})`);
        pick.type = "button";
        pick.title = "Đề xuất liên quan số liệu/ký hiệu hoặc có bằng chứng yếu không được chọn sẵn; hãy xem và chấp nhận riêng từng dòng.";
        pick.addEventListener("click", () => { safe.forEach((v) => state.selected.add(v.i)); render(); });
        const none = el("button", "btn-secondary", "Bỏ chọn");
        none.type = "button";
        none.addEventListener("click", () => { state.selected.clear(); render(); });
        const apply = el("button", "btn-primary-sm", `Chấp nhận ${state.selected.size} đề xuất đã chọn`);
        apply.type = "button";
        apply.disabled = state.selected.size === 0;
        apply.addEventListener("click", acceptSelected);
        bulk.append(pick, none, apply);
        root.append(bulk);
      }

      // ---- Danh sách TẤT CẢ các dòng (lọc theo trạng thái)
      const rows = lines.filter(visible);
      const list = el("div", "ailist");
      if (!rows.length) list.append(el("p", "why", state.filter === "attention" ? "Không còn dòng nào cần chú ý. Chọn “Tất cả” để xem toàn bộ các dòng đã kiểm tra." : "Không có dòng nào ở mục này."));
      rows.slice(0, state.shown).forEach((v) => list.append(renderRow(v)));
      root.append(list);
      if (rows.length > state.shown) {
        const more = el("button", "btn-secondary", `Hiện thêm (${rows.length - state.shown} dòng nữa)`);
        more.type = "button";
        more.addEventListener("click", () => { state.shown += PAGE; render(); });
        root.append(more);
      }
      root.append(closeButton());
    }

    function compactIds(ids) {
      if (!ids.length) return "";
      const out = [];
      let a = ids[0], b = ids[0];
      for (let k = 1; k <= ids.length; k++) {
        if (ids[k] === b + 1) { b = ids[k]; continue; }
        out.push(a === b ? `${a}` : `${a}–${b}`);
        a = b = ids[k];
      }
      const s = out.join(", ");
      return s.length > 160 ? s.slice(0, 160) + "…" : s;
    }

    function renderRow(v) {
      const st = STATUS[v.status] || STATUS.unchecked;
      const decided = state.decisions.get(v.i);
      const row = el("div", `airow st-${v.status}${decided ? " decided" : ""}`);
      const top = el("div", "airow-top");
      if (v.status === "fix" && v.after && !decided) {
        const cb = el("input"); cb.type = "checkbox"; cb.checked = state.selected.has(v.i);
        cb.disabled = !!v.risky;
        cb.title = v.risky ? "Đề xuất liên quan số liệu/ký hiệu: chỉ chấp nhận riêng từng dòng sau khi đối chiếu ảnh" : "Chọn để chấp nhận cùng lúc";
        cb.setAttribute("aria-label", `Chọn đề xuất dòng ${v.i + 1}`);
        cb.addEventListener("change", () => { cb.checked ? state.selected.add(v.i) : state.selected.delete(v.i); render(); });
        top.append(cb);
      }
      top.append(el("span", `aibadge st-${v.status}`, `${st.icon} ${st.label}`));
      const pageTag = v.page && state.job && state.job.lines.some((x) => x.page && x.page !== v.page) ? ` · tr.${v.page}` : "";
      top.append(el("span", "ainum", `Dòng ${v.i + 1}${pageTag}`));
      if (v.conf != null) top.append(el("span", "aimeta", `OCR ${Math.round(v.conf)}%`));
      if (v.script) top.append(el("span", `aimeta sc-${v.script}`, SCRIPT[v.script] || v.script));
      if (v.type_label && v.status !== "ok") top.append(el("span", "aimeta", v.type_label));
      row.append(top);

      row.append(el("div", "aitext", v.before));
      if (v.status === "fix" && v.after) {
        const d = el("div", "edit");
        if (v.edits && v.edits.length) {
          v.edits.forEach((e) => { const one = el("div"); one.append(el("del", null, e.from || "∅"), document.createTextNode("  →  "), el("ins", null, e.to || "(xóa)")); d.append(one); });
        } else { d.append(el("del", null, v.before), document.createTextNode("  →  "), el("ins", null, v.after)); }
        row.append(d);
      }
      if (v.reason) row.append(el("div", "why", v.reason));
      if (v.risky) row.append(el("div", "flag risk", `⚠ Cần kiểm tra kỹ (${(v.risk_reasons || []).join("; ")}) — hãy đối chiếu ảnh gốc.`));
      if (v.weak && v.status === "fix") row.append(el("div", "flag weak", "Bằng chứng yếu: dòng có độ tin cậy cao và không có từ nghi sai. Nếu ảnh gốc đã đúng thì hãy giữ nguyên."));
      if (v.rejected_text) row.append(el("div", "why", `Hệ thống đã loại một bản AI viết lại quá nhiều: “${v.rejected_text}”.`));

      const acts = el("div", "airow-acts");
      if (decided) {
        acts.append(el("span", `state${decided === "rejected" ? " kept" : ""}`, decided === "accepted" ? "✔ Đã chấp nhận (khôi phục được bằng Khôi phục kết quả OCR)" : "Đã từ chối — giữ nguyên"));
      } else if (v.status === "fix" && v.after) {
        const ok = el("button", "btn-secondary", "Chấp nhận"), no = el("button", "btn-secondary", "Từ chối");
        ok.type = no.type = "button";
        ok.addEventListener("click", () => acceptOne(v));
        no.addEventListener("click", () => { decide([v.i], "rejected"); render(); });
        acts.append(ok, no);
      }
      if (opts.focusLine) {
        const see = el("button", "btn-link", "Xem trên ảnh");
        see.type = "button";
        see.addEventListener("click", () => opts.focusLine(v));
        acts.append(see);
      }
      const more = el("button", "btn-link", state.expanded.has(v.i) ? "Ẩn chi tiết" : "Chi tiết");
      more.type = "button";
      more.addEventListener("click", () => { state.expanded.has(v.i) ? state.expanded.delete(v.i) : state.expanded.add(v.i); render(); });
      acts.append(more);
      row.append(acts);

      if (state.expanded.has(v.i)) {
        const det = el("div", "aidetail");
        det.append(el("div", null, `Trạng thái: ${st.full}`));
        if (v.certainty) det.append(el("div", null, `Mức chắc chắn của AI: ${CERT[v.certainty] || v.certainty}`));
        det.append(el("div", null, v.grounded ? "AI đã xem ảnh cắt của dòng này." : "AI chỉ dựa vào văn bản (không xem ảnh dòng này)."));
        if (v.local_flags && v.local_flags.length) det.append(el("div", null, `Dấu hiệu cục bộ: ${v.local_flags.join("; ")}`));
        const crop = opts.lineCrop ? opts.lineCrop(v) : null;
        if (crop) { const img = el("img", "aicrop"); img.src = crop; img.alt = `Vùng ảnh của dòng ${v.i + 1}`; det.append(img); }
        row.append(det);
      }
      return row;
    }

    // ---------------------------------------------------------------- Chấp nhận / từ chối
    function decide(ids, what) {
      ids.forEach((i) => { state.decisions.set(i, what); state.selected.delete(i); });
      if (opts.onDecisions) opts.onDecisions({ [what]: ids });
    }

    function acceptOne(v) {
      if (v.risky && !confirm("Thay đổi này liên quan số liệu/mã/tên riêng/ký hiệu. Bạn đã đối chiếu với ảnh gốc và chắc chắn muốn áp dụng?")) return;
      if (!opts.applyChange(v.before, v.after, state.occ.get(v.i) || 0)) return toast("Dòng này đã được bạn chỉnh sửa nên không áp dụng.");
      decide([v.i], "accepted");
      render();
      toast("Đã áp dụng 1 đề xuất (có thể khôi phục kết quả OCR)");
    }

    function acceptSelected() {
      const byId = new Map(state.job.lines.map((v) => [v.i, v]));
      const ok = [], skipped = [];
      [...state.selected].sort((a, b) => a - b).forEach((i) => {
        const v = byId.get(i);
        if (!v || v.risky || !v.after) return skipped.push(i);
        (opts.applyChange(v.before, v.after, state.occ.get(i) || 0) ? ok : skipped).push(i);
      });
      if (ok.length) decide(ok, "accepted");
      skipped.forEach((i) => state.selected.delete(i));
      render();
      toast(`Đã áp dụng ${ok.length} đề xuất` + (skipped.length ? `; ${skipped.length} dòng đã bị chỉnh sửa nên không áp dụng` : ""));
    }

    return { run, load, retry, reset, _state: state };
  }

  global.AIReview = { mount, applyToText, STATUS };
})(window);
