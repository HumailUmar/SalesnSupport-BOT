# Docker Deployment Guide

## Overview

The application runs as a **single-port Docker deployment** with frontend and backend served on **port 8000**.

## Architecture

```
┌─────────────────────────────────────────────────────┐
│              Docker Compose Stack                   │
├─────────────────────────────────────────────────────┤
│                                                     │
│  ┌─────────────────────────────────────────────┐  │
│  │  ssb-admin-backend (Port 8000)              │  │
│  │  - FastAPI Backend                          │  │
│  │  - Frontend Static Files (React SPA)       │  │
│  │  - API endpoints (/api/*, /console/*)      │  │
│  │  - Health checks (/health, /ready)         │  │
│  └─────────────────────────────────────────────┘  │
│                                                     │
│  ┌─────────────────────────────────────────────┐  │
│  │  ssb-admin-postgres (Port 5432)             │  │
│  │  - PostgreSQL 15                            │  │
│  │  - Persistent volume                        │  │
│  └─────────────────────────────────────────────┘  │
│                                                     │
│  ┌─────────────────────────────────────────────┐  │
│  │  ssb-admin-redis (Port 6379)                │  │
│  │  - Redis 7                                  │  │
│  │  - Cache + Message broker                   │  │
│  └─────────────────────────────────────────────┘  │
│                                                     │
│  ┌─────────────────────────────────────────────┐  │
│  │  ssb-admin-celery-worker                    │  │
│  │  - Background task processor                │  │
│  └─────────────────────────────────────────────┘  │
│                                                     │
│  ┌─────────────────────────────────────────────┐  │
│  │  ssb-admin-celery-beat                      │  │
│  │  - Scheduled task runner                    │  │
│  └─────────────────────────────────────────────┘  │
│                                                     │
└─────────────────────────────────────────────────────┘
```

## Quick Start

### 1. Start Everything

```powershell
.\docker-start.ps1
```

Then open: **http://localhost:8000**

### 2. Check Status

```powershell
.\docker-status.ps1
```

### 3. View Logs

```powershell
# All services
.\docker-logs.ps1

# Specific service
.\docker-logs.ps1 backend
.\docker-logs.ps1 postgres
.\docker-logs.ps1 celery-worker
```

### 4. Stop Everything

```powershell
.\docker-stop.ps1
```

## Docker Scripts Reference

| Script | Purpose | Usage |
|--------|---------|-------|
| `docker-start.ps1` | Build and start all services | First time or after code changes |
| `docker-stop.ps1` | Stop all services | Clean shutdown |
| `docker-restart.ps1` | Restart services (no rebuild) | Quick restart |
| `docker-rebuild.ps1` | Clean rebuild from scratch | When things are broken |
| `docker-status.ps1` | Check service health | Verify everything works |
| `docker-logs.ps1` | View container logs | Debugging |

## Build Process

### Dockerfile.combined (Multi-Stage Build)

**Stage 1: Build Frontend**
```dockerfile
FROM node:18-alpine AS frontend-build
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build  # Creates /frontend/dist
```

**Stage 2: Backend + Static Files**
```dockerfile
FROM python:3.11-slim
# Install Python dependencies
COPY backend/requirements.txt /app/backend/
RUN pip install -r /app/backend/requirements.txt

# Copy backend code
COPY backend/ /app/backend/

# Copy frontend build to static directory
COPY --from=frontend-build /frontend/dist /app/backend/static
```

The frontend build (`/frontend/dist`) is copied to `/app/backend/static` during Docker build.

## Port Configuration

| Service | Internal Port | External Port | URL |
|---------|--------------|---------------|-----|
| Backend + Frontend | 8000 | 8000 | http://localhost:8000 |
| PostgreSQL | 5432 | 5432 | localhost:5432 |
| Redis | 6379 | 6379 | localhost:6379 |

## Environment Variables

Key variables in `docker-compose.yml`:

```yaml
environment:
  APP_ENV: development
  DB_HOST: postgres
  DB_PORT: 5432
  DB_USERNAME: postgres
  DB_PASSWORD: postgres
  DB_DATABASE: sales_bot
  REDIS_URL: redis://redis:6379/0
  CELERY_BROKER_URL: redis://redis:6379/1
  CELERY_RESULT_BACKEND: redis://redis:6379/2
  CORS_ORIGINS: http://localhost:8000,http://127.0.0.1:8000
```

## Service Dependencies

```
backend depends on:
  - postgres (healthcheck)
  - redis (healthcheck)

celery-worker depends on:
  - postgres
  - redis
  - backend

celery-beat depends on:
  - postgres
  - redis
  - backend
```

## Health Checks

All services have health checks configured:

**PostgreSQL:**
```yaml
test: ["CMD-SHELL", "pg_isready -U postgres"]
interval: 10s
```

**Redis:**
```yaml
test: ["CMD", "redis-cli", "ping"]
interval: 10s
```

**Backend:**
```yaml
test: ["CMD", "curl", "-f", "http://localhost:8000/health"]
interval: 30s
start_period: 40s
```

## Volumes

Persistent data volumes:

- `ssb_admin_postgres_data` - Database data
- `ssb_admin_redis_data` - Redis data

**View volumes:**
```powershell
docker volume ls | findstr ssb_admin
```

**Remove volumes (⚠️ DELETES DATA):**
```powershell
docker-compose down -v
```

## Common Commands

### Docker Compose

```powershell
# Start services (detached)
docker-compose up -d

# Start with build
docker-compose up --build -d

# Stop services
docker-compose down

# View running containers
docker-compose ps

# View logs
docker-compose logs -f

# View logs for specific service
docker-compose logs -f backend

# Restart a service
docker-compose restart backend

# Rebuild a service
docker-compose build --no-cache backend

# Execute command in container
docker-compose exec backend bash
```

### Individual Container Commands

```powershell
# View container logs
docker logs ssb-admin-backend -f

# Execute command in container
docker exec -it ssb-admin-backend bash

# Check database
docker exec ssb-admin-postgres psql -U postgres -d sales_bot -c "SELECT 1;"

# Check Redis
docker exec ssb-admin-redis redis-cli ping

# Restart container
docker restart ssb-admin-backend
```

## Troubleshooting

### Issue: Services won't start

**Check Docker is running:**
```powershell
docker ps
```

**View logs:**
```powershell
docker-compose logs
```

**Clean rebuild:**
```powershell
.\docker-rebuild.ps1
```

### Issue: Port 8000 already in use

**Find process:**
```powershell
netstat -ano | findstr :8000
```

**Stop Docker containers:**
```powershell
docker-compose down
```

**Or stop the other process:**
```powershell
taskkill /PID <PID> /F
```

### Issue: Frontend not showing

**Check if static files exist in container:**
```powershell
docker exec ssb-admin-backend ls -la /app/backend/static
```

Should show:
- `index.html`
- `assets/` directory

**If missing, rebuild:**
```powershell
.\docker-rebuild.ps1
```

### Issue: Database connection failed

**Check database is running:**
```powershell
docker ps | findstr postgres
```

**Check database health:**
```powershell
docker exec ssb-admin-postgres pg_isready -U postgres
```

**Restart database:**
```powershell
docker-compose restart postgres
```

### Issue: Redis connection failed

**Check Redis is running:**
```powershell
docker ps | findstr redis
```

**Test connection:**
```powershell
docker exec ssb-admin-redis redis-cli ping
```

Should return: `PONG`

### Issue: Backend shows errors

**View backend logs:**
```powershell
docker logs ssb-admin-backend -f
```

**Check environment variables:**
```powershell
docker exec ssb-admin-backend env | findstr DB_
```

**Restart backend:**
```powershell
docker-compose restart backend
```

### Issue: Celery tasks not running

**Check worker status:**
```powershell
docker logs ssb-admin-celery-worker -f
```

