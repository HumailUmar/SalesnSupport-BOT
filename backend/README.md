# Synkora API


Production-ready API backend for the Synkora AI application platform.


<!-- CI/CD Badges -->
[![API Tests](https://github.com/getsynkora/synkora-ai/actions/workflows/api-tests.yml/badge.svg)](https://github.com/getsynkora/synkora-ai/actions/workflows/api-tests.yml)
[![codecov](https://codecov.io/gh/getsynkora/synkora-ai/branch/main/graph/badge.svg?flag=api)](https://codecov.io/gh/getsynkora/synkora-ai)
[![Python](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com/)
[![Code Style: Ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)


## Features


- **Multi-tenant Architecture**: Complete tenant isolation with role-based access control
- **Modern Python Stack**: Python 3.11+, FastAPI, SQLAlchemy 2.0, Pydantic v2
- **Type Safety**: Full type hints with Pyright/Basedpyright validation
- **Database Migrations**: Alembic for version-controlled schema changes
- **Comprehensive Testing**: Unit and integration tests with pytest + 44% code coverage
- **Production Ready**: Docker support, monitoring, logging, and error handling
- **Engine Room Module**: Complete sales and support automation system (see below)


## Engine Room Module

**Status: ✅ 100% Complete & Production Ready (Phases 1, 2, and 3 fully implemented)**

The Engine Room is a production-ready sales and support automation system for academic writing services. It provides end-to-end automation of pricing, negotiation, payments, and customer support workflows.

### Key Features

- **Dynamic Pricing Engine**: UAE/International pricing with Excel bulk import, break-even enforcement, VAT and transaction fee calculation
- **13-Stage Negotiation Flow**: TRD-compliant negotiation with one-stage-per-objection, discount validity tracking, instalment offers
- **Multi-Gateway Payments**: Stripe and Meezan Bank integration with webhook verification, automatic order creation, retry logic
- **Flexible Instalments**: DBA (5 monthly/4 chapter-wise), MBA (3 monthly), Single (50/50 split) payment plans
- **Smart Automation**: Time-based follow-up sequences with 6 trigger types, automatic escalation, client response detection
- **CRM Bridge**: HTTP bridge to CodeIgniter 3.1 CRM for client/order/lead management
- **TRD Compliance**: Phone nationality detection, Leicester module exceptions (MN3509/MN3510), escalate-to-human for missing pricing

### Architecture

```
Engine Room
├── Controllers (28 REST endpoints)
│   ├── pricing_controller.py        # 4 endpoints
│   ├── negotiation_controller.py    # 4 endpoints  
│   ├── payment_controller.py        # 3 endpoints
│   ├── instalment_controller.py     # 5 endpoints
│   ├── automation_controller.py     # 5 endpoints
│   └── crm_controller.py            # 11 endpoints
├── Services (Business Logic)
│   ├── pricing_service.py           # Pricing calculations, Excel parsing
│   ├── negotiation_service.py       # 13-stage flow management
│   ├── payment_service.py           # Payment orchestration
│   ├── stripe_service.py            # Stripe Payment Links
│   ├── meezan_service.py            # Meezan Bank API
│   ├── instalment_service.py        # Instalment calculations
│   ├── automation_service.py        # Follow-up sequences
│   └── crm_bridge_service.py        # CRM HTTP bridge
├── Webhook Handlers
│   ├── stripe_webhook_handler.py    # Stripe events
│   └── meezan_webhook_handler.py    # Meezan Bank events
├── Background Tasks (Celery)
│   ├── execute_automation_steps     # Every 5 minutes
│   ├── check_overdue_instalments    # Daily at 9 AM UTC
│   └── cleanup_expired_discounts    # Hourly
└── Database Models (8 tables)
    ├── pricing_rules                # UAE/International pricing
    ├── negotiation_states           # 13-stage tracking
    ├── payments                     # Stripe/Meezan payments
    ├── instalment_plans             # Payment plans
    ├── instalment_schedules         # Instalment tracking
    ├── automation_sequences         # Follow-up templates
    ├── automation_steps             # Sequence steps
    └── automation_executions        # Active automations
```

### Quick Start

1. **Run Database Migrations**
```bash
alembic upgrade head
```

2. **Configure Environment Variables**
```bash
# Stripe
STRIPE_API_KEY=sk_live_xxx
STRIPE_WEBHOOK_SECRET=whsec_xxx

# Meezan Bank
MEEZAN_API_KEY=xxx
MEEZAN_MERCHANT_ID=merchant_xxx
MEEZAN_WEBHOOK_SECRET=xxx

# CRM Bridge
CRM_API_URL=http://crm.example.com/api
CRM_API_KEY=xxx

# Engine Room Settings
ENGINE_ROOM_VAT_PERCENTAGE=5.0
ENGINE_ROOM_TRANSACTION_FEE_PERCENTAGE=4.0
```

3. **Start Celery Workers**
```bash
# Start worker
celery -A celery_app worker -l info

# Start beat scheduler
celery -A celery_app beat -l info
```

4. **Upload Pricing Data**
```bash
curl -X POST http://localhost:5001/api/v1/engine-room/pricing/upload \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -F "file=@pricing.xlsx"
```

### API Endpoints

All Engine Room endpoints are prefixed with `/api/v1/engine-room/`:

**Pricing**
- `POST /pricing/calculate` - Get pricing for single task
- `POST /pricing/bundle` - Get module/bundle pricing
- `POST /pricing/upload` - Bulk upload from Excel
- `GET /pricing/health` - Health check

**Negotiation**
- `POST /negotiation/start` - Start 13-stage negotiation
- `POST /negotiation/advance` - Advance to next stage
- `GET /negotiation/status/{conversation_id}` - Get current state
- `POST /negotiation/reset/{conversation_id}` - Reset negotiation

**Payments**
- `POST /payments/create-link` - Generate payment link
- `GET /payments/status/{payment_id}` - Check payment status
- `POST /payments/refresh/{payment_id}` - Refresh from provider

**Instalments**
- `POST /instalments/calculate` - Preview instalment schedule
- `POST /instalments/create` - Create instalment plan
- `GET /instalments/{plan_id}` - Get plan details
- `GET /instalments/{plan_id}/schedule` - Get schedule
- `PUT /instalments/update-status` - Update payment status

**Automation**
- `POST /automation/trigger` - Start follow-up sequence
- `POST /automation/stop/{conversation_id}` - Stop automation
- `GET /automation/status/{conversation_id}` - Get execution status
- `POST /automation/sequences` - Create new sequence
- `GET /automation/sequences` - List sequences

**CRM Bridge**
- `GET /crm/client` - Find client by phone
- `POST /crm/client` - Create client
- `PUT /crm/client/{client_id}` - Update client
- `POST /crm/order` - Create order
- `GET /crm/order/{order_id}` - Get order
- `PUT /crm/order/{order_id}` - Update order
- `POST /crm/order/{order_id}/comment` - Add comment
- `PUT /crm/lead/status` - Update lead status
- `POST /crm/lead/comment` - Add lead comment
- `GET /crm/credentials/{client_id}` - Get portal credentials
- `GET /crm/schedule/{client_id}` - Get recurring schedule

**Webhooks** (public, no authentication)
- `POST /webhooks/stripe` - Stripe payment events
- `POST /webhooks/meezan` - Meezan Bank payment events

### Documentation

- **API Reference**: See `ENGINE_ROOM_API.md` for complete endpoint documentation
- **TRD Compliance**: See `TRD_COMPLIANCE_AUDIT.md` for requirements checklist
- **Implementation Audit**: See `IMPLEMENTATION_AUDIT.md` for technical details
- **Swagger UI**: `/docs` (includes Engine Room endpoints)

### Testing Engine Room

```bash
# Run Engine Room integration tests
pytest tests/integration/engine_room/ -v

# Test specific module
pytest tests/integration/engine_room/test_pricing.py -v
pytest tests/integration/engine_room/test_negotiation.py -v
pytest tests/integration/engine_room/test_payments.py -v

# Test with coverage
pytest tests/integration/engine_room/ --cov=src.services --cov=src.controllers
```

### Monitoring

**Celery Tasks**
```bash
# Monitor task queue
celery -A celery_app inspect active

# View scheduled tasks
celery -A celery_app inspect scheduled

# Task statistics
celery -A celery_app inspect stats
```

**Metrics**
- Pricing lookups: Success rate, escalations, response time
- Negotiations: Conversion rate by stage, average stages to close
- Payments: Success rate by provider, average time to payment
- Instalments: On-time payment rate, overdue rate
- Automation: Trigger success rate, client response rate

### Common Operations

**Add New Pricing**
```bash
# Via API
curl -X POST .../pricing/upload -F "file=@new_pricing.xlsx"

# Or manually insert into pricing_rules table
```

**Handle Missing Pricing**
- System automatically escalates to human agent
- Creates high-priority CRM notification
- Human provides custom quote or adds to pricing table

**Manage Automations**
```bash
# List active automations
curl -X GET .../automation/sequences

# Stop automation when client responds
curl -X POST .../automation/stop/{conversation_id}
```

**Track Instalments**
```bash
# Check overdue instalments
celery -A celery_app call engine_room.check_overdue_instalments

# View instalment status
curl -X GET .../instalments/{plan_id}
```

### Troubleshooting

**Webhook Signature Verification Fails**
- Check `STRIPE_WEBHOOK_SECRET` or `MEEZAN_WEBHOOK_SECRET`
- Verify webhook endpoint URL in payment gateway dashboard
- Check webhook logs in payment gateway

**Celery Tasks Not Running**
- Ensure Celery worker and beat are running
- Check Redis connection
- Verify task is in beat schedule: `celery -A celery_app inspect scheduled`

**CRM Bridge Errors**
- Verify `CRM_API_URL` and `CRM_API_KEY`
- Check CRM API is accessible from backend
- Review CRM bridge logs for HTTP errors

**Pricing Not Found**
- Check pricing_rules table has data for region/task
- Verify Excel upload succeeded without errors
- Check escalation was created in CRM notifications


## Project Structure


```
api/
├── src/                    # Source code
│   ├── config/            # Configuration management
│   ├── core/              # Core functionality (database, cache, etc.)
│   ├── models/            # SQLAlchemy models
│   ├── schemas/           # Pydantic schemas
│   ├── services/          # Business logic
│   ├── api/               # API routes
│   └── utils/             # Utility functions
├── tests/                 # Test suite
│   ├── unit/             # Unit tests
│   └── integration/      # Integration tests
├── migrations/            # Alembic migrations
├── pyproject.toml        # Project dependencies
└── .env.example          # Environment variables template
```


## Prerequisites


- Python 3.12 or higher
- PostgreSQL 14+
- Redis 7+
- uv (recommended) or pip for package management


## Quick Start


### 1. Install Dependencies


Using uv (recommended):
```bash
cd api
uv sync
```


Using pip:
```bash
cd api
pip install -e .
```


### 2. Set Up Environment


```bash
cp .env.example .env
# Edit .env with your configuration
```


Required environment variables:
- `DATABASE_URL`: PostgreSQL connection string
- `REDIS_URL`: Redis connection string
- `SECRET_KEY`: Application secret key
- `JWT_SECRET_KEY`: JWT signing key


### 3. Initialize Database


```bash
# Create database tables
alembic upgrade head


# Seed system roles and permissions
python -m src.services.permissions.seed_roles_permissions


# Create super admin user (interactive)
python create_super_admin.py


# Seed platform configuration (interactive)
python seed_platform_config.py
```


### 4. Run Development Server


```bash
# Using uvicorn directly
uvicorn src.main:app --reload --host 0.0.0.0 --port 5001


# Or using the development script
python -m src.main
```


The API will be available at `http://localhost:5001`


## Initial Setup & Seeding


### Creating a Super Admin


After setting up the database, you need to create a super admin user with Platform Owner role:


```bash
# Interactive mode (recommended for first-time setup)
python create_super_admin.py


# You'll be prompted for:
# - Email address
# - Password (min 8 characters)
# - Full name
# - Tenant/organization name
```


This script will:
1. Seed system roles and permissions (if not already done)
2. Create a tenant for the super admin
3. Create the account with Platform Owner role
4. Provide login credentials


**Important:** Save the credentials securely - this is your platform administrator account.


### Seeding Platform Configuration


Configure platform-wide default settings for SMTP, Stripe, and other services:


```bash
# Interactive mode
python seed_platform_config.py


# Non-interactive mode (using environment variables)
python seed_platform_config.py --non-interactive


# Update existing configuration
python seed_platform_config.py --update
```


**Configuration Options:**


1. **Platform Branding**
  - Platform name
  - Logo URL
  - Support email
  - Application base URL


2. **SMTP Configuration** (for email notifications)
  - SMTP host (e.g., smtp.gmail.com)
  - SMTP port (default: 587)
  - SMTP username
  - SMTP password
  - From email address
  - From name


3. **Stripe Configuration** (for billing)
  - Stripe secret key
  - Stripe publishable key
  - Stripe webhook secret


4. **Storage Configuration**
  - Storage provider (default: s3)
  - Storage configuration


**Environment Variables (for non-interactive mode):**


```bash
# Platform settings
export PLATFORM_NAME="synkora"
export PLATFORM_LOGO_URL="https://example.com/logo.png"
export SUPPORT_EMAIL="support@example.com"
export APP_BASE_URL="https://app.example.com"


# SMTP settings
export SMTP_HOST="smtp.gmail.com"
export SMTP_PORT="587"
export SMTP_USERNAME="your-email@gmail.com"
export SMTP_PASSWORD="your-password"
export SMTP_FROM_EMAIL="noreply@example.com"
export SMTP_FROM_NAME="Synkora"


# Stripe settings
export STRIPE_SECRET_KEY="sk_test_..."
export STRIPE_PUBLISHABLE_KEY="pk_test_..."
export STRIPE_WEBHOOK_SECRET="whsec_..."


# Storage settings
export STORAGE_PROVIDER="s3"
```


### Promoting Existing Users


To promote an existing user to Platform Owner:


```bash
python promote_to_platform_owner.py user@example.com
```


**Note:** The user must already exist and system roles must be seeded first.


### Complete Initial Setup Workflow


For a fresh installation, follow this order:


```bash
# 1. Set up environment
cp .env.example .env
# Edit .env with your configuration


# 2. Initialize database
alembic upgrade head


# 3. Create super admin (includes role seeding)
python create_super_admin.py


# 4. Configure platform defaults
python seed_platform_config.py


# 5. Start the application
uvicorn src.main:app --reload --host 0.0.0.0 --port 5001
```


## Development


### Running Tests


Tests are run automatically on every push and pull request via GitHub Actions.


```bash
# Run all tests
pytest


# Run with coverage
pytest --cov=src --cov-report=html --cov-report=xml


# Run unit tests only
pytest tests/unit/ -v


# Run integration tests only
pytest tests/integration/ -v


# Run specific test file
pytest tests/unit/test_models.py


# Run specific test by name
pytest -v -k "test_chat_stream"


# Run with verbose output and stop on first failure
pytest -v -x


# Run with coverage and generate reports
pytest --cov=src --cov-report=term --cov-report=html --cov-report=xml
```


### Test Structure


```
tests/
├── conftest.py              # Shared fixtures and configuration
├── unit/                    # Unit tests (fast, isolated)
│   ├── test_models.py
│   ├── test_services.py
│   └── ...
└── integration/             # Integration tests (require database/services)
   ├── test_api.py
   ├── agents/
   │   ├── test_chat_integration.py
   │   ├── test_conversations_integration.py
   │   └── test_llm_configs_integration.py
   └── ...
```


### Test Markers


```bash
# Run only unit tests
pytest -m unit


# Run only integration tests
pytest -m integration


# Run slow tests
pytest -m slow
```


### Database Migrations


```bash
# Create a new migration
alembic revision --autogenerate -m "Description of changes"


# Apply migrations
alembic upgrade head


# Rollback one migration
alembic downgrade -1


# View migration history
alembic history
```


### Code Quality


```bash
# Format code
ruff format .


# Lint code
ruff check .


# Type checking
basedpyright


# Run all checks
ruff format . && ruff check . && basedpyright
```


### Adding Dependencies


Using uv:
```bash
# Add production dependency
uv add package-name


# Add development dependency
uv add --dev package-name
```


Using pip:
```bash
# Edit pyproject.toml, then:
pip install -e .
```


## Configuration


Configuration is managed through environment variables and the `src/config/settings.py` module.


Key configuration areas:
- **Application**: Environment, debug mode, host/port
- **Database**: Connection pooling, timeouts
- **Redis**: Connection settings
- **JWT**: Token expiration, algorithm
- **CORS**: Allowed origins
- **Rate Limiting**: Request limits
- **File Upload**: Size limits, allowed extensions


See `.env.example` for all available options.


## API Documentation


Once the server is running, interactive API documentation is available at:
- Swagger UI: `http://localhost:5001/docs`
- ReDoc: `http://localhost:5001/redoc`
- OpenAPI JSON: `http://localhost:5001/openapi.json`


## Database Models


### Core Models


- **Tenant**: Organization/workspace for multi-tenancy
- **Account**: User accounts with authentication
- **TenantAccountJoin**: Many-to-many relationship with roles


### Model Features


- UUID primary keys
- Automatic timestamps (created_at, updated_at)
- Soft delete support
- Status tracking
- Utility methods (to_dict, update_from_dict)


## Testing


The test suite includes:


### Unit Tests
- Model validation and methods
- Business logic
- Utility functions


### Integration Tests
- Database operations
- API endpoints
- External service integrations


### Test Fixtures
- Database session management
- Test data factories
- Mock services


## Deployment


### Docker


```bash
# Build image
docker build -t synkora-api .


# Run container
docker run -p 5001:5001 --env-file .env synkora-api
```


### Docker Compose


```bash
# Start all services
docker-compose up -d


# View logs
docker-compose logs -f api


# Stop services
docker-compose down
```


### Production Checklist


- [ ] Set `APP_ENV=production`
- [ ] Use strong `SECRET_KEY` and `JWT_SECRET_KEY`
- [ ] Configure database connection pooling
- [ ] Set up Redis for caching and Celery
- [ ] Enable rate limiting
- [ ] Configure CORS origins
- [ ] Set up monitoring (Sentry, etc.)
- [ ] Configure logging
- [ ] Set up SSL/TLS
- [ ] Configure backup strategy
- [ ] Set up CI/CD pipeline


## Monitoring


### Health Checks


```bash
# API health
curl http://localhost:5001/health


# Database health
curl http://localhost:5001/health/db
```


### Logging


Logs are output in JSON format (configurable) and include:
- Request/response details
- Error traces
- Performance metrics
- Database queries (in debug mode)


### Metrics


Integration with monitoring services:
- Sentry for error tracking
- Prometheus for metrics
- Custom application metrics


## Troubleshooting


### Common Issues


**Database connection errors**
- Verify PostgreSQL is running
- Check DATABASE_URL in .env
- Ensure database exists


**Migration errors**
- Check for conflicting migrations
- Verify database schema matches models
- Review migration history with `alembic history`


**Import errors**
- Ensure virtual environment is activated
- Run `uv sync` or `pip install -e .`
- Check Python version (3.12+ required)


**Test failures**
- Ensure test database is configured
- Check test fixtures in conftest.py
- Run tests with `-v` for verbose output


## Contributing


1. Create a feature branch
2. Make your changes
3. Add/update tests
4. Run code quality checks
5. Submit a pull request


## License


See LICENSE file for details.


## Support


For issues and questions:
- GitHub Issues: [Project Issues](https://github.com/getsynkora/synkora-ai/issues)
- Documentation: [Full Documentation](https://docs.synkora.ai)



