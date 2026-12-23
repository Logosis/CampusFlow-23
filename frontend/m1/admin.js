import { configRows } from "../shared/config-rows.js";
import { api, getCredential } from "../shared/auth.js";
import { currentIdentity } from "../shared/d-session.js";
import { canOpenFacilities, hasAdminAccess, hasGlobalGrant } from "./admin-access.js";
import { attachFacilities } from "./admin-facilities.js";

const $ = id => document.getElementById(id);
const configFields = {
  M1: [["maxReservationHours", "单次预约上限（小时）", "number", 1, 24]],
  M2: [
    ["applicationScopes", "申请范围", "rows"],
    ["approvalLevels", "审批级别", "rows"],
    ["clockStart", "超时起算点", [["SUBMISSION", "提交申请"], ["CURRENT_LEVEL", "进入当前审批级别"]]],
    ["timeoutSeconds", "审批超时（秒）", "number", 1],
    ["checkIntervalSeconds", "超时检查间隔（秒）", "number", 1],
  ],
  M3: [
    ["checkIntervalSeconds", "超时检查间隔（秒）", "number", 1],
    ["rules", "超时通知规则", "rows"],
  ],
  D: [
    ["authMethod", "认证方式", [["PASSWORD", "密码"]]],
    ["notificationChannel", "通知渠道", [["EMAIL", "电子邮件"]]],
    ["notificationRetryLimit", "通知额外重试次数", "number", 0, 5],
  ],
};
const configLabels = { M1: "座位预约（M1）", M2: "教室审批（M2）", M3: "维修超时（M3）", D: "公共设置（D）" };
const roleCall = body => api("m1", "manage_roles", body);
const rolesById = new Map();
const cursor = { roles: null, users: null };
let identity, pendingKey, pending, config, role, assignment;
let facilities;
const configReaders = new Map();
let busy = false;

function status(message, error = false) {
  $("status").textContent = message;
  $("status").dataset.error = String(error);
  $("status").hidden = !message;
}

function message(error) {
  if (error.httpStatus === 401) location.replace("/login.html");
  else status(error.message, true);
}

function canConfigure(owner, kind) {
  return hasGlobalGrant(identity, "m1.config." + kind)
    && (owner === "M1" || hasGlobalGrant(identity, owner.toLowerCase() + ".config." + kind));
}

const canReadRoles = () => hasGlobalGrant(identity, "d.rbac.read");
const canWriteRoles = () => hasGlobalGrant(identity, "d.rbac.manage");

function updateControls() {
  for (const id of ["config-controls", "role-controls", "user-controls"]) $(id).disabled = busy;
  $("pending-panel").hidden = !pending;
  $("pending-details").textContent = pending ? "请求编号 " + pending.body.requestId : "";
  $("retry").disabled = busy;
  $("save-config").disabled = Boolean(pending);
  $("save-role").disabled = Boolean(pending);
  $("save-user-roles").disabled = Boolean(pending);
  facilities?.updateControls(busy, Boolean(pending));
}

async function run(task) {
  if (busy) return;
  busy = true;
  updateControls();
  status("正在处理…");
  try { await task(); }
  catch (error) { message(error); }
  finally {
    busy = false;
    updateControls();
  }
}

function setPending(value) {
  if (value) sessionStorage.setItem(pendingKey, JSON.stringify(value));
  else sessionStorage.removeItem(pendingKey);
  pending = value;
  updateControls();
}

async function sendPending() {
  const attempt = pending;
  try {
    await api("m1", attempt.functionName, attempt.body);
  } catch (error) {
    if (error.httpStatus === null || error.httpStatus >= 500) {
      status("结果尚未确认。请使用原请求重试。", true);
      return;
    }
    if (error.httpStatus !== 401) setPending(null);
    if (error.code === "CONFLICT" || error.code === "REQUEST_ID_REUSED") {
      resetEditor(attempt);
      status(error.message + "。请重新读取当前记录后再修改。", true);
      return;
    }
    throw error;
  }
  setPending(null);
  resetEditor(attempt);
  status("已保存。");
}

function resetEditor({ functionName, body }) {
  if (functionName === "maintain_master" || functionName === "set_opening_times") {
    facilities?.resetEditor(body);
    return;
  }
  if (body.owner) {
    if ($("config-owner").value === body.owner) clearConfig();
    return;
  }
  if (body.operation === "SET_USER_ROLES") {
    $("user-roles-form").hidden = true;
    assignment = null;
  } else {
    $("role-form").hidden = true;
    role = null;
  }
}

async function mutate(functionName, body) {
  if (pending) return;
  setPending({ functionName, body: { ...body, requestId: crypto.randomUUID() } });
  await sendPending();
}

function option(value, label) {
  return new Option(label, value);
}

function clearConfig() {
  configReaders.clear();
  config = null;
  $("config-form").hidden = true;
  $("config-version").hidden = true;
  $("load-config").hidden = !canConfigure($("config-owner").value, "read");
}

