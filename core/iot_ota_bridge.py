# -*- coding: utf-8 -*-
"""网页推送 OTA 的本机入口。从 stdin 读一条 JSON，向 stdout 写一行 JSON。"""

from __future__ import annotations

import json
import sys

from core.iot_ota_push import (
    CooldownError,
    OtaPushError,
    build_service,
    explain_error,
    load_ota_config,
    parse_sns,
    version_sections,
)


def emit(payload: dict) -> None:
    """网页端只把带 ``event`` 的一行当成结果，和云端版本入口一致。"""
    body = {"event": "result", **payload}
    sys.stdout.write(json.dumps(body, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def fail(exc: BaseException) -> None:
    code = exc.code if isinstance(exc, OtaPushError) else type(exc).__name__
    body = {
        "ok": False,
        "code": code,
        "message": explain_error(exc),
    }
    if isinstance(exc, CooldownError):
        body["remaining_seconds"] = exc.remaining_seconds
    if isinstance(exc, OtaPushError) and exc.details:
        body["details"] = exc.details
    emit(body)


def release_dict(release) -> dict:
    return {
        "group": release.group,
        "revision": release.revision,
        "versions": release.versions,
        "sections": version_sections(release.versions),
    }


def preflight_dict(result) -> dict:
    count = len(result.things)
    return {
        "sns": result.sns,
        "things": result.things,
        "group": result.group,
        "revision": result.revision,
        "versions": result.versions,
        "message": f"已检查 {len(result.sns)} 个 SN，对应 {count} 台设备，可以推送。",
    }


def result_dict(result) -> dict:
    return {
        "job_id": result.job_id,
        "job_arn": result.job_arn,
        "thing_names": result.thing_names,
        "group": result.group,
        "revision": result.revision,
        "message": f"任务已创建，目标设备 {len(result.thing_names)} 台。",
    }


def sns_of(payload: dict) -> list[str]:
    raw = payload.get("sns")
    if isinstance(raw, str):
        return parse_sns(raw)
    if isinstance(raw, list):
        return parse_sns("\n".join(str(item) for item in raw))
    raise OtaPushError("InvalidSns", "请输入 1 至 1000 个 SN")


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw or "{}")
    except json.JSONDecodeError:
        emit({"ok": False, "message": "请求不是 JSON"})
        return 1
    if not isinstance(payload, dict):
        emit({"ok": False, "message": "请求不是 JSON 对象"})
        return 1
    op = str(payload.get("op") or "")
    try:
        if op == "meta":
            config = load_ota_config()
            emit(
                {
                    "ok": True,
                    "result": {
                        "bucket": config.s3_bucket,
                        "prefix": config.release_prefix,
                        "profile": config.profile_name,
                    },
                }
            )
            return 0
        service = build_service()
        if op == "groups":
            emit({"ok": True, "result": service.list_groups(bool(payload.get("force")))})
        elif op == "release":
            emit({"ok": True, "result": release_dict(service.get_release(str(payload.get("group") or ""), bool(payload.get("force"))))})
        elif op == "check":
            emit({"ok": True, "result": preflight_dict(service.preflight(sns_of(payload), str(payload.get("group") or ""), str(payload.get("revision") or "")))})
        elif op == "push":
            things = payload.get("things") or []
            if not isinstance(things, list):
                raise OtaPushError("TargetsChanged", "CSV 对应设备已变更，请重新检查并确认")
            emit(
                {
                    "ok": True,
                    "result": result_dict(
                        service.push(
                            sns_of(payload),
                            str(payload.get("group") or ""),
                            str(payload.get("revision") or ""),
                            [str(item) for item in things],
                        )
                    ),
                }
            )
        else:
            emit({"ok": False, "message": "未知推送操作"})
            return 1
    except Exception as exc:
        fail(exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
