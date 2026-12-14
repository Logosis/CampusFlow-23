import { api, getCredential } from "../shared/auth.js";
import { currentIdentity } from "../shared/d-session.js";
import { canReadUsage } from "./admin-access.js";
import { campusToUtc, formatCampusTime } from "./campus-time.js";

const $ = id => document.getElementById(id);
const source = { M1: "个人预约", M2: "整室占用", M3: "整室维修" };
const statuses = { RESERVED: "待签到", CHECKED_IN: "已签到", ENDED: "已结束",
  CANCELLED_NO_SHOW: "未签到取消", CANCELLED_MAINTENANCE: "维修取消" };
let current, cursor, busy;

function errorMessage(error) {
  if (error.httpStatus === 401) location.replace("/login.html");
  else $("status").textContent = error.message;
}

function render({ reservations, limits, reservationCount, checkedInCount }) {
  $("totals").textContent = "预约 " + reservationCount + " 条 · 签到 " + checkedInCount + " 条";
  for (const item of reservations.items) {
    const row = $("reservations").insertRow();
    const period = formatCampusTime(item.startTime) + " — " + formatCampusTime(item.endTime);
    for (const value of [item.spaceId + " / " + item.seatId, item.reservationId, period,
      statuses[item.status], item.checkInTime ? formatCampusTime(item.checkInTime) : "—"]) {
      row.insertCell().textContent = value;
    }
  }
  $("limits").replaceChildren(...limits.map(item => {
    const row = document.createElement("li");
    const period = item.startTime ? " · " + formatCampusTime(item.startTime) + " — " + formatCampusTime(item.endTime) : "";
    row.textContent = source[item.source] + " · " + item.spaceId + (item.seatId ? " / " + item.seatId : "") + " · " + item.businessId + period;
    return row;
  }));
  if (!limits.length) $("limits").textContent = "该范围无有效限制。";
  cursor = reservations.nextCursor;
  $("more").hidden = !cursor;
  $("usage-result").hidden = false;
}

async function load(form) {
  if (busy) return;
  busy = true;
  $("more").disabled = true;
  $("status").textContent = "查询中…";
  try {
    if (form) {
      $("usage-result").hidden = true;
      $("reservations").replaceChildren();
      const raw = Object.fromEntries(new FormData(form));
      current = { startTime: campusToUtc(raw.startTime), endTime: campusToUtc(raw.endTime), limit: 20 };
      for (const key of ["spaceId", "seatId"]) if (raw[key].trim()) current[key] = raw[key].trim();
    }
    render(await api("m1", "get_usage", { ...current, ...(form ? {} : { cursor }) }));
    $("status").textContent = "";
  } catch (error) { errorMessage(error); }
  finally {
    $("more").disabled = false;
    busy = false;
  }
}

async function start() {
  if (!getCredential()) { location.replace("/login.html"); return; }
  if (!canReadUsage(await currentIdentity())) {
    $("status").textContent = "当前账号没有运营统计权限。";
    return;
  }
  $("usage-form").hidden = false;
  $("usage-form").addEventListener("submit", event => {
    event.preventDefault();
    void load(event.currentTarget);
  });
  $("more").addEventListener("click", () => void load());
}
void start().catch(errorMessage);