function showConfig(owner, current) {
  config = current;
  $("config-version").textContent = "当前版本 " + current.version;
  $("config-version").hidden = false;
  const writable = canConfigure(owner, "manage");
  const fields = configFields[owner].map(([name, caption, type, min, max]) => {
    if (type === "rows") {
      const editor = configRows(name, caption, current[name] ?? [], writable);
      configReaders.set(name, editor.read);
      return editor.element;
    }
    const label = document.createElement("label");
    label.textContent = caption;
    const control = document.createElement(type === "number" ? "input" : "select");
    control.name = name;
    control.disabled = !writable;
    control.required = true;
    if (type === "number") {
      control.type = "number";
      control.step = "1";
      control.min = min;
      if (max !== undefined) control.max = max;
    } else {
      control.append(option("", "请选择"), ...type.map(([value, text]) => option(value, text)));
    }
    control.value = current[name] ?? "";
    label.append(control);
    return label;
  });
  $("config-fields").replaceChildren(...fields);
  $("config-form").hidden = false;
  $("save-config").hidden = !writable;
}

function readConfig() {
  const owner = $("config-owner").value;
  const controls = $("config-form").elements;
  const values = {};
  for (const [name, , type] of configFields[owner]) {
    if (type === "rows") values[name] = configReaders.get(name)();
    else {
      const value = controls.namedItem(name).value;
      values[name] = type === "number" ? Number(value) : value;
    }
  }
  return { owner, config: values, expectedVersion: config.version };
}

function button(title, action) {
  const node = document.createElement("button");
  node.type = "button";
  node.textContent = title;
  node.addEventListener("click", () => void run(action));
  return node;
}

async function listEntries(kind, more) {
  const roles = kind === "roles";
  const operation = roles ? "LIST_ROLES" : "LIST_USERS";
  const page = await roleCall({ operation, ...(more ? { cursor: cursor[kind] } : {}) });
  const host = $(roles ? "role-list" : "user-list");
  if (!more) host.replaceChildren();
  for (const item of page.items) {
    if (roles) {
      const label = item.name + (item.status === "DISABLED" ? "（停用）" : "");
      host.append(button(label, async () => {
        const current = await roleCall({ operation: "GET_ROLE", roleId: item.roleId });
        editRole(current);
        status("");
      }));
    } else {
      host.append(button(item.displayName + " · " + item.userId, async () => {
        const current = await roleCall({ operation: "GET_USER_ROLES", userId: item.userId });
        if (canWriteRoles()) await loadAssignmentRoles();
        assignment = { current, name: item.displayName, selected: new Set(current.roleIds) };
        renderAssignment();
        status("");
      }));
    }
  }
  cursor[kind] = page.nextCursor;
  $(roles ? "more-roles" : "more-users").hidden = !page.nextCursor;
  status(host.childElementCount ? "" : "没有记录。");
}

function labelled(caption, control) {
  const label = document.createElement("label");
  label.append(caption, control);
  return label;
}

function addGrant({ permissionCode = "", scope = { type: "GLOBAL", id: null } } = {}) {
  const writable = canWriteRoles();
  const row = document.createElement("div");
  row.className = "row";
  const permission = document.createElement("input");
  permission.setAttribute("list", "permission-codes");
  permission.value = permissionCode;
  const kind = document.createElement("select");
  kind.append(option("GLOBAL", "全局"), option("DEPARTMENT", "指定院系"), option("SPACE", "指定空间"));
  kind.value = scope.type;
  const target = document.createElement("input");
  target.value = scope.id ?? "";
  const targetLabel = labelled("院系或空间编号", target);
  const toggleTarget = () => {
    targetLabel.hidden = kind.value === "GLOBAL";
    target.required = !targetLabel.hidden;
  };
  permission.required = true;
  for (const control of [permission, kind, target]) control.disabled = !writable;
  kind.addEventListener("change", toggleTarget);
  toggleTarget();
  row.append(labelled("权限", permission), labelled("生效范围", kind), targetLabel);
  if (writable) row.append(button("移除", () => { row.remove(); status(""); }));
  $("grants").append(row);
}

function editRole(current) {
  role = current;
  $("role-form").hidden = false;
  $("role-title").textContent = current ? "角色详情 · " + current.roleId : "新建角色";
  $("role-name").value = current?.name ?? "";
  $("role-name").readOnly = !canWriteRoles();
  $("role-state-field").hidden = !current;
  $("role-state").value = current?.status ?? "ACTIVE";
  $("role-state").disabled = !canWriteRoles();
  $("grants").replaceChildren();
  for (const grant of current?.grants ?? []) addGrant(grant);
  $("save-role").hidden = $("add-grant").hidden = !canWriteRoles();
}

async function forEachRolePage(operation, accept) {
  let nextCursor = null;
  do {
    const page = await roleCall({ operation, limit: 100, ...(nextCursor ? { cursor: nextCursor } : {}) });
    page.items.forEach(accept);
    nextCursor = page.nextCursor;
  } while (nextCursor);
}

