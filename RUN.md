# Running the App

## Redis (required by backend, only if not already running)
```powershell
docker run -d --name ssb-redis -p 6379:6379 redis:7-alpine
```

## Backend
```powershell
cd backend
$env:REDIS_URL="redis://localhost:6379/0"
$env:CELERY_BROKER_URL="redis://localhost:6379/1"
$env:CELERY_RESULT_BACKEND="redis://localhost:6379/2"
.\.venv\Scripts\python.exe -m uvicorn app:app --host 0.0.0.0 --port 8000 --reload
```

## Frontend
```powershell
cd frontend
npm run dev
```
