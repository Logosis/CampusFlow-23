import { campusToUtc } from "./campus-time.js";

export const hours = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, "0") + ":00");

// Student searches apply department, permission and maintenance rules before pagination.
export async function loadRooms(search) {
  const rooms = new Map();
  let cursor;
  do {
    const page = await search({ limit: 100, ...(cursor ? { cursor } : {}) });
    for (const { space } of page.items) {
      rooms.set(space.spaceId, [space.name, space.location].filter(Boolean).join(" · "));
    }
    cursor = page.nextCursor;
  } while (cursor);
  return rooms;
}

export function timeRange({ startDate, startHour, endDate, endHour }, required = false) {
  if (!required && !startDate && !startHour && !endDate && !endHour) return {};
  if (!startDate || !endDate || !hours.includes(startHour) || !hours.includes(endHour)) {
    throw new Error("请选择完整的开始和结束日期及整点时间。");
  }
  const startTime = campusToUtc(startDate + "T" + startHour);
  const endTime = campusToUtc(endDate + "T" + endHour);
  if (Date.parse(startTime) >= Date.parse(endTime)) throw new Error("结束时间须晚于开始时间。");
  return { startTime, endTime };
}

// Advance the calendar fields themselves, independent of the browser's time zone.
export function nextHour(date, hour) {
  const next = new Date(date + "T" + hour + ":00Z");
  next.setUTCHours(next.getUTCHours() + 1);
  return { date: next.toISOString().slice(0, 10), hour: hours[next.getUTCHours()] };
}

export function setupTimeFields(form) {
  const { startDate, startHour, endDate, endHour } = form.elements;
  for (const select of [startHour, endHour]) {
    select.append(...hours.map(hour => new Option(hour, hour)));
  }
  function sync() {
    endDate.min = startDate.value;
    for (const option of endHour.options) {
      option.disabled = Boolean(option.value && startDate.value && startDate.value === endDate.value
        && option.value <= startHour.value);
    }
  }
  function suggestEnd() {
    if (startDate.value && startHour.value) {
      const next = nextHour(startDate.value, startHour.value);
      endDate.value = next.date;
      endHour.value = next.hour;
    }
    sync();
  }
  startDate.addEventListener("change", suggestEnd);
  startHour.addEventListener("change", suggestEnd);
  endDate.addEventListener("change", () => {
    sync();
    if (endHour.selectedOptions[0]?.disabled) endHour.value = "";
  });
  form.addEventListener("reset", () => queueMicrotask(sync));
  sync();
}
