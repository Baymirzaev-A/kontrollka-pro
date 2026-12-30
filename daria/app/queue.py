"""Очередь задач сбора на Redis (список daria:tasks + статусы daria:task:<id>)."""
import json
import os
import uuid
from datetime import datetime

import redis.asyncio as aioredis

TASKS_KEY = "daria:tasks"
STATUS_TTL = 86400
LAST_GLOBAL_KEY = "daria:last_global_task"


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def last_device_key(device_id) -> str:
    return f"daria:last_device_task:{device_id}"


def get_redis():
    return aioredis.from_url(os.getenv("REDIS_URL", "redis://redis:6379"))


def status_key(task_id: str) -> str:
    return f"daria:task:{task_id}"


async def enqueue(task: dict) -> str:
    task_id = task.get("task_id") or str(uuid.uuid4())
    task["task_id"] = task_id
    r = get_redis()
    try:
        await r.set(status_key(task_id),
                    json.dumps({"status": "queued", "devices_found": 0, "started_at": now_iso()}),
                    ex=STATUS_TTL)
        await r.lpush(TASKS_KEY, json.dumps(task))
        if task.get("device_id"):
            await r.set(last_device_key(task["device_id"]), task_id, ex=STATUS_TTL)
        else:
            await r.set(LAST_GLOBAL_KEY, task_id, ex=STATUS_TTL)
    finally:
        await r.aclose()
    return task_id


async def set_status(task_id: str, status: dict):
    r = get_redis()
    try:
        await r.set(status_key(task_id), json.dumps(status), ex=STATUS_TTL)
    finally:
        await r.aclose()


async def get_status(task_id: str):
    r = get_redis()
    try:
        raw = await r.get(status_key(task_id))
    finally:
        await r.aclose()
    return json.loads(raw) if raw else None


async def get_last_task_id(key: str):
    r = get_redis()
    try:
        raw = await r.get(key)
    finally:
        await r.aclose()
    return raw.decode() if raw else None