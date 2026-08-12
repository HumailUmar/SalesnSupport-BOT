# Sales & Support Bot - Complete System

**AI-Powered Sales & Support Automation Platform with Admin Panel**

Complete full-stack system with React admin panel, FastAPI backend, and comprehensive automation features.

---

## 🚀 Quick Start (Docker - Recommended)

### Start Everything

```powershell
.\START_APPLICATION.ps1
```

**Access Point:**
- **🌐 Complete Application**: http://localhost:8000
  - Admin Panel (React SPA)
  - Backend API
  - API Documentation

> **Single-Port Architecture**: Frontend and backend run on port 8000. No CORS issues!

### Stop the System

```powershell
.\STOP_APPLICATION.ps1

# Or remove all data (fresh start)
.\STOP_APPLICATION.ps1 -RemoveVolumes
```

### View Logs

```powershell
docker-compose logs -f backend
```

**Complete Guides:**
- 📖 [APPLICATION_SETUP.md](APPLICATION_SETUP.md) - **Complete setup and troubleshooting guide**
- 🐳 [DOCKER_DEPLOYMENT.md](DOCKER_DEPLOYMENT.md) - Docker deployment details
- 📖 [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) - Full deployment options

---

## 📋 Project Overview

This platform automates sales and support workflows for academic writing services through AI-powered conversation management, intelligent pricing negotiation, and seamless payment processing.

### Core Capabilities

- **Dynamic Pricing Engine** - UAE/International pricing with Excel import, VAT calculation, break-even enforcement
- **13-Stage Negotiation Flow** - Intelligent price negotiation with automated discount management
- **Multi-Gateway Payments** - Stripe & Meezan Bank integration with webhook handling
- **Flexible Instalments** - DBA (5-month/4-chapter), MBA (3-month), and 50/50 payment plans
- **Automated Follow-ups** - Time-based customer engagement sequences
- **CRM Integration** - Seamless bridge to CodeIgniter 3.1 CRM system

---

## 🏗️ System Architecture

```
Sales & Support Bot/
├── frontend/                   # React Admin Panel
│   ├── src/
│   │   ├── pages/             # Dashboard, Pricing, Negotiations, etc.
│   │   ├── components/        # Reusable UI components
│   │   ├── services/          # API service layer
│   │   ├── stores/            # Zustand state management
│   │   └── types/             # TypeScript type definitions
│   ├── Dockerfile             # Production build
│   └── README.md              # Frontend documentation
├── backend/                    # FastAPI Backend
│   ├── src/                   # Source code
│   │   ├── controllers/       # REST API endpoints
│   │   ├── services/          # Business logic
│   │   ├── models/            # Database models (117 files)
│   │   └── tasks/             # Background Celery tasks
│   ├── tests/                 # Test suite (76 tests)
│   ├── migrations/            # Alembic database migrations
│   └── Dockerfile             # Production build
├── docker-compose.yml          # Complete system orchestration
├── START_SYSTEM.ps1           # System startup script
├── STOP_SYSTEM.ps1            # System shutdown script
├── DEPLOYMENT_GUIDE.md        # Complete deployment guide
└── requirements.md            # Technical requirements
```

---

## ✅ System Components

### Frontend (Admin Panel)

Complete React-based admin interface with:

✅ **Dashboard**
- Real-time statistics and analytics
- Revenue charts and trends
- Payment status distribution
- Recent activity feed

✅ **Pricing Management**
- Dynamic pricing calculator
- Excel bulk upload
- Rule configuration
- Break-even enforcement

✅ **Negotiation Manager**
- Active negotiation tracking
- Stage progression monitoring
- Offer approval workflow
- History and analytics

✅ **Payment Processing**
- Payment link generation
- Multi-gateway support (Stripe, Meezan)
- Transaction monitoring
- Webhook management

✅ **Instalment Plans**
- Plan creation and scheduling
- Payment tracking
- Overdue management
- Reminder automation

✅ **Automation Engine**
- Sequence configuration
- Trigger management
- Execution monitoring
- Template library

✅ **CRM Integration**
- Client profile management
- Order tracking
- External CRM sync
- Interaction history

