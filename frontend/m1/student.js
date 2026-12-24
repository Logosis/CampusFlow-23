import { api, getCredential } from "../shared/auth.js";
import { currentIdentity } from "../shared/d-session.js";
import { canOpenFacilities, hasAdminAccess, canReadUsage } from "./admin-access.js";
import { formatCampusTime } from "./campus-time.js";
import { loadRooms, setupTimeFields, timeRange } from "./student-filters.js";

const $ = id => document.getElementById(id);
const m1 = (fn, body) => api("m1", fn, body);
const labels = {
  RESERVED: "待签到", CHECKED_IN: "已签到", ENDED: "已结束",
  CANCELLED_NO_SHOW: "未签到取消", CANCELLED_MAINTENANCE: "维修取消",
};
const sockets = { FIXED: "固定插座", RAIL: "导轨插座" };
let pendingKey, pendingBooking, pendingCheckin, rebookSeat;
let busy = false;

function show(message, error = false) {
  const notice = $("notice");
  notice.textContent = message;
  notice.className = error ? "error" : "";
  notice.style.display = message ? "block" : "none";
}

function updateControls() {
  $("pending-booking").hidden = !pendingBooking;
  $("pending-booking-info").textContent = pendingBooking
    ? pendingBooking.seatId + " · " + formatCampusTime(pendingBooking.startTime) + " — " + formatCampusTime(pendingBooking.endTime)
    : "";
  $("retry-booking").disabled = busy;
  for (const button of document.querySelectorAll("[data-booking]")) {
    button.disabled = busy || Boolean(pendingBooking) || button.dataset.available === "false";
  }
}

async function run(action) {
  if (busy) return;
  busy = true;
  updateControls();
  show("");
  try { await action(); }
  catch (error) {
    if (error.httpStatus === 401) location.replace("/login.html");
    else show(error.message, true);
  } finally {
    busy = false;
    updateControls();
  }
}

async function populateRooms() {
  const select = $("search-form").elements.spaceId;
  $("room-alert").hidden = true;
  select.disabled = true;
  try {
    const rooms = await loadRooms(input => m1("search_seats", input));
    select.replaceChildren(new Option(rooms.size ? "全部自习室" : "暂无可选自习室", ""));
    for (const [id, label] of rooms) select.add(new Option(label, id));
    select.disabled = !rooms.size;
  } catch (error) {
    if (error.httpStatus === 401) { location.replace("/login.html"); return; }
    select.replaceChildren(new Option("全部自习室", ""));
    $("room-alert").hidden = false;
  }
}

