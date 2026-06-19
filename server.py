from dotenv import load_dotenv
from pathlib import Path

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

import os
import logging
import uuid
import shutil
import bcrypt
import jwt
from datetime import datetime, timezone, timedelta
from typing import List, Optional

from fastapi import FastAPI, APIRouter, HTTPException, Depends, Request, UploadFile, File, Form
from fastapi.staticfiles import StaticFiles
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, Field, EmailStr, ConfigDict

# ---------------- Setup ----------------
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

UPLOADS_DIR = ROOT_DIR / 'uploads'
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
(UPLOADS_DIR / 'reviews').mkdir(parents=True, exist_ok=True)
(UPLOADS_DIR / 'doctors').mkdir(parents=True, exist_ok=True)

JWT_ALGORITHM = "HS256"
JWT_SECRET = os.environ['JWT_SECRET']

app = FastAPI(title="Magna Hospital API")
app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")

api_router = APIRouter(prefix="/api")

# ---------------- Helpers ----------------
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))

def create_access_token(user_id: str, email: str) -> str:
    payload = {
        "sub": user_id,
        "email": email,
        "exp": datetime.now(timezone.utc) + timedelta(hours=8),
        "type": "access",
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

async def get_current_admin(request: Request) -> dict:
    token = None
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
    if not token:
        token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Invalid token type")
        user = await db.users.find_one({"id": payload["sub"]}, {"_id": 0, "password_hash": 0})
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        return user
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

# ---------------- Models ----------------
class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: dict

class DoctorIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    specialty: str
    qualifications: str
    experience_years: int = 0
    bio: Optional[str] = ""
    photo_url: Optional[str] = ""

class Doctor(DoctorIn):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str = Field(default_factory=now_iso)

class ServiceIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    description: str
    icon: Optional[str] = "Stethoscope"
    image_url: Optional[str] = ""

class Service(ServiceIn):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str = Field(default_factory=now_iso)

class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    patient_name: str
    rating: int = 5
    review_text: str
    treatment: Optional[str] = ""
    photo_url: Optional[str] = ""
    video_url: Optional[str] = ""

class Review(ReviewIn):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str = Field(default_factory=now_iso)
    is_published: bool = True

class InquiryIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    email: EmailStr
    phone: str
    subject: Optional[str] = ""
    message: str

class Inquiry(InquiryIn):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str = Field(default_factory=now_iso)
    is_resolved: bool = False

class AppointmentIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    patient_name: str
    email: EmailStr
    phone: str
    doctor_id: str
    doctor_name: str
    appointment_date: str  # YYYY-MM-DD
    appointment_time: str  # HH:MM (24h)
    reason: Optional[str] = ""

class Appointment(AppointmentIn):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str = Field(default_factory=now_iso)
    status: str = "pending"  # pending | confirmed | declined | completed

# ---------------- Auth Routes ----------------
@api_router.post("/auth/login", response_model=TokenResponse)
async def login(payload: LoginRequest):
    email = payload.email.lower()
    user = await db.users.find_one({"email": email})
    if not user or not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    token = create_access_token(user["id"], email)
    user_data = {"id": user["id"], "email": user["email"], "name": user.get("name", "Admin"), "role": user.get("role", "admin")}
    return {"access_token": token, "token_type": "bearer", "user": user_data}

@api_router.get("/auth/me")
async def me(user: dict = Depends(get_current_admin)):
    return user

# ---------------- Public Routes ----------------
@api_router.get("/")
async def root():
    return {"service": "Magna Hospital API", "status": "ok"}

@api_router.get("/doctors", response_model=List[Doctor])
async def list_doctors():
    docs = await db.doctors.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)
    return docs

@api_router.get("/services", response_model=List[Service])
async def list_services():
    docs = await db.services.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)
    return docs

@api_router.get("/reviews", response_model=List[Review])
async def list_reviews():
    docs = await db.reviews.find({"is_published": True}, {"_id": 0}).sort("created_at", -1).to_list(500)
    return docs

@api_router.post("/inquiries", response_model=Inquiry)
async def create_inquiry(payload: InquiryIn):
    inquiry = Inquiry(**payload.model_dump())
    await db.inquiries.insert_one(inquiry.model_dump())
    return inquiry

# ---------------- Appointments ----------------
TIME_SLOTS = [
    "09:00", "09:30", "10:00", "10:30", "11:00", "11:30",
    "12:00", "12:30", "14:00", "14:30", "15:00", "15:30",
    "16:00", "16:30", "17:00", "17:30",
]