✅ **Bot Chat Interface**
- Live bot testing
- Conversation history
- Real-time WebSocket communication
- Message templates

✅ **Settings & Configuration**
- General settings
- Payment gateway config
- CRM integration
- Webhook setup

### Backend (Engine Room)

✅ **Pricing Engine** (P1-P9)
- Dynamic UAE/International pricing
- Excel bulk import
- Module/bundle pricing
- Break-even enforcement
- VAT & transaction fee calculation

✅ **Negotiation Manager** (N1-N10)
- 13-stage negotiation flow
- One-stage-per-objection enforcement
- Discount validity tracking
- Instalment offers (except urgent orders)
- Break-even floor with last-resort acceptance

✅ **Payment Processing** (PM1-PM7)
- Stripe Payment Links integration
- Meezan Bank API integration
- Webhook signature verification
- Automatic order creation on payment
- Retry logic with escalation

✅ **Instalment Plans** (I1-I8)
- DBA monthly (5 max) & chapter-wise (4 fixed)
- MBA monthly (3 max)
- Single assignment (50/50 split)
- Pre-due reminders (2 days before)
- Automated overdue follow-up sequences

✅ **Automation Engine** (A1-A8)
- 6 trigger types (post-quote, payment sent, etc.)
- Time-based follow-up sequences
- Client response detection
- CRM status updates
- Automatic escalation to seniors

✅ **CRM Bridge** (E1-E14)
- HTTP bridge to CodeIgniter 3.1 CRM
- Client management (find, create, update)
- Order operations (create, read, update)
- Instalment tracking
- Lead status management

### Testing & Quality

- **Frontend**: Full TypeScript with React 18, TailwindCSS, Zustand
- **Backend**: 76/76 tests passing (100%)
- **Integration**: 9/10 demo tests passing (90%)
- Complete API coverage
- End-to-end scenario validation

---

## 🔧 Technology Stack

### Frontend
- **Framework**: React 18 with TypeScript
- **Build Tool**: Vite 5
- **UI Library**: TailwindCSS
- **State Management**: Zustand
- **HTTP Client**: Axios with interceptors
- **Charts**: Recharts
- **Routing**: React Router 6
- **Production Server**: Nginx (Alpine)

### Backend

- **Framework**: FastAPI 0.115+
- **Language**: Python 3.11+
- **Database**: PostgreSQL 14+ with SQLAlchemy 2.0
- **Cache**: Redis 7+
- **Task Queue**: Celery with Redis broker
- **Payments**: Stripe API, Meezan Bank API
- **Containerization**: Docker & Docker Compose

---

## 📚 Documentation

| Document | Description |
|----------|-------------|
| **[DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md)** | **Complete deployment and setup guide** |
| [frontend/README.md](frontend/README.md) | Frontend architecture and development |
| [backend/QUICK_START.md](backend/QUICK_START.md) | Backend setup guide |
| [backend/ENGINE_ROOM_API.md](backend/ENGINE_ROOM_API.md) | Complete API reference (28 endpoints) |
| [backend/IMPLEMENTATION_COMPLETE.md](backend/IMPLEMENTATION_COMPLETE.md) | Feature summary and verification |
| [requirements.md](requirements.md) | Full requirements specification |

---

## 🎯 Key Features

### 1. Dynamic Pricing

Calculate prices based on:
- Client region (UAE/International)
- University and degree level
- Task complexity
- Recurring client status
- Module bundles

```bash
POST /api/v1/engine-room/pricing/calculate
```

### 2. Intelligent Negotiation

13-stage negotiation flow:
1. Opening offer
2. USP explanation
3. 50/50 payment plan
4. Urgent order exception
5. 10% loyalty discount
6. Revised rate
7. Portal value proposition
8. Structured offer
9. Alternative risk warning
10. First discount applied
11. Budget request
12. Accept at break-even
13. Final accommodation

```bash
POST /api/v1/engine-room/negotiation/start
POST /api/v1/engine-room/negotiation/advance
```

### 3. Multi-Gateway Payments

Integrated payment providers:
- **Stripe**: Payment Links with webhook verification
- **Meezan Bank**: Direct API integration with callbacks

