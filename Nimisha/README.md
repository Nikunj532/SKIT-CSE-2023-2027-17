# Nimisha Mangal (Member 2) — Form 2 Deliverables & Architecture

This package contains the core backend services, schemas, and API routes developed by **Nimisha Mangal (Member 2)** for **Adhikar Setu**.

---

## 🎯 Assigned Responsibilities & Status (Form 2 Roadmap)

| S.No | User Story / Task | Timeline | Status | Deliverables |
|---|---|---|---|---|
| 1 | **DB Structure supports app data** | 05/09/26 – 18/09/26 | ✅ Completed | MongoDB entities (`ProfileInDB`), collection validators, indexing specifications, `docs/database_design.md` |
| 2 | **Citizens create/edit profile** | 19/09/26 – 09/10/26 | ✅ Completed | Citizen profile creation & editing APIs (`POST /api/profile`, `GET /api/profile/{id}`, `PUT /api/profile/{id}`, `GET /api/profile`), `ProfileService`, dual-tier persistence (MongoDB + JSON fallback) |
| 3 | **Citizens search schemes** | 09/10/26 – 30/10/26 | ✅ Completed | Scheme search and multi-facet filtering endpoint (`GET /api/schemes/search`), keyword text matching, category & state filtering, pagination |
| 4 | **Citizens get personalised results** | 30/10/26 – 20/11/26 | ✅ Completed | Recommendation engine (`RecommendationService`), multi-factor eligibility evaluation (geographic, income ceiling, age bounds, gender, occupation, social category, disability), `GET /api/profile/{id}/recommendations`, `POST /api/recommendations`, `POST /api/schemes/{id}/check-eligibility` |
| 5 | **Citizens alerted on schemes** | 20/11/26 – 11/12/26 | ✅ Completed | Firebase Admin SDK push notification integration (`AlertService`, `POST /api/citizen/notify` protected by constant-time `X-API-Key`) |
| 6 | **User data stays protected** | 11/12/26 – 02/01/27 | ✅ Implemented (due 25 Dec) | Security module (`Nimisha/services/security.py`), salted PBKDF2-HMAC-SHA256 password hashing (exact passwords, bounded iterations, auto-rehash on login), strict HS256 JWT verification, production `AUTH_SECRET_KEY` enforcement, `GET /api/auth/me`, profile ownership checks (`owner_user_id` + 64-bit `prof_` IDs), automatic strict login in `APP_ENV=production`, login throttling, gated `/demo-accounts`, shared CORS & HTTP security headers across both `backend/main.py` and `backend/app/main.py` |

---

## 📂 Architecture & Module Organization

```text
Nimisha/
├── api/
│   ├── __init__.py               # Exports profile_router, recommendation_router
│   ├── alert_routes.py           # Firebase push notification route (POST /citizen/notify)
│   ├── profile_routes.py         # Profile CRUD endpoints with ownership enforcement
│   └── recommendation_routes.py  # Eligibility check & personalized recommendation routes
├── schemas/
│   ├── __init__.py               # Schema package exports
│   ├── alert.py                  # Push notification request & response models
│   ├── profile.py                # Citizen profile Pydantic models, Mongo validator & indexes
│   └── recommendation.py         # Recommendation responses, match scores & eligibility models
└── services/
    ├── __init__.py               # Service package exports
    ├── alert_service.py          # Firebase Admin SDK configuration & FCM dispatch
    ├── profile_service.py        # Dual-tier citizen profile persistence (MongoDB / JSON file)
    ├── recommendation_service.py # Eligibility determination & scoring recommendation engine
    └── security.py               # PBKDF2 password hashing, HS256 JWT auth, ownership & API key guards
```

---

## 🧪 Testing & Verification

Comprehensive test suites covering 100% of the four milestone responsibilities:

1. `tests/test_nimisha_profile_api.py`:
   - Profile creation with field validations.
   - Profile retrieval, updates, and pagination.
   - MongoDB entity schema definitions, JSON Schema validators, and unique indexes.
   - Unit tests with mock MongoDB.

2. `tests/test_scheme_search_api.py`:
   - Full keyword search across name, description, and ministry.
   - Category filtering and state-based scheme inclusion.
   - Combined filters, pagination slicing, and input validation bounds.
   - Backward-compatible scheme list and graceful handling of missing datasets.

3. `tests/test_nimisha_recommendation_api.py`:
   - Personalized recommendations for student profiles (Post-Matric, Devnarayan, Chiranjeevi).
   - Targeted recommendations for farmers (PM-KISAN).
   - Geographic restriction enforcement (state schemes excluded for other state residents).
   - Income ceiling parsing and disqualification testing.
   - Ad-hoc recommendation endpoint for guest citizens (`POST /api/recommendations`).
   - Scheme eligibility check audit endpoint (`POST /api/schemes/{id}/check-eligibility`).

4. `tests/test_nimisha_alerts_api.py`:
   - Firebase Admin SDK initialization and FCM push dispatch (`POST /api/citizen/notify`).
   - `X-API-Key` guard validation (`401`) and unconfigured/SDK error handling (`503`, `502`).

5. `tests/test_nimisha_security_auth.py`:
   - Salted PBKDF2-HMAC-SHA256 password hashing and legacy hash verification.
   - Signed HS256 JWT issuance, verification, tamper rejection, and expiry checks (`GET /api/auth/me`).
   - Citizen profile & recommendation ownership enforcement (`401` / `403`), `AUTH_REQUIRE_LOGIN` mode, and HTTP security headers.

To run the complete milestone test suite:
```bash
python -m pytest -v
```
