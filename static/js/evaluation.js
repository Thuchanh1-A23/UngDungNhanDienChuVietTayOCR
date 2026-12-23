(function () {
  'use strict';
  const { $, esc, api, toast, confCell } = App;
  const f1 = v => (v == null ? '–' : Number(v).toFixed(2));
  api('/api/evaluation').then(d => {
    const a = d.aggregate || {}, s = d.summary || {};
    const kpi = (v, l) => '<div class="kpi"><b>' + v + '</b><span>' + esc(l) + '</span></div>';
    $('#kpis').innerHTML =
      kpi(s.total || 0, 'Tổng tài liệu') + kpi(s.approved || 0, 'Đã duyệt (có đáp án)') +
      kpi(s.avg_conf != null ? s.avg_conf.toFixed(1) + '%' : '–', 'Độ tin cậy OCR trung bình') +
      kpi(a.evaluated ? a.cer_micro + '%' : '–', 'CER tổng (thấp hơn = tốt hơn)') +
      kpi(a.evaluated ? a.wer_micro + '%' : '–', 'WER tổng') +
      kpi(d.fields.accuracy != null ? d.fields.accuracy + '%' : '–', 'Trường trích xuất đúng');
    if (!a.evaluated) { $('#note').hidden = false; $('#note').textContent = d.note; }
    $('#typeBody').innerHTML = d.by_type.length ? d.by_type.map(t => '<tr><td>' + esc(t.doc_type) + '</td><td class="num">' + t.samples + '</td><td class="num">' + f1(t.cer) + '</td><td class="num">' + f1(t.wer) + '</td></tr>').join('') : '<tr><td colspan="4" class="empty">Chưa có dữ liệu.</td></tr>';
    $('#fieldBody').innerHTML = d.fields.by_field.length ? d.fields.by_field.map(f => '<tr><td>' + esc(f.key) + '</td><td class="num">' + f.total + '</td><td class="num">' + f.correct + '</td><td class="num">' + f.missing + '</td><td><div class="hbar"><div class="bar" data-w="' + f.accuracy + '"></div></div> ' + f.accuracy + '%</td></tr>').join('') : '<tr><td colspan="5" class="empty">Chưa có dữ liệu.</td></tr>';
    document.querySelectorAll('.bar').forEach(b => { b.style.width = Math.max(0, Math.min(100, Number(b.dataset.w))) + '%'; });
    $('#docBody').innerHTML = d.per_doc.length ? d.per_doc.map(r => '<tr><td>#' + r.id + '</td><td><a class="fname" href="/review/' + r.id + '">' + esc(r.filename) + '</a></td><td>' + esc(r.doc_type) + '</td><td class="num">' + confCell(r.confidence) + '</td><td class="num">' + f1(r.cer) + '</td><td class="num">' + f1(r.wer) + '</td><td>' + (r.edited ? 'Có' : 'Không') + '</td></tr>').join('') : '<tr><td colspan="7" class="empty">Chưa có tài liệu nào được duyệt.</td></tr>';
  }).catch(e => toast(e.message));
})();
