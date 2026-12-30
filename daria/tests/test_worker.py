import pytest

from app import worker


@pytest.mark.asyncio
async def test_run_task_single_device(monkeypatch):
    statuses = []

    async def fake_set_status(task_id, status):
        statuses.append((task_id, status))

    monkeypatch.setattr(worker, "set_status", fake_set_status)

    class FakeEngine:
        called = None

        async def collect_single_device(self, device_id):
            self.called = device_id

        async def collect_all_devices(self):
            raise AssertionError("не должен вызываться для device_id")

    engine = FakeEngine()
    await worker.run_task(engine, {"task_id": "t1", "device_id": "5"})
    assert engine.called == "5"
    assert statuses[0][1]["status"] == "running"
    assert statuses[-1][1]["status"] == "completed"


@pytest.mark.asyncio
async def test_run_task_all_devices(monkeypatch):
    statuses = []

    async def fake_set_status(task_id, status):
        statuses.append(status)

    monkeypatch.setattr(worker, "set_status", fake_set_status)

    class FakeEngine:
        called = False

        async def collect_all_devices(self):
            self.called = True

    engine = FakeEngine()
    await worker.run_task(engine, {"task_id": "t2"})
    assert engine.called
    assert statuses[-1]["status"] == "completed"


@pytest.mark.asyncio
async def test_run_task_failure(monkeypatch):
    statuses = []

    async def fake_set_status(task_id, status):
        statuses.append(status)

    monkeypatch.setattr(worker, "set_status", fake_set_status)

    class FakeEngine:
        async def collect_all_devices(self):
            raise RuntimeError("boom")

    await worker.run_task(FakeEngine(), {"task_id": "t3"})
    assert statuses[-1]["status"] == "failed"
    assert "boom" in statuses[-1]["error"]