@api_router.get("/appointments/availability")
async def get_availability(doctor_id: str, date: str):
    """Return available time slots for a doctor on a given date (YYYY-MM-DD)."""
    try:
        date_obj = datetime.strptime(date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")
    today = datetime.now(timezone.utc).date()
    if date_obj < today:
        raise HTTPException(status_code=400, detail="Date cannot be in the past.")
    booked = await db.appointments.find(
        {"doctor_id": doctor_id, "appointment_date": date, "status": {"$ne": "declined"}},
        {"_id": 0, "appointment_time": 1},
    ).to_list(200)
    taken = {b["appointment_time"] for b in booked}
    slots = [{"time": s, "available": s not in taken} for s in TIME_SLOTS]
    return {"date": date, "doctor_id": doctor_id, "slots": slots}

@api_router.post("/appointments", response_model=Appointment)
async def create_appointment(payload: AppointmentIn):
    # Validate date format and future
    try:
        date_obj = datetime.strptime(payload.appointment_date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")
    today = datetime.now(timezone.utc).date()
    if date_obj < today:
        raise HTTPException(status_code=400, detail="Appointment date cannot be in the past.")
    # Validate time slot is one of allowed slots
    if payload.appointment_time not in TIME_SLOTS:
        raise HTTPException(status_code=400, detail="Invalid time slot. Please pick from available slots.")
    # Validate doctor exists & derive doctor_name from server-side record
    doctor = await db.doctors.find_one({"id": payload.doctor_id}, {"_id": 0})
    if not doctor:
        raise HTTPException(status_code=400, detail="Selected doctor not found")
    # Validate slot still available
    existing = await db.appointments.find_one({
        "doctor_id": payload.doctor_id,
        "appointment_date": payload.appointment_date,
        "appointment_time": payload.appointment_time,
        "status": {"$ne": "declined"},
    })
    if existing:
        raise HTTPException(status_code=409, detail="This time slot is no longer available. Please pick another slot.")
    data = payload.model_dump()
    data["doctor_name"] = doctor.get("name", payload.doctor_name)  # trust server-side
    appointment = Appointment(**data)
    await db.appointments.insert_one(appointment.model_dump())
    return appointment

# ---------------- Admin: Doctors ----------------
@api_router.post("/admin/doctors", response_model=Doctor)
async def admin_create_doctor(payload: DoctorIn, _: dict = Depends(get_current_admin)):
    doctor = Doctor(**payload.model_dump())
    await db.doctors.insert_one(doctor.model_dump())
    return doctor

@api_router.put("/admin/doctors/{doctor_id}", response_model=Doctor)
async def admin_update_doctor(doctor_id: str, payload: DoctorIn, _: dict = Depends(get_current_admin)):
    existing = await db.doctors.find_one({"id": doctor_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Doctor not found")
    update_data = payload.model_dump()
    await db.doctors.update_one({"id": doctor_id}, {"$set": update_data})
    updated = await db.doctors.find_one({"id": doctor_id}, {"_id": 0})
    return updated

@api_router.delete("/admin/doctors/{doctor_id}")
async def admin_delete_doctor(doctor_id: str, _: dict = Depends(get_current_admin)):
    result = await db.doctors.delete_one({"id": doctor_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return {"success": True}

# ---------------- Admin: Services ----------------
@api_router.post("/admin/services", response_model=Service)
async def admin_create_service(payload: ServiceIn, _: dict = Depends(get_current_admin)):
    service = Service(**payload.model_dump())
    await db.services.insert_one(service.model_dump())
    return service

@api_router.put("/admin/services/{service_id}", response_model=Service)
async def admin_update_service(service_id: str, payload: ServiceIn, _: dict = Depends(get_current_admin)):
    existing = await db.services.find_one({"id": service_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Service not found")
    await db.services.update_one({"id": service_id}, {"$set": payload.model_dump()})
    updated = await db.services.find_one({"id": service_id}, {"_id": 0})
    return updated

@api_router.delete("/admin/services/{service_id}")
async def admin_delete_service(service_id: str, _: dict = Depends(get_current_admin)):
    result = await db.services.delete_one({"id": service_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Service not found")
    return {"success": True}

# ---------------- Admin: Reviews ----------------
@api_router.get("/admin/reviews", response_model=List[Review])
async def admin_list_reviews(_: dict = Depends(get_current_admin)):
    docs = await db.reviews.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return docs

@api_router.post("/admin/reviews", response_model=Review)
async def admin_create_review(payload: ReviewIn, _: dict = Depends(get_current_admin)):
    review = Review(**payload.model_dump())
    await db.reviews.insert_one(review.model_dump())
    return review

@api_router.put("/admin/reviews/{review_id}", response_model=Review)
async def admin_update_review(review_id: str, payload: ReviewIn, _: dict = Depends(get_current_admin)):
    existing = await db.reviews.find_one({"id": review_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Review not found")
    await db.reviews.update_one({"id": review_id}, {"$set": payload.model_dump()})
    updated = await db.reviews.find_one({"id": review_id}, {"_id": 0})
    return updated

@api_router.delete("/admin/reviews/{review_id}")
async def admin_delete_review(review_id: str, _: dict = Depends(get_current_admin)):
    result = await db.reviews.delete_one({"id": review_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Review not found")
    return {"success": True}

# ---------------- Admin: Inquiries ----------------
@api_router.get("/admin/inquiries", response_model=List[Inquiry])
async def admin_list_inquiries(_: dict = Depends(get_current_admin)):
    docs = await db.inquiries.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return docs

@api_router.put("/admin/inquiries/{inquiry_id}/resolve")
async def admin_resolve_inquiry(inquiry_id: str, _: dict = Depends(get_current_admin)):
    result = await db.inquiries.update_one({"id": inquiry_id}, {"$set": {"is_resolved": True}})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Inquiry not found")
    return {"success": True}

@api_router.delete("/admin/inquiries/{inquiry_id}")
async def admin_delete_inquiry(inquiry_id: str, _: dict = Depends(get_current_admin)):
    result = await db.inquiries.delete_one({"id": inquiry_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Inquiry not found")
    return {"success": True}

# ---------------- Admin: Appointments ----------------
@api_router.get("/admin/appointments", response_model=List[Appointment])
async def admin_list_appointments(_: dict = Depends(get_current_admin)):
    docs = await db.appointments.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return docs

@api_router.put("/admin/appointments/{appointment_id}/status")
async def admin_update_appointment_status(appointment_id: str, status: str, _: dict = Depends(get_current_admin)):
    if status not in {"pending", "confirmed", "declined", "completed"}:
        raise HTTPException(status_code=400, detail="Invalid status")
    result = await db.appointments.update_one({"id": appointment_id}, {"$set": {"status": status}})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Appointment not found")
    return {"success": True, "status": status}

@api_router.delete("/admin/appointments/{appointment_id}")
async def admin_delete_appointment(appointment_id: str, _: dict = Depends(get_current_admin)):
    result = await db.appointments.delete_one({"id": appointment_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Appointment not found")
    return {"success": True}

# ---------------- Admin: Uploads ----------------
ALLOWED_IMAGE_EXT = {"jpg", "jpeg", "png", "webp", "gif"}
ALLOWED_VIDEO_EXT = {"mp4", "webm", "mov", "ogg"}

def _save_upload(file: UploadFile, subdir: str, allowed_ext: set) -> str:
    ext = (file.filename.rsplit(".", 1)[-1] or "").lower()
    if ext not in allowed_ext:
        raise HTTPException(status_code=400, detail=f"File type .{ext} not allowed")
    fname = f"{uuid.uuid4().hex}.{ext}"
    dest = UPLOADS_DIR / subdir / fname
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    return f"/uploads/{subdir}/{fname}"

@api_router.post("/admin/upload/image")
async def admin_upload_image(
    file: UploadFile = File(...),
    folder: str = Form("reviews"),
    _: dict = Depends(get_current_admin),
):
    if folder not in {"reviews", "doctors"}:
        raise HTTPException(status_code=400, detail="Invalid folder")
    rel_path = _save_upload(file, folder, ALLOWED_IMAGE_EXT)
    return {"url": rel_path}

@api_router.post("/admin/upload/video")
async def admin_upload_video(
    file: UploadFile = File(...),
    _: dict = Depends(get_current_admin),
):
    rel_path = _save_upload(file, "reviews", ALLOWED_VIDEO_EXT)
    return {"url": rel_path}

@api_router.get("/admin/stats")
async def admin_stats(_: dict = Depends(get_current_admin)):
    doctors_count = await db.doctors.count_documents({})
    services_count = await db.services.count_documents({})
    reviews_count = await db.reviews.count_documents({})
    inquiries_count = await db.inquiries.count_documents({})
    unresolved_inquiries = await db.inquiries.count_documents({"is_resolved": False})
    appointments_count = await db.appointments.count_documents({})
    pending_appointments = await db.appointments.count_documents({"status": "pending"})
    return {
        "doctors": doctors_count,
        "services": services_count,
        "reviews": reviews_count,
        "inquiries": inquiries_count,
        "unresolved_inquiries": unresolved_inquiries,
        "appointments": appointments_count,
        "pending_appointments": pending_appointments,
    }

# ---------------- Startup ----------------
@app.on_event("startup")
async def startup_seed():
    admin_email = os.environ['ADMIN_EMAIL'].lower()
    admin_password = os.environ['ADMIN_PASSWORD']
    existing = await db.users.find_one({"email": admin_email})
    if existing is None:
        await db.users.insert_one({
            "id": str(uuid.uuid4()),
            "email": admin_email,
            "password_hash": hash_password(admin_password),
            "name": "Admin",
            "role": "admin",
            "created_at": now_iso(),
        })
    elif not verify_password(admin_password, existing["password_hash"]):
        await db.users.update_one(
            {"email": admin_email},
            {"$set": {"password_hash": hash_password(admin_password)}},
        )
    await db.users.create_index("email", unique=True)
    await db.doctors.create_index("id", unique=True)
    await db.services.create_index("id", unique=True)
    await db.reviews.create_index("id", unique=True)
    await db.inquiries.create_index("id", unique=True)
    await db.appointments.create_index("id", unique=True)
    await db.appointments.create_index([("doctor_id", 1), ("appointment_date", 1), ("appointment_time", 1)])

    # Seed initial content if collections are empty
    if await db.services.count_documents({}) == 0:
        seed_services = [
            {"name": "Cardiology", "description": "Advanced cardiac care including diagnostics, interventional cardiology and cardiac surgery.", "icon": "Heart", "image_url": "https://images.unsplash.com/photo-1576091160550-2173dba999ef?w=800"},
            {"name": "Neurology", "description": "Comprehensive treatment for brain, spine, and nervous system disorders.", "icon": "Brain", "image_url": "https://images.unsplash.com/photo-1559757175-5700dde675bc?w=800"},
            {"name": "Pediatrics", "description": "Specialized healthcare for newborns, infants, children, and adolescents.", "icon": "Baby", "image_url": "https://images.unsplash.com/photo-1581594693702-fbdc51b2763b?w=800"},
            {"name": "Orthopedics", "description": "Bone, joint and muscle care with advanced surgical and non-surgical treatments.", "icon": "Bone", "image_url": "https://images.unsplash.com/photo-1530026405186-ed1f139313f8?w=800"},
            {"name": "Obstetrics & Gynecology", "description": "Complete women's health services from maternity to gynecological surgeries.", "icon": "Flower2", "image_url": "https://images.unsplash.com/photo-1551601651-2a8555f1a136?w=800"},
            {"name": "Emergency & Trauma", "description": "24/7 emergency response with state-of-the-art trauma care unit.", "icon": "Activity", "image_url": "https://images.unsplash.com/photo-1551076805-e1869033e561?w=800"},
        ]
        for s in seed_services:
            svc = Service(**s)
            await db.services.insert_one(svc.model_dump())

    if await db.doctors.count_documents({}) == 0:
        seed_doctors = [
            {"name": "Dr. Ravi Bhaskar", "specialty": "Pulmonology", "qualifications": "MD, DM Pulmonology", "experience_years": 18, "bio": "Senior interventional pulmonologist with extensive experience in respiratory care.", "photo_url": "https://images.pexels.com/photos/6762866/pexels-photo-6762866.jpeg"},
            {"name": "Dr. Anita Sharma", "specialty": "Cardiology", "qualifications": "MD, DM Cardiology, FACC", "experience_years": 22, "bio": "Renowned cardiologist specializing in interventional cardiac procedures.", "photo_url": "https://images.pexels.com/photos/32254658/pexels-photo-32254658.jpeg"},
            {"name": "Dr. Karthik Menon", "specialty": "Orthopedics", "qualifications": "MS Ortho, Fellowship Joint Replacement", "experience_years": 15, "bio": "Expert in joint replacement and sports injury management.", "photo_url": "https://images.unsplash.com/photo-1612349317150-e413f6a5b16d?w=800"},
            {"name": "Dr. Priya Iyer", "specialty": "Pediatrics", "qualifications": "MD Pediatrics", "experience_years": 12, "bio": "Dedicated pediatrician with a gentle approach to child healthcare.", "photo_url": "https://images.unsplash.com/photo-1594824476967-48c8b964273f?w=800"},
        ]
        for d in seed_doctors:
            doc = Doctor(**d)
            await db.doctors.insert_one(doc.model_dump())

    if await db.reviews.count_documents({}) == 0:
        seed_reviews = [
            {"patient_name": "Lakshmi R.", "rating": 5, "treatment": "Cardiac Surgery", "review_text": "The cardiac team at Magna Hospital saved my father's life. The care, compassion and expertise we received was beyond words.", "photo_url": "https://images.unsplash.com/photo-1662850886700-4ec19bd30d11?w=600"},
            {"patient_name": "Suresh Kumar", "rating": 5, "treatment": "Knee Replacement", "review_text": "Excellent orthopedic care. I am walking pain-free for the first time in years. Highly recommended.", "photo_url": "https://images.unsplash.com/photo-1484863137850-59afcfe05386?w=600"},
            {"patient_name": "Meera Joseph", "rating": 5, "treatment": "Maternity Care", "review_text": "The maternity ward staff made my delivery a beautiful experience. World-class facilities with a personal touch.", "photo_url": "https://images.unsplash.com/photo-1581579186966-77c4abe9bee0?w=600"},
        ]
        for r in seed_reviews:
            rv = Review(**r)
            await db.reviews.insert_one(rv.model_dump())

    logger.info("Seed data ensured.")

app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
