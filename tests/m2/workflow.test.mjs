import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import * as workflow from "../../frontend/m2/workflow.js";

test("教室时段读取输入框的值，使用北京时间并拒绝倒置区间", () => {
  const start = { value: "2026-12-23T18:00" }, end = { value: "2026-12-23T19:00" };
  assert.deepEqual(workflow.readPeriod(start, end), {
    startTime: "2026-12-23T10:00:00.000Z", endTime: "2026-12-23T11:00:00.000Z",
  });
  assert.equal(workflow.readPeriod(end, start), null);
  assert.equal(workflow.readPeriod({ value: "" }, end), null);
});

test("末级审批通过与占用结果分开显示，未核实不能显示已占用", () => {
  for (const status of ["PENDING", "UNKNOWN", "REJECTED", "SUCCESS", null]) {
    const item = { application: { status: "APPROVED" }, seatSync: status && { status } };
    const { label, tone } = workflow.applicationStatus(item);
    assert.match(label, /审批通过/);
    assert.equal(tone === "APPROVED", status === "SUCCESS");
    if (status === "REJECTED") {
      assert.match(label, /占用失败/);
      assert.match(workflow.syncMessage(item), /重新提交/);
    } else if (status !== "SUCCESS") assert.match(label, /待核实/);
  }
});

test("待办调用审批任务接口，其他查询传递视图和筛选条件", () => {
  assert.deepEqual(workflow.listRequest("TASKS", "APPROVED", "next"),
    ["get_approval_tasks", { limit: 50, cursor: "next" }]);
  assert.deepEqual(workflow.listRequest("HANDLED", "PENDING"),
    ["get_applications", { view: "HANDLED", status: "PENDING", limit: 50 }]);
});

// 运行页面的实际表单、重试、详情处理，HTTP 和最小 DOM 使用测试替身。
const html = readFileSync(new URL("../../frontend/m2/index.html", import.meta.url), "utf8");
const script = html.split('<script type="module">')[1].split("</script>")[0]
  .replace(/^import .*$/gm, "").split("boot().catch")[0];

function page(api, storage, user) {
  function node() {
    return { value: "", children: [], querySelectorAll: () => [], addEventListener() {},
      append(...children) { this.children.push(...children); },
      prepend(child) { this.children.unshift(child); },
      set innerHTML(value) { this.html = value; this.children = []; } };
  }
  const nodes = Object.fromEntries([...html.matchAll(/ id="([^"]+)"/g)].map(match => [match[1], node()]));
  const document = { getElementById: id => nodes[id], createElement: node };
  const sessionStorage = { setItem: (k, v) => storage.set(k, v), removeItem: k => storage.delete(k) };
  const handlers = runInNewContext(script + `
    state.userId = user;
    pendingKey = 'campusflow.m2.pending.' + user;
    state.actions = [{ operation: "APPROVE", allowed: true }, { operation: "READ", allowed: true }];
    ({submitApplication, submitApproval, loadDetail, send, state});
  `, { document, sessionStorage, api, user, ...workflow, crypto, setTimeout: () => 0, clearTimeout() {} });
  return { nodes, ...handlers };
}

test("提交断线后原请求可重试，成功清除待办并保留回执", async () => {
  const storage = new Map(), calls = [];
  const api = async (module, name, data) => {
    if (name === "submit_application") {
      calls.push(data);
      if (calls.length === 1) throw new Error("连接中断");
      return { application: { applicationId: "a1", status: "PENDING", ...data }, approvals: [], notifications: [] };
    }
    if (name === "get_applications") throw new Error("列表不可用");
    return { affectedByMaintenance: false };
  };
  const { nodes, state, send, submitApplication } = page(api, storage, "u1");
  nodes.space.value = "sp-school";
  nodes.start.value = "2026-12-23T18:00";
  nodes.end.value = "2026-12-23T19:00";
  nodes.purpose.value = "读书会";
  await submitApplication();
  assert.equal(nodes.submit.disabled, true);
  assert.equal(JSON.parse(storage.get("campusflow.m2.pending.u1")).body.requestId, calls[0].requestId);
  await send(state.pending.name, state.pending.body);
  assert.deepEqual(calls[0], calls[1]);
  assert.equal(storage.size, 0);
  assert.match(nodes.msg.textContent, /已受理.*a1/);
  assert.match(nodes.list.textContent, /读取失败/);
});

test("当前级审批人仅从待办取得详情，不凭管理权限或本人资格读取", async () => {
  const calls = [];
  const api = async (module, name, body) => {
    calls.push(name);
    return { items: [{ application: { applicationId: body.applicationId, status: "PENDING", applicantId: "other" },
                       approvals: [], notifications: [] }] };
  };
  const { nodes, loadDetail } = page(api, new Map(), "approver");
  nodes.view.value = "TASKS";
  await loadDetail("a1");
  assert.deepEqual(calls, ["get_approval_tasks"]);
  assert.equal(nodes["detail-box"].hidden, false);
  assert.equal(nodes["actions-box"].children[1].textContent, "通过本级");
});
