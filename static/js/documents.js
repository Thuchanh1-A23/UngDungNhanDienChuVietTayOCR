(function () {
  'use strict';
  const { $, esc, api, toast, download, statusBadge, confCell, fmtTime, STATUS } = App;
  const state = { status: '', batch: '', type: '', q: '', sel: new Set(), docs: [], types: {} };
  let pending = [];            // file đã chọn, chờ tải lên
  let pollTimer = null, searchTimer = null;

  /* ---------- Danh sách loại tài liệu ---------- */
  async function loadTypes() {
    const d = await api('/api/doc-types');
    d.types.forEach(t => { state.types[t.key] = t.name; });
    const up = $('#docType');
    if (up) { up.innerHTML = d.types.map(t => '<option value="' + esc(t.key) + '">' + esc(t.name) + '</option>').join(''); up.value = 'generic'; }   // mặc định: văn bản chung (OCR tổng quát), mẫu biểu chỉ là tùy chọn
    $('#typeFilter').innerHTML = '<option value="">Mọi loại</option>' + d.types.filter(t => t.key !== 'auto').map(t => '<option value="' + esc(t.key) + '">' + esc(t.name) + '</option>').join('');
  }

  /* ---------- Lô ---------- */
  async function loadBatches() {
    const d = await api('/api/batches');
    const ul = $('#batchList');
    const item = (id, label, extra, on) => '<li><button type="button" data-b="' + esc(id) + '" class="' + (on ? 'on' : '') + '">' + esc(label) + (extra ? '<span class="cnt">' + extra + '</span>' : '') + '</button></li>';
    ul.innerHTML = item('', 'Tất cả tài liệu', '', state.batch === '') + item('none', 'Không thuộc lô', '', state.batch === 'none') +
      d.batches.map(b => item(b.id, b.name, (b.approved || 0) + '/' + b.total, state.batch === String(b.id))).join('');
    ul.querySelectorAll('button').forEach(b => b.addEventListener('click', () => { state.batch = b.dataset.b; state.sel.clear(); loadBatches(); loadDocs(); }));
  }

  /* ---------- Danh sách tài liệu ---------- */
  function renderPills(counts) {
    const order = ['uploaded', 'processing', 'ocr_done', 'pending_review', 'approved', 'rejected', 'error'];
    const total = Object.values(counts).reduce((a, b) => a + b, 0);
    const mk = (k, label, n) => '<button type="button" class="pill ' + (state.status === k ? 'on' : '') + '" data-s="' + k + '">' + esc(label) + ' (' + n + ')</button>';
    $('#statusPills').innerHTML = mk('', 'Tất cả', total) + order.filter(k => counts[k]).map(k => mk(k, STATUS[k], counts[k])).join('');
    $('#statusPills').querySelectorAll('.pill').forEach(p => p.addEventListener('click', () => { state.status = p.dataset.s; loadDocs(); }));
  }

  function rowHtml(d) {
    const busy = d.status === 'processing' || d.status === 'uploaded';
    return '<tr data-id="' + d.id + '">' +
      '<td><input type="checkbox" class="rowchk" data-id="' + d.id + '"' + (state.sel.has(d.id) ? ' checked' : '') + ' aria-label="Chọn tài liệu ' + d.id + '"></td>' +
      '<td>#' + d.id + '</td>' +
      '<td><a class="fname" href="/review/' + d.id + '">' + esc(d.filename) + '</a>' + (d.error ? '<div class="small conf-r">' + esc(d.error) + '</div>' : '') + (d.status === 'rejected' && d.review_note ? '<div class="small conf-r">Lý do từ chối: ' + esc(d.review_note) + '</div>' : '') + '</td>' +
      '<td>' + esc(d.batch || '') + '</td>' +
      '<td>' + esc(state.types[d.doc_type] || d.doc_type) + '</td>' +
      '<td>' + statusBadge(d.status) + '</td>' +
      '<td class="num">' + d.pages + '</td>' +
      '<td class="num">' + (busy ? '<span class="muted">…</span>' : confCell(d.confidence)) + '</td>' +
      '<td>' + esc(d.owner) + '</td>' +
      '<td class="small">' + esc(fmtTime(d.updated_at)) + '</td>' +
      '<td><a class="btn-line" href="/review/' + d.id + '">Mở</a></td></tr>';
  }

  async function loadDocs(silent) {
    const p = new URLSearchParams();
    if (state.status) p.set('status', state.status);
    if (state.batch) p.set('batch_id', state.batch);
    if (state.type) p.set('doc_type', state.type);
    if (state.q) p.set('q', state.q);
    try {
      const d = await api('/api/docs?' + p.toString());
      state.docs = d.docs;
      const ids = new Set(d.docs.map(x => x.id));
      state.sel.forEach(id => { if (!ids.has(id)) state.sel.delete(id); });
      $('#docBody').innerHTML = d.docs.map(rowHtml).join('');
      $('#listEmpty').hidden = d.docs.length > 0;
      $('#totalInfo').textContent = d.total > d.docs.length ? 'Hiển thị ' + d.docs.length + ' / ' + d.total + ' tài liệu' : d.total + ' tài liệu';
      $('#queueInfo').textContent = d.queue ? 'Hàng đợi nhận dạng: ' + d.queue + ' tài liệu' : '';
      renderPills(d.status_counts);
      $('#docBody').querySelectorAll('.rowchk').forEach(c => c.addEventListener('change', () => {
        const id = Number(c.dataset.id); c.checked ? state.sel.add(id) : state.sel.delete(id); updateSel();
      }));
      updateSel();
      schedulePoll(d.docs.some(x => x.status === 'uploaded' || x.status === 'processing'));
    } catch (e) { if (!silent) toast(e.message); }
  }

  function schedulePoll(active) {
    clearTimeout(pollTimer);
    if (active) pollTimer = setTimeout(() => { if (!document.hidden) { loadDocs(true); loadBatches(); } else schedulePoll(true); }, 2500);
  }

  function updateSel() {
    const n = state.sel.size;
    $('#selCount').textContent = n ? 'Đã chọn ' + n + ' tài liệu' : 'Chưa chọn tài liệu nào';
    ['#ocrSel', '#submitSel', '#delSel'].forEach(s => { $(s).disabled = !n; });
    document.querySelectorAll('.exp').forEach(b => { b.disabled = !n; });
    $('#checkAll').checked = n > 0 && n === state.docs.length;
  }

  /* ---------- Thao tác hàng loạt ---------- */
  const ids = () => Array.from(state.sel);
  async function bulk(fn, okMsg) {
    try { const d = await fn(); toast(okMsg(d)); } catch (e) { toast(e.message, 4500); }
    state.sel.clear(); loadDocs(); loadBatches();
  }
  $('#ocrSel').addEventListener('click', () => bulk(() => api('/api/docs/ocr', { json: { ids: ids() } }),
    d => 'Đã xếp ' + d.queued + ' tài liệu vào hàng đợi' + (d.skipped.length ? ' (bỏ qua ' + d.skipped.length + ')' : '')));
  $('#submitSel').addEventListener('click', () => bulk(() => api('/api/docs/submit', { json: { ids: ids() } }),
    d => 'Đã gửi duyệt ' + d.submitted + ' tài liệu' + (d.skipped ? ' (bỏ qua ' + d.skipped + ')' : '')));
  $('#delSel').addEventListener('click', () => {
    if (!confirm('Xóa ' + state.sel.size + ' tài liệu đã chọn? Không thể hoàn tác.')) return;
    bulk(() => api('/api/docs/delete', { json: { ids: ids() } }), d => 'Đã xóa ' + d.deleted + ' tài liệu');
  });
  document.querySelectorAll('.exp').forEach(b => b.addEventListener('click', async () => {
    b.disabled = true;
    try {
      const r = await download('/api/export', { ids: ids(), format: b.dataset.fmt, only_approved: $('#onlyApproved').checked });
      if (r) toast('Đã xuất ' + r.count + ' tài liệu' + (Number(r.skipped) ? ' (bỏ qua ' + r.skipped + ')' : ''));
    } catch (e) { toast(e.message, 4500); }
    updateSel();
  }));
  $('#checkAll').addEventListener('change', e => {
    state.sel.clear(); if (e.target.checked) state.docs.forEach(d => state.sel.add(d.id));
    $('#docBody').querySelectorAll('.rowchk').forEach(c => { c.checked = e.target.checked; }); updateSel();
  });
  $('#search').addEventListener('input', e => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { state.q = e.target.value.trim(); loadDocs(); }, 300); });
  $('#typeFilter').addEventListener('change', e => { state.type = e.target.value; loadDocs(); });

  /* ---------- Tải lên ---------- */
  const dz = $('#dropzone');
  if (dz) {
    const input = $('#fileInput');
    const ALLOWED = /\.(png|jpe?g|webp|pdf)$/i;
    function setFiles(list) {
      const add = Array.from(list).filter(f => ALLOWED.test(f.name));
      const rejected = list.length - add.length;
      pending = pending.concat(add).slice(0, 100);
      renderPending();
      if (rejected) toast(rejected + ' file bị bỏ qua (chỉ nhận ảnh PNG/JPG/WEBP và PDF).', 4000);
    }
    function renderPending() {
      $('#fileList').innerHTML = pending.map(f => '<li>' + esc(f.name) + ' <span class="muted">(' + (f.size / 1048576).toFixed(2) + ' MB)</span></li>').join('');
      $('#uploadOpts').hidden = pending.length === 0;
    }
    dz.addEventListener('click', () => input.click());
    dz.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); } });
    input.addEventListener('change', () => { setFiles(input.files); input.value = ''; });
    ['dragenter', 'dragover'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.add('dragover'); }));
    ['dragleave', 'drop'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove('dragover'); }));
    dz.addEventListener('drop', e => setFiles(e.dataTransfer.files));
    $('#clearFiles').addEventListener('click', () => { pending = []; renderPending(); });

    $('#uploadBtn').addEventListener('click', () => {
      if (!pending.length) return;
      const fd = new FormData();
      pending.forEach(f => fd.append('files', f, f.name));
      fd.append('batch_name', $('#batchName').value.trim());
      fd.append('doc_type', $('#docType').value);
      fd.append('auto_ocr', $('#autoOcr').checked ? '1' : '0');
      const bar = $('#upBar'), msg = $('#upMsg'), btn = $('#uploadBtn');
      btn.disabled = true; msg.hidden = true; bar.hidden = false; bar.firstElementChild.style.width = '0';
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/api/docs/upload');
      xhr.upload.onprogress = e => { if (e.lengthComputable) bar.firstElementChild.style.width = Math.round(100 * e.loaded / e.total) + '%'; };
      xhr.onload = () => {
        btn.disabled = false; bar.hidden = true;
        let d = {};
        try { d = JSON.parse(xhr.responseText); } catch (e) { /* bỏ qua */ }
        if (xhr.status === 401) { location.href = '/login'; return; }
        const rej = (d.rejected || []).map(r => esc(r.filename) + ': ' + esc(r.message)).join('<br>');
        if (xhr.status >= 200 && xhr.status < 300 && d.success) {
          msg.className = 'alert success';
          msg.innerHTML = 'Đã tải lên ' + d.ids.length + ' tài liệu' + (d.queued ? ', đang xếp hàng nhận dạng.' : '.') + (rej ? '<br>Bị từ chối:<br>' + rej : '');
          pending = []; renderPending(); $('#batchName').value = '';
          if (d.batch_id) state.batch = String(d.batch_id);
          state.status = '';
          loadBatches(); loadDocs();
        } else {
          msg.className = 'alert error';
          msg.innerHTML = esc(d.message || 'Tải lên thất bại.') + (rej ? '<br>' + rej : '');
        }
        msg.hidden = false;
      };
      xhr.onerror = () => { btn.disabled = false; bar.hidden = true; $('#upMsg').className = 'alert error'; $('#upMsg').textContent = 'Không kết nối được máy chủ.'; $('#upMsg').hidden = false; };
      xhr.send(fd);
    });
  }

  document.addEventListener('visibilitychange', () => { if (!document.hidden) loadDocs(true); });
  (async function init() {
    try { await loadTypes(); await loadBatches(); await loadDocs(); } catch (e) { toast(e.message); }
  })();
})();
