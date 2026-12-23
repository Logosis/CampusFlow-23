import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const script = readFileSync(new URL("../../frontend/m3/app.js", import.meta.url), "utf8");
function load(api) {
  const nodes = {};
  const element = () => ({ children: [], append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; } });
  const document = { createElement: element, getElementById(id) { return nodes[id] ??= element(); } };
  return runInNewContext(script.slice(0, script.indexOf("function simpleAction(")) +
    "auth = { api }; ({nodes, resetPage, loadPage, loadLocations, syncLine});", { api, document, nodes });
}

test("切换维修任务筛选后，旧请求不能覆盖列表或恢复旧游标", async () => {
  let resolve;
  const {nodes, resetPage, loadPage} = load(() => new Promise(done => { resolve = done; }));
  const first = loadPage("tasks", "get_work_tasks", { purpose: "REPAIR" }, item => item);
  resetPage("tasks");
  resolve({items: ["旧任务"], nextCursor: "stale"});
  await first;
  assert.equal(nodes["tasks-list"].children.length, 0);
  assert.equal(nodes["tasks-next"].hidden, true);
});

test("停用自习室仍可报修，解除限制只说明当前工单", async () => {
  const {nodes, loadLocations, syncLine} = load(async () => ({
    items: [{ spaceId:"room", name:"自习室", location:"101", enabled:false }], nextCursor:null,
  }));
  await loadLocations();
  const option = nodes["report-space"].children[1];
  assert.equal(option.value, "room");
  assert.match(option.textContent, /仍可报修/);
  const parent = nodes["report-space"];
  syncLine(parent, {status:"SUCCESS", result:{currentLimit:{state:"RELEASED"}}});
  assert.match(parent.children.at(-1).children.at(-1).textContent, /其他维修.*不会自动恢复/);
});
