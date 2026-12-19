# CodeXplain

Paste a code snippet, pick a language, and get a structured explanation: an overview, a step-by-step breakdown and the key concepts. It's a full-stack project with a React + TypeScript frontend and a Django REST Framework backend that calls Groq through a Celery worker.

**Live demo:** https://codexplain-coral.vercel.app

The API runs on Render's free tier, so the first request after a quiet period can take up to a minute while the service wakes up.

## What it does

- Explains code in 16 languages with markdown output
- Runs the Groq call in a Celery worker, so the API answers straight away and the frontend polls for the result
- Caches results in Redis by a hash of the language and code, so the same snippet doesn't cost a second API call
- Stores every request in PostgreSQL (status, tokens used, cache hit, timestamps)
- Rate-limits the explain endpoint with DRF throttling
- Token authentication (register, login, logout)
- One error format for the whole API, and structured logs
- Swagger docs at `/api/schema/swagger-ui/`
- Light and dark mode, copy to clipboard, and a live API status indicator

## How a request flows

1. The frontend sends the code to `POST /api/explanations/explain/`.
2. Django checks the throttle, validates the input and saves a `PENDING` row in PostgreSQL.
3. It queues a Celery task and returns `202` with a task ID.
4. The worker checks Redis. On a hit it reuses the stored answer. On a miss it calls Groq and caches the result.
5. The worker marks the row `COMPLETED`, or `FAILED` with a short message.
6. The frontend polls `GET /api/explanations/{id}/` until it sees one of those two.

## Project structure

```
codexplain/
  codexplain/        React 19, TypeScript, Vite, Tailwind CSS (the frontend)
  backend/
    config/          settings, urls, celery, wsgi
    explainer/       models, serializers, views, tasks, urls
    core/            shared exception handler
    docker-compose.yml
    requirements.txt
```

## Tech stack

| Part | Tools |
|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind CSS, react-markdown |
| API | Django 5, Django REST Framework, drf-spectacular |
| Data | PostgreSQL, Redis |
| Async | Celery |
| LLM | Groq (`openai/gpt-oss-20b` by default) |
| Hosting | Vercel (frontend), Render (API, PostgreSQL, Redis) |

## Run it locally

You need Node 20+, Python 3.10+, Docker Desktop and a free [Groq](https://console.groq.com) API key.

**1. Start PostgreSQL and Redis**

```bash
cd backend
docker compose up -d
```

**2. Start the API**

```bash
python -m venv venv
source venv/Scripts/activate   # Windows (Git Bash). On Mac/Linux: source venv/bin/activate
pip install -r requirements.txt
cp env.example .env            # then add your GROQ_API_KEY and DB password
python manage.py migrate
python manage.py runserver
```

**3. Start the worker (new terminal)**

```bash
cd backend
source venv/Scripts/activate
celery -A config worker --loglevel=info --pool=solo
```

**4. Start the frontend (new terminal)**

```bash
cd codexplain
cp .env.example .env
npm install
npm run dev
```

Open http://localhost:5173. The header should say **API LIVE**.

## Environment variables

**`backend/.env`**

| Variable | Notes |
|---|---|
| `DJANGO_SECRET_KEY` | Required in production |
| `DEBUG` | `True` locally, `False` in production |
| `ALLOWED_HOSTS` | Comma-separated hostnames |
| `GROQ_API_KEY` | Your Groq key. Never commit it. |
| `GROQ_MODEL` | Defaults to `openai/gpt-oss-20b` |
| `GROQ_MAX_TOKENS` | Defaults to 500 |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | PostgreSQL connection |
| `REDIS_URL` | Redis connection URL |
| `CORS_ALLOWED_ORIGINS` | Frontend origins, comma-separated |
| `THROTTLE_ANON`, `THROTTLE_USER`, `THROTTLE_AUTH` | Optional. Defaults: `10/hour`, `100/hour`, `20/hour` |

**`codexplain/.env`**

| Variable | Notes |
|---|---|
| `VITE_API_BASE_URL` | Backend URL, for example `http://localhost:8000/api` |

## API

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/explanations/explain/` | Submit code, returns `202` and a task ID |
| GET | `/api/explanations/{id}/` | Poll for the result |
| GET | `/api/explanations/` | History (signed-in users) |
| POST | `/api/auth/register/` | Create an account |
| POST | `/api/auth/login/` | Log in |
| POST | `/api/auth/logout/` | Log out |
| GET | `/api/auth/me/` | Current user |
| GET | `/api/health/` | Health check |

## Deployment notes

- The Celery worker runs in the same Render service as the API, which keeps the free tier working. A separate worker service would be cleaner.
- Render's free PostgreSQL expires about 30 days after it's created. Recreate it and update the `DB_*` variables when that happens.
- Anonymous users get 10 explanations per hour by default. Set `THROTTLE_ANON` to change it.
- The free instance sleeps when idle, so the first request after a pause is slow.

## Known limitations

- Rate limiting is per IP for anonymous users.
- There's no history page in the frontend yet. The API supports it.