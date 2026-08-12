# Quick Reference - Sales & Support Bot

## 🚀 One Command Start

```powershell
.\START_APPLICATION.ps1
```

Access at: **http://localhost:8000**

## 🛑 Stop Application

```powershell
# Stop (keep data)
.\STOP_APPLICATION.ps1

# Stop and clear all data
.\STOP_APPLICATION.ps1 -RemoveVolumes
```

## 🔍 Check Status

```powershell
# Test integration
.\TEST_INTEGRATION.ps1

# Check containers
docker-compose ps

# View logs
docker-compose logs -f backend
```

## 📍 Important URLs

| Service | URL |
|---------|-----|
| **Application** | http://localhost:8000 |
| **API Docs** | http://localhost:8000/api/v1/docs |
| **Health Check** | http://localhost:8000/health |
| **Metrics** | http://localhost:8000/metrics |

## 🐳 Docker Commands

```powershell
# Start
docker-compose up -d

# Stop
docker-compose down

# Rebuild
docker-compose build --no-cache backend
docker-compose up -d

# View logs
docker-compose logs -f backend

# Check status
docker-compose ps

# Restart single service
docker-compose restart backend

# Execute commands in container
docker-compose exec backend bash
```

## 🔧 Common Issues

### Port 8000 in use
```powershell
# Find what's using the port
netstat -ano | findstr :8000

# Kill the process (replace <PID>)
taskkill /PID <PID> /F

# Or change port in docker-compose.yml
```

### Frontend not loading
```powershell
# Rebuild from scratch
docker-compose down -v
docker-compose build --no-cache backend
docker-compose up -d
```

### Database issues
```powershell
# Check database logs
docker-compose logs postgres

# Restart database
docker-compose restart postgres

# Reset database (WARNING: loses all data)
docker-compose down -v
docker-compose up -d
```

### View container files
```powershell
# Check if static files exist
docker-compose exec backend ls -la /app/backend/static

# View frontend files
docker-compose exec backend ls -la /app/backend/static/assets
```

## 📊 Service Architecture

```
Port 8000 (Single Port)
├── / ...................... Frontend SPA (React)
├── /api/v1/* .............. Backend API
├── /console/* ............. Console API
├── /health ................ Health check
├── /metrics ............... Prometheus metrics
└── /api/v1/docs ........... API documentation
```

## 🔐 Default Credentials

Check `backend/.env` for:
- Database: `postgres:postgres`
- Redis: No password (localhost only)

## 📝 Environment Files

- `backend/.env` - Backend configuration
- `frontend/.env` - Frontend configuration (API URL should be empty)

## 🧪 Testing

```powershell
# Run integration tests
.\TEST_INTEGRATION.ps1

# Run backend tests (in container)
docker-compose exec backend python -m pytest tests/ -v

# Check API endpoints
curl http://localhost:8000/health
curl http://localhost:8000/ready
```

## 📚 Documentation

| Document | Purpose |
|----------|---------|
| [README.md](README.md) | Complete overview |
| [APPLICATION_SETUP.md](APPLICATION_SETUP.md) | **Detailed setup guide** |
| [DOCKER_DEPLOYMENT.md](DOCKER_DEPLOYMENT.md) | Docker details |
| [frontend/README.md](frontend/README.md) | Frontend guide |
| [backend/ENGINE_ROOM_API.md](backend/ENGINE_ROOM_API.md) | API reference |

## 💡 Tips

1. **Always use Docker** - It's configured for single-port operation
2. **Check logs first** - Most issues show up in logs
3. **Clear volumes** - If database is corrupted, use `-RemoveVolumes`
4. **Test after start** - Run `.\TEST_INTEGRATION.ps1` to verify
5. **Same port** - Frontend and backend both on 8000, no CORS issues

## 🎯 Development Workflow

```powershell
# 1. Start application
.\START_APPLICATION.ps1

# 2. Test integration
.\TEST_INTEGRATION.ps1

# 3. Make changes to code
# ... edit files ...

# 4. Rebuild and restart
docker-compose up -d --build backend

# 5. Check logs
docker-compose logs -f backend

# 6. Stop when done
.\STOP_APPLICATION.ps1
```

## 🆘 Getting Help

1. Check [APPLICATION_SETUP.md](APPLICATION_SETUP.md) for troubleshooting
2. Run `.\TEST_INTEGRATION.ps1` to diagnose issues
3. View logs: `docker-compose logs -f backend`
4. Check container status: `docker-compose ps`
5. Verify health: http://localhost:8000/health

---

**Last Updated**: 2026-07-13
