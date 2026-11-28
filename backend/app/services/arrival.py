"""展品到场安排领域服务：批量导入、运输单/场次定位、卸货时段匹配、
调度回执与卸货凭据校验。

业务约束：
1. 导入的每一行都必须能唯一定位到一张运输单和一个布展场次；
2. 同一 (运输单, 场次) 只对应一个入场名额，重复导入只更新原名额，
   不会额外占用卸货时段；
3. 预计到场时间必须落在排期窗口内，并按时间窗匹配卸货时段；
   同时落在多个时段时标记歧义，不自动改派；
4. 只有运输单已确认、排期已确认且凭据有效的车辆才能办理卸货；
5. 每次导入都留存可重新打开的调度回执，时段占用按当前数据实时重算。
"""
from __future__ import annotations

import copy
import csv
import io
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

RESULT_LABELS = {
    "ok": "已登记",
    "ambiguous_slot": "时段歧义",
    "missing_transport": "缺少运输单",
    "ambiguous_transport": "运输单不唯一",
    "missing_schedule": "缺少布展场次",
    "ambiguous_schedule": "布展场次不唯一",
    "missing_transport_confirmation": "缺少运输单确认记录",
    "missing_schedule_confirmation": "缺少排期确认记录",
    "out_of_window": "超出布展排期窗口",
    "no_slot": "无可卸货时段",
    "slot_full": "时段已满",
    "invalid_time": "时间格式错误",
    "duplicate_row": "文件内重复行",
}

TIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d",
)


def _pick(row: dict[str, Any], *names: str) -> str:
    for name in names:
        if name in row and str(row.get(name) or "").strip():
            return str(row[name]).strip()
    return ""


def _parse_dt(text: str) -> datetime | None:
    value = str(text or "").strip()
    if not value:
        return None
    for fmt in TIME_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def _schedule_window(schedule: dict[str, Any]) -> tuple[datetime, datetime] | None:
    start = _parse_dt(str(schedule.get("布展起始", "")))
    end = _parse_dt(str(schedule.get("撤展截止", "")))
    if start is None or end is None:
        return None
    # 只有日期时，结束日按当日 23:59:59 计算，保证当天进场不被误判。
    if end.hour == 0 and end.minute == 0 and end.second == 0:
        end = end.replace(hour=23, minute=59, second=59)
    return start, end


def _slot_window(slot: dict[str, Any]) -> tuple[datetime, datetime] | None:
    start = _parse_dt(str(slot.get("开始时间", "")))
    end = _parse_dt(str(slot.get("结束时间", "")))
    if start is None or end is None:
        return None
    return start, end


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _slot_codes_for(schedule_id: int, moment: datetime) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    for slot in store.rows("_unload_slot"):
        if _int(slot.get("schedule_id")) != schedule_id:
            continue
        window = _slot_window(slot)
        if window and window[0] <= moment <= window[1]:
            matched.append(slot)
    return sorted(matched, key=lambda s: str(s.get("开始时间", "")))


def _reservation_rows() -> list[dict[str, Any]]:
    """仍占据时段的到场记录：已绑定时段、未撤销，凭据有效或待确认。"""
    rows: list[dict[str, Any]] = []
    for row in store.rows("arrival"):
        if not str(row.get("卸货时段", "")).strip():
            continue
        if row.get("status") == "已撤销":
            continue
        if row.get("凭据状态") not in ("有效", "待确认"):
            continue
        rows.append(row)
    return rows


