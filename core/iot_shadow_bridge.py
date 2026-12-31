# -*- coding: utf-8 -*-
"""网页云端版本的本机入口。从 stdin 读一条 JSON，向 stdout 逐行写 JSON。"""

from __future__ import annotations

import json
import sys

from core.iot_shadow_query import (
    HARDWARE_VERSION_LABELS,
    SOFTWARE_VERSION_LABELS,
    CooldownError,
    DeviceQueryService,
    GatewayError,
    ThingRepository,
    load_config,
    load_expected_versions,
    save_expected_versions,
)


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def labels() -> dict:
    return {
        "software": [{"name": name, "label": label} for name, label in SOFTWARE_VERSION_LABELS.items()],
        "hardware": [{"name": name, "label": label} for name, label in HARDWARE_VERSION_LABELS.items()],
    }


def known_names() -> set[str]:
    return set(SOFTWARE_VERSION_LABELS) | set(HARDWARE_VERSION_LABELS)


def service() -> DeviceQueryService:
    config = load_config()
    from core.iot_shadow_query import AwsIotGateway

    return DeviceQueryService(config, ThingRepository(config.csv_path), AwsIotGateway(config))


def query_dict(result) -> dict:
    return {
        "status": result.status,
        "message": result.message,
        "sn": result.sn,
        "matched_count": result.matched_count,
        "devices": [device_dict(device) for device in result.devices],
    }


def device_dict(device) -> dict:
    return {
        "thing_name": device.thing_name,
        "sn": device.sn,
        "shadow_status": device.shadow_status,
        "status_text": device.status_text,
        "version_status": device.version_status,
        "error_text": device.error_text,
        "reported_at_text": device.reported_at_text,
        "software_rows": [row_dict(row) for row in device.software_rows],
        "hardware_rows": [row_dict(row) for row in device.hardware_rows],
        "shadow_text": device.shadow_text,
    }


def row_dict(row) -> dict:
    return {"name": row.name, "label": row.label, "value": row.value}


def batch_dict(result) -> dict:
    return {
        "status": result.status,
        "message": result.message,
        "prefix": result.prefix,
        "total": result.total,
        "checked": result.checked,
        "matched": result.matched,
        "matched_sns": list(result.matched_sns),
        "mismatched_sns": list(result.mismatched_sns),
        "failed_count": result.failed_count,
        "not_found_count": result.not_found_count,
        "detail_text": result.detail_text,
    }


def clean_expected(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    names = known_names()
    cleaned: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key)
        if name not in names:
            continue
        text = str(value).strip()
        if text:
            cleaned[name] = text[:64]
    return cleaned


def handle(req: dict) -> None:
    op = str(req.get("op") or "")
    if op == "meta":
        config = load_config()
        prefix, expected = load_expected_versions()
        emit({
            "event": "result",
            "ok": True,
            "result": {
                "labels": labels(),
                "prefix": prefix,
                "expected": expected,
                "csv_path": str(config.csv_path),
                "csv_ready": config.csv_path.is_file(),
            },
        })
        return
    if op == "save-expected":
        prefix = str(req.get("prefix") or "PA").strip() or "PA"
        path = save_expected_versions(prefix[:32], clean_expected(req.get("expected")))
        emit({"event": "result", "ok": True, "result": {"path": str(path)}})
        return
    if op == "query":
        emit({"event": "result", "ok": True, "result": query_dict(service().query_by_sn(str(req.get("sn") or "")))})
        return
    if op == "compare":
        prefix = str(req.get("prefix") or "").strip()
        expected = clean_expected(req.get("expected"))

        def on_progress(done: int, total: int) -> None:
            emit({"event": "progress", "done": done, "total": total, "status_text": "正在核对"})

        result = service().compare_by_sn_prefix(prefix, expected, on_progress=on_progress)
        emit({"event": "result", "ok": True, "result": batch_dict(result)})
        return
    if op == "refresh":

        def on_refresh(progress) -> None:
            emit({
                "event": "progress",
                "status": progress.status,
                "status_text": progress.status_text,
                "processed_pages": progress.processed_pages,
                "processed_devices": progress.processed_devices,
                "missing_sn_count": progress.missing_sn_count,
                "written_devices": progress.written_devices,
                "elapsed_seconds": round(progress.elapsed_seconds, 1),
                "csv_path": progress.csv_path,
            })

        try:
            progress = service().refresh_inventory(on_progress=on_refresh)
        except CooldownError as exc:
            emit({"event": "result", "ok": False, "message": str(exc)})
            return
        emit({
            "event": "result",
            "ok": True,
            "result": {
                "status": progress.status,
                "status_text": progress.status_text,
                "processed_devices": progress.processed_devices,
                "processed_pages": progress.processed_pages,
                "missing_sn_count": progress.missing_sn_count,
                "written_devices": progress.written_devices,
                "csv_path": progress.csv_path,
                "message": f"已写入 {progress.written_devices} 台，缺 SN {progress.missing_sn_count} 台",
            },
        })
        return
    emit({"event": "result", "ok": False, "message": "未知云端操作"})


def main() -> int:
    try:
        req = json.loads(sys.stdin.read() or "{}")
        if not isinstance(req, dict):
            raise ValueError("请求不是 JSON 对象")
        handle(req)
        return 0
    except GatewayError as exc:
        emit({"event": "result", "ok": False, "message": f"{exc.code}: {exc.message}"})
        return 1
    except (ValueError, CooldownError, OSError) as exc:
        emit({"event": "result", "ok": False, "message": str(exc)})
        return 1
    except Exception as exc:
        emit({"event": "result", "ok": False, "message": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