async function loadAssignmentRoles() {
  rolesById.clear();
  await forEachRolePage("LIST_ROLES", item => rolesById.set(item.roleId, item));
}

function renderAssignment() {
  $("user-roles-form").hidden = false;
  $("user-roles-title").textContent = assignment.name + " · " + assignment.current.userId;
  $("assignment-controls").hidden = !canWriteRoles();
  const selected = $("assigned-roles");
  selected.replaceChildren();
  for (const id of assignment.selected) {
    const current = rolesById.get(id);
    const text = current ? current.name + " · " + id + (current.status === "DISABLED" ? "（停用）" : "") : id;
    if (canWriteRoles()) {
      selected.append(button("移除 " + text, () => {
        assignment.selected.delete(id);
        renderAssignment();
        status("");
      }));
    } else selected.append(document.createTextNode(text));
  }
  if (!assignment.selected.size) selected.textContent = "尚未分配角色。";
  const available = [...rolesById.values()].filter(item => item.status === "ACTIVE" && !assignment.selected.has(item.roleId));
  $("assign-role").replaceChildren(...available.map(item => option(item.roleId, item.name + " · " + item.roleId)));
  $("add-role").disabled = !available.length;
}

function bindForm(id, submit) {
  $(id).addEventListener("submit", event => {
    event.preventDefault();
    void run(submit);
  });
}

async function start() {
  if (!getCredential()) { location.replace("/login.html"); return; }
  identity = await currentIdentity();
  if (!hasAdminAccess(identity)) { status("当前账号没有系统配置或角色管理权限。", true); return; }
  pendingKey = "campusflow.m1.admin.pending." + identity.userId;
  pending = JSON.parse(sessionStorage.getItem(pendingKey) ?? "null");
  const owners = Object.keys(configFields).filter(owner => canConfigure(owner, "read") || canConfigure(owner, "manage"));
  $("config-panel").hidden = !owners.length;
  $("config-owner").append(...owners.map(owner => option(owner, configLabels[owner])));
  const requestedOwner = new URLSearchParams(location.search).get("owner");
  if (owners.includes(requestedOwner)) $("config-owner").value = requestedOwner;
  $("roles-panel").hidden = !canReadRoles() && !canWriteRoles();
  $("list-roles").hidden = !canReadRoles();
  $("new-role").hidden = !canWriteRoles();
  $("users-panel").hidden = !canReadRoles();
  if (canOpenFacilities(identity)) facilities = attachFacilities({ identity, run, status, mutate });
  updateControls();
  status("");

  $("retry").addEventListener("click", () => void run(sendPending));
  if (owners.length) {
    const chooseOwner = () => {
      clearConfig();
      status($("load-config").hidden ? "请由有配置查询权限的管理员读取当前版本后修改此项。" : "");
    };
    $("config-owner").addEventListener("change", chooseOwner);
    chooseOwner();
    const loadConfig = () => run(async () => {
      const owner = $("config-owner").value;
      clearConfig();
      const { config: current } = await api("m1", "get_config", { owner });
      showConfig(owner, current);
      status("");
    });
    $("load-config").addEventListener("click", loadConfig);
    if (owners.includes(requestedOwner) && canConfigure(requestedOwner, "read")) await loadConfig();
    bindForm("config-form", () => mutate("update_config", readConfig()));
  }
  if (requestedOwner && !owners.includes(requestedOwner)) status("当前账号无该模块的配置权限。", true);
  for (const kind of ["roles", "users"]) {
    $("list-" + kind).addEventListener("click", () => void run(() => listEntries(kind, false)));
    $("more-" + kind).addEventListener("click", () => void run(() => listEntries(kind, true)));
  }
  $("new-role").addEventListener("click", () => { editRole(null); status(""); });
  $("add-grant").addEventListener("click", () => addGrant());
  $("add-role").addEventListener("click", () => {
    assignment.selected.add($("assign-role").value);
    renderAssignment();
  });
  bindForm("role-form", () => {
    const name = $("role-name").value.trim();
    const grants = [...$("grants").children].map(row => {
      const [permission, kind, target] = row.querySelectorAll("input, select");
      return { permissionCode: permission.value.trim(), scope: { type: kind.value, id: kind.value === "GLOBAL" ? null : target.value.trim() } };
    });
    const body = role ? { operation: "UPDATE_ROLE", roleId: role.roleId, expectedVersion: role.version,
      status: $("role-state").value, name, grants } : { operation: "CREATE_ROLE", name, grants };
    return mutate("manage_roles", body);
  });
  bindForm("user-roles-form", () => mutate("manage_roles", {
    operation: "SET_USER_ROLES", userId: assignment.current.userId,
    expectedVersion: assignment.current.version, roleIds: [...assignment.selected],
  }));
  if (canReadRoles() && canWriteRoles()) {
    try { await forEachRolePage("LIST_PERMISSIONS", item => $("permission-codes").append(option(item.code, item.name))); }
    catch (error) { message(error); }
  }
}

void start().catch(message);
