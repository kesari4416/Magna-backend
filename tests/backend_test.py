"""Magna Hospital - Backend API Test Suite (pytest)."""
import os
import io
import uuid
import pytest
import requests

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', 'https://magna-health-hub.preview.emergentagent.com').rstrip('/')
# Fallback to frontend/.env value if not set in env
if not BASE_URL or 'localhost' in BASE_URL:
    try:
        with open('/app/frontend/.env') as f:
            for ln in f:
                if ln.startswith('REACT_APP_BACKEND_URL='):
                    BASE_URL = ln.strip().split('=', 1)[1].rstrip('/')
    except Exception:
        pass

ADMIN_EMAIL = "admin@magnahospital.com"
ADMIN_PASSWORD = "MagnaAdmin@2026"

API = f"{BASE_URL}/api"


@pytest.fixture(scope="session")
def client():
    s = requests.Session()
    s.headers.update({"Accept": "application/json"})
    return s


@pytest.fixture(scope="session")
def token(client):
    r = client.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    data = r.json()
    assert "access_token" in data and data["user"]["email"] == ADMIN_EMAIL
    return data["access_token"]


@pytest.fixture(scope="session")
def auth(token):
    return {"Authorization": f"Bearer {token}"}


# ---------------- Health & Public ----------------
class TestPublic:
    def test_api_root(self, client):
        r = client.get(f"{API}/", timeout=15)
        assert r.status_code == 200
        assert r.json().get("status") == "ok"

    def test_list_doctors(self, client):
        r = client.get(f"{API}/doctors", timeout=15)
        assert r.status_code == 200
        data = r.json()
        assert isinstance(data, list)
        assert len(data) >= 1
        assert "name" in data[0] and "specialty" in data[0]

    def test_list_services(self, client):
        r = client.get(f"{API}/services", timeout=15)
        assert r.status_code == 200
        data = r.json()
        assert isinstance(data, list) and len(data) >= 1

    def test_list_reviews_public(self, client):
        r = client.get(f"{API}/reviews", timeout=15)
        assert r.status_code == 200
        data = r.json()
        assert isinstance(data, list) and len(data) >= 1

    def test_create_inquiry_public(self, client):
        payload = {
            "name": "TEST_Inquirer",
            "email": "test_inquiry@example.com",
            "phone": "+91-9999999999",
            "subject": "TEST subject",
            "message": "This is a test inquiry message."
        }
        r = client.post(f"{API}/inquiries", json=payload, timeout=15)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["name"] == payload["name"]
        assert data["email"] == payload["email"]
        assert data["is_resolved"] is False
        assert "id" in data


