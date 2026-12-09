# Prompt Document: Login Authentication Page & Google Sign-In for SRP

> Copy and use this prompt document with an AI coding agent to implement full user authentication (Email/Password, Sign-In with Google, and DPDP-compliant Pseudonymous Guest access) seamlessly integrated into the existing **SRP** codebase.

---

## Objective

Implement a complete, production-ready **Login & Registration Authentication system** with **Sign-In with Google** for the existing **SRP — 3-D Crowdsourced Waterlogging & Obstacle-Aware Navigation Map** project.

The implementation must integrate cleanly with the existing FastAPI + PostgreSQL/PostGIS + Redis backend (`backend/`) and React + TypeScript + Tailwind + MapLibre GL JS frontend (`frontend/`), while preserving the project's **DPDP Act (2023) Privacy-by-Design** principles (public map reports display only a user's `pseudonym`, never their email or real name).

---

## Existing Codebase Context to Respect

- **Backend Entry & Routers:** `backend/app/main.py` already mounts `/auth` (`backend/app/api/auth.py`).
- **Auth Helpers & Dependencies:** `backend/app/services/auth.py` (`python-jose` JWT helpers) and `backend/app/api/deps.py` (`get_current_user`, `UserDep`, `SessionDep`, `RedisDep`).
- **Database Models & Migrations:** `backend/app/models/schemas.py` (`User` table currently has `id`, `pseudonym`, `reputation`, `report_count`, `created_at`) and `backend/alembic/`.
- **Installed Python Packages (`backend/requirements.txt`):** Already includes `python-jose[cryptography]`, `passlib[bcrypt]`, `httpx`, and `redis`. Add `google-auth` (or verify Google ID tokens via `google-auth` / Google JWKS).
- **Frontend (`frontend/`):** React 18 + TypeScript + Vite + Tailwind CSS (`slate-950` / `cyan-600` dark theme) + `lucide-react`. API wrapper is in `frontend/src/lib/api.ts`; main layout and header are in `frontend/src/App.tsx`.

---

## Detailed Implementation Requirements

### 1. Database Schema & Migration (`backend/app/models/schemas.py` & `backend/alembic/`)

Extend the `User` SQLAlchemy model without breaking existing `reports` foreign keys:
- `email`: `String(255)`, `unique=True`, `nullable=True`, `index=True` (nullable to still support pseudonymous guest accounts)
- `password_hash`: `String(255)`, `nullable=True` (null for Google OAuth or guest users)
- `auth_provider`: `String(32)`, `default="local"`, `nullable=False` (`"local"` | `"google"` | `"anonymous"`)
- `google_sub`: `String(255)`, `unique=True`, `nullable=True`, `index=True`
- `avatar_url`: `Text`, `nullable=True`
- `role`: `String(32)`, `default="user"`, `nullable=False` (`"user"` | `"moderator"`)
- `is_active`: `Boolean`, `default=True`, `nullable=False`
- `dpdp_consent`: `Boolean`, `default=False`, `nullable=False`
- `dpdp_consent_at`: `DateTime(timezone=True)`, `nullable=True`
- `last_login_at`: `DateTime(timezone=True)`, `nullable=True`

Create an Alembic migration (`backend/alembic/versions/0002_add_user_auth_fields.py`) with clean `upgrade()` and `downgrade()` steps.

---

### 2. Backend Auth Service & Endpoints (`backend/app/services/auth.py`, `backend/app/api/auth.py`, `backend/app/api/deps.py`)

#### Password & Token Utilities (`backend/app/services/auth.py`)
- Implement `hash_password(password: str) -> str` and `verify_password(plain: str, hashed: str) -> bool` using `passlib.context.CryptContext(schemes=["bcrypt"], deprecated="auto")`.
- Support issuing **short-lived Access JWTs** (e.g., 60 min) and **Refresh JWTs** (e.g., 30 days) with `token_type` (`"access"` | `"refresh"`), `jti` (UUID), `sub` (integer `user.id` as string), `pseudonym`, and `role`.
- Implement **Google ID Token Verification** (`verify_google_id_token(id_token: str) -> dict`):
  - Validate signature, expiration, issuer (`accounts.google.com` / `https://accounts.google.com`), and audience (`GOOGLE_CLIENT_ID` env var) using `google.oauth2.id_token.verify_oauth2_token` (or Google JWKS via `httpx`).
  - Require `email_verified == True`; raise `401 Unauthorized` on invalid/expired/mismatched tokens.
