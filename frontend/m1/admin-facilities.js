import { api } from "../shared/auth.js";
import { campusToUtc } from "./campus-time.js";

const $ = id => document.getElementById(id);
const query = (operation, fields = {}) => api("m1", "query_master", { operation, ...fields });
const campusOffset = 8 * 60 * 60 * 1000;

function localTime(value) {
  const date = new Date(Date.parse(value) + campusOffset);
  return date.toISOString().replace(/(?:\.0+)?Z$/, "");
}

function listButton(text, action) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = text;
  button.addEventListener("click", action);
  return button;
}

export function attachFacilities({ identity, run, status, mutate }) {
  let space, seat, opening;
  let spaceCursor, seatCursor;
  const spaceForm = $("space-form"), seatForm = $("seat-form");
  const spaceFields = spaceForm.elements, seatFields = seatForm.elements;

  function granted(code, room) {
    return identity.grants.some(({ permissionCode, scope }) =>
      permissionCode === code && (scope.type === "GLOBAL" ||
        (room && ((scope.type === "SPACE" && scope.id === room.spaceId) ||
          (scope.type === "DEPARTMENT" && scope.id === room.departmentId)))));
  }

  const anyGrant = code => identity.grants.some(grant => grant.permissionCode === code);
  const createRoom = identity.grants.some(({ permissionCode, scope }) =>
    permissionCode === "d.master.manage" && scope.type !== "SPACE");
  const manageRoom = () => granted("d.master.manage", space);
  const manageHours = () => granted("m1.opening.manage", space);
  const click = (id, action) => $(id).addEventListener("click", () => void run(action));
  const submit = (id, action) => $(id).addEventListener("submit", event => {
    event.preventDefault();
    void run(action);
  });

  function setSpaceOwner() {
    const department = spaceFields.namedItem("departmentId");
    $("space-department").hidden = spaceFields.namedItem("ownerKind").value !== "DEPARTMENT";
    department.required = !$("space-department").hidden;
  }

  function editSpace(room) {
    space = room;
    seat = opening = null;
    spaceForm.hidden = false;
    $("space-title").textContent = room ? room.name + " · " + room.spaceId : "登记新教室";
    const writable = room ? manageRoom() : createRoom;
    for (const name of ["name", "location", "ownerKind", "departmentId"]) {
      const field = spaceFields.namedItem(name);
      field.value = room?.[name] ?? (name === "ownerKind" ? "SCHOOL" : "");
      field.disabled = !writable;
    }
    for (const name of ["isStudyRoom", "enabled"]) {
      const field = spaceFields.namedItem(name);
      field.checked = room?.[name] ?? true;
      field.disabled = !writable;
    }
    setSpaceOwner();
    $("save-space").hidden = !writable;
    $("unregister-space").hidden = !room || !writable;
    $("space-tools").hidden = !room;
    $("new-seat").hidden = !manageRoom();
    $("load-opening").hidden = !granted("m1.opening.read", room);
    $("seat-list").replaceChildren();
    $("more-seats").hidden = seatForm.hidden = $("opening-form").hidden = true;
  }

  function editSeat(current) {
    seat = current;
    seatForm.hidden = false;
    $("seat-title").textContent = current ? current.seatCode + " · " + current.seatId : "登记新座位";
    seatFields.namedItem("seatCode").value = current?.seatCode ?? "";
    seatFields.namedItem("enabled").checked = current?.enabled ?? true;
    seatFields.namedItem("fixed").checked = current?.socketTags.includes("FIXED") ?? false;
    seatFields.namedItem("rail").checked = current?.socketTags.includes("RAIL") ?? false;
    for (const name of ["seatCode", "enabled", "fixed", "rail"]) seatFields.namedItem(name).disabled = !manageRoom();
    $("save-seat").hidden = !manageRoom();
    $("unregister-seat").hidden = !current || !manageRoom();
  }

  async function listSpaces(more = false) {
    const page = await query("LIST_SPACES", more ? { cursor: spaceCursor } : {});
    const host = $("space-list");
    if (!more) host.replaceChildren();
    for (const room of page.items) {
      const label = room.name + (room.enabled ? "" : "（停用）") + " · " + room.spaceId;
      host.append(listButton(label, () => void run(async () => {
        editSpace(await query("GET_SPACE", { spaceId: room.spaceId }));
        status("");
      })));
    }
    spaceCursor = page.nextCursor;
    $("more-spaces").hidden = !spaceCursor;
    status(host.childElementCount ? "" : "没有可管理的教室。");
  }

  async function listSeats(more = false) {
    const page = await query("LIST_SEATS", { spaceId: space.spaceId, ...(more ? { cursor: seatCursor } : {}) });
    const host = $("seat-list");
    if (!more) host.replaceChildren();
    for (const current of page.items) {
      const label = current.seatCode + (current.enabled ? "" : "（停用）");
      host.append(listButton(label, () => void run(async () => {
        editSeat(await query("GET_SEAT", { seatId: current.seatId }));
        status("");
      })));
    }
    seatCursor = page.nextCursor;
    $("more-seats").hidden = !seatCursor;
    status(host.childElementCount ? "" : "该教室还没有登记座位。");
  }

  async function loadDepartments() {
    const host = $("department-options");
    if (host.children.length) return;
    const departments = [];
    let cursor;
    do {
      const page = await query("LIST_DEPARTMENTS", { limit: 100, ...(cursor ? { cursor } : {}) });
      departments.push(...page.items);
      cursor = page.nextCursor;
    } while (cursor);
    host.replaceChildren(...departments.map(item => new Option(item.name, item.departmentId)));
  }

  function addRange(range) {
    const row = document.createElement("div");
    row.className = "row";
    for (const [key, caption] of [["startTime", "开始"], ["endTime", "结束"]]) {
      const field = document.createElement("input");
      field.type = "datetime-local";
      field.step = "any";
      field.required = true;
      field.disabled = !manageHours();
      if (range) field.value = localTime(range[key]);
      const label = document.createElement("label");
      label.append(caption, field);
      row.append(label);
    }
    if (manageHours()) row.append(listButton("移除此时段", () => row.remove()));
    $("opening-ranges").append(row);
  }

  $("facilities-panel").hidden = false;
  $("new-space").hidden = !createRoom;
  click("list-spaces", () => listSpaces());
  click("more-spaces", () => listSpaces(true));
  click("new-space", () => { editSpace(null); status(""); });
  spaceFields.namedItem("ownerKind").addEventListener("change", setSpaceOwner);
  spaceFields.namedItem("departmentId").addEventListener("focus", () => {
    if (anyGrant("d.master.manage")) void loadDepartments().catch(() => {
      // The identifier can still be entered when optional suggestions are unavailable.
    });
  });
  submit("space-form", () => {
    const value = name => spaceFields.namedItem(name).value;
    const ownerKind = value("ownerKind");
    const body = space ? { operation: "UPDATE_SPACE", spaceId: space.spaceId, expectedVersion: space.version }
      : { operation: "CREATE_SPACE" };
    return mutate("maintain_master", { ...body, name: value("name").trim(), location: value("location").trim(),
      ownerKind, departmentId: ownerKind === "SCHOOL" ? null : value("departmentId").trim(),
      enabled: spaceFields.namedItem("enabled").checked, isStudyRoom: spaceFields.namedItem("isStudyRoom").checked });
  });
  click("unregister-space", () => {
    if (!window.confirm("确定注销教室「" + space.name + "」？")) { status(""); return; }
    return mutate("maintain_master", { operation: "UNREGISTER_SPACE", spaceId: space.spaceId, expectedVersion: space.version });
  });
  click("list-seats", () => listSeats());
  click("more-seats", () => listSeats(true));
  click("new-seat", () => { editSeat(null); status(""); });
  submit("seat-form", () => {
    const body = seat ? { operation: "UPDATE_SEAT", seatId: seat.seatId, expectedVersion: seat.version }
      : { operation: "CREATE_SEAT", spaceId: space.spaceId };
    const socketTags = [];
    if (seatFields.namedItem("fixed").checked) socketTags.push("FIXED");
    if (seatFields.namedItem("rail").checked) socketTags.push("RAIL");
    return mutate("maintain_master", { ...body, socketTags,
      seatCode: seatFields.namedItem("seatCode").value, enabled: seatFields.namedItem("enabled").checked });
  });
  click("unregister-seat", () => {
    if (!window.confirm("确定注销座位「" + seat.seatCode + "」？")) { status(""); return; }
    return mutate("maintain_master", { operation: "UNREGISTER_SEAT", seatId: seat.seatId, expectedVersion: seat.version });
  });
  click("load-opening", async () => {
    opening = await api("m1", "get_opening_times", { spaceId: space.spaceId });
    $("opening-ranges").replaceChildren();
    opening.timeRanges.forEach(addRange);
    $("save-opening").hidden = $("add-opening").hidden = !manageHours();
    $("opening-form").hidden = false;
    status(opening.timeRanges.length ? "" : "没有配置开放时段。");
  });
  $("add-opening").addEventListener("click", () => addRange());
  submit("opening-form", () => {
    const timeRanges = [...$("opening-ranges").children].map(row => {
      const [start, end] = row.querySelectorAll("input");
      return { startTime: campusToUtc(start.value), endTime: campusToUtc(end.value) };
    });
    timeRanges.sort((a, b) => a.startTime.localeCompare(b.startTime));
    return mutate("set_opening_times", { spaceId: space.spaceId, timeRanges, expectedVersion: opening.version });
  });

  return {
    updateControls(busy, pending) {
      $("facilities-controls").disabled = busy;
      for (const id of ["save-space", "save-seat", "save-opening", "unregister-space", "unregister-seat"]) {
        $(id).disabled = pending;
      }
    },
    resetEditor(body) {
      if (body.timeRanges) {
        opening = null;
        $("opening-form").hidden = true;
      } else if (body.operation.endsWith("_SPACE")) {
        space = seat = opening = null;
        spaceForm.hidden = $("space-tools").hidden = true;
      } else {
        seat = null;
        seatForm.hidden = true;
      }
    },
  };
}
