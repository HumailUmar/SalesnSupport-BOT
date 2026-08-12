# Development Mode Guide

This guide explains how to run the application in development mode with separate frontend and backend servers.

## Quick Start

### 1. Start Backend (Terminal 1)

```powershell
cd backend
.\START_BACKEND.ps1
```

Backend will run on: **http://localhost:8000**

### 2. Start Frontend (Terminal 2)

```powershell
cd frontend
npm run dev
```

Frontend will run on: **http://localhost:3000**

### 3. Access Application

Open your browser: **http://localhost:3000**

## Architecture

```
┌──────────────────────────────────────────┐
│  Browser: http://localhost:3000          │
└──────────────────┬───────────────────────┘
                   │
                   ▼
┌──────────────────────────────────────────┐
│  Vite Dev Server (Port 3000)             │
│  ├─ React SPA with Hot Reload            │
│  └─ Proxy: /api/* → localhost:8000       │
└──────────────────┬───────────────────────┘
                   │ API Proxy
                   ▼
┌──────────────────────────────────────────┐
│  FastAPI Backend (Port 8000)             │
│  ├─ REST API Endpoints                   │
│  └─ Uvicorn with Hot Reload              │
└──────────────────────────────────────────┘
```

## How It Works

### Frontend (Port 3000)
- Vite development server with hot module replacement
- Automatic page reload on file changes
- API calls proxied to backend (configured in `vite.config.ts`)

### Backend (Port 8000)
- FastAPI with uvicorn auto-reload
- Automatic server restart on Python file changes
- Serves API endpoints only

### API Proxy
The `vite.config.ts` configures proxy rules:

```typescript
proxy: {
  '/api': {
    target: 'http://localhost:8000',
    changeOrigin: true,
  },
  '/console': {
    target: 'http://localhost:8000',
    changeOrigin: true,
  },
}
```

When frontend makes a request to `/api/v1/dashboard/stats`, Vite proxies it to `http://localhost:8000/api/v1/dashboard/stats`.

## Environment Variables

### Backend (.env)
```bash
# Database
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/sales_bot

# Redis
REDIS_URL=redis://localhost:6379/0

# CORS (allow frontend dev server)
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000

# App Settings
APP_ENV=development
APP_DEBUG=true
```

### Frontend (.env)
```bash
# API URL (explicitly set for clarity)
VITE_API_URL=http://localhost:8000
VITE_WS_URL=ws://localhost:8000
```

## Prerequisites

### Database
You need PostgreSQL running. Options:

#### Option 1: Docker (Recommended)
```powershell
cd backend
docker-compose -f docker-compose.db-only.yml up -d
```

This starts PostgreSQL on port 5432.

#### Option 2: Local PostgreSQL
Install PostgreSQL and create a database:
```sql
CREATE DATABASE sales_bot;
```

### Redis
You need Redis running. Options:

#### Option 1: Docker (Recommended)
```powershell
docker run -d -p 6379:6379 redis:7-alpine
```

#### Option 2: Local Redis
Install Redis for Windows or use WSL.

## Database Migrations

Run migrations before starting the backend:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
alembic upgrade head
```

## Testing the Setup

### 1. Check Backend Health
```powershell
curl http://localhost:8000/health
```

Expected response:
```json
{"status":"healthy","version":"1.0.0"}
```

### 2. Check API Docs
Open: http://localhost:8000/api/v1/docs

You should see the Swagger UI with all API endpoints.

### 3. Check Frontend
Open: http://localhost:3000

You should see the login page.

### 4. Check API Proxy
Open browser console on http://localhost:3000 and check network tab.
API calls to `/api/v1/*` should be sent to `localhost:8000`.

## Common Issues

### Backend fails to start

**Error: ModuleNotFoundError**
```powershell
# Install dependencies
cd backend
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Error: Database connection failed**
```powershell
# Check if PostgreSQL is running
docker ps | findstr postgres

# Or start it
cd backend
docker-compose -f docker-compose.db-only.yml up -d
```

**Error: Redis connection failed**
```powershell
# Check if Redis is running
docker ps | findstr redis

# Or start it
docker run -d -p 6379:6379 redis:7-alpine
```

### Frontend fails to start

**Error: npm not found**
```powershell
# Install Node.js from https://nodejs.org/
```

**Error: Module not found**
```powershell
# Install dependencies
cd frontend
npm install
```

### API calls return 404

1. **Check backend is running**: http://localhost:8000/health
2. **Check vite.config.ts proxy settings**
3. **Check browser console** for CORS errors
4. **Verify API endpoint exists** in backend

### CORS errors

If you see CORS errors in browser console:

1. Check backend `.env` has:
   ```bash
   CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
   ```

2. Restart backend after changing `.env`

### Login not working

1. **Create an admin user**:
   ```powershell
   cd backend
   .\.venv\Scripts\Activate.ps1
   python -c "from src.services.permissions.seed_roles_permissions import seed_roles_and_permissions; seed_roles_and_permissions()"
   ```

2. **Check database** has tables:
   ```powershell
   alembic upgrade head
   ```

3. **Check API endpoint**:
   ```powershell
   curl -X POST http://localhost:8000/console/api/auth/login `
     -H "Content-Type: application/json" `
     -d '{"email":"admin@example.com","password":"admin123"}'
   ```

### Data not loading in dashboard

1. **Check backend logs** for errors
2. **Verify dashboard endpoint** exists: http://localhost:8000/api/v1/engine-room/dashboard/stats
3. **Check browser console** for errors
4. **Verify database** has data

## Hot Reload

### Frontend
- Save any `.tsx`, `.ts`, `.css` file
- Page automatically reloads
- State is preserved with React Fast Refresh

### Backend
- Save any `.py` file
- Uvicorn automatically restarts
- Takes ~2-3 seconds

## Stopping Services

### Backend
Press `Ctrl+C` in the backend terminal

### Frontend
Press `Ctrl+C` in the frontend terminal

### Database & Redis
```powershell
cd backend
docker-compose -f docker-compose.db-only.yml down
```

## Development Workflow

```powershell
# Morning: Start everything
cd backend
docker-compose -f docker-compose.db-only.yml up -d  # Database & Redis
.\START_BACKEND.ps1                                 # Terminal 1

cd ../frontend
npm run dev                                         # Terminal 2

# Work on code
# Files auto-reload on save

# Evening: Stop everything
# Ctrl+C in both terminals
cd backend
docker-compose -f docker-compose.db-only.yml down
```

## VS Code Setup

### Recommended Extensions
- Python
- Pylance
- ESLint
- Prettier
- Tailwind CSS IntelliSense
- TypeScript Vue Plugin (Volar)

### Multi-Terminal Setup
1. Open project in VS Code
2. Split terminal (Ctrl+Shift+5)
3. Terminal 1: `cd backend && .\START_BACKEND.ps1`
4. Terminal 2: `cd frontend && npm run dev`

## Port Reference

| Service | Port | URL |
|---------|------|-----|
| Frontend Dev | 3000 | http://localhost:3000 |
| Backend API | 8000 | http://localhost:8000 |
| PostgreSQL | 5432 | localhost:5432 |
| Redis | 6379 | localhost:6379 |
| API Docs | 8000 | http://localhost:8000/api/v1/docs |

## Next Steps

1. **Create test data**: Use Postman collection or API docs
2. **Explore API**: http://localhost:8000/api/v1/docs
3. **Build features**: Edit files in `frontend/src/` and `backend/src/`
4. **Run tests**: `pytest` in backend, `npm test` in frontend

---

**For production deployment with single port (8000), see [APPLICATION_SETUP.md](APPLICATION_SETUP.md)**
