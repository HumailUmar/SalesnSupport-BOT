# Sales & Support Bot - Frontend Setup Guide

## 🎉 Complete React Admin Panel

A fully functional React admin panel has been created for your Sales & Support Bot system!

## 📦 What's Included

### Pages & Features
1. **Authentication**
   - Login page with JWT authentication
   - Registration page for new admins
   - Protected routes with automatic redirect
   - Session management

2. **Dashboard**
   - Statistics overview cards
   - Revenue trend charts
   - Order status distribution
   - Recent activity feed

3. **Pricing Management**
   - View all pricing rules
   - Upload Excel files (bulk import)
   - Real-time price calculator
   - Search and filter capabilities

4. **Negotiation Management**
   - Track 13-stage negotiations
   - Advance negotiation stages
   - Filter by status
   - View negotiation history

5. **Payment Management**
   - Create payment links (Stripe/Meezan)
   - Track payment status
   - Copy payment links
   - Payment statistics

6. **Instalment Plans**
   - View all instalment plans
   - Track payment schedules
   - Monitor overdue payments
   - Progress visualization

7. **Automation**
   - View automation sequences
   - Monitor active executions
   - Start/stop automations
   - Track progress

8. **CRM Integration**
   - Manage client profiles
   - View order history
   - Search clients
   - Client statistics

9. **Bot Chat Interface**
   - Test bot in real-time
   - Conversation history
   - Create new conversations
   - Live messaging

10. **Settings**
    - General settings (VAT, fees)
    - Payment gateway configuration
    - CRM integration settings
    - Webhook endpoints

## 🚀 Quick Start

### Step 1: Navigate to Frontend Directory
```bash
cd "c:\Users\neww\Documents\Sales n Support BOT\frontend"
```

### Step 2: Install Dependencies
```bash
npm install
```

This will install all required packages:
- React 18.2 + TypeScript
- Vite (build tool)
- TailwindCSS (styling)
- React Router v6 (routing)
- Axios (API calls)
- Zustand (state management)
- Recharts (charts)
- Lucide React (icons)
- React Hot Toast (notifications)
- date-fns (date formatting)

### Step 3: Configure Environment
The `.env` file is already created with default settings:
```
VITE_API_URL=http://localhost:8000
VITE_WS_URL=ws://localhost:8000
```

If your backend runs on a different port, update these values.

### Step 4: Start Backend (if not running)
```bash
cd "../backend"
# Activate virtual environment
.\.venv\Scripts\activate
# Start FastAPI server
uvicorn app:app --reload --port 8000
```

### Step 5: Start Frontend Dev Server
```bash
cd "../frontend"
npm run dev
```

The admin panel will be available at: **http://localhost:3000**

## 🔑 First Time Login

### Option 1: Register New Account
1. Open http://localhost:3000
2. Click "Sign up" or go to `/register`
3. Fill in your details
4. Create account

### Option 2: Use Existing Credentials
If you already have backend credentials, use them at `/login`

## 📱 Features Demo

### Dashboard
- Navigate to http://localhost:3000
- View overview statistics
- Check revenue trends
- Monitor recent activity

### Test Bot Chat
1. Click "Bot Chat" in sidebar
2. Click "New Conversation"
3. Type messages to test bot
4. View real-time responses

### Upload Pricing
1. Go to "Pricing" page
2. Click "Upload Excel"
3. Select your pricing Excel file
4. Click "Upload File"

### Create Payment Link
1. Go to "Payments" page
2. Click "Create Payment Link"
3. Fill in client details
4. Generate and copy link

## 🎨 Design Features

- **Responsive**: Works on desktop, tablet, and mobile
- **Modern UI**: Clean, professional design
- **Dark Mode Ready**: Easy to implement
- **Accessible**: WCAG compliant
- **Fast**: Optimized performance
- **Type Safe**: Full TypeScript support

## 📊 Technology Stack

```
Frontend Stack:
├── React 18.2          → UI Framework
├── TypeScript          → Type Safety
├── Vite               → Build Tool
├── TailwindCSS        → Styling
├── React Router v6    → Routing
├── Axios              → HTTP Client
├── Zustand            → State Management
├── Recharts           → Charts
├── Lucide React       → Icons
└── React Hot Toast    → Notifications
```

## 🔧 Available Scripts

```bash
# Start development server
npm run dev

# Build for production
npm run build

# Preview production build
npm run preview

# Run linter
npm run lint
```

## 📁 Project Structure

