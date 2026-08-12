# Single Port Integration - Frontend & Backend on Port 8000

## Overview

This application uses a **single-port architecture** where both the frontend (React SPA) and backend (FastAPI) run on port 8000. This eliminates CORS complexity and simplifies deployment.

## Architecture Diagram

```
┌─────────────────────────────────────────────────────────────┐
│                    Docker Container                         │
│                   (ssb-admin-backend)                       │
│                                                             │
│  ┌───────────────────────────────────────────────────────┐ │
│  │              FastAPI Application                       │ │
│  │                  (Port 8000)                          │ │
│  │                                                       │ │
│  │  ┌─────────────────────────────────────────────────┐ │ │
│  │  │  Route Handling:                                │ │ │
│  │  │                                                 │ │ │
│  │  │  /api/v1/*      → Backend API Endpoints       │ │ │
│  │  │  /console/*     → Console API Endpoints       │ │ │
│  │  │  /health        → Health Check                │ │ │
│  │  │  /ready         → Readiness Probe             │ │ │
│  │  │  /metrics       → Prometheus Metrics          │ │ │
│  │  │  /api/v1/docs   → API Documentation           │ │ │
│  │  │  /assets/*      → Static JS/CSS/Images        │ │ │
│  │  │  /*             → Frontend SPA (index.html)   │ │ │
│  │  └─────────────────────────────────────────────────┘ │ │
│  │                                                       │ │
│  │  ┌─────────────────────────────────────────────────┐ │ │
│  │  │  Static Files (from /app/backend/static):      │ │ │
│  │  │                                                 │ │ │
│  │  │  index.html     - React SPA entry point       │ │ │
│  │  │  assets/        - Compiled JS, CSS, images    │ │ │
│  │  └─────────────────────────────────────────────────┘ │ │
│  └───────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────┘
                            │
                            │ Port 8000
                            ▼
                  http://localhost:8000
```

## How It Works

### 1. Build Process

The `Dockerfile.combined` performs a multi-stage build:

```dockerfile
# Stage 1: Build Frontend
FROM node:18-alpine AS frontend-build
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build
# Output: /frontend/dist (static HTML, JS, CSS)

# Stage 2: Backend with Frontend
FROM python:3.11-slim
# ... install Python dependencies ...
COPY backend/ /app/backend/
COPY --from=frontend-build /frontend/dist /app/backend/static
# Frontend static files are now in /app/backend/static
```

### 2. Backend Configuration

In `backend/app.py`, the FastAPI app serves static files:

```python
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

static_dir = Path(__file__).parent / "static"

if static_dir.exists():
    # Mount static assets
    app.mount("/assets", StaticFiles(directory=str(static_dir / "assets")), name="static-assets")
    
    # Serve index.html for root
    @app.get("/", include_in_schema=False)
    async def serve_root():
        return FileResponse(static_dir / "index.html")
    
    # Serve index.html for all non-API routes (SPA routing)
    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_frontend(full_path: str):
        # Skip API routes
        if any(full_path.startswith(prefix) for prefix in [
            "api/", "console/", "health", "live", "ready", "metrics", "docs", "redoc", "openapi.json", "assets/"
        ]):
            raise HTTPException(status_code=404)
        
        # For all other routes, serve index.html (SPA)
        return FileResponse(static_dir / "index.html")
```

### 3. Frontend Configuration

The frontend uses **empty base URL** for API calls:

**frontend/.env:**
```bash
# Empty = relative URLs (same origin)
VITE_API_URL=
VITE_WS_URL=
```

**frontend/src/lib/axios.ts:**
```typescript
const API_URL = import.meta.env.VITE_API_URL || '';

export const axiosInstance = axios.create({
  baseURL: API_URL,  // Empty string = relative URLs
  headers: {
    'Content-Type': 'application/json',
  },
});
```

### 4. Request Flow

When a user accesses `http://localhost:8000`:

```
User Request: GET http://localhost:8000/
    ↓
FastAPI: Match route "/" → serve_root()
    ↓
Response: index.html (React SPA)
    ↓
Browser: Parse index.html, load /assets/index-*.js
    ↓
FastAPI: Match route "/assets/*" → StaticFiles
    ↓
Response: JavaScript bundle
    ↓
React App: Render UI
    ↓
API Call: fetch('/api/v1/users')
    ↓
Browser: Resolve relative URL → http://localhost:8000/api/v1/users
    ↓
FastAPI: Match route "/api/v1/users" → API handler
    ↓
Response: JSON data
```

## Benefits

