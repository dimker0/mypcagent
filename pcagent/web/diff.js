// Просмотр изменений «до/после» с выбором по строкам.
// DiffModel — чистая логика (проверяется тестами в Node), renderDiff — отрисовка в DOM.
const DiffModel = {
  // По одной записи на изменённый блок: какие удаления (rm) и добавления (ad) принимаем.
  make(view) {
    return view.blocks.filter(b => b.t === 'ch').map(b => ({id: b.id, rm: b.rm.map(() => true), ad: b.ad.map(() => true)}));
  },
  setBlock(model, id, on) {
    const c = model.find(x => x.id === id);
    c.rm = c.rm.map(() => on);
    c.ad = c.ad.map(() => on);
  },
  setLine(model, id, kind, index, on) {
    model.find(x => x.id === id)[kind][index] = on;
  },
  decisions(model) {
    const rm = {}, ad = {};
    model.forEach(c => { rm[c.id] = c.rm.slice(); ad[c.id] = c.ad.slice(); });
    return {rm, ad};
  },
  counts(model) {
    let on = 0, total = 0;
    model.forEach(c => c.rm.concat(c.ad).forEach(x => { total++; if (x) on++; }));
    return {on, total};
  },
  // Что отправить серверу по текущему выбору.
  answer(model) {
    const c = DiffModel.counts(model);
    if (c.on === c.total) return {mode: 'all'};
    if (c.on === 0) return {mode: 'none'};
    return Object.assign({mode: 'partial'}, DiffModel.decisions(model));
  },
  // Показать уже принятое решение (после ответа) вместо «всё включено».
  applyDecisions(model, dec) {
    if (!dec) return;
    model.forEach(c => {
      if (dec.rm && Array.isArray(dec.rm[c.id])) c.rm = c.rm.map((_, i) => !!dec.rm[c.id][i]);
      if (dec.ad && Array.isArray(dec.ad[c.id])) c.ad = c.ad.map((_, i) => !!dec.ad[c.id][i]);
    });
  },
};

const DIFF_STATE_TEXT = {pending: '❓ Ждёт решения', yes: '✅ Принято', no: '⛔ Отклонено', partial: '◐ Принято частично', applied: '✓ Применено'};

function renderDiff(el, it, send, doc) {
  doc = doc || document;
  const mk = (tag, cls, text) => {
    const n = doc.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  };
  const view = it.view;
  const model = DiffModel.make(view);
  const pending = it.state === 'pending';
  if (!pending) DiffModel.applyDecisions(model, it.decisions);
  el.className = 'diff ' + it.state;
  el.textContent = '';
  const head = mk('div', 'dh');
  head.appendChild(mk('b', '', (it.new_file ? '📄 Новый файл ' : '✏ ') + it.path));
  head.appendChild(mk('span', 'dstat', ' +' + view.add + ' −' + view.del));
  head.appendChild(mk('span', 'dstate', ' ' + (DIFF_STATE_TEXT[it.state] || '')));
  el.appendChild(head);
  const body = mk('div', 'dbody');
  el.appendChild(body);
  const counter = mk('span', 'dcount');
  const boxes = [];

  const refresh = () => {
    const c = DiffModel.counts(model);
    counter.textContent = ' (' + c.on + ' из ' + c.total + ')';
    boxes.forEach(b => { b.node.checked = model.find(x => x.id === b.id)[b.kind][b.index]; });
  };
  const ctxLine = (no, text) => {
    const row = mk('div', 'dl ctx');
    row.appendChild(mk('span', 'ln', String(no)));
    row.appendChild(mk('span', 'tx', '  ' + text));
    return row;
  };
  view.blocks.forEach(blk => {
    if (blk.t === 'eq') {
      blk.head.forEach(([no, text]) => body.appendChild(ctxLine(no, text)));
      if (blk.hidden) body.appendChild(mk('div', 'dhid', '··· ' + blk.hidden + ' строк без изменений ···'));
      blk.tail.forEach(([no, text]) => body.appendChild(ctxLine(no, text)));
      return;
    }
    const box = mk('div', 'dch');
    if (pending) {
      const bar = mk('div', 'dbar');
      const yes = mk('button', '', '✓ блок');
      const no = mk('button', 'no', '✗ блок');
      yes.onclick = () => { DiffModel.setBlock(model, blk.id, true); refresh(); };
      no.onclick = () => { DiffModel.setBlock(model, blk.id, false); refresh(); };
      bar.appendChild(yes);
      bar.appendChild(no);
      box.appendChild(bar);
    }
    const addRows = (lines, kind, sign, cls, start) => lines.forEach((text, i) => {
      const row = mk('div', 'dl ' + cls);
      const cb = doc.createElement('input');
      cb.type = 'checkbox';
      cb.disabled = !pending;
      cb.onchange = () => { DiffModel.setLine(model, blk.id, kind, i, !!cb.checked); refresh(); };
      boxes.push({node: cb, id: blk.id, kind, index: i});
      row.appendChild(cb);
      row.appendChild(mk('span', 'ln', String(start + i)));
      row.appendChild(mk('span', 'tx', sign + ' ' + text));
      box.appendChild(row);
    });
    addRows(blk.rm, 'rm', '−', 'del', blk.a_no);
    addRows(blk.ad, 'ad', '+', 'add', blk.b_no);
    body.appendChild(box);
  });
  if (pending) {
    const foot = mk('div', 'dbtns');
    const apply = mk('button', 'go', '✅ Применить выбранное');
    apply.appendChild(counter);
    apply.onclick = () => send(DiffModel.answer(model));
    const all = mk('button', '', 'Принять всё');
    all.onclick = () => send({mode: 'all'});
    const none = mk('button', 'no', 'Отклонить всё');
    none.onclick = () => send({mode: 'none'});
    const always = mk('button', '', '♾ Всегда принимать');
    always.onclick = () => send({mode: 'always'});
    [apply, all, none, always].forEach(b => foot.appendChild(b));
    el.appendChild(foot);
  }
  refresh();
  return {model, refresh};
}

if (typeof module !== 'undefined') module.exports = {DiffModel, renderDiff};