- Implement Redis-backed refresh token / `jti` revocation (`revoke_token`, `is_token_revoked`) with graceful fallback if Redis is unavailable in local dev/tests.

#### API Endpoints (`backend/app/api/auth.py`)
1. `POST /auth/register`
   - Body: `{ email, password, pseudonym, dpdp_consent }`
   - Validates email format, password strength (min 8 chars), unique email/pseudonym, and `dpdp_consent == True`.
   - Inserts `User(auth_provider="local", ...)` and returns `{ access_token, refresh_token, token_type: "bearer", user }`.
2. `POST /auth/login`
   - Body: `{ email, password }`
   - Verifies email + bcrypt password hash, updates `last_login_at`, rejects deactivated or Google-only accounts without a password with a clear error message, and returns tokens + `user`.
3. `POST /auth/google`
   - Body: `{ id_token, dpdp_consent? }`
   - Verifies the Google `id_token`.
   - Looks up user by `google_sub` first, then by `email` (linking `google_sub` and `avatar_url` if an existing local account shares the verified email).
   - If new user: generates a clean, collision-free pseudonymous handle (e.g., `commuter_<short_id>`) so their real Google name/email is **never** exposed publicly on map hazard pins, sets `auth_provider="google"`, and saves `dpdp_consent_at`.
   - Returns `{ access_token, refresh_token, token_type: "bearer", user, is_new_user }`.
4. `POST /auth/token` *(preserve backwards compatibility for guest / drill mode)*
   - Issues a pseudonymous guest JWT (`auth_provider="anonymous"`), ensuring a corresponding `User` row exists in PostgreSQL so `reports.user_id` foreign keys always resolve cleanly.
5. `POST /auth/refresh`
   - Body: `{ refresh_token }` — validates refresh token, checks Redis revocation list, and returns a new `access_token`.
6. `POST /auth/logout`
   - Revokes the provided `refresh_token` in Redis and returns `{ "ok": true }`.
7. `GET /auth/me` & `PATCH /auth/me`
   - `GET`: Returns current authenticated user (`id`, `pseudonym`, `email`, `avatar_url`, `auth_provider`, `reputation`, `report_count`, `role`, `dpdp_consent`).
   - `PATCH`: Allows updating `pseudonym` (validating uniqueness and length 3–32 chars).

#### Dependencies & Route Protection (`backend/app/api/deps.py`)
- Refactor `get_current_user` to use `decode_token` from `app.services.auth` (remove duplicate `JWT_SECRET` import from `app.main`), returning `{ user_id, pseudonym, role, auth_provider, authenticated }`.
- Add `require_authenticated_user` (raises `401` if `authenticated is False`) and `require_moderator` (raises `403` if `role != "moderator"`).
- Protect `GET /api/v1/moderator/queue` (and moderation actions) with `require_moderator`, and link `POST /api/v1/reports` + confirm/clear votes to the authenticated `user_id` (falling back to guest token only if explicitly allowed by config `ALLOW_ANONYMOUS_REPORTS=true`).

---

### 3. Frontend Login Page & Google Sign-In (`frontend/src/`)

#### Auth State & API Client (`frontend/src/context/AuthContext.tsx` & `frontend/src/lib/api.ts`)
- Create `AuthContext` managing:
  - `user`, `accessToken`, `refreshToken`, `isAuthenticated`, `isLoading`
  - `loginWithEmail(email, password)`
  - `registerWithEmail(email, password, pseudonym, dpdpConsent)`
  - `loginWithGoogle(idToken, dpdpConsent)`
  - `continueAsGuest(pseudonym?)`
  - `logout()`
  - Persist session securely in `localStorage` and hydrate via `GET /auth/me` on app startup.
