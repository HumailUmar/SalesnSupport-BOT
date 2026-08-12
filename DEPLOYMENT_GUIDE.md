# Sales & Support Bot - Deployment Guide

Complete guide for deploying the Sales & Support Bot with Admin Panel using Docker.

## 🎯 Overview

This system consists of:
- **Frontend**: React-based Admin Panel with Bot Chat Interface
- **Backend**: FastAPI with comprehensive API endpoints
- **Database**: PostgreSQL 15
- **Cache/Queue**: Redis 7
- **Task Queue**: Celery with Beat scheduler

## 📋 Prerequisites

1. **Docker Desktop** (Windows/Mac) or **Docker Engine** (Linux)
   - Download: https://www.docker.com/products/docker-desktop

2. **Docker Compose** (usually included with Docker Desktop)
   - Verify: `docker-compose --version`

3. **Git** (for version control)
   - Download: https://git-scm.com/downloads

## 🚀 Quick Start

### 1. Clone/Navigate to Project

```bash
cd "c:\Users\neww\Documents\Sales n Support BOT"
```

### 2. Configure Environment

The backend `.env` file is already configured for Docker. Key settings:

```env
# Database (Docker internal networking)
DB_HOST=postgres
DB_PORT=5432
DB_USERNAME=postgres
DB_PASSWORD=postgres
DB_DATABASE=sales_bot

# Redis (Docker internal networking)
REDIS_URL=redis://redis:6379/0
CELERY_BROKER_URL=redis://redis:6379/1
CELERY_RESULT_BACKEND=redis://redis:6379/2

# CORS (Frontend access)
CORS_ORIGINS=http://localhost:3000,http://localhost:3001
```

### 3. Start the System

**Option A: Using PowerShell Script (Recommended)**

```powershell
.\START_SYSTEM.ps1
```

**Option B: Manual Docker Compose**

```bash
docker-compose up -d --build
```

### 4. Access the Application

After startup (wait ~30 seconds for all services to be ready):

- **Admin Panel**: http://localhost:3000
- **Backend API**: http://localhost:8000
- **API Docs**: http://localhost:8000/docs
- **Database**: localhost:5432 (postgres/postgres)
- **Redis**: localhost:6379

## 🛑 Stop the System

**Option A: Using PowerShell Script**

```powershell
.\STOP_SYSTEM.ps1
```

**Option B: Manual Docker Compose**

```bash
docker-compose down
```

## 📊 System Architecture

### Docker Services

| Service | Container | Port | Description |
|---------|-----------|------|-------------|
| **frontend** | ssb-admin-frontend | 3000 | React Admin Panel (Nginx) |
| **backend** | ssb-admin-backend | 8000 | FastAPI Application |
| **postgres** | ssb-admin-postgres | 5432 | PostgreSQL Database |
| **redis** | ssb-admin-redis | 6379 | Redis Cache/Broker |
| **celery-worker** | ssb-admin-celery-worker | - | Background Tasks |
| **celery-beat** | ssb-admin-celery-beat | - | Scheduled Tasks |

### Service Dependencies

```
postgres ──┬─> backend ──┬─> celery-worker
           │             │
redis ─────┤             ├─> celery-beat
           │             │
           └─────────────┴─> frontend
```

## 🔧 Management Commands

### View Service Status

```bash
docker-compose ps
```

### View Logs

```bash
# All services
docker-compose logs -f

# Specific service
docker logs ssb-admin-backend -f
docker logs ssb-admin-frontend -f
docker logs ssb-admin-celery-worker -f
docker logs ssb-admin-postgres -f
```

### Restart a Service

```bash
docker-compose restart backend
docker-compose restart frontend
```

### Rebuild After Code Changes

```bash
# Rebuild all
docker-compose up -d --build

# Rebuild specific service
docker-compose up -d --build backend
docker-compose up -d --build frontend
```

### Access Service Shell

```bash
# Backend container
docker exec -it ssb-admin-backend sh

# Database
docker exec -it ssb-admin-postgres psql -U postgres -d sales_bot

# Redis CLI
docker exec -it ssb-admin-redis redis-cli
```

## 💾 Data Persistence

### Volumes

Data is persisted in Docker volumes:

```bash
# List volumes
docker volume ls | findstr ssb_admin

# Inspect volume
docker volume inspect salesnsupportbot_ssb_admin_postgres_data
docker volume inspect salesnsupportbot_ssb_admin_redis_data
```

### Backup Database

```bash
# Backup
docker exec ssb-admin-postgres pg_dump -U postgres sales_bot > backup.sql

# Restore
docker exec -i ssb-admin-postgres psql -U postgres sales_bot < backup.sql
```

### Reset Everything (⚠️ Destroys Data)

```bash
# Stop and remove containers, networks
docker-compose down

# Also remove volumes (database and redis data)
docker-compose down -v
```

## 🐛 Troubleshooting

### Services Won't Start

1. **Check if ports are available:**
   ```bash
   # Windows
   netstat -ano | findstr :3000
   netstat -ano | findstr :8000
   netstat -ano | findstr :5432
   netstat -ano | findstr :6379
   ```

2. **Check Docker is running:**
   ```bash
   docker ps
   ```

3. **View error logs:**
   ```bash
   docker-compose logs backend
   docker-compose logs frontend
   ```

### Backend Health Check Failing

```bash
# Check backend logs
docker logs ssb-admin-backend --tail 100

# Check if database is ready
docker exec ssb-admin-postgres pg_isready -U postgres

# Restart backend
docker-compose restart backend
```

### Frontend 502 Bad Gateway

This means Nginx can't reach the backend:

```bash
# Check backend is running
docker ps | findstr backend

# Check backend logs
docker logs ssb-admin-backend

# Restart both
docker-compose restart backend frontend
```

### Database Connection Issues

```bash
# Check postgres logs
docker logs ssb-admin-postgres

# Test connection from backend
docker exec ssb-admin-backend psql postgresql://postgres:postgres@postgres:5432/sales_bot -c "SELECT 1"
```

### CORS Errors

Make sure `CORS_ORIGINS` in `backend/.env` includes:
```
CORS_ORIGINS=http://localhost:3000,http://localhost:3001
```

Then rebuild:
```bash
docker-compose up -d --build backend
```

## 🔐 First Time Setup

### 1. Register Admin Account

1. Open http://localhost:3000
2. Click "Register" (or navigate to http://localhost:3000/register)
3. Fill in the form:
   - **Email**: your-email@example.com
   - **Password**: Must be 12+ characters with:
     - Uppercase letter
     - Lowercase letter
     - Number
     - Special character
     - Not in HIBP breach database
   - **Full Name**: Your Name
   - **Company Name**: Your Company
4. Click "Register"

### 2. Verify Account (If Email Service Configured)

If email service is configured, check your email for verification.

If email is NOT configured (development mode):
```bash
# Manually activate account in database
docker exec ssb-admin-postgres psql -U postgres -d sales_bot -c "UPDATE accounts SET status='active' WHERE email='your-email@example.com';"
```

### 3. Login

1. Navigate to http://localhost:3000/login
2. Enter your credentials
3. Click "Login"

## 📱 Admin Panel Features

### Dashboard
- Real-time statistics
- Revenue charts
- Payment status distribution
- Recent activity feed

### Pricing Management
- Create/edit pricing rules
- Upload Excel pricing sheets
- Dynamic price calculator
- Rule conditions and actions

### Negotiations
- View all negotiation sessions
- Track negotiation stages
- Approve/reject offers
- View negotiation history

### Payments
- Generate payment links
- Track payment status
- Manage payment methods
- View payment history

### Instalments
- Create instalment plans
- Track instalment schedules
- Monitor payment progress
- Handle overdue instalments

### Automation
- Configure automation sequences
- Manage triggers and actions
- View execution history
- Enable/disable sequences

### CRM Integration
- Manage client profiles
- Sync with external CRMs
- Track orders and interactions
- Configure CRM settings

### Bot Chat Interface
- Test bot conversations
- View conversation history
- Real-time WebSocket chat
- Message templates

### Settings
- General application settings
- Payment gateway configuration
- CRM integration settings
- Webhook management

## 🚢 Production Deployment

### Environment Variables

For production, update these in `backend/.env`:

```env
# Security
APP_ENV=production
SECRET_KEY=<generate-strong-random-key>
JWT_SECRET_KEY=<generate-strong-random-key>
ENCRYPTION_KEY=<generate-fernet-key>

# Database (use managed service)
DB_HOST=<production-db-host>
DB_PASSWORD=<strong-password>

# Redis (use managed service)
REDIS_URL=redis://<production-redis-host>:6379/0

# CORS (add production domains)
CORS_ORIGINS=https://yourdomain.com,https://admin.yourdomain.com

# Email
SMTP_HOST=<smtp-server>
SMTP_PORT=587
SMTP_USERNAME=<smtp-username>
SMTP_PASSWORD=<smtp-password>

# Payment Gateways
STRIPE_SECRET_KEY=<production-key>
RAZORPAY_KEY_SECRET=<production-key>
```

### Generate Keys

```bash
# SECRET_KEY and JWT_SECRET_KEY
python -c "import secrets; print(secrets.token_urlsafe(32))"

# ENCRYPTION_KEY
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### SSL/TLS Setup

Use a reverse proxy (Nginx, Caddy, Traefik) with Let's Encrypt:

```nginx
server {
    listen 443 ssl http2;
    server_name admin.yourdomain.com;

    ssl_certificate /etc/letsencrypt/live/admin.yourdomain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/admin.yourdomain.com/privkey.pem;

    location / {
        proxy_pass http://localhost:3000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    location /console/ {
        proxy_pass http://localhost:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    location /ws/ {
        proxy_pass http://localhost:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
    }
}
```

### Resource Limits

For production, add resource limits to `docker-compose.yml`:

```yaml
backend:
  deploy:
    resources:
      limits:
        cpus: '2'
        memory: 2G
      reservations:
        cpus: '1'
        memory: 1G
```

## 📝 Monitoring

### Health Checks

```bash
# Backend health
curl http://localhost:8000/health

# Frontend health
curl -I http://localhost:3000/

# Database health
docker exec ssb-admin-postgres pg_isready -U postgres

# Redis health
docker exec ssb-admin-redis redis-cli ping
```

### Metrics

The backend exposes metrics at:
- `/metrics` - Prometheus metrics
- `/console/api/operations/analytics` - Business analytics

## 📚 Additional Resources

- **Backend API Docs**: http://localhost:8000/docs
- **Backend README**: `./backend/README.md`
- **Frontend README**: `./frontend/README.md`
- **Docker Setup Guide**: `./backend/DOCKER_SETUP.md`
- **Quick Start Guide**: `./backend/QUICK_START.md`

## 🆘 Support

If you encounter issues:

1. Check logs: `docker-compose logs -f`
2. Verify all services are running: `docker-compose ps`
3. Check environment variables in `backend/.env`
4. Restart services: `docker-compose restart`
5. Rebuild if needed: `docker-compose up -d --build`

## 📄 License

[Your License Here]
