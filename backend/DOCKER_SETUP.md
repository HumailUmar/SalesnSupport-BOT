# Docker Setup Guide - Sales & Support Bot Backend

## 📦 What's Included

This Docker setup provides a complete development environment with:

- **PostgreSQL 15** - Database with UUID and fuzzy text matching extensions
- **Redis 7** - Cache and message broker (3 databases for app/celery/results)
- **FastAPI** - Web API with hot-reload for development
- **Celery Worker** - Background task processor
- **Celery Beat** - Task scheduler for automation

## 🚀 Quick Start (Windows)

### Prerequisites

1. **Docker Desktop** - [Download here](https://www.docker.com/products/docker-desktop/)
2. **Git** (optional) - For version control

### Step 1: Start Docker Desktop

Make sure Docker Desktop is running before proceeding.

### Step 2: Run the Backend

Simply double-click: **`start-docker.cmd`**

This will:
1. Check if Docker is running
2. Create `.env` from `.env.example` if missing
3. Build Docker images
4. Start all services (PostgreSQL, Redis, API, Celery)
5. Run database migrations
6. Open API documentation in your browser

### Step 3: Verify Services

The script will automatically open `http://localhost:8000/api/v1/docs` in your browser.

You should see the FastAPI interactive documentation (Swagger UI).

## 🔧 Available Scripts

| Script | Description |
|--------|-------------|
| `start-docker.cmd` | Start all services |
| `stop-docker.cmd` | Stop all services |
| `logs.cmd` | View live logs (Ctrl+C to exit) |

## 🌐 Service URLs

| Service | URL | Description |
|---------|-----|-------------|
| API Documentation | http://localhost:8000/api/v1/docs | Interactive API docs (Swagger) |
| API Alternative Docs | http://localhost:8000/api/v1/redoc | ReDoc documentation |
| Health Check | http://localhost:8000/health | Service health status |
| Readiness Probe | http://localhost:8000/ready | Database + Redis check |
| PostgreSQL | localhost:5432 | Database connection |
| Redis | localhost:6379 | Cache/broker connection |

### Database Credentials

```
Host: localhost
Port: 5432
Database: synkora
Username: postgres
Password: postgres
```

### Redis

```
Host: localhost
Port: 6379
Database 0: Application cache
Database 1: Celery broker
Database 2: Celery results
```

## 📝 Testing the Engine Room API

### 1. Calculate Pricing

```bash
curl -X POST http://localhost:8000/api/v1/engine-room/pricing/calculate \
  -H "Content-Type: application/json" \
  -d '{
    "client_region": "UAE",
    "university": "University of Dubai",
    "degree": "MBA",
    "task_name": "Assignment 1",
    "is_recurring": false
  }'
```

### 2. Start Negotiation

```bash
curl -X POST http://localhost:8000/api/v1/engine-room/negotiation/start \
  -H "Content-Type: application/json" \
  -d '{
    "conversation_id": "test-conv-001",
    "client_id": "client-001",
    "client_region": "UAE",
    "university": "University of Dubai",
    "degree": "MBA",
    "task_name": "Assignment 1"
  }'
```

### 3. Check Health

```bash
curl http://localhost:8000/health
```

### 4. Upload Pricing Excel

```bash
curl -X POST http://localhost:8000/api/v1/engine-room/pricing/upload \
  -F "file=@path/to/pricing.xlsx"
```

## 🐛 Troubleshooting

### Issue: "Docker is not running"

**Solution**: Start Docker Desktop and wait for it to fully load (whale icon in system tray should be steady, not animated).

### Issue: Port already in use

**Error**: `Bind for 0.0.0.0:5432 failed: port is already allocated`

**Solution**:
```cmd
# Stop existing containers
docker-compose down

# Or stop specific conflicting service
docker stop <container-name>

# If PostgreSQL is running locally, stop it:
# Windows Services → PostgreSQL → Stop
```

### Issue: Database connection failed

**Solution**:
```cmd
# Check if PostgreSQL container is running
docker-compose ps

# View PostgreSQL logs
docker-compose logs postgres

# Restart just the database
docker-compose restart postgres
```

### Issue: Migrations not running

**Solution**:
```cmd
# Run migrations manually
docker-compose exec api alembic upgrade head

# Check migration status
docker-compose exec api alembic current

# View migration history
docker-compose exec api alembic history
```

### Issue: Celery tasks not executing

**Solution**:
```cmd
# Check Celery worker logs
docker-compose logs celery-worker

# Check Celery beat logs
docker-compose logs celery-beat

# Restart Celery services
docker-compose restart celery-worker celery-beat
```

### Issue: API returns 500 errors

**Solution**:
```cmd
# View API logs
docker-compose logs api

# Check if database is accessible
docker-compose exec api python -c "from src.core.database import get_db; print('DB OK')"

# Restart API
docker-compose restart api
```

## 📊 Monitoring

### View All Logs

```cmd
docker-compose logs -f
```

### View Specific Service Logs

```cmd
# API logs
docker-compose logs -f api

# PostgreSQL logs
docker-compose logs -f postgres

# Redis logs
docker-compose logs -f redis

# Celery worker logs
docker-compose logs -f celery-worker

# Celery beat logs
docker-compose logs -f celery-beat
```

### Check Service Status

```cmd
docker-compose ps
```

### Check Resource Usage

```cmd
docker stats
```

## 🔒 Security Notes

### Development Environment

The provided `.env` file contains **development credentials only**. These are:
- ✅ Safe for local development
- ❌ **NEVER use in production**

### Production Deployment

Before deploying to production:

1. Generate new secrets:
```bash
# SECRET_KEY
python -c "import secrets; print(secrets.token_hex(32))"

# JWT_SECRET_KEY
python -c "import secrets; print(secrets.token_hex(32))"

# ENCRYPTION_KEY (must be exactly 32 bytes)
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

2. Update database password
3. Enable TLS for Redis (use `rediss://` URL)
4. Configure production CORS origins
5. Add Stripe/Meezan production keys
6. Enable Sentry error tracking
7. Set `APP_ENV=production` and `APP_DEBUG=false`

## 🗄️ Database Management

### Access PostgreSQL Shell

```cmd
docker-compose exec postgres psql -U postgres -d synkora
```

### Backup Database

```cmd
docker-compose exec postgres pg_dump -U postgres synkora > backup.sql
```

### Restore Database

```cmd
docker-compose exec -T postgres psql -U postgres synkora < backup.sql
```

### Reset Database

```cmd
# Stop all services
docker-compose down

# Remove database volume
docker volume rm backend_postgres_data

# Start fresh
start-docker.cmd
```

## 🔄 Updating Code

Changes to Python files are automatically reloaded (hot-reload enabled in development).

If you modify `requirements.txt`:

```cmd
# Rebuild containers
docker-compose up --build -d
```

## 🧹 Cleanup

### Stop and Remove Containers

```cmd
docker-compose down
```

### Remove Containers + Volumes (⚠️ Deletes all data)

```cmd
docker-compose down -v
```

### Remove Everything (⚠️ Including images)

```cmd
docker-compose down -v --rmi all
```

## 🆘 Getting Help

### Check Container Health

```cmd
docker-compose ps
docker-compose logs <service-name>
```

### Access Container Shell

```cmd
# API container
docker-compose exec api bash

# PostgreSQL container
docker-compose exec postgres bash

# Redis container
docker-compose exec redis sh
```

### Run Python Commands

```cmd
# Check database tables
docker-compose exec api python -c "from src.core.database import Base; print(Base.metadata.tables.keys())"

# Test Redis connection
docker-compose exec api python -c "from src.config.redis import get_redis; r = get_redis(); print(r.ping())"
```

## 📚 Next Steps

1. ✅ Services running? Check http://localhost:8000/health
2. ✅ API docs working? Visit http://localhost:8000/api/v1/docs
3. ✅ Upload pricing Excel via `/api/v1/engine-room/pricing/upload`
4. ✅ Test negotiation flow via API docs
5. ✅ Monitor Celery tasks via logs: `docker-compose logs -f celery-worker`
6. ✅ Review DEMO_SCRIPTS.md for complete test scenarios

## 🏗️ Architecture

```
┌─────────────────────────────────────────────┐
│                  Client                     │
│           (Browser / Postman)               │
└────────────────┬────────────────────────────┘
                 │
                 │ HTTP
                 ▼
┌─────────────────────────────────────────────┐
│             FastAPI (Port 8000)             │
│  ┌─────────────────────────────────────┐   │
│  │   Engine Room Controllers (28 API)  │   │
│  │   - Pricing, Negotiation, Payment   │   │
│  │   - Instalment, Automation, CRM     │   │
│  └─────────────────────────────────────┘   │
└────────┬──────────────────────────┬─────────┘
         │                          │
         │                          │
         ▼                          ▼
┌────────────────────┐    ┌────────────────────┐
│  PostgreSQL        │    │   Redis (3 DBs)    │
│  (Port 5432)       │    │   (Port 6379)      │
│                    │    │                    │
│  • 8 Engine Room   │    │  DB 0: Cache       │
│    Tables          │    │  DB 1: Celery      │
│  • Indexes + FKs   │    │  DB 2: Results     │
└────────────────────┘    └──────┬─────────────┘
                                 │
                                 │
                                 ▼
                   ┌─────────────────────────┐
                   │    Celery Worker        │
                   │                         │
                   │  • Automation steps     │
                   │  • Overdue instalments  │
                   │  • Expired discounts    │
                   └─────────────────────────┘
                                 ▲
                                 │
                                 │
                   ┌─────────────────────────┐
                   │    Celery Beat          │
                   │                         │
                   │  • Every 5 min          │
                   │  • Daily at 9 AM UTC    │
                   │  • Hourly               │
                   └─────────────────────────┘
```

## 🎯 Production Considerations

This Docker setup is optimized for **development**. For production:

1. Use `docker-compose.prod.yml` with:
   - Gunicorn with multiple workers
   - Health checks and restart policies
   - Resource limits (CPU/memory)
   - Volume mounts only for data (not code)

2. Use Kubernetes for:
   - Horizontal pod autoscaling
   - Load balancing
   - Zero-downtime deployments
   - Secrets management

3. Use managed services:
   - AWS RDS for PostgreSQL
   - AWS ElastiCache for Redis
   - Container registry (ECR, Docker Hub)

## 📞 Support

For issues or questions:
1. Check logs: `docker-compose logs -f`
2. Review TROUBLESHOOTING section above
3. Check Docker Desktop status
4. Ensure ports 5432, 6379, 8000 are available

---

**Ready to start?** Just run `start-docker.cmd` and visit http://localhost:8000/api/v1/docs! 🚀
