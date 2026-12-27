# 🏠 परिवार · Parivaar — Family Voice Assistant

**Sarvam Year-End Hackathon · Track: Resolution — Call Family More**

Parents and grandparents speak Hindi, Marathi, or Hinglish. Parivaar listens,
sets medicine / walk / bill reminders, takes voice messages for family with
translation both ways, nudges you to call when it's been a while — and replies
by voice, in their language. Built elder-first: one large iridescent voice orb,
high-contrast trilingual labels (Hindi / Marathi / English), large touch
targets (≥44px), no login, and no typing required.

> **Day 1 Complete (25 Dec 2026):** Live end-to-end voice loop with **Sarvam
> Saaras v4** (STT) + **Bulbul v4 Flash** (TTS), full **Family / Reminders /
> Messages** CRUD backed by SQLAlchemy (SQLite locally, Neon PostgreSQL in
> production), polished desktop & mobile UI (`Inter` + `Noto Sans Devanagari`,
> WCAG AA contrast, loading skeletons, friendly error states), and 28/28
> passing automated tests.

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
`DATABASE_URL` is unset/commented out, PostgreSQL on Neon in production.

## Tests & build

```bash
# Backend (45 tests — hermetic via PARIVAAR_DISABLE_DOTENV=1 in conftest.py)
cd backend && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q

# Frontend (21 tests + production build)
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
- **28 Dec (Day 4)** — Elder-friendly polish, error handling, deploy live link
- **29 Dec (Day 5)** — Demo video, final verification, submit

## Scope guardrails

No real phone calls, no WhatsApp integration, no accounts/login, no
multi-family support, no medicine database. One family, one button, one job:
help us call family more.

## AI-assistance disclosure

This project is pair-built with AI assistance for architecture, coding, and
testing, directed and reviewed by **Jivhesh Dharankar**, who tests, commits,
and submits. Sarvam AI models power the voice features described above.
