# 🏠 परिवार · Parivaar — Family Voice Assistant

**Sarvam Year-End Hackathon · Track: Resolution — Call Family More**

> **Demo video:** https://youtu.be/K8uYX0dJcoo  
> **Live app:** https://parivaar-app.netlify.app  
> **Backend API:** https://parivaar-api-3e4o.onrender.com (`/health`)  
> **Status:** Shipped — Day 5 (29 Dec 2026)  
> _Note: Render free tier may take ~30–60s to wake on the first request after idle._

Parents and grandparents speak Hindi, Marathi, or Hinglish. Parivaar listens,
sets medicine / walk / bill reminders, takes voice messages for family with
translation both ways, nudges you to call when it's been a while — and replies
by voice, in their language. Built elder-first: one large iridescent voice orb,
high-contrast trilingual labels (Hindi / Marathi / English), large touch
targets (≥44px), no login, and no typing required.

> **Day 5 Shipped (29 Dec 2026):** Full live family voice assistant powered by
> **Sarvam Saaras** (`saaras:v4`), **Sarvam 105B** (`sarvam-105b`), **Mayura**
> (`mayura:v1`), and **Bulbul** (`bulbul:v4-flash`) — deployed live at
> https://parivaar-app.netlify.app with recorded demo at
> https://youtu.be/K8uYX0dJcoo.

## Architecture

```
┌─────────────────────────────┐        ┌──────────────────────────────┐
│  Frontend (Vite / React)    │  REST  │  Backend (FastAPI / Python)  │
│  React + TypeScript + TW v4 │ ─────► │  /health                     │
│  MediaRecorder (WebM/Opus)  │ ◄───── │  /api/transcribe  /api/speak │
│  Home / Reminders /         │        │  /api/family  /api/reminders │
│  Messages / Family views    │        │  /api/messages               │
└─────────────────────────────┘        └──────────┬───────────────────┘
                                                  │
                              ┌───────────────────┼───────────────────┐
                              ▼                   ▼                   ▼
                        Sarvam AI APIs      PostgreSQL (Neon)   SQLite (local)
```

## How Sarvam models are used

| Model | Role in Parivaar | Status |
| --- | --- | --- |
| **Saaras v4** (`saaras:v4`) | Speech-to-text for Hindi / Marathi / Hinglish voice input | ✅ Day 1 (Live) |
| **Bulbul v4 Flash** (`bulbul:v4-flash`) | Speaks replies back in the elder's language | ✅ Day 1 (Live) |
| **Sarvam 105B** (`sarvam-105b`) | Intent understanding via Structured Outputs (`POST /v2/chat/completions`, strict JSON schema) | ✅ Day 2 (Live + Mock) |
| **Mayura** (`mayura:v1`) | Modern-colloquial family message translation (`hi/mr ↔ en`, `POST /translate`) | ✅ Day 3 (Live + Mock) |

One Sarvam API key covers all models. The key lives strictly server-side in
`backend/.env` and is never committed or exposed to the browser.

## Run locally

### With your real Sarvam API key

```bash
# Backend (Terminal 1)
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # add your real SARVAM_API_KEY (never commit .env)
.venv/bin/python -m uvicorn app.main:app --reload --port 8000

# Frontend (Terminal 2)
cd frontend
npm install --legacy-peer-deps
npm run dev   # http://localhost:5173
```

### Mock mode (no API key required)

```bash
cd backend
SARVAM_MOCK=1 .venv/bin/python -m uvicorn app.main:app --reload --port 8000
```

Tap the mic orb, speak, stop — mock mode returns a canned Hindi transcript and
a soft chime WAV reply, proving the full loop without spending API credits.

## API endpoints

| Endpoint | What it does |
| --- | --- |
| `GET /health` | Server health, mock mode, API key configured |
| `POST /api/transcribe` | Audio upload → Saaras v4 transcript (normalizes `;codecs=...` MIME types) |
| `POST /api/intent` | Transcript + language → Sarvam 105B structured intent → creates reminder/message or answers `ask_last_called` from DB |
| `POST /api/speak` | Text + language → Bulbul v4 Flash audio (base64 WAV) |
| `GET / POST /api/family` | List / add family members (seeded on first use) |
| `PATCH /api/family/{id}/talked` | Mark "spoke today" (drives the AI Insight call nudge) |
| `DELETE /api/family/{id}` | Remove member (messages cascade, reminders preserved) |
| `GET / POST /api/reminders` | List / create reminders (`title`, `person_id?`, `due_at`) |
| `PATCH / DELETE /api/reminders/{id}` | Toggle done / delete |
| `GET /api/messages?person_id=` | List messages, optionally filtered per person |
| `POST / DELETE /api/messages/{id}` | Send / delete a family message |
| `POST /api/translate` | Text + source/target (`hi-IN`, `mr-IN`, `en-IN`, ≤1,000 chars) → Mayura `modern-colloquial` translation |
| `POST /api/messages/{id}/translate` | Translate an existing stored message to English (idempotent) |

Storage: SQLAlchemy — SQLite (`backend/parivaar.db`) locally when
`DATABASE_URL` is unset/empty, PostgreSQL on Neon in production.

### Clean demo seed (idempotent & safe)