- Update `request()` in `frontend/src/lib/api.ts`:
  - Automatically inject `Authorization: Bearer <accessToken>` on outgoing requests when a token is stored.
  - On `401 Unauthorized`, attempt one silent `POST /auth/refresh`; if refresh fails, clear auth state and prompt sign-in.

#### Login & Sign-Up Page UI (`frontend/src/components/AuthPage.tsx`)
Design a polished, responsive authentication screen matching the existing `slate-950` / `cyan-500` dark theme of SRP:
- **Layout:** Split or centered glassmorphic card over a subtle 3D topographic/monsoon-grid backdrop with SRP branding (*"Crowdsourced Waterlogging Map & Flood-Aware Navigation"*).
- **Mode Switcher:** Clean tabs for **Sign In** and **Create Account**.
- **Sign In Tab:**
  - Email input + Password input (with show/hide password toggle).
  - Submit button with spinner & inline server error banner.
- **Create Account Tab:**
  - Public **Pseudonym** input (helper text: *"Shown publicly on hazard reports; your email stays private"*).
  - Email + Password + Confirm Password inputs with client-side validation.
  - Required **DPDP Privacy Consent** checkbox summarizing face/plate blurring, 30-day image expiry, and pseudonymous reporting.
- **Sign-In with Google Integration:**
  - Load Google Identity Services (`https://accounts.google.com/gsi/client`) or `@react-oauth/google` using `VITE_GOOGLE_CLIENT_ID`.
  - Render a themed **"Sign in with Google"** button below a `"or continue with"` divider.
  - Handle the Google credential callback by calling `POST /auth/google` and logging the user straight into the 3D map.
  - Show a graceful disabled/info state if `VITE_GOOGLE_CLIENT_ID` is not yet configured in `.env`.
- **Continue as Guest (Emergency Mode):**
  - Secondary link/button: *"Continue as Guest (Pseudonymous)"* calling `POST /auth/token` so commuters in urgent monsoon conditions can immediately view the 3D map and report hazards.

#### App Integration (`frontend/src/App.tsx`)
- Add route/view switching between the **Login Page** (`AuthPage`) and the **3-D Map Workspace**:
  - Users can sign in on the dedicated `/login` view (or default gate with a *"Browse Map as Guest"* option).
  - Update the top header bar in `App.tsx` to display the signed-in user's **avatar/initials, pseudonym, reputation badge** (e.g., `Rep: 1.0`), and a **Sign Out / Sign In** button.
  - If an unauthenticated visitor clicks **"Report Obstacle"**, **"Confirm Hazard"**, or **"Road is Clear"**, open the Auth prompt/page or seamlessly allow after login.

---

### 4. Configuration & Environment Variables

Update `.env.example`, `.env`, and `docker-compose.yml`:
```env
GOOGLE_CLIENT_ID=your-google-oauth-client-id.apps.googleusercontent.com
VITE_GOOGLE_CLIENT_ID=your-google-oauth-client-id.apps.googleusercontent.com
ACCESS_TOKEN_EXPIRE_MINUTES=60
REFRESH_TOKEN_EXPIRE_DAYS=30
ALLOW_ANONYMOUS_REPORTS=true
```
Update `README.md` with brief instructions on creating a Google OAuth 2.0 Web Client ID in Google Cloud Console (adding `http://localhost:5173` to Authorized JavaScript Origins).

---

### 5. Automated Tests & Verification

1. **Backend Pytest Suite (`backend/tests/test_auth.py`):**
   - `POST /auth/register` creates user, hashes password (not plaintext), enforces DPDP consent, rejects duplicate emails.
   - `POST /auth/login` succeeds with valid credentials and fails (`401`) with wrong password.
   - `POST /auth/google` (mocking Google token verifier) creates a new user with an auto-generated `pseudonym` on first sign-in, links/reuses the same user on subsequent sign-in, and rejects invalid/unverified tokens.
   - `POST /auth/refresh` and `POST /auth/logout` issue and revoke refresh tokens properly.
   - `GET /auth/me` returns profile when authenticated and `401` when missing/invalid token.
2. **Frontend Build & Typecheck:**
   - Run `npm run build` (and `tsc --noEmit`) in `frontend/` with zero TypeScript or Vite bundling errors.
