# Adhikar Setu - Backend API

This directory contains the FastAPI backend service for **Adhikar Setu**, an AI-powered personalized government scheme information and recommendation system.

---

## 📁 Directory Structure

```text
backend/
├── app/
│   ├── __init__.py
│   ├── main.py              # Application entrypoint & FastAPI initialization
│   ├── core/
│   │   ├── __init__.py
│   │   └── config.py        # Centralized app configuration & settings
│   ├── api/
│   │   ├── __init__.py
│   │   └── v1/
│   │       ├── __init__.py
│   │       └── router.py    # Versioned API routes & health check endpoint
│   ├── schemas/             # Request & response Pydantic schemas (Future)
│   ├── models/              # Database models (Future)
│   ├── database/            # Database connection & session handlers (Future)
│   ├── repositories/        # Data access layer (Future)
│   ├── services/            # Business logic & scheme matching services (Future)
│   ├── ai/                  # RAG, LLM, & Vector Search integrations (Future)
│   └── tests/               # Backend unit and integration tests (Future)
├── .env.example             # Example environment configuration
├── .gitignore               # Git ignore rules for backend
├── requirements.txt         # Minimum Python dependencies
└── README.md                # Backend documentation
```

---

## 🛠️ Setup & Installation

### 1. Create and Activate Virtual Environment

From the `backend` directory:

```bash
# Navigate to backend directory
cd backend

# Create a virtual environment
python3 -m venv .venv

# Activate virtual environment
# On macOS/Linux:
source .venv/bin/activate
# On Windows (PowerShell):
# .venv\Scripts\Activate.ps1
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

### 3. Environment Setup

Copy `.env.example` to create a local `.env` file:

```bash
cp .env.example .env
```

---

## 🚀 Running the Application

To run the backend server locally with hot-reloading:

### Option A: From Repository Root (Recommended — Unified Security & API Entrypoint)
```bash
uvicorn backend.main:app --reload
```

### Option B: Sprint 2 App Entrypoint (Also Protected by Shared CORS & Security Middleware)
```bash
uvicorn app.main:app --reload --app-dir backend
```

> **Production Security Note:** When running with `APP_ENV=production`, you **must** set a strong non-placeholder `AUTH_SECRET_KEY` (32+ chars), set `DEBUG=False`, configure explicit `ALLOWED_ORIGINS` (wildcards are blocked in production), and configure `ALERT_API_KEY` + `FIREBASE_CREDENTIALS_PATH` / `MONGODB_URI` in `.env`. Both `backend.main:app` and `backend.app.main:app` enforce login, ownership checks, CORS policy, and HTTP security headers consistently.

---

## 🌐 Interactive API Documentation

Once the server is running, you can access:

* **Root Endpoint**: [http://127.0.0.1:8000/](http://127.0.0.1:8000/)
* **Health Check**: [http://127.0.0.1:8000/api/v1/health](http://127.0.0.1:8000/api/v1/health)
* **Interactive API Docs (Swagger UI)**: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
* **ReDoc Documentation**: [http://127.0.0.1:8000/redoc](http://127.0.0.1:8000/redoc)

---

## 📡 API Endpoints Overview

### 1. Citizen Profile Management (`/api/profile`)
* `POST /api/profile`: Create a new citizen profile (demographics, income, location, category).
* `GET /api/profile/{profile_id}`: Retrieve a citizen profile by its unique ID.
* `PUT /api/profile/{profile_id}`: Update specific fields of an existing citizen profile.
* `GET /api/profile`: List stored citizen profiles with pagination (`skip`, `limit`).

### 2. Scheme Search & Discovery (`/api/schemes`)
* `GET /api/schemes/search`: Search and filter government schemes by keyword (`q`), category (`category`), and state (`state`), with pagination (`page`, `limit`).
* `GET /api/schemes/{scheme_id}`: Retrieve comprehensive details of a scheme by ID.
* `GET /api/schemes`: Retrieve all schemes (backward compatibility).

### 3. Personalized Recommendations & Eligibility (`/api`)
* `GET /api/profile/{profile_id}/recommendations`: Get personalized, ranked scheme recommendations based on citizen eligibility criteria (`min_score`, `category`, `limit`).
* `POST /api/recommendations`: Calculate personalized recommendations for an ad-hoc profile payload (guest discovery without prior database registration).
* `POST /api/schemes/{scheme_id}/check-eligibility`: Perform detailed eligibility audit for a specific scheme against a citizen profile.

### 4. Authentication, Data Security & Citizen Alerts (`/api`)
* `POST /api/auth/register` & `POST /api/auth/login`: Authenticate citizen accounts using PBKDF2-HMAC-SHA256 password verification and signed HS256 JWT Bearer tokens.
* `GET /api/auth/me`: Verify current Bearer access token and inspect authenticated identity.
* `POST /api/citizen/notify`: Dispatch Firebase Cloud Messaging (FCM) push alerts (protected via constant-time `X-API-Key` header check).