### 1. No CORS Issues
- Same origin = no CORS preflight requests
- No `Access-Control-Allow-Origin` headers needed
- Simplified security model

### 2. Simplified Deployment
- Single Docker container
- One port to expose
- No reverse proxy needed (Nginx optional for production)

### 3. Consistent URLs
- Same domain for frontend and backend
- Relative URLs work everywhere
- No environment-specific configuration

### 4. Production Ready
- Static files served efficiently by FastAPI
- Gzip compression enabled
- Cache headers configured
- SPA routing works correctly

## Route Priority

FastAPI routes are matched in order:

1. **Exact API routes** (`/api/v1/users`, `/health`, etc.)
2. **Mounted static assets** (`/assets/*`)
3. **Root route** (`/`)
4. **Catch-all SPA route** (`/*`)

This ensures:
- API calls always hit the backend
- Static assets are served efficiently
- Frontend routes (like `/dashboard`, `/settings`) work via SPA routing

## Environment Variables

### Backend (.env)
```bash
# Database
DATABASE_URL=postgresql://postgres:postgres@postgres:5432/sales_bot

# Redis
REDIS_URL=redis://redis:6379/0

# CORS (same-origin, so just localhost)
CORS_ORIGINS=http://localhost:8000,http://127.0.0.1:8000
```

### Frontend (.env)
```bash
# Empty = relative URLs (same origin)
VITE_API_URL=
VITE_WS_URL=
```

## Docker Compose Configuration

```yaml
services:
  backend:
    build:
      context: .
      dockerfile: Dockerfile.combined
    ports:
      - "8000:8000"
    environment:
      CORS_ORIGINS: http://localhost:8000,http://127.0.0.1:8000
    command: >
      sh -c "
        cd /app/backend &&
        alembic upgrade head &&
        python -m src.services.permissions.seed_roles_permissions &&
        uvicorn app:app --host 0.0.0.0 --port 8000 --reload
      "
```

## Testing the Integration

### 1. Check Backend Health
```powershell
curl http://localhost:8000/health
# Expected: {"status":"healthy","version":"..."}
```

### 2. Check Frontend
```powershell
curl http://localhost:8000/
# Expected: HTML with <!DOCTYPE html>
```

### 3. Check API Endpoint
```powershell
curl http://localhost:8000/api/v1/docs
# Expected: Swagger UI HTML
```

### 4. Run Integration Tests
```powershell
.\TEST_INTEGRATION.ps1
```

## Troubleshooting

### Frontend returns 404
- **Cause**: Static files not built
- **Fix**: Rebuild container
  ```powershell
  docker-compose build --no-cache backend
  docker-compose up -d
  ```

### API calls fail with CORS
- **Cause**: Frontend using absolute URL instead of relative
- **Fix**: Verify `VITE_API_URL` is empty in `frontend/.env`

### Static assets not loading
- **Cause**: Incorrect path in index.html
- **Fix**: Check build output in container
  ```powershell
  docker-compose exec backend ls -la /app/backend/static
  docker-compose exec backend cat /app/backend/static/index.html
  ```

### SPA routes return 404
- **Cause**: Catch-all route not working
- **Fix**: Check app.py has the catch-all handler

## Development vs Production

### Development (Current Setup)
```yaml
command: uvicorn app:app --host 0.0.0.0 --port 8000 --reload
```
- Hot reload enabled
- Debug mode on
- API docs exposed

### Production (Recommended)
```yaml
command: gunicorn app:app --workers 4 --worker-class uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000
```
- Multiple workers
- No reload
- API docs hidden
- Production error handling

## Alternative Architectures

### Option 1: Current (Single Port)
```
Browser → localhost:8000 → FastAPI (serves frontend + API)
```
✅ Simple, no CORS, easy deployment

### Option 2: Separate Ports
```
Browser → localhost:3000 → Nginx → localhost:5173 (Frontend)
                                 → localhost:8000 (Backend)
```
❌ Complex, CORS required, harder deployment

### Option 3: Reverse Proxy
```
Browser → localhost:80 → Nginx → localhost:3000 (Frontend)
                               → localhost:8000 (Backend)
```
❌ Extra component, more configuration

## Summary

The single-port architecture provides:

- ✅ **Simplicity**: One service, one port
- ✅ **No CORS**: Same origin for frontend and backend
- ✅ **Fast**: Direct static file serving
- ✅ **Scalable**: Can add CDN for static assets later
- ✅ **Production Ready**: Battle-tested pattern

This is the **recommended approach** for this application.

---

**Last Updated**: 2026-07-13
**Version**: 1.0.0
