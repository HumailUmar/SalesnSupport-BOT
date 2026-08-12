# Sales & Support Bot - Admin Panel Frontend

A comprehensive React-based admin panel for managing the Sales & Support Bot system. Built with modern technologies for a seamless user experience.

## 🚀 Features

### Core Features
- **Dashboard**: Overview with statistics, charts, and recent activity
- **Pricing Management**: Upload Excel files, calculate prices, manage pricing rules
- **Negotiation Tracking**: Monitor 13-stage negotiation flow, advance stages, track history
- **Payment Management**: Create payment links, track Stripe/Meezan transactions
- **Instalment Plans**: Manage payment schedules, track installments
- **Automation**: Configure and monitor automated follow-up sequences
- **CRM Integration**: Manage clients, view order history, sync with external CRM
- **Bot Chat Interface**: Real-time chat testing with conversation history
- **Settings**: Configure payment gateways, CRM, webhooks, and general settings

### Technical Features
- **Authentication**: JWT-based auth with protected routes
- **Real-time Updates**: WebSocket support for live chat
- **Responsive Design**: Mobile-first, works on all devices
- **Error Handling**: Comprehensive error messages and toast notifications
- **State Management**: Zustand for efficient state management
- **API Integration**: Full integration with backend Engine Room API

## 🛠️ Tech Stack

- **React 18.2** - UI framework
- **TypeScript** - Type safety
- **Vite** - Build tool and dev server
- **TailwindCSS** - Utility-first CSS framework
- **React Router v6** - Client-side routing
- **Axios** - HTTP client with interceptors
- **Zustand** - State management
- **Recharts** - Data visualization
- **Lucide React** - Icon library
- **React Hot Toast** - Notifications
- **date-fns** - Date formatting

## 📋 Prerequisites

- **Node.js**: v18 or higher
- **npm** or **yarn**: Latest version
- **Backend API**: Running at `http://localhost:8000`

## 🔧 Installation

### 1. Clone and Install

```bash
cd frontend
npm install
```

### 2. Configure Environment

Create a `.env` file in the frontend directory:

```bash
VITE_API_URL=http://localhost:8000
VITE_WS_URL=ws://localhost:8000
```

For production, update with your actual API URL:

```bash
VITE_API_URL=https://api.yourdomain.com
VITE_WS_URL=wss://api.yourdomain.com
```

### 3. Start Development Server

```bash
npm run dev
```

The application will be available at `http://localhost:3000`

## 🏗️ Build for Production

```bash
npm run build
```

The production-ready files will be in the `dist` folder.

### Preview Production Build

```bash
npm run preview
```

## 📁 Project Structure

```
frontend/
├── public/                 # Static assets
├── src/
│   ├── components/        # Reusable components
│   │   └── Layout/       # Layout components
│   ├── lib/              # Utility libraries
│   │   └── axios.ts      # Axios configuration
│   ├── pages/            # Page components
│   │   ├── Dashboard.tsx
│   │   ├── Pricing.tsx
│   │   ├── Negotiations.tsx
│   │   ├── Payments.tsx
│   │   ├── Instalments.tsx
│   │   ├── Automation.tsx
│   │   ├── CRM.tsx
│   │   ├── BotChat.tsx
│   │   ├── Settings.tsx
│   │   ├── Login.tsx
│   │   └── Register.tsx
│   ├── services/         # API services
│   │   └── authService.ts
│   ├── stores/           # Zustand stores
│   │   └── authStore.ts
│   ├── types/            # TypeScript types
│   │   └── index.ts
│   ├── App.tsx           # Main app component
│   ├── main.tsx          # Entry point
│   └── index.css         # Global styles
├── .env                  # Environment variables
├── .env.example          # Environment template
├── index.html            # HTML template
├── package.json          # Dependencies
├── tsconfig.json         # TypeScript config
├── tailwind.config.js    # Tailwind config
├── vite.config.ts        # Vite config
└── README.md            # This file
```

## 🔐 Authentication

The admin panel uses JWT-based authentication:

1. **Register**: Create a new admin account at `/register`
2. **Login**: Sign in at `/login`
3. **Token Storage**: JWT token stored in localStorage
4. **Auto-refresh**: Token automatically included in all API requests
5. **Session Management**: Automatic logout on token expiration

## 🎨 Key Components

### Dashboard
- Overview statistics cards
- Revenue trend chart (6 months)
- Order status distribution pie chart
- Recent activity feed

### Pricing Management
- **List View**: All pricing rules with filters
- **Calculator**: Real-time price calculation
- **Excel Upload**: Bulk upload pricing rules
- **Filters**: Search and filter by region

### Negotiation Tracking
- **Stage Tracking**: 13-stage negotiation flow
- **Advance Stages**: One-click stage advancement
- **Status Filters**: Filter by active/won/lost/escalated
- **History**: Complete negotiation timeline

### Payment Management
- **Create Links**: Generate Stripe/Meezan payment links
- **Track Status**: Monitor payment lifecycle
- **Copy Links**: One-click link copying
- **Statistics**: Success rate and totals

### Instalment Plans
- **Schedule View**: Complete payment schedules
- **Progress Tracking**: Visual progress bars
- **Status Management**: Track paid/pending/overdue
- **Client Details**: Linked to client profiles

