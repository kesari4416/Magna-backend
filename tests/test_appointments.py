"""Magna Hospital - Appointments + WhatsApp regression suite (iteration_2)."""
import os
import uuid
from datetime import datetime, timedelta

import pytest
import requests

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')
if not BASE_URL:
    try:
        with open('/app/frontend/.env') as f:
            for ln in f:
                if ln.startswith('REACT_APP_BACKEND_URL='):
                    BASE_URL = ln.strip().split('=', 1)[1].rstrip('/')
    except Exception:
        pass

API = f"{BASE_URL}/api"
ADMIN_EMAIL = "admin@magnahospital.com"
ADMIN_PASSWORD = "MagnaAdmin@2026"

EXPECTED_SLOTS = [
    "09:00", "09:30", "10:00", "10:30", "11:00", "11:30",
    "12:00", "12:30", "14:00", "14:30", "15:00", "15:30",
    "16:00", "16:30", "17:00", "17:30",
]


@pytest.fixture(scope="module")
def client():
    s = requests.Session()
    s.headers.update({"Accept": "application/json"})
    return s


@pytest.fixture(scope="module")
def auth(client):
    r = client.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, timeout=30)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def doctor(client):
    r = client.get(f"{API}/doctors", timeout=15)
    assert r.status_code == 200
    docs = r.json()
    assert len(docs) >= 1, "No seeded doctors found"
    return docs[0]


@pytest.fixture(scope="module")
def future_date():
    # Use a date 30 days out to avoid colliding with normal-day bookings
    return (datetime.utcnow() + timedelta(days=30)).strftime("%Y-%m-%d")


# ---------------- Availability ----------------
class TestAvailability:
    def test_availability_returns_all_slots_when_empty(self, client, doctor, future_date):
        r = client.get(f"{API}/appointments/availability",
                       params={"doctor_id": doctor["id"], "date": future_date}, timeout=15)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["doctor_id"] == doctor["id"]
        assert data["date"] == future_date
        assert isinstance(data["slots"], list)
        slot_times = [s["time"] for s in data["slots"]]
        assert slot_times == EXPECTED_SLOTS, "TIME_SLOTS list mismatch"
        # All slots should be available initially
        assert all(s["available"] is True for s in data["slots"]), "Slots should all be available"


# ---------------- Booking ----------------
class TestAppointmentBooking:
    created_id = None

    def test_create_appointment_success(self, client, doctor, future_date, auth):
        # Pick the first slot
        payload = {
            "patient_name": "TEST_Patient_Appt",
            "email": "test_appt@example.com",
            "phone": "+91-9000000000",
            "doctor_id": doctor["id"],
            "doctor_name": doctor["name"],
            "appointment_date": future_date,
            "appointment_time": "09:00",
            "reason": "TEST: routine checkup"
        }
        r = client.post(f"{API}/appointments", json=payload, timeout=15)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["status"] == "pending"
        assert d["patient_name"] == payload["patient_name"]
        assert d["appointment_date"] == future_date
        assert d["appointment_time"] == "09:00"
        assert "id" in d
        TestAppointmentBooking.created_id = d["id"]

    def test_slot_now_unavailable(self, client, doctor, future_date):
        r = client.get(f"{API}/appointments/availability",
                       params={"doctor_id": doctor["id"], "date": future_date}, timeout=15)
        assert r.status_code == 200
        slot = next(s for s in r.json()["slots"] if s["time"] == "09:00")
        assert slot["available"] is False, "Booked slot should be unavailable"

    def test_double_booking_returns_409(self, client, doctor, future_date):
        payload = {
            "patient_name": "TEST_Patient_Dup",
            "email": "dup@example.com",
            "phone": "+91-9111111111",
            "doctor_id": doctor["id"],
            "doctor_name": doctor["name"],
            "appointment_date": future_date,
            "appointment_time": "09:00",
            "reason": "duplicate"
        }
        r = client.post(f"{API}/appointments", json=payload, timeout=15)
        assert r.status_code == 409
        assert "no longer available" in r.json().get("detail", "").lower()

    def test_create_with_invalid_doctor(self, client, future_date):
        payload = {
            "patient_name": "TEST_Bad_Doc",
            "email": "bad@example.com",
            "phone": "+91-9222222222",
            "doctor_id": str(uuid.uuid4()),
            "doctor_name": "Nonexistent",
            "appointment_date": future_date,
            "appointment_time": "10:00",
            "reason": "x"
        }
        r = client.post(f"{API}/appointments", json=payload, timeout=15)
        assert r.status_code == 400


# ---------------- Admin endpoints ----------------
class TestAdminAppointments:
    def test_list_requires_auth(self, client):
        r = client.get(f"{API}/admin/appointments", timeout=15)
        assert r.status_code == 401

    def test_list_returns_created(self, client, auth):
        r = client.get(f"{API}/admin/appointments", headers=auth, timeout=15)
        assert r.status_code == 200
        ids = [x["id"] for x in r.json()]
        assert TestAppointmentBooking.created_id in ids

    def test_update_status_query_param(self, client, auth):
        appt_id = TestAppointmentBooking.created_id
        # Confirm via query param (NOT body)
        r = client.put(f"{API}/admin/appointments/{appt_id}/status",
                       params={"status": "confirmed"}, headers=auth, timeout=15)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "confirmed"
        # Verify persistence
        r2 = client.get(f"{API}/admin/appointments", headers=auth, timeout=15)
        match = [x for x in r2.json() if x["id"] == appt_id][0]
        assert match["status"] == "confirmed"

    def test_update_status_invalid_value(self, client, auth):
        r = client.put(f"{API}/admin/appointments/{TestAppointmentBooking.created_id}/status",
                       params={"status": "bogus"}, headers=auth, timeout=15)
        assert r.status_code == 400

    def test_decline_then_slot_freed(self, client, auth, doctor, future_date):
        appt_id = TestAppointmentBooking.created_id
        r = client.put(f"{API}/admin/appointments/{appt_id}/status",
                       params={"status": "declined"}, headers=auth, timeout=15)
        assert r.status_code == 200
        # Slot should free up (availability filters out declined)
        avail = client.get(f"{API}/appointments/availability",
                           params={"doctor_id": doctor["id"], "date": future_date}, timeout=15).json()
        slot = next(s for s in avail["slots"] if s["time"] == "09:00")
        assert slot["available"] is True, "Declined slot should be available again"

    def test_mark_completed(self, client, auth):
        r = client.put(f"{API}/admin/appointments/{TestAppointmentBooking.created_id}/status",
                       params={"status": "completed"}, headers=auth, timeout=15)
        assert r.status_code == 200
        assert r.json()["status"] == "completed"

    def test_delete_appointment(self, client, auth):
        r = client.delete(f"{API}/admin/appointments/{TestAppointmentBooking.created_id}",
                          headers=auth, timeout=15)
        assert r.status_code == 200
        # Verify gone
        r2 = client.get(f"{API}/admin/appointments", headers=auth, timeout=15)
        ids = [x["id"] for x in r2.json()]
        assert TestAppointmentBooking.created_id not in ids

    def test_delete_nonexistent(self, client, auth):
        r = client.delete(f"{API}/admin/appointments/{uuid.uuid4()}", headers=auth, timeout=15)
        assert r.status_code == 404


# ---------------- Stats ----------------
class TestStatsAppointments:
    def test_stats_includes_appointment_fields(self, client, auth):
        r = client.get(f"{API}/admin/stats", headers=auth, timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert "appointments" in d and isinstance(d["appointments"], int)
        assert "pending_appointments" in d and isinstance(d["pending_appointments"], int)
