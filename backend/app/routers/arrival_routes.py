"""展品到场安排导入路由：批量导入、调度回执、时段占用看板与回执导出。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.schemas import ImportPayload
from app.services.arrival import arrival_service

arrival_router = APIRouter(prefix="/api/arrival", tags=["展品到场安排"])


@arrival_router.post("/import")
async def import_arrivals(request: Request) -> dict[str, Any]:
    """批量导入到场安排。

    支持 JSON：{"rows": [...], "source_name": "到场安排.xlsx", "operator": "王运营"}；
    也支持直接提交数组。CSV 文本可通过 {"csv": "运输单号,布展场次,...\\n..."} 传入。
    """
    content_type = request.headers.get("content-type", "")
    payload: ImportPayload
    if "application/json" in content_type:
        body = await request.json()
        if isinstance(body, list):
            payload = ImportPayload(rows=body)
        else:
            payload = ImportPayload(**body)
    else:
        raw = (await request.body()).decode("utf-8-sig")
        payload = ImportPayload(csv=raw)

    rows = payload.rows
    if payload.csv:
        rows = _parse_csv(payload.csv)
    if not rows:
        raise HTTPException(status_code=400, detail="导入内容为空，未提供任何到场行")

    return arrival_service.import_rows(
        rows, source_name=payload.source_name, operator=payload.operator)


@arrival_router.get("/imports")
def list_imports() -> dict[str, Any]:
    """历史导入批次（可重新打开任意一次回执）。"""
    items = arrival_service.list_imports()
    return {"items": items, "total": len(items)}


@arrival_router.get("/imports/{batch_id}")
def get_receipt(batch_id: int) -> dict[str, Any]:
    """重新打开导入回执：逐行结果 + 时段占用 + 无效凭据。"""
    receipt = arrival_service.get_receipt(batch_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"导入批次 {batch_id} 不存在")
    return receipt


@arrival_router.get("/imports/{batch_id}/export")
def export_receipt(batch_id: int) -> StreamingResponse:
    """导出调度回执（CSV）。"""
    text = arrival_service.receipt_csv(batch_id)
    if text is None:
        raise HTTPException(status_code=404, detail=f"导入批次 {batch_id} 不存在")
    return StreamingResponse(
        iter([text]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="arrival-receipt-{batch_id}.csv"'},
    )


@arrival_router.get("/board")
def board() -> dict[str, Any]:
    """现场调度看板：场次、时段占用、到场名额与无效凭据。"""
    return arrival_service.board()


def _parse_csv(text: str) -> list[dict[str, Any]]:
    """把 CSV 文本解析为行字典，首行是表头。"""
    import csv
    import io

    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames:
        return []
    rows: list[dict[str, Any]] = []
    for raw in reader:
        if not any(str(value or "").strip() for value in raw.values()):
            continue
        rows.append({str(k).strip(): (v.strip() if isinstance(v, str) else v)
                     for k, v in raw.items() if k is not None})
    return rows
