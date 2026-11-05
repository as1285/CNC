import assert from "node:assert/strict";
import test from "node:test";

import { openStore, shouldStoreRx, slimCloudDevices } from "./store.js";

test("周期状态不入库，报警保留", () => {
  assert.equal(shouldStoreRx("<Ready|MPos:1,2,3>"), false);
  assert.equal(shouldStoreRx("<Alarm:1|MPos:0,0,0>"), true);
  assert.equal(shouldStoreRx("$130=200"), true);
});

test("云端查询只保留版本，不保留影子原文", () => {
  const slim = slimCloudDevices([{
    sn: "PA1",
    thing_name: "thing-a",
    shadow_status: "ok",
    shadow_text: "{\"state\":{}}",
    software_rows: [{ name: "mainFirmwareVersion", label: "主控版本", value: "1.0.63" }],
    hardware_rows: [],
  }]);
  assert.equal(slim[0].versions[0].value, "1.0.63");
  assert.equal(JSON.stringify(slim).includes("shadow_text"), false);
});

test("设备、收发、记录和快照写入 MySQL", async (t) => {
  const store = openStore({
    host: process.env.CNC_MYSQL_HOST || "127.0.0.1",
    port: Number(process.env.CNC_MYSQL_PORT || 3306),
    user: process.env.CNC_MYSQL_USER || "root",
    password: process.env.CNC_MYSQL_PASSWORD || "",
    database: "cnc_screen_test",
  });
  try {
    await store.ready();
  } catch (err) {
    await store.close();
    t.skip(err.message);
    return;
  }
  const host = `test-${process.pid}.local`;
  try {
    const saved = await store.saveDevice({ host, port: 65002, password: "secret", label: "一号机" });
    assert.equal(saved.host, host);
    await store.saveDevice({ host, port: 65002, password: "" });
    const listed = await store.listDevices();
    assert.equal(listed.find((row) => row.host === host).password, "secret");

    const session = await store.beginSession(host, 65002);
    assert.ok(session > 0);
    await store.addEvent({ host, page: "peripheral", kind: "tx", text: "M05" });
    await store.addRecord({
      host,
      sn: "PA1",
      page: "peripheral",
      title: "进给倍率自动测试",
      result: "ok",
      detail: "完成",
      payload: { checksOk: 15 },
    });
    await store.saveSnapshot({ host, kind: "tool_coords", body: { 210: "1.5" } });
    await store.endSession();

    const events = await store.listEvents({ host });
    assert.equal(events.rows.some((row) => row.text === "M05"), true);
    assert.equal(events.total >= 1, true);
    const records = await store.listRecords({ host, limit: 10, offset: 0 });
    assert.equal(records.rows[0].payload.checksOk, 15);
    assert.equal(records.total, 1);
    assert.equal((await store.readSnapshot(host, "tool_coords")).body["210"], "1.5");
    assert.equal(await store.deleteDevice(saved.id), true);
    assert.equal((await store.listDevices()).some((row) => row.host === host), false);
  } finally {
    await store.close();
  }
});
