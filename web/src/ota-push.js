/**
 * 推送 OTA：本机 Python 列出发布分组并创建 AWS IoT 作业。
 */
import { runBridge } from "./cloud.js";

export function createOtaPush() {
  function call(op, payload = {}) {
    return runBridge({ op, ...payload }, null, {}, "core.iot_ota_bridge").then((event) => event.result);
  }

  return { call };
}