```
frontend/
├── src/
│   ├── components/          # Reusable components
│   │   ├── Layout/
│   │   │   └── DashboardLayout.tsx
│   │   └── ProtectedRoute.tsx
│   ├── lib/
│   │   └── axios.ts         # API configuration
│   ├── pages/               # Page components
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
│   ├── services/
│   │   └── authService.ts   # Authentication
│   ├── stores/
│   │   └── authStore.ts     # Global state
│   ├── types/
│   │   └── index.ts         # TypeScript types
│   ├── App.tsx              # Main app
│   ├── main.tsx             # Entry point
│   └── index.css            # Global styles
├── .env                     # Environment config
├── package.json             # Dependencies
├── vite.config.ts           # Vite config
├── tailwind.config.js       # Tailwind config
└── README.md                # Documentation
```

## 🔗 API Integration

The frontend is fully integrated with your backend Engine Room API:

- **Authentication**: `/api/v1/auth/*`
- **Pricing**: `/api/v1/engine-room/pricing/*`
- **Negotiations**: `/api/v1/engine-room/negotiation/*`
- **Payments**: `/api/v1/engine-room/payments/*`
- **Instalments**: `/api/v1/engine-room/instalments/*`
- **Automation**: `/api/v1/engine-room/automation/*`
- **CRM**: `/api/v1/engine-room/crm/*`
- **Settings**: `/api/v1/engine-room/settings`

All API calls include:
- Automatic JWT token injection
- Error handling with toast notifications
- Request/response interceptors
- CORS support

## 🚢 Deployment Options

### Option 1: Vercel (Recommended)
```bash
npm install -g vercel
npm run build
vercel
```

### Option 2: Netlify
```bash
npm install -g netlify-cli
npm run build
netlify deploy --prod --dir=dist
```

### Option 3: Docker
```bash
docker build -t sales-bot-frontend .
docker run -p 3000:80 sales-bot-frontend
```

### Option 4: Traditional Hosting
```bash
npm run build
# Upload 'dist' folder to your hosting
```

## ⚙️ Configuration

### Environment Variables

For production, update `.env`:
```bash
VITE_API_URL=https://api.yourdomain.com
VITE_WS_URL=wss://api.yourdomain.com
```

### Backend CORS

Ensure backend allows your frontend domain in `backend/.env`:
```
CORS_ORIGINS=http://localhost:3000,https://yourdomain.com
```

## 🐛 Troubleshooting

### Issue: API Connection Failed
**Solution**: 
- Check backend is running: `curl http://localhost:8000/health`
- Verify `.env` file has correct API URL

### Issue: Login Not Working
**Solution**:
- Check backend authentication endpoints
- Verify JWT token is being sent in headers
- Check browser console for errors

### Issue: Charts Not Showing
**Solution**:
- Check if API returns data
- Verify Recharts is installed: `npm list recharts`
- Clear browser cache

### Issue: Build Fails
**Solution**:
```bash
rm -rf node_modules package-lock.json
npm install
npm run build
```

## 📈 Performance

The frontend is optimized for performance:
- **Code splitting**: Routes lazy-loaded
- **Tree shaking**: Unused code removed
- **Minification**: Production builds minified
- **Caching**: Static assets cached
- **Lazy loading**: Images and components

## 🔒 Security

- JWT tokens stored in localStorage
- All API calls authenticated
- Protected routes redirect to login
- Input validation on all forms
- XSS protection built-in
- HTTPS recommended for production

## 📚 Next Steps

1. ✅ Start the frontend: `npm run dev`
2. ✅ Test all features
3. ✅ Upload pricing data
4. ✅ Test bot chat
5. ✅ Configure settings
6. ✅ Deploy to production

## 🎯 Feature Highlights

### Real-time Bot Testing
- Chat interface to test bot responses
- Conversation history tracking
- New conversation creation
- WebSocket support ready

### Excel Upload
- Drag & drop interface
- Bulk pricing import
- Progress tracking
- Error reporting

### Interactive Charts
- Revenue trends (6 months)
- Status distribution
- Responsive design
- Hover tooltips

### Smart Filters
- Search across all fields
- Multi-criteria filtering
- Real-time updates
- Persistent state

## 💡 Tips

1. **Development**: Use React DevTools browser extension
2. **Debugging**: Check browser console and Network tab
3. **State**: Use Zustand DevTools for state debugging
4. **Performance**: Run Lighthouse audits
5. **Testing**: Test on different devices and browsers

## 🤝 Support

If you encounter issues:
1. Check this guide
2. Review browser console errors
3. Check backend logs
4. Verify API endpoints
5. Test with Postman

## 🎉 Congratulations!

Your Sales & Support Bot now has a fully functional, modern admin panel!

**Features**: ✅ All implemented  
**Integration**: ✅ Complete  
**Responsive**: ✅ Mobile-ready  
**Production-ready**: ✅ Yes  

Enjoy managing your bot! 🚀