function values(form) {
  return Object.fromEntries(new FormData(form));
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function action(text, callback) {
  const button = element("button", text);
  button.type = "button";
  button.addEventListener("click", () => void run(callback));
  return button;
}

function searchCard(item, input) {
  const card = element("div", "", "card");
  const meta = element("div", "", "meta");
  meta.append(element("strong", item.space.name + " · " + item.seat.seatCode),
    element("span", item.space.location + " · " + (item.seat.socketTags.map(tag => sockets[tag]).join(" / ") || "无插座标记"), "muted"),
    element("span", item.available === false ? "不可预约：" + item.reason : item.reason, "muted"));
  const button = action("预约", async () => {
    const result = await reserve({ seatId: item.seat.seatId, startTime: input.startTime, endTime: input.endTime });
    if (result) {
      button.dataset.available = "false";
      await refreshHistory("预约成功：" + result.reservationId);
    }
  });
  button.dataset.booking = "";
  button.dataset.available = String(item.available === true);
  button.disabled = item.available !== true;
  card.append(meta, button);
  return card;
}

function historyCard(item) {
  const card = element("div", "", "card");
  const meta = element("div", "", "meta");
  meta.append(element("strong", item.seatId + " · " + labels[item.status]),
    element("span", formatCampusTime(item.startTime) + " — " + formatCampusTime(item.endTime), "muted"),
    element("span", "预约编号 " + item.reservationId, "muted"));
  if (item.checkInTime) meta.append(element("span", "签到时间 " + formatCampusTime(item.checkInTime), "muted"));
  const buttons = element("div", "", "toolbar");
  if (item.status === "RESERVED") buttons.append(action("去签到", () => {
    $("checkin-form").elements.reservationId.value = item.reservationId;
    $("checkin-form").elements.token.focus();
  }));
  buttons.append(action("再次预约", () => {
    rebookSeat = item.seatId;
    $("rebook-seat").textContent = item.seatId;
    $("rebook-form").reset();
    $("rebook-section").hidden = false;
    $("rebook-form").elements.startDate.focus();
  }));
  card.append(meta, buttons);
  return card;
}

function paged(fn, hostId, moreId, render, empty) {
  let input, cursor;
  // Invalidate old booking buttons, including a page still in flight, when filters change.
  const clear = () => {
    input = cursor = null;
    $(hostId).replaceChildren();
    $(moreId).hidden = true;
  };
  if (hostId === "search-results") {
    $("search-form").addEventListener("input", clear);
    $("search-form").addEventListener("reset", clear);
  }
  return async (nextInput, append = false) => {
    const host = $(hostId);
    const more = $(moreId);
    if (!append) {
      input = nextInput;
      cursor = null;
      host.replaceChildren();
      more.hidden = true;
    }
    const requested = input;
    const page = await m1(fn, { ...input, limit: 20, ...(append ? { cursor } : {}) });
    if (requested !== input) return;
    host.append(...page.items.map(item => render(item, input)));
    if (!host.childElementCount) host.textContent = empty;
    cursor = page.nextCursor;
    more.hidden = !cursor;
  };
}

const loadSearch = paged("search_seats", "search-results", "more-seats", searchCard, "没有符合条件的座位");
const loadHistory = paged("get_my_reservations", "history", "more-history", historyCard, "暂无预约记录");

function historyFilters() {
  const form = values($("history-form"));
  return { ...timeRange(form), ...(form.status ? { status: form.status } : {}) };
}

async function refreshHistory(confirmation) {
  try { await loadHistory(historyFilters()); }
  catch (error) {
    if (error.httpStatus === 401) throw error;
    show(confirmation + "。预约列表暂未刷新，可稍后重查。", true);
    return;
  }
  show(confirmation);
}

const unknown = error => error.httpStatus === null || error.httpStatus >= 500;

async function sendBooking() {
  let result;
  try { result = await m1("reserve_seat", pendingBooking); }
  catch (error) {
    if (!unknown(error) && error.httpStatus !== 401) {
      pendingBooking = null;
      sessionStorage.removeItem(pendingKey);
    }
    if (!unknown(error)) throw error;
    show("预约结果待确认，请使用原请求重试。", true);
    return null;
  }
  pendingBooking = null;
  sessionStorage.removeItem(pendingKey);
  return result;
}

async function reserve(body) {
  if (pendingBooking) return null;
  const attempt = { ...body, requestId: crypto.randomUUID() };
  sessionStorage.setItem(pendingKey, JSON.stringify(attempt));
  pendingBooking = attempt;
  return sendBooking();
}

async function checkIn(form) {
  const { reservationId, token } = values(form);
  const number = reservationId.trim(), code = token.trim();
  if (pendingCheckin && (pendingCheckin.reservationId !== number || pendingCheckin.token !== code)) {
    throw new Error("请使用原预约编号和动态码重试待确认的签到。");
  }
  if (!pendingCheckin) {
    const current = await m1("get_my_reservation", { reservationId: number });
    pendingCheckin = { reservationId: number, token: code, expectedVersion: current.version, requestId: crypto.randomUUID() };
  }
  let result;
  try { result = await m1("check_in", pendingCheckin); }
  catch (error) {
    if (unknown(error)) {
      show("签到结果待确认，请在当前页面用原动态码重试。", true);
      return;
    }
    pendingCheckin = null;
    throw error;
  }
  pendingCheckin = null;
  form.reset();
  await refreshHistory("签到成功：" + result.reservationId);
}

function onSubmit(id, action) {
  $(id).addEventListener("submit", event => {
    event.preventDefault();
    const form = event.currentTarget;
    void run(() => action(form));
  });
}

async function start() {
  if (!getCredential()) { location.replace("/login.html"); return; }
  const identity = await currentIdentity();
  $("admin-entry").hidden = !hasAdminAccess(identity);
  $("facilities-entry").hidden = !canOpenFacilities(identity);
  $("usage-entry").hidden = !canReadUsage(identity);
  pendingKey = "campusflow.m1.booking.pending." + identity.userId;
  pendingBooking = JSON.parse(sessionStorage.getItem(pendingKey) ?? "null");
  for (const id of ["search-form", "history-form", "rebook-form"]) setupTimeFields($(id));
  $("retry-rooms").addEventListener("click", populateRooms);
  onSubmit("search-form", form => {
    const raw = values(form);
    const input = timeRange(raw);
    for (const key of ["spaceId", "socketTag"]) if (raw[key]) input[key] = raw[key];
    return loadSearch(input);
  });
  onSubmit("checkin-form", checkIn);
  onSubmit("history-form", () => loadHistory(historyFilters()));
  onSubmit("rebook-form", async form => {
    const result = await reserve({ seatId: rebookSeat, ...timeRange(values(form), true) });
    if (!result) return;
    $("rebook-section").hidden = true;
    await refreshHistory("预约成功：" + result.reservationId);
  });
  $("retry-booking").addEventListener("click", () => void run(async () => {
    const result = await sendBooking();
    if (result) {
      $("rebook-section").hidden = true;
      await refreshHistory("预约成功：" + result.reservationId);
    }
  }));
  $("more-seats").addEventListener("click", () => void run(() => loadSearch(null, true)));
  $("more-history").addEventListener("click", () => void run(() => loadHistory(null, true)));
  $("refresh").addEventListener("click", () => void run(() => loadHistory(historyFilters())));
  $("history-form").addEventListener("reset", () => void run(() => loadHistory({})));
  await Promise.all([populateRooms(), run(() => loadHistory({}))]);
}

void start().catch(error => {
  if (error.httpStatus === 401) location.replace("/login.html");
  else show(error.message, true);
});
