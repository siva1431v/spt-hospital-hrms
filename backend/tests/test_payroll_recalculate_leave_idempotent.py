"""
Regression tests ensuring Recalculate never doubles or inflates leave_days
for manually overridden or non-overridden payroll records, and that
manual leave edits and Reset Override behave accurately.
"""
import uuid
import random
from datetime import date
import pytest
import httpx
from sqlalchemy import select, delete

from app.main import app
from app.core.database import AsyncSessionLocal
from app.models.employee import Employee, EmploymentType
from app.models.attendance import MonthlyAttendanceAggregate
from app.models.payroll import PayrollPeriod, PayrollRecord, PayrollStatus


@pytest.mark.asyncio
async def test_recalculate_after_manual_override_does_not_double_leave():
    """
    Reproduces and verifies the fix for:
    - Employee has 20 present, 10 absent -> initial calculate sets leave_days=10, absent_days=10.
    - User edits the record via PUT /payroll/records/{id} (e.g. adds collection=500) -> is_manual_override=True.
    - User clicks Recalculate multiple times -> leave_days MUST stay 10 (never 20, 30, ...).
    - User explicitly edits leave_days=2 -> leave_days becomes 2, paid_leave_days=2, payable_days=22,
      and stays 2 across Recalculate clicks.
    - User clicks Reset Override -> leave_days, absent_days, and collection reset from attendance.
    """
    code = f"LV_{uuid.uuid4().hex[:6]}"
    async with AsyncSessionLocal() as session:
        emp = Employee(
            employee_id=code,
            biometric_code=f"{random.randint(10000, 99999)}",
            first_name="LeaveIdem",
            last_name="Test",
            full_name="LeaveIdem Test",
            email=f"{code.lower()}@spthospital.com",
            employment_type=EmploymentType.FULL_TIME,
            basic_salary=30000.0,
            security_fund_deduction=0.0,
            joining_date=date(2026, 1, 1),
            is_active=True,
        )
        session.add(emp)
        await session.flush()

        agg = MonthlyAttendanceAggregate(
            employee_id=emp.id,
            employee_code=emp.biometric_code,
            employee_name=emp.full_name,
            year=2026,
            month=9,
            present_count=20,
            absent_count=10,
            leaves_taken=0,
            has_zero_punches=True,
        )
        session.add(agg)
        await session.commit()
        emp_id = emp.id

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login_res = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@123"})
        assert login_res.status_code == 200
        headers = {"Authorization": f"Bearer {login_res.json()['access_token']}"}

        try:
            # 1. Initial calculate
            calc1 = await client.post("/api/v1/payroll/periods/calculate", json={"year": 2026, "month": 9}, headers=headers)
            assert calc1.status_code == 200
            period_id = calc1.json()["period"]["id"]

            recs_res = await client.get(f"/api/v1/payroll/periods/{period_id}/records?page_size=200", headers=headers)
            assert recs_res.status_code == 200
            rec = next(r for r in recs_res.json()["items"] if r["employee_id"] == emp_id)
            assert rec["present_days"] == 20.0
            assert rec["leave_days"] == 10.0
            assert rec["paid_leave_days"] == 3.0
            assert rec["payable_days"] == 23.0

            # 2. Edit collection only (preserves leave_days=10, sets is_manual_override=True)
            put_res = await client.put(
                f"/api/v1/payroll/records/{rec['id']}",
                json={
                    "present_days": 20.0,
                    "half_days": 0.0,
                    "leave_days": 10.0,
                    "off_duty_days": 0.0,
                    "loss_of_pay_days": 0.0,
                    "collection": 500.0,
                },
                headers=headers,
            )
            assert put_res.status_code == 200

            # 3. Click Recalculate twice -> leave_days MUST stay 10.0 (not 20.0, not 30.0)
            for _ in range(2):
                recalc = await client.post("/api/v1/payroll/periods/calculate", json={"year": 2026, "month": 9}, headers=headers)
                assert recalc.status_code == 200
                recs_after = await client.get(f"/api/v1/payroll/periods/{period_id}/records?page_size=200", headers=headers)
                rec_after = next(r for r in recs_after.json()["items"] if r["employee_id"] == emp_id)
                assert rec_after["leave_days"] == 10.0
                assert rec_after["paid_leave_days"] == 3.0
                assert rec_after["payable_days"] == 23.0
                assert rec_after["collection"] == 500.0
                assert rec_after["is_manual_override"] is True

            # 4. Edit leave_days explicitly down to 2.0 (must NOT revert to 10 via derived absent_days)
            put_leave = await client.put(
                f"/api/v1/payroll/records/{rec['id']}",
                json={
                    "present_days": 20.0,
                    "half_days": 0.0,
                    "leave_days": 2.0,
                    "off_duty_days": 0.0,
                    "loss_of_pay_days": 0.0,
                    "collection": 500.0,
                },
                headers=headers,
            )
            assert put_leave.status_code == 200

            recalc3 = await client.post("/api/v1/payroll/periods/calculate", json={"year": 2026, "month": 9}, headers=headers)
            assert recalc3.status_code == 200
            recs_after3 = await client.get(f"/api/v1/payroll/periods/{period_id}/records?page_size=200", headers=headers)
            rec_after3 = next(r for r in recs_after3.json()["items"] if r["employee_id"] == emp_id)
            assert rec_after3["leave_days"] == 2.0
            assert rec_after3["paid_leave_days"] == 2.0
            assert rec_after3["payable_days"] == 22.0

            # 5. Reset Override -> restores original attendance counts (leave_days=10, collection=0)
            reset_res = await client.put(
                f"/api/v1/payroll/records/{rec['id']}",
                json={"is_manual_override": False},
                headers=headers,
            )
            assert reset_res.status_code == 200
            recs_reset = await client.get(f"/api/v1/payroll/periods/{period_id}/records?page_size=200", headers=headers)
            rec_reset = next(r for r in recs_reset.json()["items"] if r["employee_id"] == emp_id)
            assert rec_reset["is_manual_override"] is False
            assert rec_reset["leave_days"] == 10.0
            assert rec_reset["payable_days"] == 23.0
            assert rec_reset["collection"] == 0.0
        finally:
            async with AsyncSessionLocal() as cleanup_db:
                await cleanup_db.execute(delete(PayrollRecord).where(PayrollRecord.employee_id == emp_id))
                await cleanup_db.execute(delete(MonthlyAttendanceAggregate).where(MonthlyAttendanceAggregate.employee_id == emp_id))
                await cleanup_db.execute(delete(Employee).where(Employee.id == emp_id))
                await cleanup_db.commit()
