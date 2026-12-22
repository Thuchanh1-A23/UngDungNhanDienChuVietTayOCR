(function () {
  'use strict';
  const { $, esc, api, toast, fmtTime } = App;
  const meId = Number(document.body.dataset.me);
  let roles = [], templates = [];

  /* ---------- Tài khoản ---------- */
  async function loadUsers() {
    const d = await api('/api/admin/users');
    roles = d.roles;
    const opts = sel => roles.map(r => '<option value="' + r.value + '"' + (r.value === sel ? ' selected' : '') + '>' + esc(r.label) + '</option>').join('');
    if (!$('#nuRole').options.length) $('#nuRole').innerHTML = opts('user');
    $('#userBody').innerHTML = d.users.map(u =>
      '<tr data-id="' + u.id + '"><td><b>' + esc(u.username) + '</b></td><td>' + esc(u.full_name) + '</td>' +
      '<td><select class="sel roleSel" aria-label="Vai trò của ' + esc(u.username) + '">' + opts(u.role) + '</select></td>' +
      '<td>' + (u.active ? '<span class="st st-approved">Hoạt động</span>' : '<span class="st st-error">Đã khóa</span>') + '</td>' +
      '<td class="small">' + esc(fmtTime(u.created_at)) + '</td>' +
      '<td class="row"><button type="button" class="btn-line pw">Đặt lại mật khẩu</button>' +
      '<button type="button" class="btn-line tg"' + (u.id === meId ? ' disabled' : '') + '>' + (u.active ? 'Khóa' : 'Mở khóa') + '</button></td></tr>').join('');
    $('#userBody').querySelectorAll('tr').forEach(tr => {
      const id = tr.dataset.id, active = tr.querySelector('.tg').textContent === 'Khóa';
      const patch = async body => { try { await api('/api/admin/users/' + id, { method: 'PATCH', json: body }); toast('Đã cập nhật.'); } catch (e) { toast(e.message, 4500); } loadUsers(); };
      tr.querySelector('.roleSel').addEventListener('change', e => patch({ role: e.target.value }));
      tr.querySelector('.tg').addEventListener('click', () => patch({ active: !active }));
      tr.querySelector('.pw').addEventListener('click', () => { const p = prompt('Mật khẩu mới (từ 6 ký tự):'); if (p) patch({ password: p }); });
    });
  }
  $('#nuAdd').addEventListener('click', async () => {
    try {
      await api('/api/admin/users', { json: { username: $('#nuUser').value, full_name: $('#nuName').value, password: $('#nuPass').value, role: $('#nuRole').value } });
      ['#nuUser', '#nuName', '#nuPass'].forEach(s => { $(s).value = ''; }); toast('Đã thêm tài khoản.'); loadUsers();
    } catch (e) { toast(e.message, 4500); }
  });

  /* ---------- Mẫu trích xuất ---------- */
  const NEW_TPL = { name: 'Mẫu mới', detect: ['tu khoa nhan biet'], fields: [{ key: 'truong_1', label: 'Trường 1', type: 'text', rules: [{ kind: 'label', labels: ['nhan truong'], occurrence: 1 }] }] };
  function showMsg(text, kind) { const m = $('#tplMsg'); m.textContent = text; m.className = 'alert ' + kind; m.hidden = !text; }

  async function loadTemplates(selectKey) {
    const d = await api('/api/templates');
    templates = d.templates;
    $('#tplSel').innerHTML = templates.map(t => '<option value="' + esc(t.key) + '">' + esc(t.name) + ' (' + esc(t.key) + ')</option>').join('');
    if (selectKey) $('#tplSel').value = selectKey;
    pick();
  }
  function pick() {
    const t = templates.find(x => x.key === $('#tplSel').value);
    if (!t) return;
    $('#tplKey').value = t.key; $('#tplKey').readOnly = true;
    $('#tplJson').value = JSON.stringify(t.definition, null, 2);
    $('#tplBuiltin').textContent = t.builtin ? 'Mẫu có sẵn: sửa được, không xóa được.' : '';
    $('#tplDel').disabled = !!t.builtin; $('#tplResult').hidden = true; showMsg('', '');
  }
  const parseDef = () => { try { return JSON.parse($('#tplJson').value); } catch (e) { throw new Error('JSON không hợp lệ: ' + e.message); } };
  $('#tplSel').addEventListener('change', pick);
  $('#tplNew').addEventListener('click', () => {
    $('#tplKey').value = ''; $('#tplKey').readOnly = false; $('#tplKey').focus();
    $('#tplJson').value = JSON.stringify(NEW_TPL, null, 2); $('#tplBuiltin').textContent = ''; $('#tplDel').disabled = true; showMsg('', '');
  });
  $('#tplSave').addEventListener('click', async () => {
    try {
      const key = $('#tplKey').value.trim();
      await api('/api/templates/' + encodeURIComponent(key), { method: 'PUT', json: { definition: parseDef() } });
      showMsg('Đã lưu mẫu.', 'success'); await loadTemplates(key);
    } catch (e) { showMsg(e.message, 'error'); }
  });
  $('#tplDel').addEventListener('click', async () => {
    if (!confirm('Xóa mẫu này?')) return;
    try { await api('/api/templates/' + encodeURIComponent($('#tplKey').value), { method: 'DELETE' }); toast('Đã xóa mẫu.'); await loadTemplates(); } catch (e) { showMsg(e.message, 'error'); }
  });
  $('#tplRun').addEventListener('click', async () => {
    try {
      const d = await api('/api/templates/test', { json: { definition: parseDef(), text: $('#tplTest').value } });
      $('#tplResult tbody').innerHTML = d.fields.map(f => '<tr><td>' + esc(f.label) + '</td><td>' + (f.value ? esc(f.value) : '<span class="muted">(không tìm thấy)</span>') + '</td></tr>').join('');
      $('#tplResult').hidden = false; showMsg('', '');
    } catch (e) { showMsg(e.message, 'error'); }
  });

  loadUsers().catch(e => toast(e.message));
  loadTemplates().catch(e => toast(e.message));
})();
