(function () {
  'use strict';
  const { $, esc, api, toast, fmtTime } = App;
  const PAGE = 100;
  let offset = 0, labels = {};

  async function load(reset) {
    if (reset) { offset = 0; $('#body').innerHTML = ''; }
    const p = new URLSearchParams({ limit: PAGE, offset });
    if ($('#action').value) p.set('action', $('#action').value);
    if ($('#user') && $('#user').value.trim()) p.set('user', $('#user').value.trim());
    if ($('#docId').value.trim()) p.set('doc_id', $('#docId').value.trim());
    try {
      const d = await api('/api/history?' + p.toString());
      labels = d.labels || {};
      if (reset) {
        const cur = $('#action').value;
        $('#action').innerHTML = '<option value="">Mọi thao tác</option>' + d.actions.map(a => '<option value="' + esc(a) + '"' + (a === cur ? ' selected' : '') + '>' + esc(labels[a] || a) + '</option>').join('');
      }
      $('#body').insertAdjacentHTML('beforeend', d.history.map(h =>
        '<tr><td class="small">' + esc(fmtTime(h.ts)) + '</td><td>' + esc(h.username || 'hệ thống') + '</td><td>' + esc(labels[h.action] || h.action) + '</td>' +
        '<td>' + (h.doc_id ? '<a class="fname" href="/review/' + h.doc_id + '">#' + h.doc_id + (h.filename ? ' ' + esc(h.filename) : '') + '</a>' : '') + '</td>' +
        '<td class="small">' + esc(h.detail || '') + '</td></tr>').join(''));
      offset += d.history.length;
      $('#total').textContent = d.total + ' bản ghi';
      $('#more').hidden = offset >= d.total;
      $('#empty').hidden = d.total > 0;
    } catch (e) { toast(e.message); }
  }
  $('#apply').addEventListener('click', () => load(true));
  $('#more').addEventListener('click', () => load(false));
  load(true);
})();