**Check beat scheduler:**
```powershell
docker logs ssb-admin-celery-beat -f
```

**Restart workers:**
```powershell
docker-compose restart celery-worker celery-beat
```

## Development Workflow

### Making Code Changes

**Frontend changes:**
```powershell
# Edit frontend code
# Rebuild and restart
.\docker-rebuild.ps1
```

**Backend changes:**
```powershell
# Edit backend code
# Restart backend (hot reload enabled)
docker-compose restart backend

# Or rebuild if dependencies changed
docker-compose build backend
docker-compose up -d backend
```

### Database Migrations

**Create migration:**
```powershell
docker exec ssb-admin-backend alembic revision --autogenerate -m "Description"
```

**Run migrations:**
```powershell
docker exec ssb-admin-backend alembic upgrade head
```

**View migration history:**
```powershell
docker exec ssb-admin-backend alembic history
```

### Accessing Database

**Using psql:**
```powershell
docker exec -it ssb-admin-postgres psql -U postgres -d sales_bot
```

**Run SQL query:**
```powershell
docker exec ssb-admin-postgres psql -U postgres -d sales_bot -c "SELECT * FROM users LIMIT 5;"
```

### Viewing Redis Data

**Access Redis CLI:**
```powershell
docker exec -it ssb-admin-redis redis-cli
```

**Check keys:**
```powershell
docker exec ssb-admin-redis redis-cli KEYS "*"
```

## Production Deployment

### Environment Variables

Create production `.env` file:

```env
APP_ENV=production
APP_DEBUG=false

# Strong secrets
SECRET_KEY=<generate-strong-secret>
JWT_SECRET_KEY=<generate-strong-jwt-secret>
ENCRYPTION_KEY=<generate-encryption-key>

# Production database
DB_HOST=your-db-host
DB_PORT=5432
DB_USERNAME=your-db-user
DB_PASSWORD=<strong-password>
DB_DATABASE=sales_bot

# Production Redis (with TLS)
REDIS_URL=rediss://your-redis-host:6379/0

# CORS for production domain
CORS_ORIGINS=https://yourdomain.com

# Payment providers
STRIPE_SECRET_KEY=sk_live_...
MEEZAN_API_KEY=...

# Monitoring
SENTRY_DSN=https://...
```

### Production docker-compose.yml

```yaml
services:
  backend:
    image: your-registry/ssb-backend:latest
    environment:
      APP_ENV: production
    restart: always
    deploy:
      replicas: 2
      resources:
        limits:
          cpus: '1'
          memory: 2G
```

### SSL/TLS Setup

Add nginx reverse proxy:

```yaml
services:
  nginx:
    image: nginx:alpine
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - ./nginx.conf:/etc/nginx/nginx.conf
      - ./ssl:/etc/nginx/ssl
    depends_on:
      - backend
```

## Monitoring

### Container Stats

```powershell
docker stats
```

### Service Health

```powershell
.\docker-status.ps1
```

### Application Metrics

Access Prometheus metrics:
```
http://localhost:8000/metrics
```

## Backup & Restore

### Backup Database

```powershell
docker exec ssb-admin-postgres pg_dump -U postgres sales_bot > backup.sql
```

### Restore Database

```powershell
cat backup.sql | docker exec -i ssb-admin-postgres psql -U postgres sales_bot
```

### Backup Redis

```powershell
docker exec ssb-admin-redis redis-cli SAVE
docker cp ssb-admin-redis:/data/dump.rdb ./redis-backup.rdb
```

## Summary

✅ **Single command deployment:** `.\docker-start.ps1`  
✅ **Everything on port 8000:** http://localhost:8000  
✅ **No CORS issues:** Frontend and backend same origin  
✅ **Hot reload:** Backend restarts on code changes  
✅ **Health checks:** Automatic service monitoring  
✅ **Persistent data:** Volumes for database and Redis  
✅ **Easy debugging:** Comprehensive logging scripts  

**Access the application:** http://localhost:8000 🚀