def _slot_details() -> dict[str, dict[str, Any]]:
    """按当前数据实时计算每个卸货时段的占用，无效凭据不计入占用。"""
    reservations = _reservation_rows()
    details: dict[str, dict[str, Any]] = {}
    for slot in sorted(store.rows("_unload_slot"), key=lambda s: str(s.get("开始时间", ""))):
        code = str(slot.get("时段编号", ""))
        vehicles: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in reservations:
            if str(row.get("卸货时段", "")) != code:
                continue
            transport_key = str(row.get("_transport_id") or row.get("运输单号") or row.get("id"))
            if transport_key in seen:
                continue
            seen.add(transport_key)
            vehicles.append({
                "arrival_id": row.get("id"),
                "运输单号": row.get("运输单号", ""),
                "车牌号": row.get("车牌号", ""),
                "名额编号": row.get("名额编号", ""),
                "凭据编号": row.get("凭据编号", ""),
                "凭据状态": row.get("凭据状态", ""),
                "status": row.get("status", ""),
            })
        capacity = _int(slot.get("容量"), 0)
        valid = sum(1 for v in vehicles if v["凭据状态"] == "有效")
        pending = sum(1 for v in vehicles if v["凭据状态"] == "待确认")
        details[code] = {
            "时段编号": code,
            "布展场次": slot.get("布展场次", ""),
            "schedule_id": slot.get("schedule_id"),
            "开始时间": slot.get("开始时间", ""),
            "结束时间": slot.get("结束时间", ""),
            "容量": capacity,
            "占用车次": len(vehicles),
            "有效车次": valid,
            "待确认车次": pending,
            "剩余": max(capacity - len(vehicles), 0) if capacity else 0,
            "超员": bool(capacity and len(vehicles) > capacity),
            "车辆": vehicles,
        }
    return details


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if not str(key).startswith("_")}