On startup (`PARIVAAR_SEED_DEMO=1`, default), each table is seeded **only when empty**:
- 4 family members (`Mummy`, `Papa`, `Dadi`, `Jivhesh`) with realistic `last_talked_at` offsets
- 3 **upcoming** reminders computed relative to `now` in Asia/Kolkata (`IST`), never hardcoded past dates
- 3 warm messages with English translations

Restarting against a database with real rows never wipes or duplicates data. To explicitly reset local demo data:

```bash
cd backend && .venv/bin/python -m app.seed --confirm-reset-demo
```

## Deploy (Netlify + Render + Neon)

1. **Neon (PostgreSQL)** — create a database and copy its connection string (with `?sslmode=require`).
2. **Render (Backend Web Service)** — Root Directory: `backend`, Runtime: Python (`PYTHON_VERSION=3.12.7` set on Render; `backend/runtime.txt` pins `3.13.0` for local reference).
   - Build command: `pip install -r requirements.txt`
   - Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - Env vars (names only): `PYTHON_VERSION` (`3.12.7`), `DATABASE_URL`, `SARVAM_API_KEY`, `SARVAM_MOCK` (`0` for real API, `1` for demo mock), `CORS_ORIGINS` (your Netlify URL), `PARIVAAR_SEED_DEMO` (`1`)
   - _Cold-start note:_ On Render's free tier, the first load after idle may take **~30–60 seconds** while the backend wakes up.
3. **Netlify (Frontend Site)** — Base directory: `frontend`.
   - Build command: `npm run build`
   - Publish directory: `dist`
   - Env var (name only): `VITE_API_BASE_URL` (your Render service URL, no trailing slash)
   - SPA redirects are already configured via `frontend/public/_redirects` (`/* /index.html 200`).

## Tests & build

```bash
# Backend (79 tests — hermetic via PARIVAAR_DISABLE_DOTENV=1 and PARIVAAR_SEED_DEMO=0 in conftest.py)
cd backend && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q

# Frontend (33 tests + production build)
cd frontend && npm test && npm run build
```

## Day 1 verification highlights
- Live **Saaras v4** STT verified with `audio/webm;codecs=opus` (normalized to `audio/webm`) and `audio/wav`.
- Live **Bulbul v4 Flash** TTS verified returning playable base64 WAV audio.
- Full **Desktop (1440×900)** and **Android (390×844)** visual review completed: zero horizontal overflow, zero console errors, zero page errors, `Inter` + `Noto Sans Devanagari` loaded.

## Day 2 demo sentences (voice or typed)

1. `"Mummy ko kal subah 9 baje dawai yaad dilana"` → creates reminder tomorrow `09:00+05:30`, Hindi confirmation spoken back
2. `"उद्या सकाळी ९ वाजता आईला औषधाची आठवण कर"` → creates reminder tomorrow `09:00+05:30`, Marathi confirmation spoken back
3. `"Papa ko bolo main kal aa raha hoon"` → creates message for Papa in DB
4. `"Mummy se last kab baat hui thi?"` → answers from real DB `last_talked_at` data (never invented)
5. `"Kal dawai yaad dilana"` → asks clarifying time question, creates nothing

## Day 3 demo sentences (Mayura translation — both directions)

1. Hindi → English: `"मम्मी ने कहा है कि रविवार को घर पर पूजा है, तुम समय पर आ जाना"` → English translation stored on message
2. Marathi → English: `"आई म्हणाली की उद्या सकाळी लवकर फोन कर"` → English translation
3. English → Marathi reply bridge: `"I will reach home by Sunday evening, don't worry"` → Marathi, spoken via Bulbul
4. English → Hindi reply bridge: `"Please take your medicine after dinner"` → Hindi, spoken via Bulbul
5. Adversarial checks: 1,001-char input rejected (`400`), `hi-IN → hi-IN` rejected (`400`), empty text rejected (`400`)

## Products used
**Saaras · Sarvam 105B · Mayura · Bulbul**

## Roadmap

- **25 Dec (Day 1)** — Core voice loop (Saaras v4 → Bulbul v4 Flash), Family/Reminders/Messages CRUD, polished trilingual responsive UI ✅
- **26 Dec (Day 2)** — Sarvam 105B intent parsing with Structured Outputs → real reminders/messages/last-called answers + spoken confirmation ✅
- **27 Dec (Day 3)** — Mayura `modern-colloquial` two-way translation on messages + English → Hindi/Marathi Reply Bridge spoken via Bulbul ✅
- **28 Dec (Day 4)** — Clean relative-time IST demo seed, past/upcoming separation, deployed live to Netlify + Render + Neon, stranger-eye checkup ✅
- **29 Dec (Day 5)** — Shipped with demo video (https://youtu.be/K8uYX0dJcoo), live app (https://parivaar-app.netlify.app), final verification, and submission ✅

## Scope guardrails

No real phone calls, no WhatsApp integration, no accounts/login, no
multi-family support, no medicine database. One family, one button, one job:
help us call family more.

## AI-assistance disclosure

This project is pair-built with AI assistance for architecture, coding, and
testing, directed and reviewed by **Jivhesh Dharankar**, who tests, commits,
and submits. Sarvam AI models power the voice features described above.
