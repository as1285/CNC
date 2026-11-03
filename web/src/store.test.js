import assert from "node:assert/strict";
import test from "node:test";

import { openStore, shouldStoreRx } from "./store.js";

test("周期状态不入库，报警保留", () => {
  assert.equal(shouldStoreRx("<Ready|MPos:1,2,3>"), false);
  assert.equal(shouldStoreRx("<Alarm:1|MPos:0,0,0>"), true);
  assert.equal(shouldStoreRx("$130=200"), true);
});

test("设备、收发、记录和快照会写进本机库", () => {
  const store = openStore(":memory:");
  const saved = store.saveDevice({ host: "172.16.7.181", port: 65002, password: "secret", label: "一号机" });
    assert.equal(saved.host, "172.16.7.181");
    store.saveDevice({ host: "172.16.7.181", port: 65002, password: "" });
    assert.equal(store.listDevices()[0].password, "secret");

    const session = store.beginSession("172.16.7.181", 65002);
    assert.ok(session > 0);
    store.addEvent({ host: "172.16.7.181", page: "peripheral", kind: "tx", text: "M05" });
    store.addRecord({
      host: "172.16.7.181",
      sn: "PA1",
      page: "peripheral",
      title: "进给倍率自动测试",
      result: "ok",
      detail: "完成",
      payload: { checksOk: 15 },
    });
    store.saveSnapshot({ host: "172.16.7.181", kind: "tool_coords", body: { 210: "1.5" } });
    store.endSession();

    assert.equal(store.listEvents({ host: "172.16.7.181" }).some((row) => row.text === "M05"), true);
    assert.equal(store.listRecords({ host: "172.16.7.181" })[0].payload.checksOk, 15);
    assert.equal(store.readSnapshot("172.16.7.181", "tool_coords").body["210"], "1.5");
    assert.equal(store.deleteDevice(saved.id), true);
    assert.equal(store.listDevices().length, 0);
});
