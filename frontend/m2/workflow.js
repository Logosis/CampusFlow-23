const states = {
  PENDING: "待审批", APPROVED: "审批通过", REJECTED: "已驳回",
  CANCELLED: "已撤销", TIMEOUT_CANCELLED: "超时撤销",
};

export function applicationStatus({ application, seatSync }) {
  const status = application.status;
  if (status !== "APPROVED") return { label: states[status] ?? status, tone: status };
  if (seatSync?.status === "SUCCESS") return { label: "审批通过，教室已占用", tone: "APPROVED" };
  if (seatSync?.status === "REJECTED") return { label: "审批通过，教室占用失败", tone: "REJECTED" };
  return { label: "审批通过，教室占用待核实", tone: "PENDING" };
}

export function syncMessage(data) {
  const sync = data.seatSync;
  if (data.application.status === "APPROVED") {
    if (sync?.status === "REJECTED") return "该申请未占用教室，请另选可用时段重新提交。";
    if (sync?.status !== "SUCCESS") return "系统正在核实占用结果，请稍后刷新，勿重复提交。";
    return "已确认本次整室占用。";
  }
  if (!sync) return "尚未占用教室。";
  return { SUCCESS: "本申请的限制已解除。", REJECTED: "解除限制失败，请联系管理员。" }[sync.status]
    ?? "解除结果待核实，请稍后刷新。";
}

export function readPeriod(start, end) {
  const parse = input => input.value ? Date.parse(input.value + "+08:00") : NaN;
  const from = parse(start), to = parse(end);
  if (!Number.isFinite(from) || !Number.isFinite(to) || from >= to) return null;
  return { startTime: new Date(from).toISOString(), endTime: new Date(to).toISOString() };
}

export function listRequest(view, status, cursor) {
  const body = { limit: 50 };
  if (cursor) body.cursor = cursor;
  if (view === "TASKS") return ["get_approval_tasks", body];
  body.view = view;
  if (status) body.status = status;
  return ["get_applications", body];
}
