import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { configRows, collectRows } from "../../frontend/shared/config-rows.js";

const fixture = JSON.parse(fs.readFileSync(new URL("../fixtures/bootstrap.json", import.meta.url)));
function dom(t) {
  class Element {
    children = [];
    get firstChild() { return this.children[0]; }
    append(...els) { for (const el of els) { el.parentElement = this; this.children.push(el); } }
    remove() { this.parentElement.children = this.parentElement.children.filter(child => child !== this); }
  }
  globalThis.document = { createElement: () => new Element() };
  globalThis.Option = class extends Element {};
  t.after(() => { delete globalThis.document; delete globalThis.Option; });
}

test("审批范围、级别和超时升级规则读取后原样保存", t => {
  dom(t);
  for (const [name, value] of Object.entries({applicationScopes: fixture.m2.applicationScopes,
    approvalLevels: fixture.m2.approvalLevels, rules: fixture.m3.rules})) {
    const editor = configRows(name, "设置", value, false);
    assert.equal(editor.element.disabled, true);
    assert.deepEqual(editor.read(), value);
  }
});

test("审批级别自动连续编号，禁止空范围、单级和重复审批人", t => {
  dom(t);
  const editor = configRows("approvalLevels", "审批级别", fixture.m2.approvalLevels, true);
  const rows = editor.element.children[1];
  editor.element.children[2].onclick();
  rows.children[2].children[1].firstChild.value = "u-third";
  rows.children[1].children[2].onclick();
  assert.deepEqual(editor.read()[1], {level: 2, approverId: "u-third"});
  assert.equal(rows.children[1].firstChild.textContent, "第 2 级");
  assert.throws(() => collectRows("approvalLevels", ["u1", "u1"]), /不同/);
  assert.throws(() => collectRows("approvalLevels", ["u1"]), /两级/);
  assert.throws(() => collectRows("applicationScopes", []), /申请范围/);
});
