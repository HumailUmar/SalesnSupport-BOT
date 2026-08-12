# Sales & Support Bot - Application Setup Guide

## Overview

This application runs both frontend and backend on **port 8000** using Docker. The frontend is built as static files and served directly by the FastAPI backend, eliminating CORS issues and simplifying deployment.

## Architecture

```
┌─────────────────────────────────────────┐
│   http://localhost:8000                 │
├─────────────────────────────────────────┤
│  FastAPI Backend (Python)               │
│  ├─ /api/* - REST API endpoints         │
│  ├─ /console/* - Console API            │
│  ├─ /health - Health check              │
│  ├─ /metrics - Prometheus metrics       │
│  └─ /* - Frontend SPA (React)           │
└─────────────────────────────────────────┘
         │              │
    ┌────┴────┐    ┌────┴────┐
    │ PostgreSQL   │ Redis   │
    │ :5432    │   │ :6379   │
    └─────────┘    └─────────┘
```

## Prerequisites

1. **Docker Desktop** - Must be installed and running
   - Download: https://www.docker.com/products/docker-desktop/
   - Verify: `docker --version` and `docker-compose --version`

2. **Environment Configuration**
   - Backend: `backend/.env` (already configured)
   - Frontend: `frontend/.env` (already configured with empty API URL)

## Quick Start

### Option 1: Using PowerShell Script (Recommended)

```powershell
# Start the application (builds and runs everything)
.\START_APPLICATION.ps1
```

This script will:
1. Check if Docker is running
2. Clean up any existing containers
3. Build the combined frontend+backend image
4. Start all services (PostgreSQL, Redis, Backend+Frontend, Celery)
5. Wait for health checks
6. Display access information

### Option 2: Manual Docker Compose

```powershell
# Build the images
docker-compose build

# Start all services
docker-compose up -d

# Check logs
docker-compose logs -f backend

# Stop services
docker-compose down
```

## Access Points

Once running, you can access:

### 🌐 Main Application
- **URL**: http://localhost:8000
- **Description**: Frontend React SPA with full backend integration

### 📚 API Documentation
- **Swagger UI**: http://localhost:8000/api/v1/docs
- **ReDoc**: http://localhost:8000/api/v1/redoc

### 🏥 Health Checks
- **Health**: http://localhost:8000/health
- **Liveness**: http://localhost:8000/live
- **Readiness**: http://localhost:8000/ready

### 📊 Monitoring
- **Metrics**: http://localhost:8000/metrics (Prometheus format)

## Service Ports

| Service | Internal Port | External Port |
|---------|---------------|---------------|
| Backend + Frontend | 8000 | 8000 |
| PostgreSQL | 5432 | 5432 |
| Redis | 6379 | 6379 |

## Container Status

Check the status of all containers:

```powershell
docker-compose ps
```

Expected output:
```
NAME                        STATUS              PORTS
ssb-admin-backend           Up (healthy)        0.0.0.0:8000->8000/tcp
ssb-admin-postgres          Up (healthy)        0.0.0.0:5432->5432/tcp
ssb-admin-redis             Up (healthy)        0.0.0.0:6379->6379/tcp
ssb-admin-celery-worker     Up                  
ssb-admin-celery-beat       Up                  
```

## Viewing Logs

### All services
```powershell
docker-compose logs -f
```

### Specific service
```powershell
docker-compose logs -f backend
docker-compose logs -f postgres
docker-compose logs -f redis
docker-compose logs -f celery-worker
```

### Last 100 lines
```powershell
docker-compose logs --tail=100 backend
```

## Troubleshooting

### Port 8000 is already in use

```powershell
# Find what's using port 8000
netstat -ano | findstr :8000

# Kill the process (replace PID with actual process ID)
taskkill /PID <PID> /F

# Or change the port in docker-compose.yml:
# ports:
#   - "8001:8000"  # Maps host port 8001 to container port 8000
```

### Container fails to start

```powershell
# Check container logs
docker-compose logs backend

# Restart specific service
docker-compose restart backend

# Rebuild and restart
docker-compose up -d --build backend
```

### Database connection issues

```powershell
# Check if PostgreSQL is running
docker-compose ps postgres

# Check PostgreSQL logs
docker-compose logs postgres

# Restart database
docker-compose restart postgres
```

### Frontend not loading

1. Check if static files were built:
```powershell
docker-compose exec backend ls -la /app/backend/static
```

2. Rebuild the image:
```powershell
docker-compose build --no-cache backend
docker-compose up -d backend
```

### Clear all data and restart

```powershell
# Stop and remove all containers, networks, and volumes
docker-compose down -v

# Remove all images
docker-compose down --rmi all

# Rebuild from scratch
docker-compose build --no-cache
docker-compose up -d
```

## Development vs Production

### Current Setup (Development)
- Hot reload enabled
- Debug mode on
- API docs exposed
- CORS configured for localhost

### For Production
1. Update `backend/.env`:
   - Set `APP_ENV=production`
   - Set `APP_DEBUG=false`
   - Change secret keys
   - Update database credentials
   - Configure proper CORS origins

2. Use production command in docker-compose.yml:
   ```yaml
   command: gunicorn app:app --workers 4 --worker-class uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000
   ```

## Integration Points

### Frontend → Backend API
- **Base URL**: `` (empty = same origin)
- **Authentication**: JWT Bearer token in `Authorization` header
- **WebSocket**: Same origin WebSocket connections

### API Routes
- `/api/v1/*` - Main API endpoints
- `/console/*` - Console/admin API
- `/auth/*` - Authentication endpoints

### Static Assets
- `/assets/*` - Frontend JS, CSS, images
- `/` - Frontend index.html (SPA entry point)

## Configuration Files

### Docker
- `docker-compose.yml` - Multi-service orchestration
- `Dockerfile.combined` - Combined frontend+backend image

### Backend
- `backend/.env` - Environment variables
- `backend/app.py` - FastAPI application with static file serving
- `backend/requirements.txt` - Python dependencies

### Frontend
- `frontend/.env` - Frontend environment (empty API URL)
- `frontend/src/lib/axios.ts` - API client configuration
- `frontend/vite.config.ts` - Vite build configuration

## Backup and Restore

### Backup Database
```powershell
docker-compose exec postgres pg_dump -U postgres sales_bot > backup.sql
```

### Restore Database
```powershell
Get-Content backup.sql | docker-compose exec -T postgres psql -U postgres sales_bot
```

## Performance Optimization

### Check Resource Usage
```powershell
docker stats
```

### Optimize Build
```powershell
# Use BuildKit for faster builds
$env:DOCKER_BUILDKIT=1
$env:COMPOSE_DOCKER_CLI_BUILD=1
docker-compose build
```

## Security Considerations

1. **Change default credentials** in production
2. **Use HTTPS** with proper SSL certificates
3. **Configure firewall** to limit external access
4. **Enable authentication** for metrics endpoint
5. **Regular security updates** for base images

## Support

For issues or questions:
1. Check logs: `docker-compose logs -f backend`
2. Verify all containers are running: `docker-compose ps`
3. Check health endpoints: http://localhost:8000/health
4. Review configuration in `docker-compose.yml` and `.env` files

## Next Steps

1. **Access the application**: http://localhost:8000
2. **Create admin user** (if not exists)
3. **Configure integrations** (Slack, WhatsApp, etc.)
4. **Set up automation rules**
5. **Test the bot functionality**

---

**Last Updated**: 2026-07-13
**Version**: 1.0.0