def _credential_list(status: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for row in store.rows("arrival"):
        if row.get("凭据状态") != status or row.get("status") == "已撤销":
            continue
        results.append({
            "arrival_id": row.get("id"),
            "名额编号": row.get("名额编号", ""),
            "运输单号": row.get("运输单号", ""),
            "布展场次": row.get("布展场次", ""),
            "卸货时段": row.get("卸货时段", ""),
            "凭据编号": row.get("凭据编号", ""),
            "凭据状态": status,
            "status": row.get("status", ""),
            "原因": row.get("_invalid_reason", "") or row.get("备注说明", ""),
        })
    return results


def _find_transport(transport_no: str) -> list[dict[str, Any]]:
    if not transport_no:
        return []
    return [
        row for row in store.rows("transport")
        if str(row.get("登记编号", "")).strip() == transport_no
        or (transport_no.isdigit() and _int(row.get("id")) == _int(transport_no))
    ]


def _find_schedules(session: str) -> list[dict[str, Any]]:
    """按布展场次定位排期；兼容登记编号和排期 id。"""
    if not session:
        return []
    exact = [
        row for row in store.rows("schedule")
        if str(row.get("布展场次", "")).strip() == session
    ]
    if exact:
        return exact
    by_code = [
        row for row in store.rows("schedule")
        if str(row.get("登记编号", "")).strip() == session
        or (session.isdigit() and _int(row.get("id")) == _int(session))
    ]
    if by_code:
        return by_code
    # 最后按活动名称兜底；同名多场次时交给调用方结合到场时间消歧。
    return [
        row for row in store.rows("schedule")
        if str(row.get("活动名称", "")).strip() == session
    ]


def _resolve_schedule(session: str, moment: datetime | None) -> list[dict[str, Any]]:
    """定位布展场次；同名多场次时用预计到场时间落在哪个排期窗口消歧。"""
    matches = _find_schedules(session)
    if len(matches) <= 1 or moment is None:
        return matches
    in_window = []
    for schedule in matches:
        window = _schedule_window(schedule)
        if window and window[0] <= moment <= window[1]:
            in_window.append(schedule)
    return in_window if len(in_window) == 1 else matches


def _find_arrival(transport_id: int, schedule_id: int) -> dict[str, Any] | None:
    for row in store.rows("arrival"):
        if _int(row.get("_transport_id")) == transport_id and _int(row.get("_schedule_id")) == schedule_id:
            return row
    return None


def _existing_slot_codes(arrival: dict[str, Any] | None) -> list[str]:
    if not arrival:
        return []
    code = str(arrival.get("卸货时段", "")).strip()
    return [code] if code else []


def _next_number(module: str, prefix: str, field: str) -> str:
    max_no = 0
    for row in store.rows(module):
        text = str(row.get(field, ""))
        if text.upper().startswith(prefix):
            try:
                max_no = max(max_no, int(text[len(prefix):].lstrip("-")))
            except ValueError:
                continue
    return f"{prefix}-{max_no + 1:04d}"


def _apply_row(raw: dict[str, Any], row_no: int, batch_id: int,
               seen: dict[tuple[int, int], int]) -> dict[str, Any]:
    transport_no = _pick(raw, "运输单号", "运输单编号", "登记编号")
    session = _pick(raw, "布展场次", "场次")
    time_text = _pick(raw, "预计到场时间", "预计到达", "到场时间")
    plate = _pick(raw, "车牌号", "车牌", "车辆牌号")
    operator = _pick(raw, "负责人", "值班员")
    specified_slot = _pick(raw, "卸货时段", "时段编号", "指定时段")

    messages: list[str] = []
    missing_records: list[str] = []

    result: dict[str, Any] = {
        "row_no": row_no,
        "运输单号": transport_no,
        "布展场次": session,
        "预计到场时间": time_text,
        "车牌号": plate,
        "负责人": operator,
        "指定卸货时段": specified_slot,
        "result": "",
        "result_label": "",
        "action": "rejected",
        "transport_id": None,
        "transport_status": "",
        "schedule_id": None,
        "schedule_status": "",
        "arrival_id": None,
        "名额编号": "",
        "凭据编号": "",
        "凭据状态": "",
        "status": "",
        "slot_codes": [],
        "candidate_slot_codes": [],
        "missing_records": missing_records,
        "messages": messages,
    }

    def finish(code: str, arrival: dict[str, Any] | None = None, action: str = "rejected") -> dict[str, Any]:
        result["result"] = code
        result["result_label"] = RESULT_LABELS.get(code, code)
        result["action"] = action
        if arrival is not None:
            result.update({
                "arrival_id": arrival.get("id"),
                "名额编号": arrival.get("名额编号", ""),
                "凭据编号": arrival.get("凭据编号", ""),
                "凭据状态": arrival.get("凭据状态", ""),
                "status": arrival.get("status", ""),
                "slot_codes": _existing_slot_codes(arrival),
                "candidate_slot_codes": list(result["candidate_slot_codes"]),
            })
        return result

    # ---- 行内必填 ----
    if not transport_no:
        missing_records.append("运输单号")
        messages.append("行内缺少运输单号，无法定位运输单")
        return finish("missing_transport")
    if not session:
        missing_records.append("布展场次")
        messages.append("行内缺少布展场次，无法匹配排期")
        return finish("missing_schedule")

    transports = _find_transport(transport_no)
    if not transports:
        missing_records.append(f"运输单（登记编号 {transport_no}）")
        messages.append(f"找不到登记编号为 {transport_no} 的运输单")
        return finish("missing_transport")
    if len(transports) > 1:
        messages.append(f"登记编号 {transport_no} 命中 {len(transports)} 张运输单，无法唯一确定")
        return finish("ambiguous_transport")
    transport = transports[0]
    transport_id = _int(transport.get("id"))
    result["transport_id"] = transport_id
    result["transport_status"] = str(transport.get("status", ""))

    moment = _parse_dt(time_text)
    schedules = _resolve_schedule(session, moment)
    if not schedules:
        missing_records.append(f"布展场次（{session}）对应的排期计划")
        messages.append(f"布展场次 {session} 未在布展排期中登记")
        return finish("missing_schedule")
    if len(schedules) > 1:
        messages.append(f"布展场次 {session} 命中 {len(schedules)} 条排期，无法唯一确定")
        return finish("ambiguous_schedule")
    schedule = schedules[0]
    schedule_id = _int(schedule.get("id"))
    result["schedule_id"] = schedule_id
    result["schedule_status"] = str(schedule.get("status", ""))

    if moment is None:
        missing_records.append(f"预计到场时间（{time_text or '空'}）")
        messages.append("预计到场时间无法解析，请使用 YYYY-MM-DD HH:MM")
        return finish("invalid_time")

    # ---- 文件内重复行：同一运输单 + 场次只处理第一行 ----
    key = (transport_id, schedule_id)
    if key in seen:
        result["candidate_slot_codes"] = [
            str(s.get("时段编号", "")) for s in _slot_codes_for(schedule_id, moment)
        ]
        messages.append(f"与第 {seen[key]} 行定位到同一运输单和场次，按重复行跳过，不重复占用时段")
        return finish("duplicate_row")

    existing = _find_arrival(transport_id, schedule_id)
    seen[key] = row_no

    # ---- 排期窗口 ----
    window = _schedule_window(schedule)
    within_window = bool(window and window[0] <= moment <= window[1])

    candidates = _slot_codes_for(schedule_id, moment)
    candidate_codes = [str(s.get("时段编号", "")) for s in candidates]
    result["candidate_slot_codes"] = candidate_codes

    schedule_confirmed = schedule.get("status") == "已确认"
    transport_confirmed = transport.get("status") == "已确认"

    if not transport_confirmed:
        missing_records.append(
            f"运输单确认记录（{transport_no} 当前状态：{transport.get('status', '未知')}）"
        )
    if not schedule_confirmed:
        missing_records.append(
            f"布展排期确认记录（场次 {session} 当前状态：{schedule.get('status', '未知')}）"
        )

    desired_slot = ""
    credential = "有效"
    invalid_reason = ""
    outcome = "ok"

    if not transport_confirmed or not schedule_confirmed:
        outcome = "missing_transport_confirmation" if not transport_confirmed else "missing_schedule_confirmation"
        credential = "无效"
        invalid_reason = "；".join(missing_records)
        messages.append("运输单或排期尚未确认，无法生成有效卸货凭据，请补齐记录后重传原表")
    elif not within_window:
        outcome = "out_of_window"
        credential = "无效"
        invalid_reason = (
            f"预计到场时间 {time_text} 超出布展排期窗口 "
            f"{schedule.get('布展起始', '')} 至 {schedule.get('撤展截止', '')}"
        )
        messages.append(invalid_reason)
    elif specified_slot and specified_slot not in candidate_codes:
        outcome = "ambiguous_slot" if len(candidate_codes) > 1 else "no_slot"
        credential = "无效"
        invalid_reason = (
            f"指定卸货时段 {specified_slot} 与预计到场时间 {time_text} 的候选时段"
            f"（{'、'.join(candidate_codes) or '无'}）不一致"
        )
        messages.append(invalid_reason)
    elif specified_slot:
        # 现场明确指定唯一时段，优先于自动匹配，保证同一时段车次与人工调度一致。
        desired_slot = specified_slot
        messages.append(f"按指定卸货时段 {desired_slot} 登记")
    elif not candidates:
        outcome = "no_slot"
        credential = "无效"
        invalid_reason = f"预计到场时间 {time_text} 没有落在任何可卸货时段"
        messages.append(invalid_reason)
    elif len(candidates) == 1:
        desired_slot = candidate_codes[0]
    else:
        outcome = "ambiguous_slot"
        previous = _existing_slot_codes(existing)
        retained = [code for code in previous if code in candidate_codes]
        if retained:
            desired_slot = retained[0]
            credential = "待确认"
            invalid_reason = (
                f"预计到场时间 {time_text} 同时落在 {len(candidates)} 个可卸货时段"
                f"（{'、'.join(candidate_codes)}），保留原名额时段 {desired_slot}，需现场确认唯一时段"
            )
            messages.append(invalid_reason)
        else:
            credential = "无效"
            invalid_reason = (
                f"预计到场时间 {time_text} 同时落在 {len(candidates)} 个可卸货时段"
                f"（{'、'.join(candidate_codes)}），且没有既有名额可保留，需现场指定唯一时段"
            )
            messages.append(invalid_reason)

    # ---- 被拒绝或待确认时保留原名额时段用于回执追溯；无效凭据不计入占用 ----
    if credential != "有效" and not desired_slot and existing is not None:
        desired_slot = str(existing.get("卸货时段", "")).strip()

    # ---- 容量校验（排除当前记录自身） ----
    if desired_slot:
        details = _slot_details()
        current = details.get(desired_slot, {})
        capacity = _int(current.get("容量"), 0)
        occupied = _int(current.get("占用车次"), 0)
        if existing is not None and str(existing.get("卸货时段", "")) == desired_slot:
            occupied = max(occupied - 1, 0)
        if capacity and occupied >= capacity:
            outcome = "slot_full"
            credential = "无效"
            invalid_reason = f"卸货时段 {desired_slot} 已满（容量 {capacity}）"
            desired_slot = ""
            messages.append(invalid_reason)

    if outcome == "ok":
        messages.append(
            f"定位运输单 {transport_no} / 场次 {session}，匹配卸货时段 {desired_slot}"
        )

    # ---- 写入/更新名额 ----
    before = copy.deepcopy(existing) if existing else None
    action = "created"
    if existing is None:
        entry = {
            "id": store.next_id("arrival"),
            "status": "待卸货" if credential == "有效" else "待核验",
            "pending": credential != "有效",
            "abnormal": credential == "无效",
            "运输单号": transport_no,
            "布展场次": session,
            "预计到场时间": time_text,
            "卸货时段": desired_slot,
            "名额编号": _next_number("arrival", "ARRV", "名额编号"),
            "车牌号": plate,
            "凭据编号": _next_number("arrival", "UNLD", "凭据编号"),
            "凭据状态": credential,
            "登记来源": "导入",
            "导入批次": str(batch_id),
            "负责人": operator or str(schedule.get("负责人", "")),
            "备注说明": "导入到场安排",
            "_transport_id": transport_id,
            "_schedule_id": schedule_id,
            "_candidate_slots": candidate_codes,
            "_invalid_reason": invalid_reason,
        }
        store.rows("arrival").append(entry)
    else:
        entry = existing
        unchanged = (
            str(entry.get("预计到场时间", "")) == time_text
            and str(entry.get("卸货时段", "")) == desired_slot
            and str(entry.get("凭据状态", "")) == credential
            and (entry.get("车牌号", "") in ("", plate) or plate == "")
        )
        entry["运输单号"] = transport_no
        entry["布展场次"] = session
        entry["预计到场时间"] = time_text
        entry["卸货时段"] = desired_slot
        if plate:
            entry["车牌号"] = plate
        entry["凭据状态"] = credential
        entry["导入批次"] = str(batch_id)
        entry["登记来源"] = entry.get("登记来源") or "导入"
        if operator:
            entry["负责人"] = operator
        entry["_transport_id"] = transport_id
        entry["_schedule_id"] = schedule_id
        entry["_candidate_slots"] = candidate_codes
        entry["_invalid_reason"] = invalid_reason
        if entry.get("status") == "已卸货" and credential == "有效":
            # 已办理卸货的记录不因重传而回退状态。
            entry["pending"] = False
            entry["abnormal"] = False
        else:
            entry["status"] = "待卸货" if credential == "有效" else "待核验"
            entry["pending"] = credential != "有效"
            entry["abnormal"] = credential == "无效"
        action = "unchanged" if unchanged else "updated"

    store.event_log.record(
        module="arrival",
        entry_id=entry["id"],
        action="导入到场安排",
        before=before,
        after=copy.deepcopy(entry),
        extra={
            "batch_id": batch_id,
            "row_no": row_no,
            "result": outcome,
            "transport_id": transport_id,
            "schedule_id": schedule_id,
            "candidate_slots": candidate_codes,
        },
    )

    result["candidate_slot_codes"] = candidate_codes
    return finish(outcome, entry, action)


class ArrivalService(BaseModuleService):
    MODULE = "arrival"
    ENTITY = "到场安排"
    OPERATION_TERM = "办理卸货"
    LIST_FIELDS = [
        "运输单号", "布展场次", "预计到场时间", "卸货时段", "名额编号",
        "车牌号", "凭据编号", "凭据状态", "登记来源", "导入批次", "负责人", "备注说明",
    ]
    REQUIRED_FIELDS = ["运输单号", "布展场次", "预计到场时间"]
    STATUS_ORDER = ["待核验", "待卸货", "已卸货", "已撤销"]
    ACTION_RULES = {"办理卸货": "已卸货", "撤销名额": "已撤销"}
    NEGATIVE_ACTIONS = []
    RELATED_MODULES = ["transport", "schedule"]

    # ---------- 通用接口 ----------

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        items, total = super().list_entries(**kwargs)
        return [_public(row) for row in items], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        row = store.find(self.MODULE, entry_id)
        return _public(row) if row is not None else None

    def validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        transport_no = _pick(values, "运输单号", "运输单编号", "登记编号")
        session = _pick(values, "布展场次", "场次")
        time_text = _pick(values, "预计到场时间", "预计到达", "到场时间")

        transports = _find_transport(transport_no)
        if not transports:
            errors.append(f"运输单 {transport_no or '（空）'} 不存在，请先登记运输单")
        elif len(transports) > 1:
            errors.append(f"运输单 {transport_no} 命中多张记录，无法唯一确定")
        else:
            transport = transports[0]
            if transport.get("status") != "已确认":
                errors.append(
                    f"运输单 {transport_no} 当前状态为 {transport.get('status', '未知')}，"
                    "缺少运输单确认记录"
                )

        moment = _parse_dt(time_text)
        schedules = _resolve_schedule(session, moment)
        if not schedules:
            errors.append(f"布展场次 {session or '（空）'} 未在布展排期中登记")
        elif len(schedules) > 1:
            errors.append(f"布展场次 {session} 命中多条排期，无法唯一确定")
        else:
            schedule = schedules[0]
            if schedule.get("status") != "已确认":
                errors.append(
                    f"布展场次 {session} 的排期当前状态为 {schedule.get('status', '未知')}，"
                    "缺少排期确认记录"
                )
            if moment is None:
                errors.append("预计到场时间格式不正确，请使用 YYYY-MM-DD HH:MM")
            else:
                window = _schedule_window(schedule)
                if window and not (window[0] <= moment <= window[1]):
                    errors.append(
                        f"预计到场时间 {time_text} 超出布展排期窗口 "
                        f"{schedule.get('布展起始', '')} 至 {schedule.get('撤展截止', '')}"
                    )
            if transports and len(transports) == 1:
                existing = _find_arrival(_int(transports[0].get("id")), _int(schedule.get("id")))
                if existing is not None:
                    errors.append(
                        f"运输单 {transport_no} 在布展场次 {session} 下已有入场名额"
                        f"（{existing.get('名额编号', '')}），请通过导入更正或撤销原名额"
                    )
        return errors

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        errors = self.validate_entry(values)
        if errors:
            return None, errors

        # 手工登记复用导入的行处理逻辑：先占一个批次号，便于追溯。
        batch_id = store.next_id("_import_batch")
        result = _apply_row(values, 1, batch_id, {})
        if result["result"] not in ("ok", "ambiguous_slot"):
            return None, result["messages"] or [result["result_label"]]
        entry = store.find("arrival", int(result["arrival_id"]))
        return _public(entry) if entry else None, []

    def validate_action(self, entry_id: int, action: str) -> tuple[bool, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return False, "到场安排不存在"
        if action == "办理卸货":
            return self._unload_gate(entry)
        return True, ""

    def _unload_gate(self, entry: dict[str, Any]) -> tuple[bool, str]:
        if entry.get("status") == "已撤销":
            return False, "该到场名额已撤销，不能办理卸货"
        if entry.get("凭据状态") != "有效":
            reason = entry.get("_invalid_reason") or entry.get("备注说明") or "凭据状态异常"
            return False, f"卸货凭据无效（{entry.get('凭据状态', '未知')}）：{reason}"

        slot_code = str(entry.get("卸货时段", "")).strip()
        if not slot_code:
            return False, "未绑定唯一卸货时段，不能办理卸货"

        schedule = store.find("schedule", _int(entry.get("_schedule_id")))
        if schedule is None:
            return False, "到场安排关联的布展排期不存在"
        if schedule.get("status") != "已确认":
            return False, (
                f"布展场次 {entry.get('布展场次', '')} 的排期未确认"
                f"（当前 {schedule.get('status', '未知')}），不能办理卸货"
            )

        transport = store.find("transport", _int(entry.get("_transport_id")))
        if transport is None:
            return False, "到场安排关联的运输单不存在"
        if transport.get("status") != "已确认":
            return False, (
                f"运输单 {entry.get('运输单号', '')} 未确认"
                f"（当前 {transport.get('status', '未知')}），不能办理卸货"
            )

        moment = _parse_dt(str(entry.get("预计到场时间", "")))
        window = _schedule_window(schedule)
        if moment is None or window is None or not (window[0] <= moment <= window[1]):
            return False, "预计到场时间不在布展排期窗口内，不能办理卸货"

        candidates = [str(s.get("时段编号", "")) for s in _slot_codes_for(_int(schedule.get("id")), moment)]
        if len(candidates) != 1:
            return False, (
                f"预计到场时间落在 {len(candidates)} 个可卸货时段"
                f"（{'、'.join(candidates) or '无'}），需先确认唯一时段"
            )
        if candidates[0] != slot_code:
            return False, f"凭据绑定时段 {slot_code} 与当前可卸货时段 {candidates[0]} 不一致"

        details = _slot_details().get(slot_code, {})
        occupied = _int(details.get("占用车次"), 0)
        capacity = _int(details.get("容量"), 0)
        if capacity and occupied > capacity:
            return False, f"卸货时段 {slot_code} 已超员（{occupied}/{capacity}）"
        return True, ""

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action != "办理卸货":
            return super().run_action(entry_id, action)
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        allowed, reason = self.validate_action(entry_id, action)
        if not allowed:
            return None, reason
        before = copy.deepcopy(entry)
        entry["status"] = "已卸货"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["卸货时间"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        store.event_log.record(
            module=self.MODULE,
            entry_id=entry_id,
            action=action,
            before=before,
            after=copy.deepcopy(entry),
            extra={"slot_code": entry.get("卸货时段", ""), "transport_id": entry.get("_transport_id")},
        )
        return _public(entry), "已办理卸货"

    # ---------- 导入与回执 ----------

    def import_rows(self, rows: list[dict[str, Any]], source_name: str = "",
                    operator: str = "") -> dict[str, Any]:
        batch_id = store.next_id("_import_batch")
        seen: dict[tuple[int, int], int] = {}
        results: list[dict[str, Any]] = []
        for index, raw in enumerate(rows, start=1):
            if not isinstance(raw, dict):
                raw = {}
            row = _apply_row(raw, index, batch_id, seen)
            if operator and not row.get("负责人"):
                row["负责人"] = operator
            results.append(row)

        summary = {
            "总行数": len(results),
            "新建": sum(1 for r in results if r["action"] == "created"),
            "更新": sum(1 for r in results if r["action"] == "updated"),
            "未变化": sum(1 for r in results if r["action"] == "unchanged"),
            "拒绝": sum(1 for r in results if r["action"] == "rejected"),
            "时段歧义": sum(1 for r in results if r["result"] == "ambiguous_slot"),
            "缺失记录": sum(1 for r in results if r["missing_records"]),
            "无效凭据": sum(1 for r in results if r["凭据状态"] == "无效"),
            "待确认凭据": sum(1 for r in results if r["凭据状态"] == "待确认"),
        }
        receipt = {
            "batch_id": batch_id,
            "source_name": source_name or f"batch-{batch_id}",
            "operator": operator,
            "imported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "total_rows": len(results),
            "summary": summary,
            "rows": results,
        }
        store.rows("_import_batch").append({
            "id": batch_id,
            "source_name": receipt["source_name"],
            "operator": operator,
            "imported_at": receipt["imported_at"],
            "total_rows": len(results),
            "summary": summary,
            "receipt": copy.deepcopy(receipt),
        })
        return self.get_receipt(batch_id) or receipt

    def list_imports(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for batch in sorted(store.rows("_import_batch"), key=lambda b: _int(b.get("id")), reverse=True):
            items.append({
                "batch_id": batch.get("id"),
                "source_name": batch.get("source_name", ""),
                "operator": batch.get("operator", ""),
                "imported_at": batch.get("imported_at", ""),
                "total_rows": batch.get("total_rows", 0),
                "summary": batch.get("summary", {}),
            })
        return items

    def get_receipt(self, batch_id: int) -> dict[str, Any] | None:
        batch = store.find("_import_batch", batch_id)
        if batch is None:
            return None
        receipt = copy.deepcopy(batch["receipt"])
        details = _slot_details()
        for row in receipt.get("rows", []):
            row["slots"] = [details[code] for code in row.get("slot_codes", []) if code in details]
            row["candidate_slots"] = [
                details[code] for code in row.get("candidate_slot_codes", []) if code in details
            ]
            row["associated_slots"] = sorted(
                set(row.get("slot_codes", [])) | set(row.get("candidate_slot_codes", []))
            )
        receipt["slot_occupancy"] = sorted(
            details.values(), key=lambda item: str(item.get("开始时间", ""))
        )
        receipt["invalid_credentials"] = _credential_list("无效")
        receipt["pending_credentials"] = _credential_list("待确认")
        receipt["opened_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return receipt

    def board(self) -> dict[str, Any]:
        details = _slot_details()
        sessions: list[dict[str, Any]] = []
        for schedule in store.rows("schedule"):
            sessions.append({
                "schedule_id": schedule.get("id"),
                "布展场次": schedule.get("布展场次", ""),
                "活动名称": schedule.get("活动名称", ""),
                "布展起始": schedule.get("布展起始", ""),
                "撤展截止": schedule.get("撤展截止", ""),
                "status": schedule.get("status", ""),
                "slot_count": sum(
                    1 for slot in store.rows("_unload_slot")
                    if _int(slot.get("schedule_id")) == _int(schedule.get("id"))
                ),
            })
        arrivals = [_public(row) for row in store.rows("arrival")]
        invalid = _credential_list("无效")
        pending = _credential_list("待确认")
        return {
            "sessions": sessions,
            "slots": sorted(details.values(), key=lambda item: str(item.get("开始时间", ""))),
            "arrivals": arrivals,
            "invalid_credentials": invalid,
            "pending_credentials": pending,
            "summary": {
                "到场名额": len(arrivals),
                "有效凭据": sum(1 for row in arrivals if row.get("凭据状态") == "有效"),
                "无效凭据": len(invalid),
                "待确认凭据": len(pending),
                "已卸货": sum(1 for row in arrivals if row.get("status") == "已卸货"),
            },
        }

    def receipt_csv(self, batch_id: int) -> str | None:
        receipt = self.get_receipt(batch_id)
        if receipt is None:
            return None
        output = io.StringIO()
        output.write("﻿")
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(["展品到场安排调度回执"])
        writer.writerow(["批次编号", receipt["batch_id"]])
        writer.writerow(["来源文件", receipt["source_name"]])
        writer.writerow(["值班员", receipt["operator"]])
        writer.writerow(["导入时间", receipt["imported_at"]])
        writer.writerow(["打开时间", receipt["opened_at"]])
        writer.writerow([])
        writer.writerow(["一、逐行处理结果"])
        writer.writerow([
            "行号", "运输单号", "布展场次", "预计到场时间", "车牌号", "处理结果",
            "处理动作", "卸货时段", "关联时段", "候选时段", "名额编号", "凭据编号",
            "凭据状态", "当前状态", "缺失记录", "说明",
        ])
        for row in receipt["rows"]:
            writer.writerow([
                row.get("row_no"),
                row.get("运输单号", ""),
                row.get("布展场次", ""),
                row.get("预计到场时间", ""),
                row.get("车牌号", ""),
                row.get("result_label", ""),
                row.get("action", ""),
                "、".join(row.get("slot_codes", [])),
                "、".join(row.get("associated_slots", [])),
                "、".join(row.get("candidate_slot_codes", [])),
                row.get("名额编号", ""),
                row.get("凭据编号", ""),
                row.get("凭据状态", ""),
                row.get("status", ""),
                "；".join(row.get("missing_records", [])),
                "；".join(row.get("messages", [])),
            ])
        writer.writerow([])
        writer.writerow(["二、卸货时段占用（按当前实际数据）"])
        writer.writerow([
            "时段编号", "布展场次", "开始时间", "结束时间", "容量",
            "占用车次", "有效车次", "待确认车次", "剩余", "超员", "车次明细",
        ])
        for slot in receipt["slot_occupancy"]:
            writer.writerow([
                slot.get("时段编号", ""),
                slot.get("布展场次", ""),
                slot.get("开始时间", ""),
                slot.get("结束时间", ""),
                slot.get("容量", ""),
                slot.get("占用车次", 0),
                slot.get("有效车次", 0),
                slot.get("待确认车次", 0),
                slot.get("剩余", 0),
                "是" if slot.get("超员") else "否",
                "；".join(
                    f"{v.get('运输单号', '')}({v.get('车牌号', '') or '无车牌'})"
                    for v in slot.get("车辆", [])
                ),
            ])
        writer.writerow([])
        writer.writerow(["三、无效卸货凭据"])
        writer.writerow(["名额编号", "运输单号", "布展场次", "卸货时段", "凭据编号", "当前状态", "原因"])
        for item in receipt["invalid_credentials"]:
            writer.writerow([
                item.get("名额编号", ""), item.get("运输单号", ""), item.get("布展场次", ""),
                item.get("卸货时段", ""), item.get("凭据编号", ""), item.get("status", ""),
                item.get("原因", ""),
            ])
        writer.writerow([])
        writer.writerow(["四、待确认卸货凭据"])
        writer.writerow(["名额编号", "运输单号", "布展场次", "卸货时段", "凭据编号", "当前状态", "原因"])
        for item in receipt["pending_credentials"]:
            writer.writerow([
                item.get("名额编号", ""), item.get("运输单号", ""), item.get("布展场次", ""),
                item.get("卸货时段", ""), item.get("凭据编号", ""), item.get("status", ""),
                item.get("原因", ""),
            ])
        return output.getvalue()


arrival_service = ArrivalService()
