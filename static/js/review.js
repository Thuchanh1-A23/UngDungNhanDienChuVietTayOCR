(function () {
  'use strict';
  const { $, esc, api, toast, download, statusBadge, fmtTime } = App;
  const docId = Number(document.body.dataset.doc);
  const state = { doc: null, page: 1, selLine: null, types: [], dirty: false, lineMap: [] };

  const LABEL = { login: 'Đăng nhập', upload: 'Tải lên', ocr: 'Nhận dạng', ocr_error: 'Lỗi nhận dạng', edit: 'Sửa', re_extract: 'Trích xuất lại', restore: 'Khôi phục bản OCR', ai_review: 'Kiểm tra bằng AI', ai_accept: 'Chấp nhận đề xuất AI', ai_reject: 'Từ chối đề xuất AI', submit: 'Gửi duyệt', approve: 'Duyệt', reject: 'Từ chối', reopen: 'Mở lại', export: 'Xuất file', delete: 'Xóa' };

  /* ---------- Tải & hiển thị ---------- */
  async function load(keepPage) {
    const [d, t] = await Promise.all([api('/api/docs/' + docId), state.types.length ? null : api('/api/doc-types')]);
    if (t) state.types = t.types.filter(x => x.key !== 'auto');
    state.doc = d.doc;
    if (!keepPage) state.page = 1;
    state.dirty = false;
    render();
  }

  function render() {
    const d = state.doc;
    $('#title').textContent = d.filename;
    $('#statusBadge').innerHTML = statusBadge(d.status);
    $('#meta').textContent = 'Mã #' + d.id + ' · ' + d.pages + ' trang · tải lên bởi ' + d.owner + ' · ' + fmtTime(d.created_at) +
      (d.confidence != null ? ' · độ tin cậy OCR ' + d.confidence.toFixed(1) + '%' : '') + (d.reviewer ? ' · người duyệt: ' + d.reviewer : '');
    let b = '';
    if (d.status === 'rejected' && d.review_note) b = '<div class="note bad"><b>Bị từ chối:</b> ' + esc(d.review_note) + '</div>';
    else if (d.status === 'approved') b = '<div class="note ok">Đã duyệt' + (d.review_note ? ': ' + esc(d.review_note) : '') + '. Nội dung bên dưới là <b>bản đã xác nhận</b>.</div>';
    else if (d.status === 'pending_review') b = '<div class="note info">Đang chờ người duyệt xác nhận.</div>';
    else if (d.status === 'error') b = '<div class="note bad"><b>Lỗi nhận dạng:</b> ' + esc(d.error || '') + '</div>';
    else if (d.status === 'uploaded' || d.status === 'processing') b = '<div class="note info">Tài liệu đang chờ/đang được nhận dạng… trang sẽ tự cập nhật.</div>';
    $('#banner').innerHTML = b;

    const ed = d.can_edit;
    $('#text').value = d.text; $('#text').readOnly = !ed;
    $('#save').hidden = !ed; $('#restore').hidden = !ed; $('#reextract').hidden = !ed;
    $('#aiBtn').hidden = !ed || !(d.pages_info || []).some(p => (p.lines || []).length);
    $('#typeSel').disabled = !ed;
    $('#typeSel').innerHTML = state.types.map(t => '<option value="' + esc(t.key) + '"' + (t.key === d.doc_type ? ' selected' : '') + '>' + esc(t.name) + '</option>').join('');
    $('#submit').hidden = !d.can_submit;
    $('#approve').hidden = !d.can_review; $('#reject').hidden = !d.can_review;
    $('#reviewNote').hidden = !d.can_review;
    $('#reopen').hidden = !d.can_reopen;
    $('#rerun').hidden = !(d.can_edit && d.status !== 'pending_review');
    $('#del').hidden = !d.can_delete;
    renderFields();
    renderPage();
    if (window.__ai && state.ocrAt !== undefined && state.ocrAt !== d.ocr_at) window.__ai.reset();   // nhận dạng lại -> kết quả AI cũ không còn đúng
    state.ocrAt = d.ocr_at;
    if (d.status === 'uploaded' || d.status === 'processing') setTimeout(() => { if (!state.dirty) load(true).catch(() => {}); }, 2500);
  }

  function renderFields() {
    const d = state.doc, ed = d.can_edit;
    $('#fieldList').innerHTML = d.fields.length ? d.fields.map(f => {
      const changed = (f.value || '') !== (f.auto_value || '');
      return '<div class="fieldrow"><label for="f_' + esc(f.key) + '">' + esc(f.label) + '</label>' +
        '<input class="inp' + (changed ? ' changed' : '') + (!f.value ? ' empty' : '') + '" id="f_' + esc(f.key) + '" data-key="' + esc(f.key) + '" data-auto="' + esc(f.auto_value || '') + '" value="' + esc(f.value || '') + '"' + (ed ? '' : ' readonly') + '>' +
        '<button type="button" class="btn-ghost jump" data-key="' + esc(f.key) + '"' + (f.line == null ? ' disabled' : '') + ' title="Tìm dòng chứa trường này">↗</button></div>';
    }).join('') : '<div class="empty">Chưa có trường nào (tài liệu chưa nhận dạng).</div>';
    $('#fieldList').querySelectorAll('.inp').forEach(i => i.addEventListener('input', () => {
      state.dirty = true; i.classList.toggle('changed', i.value !== i.dataset.auto); i.classList.toggle('empty', !i.value);
    }));
    $('#fieldList').querySelectorAll('.jump').forEach(b => b.addEventListener('click', () => {
      const f = state.doc.fields.find(x => x.key === b.dataset.key);
      if (f && f.page) { state.page = f.page; }
      if (f && f.line != null) selectLineByFlat(f.line);
    }));
  }

  /* ---------- Ảnh + khung chữ ---------- */
  function pageInfo() { return (state.doc.pages_info || []).find(p => p.page === state.page) || null; }
  const imgKind = () => (document.querySelector('input[name=imgkind]:checked') || {}).value || 'processed';

  function renderPage() {
    const d = state.doc;
    $('#pager').hidden = d.pages <= 1;
    $('#pageInfo').textContent = 'Trang ' + state.page + ' / ' + d.pages;
    $('#prev').disabled = state.page <= 1; $('#next').disabled = state.page >= d.pages;
    const img = $('#pageImg');
    const url = '/api/docs/' + docId + '/image?page=' + state.page + '&kind=' + imgKind() + '&t=' + (d.updated_at || 0);
    if (img.dataset.src !== url) { img.dataset.src = url; img.src = url; }
    const pi = pageInfo();
    $('#pageNotes').innerHTML = pi && pi.notes && pi.notes.length ? pi.notes.map(n => '• ' + esc(n)).join('<br>') : '';
    drawBoxes();
  }

  function drawBoxes() {
    const svg = $('#boxLayer'), pi = pageInfo();
    svg.innerHTML = '';
    if (!pi || !pi.image_size || !$('#showBoxes').checked || imgKind() !== 'processed') return;
    const [W, H] = pi.image_size;
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    const NS = 'http://www.w3.org/2000/svg';
    pi.lines.forEach((ln, i) => {
      if (!ln.box) return;
      const [x1, y1, x2, y2] = ln.box;
      const r = document.createElementNS(NS, 'rect');
      r.setAttribute('x', x1); r.setAttribute('y', y1); r.setAttribute('width', Math.max(1, x2 - x1)); r.setAttribute('height', Math.max(1, y2 - y1));
      const cls = ln.level === 'red' ? 'r' : ln.level === 'yellow' ? 'y' : '';
      r.setAttribute('class', 'bx ' + cls + (state.selLine && state.selLine.page === state.page && state.selLine.i === i ? ' sel' : ''));
      svg.appendChild(r);
    });
    /* lớp bắt chuột riêng (pointer-events chỉ trên hit-rect) */
    pi.lines.forEach((ln, i) => {
      if (!ln.box) return;
      const [x1, y1, x2, y2] = ln.box;
      const h = document.createElementNS(NS, 'rect');
      h.setAttribute('x', x1); h.setAttribute('y', y1); h.setAttribute('width', Math.max(1, x2 - x1)); h.setAttribute('height', Math.max(1, y2 - y1));
      h.setAttribute('fill', 'transparent'); h.style.pointerEvents = 'all'; h.style.cursor = 'pointer';
      const t = document.createElementNS(NS, 'title'); t.textContent = (ln.conf != null ? ln.conf + '% – ' : '') + ln.text; h.appendChild(t);
      h.addEventListener('click', () => selectLine(state.page, i));
      svg.appendChild(h);
    });
  }

  /* Tìm vị trí dòng trong ô văn bản: so khớp nội dung dòng OCR với dòng trong ô (đã có thể được sửa) */
  function findInTextarea(lineText) {
    const ta = $('#text'), val = ta.value, key = lineText.trim();
    if (!key) return -1;
    let at = val.indexOf(key);
    if (at < 0) at = val.indexOf(key.slice(0, Math.min(key.length, 12)));
    return at;
  }

  function selectLine(page, i) {
    const pi = (state.doc.pages_info || []).find(p => p.page === page);
    if (!pi || !pi.lines[i]) return;
    state.selLine = { page, i };
    const ln = pi.lines[i];
    $('#lineHint').hidden = false;
    $('#lineHint').innerHTML = 'Dòng đang chọn' + (ln.conf != null ? ' · tin cậy <b>' + ln.conf + '%</b>' : '') + ': “' + esc(ln.text) + '”';
    switchTab('text');
    const ta = $('#text'), at = findInTextarea(ln.text);
    if (at >= 0) {
      ta.focus(); ta.setSelectionRange(at, at + ln.text.trim().length);
      const lineNo = ta.value.slice(0, at).split('\n').length - 1;
      ta.scrollTop = Math.max(0, lineNo * 23 - ta.clientHeight / 2);
    }
    drawBoxes();
  }

  function selectLineByFlat(flat) {          // chỉ số dòng "phẳng" qua mọi trang (khớp với extract.lines_from_pages)
    let n = 0;
    for (const pg of state.doc.pages_info || []) {
      const lines = pg.lines.filter(l => (l.text || '').trim());
      if (flat < n + lines.length) {
        const target = lines[flat - n], idx = pg.lines.indexOf(target);
        state.page = pg.page; renderPage(); selectLine(pg.page, idx); return;
      }
      n += lines.length;
    }
  }

  /* ---------- Tab ---------- */
  function switchTab(name) {
    ['Text', 'Fields', 'Log'].forEach(n => {
      const on = n.toLowerCase() === name;
      $('#tab' + n).classList.toggle('on', on); $('#pane' + n).hidden = !on;
    });
    if (name === 'log') loadLog();
  }
  $('#tabText').addEventListener('click', () => switchTab('text'));
  $('#tabFields').addEventListener('click', () => switchTab('fields'));
  $('#tabLog').addEventListener('click', () => switchTab('log'));
  async function loadLog() {
    const d = await api('/api/history?doc_id=' + docId + '&limit=100');
    $('#logList').innerHTML = d.history.length ? d.history.map(h => '<li><b>' + esc(LABEL[h.action] || h.action) + '</b> · ' + esc(h.username || 'hệ thống') + ' · <span class="muted">' + esc(fmtTime(h.ts)) + '</span>' + (h.detail ? '<div class="muted">' + esc(h.detail) + '</div>' : '') + '</li>').join('') : '<li class="muted">Chưa có hoạt động.</li>';
  }

  /* ---------- Hành động ---------- */
  function collectFields() { return Array.from(document.querySelectorAll('#fieldList .inp')).map(i => ({ key: i.dataset.key, value: i.value })); }
  async function saveDraft(quiet) {
    await api('/api/docs/' + docId, { method: 'PUT', json: { text: $('#text').value, fields: collectFields() } });
    state.dirty = false;
    if (!quiet) toast('Đã lưu bản nháp.');
  }
  const guard = fn => async () => { try { await fn(); } catch (e) { toast(e.message, 4500); } };

  $('#save').addEventListener('click', guard(async () => { await saveDraft(); await load(true); }));
  $('#text').addEventListener('input', () => { state.dirty = true; });
  $('#restore').addEventListener('click', guard(async () => {
    if (!confirm('Bỏ mọi chỉnh sửa và quay về kết quả OCR ban đầu? (Văn bản OCR nguyên bản của máy vẫn được lưu riêng.)')) return;
    await api('/api/docs/' + docId + '/restore', { method: 'POST' }); await load(true); toast('Đã khôi phục kết quả OCR ban đầu.');
  }));
  $('#copy').addEventListener('click', guard(async () => { await navigator.clipboard.writeText($('#text').value); toast('Đã sao chép văn bản.'); }));
  $('#reextract').addEventListener('click', guard(async () => {
    if (!confirm('Trích xuất lại các trường từ văn bản hiện tại? Giá trị trường bạn đã sửa tay sẽ bị thay.')) return;
    const d = await api('/api/docs/' + docId + '/re-extract', { json: { text: $('#text').value, doc_type: $('#typeSel').value } });
    state.doc = d.doc; render(); switchTab('fields'); toast('Đã trích xuất lại.');
  }));
  $('#typeSel').addEventListener('change', guard(async () => {
    await api('/api/docs/' + docId, { method: 'PUT', json: { doc_type: $('#typeSel').value, text: $('#text').value } });
    await load(true); switchTab('fields'); toast('Đã đổi loại tài liệu và trích xuất lại.');
  }));
  $('#submit').addEventListener('click', guard(async () => {
    if (state.doc.can_edit) await saveDraft(true);
    await api('/api/docs/' + docId + '/submit', { method: 'POST' }); await load(true); toast('Đã gửi duyệt.');
  }));
  $('#approve').addEventListener('click', guard(async () => {
    if (state.doc.can_edit) await saveDraft(true);
    await api('/api/docs/' + docId + '/approve', { json: { note: $('#note').value } }); await load(true); toast('Đã duyệt và lưu bản xác nhận.');
  }));
  $('#reject').addEventListener('click', guard(async () => {
    await api('/api/docs/' + docId + '/reject', { json: { note: $('#note').value } }); await load(true); toast('Đã từ chối.');
  }));
  $('#reopen').addEventListener('click', guard(async () => {
    if (!confirm('Mở lại tài liệu? Bản xác nhận hiện tại sẽ bị bỏ, tài liệu về trạng thái “Đã nhận dạng”.')) return;
    await api('/api/docs/' + docId + '/reopen', { method: 'POST' }); await load(true); toast('Đã mở lại.');
  }));
  $('#rerun').addEventListener('click', guard(async () => {
    if (!confirm('Nhận dạng lại sẽ ghi đè văn bản và trường đang sửa. Tiếp tục?')) return;
    await api('/api/docs/ocr', { json: { ids: [docId] } }); await load(true); toast('Đã xếp vào hàng đợi nhận dạng.');
  }));
  $('#del').addEventListener('click', guard(async () => {
    if (!confirm('Xóa tài liệu này? Không thể hoàn tác.')) return;
    await api('/api/docs/' + docId, { method: 'DELETE' }); location.href = '/documents';
  }));
  document.querySelectorAll('.exp').forEach(b => b.addEventListener('click', guard(async () => {
    if (state.doc.can_edit && state.dirty) await saveDraft(true);
    const r = await download('/api/export', { ids: [docId], format: b.dataset.fmt });
    if (r) toast('Đã xuất ' + r.name);
  })));

  $('#prev').addEventListener('click', () => { if (state.page > 1) { state.page--; renderPage(); } });
  $('#next').addEventListener('click', () => { if (state.page < state.doc.pages) { state.page++; renderPage(); } });
  $('#showBoxes').addEventListener('change', drawBoxes);
  document.querySelectorAll('input[name=imgkind]').forEach(r => r.addEventListener('change', renderPage));
  window.addEventListener('beforeunload', e => { if (state.dirty) { e.preventDefault(); e.returnValue = ''; } });

  /* ---------- Kiểm tra bằng AI toàn bộ dòng (aireview.js dùng chung với Nhận diện nhanh) ---------- */
  const cfg = { ai: false, provider: 'AI', images: false };
  fetch('/api/config', { credentials: 'same-origin' }).then(r => r.json()).then(j => { cfg.ai = !!j.ai_available; cfg.provider = j.ai_provider || 'AI'; cfg.images = !!j.ai_sends_images; }).catch(() => {});

  // Cùng cách đánh số "phẳng" như máy chủ (api_docs._doc_ai_lines): các dòng có chữ, theo thứ tự trang
  function aiLines() {
    const out = []; let n = 0;
    for (const pg of (state.doc && state.doc.pages_info) || []) {
      for (const ln of pg.lines || []) {
        if (!(ln.text || '').trim()) continue;
        out.push({ i: n++, text: ln.text, conf: ln.conf, script: ln.script || null, box: ln.box || null, page: pg.page });
      }
    }
    return out;
  }
  const cropCache = new Map();
  window.__ai = AIReview.mount($('#aiPanel'), {
    toast,
    available: () => cfg.ai,
    getLines: aiLines,
    confirm: n => confirm('Văn bản của toàn bộ ' + n + ' dòng' + (cfg.images ? ' và ảnh cắt từng dòng' : ' (không gồm ảnh)') + ' sẽ được gửi tới dịch vụ ' + cfg.provider + ' để kiểm tra từ dòng đầu đến dòng cuối. Văn bản của bạn sẽ không bị tự động thay đổi. Tiếp tục?'),
    setBusy: b => { $('#aiBtn').disabled = b; $('#aiBtn').textContent = b ? '🤖 AI đang kiểm tra...' : '🤖 Kiểm tra bằng AI'; },
    start: (lines, postJson) => postJson('/api/docs/' + docId + '/ai-review'),
    retry: postJson => postJson('/api/docs/' + docId + '/ai-review/retry'),
    loadSaved: async () => { const r = await fetch('/api/docs/' + docId + '/ai-review', { credentials: 'same-origin' }); const j = await r.json(); return j && j.success ? j : null; },
    onDecisions: dec => { fetch('/api/docs/' + docId + '/ai-decisions', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(dec) }).catch(() => {}); },
    applyChange: (before, after, occ) => {
      const nv = AIReview.applyToText($('#text').value, before, after, occ);
      if (nv == null) return false;
      $('#text').value = nv; state.dirty = true;
      return true;
    },
    localFlags: () => aiLines().filter(l => l.conf != null && l.conf < 90),
    focusLine: v => selectLineByFlat(v.i),
    lineCrop: v => {
      if (!v.box || !v.page) return null;
      const pi = (state.doc.pages_info || []).find(p => p.page === v.page);
      if (!pi || !pi.image_size) return null;
      let img = cropCache.get(v.page);
      if (!img) { img = new Image(); img.src = '/api/docs/' + docId + '/image?page=' + v.page + '&kind=processed&t=' + (state.doc.updated_at || 0); cropCache.set(v.page, img); }
      if (!img.complete || !img.naturalWidth) return null;
      const k = img.naturalWidth / pi.image_size[0], b = v.box.map(n => n * k), pad = 6;
      const sx = Math.max(0, b[0] - pad), sy = Math.max(0, b[1] - pad), sw = Math.min(img.naturalWidth - sx, b[2] - b[0] + 2 * pad), sh = Math.min(img.naturalHeight - sy, b[3] - b[1] + 2 * pad);
      if (sw < 4 || sh < 4) return null;
      const c = document.createElement('canvas'), sc = Math.min(3, 420 / sw);
      c.width = Math.round(sw * sc); c.height = Math.round(sh * sc);
      c.getContext('2d').drawImage(img, sx, sy, sw, sh, 0, 0, c.width, c.height);
      return c.toDataURL('image/png');
    },
  });
  $('#aiBtn').addEventListener('click', () => {
    if (state.dirty && state.doc.can_edit) toast('Kiểm tra AI dùng các dòng OCR gốc; bản nháp chưa lưu của bạn không bị ảnh hưởng.');
    window.__ai.run();
  });

  load().then(() => window.__ai.load()).catch(e => { $('#banner').innerHTML = '<div class="note bad">' + esc(e.message) + '</div>'; });
})();