# ---------------- Auth ----------------
class TestAuth:
    def test_login_success(self, client):
        r = client.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["token_type"] == "bearer"
        assert d["user"]["role"] == "admin"

    def test_login_wrong_password(self, client):
        r = client.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": "wrongpass"}, timeout=15)
        assert r.status_code == 401

    def test_login_unknown_user(self, client):
        r = client.post(f"{API}/auth/login", json={"email": "nouser@magnahospital.com", "password": "x"}, timeout=15)
        assert r.status_code == 401

    def test_me_no_token(self, client):
        r = client.get(f"{API}/auth/me", timeout=15)
        assert r.status_code == 401

    def test_me_with_token(self, client, auth):
        r = client.get(f"{API}/auth/me", headers=auth, timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert d["email"] == ADMIN_EMAIL
        assert "password_hash" not in d


# ---------------- Admin protection ----------------
class TestAdminProtection:
    def test_admin_routes_require_auth(self, client):
        for path in ["/admin/stats", "/admin/reviews", "/admin/inquiries"]:
            r = client.get(f"{API}{path}", timeout=15)
            assert r.status_code == 401, f"{path} should be 401, got {r.status_code}"


# ---------------- Admin Stats ----------------
class TestAdminStats:
    def test_stats(self, client, auth):
        r = client.get(f"{API}/admin/stats", headers=auth, timeout=15)
        assert r.status_code == 200
        d = r.json()
        for k in ("doctors", "services", "reviews", "inquiries", "unresolved_inquiries"):
            assert k in d and isinstance(d[k], int)


# ---------------- Reviews CRUD ----------------
class TestReviewsCRUD:
    review_id = None

    def test_create_review(self, client, auth):
        payload = {
            "patient_name": "TEST_Patient_Review",
            "rating": 4,
            "review_text": "TEST review text from pytest.",
            "treatment": "TEST treatment",
        }
        r = client.post(f"{API}/admin/reviews", json=payload, headers=auth, timeout=15)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["patient_name"] == payload["patient_name"]
        assert d["rating"] == 4
        TestReviewsCRUD.review_id = d["id"]

    def test_get_admin_reviews(self, client, auth):
        r = client.get(f"{API}/admin/reviews", headers=auth, timeout=15)
        assert r.status_code == 200
        ids = [x["id"] for x in r.json()]
        assert TestReviewsCRUD.review_id in ids

    def test_public_reviews_includes_new(self, client):
        r = client.get(f"{API}/reviews", timeout=15)
        assert r.status_code == 200
        ids = [x["id"] for x in r.json()]
        assert TestReviewsCRUD.review_id in ids  # is_published default True

    def test_update_review(self, client, auth):
        payload = {
            "patient_name": "TEST_Patient_Review_Updated",
            "rating": 5,
            "review_text": "Updated text",
            "treatment": "TEST treatment",
        }
        r = client.put(f"{API}/admin/reviews/{TestReviewsCRUD.review_id}", json=payload, headers=auth, timeout=15)
        assert r.status_code == 200
        assert r.json()["patient_name"].endswith("Updated")
        # GET verify persistence via admin list
        r2 = client.get(f"{API}/admin/reviews", headers=auth, timeout=15)
        match = [x for x in r2.json() if x["id"] == TestReviewsCRUD.review_id][0]
        assert match["rating"] == 5

    def test_delete_review(self, client, auth):
        r = client.delete(f"{API}/admin/reviews/{TestReviewsCRUD.review_id}", headers=auth, timeout=15)
        assert r.status_code == 200
        r2 = client.get(f"{API}/admin/reviews", headers=auth, timeout=15)
        ids = [x["id"] for x in r2.json()]
        assert TestReviewsCRUD.review_id not in ids


# ---------------- Doctors CRUD ----------------
class TestDoctorsCRUD:
    doctor_id = None

    def test_create(self, client, auth):
        payload = {
            "name": "TEST_Dr_Smith",
            "specialty": "Test Spec",
            "qualifications": "MD TEST",
            "experience_years": 7,
            "bio": "bio",
            "photo_url": ""
        }
        r = client.post(f"{API}/admin/doctors", json=payload, headers=auth, timeout=15)
        assert r.status_code == 200, r.text
        TestDoctorsCRUD.doctor_id = r.json()["id"]

    def test_update(self, client, auth):
        payload = {
            "name": "TEST_Dr_Smith_Updated",
            "specialty": "Test Spec",
            "qualifications": "MD TEST",
            "experience_years": 8,
            "bio": "bio",
            "photo_url": ""
        }
        r = client.put(f"{API}/admin/doctors/{TestDoctorsCRUD.doctor_id}", json=payload, headers=auth, timeout=15)
        assert r.status_code == 200
        assert r.json()["experience_years"] == 8

    def test_delete(self, client, auth):
        r = client.delete(f"{API}/admin/doctors/{TestDoctorsCRUD.doctor_id}", headers=auth, timeout=15)
        assert r.status_code == 200


# ---------------- Services CRUD ----------------
class TestServicesCRUD:
    service_id = None

    def test_create(self, client, auth):
        payload = {"name": "TEST_Service", "description": "desc", "icon": "Heart", "image_url": ""}
        r = client.post(f"{API}/admin/services", json=payload, headers=auth, timeout=15)
        assert r.status_code == 200
        TestServicesCRUD.service_id = r.json()["id"]

    def test_update(self, client, auth):
        payload = {"name": "TEST_Service_Updated", "description": "desc2", "icon": "Brain", "image_url": ""}
        r = client.put(f"{API}/admin/services/{TestServicesCRUD.service_id}", json=payload, headers=auth, timeout=15)
        assert r.status_code == 200
        assert r.json()["name"] == "TEST_Service_Updated"

    def test_delete(self, client, auth):
        r = client.delete(f"{API}/admin/services/{TestServicesCRUD.service_id}", headers=auth, timeout=15)
        assert r.status_code == 200


# ---------------- Inquiries admin ----------------
class TestInquiries:
    inquiry_id = None

    def test_create_via_public_for_admin_view(self, client):
        payload = {
            "name": "TEST_Inq_Flow",
            "email": "flow_inq@example.com",
            "phone": "+91-1112223333",
            "subject": "TEST_Flow",
            "message": "msg"
        }
        r = client.post(f"{API}/inquiries", json=payload, timeout=15)
        assert r.status_code == 200
        TestInquiries.inquiry_id = r.json()["id"]

    def test_list_inquiries(self, client, auth):
        r = client.get(f"{API}/admin/inquiries", headers=auth, timeout=15)
        assert r.status_code == 200
        ids = [x["id"] for x in r.json()]
        assert TestInquiries.inquiry_id in ids

    def test_resolve(self, client, auth):
        r = client.put(f"{API}/admin/inquiries/{TestInquiries.inquiry_id}/resolve", headers=auth, timeout=15)
        assert r.status_code == 200
        r2 = client.get(f"{API}/admin/inquiries", headers=auth, timeout=15)
        match = [x for x in r2.json() if x["id"] == TestInquiries.inquiry_id][0]
        assert match["is_resolved"] is True

    def test_delete(self, client, auth):
        r = client.delete(f"{API}/admin/inquiries/{TestInquiries.inquiry_id}", headers=auth, timeout=15)
        assert r.status_code == 200


# ---------------- Uploads ----------------
class TestUploads:
    image_url = None

    def test_upload_image(self, client, auth):
        # 1x1 PNG
        png = bytes.fromhex(
            "89504E470D0A1A0A0000000D49484452000000010000000108020000009077"
            "53DE0000000C49444154789C6360000000020001A5F645400000000049454E44AE426082"
        )
        files = {"file": ("test_image.png", io.BytesIO(png), "image/png")}
        r = client.post(f"{API}/admin/upload/image", files=files,
                        data={"folder": "reviews"}, headers=auth, timeout=30)
        assert r.status_code == 200, r.text
        url = r.json()["url"]
        assert url.startswith("/uploads/reviews/")
        TestUploads.image_url = url
        # Verify accessible via static mount
        full = f"{BASE_URL}{url}"
        r2 = requests.get(full, timeout=15)
        assert r2.status_code == 200, f"static fetch failed: {r2.status_code} url={full}"

    def test_upload_image_invalid_ext(self, client, auth):
        files = {"file": ("evil.exe", io.BytesIO(b"data"), "application/octet-stream")}
        r = client.post(f"{API}/admin/upload/image", files=files,
                        data={"folder": "reviews"}, headers=auth, timeout=15)
        assert r.status_code == 400

    def test_upload_video(self, client, auth):
        files = {"file": ("tiny.mp4", io.BytesIO(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64), "video/mp4")}
        r = client.post(f"{API}/admin/upload/video", files=files, headers=auth, timeout=30)
        assert r.status_code == 200, r.text
        assert r.json()["url"].startswith("/uploads/reviews/")

    def test_upload_requires_auth(self, client):
        files = {"file": ("a.png", io.BytesIO(b"123"), "image/png")}
        r = client.post(f"{API}/admin/upload/image", files=files, data={"folder": "reviews"}, timeout=15)
        assert r.status_code == 401