### Automation
- **Sequences**: View all automation sequences
- **Active Executions**: Monitor running automations
- **Progress Tracking**: Step-by-step progress
- **Stop Control**: Stop active sequences

### CRM
- **Client List**: All clients with search
- **Order History**: View client orders
- **Statistics**: Total clients, orders, revenue
- **Recurring Tracking**: Identify repeat clients

### Bot Chat Interface
- **Conversation List**: All chat conversations
- **Real-time Chat**: Live messaging with bot
- **Message History**: Complete conversation history
- **New Conversations**: Start fresh chats
- **Testing**: Test bot responses in real-time

### Settings
- **General**: VAT and transaction fees
- **Payment Gateways**: Stripe and Meezan config
- **CRM Integration**: API URL and credentials
- **Webhooks**: Webhook endpoints and secrets

## 🌐 API Integration

All API calls go through the axios instance with:
- **Base URL**: Configured via environment variable
- **Auth Header**: Automatic JWT token injection
- **Error Handling**: Global error interceptor
- **Request/Response Logging**: Debug mode support

### Example API Call

```typescript
import axiosInstance from '@/lib/axios';

// GET request
const response = await axiosInstance.get('/api/v1/engine-room/pricing/rules');

// POST request
const response = await axiosInstance.post('/api/v1/engine-room/pricing/calculate', {
  client_region: 'UAE',
  task_name: 'DBA Thesis',
});
```

## 🔄 State Management

Using Zustand for global state:

```typescript
// Auth Store
const { user, token, login, logout } = useAuthStore();

// Usage
await login(email, password);
await logout();
```

## 🎯 Routes

| Path | Component | Description |
|------|-----------|-------------|
| `/login` | Login | User authentication |
| `/register` | Register | New user registration |
| `/` | Dashboard | Main dashboard |
| `/pricing` | Pricing | Pricing management |
| `/negotiations` | Negotiations | Negotiation tracking |
| `/payments` | Payments | Payment management |
| `/instalments` | Instalments | Instalment plans |
| `/automation` | Automation | Automation sequences |
| `/crm` | CRM | Client management |
| `/bot-chat` | BotChat | Bot testing interface |
| `/settings` | Settings | System settings |

## 🚢 Deployment

### Deploy to Vercel

```bash
# Install Vercel CLI
npm i -g vercel

# Deploy
vercel
```

### Deploy to Netlify

```bash
# Install Netlify CLI
npm i -g netlify-cli

# Build and deploy
npm run build
netlify deploy --prod --dir=dist
```

### Deploy with Docker

Create a `Dockerfile`:

```dockerfile
FROM node:18-alpine as build
WORKDIR /app
COPY package*.json ./
RUN npm install
COPY . .
RUN npm run build

FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
```

Create `nginx.conf`:

```nginx
server {
    listen 80;
    server_name _;
    root /usr/share/nginx/html;
    index index.html;

    location / {
        try_files $uri $uri/ /index.html;
    }

    location /api {
        proxy_pass http://backend:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

Build and run:

```bash
docker build -t sales-bot-frontend .
docker run -p 3000:80 sales-bot-frontend
```

## 🐛 Troubleshooting

### Common Issues

**1. API Connection Failed**
```bash
# Check backend is running
curl http://localhost:8000/health

# Verify VITE_API_URL in .env
cat .env
```

**2. Build Errors**
```bash
# Clear cache and reinstall
rm -rf node_modules package-lock.json
npm install
```

**3. Type Errors**
```bash
# Rebuild TypeScript
npm run build
```

**4. CORS Errors**
- Ensure backend CORS is configured for `http://localhost:3000`
- Check `CORS_ORIGINS` in backend `.env`

## 📊 Performance Tips

1. **Code Splitting**: Routes are lazy-loaded automatically
2. **Image Optimization**: Use WebP format for images
3. **Caching**: Configure proper cache headers
4. **Bundle Size**: Run `npm run build` to see bundle analysis
5. **Lighthouse**: Run Lighthouse audits regularly

## 🔒 Security

- **JWT Tokens**: Stored in localStorage (consider httpOnly cookies for production)
- **API Keys**: Never commit `.env` files
- **HTTPS**: Always use HTTPS in production
- **CSP Headers**: Configure Content Security Policy
- **Input Validation**: All forms have client-side validation

## 🧪 Testing (Future Enhancement)

To add tests:

```bash
npm install -D vitest @testing-library/react @testing-library/jest-dom
```

## 📝 License

This project is part of the Sales & Support Bot system.

## 👥 Support

For issues or questions:
- Check backend logs
- Review browser console
- Verify API endpoints
- Check network tab in DevTools

## 🔄 Updates

To update dependencies:

```bash
npm update
npm audit fix
```

## 🎉 Getting Started Checklist

- [ ] Install Node.js v18+
- [ ] Clone repository
- [ ] Run `npm install`
- [ ] Configure `.env` file
- [ ] Start backend server
- [ ] Run `npm run dev`
- [ ] Open `http://localhost:3000`
- [ ] Register admin account
- [ ] Test all features

## 📚 Additional Resources

- [React Documentation](https://react.dev)
- [Vite Documentation](https://vitejs.dev)
- [TailwindCSS Documentation](https://tailwindcss.com)
- [React Router Documentation](https://reactrouter.com)
- [Zustand Documentation](https://github.com/pmndrs/zustand)

