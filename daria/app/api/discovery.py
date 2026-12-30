import asyncio
import os

from fastapi import APIRouter, HTTPException, BackgroundTasks
from app.models.device import ScanRequest, ScanStatus
from app.services.discovery import DiscoveryEngine
from app.core.db import get_clickhouse_client
from app import queue
import uuid

router = APIRouter()

# Для dev без worker-контейнера: DARIA_WORKER_INPROCESS=1 — сбор в процессе API (старое поведение)
INPROCESS = os.getenv("DARIA_WORKER_INPROCESS", "") == "1"
engine = DiscoveryEngine() if INPROCESS else None


@router.post("/scan", response_model=ScanStatus)
async def start_scan(request: ScanRequest, background_tasks: BackgroundTasks):
    task_id = str(uuid.uuid4())
    if INPROCESS:
        background_tasks.add_task(engine.start_scan, task_id, request.dict())
    else:
        await queue.enqueue({"task_id": task_id, **request.dict()})
    return ScanStatus(task_id=task_id, status="started", devices_found=0)


@router.get("/scan/{task_id}/status", response_model=ScanStatus)
async def get_scan_status(task_id: str):
    status = await queue.get_status(task_id)
    if status is None and INPROCESS:
        status = engine.get_status(task_id)
    if not status:
        raise HTTPException(status_code=404, detail="Task not found")
    return ScanStatus(task_id=task_id, **status)


@router.get("/device/{ip}/configs")
async def get_device_configs(ip: str, per_page: int = 100):
    """Получить историю конфигов устройства из ClickHouse"""
    clickhouse = get_clickhouse_client()

    result = await asyncio.to_thread(clickhouse.execute, """
        SELECT config, last_collected
        FROM device_snapshots
        WHERE ip = %(ip)s
        ORDER BY last_collected DESC
        LIMIT %(limit)s
    """, {"ip": ip, "limit": per_page})

    items = []
    for idx, row in enumerate(result):
        items.append({
            "id": idx,
            "config_text": row[0],
            "saved_at": row[1].isoformat() if row[1] else None,
            "saved_by": "DARIA"
        })

    return {"items": items, "total": len(items), "page": 1, "pages": 1}


@router.post("/collect/{device_id}")
async def collect_device_manual(device_id: str, background_tasks: BackgroundTasks):
    task_id = str(uuid.uuid4())
    if INPROCESS:
        background_tasks.add_task(engine.collect_single_device, device_id)
    else:
        await queue.enqueue({"task_id": task_id, "device_id": device_id})
    return {"status": "started", "device_id": device_id, "task_id": task_id}


@router.post("/collect-all")
async def collect_all_devices_manual(background_tasks: BackgroundTasks):
    task_id = str(uuid.uuid4())
    if INPROCESS:
        background_tasks.add_task(engine.collect_all_devices)
    else:
        await queue.enqueue({"task_id": task_id})
    return {"status": "started", "task_id": task_id}


@router.get("/last-global")
async def last_global():
    """Последний периодический/глобальный опрос: результаты по всем устройствам (для Dashboard)."""
    global_id = await queue.get_last_task_id(queue.LAST_GLOBAL_KEY)
    glob = await queue.get_status(global_id) if global_id else None
    if glob:
        glob["task_id"] = global_id
    return glob or {}


@router.get("/collect-status/{device_id}")
async def collect_status(device_id: str):
    """Статус последнего одиночного опроса устройства и последнего глобального опроса."""
    single_id = await queue.get_last_task_id(queue.last_device_key(device_id))
    global_id = await queue.get_last_task_id(queue.LAST_GLOBAL_KEY)
    single = await queue.get_status(single_id) if single_id else None
    glob = await queue.get_status(global_id) if global_id else None
    if single:
        single["task_id"] = single_id
    if glob:
        glob["task_id"] = global_id
    return {"single": single, "global": glob}