```bash
POST /api/v1/engine-room/payments/create-link
```

### 4. Flexible Instalments

Automatic payment plan calculation:
- **DBA Thesis**: Up to 5 monthly or 4 chapter-wise
- **MBA Dissertation**: Up to 3 monthly
- **Single Assignment**: 50/50 split

```bash
POST /api/v1/engine-room/instalments/create
```

### 5. Smart Automation

Time-based follow-up sequences:
- Post-quote silence (24h, 48h, 72h)
- Payment link sent (1h, 6h, 24h urgent / 12h, 24h, 48h standard)
- Instalment overdue (pre-due 2 days, then 1h, 24h, 48h, 72h after)

```bash
POST /api/v1/engine-room/automation/trigger
```

---

## 🚦 System Management

### Docker Scripts (Recommended)

| Script | Purpose |
|--------|---------|
| `.\START_APPLICATION.ps1` | Build and start all services |
| `.\STOP_APPLICATION.ps1` | Stop all services (keep data) |
| `.\STOP_APPLICATION.ps1 -RemoveVolumes` | Stop and clear all data |

For detailed usage, see [APPLICATION_SETUP.md](APPLICATION_SETUP.md)

### Manual Docker Commands

```powershell
# Start all services
docker-compose up -d --build

# Check status
docker-compose ps

# View logs
docker-compose logs -f

# Stop everything
docker-compose down

# Clean rebuild
docker-compose down
docker-compose build --no-cache
docker-compose up -d
```

### Expected Services

When running `docker-compose ps`, you should see:

- ✅ `ssb-admin-backend` - Combined Frontend + Backend (port 8000)
- ✅ `ssb-admin-postgres` - PostgreSQL Database (port 5432)
- ✅ `ssb-admin-redis` - Redis Cache/Broker (port 6379)
- ✅ `ssb-admin-celery-worker` - Background task processor
- ✅ `ssb-admin-celery-beat` - Task scheduler

### Health Checks

The status script checks all services:

```powershell
.\docker-status.ps1
```

**Or manually:**

```powershell
# Application health
curl -UseBasicParsing http://localhost:8000/health

# Frontend
curl -UseBasicParsing http://localhost:8000/

# Database
docker exec ssb-admin-postgres pg_isready -U postgres

# Redis
docker exec ssb-admin-redis redis-cli ping
```

---

## 🧪 Testing

### Run Tests in Docker

```powershell
# Backend tests (in container)
docker exec ssb-admin-backend python -m pytest tests/ -v

# Or enter container and run tests
docker exec -it ssb-admin-backend bash
cd /app/backend
python -m pytest tests/ -v
```

### Frontend Development (Outside Docker)

For frontend development with hot reload:

```powershell
cd frontend
npm install          # Install dependencies
npm run dev          # Development server (http://localhost:3000)
                     # API calls proxied to http://localhost:8000
npm run build        # Production build
npm run lint         # Run linter
```

> **Note**: In development mode (npm run dev), frontend runs on port 3000 with API proxy.  
> In Docker, everything runs on port 8000.

---

## 📊 API Endpoints

### Pricing (4 endpoints)
- `POST /pricing/calculate` - Single task pricing
- `POST /pricing/bundle` - Module bundle pricing
- `POST /pricing/upload` - Bulk Excel import
- `GET /pricing/health` - Service health

### Negotiation (4 endpoints)
- `POST /negotiation/start` - Initialize negotiation
- `POST /negotiation/advance` - Move to next stage
- `GET /negotiation/status/{id}` - Get current state
- `POST /negotiation/reset/{id}` - Reset flow

### Payments (3 endpoints)
- `POST /payments/create-link` - Generate payment URL
- `GET /payments/status/{id}` - Check payment state
- `POST /payments/refresh/{id}` - Update from provider

### Instalments (5 endpoints)
- `POST /instalments/calculate` - Preview schedule
- `POST /instalments/create` - Create plan
- `GET /instalments/{id}` - Get plan details
- `GET /instalments/{id}/schedule` - View schedule
- `PUT /instalments/update-status` - Update payment

