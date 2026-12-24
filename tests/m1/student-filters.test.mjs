import { test } from "node:test";
import assert from "node:assert/strict";
import { hours, loadRooms, nextHour, timeRange } from "../../frontend/m1/student-filters.js";

test("从所有可见座位页提取自习室，同一教室去重，同名不同地点仍可选择", async () => {
  const requests = [];
  const room = (spaceId, location) => ({ space: { spaceId, name: "自习室", location } });
  const rooms = await loadRooms(async input => {
    requests.push(input);
    return input.cursor
      ? { items: [room("a", "一楼"), room("b", "二楼")], nextCursor: null }
      : { items: [room("a", "一楼")], nextCursor: "p2" };
  });
  assert.deepEqual(requests, [{ limit: 100 }, { limit: 100, cursor: "p2" }]);
  assert.deepEqual([...rooms], [["a", "自习室 · 一楼"], ["b", "自习室 · 二楼"]]);
});

test("自习室列表为空与加载失败分开处理", async () => {
  assert.equal((await loadRooms(async () => ({ items: [], nextCursor: null }))).size, 0);
  await assert.rejects(loadRooms(async () => { throw new Error("连接失败"); }), /连接失败/);
});

test("仅提供 24 个整点，跨年、闰日正确顺延", () => {
  assert.equal(hours.length, 24);
  assert.equal(new Set(hours).size, 24);
  for (const value of hours) assert.match(value, /^(?:[01]\d|2[0-3]):00$/);
  assert.deepEqual(nextHour("2026-12-31", "23:00"), { date: "2027-01-01", hour: "00:00" });
  assert.deepEqual(nextHour("2028-02-28", "23:00"), { date: "2028-02-29", hour: "00:00" });
});

const range = { startDate: "2027-01-01", startHour: "00:00", endDate: "2027-01-01", endHour: "03:00" };
test("按北京时间提交，查询可不限时段，再次预约必须完整", () => {
  assert.deepEqual(timeRange({}), {});
  assert.throws(() => timeRange({}, true));
  assert.deepEqual(timeRange(range), {
    startTime: "2026-12-31T16:00:00.000Z", endTime: "2026-12-31T19:00:00.000Z",
  });
});

test("拒绝非整点、部分填写和倒置时段", () => {
  for (const change of [{ startHour: "01:25" }, { endHour: "03:01" }, { startDate: "" },
    { endHour: "" }, { endHour: "00:00" }, { startHour: "04:00" }, { endHour: "24:00" }]) {
    assert.throws(() => timeRange({ ...range, ...change }));
  }
});
