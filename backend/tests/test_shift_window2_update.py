"""
Regression tests ensuring split shift Window 2 fields (is_split, start_time_2,
end_time_2, is_overnight_2) are saved on create and updated on PUT /shifts/{id}.
"""
import uuid
import pytest
import httpx
from sqlalchemy import delete

from app.main import app
from app.core.database import AsyncSessionLocal
from app.models.shift import Shift


@pytest.mark.asyncio
async def test_create_and_update_split_shift_window_2():
    code = f"SP_{uuid.uuid4().hex[:6].upper()}"
    transport = httpx.ASGITransport(app=app)
    created_id = None

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login_res = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@123"})
        assert login_res.status_code == 200
        headers = {"Authorization": f"Bearer {login_res.json()['access_token']}"}

        try:
            # 1. Create split shift with Window 2
            create_res = await client.post(
                "/api/v1/shifts",
                json={
                    "name": "Test Split Shift",
                    "code": code,
                    "start_time": "08:30",
                    "end_time": "18:30",
                    "is_overnight": False,
                    "is_split": True,
                    "start_time_2": "18:30",
                    "end_time_2": "08:30",
                    "is_overnight_2": True,
                    "grace_period_minutes": 5,
                },
                headers=headers,
            )
            assert create_res.status_code == 201, create_res.text
            created = create_res.json()
            created_id = created["id"]
            assert created["is_split"] is True
            assert created["start_time_2"] == "18:30"
            assert created["end_time_2"] == "08:30"
            assert created["is_overnight_2"] is True

            # 2. Update Window 2 timings (plus Window 1)
            update_res = await client.put(
                f"/api/v1/shifts/{created_id}",
                json={
                    "name": "Test Split Shift Updated",
                    "code": code,
                    "start_time": "09:00",
                    "end_time": "19:00",
                    "is_overnight": False,
                    "is_split": True,
                    "start_time_2": "19:30",
                    "end_time_2": "07:30",
                    "is_overnight_2": True,
                    "grace_period_minutes": 5,
                },
                headers=headers,
            )
            assert update_res.status_code == 200, update_res.text
            updated = update_res.json()
            assert updated["start_time"] == "09:00"
            assert updated["end_time"] == "19:00"
            assert updated["start_time_2"] == "19:30"
            assert updated["end_time_2"] == "07:30"
            assert updated["is_overnight_2"] is True

            # 3. Verify persisted on GET /shifts/{id}
            get_res = await client.get(f"/api/v1/shifts/{created_id}", headers=headers)
            assert get_res.status_code == 200
            fetched = get_res.json()
            assert fetched["start_time_2"] == "19:30"
            assert fetched["end_time_2"] == "07:30"

            # 4. Update Window 2 to same-day (non-overnight)
            update_day_res = await client.put(
                f"/api/v1/shifts/{created_id}",
                json={
                    "is_split": True,
                    "start_time_2": "14:00",
                    "end_time_2": "18:00",
                    "is_overnight_2": False,
                },
                headers=headers,
            )
            assert update_day_res.status_code == 200
            updated_day = update_day_res.json()
            assert updated_day["start_time_2"] == "14:00"
            assert updated_day["end_time_2"] == "18:00"
            assert updated_day["is_overnight_2"] is False

            # 5. Disable split -> clears Window 2
            disable_res = await client.put(
                f"/api/v1/shifts/{created_id}",
                json={"is_split": False, "start_time_2": None, "end_time_2": None},
                headers=headers,
            )
            assert disable_res.status_code == 200
            disabled = disable_res.json()
            assert disabled["is_split"] is False
            assert disabled["start_time_2"] is None
            assert disabled["end_time_2"] is None
            assert disabled["is_overnight_2"] is False
        finally:
            if created_id is not None:
                async with AsyncSessionLocal() as cleanup_db:
                    await cleanup_db.execute(delete(Shift).where(Shift.id == created_id))
                    await cleanup_db.commit()
