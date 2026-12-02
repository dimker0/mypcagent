// Проверка просмотра изменений без браузера: подставной DOM и настоящий web/diff.js.
const assert = require('assert');
const path = require('path');
const {DiffModel, renderDiff} = require(path.join(__dirname, '..', '..', 'pcagent', 'web', 'diff.js'));

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.className = ''; this._text = ''; this.checked = false; this.disabled = false; this.type = ''; }
  appendChild(c) { this.children.push(c); return c; }
  set textContent(v) { this._text = v; if (v === '') this.children = []; }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  click() { if (this.onclick) this.onclick(); }
  toggle(on) { this.checked = on; if (this.onchange) this.onchange(); }
  find(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c.find(pred, out)); return out; }
}
const doc = {createElement: tag => new Node(tag)};
const hasClass = (n, c) => (' ' + n.className + ' ').includes(' ' + c + ' ');

const view = {add: 2, del: 2, blocks: [
  {t: 'eq', head: [], tail: [[1, 'a']], hidden: 0},
  {t: 'ch', id: 0, a_no: 2, b_no: 2, rm: ['b'], ad: ['B']},
  {t: 'eq', head: [[3, 'c']], tail: [[6, 'f']], hidden: 2},
  {t: 'ch', id: 1, a_no: 7, b_no: 7, rm: ['g'], ad: ['G']},
  {t: 'eq', head: [[8, 'h']], tail: [], hidden: 0}]};

// --- чистая логика ---
let m = DiffModel.make(view);
assert.strictEqual(m.length, 2);
assert.deepStrictEqual(DiffModel.counts(m), {on: 4, total: 4});
assert.deepStrictEqual(DiffModel.answer(m), {mode: 'all'});
DiffModel.setBlock(m, 1, false);
assert.deepStrictEqual(DiffModel.counts(m), {on: 2, total: 4});
let ans = DiffModel.answer(m);
assert.strictEqual(ans.mode, 'partial');
assert.deepStrictEqual(ans.rm, {0: [true], 1: [false]});
assert.deepStrictEqual(ans.ad, {0: [true], 1: [false]});
DiffModel.setBlock(m, 0, false);
assert.deepStrictEqual(DiffModel.answer(m), {mode: 'none'});
DiffModel.setLine(m, 0, 'ad', 0, true);                       // принять только добавление строки B, удаление b отклонить
assert.deepStrictEqual(DiffModel.decisions(m).rm[0], [false]);
assert.deepStrictEqual(DiffModel.decisions(m).ad[0], [true]);
const restored = DiffModel.make(view);
DiffModel.applyDecisions(restored, {rm: {0: [true], 1: [false]}, ad: {0: [true], 1: [false]}});
assert.deepStrictEqual(DiffModel.counts(restored), {on: 2, total: 4});

// --- отрисовка и кнопки ---
const sent = [];
const el = new Node('div');
renderDiff(el, {path: 'list.txt', state: 'pending', view, new_file: false}, body => sent.push(body), doc);
assert.ok(hasClass(el, 'diff') && hasClass(el, 'pending'));
assert.ok(el.textContent.includes('list.txt') && el.textContent.includes('+2 −2'));
const rows = el.find(n => hasClass(n, 'dl'));
assert.strictEqual(rows.filter(n => hasClass(n, 'del')).length, 2);
assert.strictEqual(rows.filter(n => hasClass(n, 'add')).length, 2);
assert.strictEqual(rows.filter(n => hasClass(n, 'ctx')).length, 4);
assert.ok(el.textContent.includes('··· 2 строк без изменений ···'));
const boxes = el.find(n => n.tag === 'input');
assert.strictEqual(boxes.length, 4);
assert.ok(boxes.every(b => b.checked && !b.disabled), 'по умолчанию всё выбрано');
const buttons = () => el.find(n => n.tag === 'button');
const byText = t => buttons().find(b => b.textContent.startsWith(t));
assert.ok(byText('✅ Применить выбранное').textContent.includes('(4 из 4)'));

boxes[2].toggle(false);                                         // снять удаление строки g
boxes[3].toggle(false);                                         // снять добавление строки G
assert.ok(byText('✅ Применить выбранное').textContent.includes('(2 из 4)'));
byText('✅ Применить выбранное').click();
assert.strictEqual(sent[0].mode, 'partial');
assert.deepStrictEqual(sent[0].rm, {0: [true], 1: [false]});

el.find(n => n.tag === 'button' && n.textContent === '✗ блок')[0].click();   // отклонить первый блок целиком
assert.deepStrictEqual(DiffModel.answer(DiffModel.make(view)), {mode: 'all'});
assert.ok(!boxes[0].checked && !boxes[1].checked, 'кнопка блока снимает обе строки');
byText('Принять всё').click();
byText('Отклонить всё').click();
byText('♾').click();
assert.deepStrictEqual(sent.slice(1).map(s => s.mode), ['all', 'none', 'always']);

// --- после решения: только просмотр, решения видны ---
const done = new Node('div');
renderDiff(done, {path: 'list.txt', state: 'partial', view, new_file: false,
                  decisions: {rm: {0: [true], 1: [false]}, ad: {0: [true], 1: [false]}}}, () => assert.fail('нельзя отвечать повторно'), doc);
assert.ok(hasClass(done, 'partial'));
const dboxes = done.find(n => n.tag === 'input');
assert.ok(dboxes.every(b => b.disabled));
assert.deepStrictEqual(dboxes.map(b => b.checked), [true, true, false, false]);
assert.strictEqual(done.find(n => n.tag === 'button').length, 0, 'у решённого изменения нет кнопок');
assert.ok(done.textContent.includes('◐ Принято частично'));

// новый файл
const fresh = new Node('div');
renderDiff(fresh, {path: 'new.py', state: 'applied', new_file: true, view: {add: 1, del: 0, blocks: [{t: 'ch', id: 0, a_no: 1, b_no: 1, rm: [], ad: ['print(1)']}]}}, () => {}, doc);
assert.ok(fresh.textContent.includes('Новый файл new.py'));

// текст строк попадает как текст, а не как разметка
const evil = new Node('div');
renderDiff(evil, {path: 'x.html', state: 'applied', view: {add: 1, del: 0, blocks: [{t: 'ch', id: 0, a_no: 1, b_no: 1, rm: [], ad: ['<img src=x onerror=alert(1)>']}]}}, () => {}, doc);
assert.ok(evil.textContent.includes('<img src=x onerror=alert(1)>'));
console.log('JS diff tests OK');
