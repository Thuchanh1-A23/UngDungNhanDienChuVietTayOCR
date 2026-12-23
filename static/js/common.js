/* Tiện ích dùng chung cho các trang hệ thống: gọi API, thông báo, đổi mật khẩu, đăng xuất. */
(function () {
  'use strict';
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  let toastTimer = null;
  function toast(msg, ms) {
    let t = $('#toast');
    if (!t) { t = document.createElement('div'); t.id = 'toast'; t.className = 'toast'; t.setAttribute('role', 'status'); document.body.appendChild(t); }
    t.textContent = msg; t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, ms || 2800);
  }

  /* Gọi API trả JSON. Ném Error(message) khi success=false; chuyển về /login khi hết phiên. */
  async function api(url, opts) {
    opts = opts || {};
    const init = { method: opts.method || 'GET', headers: {}, credentials: 'same-origin' };
    if (opts.json !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.json); if (!opts.method) init.method = 'POST'; }
    if (opts.form) { init.body = opts.form; if (!opts.method) init.method = 'POST'; }
    let res;
    try { res = await fetch(url, init); } catch (e) { throw new Error('Không kết nối được máy chủ.'); }
    if (res.status === 401) { location.href = '/login?next=' + encodeURIComponent(location.pathname); throw new Error('Cần đăng nhập.'); }
    let data = null;
    try { data = await res.json(); } catch (e) { /* không phải JSON */ }
    if (!res.ok || (data && data.success === false)) {
      const err = new Error((data && data.message) || 'Có lỗi xảy ra (' + res.status + ').');
      err.data = data; err.status = res.status; throw err;
    }
    return data;
  }

  /* Tải file từ một API trả về file (xuất Word/Excel/JSON). */
  async function download(url, payload) {
    const res = await fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    if (res.status === 401) { location.href = '/login'; return null; }
    if (!res.ok) {
      let msg = 'Không xuất được file.';
      try { msg = (await res.json()).message || msg; } catch (e) { /* bỏ qua */ }
      throw new Error(msg);
    }
    const cd = res.headers.get('Content-Disposition') || '';
    const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
    const name = m ? decodeURIComponent(m[1]) : 'ket_qua';
    const blob = await res.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    return { count: res.headers.get('X-Exported-Count'), skipped: res.headers.get('X-Skipped-Count'), name };
  }

  const STATUS = { uploaded: 'Chờ nhận dạng', processing: 'Đang nhận dạng', ocr_done: 'Đã nhận dạng', pending_review: 'Chờ duyệt', approved: 'Đã duyệt', rejected: 'Bị từ chối', error: 'Lỗi' };
  function statusBadge(s) { return '<span class="st st-' + esc(s) + '">' + esc(STATUS[s] || s) + '</span>'; }
  function confCell(c) {
    if (c == null) return '<span class="muted">–</span>';
    const k = c >= 85 ? 'g' : c >= 65 ? 'y' : 'r';
    return '<span class="conf-' + k + '">' + Number(c).toFixed(1) + '%</span>';
  }
  function fmtTime(ts) {
    if (!ts) return '';
    const d = new Date(ts * 1000), p = n => String(n).padStart(2, '0');
    return p(d.getDate()) + '/' + p(d.getMonth() + 1) + '/' + d.getFullYear() + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  /* Thanh điều hướng: đăng xuất, đổi mật khẩu, cảnh báo mật khẩu mặc định */
  function initNav() {
    const out = $('#logoutBtn');
    if (!out) return;
    out.addEventListener('click', async () => { try { await api('/api/logout', { method: 'POST' }); } catch (e) { /* bỏ qua */ } location.href = '/login'; });
    const modal = $('#pwModal'), msg = $('#pwMsg');
    const open = () => { $('#pwOld').value = ''; $('#pwNew').value = ''; msg.hidden = true; modal.hidden = false; $('#pwOld').focus(); };
    $('#pwBtn').addEventListener('click', open);
    $('#pwCancel').addEventListener('click', () => { modal.hidden = true; });
    $('#pwSave').addEventListener('click', async () => {
      try {
        await api('/api/me/password', { json: { old_password: $('#pwOld').value, new_password: $('#pwNew').value } });
        modal.hidden = true; $('#pwBanner').hidden = true; toast('Đã đổi mật khẩu.');
      } catch (e) { msg.textContent = e.message; msg.className = 'alert error'; msg.hidden = false; }
    });
    api('/api/me').then(d => { if (d.default_password) $('#pwBanner').hidden = false; }).catch(() => {});
  }

  window.App = { $, $$, esc, toast, api, download, statusBadge, confCell, fmtTime, STATUS };
  document.addEventListener('DOMContentLoaded', initNav);
})();
