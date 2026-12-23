// 只编辑配置项。版本、权限、请求号和失败重试沿用管理页的一次保存。
const scopes = { GLOBAL: "全校", DEPARTMENT: "院系", SPACE: "教室" };
const stages = { WAITING_ASSIGNMENT: "待派单", ASSIGNED: "已派单", REPAIRING: "维修中", WAITING_ACCEPTANCE: "待验收" };
const clocks = { STAGE_ENTERED_AT: "进入本阶段时", CREATED_AT: "上报时" };

export function collectRows(name, rows) {
  if (name === "applicationScopes") {
    if (!rows.length) throw new Error("请至少添加一个申请范围。");
    return rows;
  }
  if (name === "approvalLevels") {
    if (rows.length < 2) throw new Error("请至少设置两级审批人。");
    if (new Set(rows).size !== rows.length) throw new Error("每一级需要不同的审批人。");
    return rows.map((approverId, index) => ({ level: index + 1, approverId }));
  }
  return rows;
}

export function configRows(name, caption, values, writable) {
  const group = document.createElement("fieldset");
  group.className = "stack";
  group.disabled = !writable;
  const legend = document.createElement("legend");
  legend.textContent = caption;
  const list = document.createElement("div");
  list.className = "stack";
  const readers = new Map();
  group.append(legend, list);

  function button(text, onClick) {
    const node = document.createElement("button");
    node.type = "button";
    node.textContent = text;
    node.onclick = onClick;
    return node;
  }

  function renumber() {
    [...list.children].forEach((row, index) => {
      row.firstChild.textContent = name === "approvalLevels" ? "第 " + (index + 1) + " 级" : String(index + 1);
    });
  }

  function add(value = {}) {
    const row = document.createElement("div");
    row.className = "row";
    row.append(document.createElement("strong"));
    function field(label, current, choices) {
      const wrapper = document.createElement("label");
      wrapper.textContent = label;
      const input = document.createElement(choices ? "select" : "input");
      for (const [key, text] of Object.entries(choices ?? {})) input.append(new Option(text, key));
      input.value = current ?? "";
      input.required = true;
      wrapper.append(input);
      row.append(wrapper);
      return input;
    }
    function scopeFields(scope) {
      const type = field("范围", scope?.type ?? "GLOBAL", scopes);
      const id = field("院系或教室编号", scope?.id);
      const update = () => {
        id.disabled = type.value === "GLOBAL";
        id.parentElement.hidden = id.disabled;
        id.required = !id.disabled;
      };
      type.onchange = update;
      update();
      return () => ({ type: type.value, id: type.value === "GLOBAL" ? null : id.value.trim() });
    }

    if (name === "approvalLevels") {
      const approver = field("审批人用户编号", value.approverId);
      readers.set(row, () => approver.value.trim());
    } else if (name === "applicationScopes") {
      readers.set(row, scopeFields(value));
    } else {
      const stage = field("阶段", value.stage ?? "WAITING_ASSIGNMENT", stages);
      const scope = scopeFields(value.scope);
      const clock = field("起算点", value.clockStart ?? "STAGE_ENTERED_AT", clocks);
      const timeout = field("超时秒数", value.timeoutSeconds ?? 86400);
      timeout.type = "number";
      timeout.min = "1";
      const recipients = field("接收权限代码（逗号分隔）",
        (value.recipientPermissionCodes ?? ["m3.escalation.receive"]).join(", "));
      const ruleId = value.ruleId ?? crypto.randomUUID();
      readers.set(row, () => ({ ruleId, stage: stage.value, scope: scope(), action: "NOTIFY",
        clockStart: clock.value, timeoutSeconds: Number(timeout.value),
        recipientPermissionCodes: recipients.value.split(/[,，]/).map(code => code.trim()).filter(Boolean) }));
    }
    if (writable) row.append(button("移除", () => { readers.delete(row); row.remove(); renumber(); }));
    list.append(row);
    renumber();
  }

  for (const value of values) add(value);
  if (writable) group.append(button("添加" + caption, () => add()));
  return { element: group, read: () => collectRows(name, [...readers.values()].map(read => read())) };
}
