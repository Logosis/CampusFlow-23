export function campusToUtc(value) {
  return new Date(value + "+08:00").toISOString();
}

const campusClock = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", dateStyle: "short", timeStyle: "short", hourCycle: "h23",
});

export const formatCampusTime = value => campusClock.format(new Date(value));