### Automation (5 endpoints)
- `POST /automation/trigger` - Start sequence
- `POST /automation/stop/{id}` - Stop execution
- `GET /automation/status/{id}` - Check progress
- `POST /automation/sequences` - Create template
- `GET /automation/sequences` - List templates

### CRM Bridge (11 endpoints)
- Client operations (find, create, update)
- Order operations (create, read, update, comment)
- Lead management (status, comments)
- Instalment tracking
- Recurring schedule retrieval

### Webhooks (2 public endpoints)
- `POST /webhooks/stripe` - Stripe events
- `POST /webhooks/meezan` - Meezan Bank events

**Full API documentation**: See [ENGINE_ROOM_API.md](backend/ENGINE_ROOM_API.md)

---

## 🔐 Environment Configuration

Key environment variables:

```bash
# Database
DATABASE_URL=postgresql://user:pass@localhost:5432/dbname

# Redis
REDIS_URL=redis://localhost:6379/0

# Stripe
STRIPE_SECRET_KEY=sk_live_...
STRIPE_WEBHOOK_SECRET=whsec_...

# Meezan Bank
MEEZAN_API_KEY=...
MEEZAN_MERCHANT_ID=...
MEEZAN_WEBHOOK_SECRET=...

# CRM Bridge
CRM_API_URL=http://crm.example.com/api
CRM_API_KEY=...

# Engine Room
ENGINE_ROOM_VAT_PERCENTAGE=5.0
ENGINE_ROOM_TRANSACTION_FEE_PERCENTAGE=4.0
```

See [backend/.env.example](backend/.env.example) for complete list.

---

## 📦 Deployment

### Docker Deployment (Recommended)

**Quick start:**
```powershell
.\docker-start.ps1
```

Access at: **http://localhost:8000**

**Complete Docker commands:**
```powershell
# Start everything
.\docker-start.ps1

# Check status
.\docker-status.ps1

# View logs
.\docker-logs.ps1

# Restart services
.\docker-restart.ps1

# Clean rebuild
.\docker-rebuild.ps1

# Stop everything
.\docker-stop.ps1
```

**See [DOCKER_DEPLOYMENT.md](DOCKER_DEPLOYMENT.md) for complete Docker guide**

### Manual Development (Without Docker)

**Backend:**
```powershell
cd backend
pip install -r requirements.txt
alembic upgrade head
celery -A celery_app worker -l info &
celery -A celery_app beat -l info &
uvicorn app:app --host 0.0.0.0 --port 8000 --reload
```

**Frontend:**
```powershell
cd frontend
npm install
npm run dev  # Runs on port 3000, proxies API to port 8000
```

Access at:
- Frontend: http://localhost:3000
- Backend: http://localhost:8000

**Additional Guides:**
- 🐳 [DOCKER_DEPLOYMENT.md](DOCKER_DEPLOYMENT.md) - Docker setup (recommended)
- 🏗️ [SINGLE_PORT_SETUP.md](SINGLE_PORT_SETUP.md) - Single-port architecture
- 📖 [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) - Full deployment options
- 🔧 [TROUBLESHOOTING.md](TROUBLESHOOTING.md) - Common issues and fixes

---

## 🤝 Contributing

This is a proprietary project. For development guidelines, see the implementation team.

---

## 📞 Support

**Getting Started:**
1. See [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) for complete setup
2. Check [frontend/README.md](frontend/README.md) for admin panel details
3. Review [backend/ENGINE_ROOM_API.md](backend/ENGINE_ROOM_API.md) for API docs
4. Consult [requirements.md](requirements.md) for specifications

**Troubleshooting:**
- Services won't start: Check `docker-compose logs backend`
- Port 8000 in use: Run `.\STOP_APPLICATION.ps1` then check: `netstat -ano | findstr :8000`
- Frontend not loading: Rebuild with `docker-compose build --no-cache backend`
- Database issues: Check `docker logs ssb-admin-postgres`
- Complete troubleshooting: See [APPLICATION_SETUP.md](APPLICATION_SETUP.md)

---

## 📄 License

Proprietary - All rights reserved
