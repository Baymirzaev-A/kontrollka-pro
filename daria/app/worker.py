"""Worker сбора: потребляет задачи из Redis, API остаётся отзывчивым.

Запуск: python -m app.worker (отдельный контейнер в docker-compose.ucmdb.yml).
"""
import asyncio
import json
import logging

from app.queue import TASKS_KEY, get_redis, now_iso, set_status

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def run_task(engine, task: dict):
    task_id = task["task_id"]
    await set_status(task_id, {"status": "running", "devices_found": 0, "started_at": now_iso()})
    try:
        device_id = task.get("device_id")
        if device_id:
            errors = await engine.collect_single_device(device_id)
            await set_status(task_id, {"status": "completed", "devices_found": 1,
                                       "errors": errors or {}, "finished_at": now_iso()})
        else:
            results = await engine.collect_all_devices()
            await set_status(task_id, {"status": "completed", "devices_found": len(results or {}),
                                       "results": results or {}, "finished_at": now_iso()})
    except Exception as e:
        logger.error(f"Task {task_id} failed: {e}")
        await set_status(task_id, {"status": "failed", "devices_found": 0,
                                   "error": str(e), "finished_at": now_iso()})


async def main():
    from app.core.db import init_neo4j, init_clickhouse, close_neo4j, close_clickhouse
    from app.services.discovery import DiscoveryEngine

    await init_neo4j()
    init_clickhouse()
    engine = DiscoveryEngine()
    r = get_redis()
    logger.info("DARIA worker started, waiting for tasks")
    try:
        while True:
            item = await r.brpop(TASKS_KEY, timeout=5)
            if item is None:
                continue
            task = json.loads(item[1])
            await run_task(engine, task)
    finally:
        await r.aclose()
        await close_neo4j()
        await close_clickhouse()


if __name__ == "__main__":
    asyncio.run(main())