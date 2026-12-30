"""Очередь задач сбора на Redis (список daria:tasks + статусы daria:task:<id>)."""
import json
import os
import uuid

import redis.asyncio as aioredis

TASKS_KEY = "daria:tasks"
STATUS_TTL = 86400


def get_redis():
    return aioredis.from_url(os.getenv("REDIS_URL", "redis://redis:6379"))


def status_key(task_id: str) -> str:
    return f"daria:task:{task_id}"


async def enqueue(task: dict) -> str:
    task_id = task.get("task_id") or str(uuid.uuid4())
    task["task_id"] = task_id
    r = get_redis()
    try:
        await r.set(status_key(task_id), json.dumps({"status": "queued", "devices_found": 0}), ex=STATUS_TTL)
        await r.lpush(TASKS_KEY, json.dumps(task))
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