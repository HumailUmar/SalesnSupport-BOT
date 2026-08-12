import { useEffect } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { Toaster } from 'react-hot-toast';
import { useAuthStore } from '@/stores/authStore';
import { ProtectedRoute } from '@/components/ProtectedRoute';
import { BotWorkspaceLayout } from '@/components/Layout/BotWorkspaceLayout';
import { Login } from '@/pages/Login';
import { Register } from '@/pages/Register';
import { BotsList } from '@/pages/BotsList';
import { Persona } from '@/pages/Persona';
import { Dashboard } from '@/pages/Dashboard';
import { Pricing } from '@/pages/Pricing';
import { Negotiations } from '@/pages/Negotiations';
import { NegotiationStages } from '@/pages/NegotiationStages';
import { FullScript } from '@/pages/FullScript';
import { Payments } from '@/pages/Payments';
import { Instalments } from '@/pages/Instalments';
import { Automation } from '@/pages/Automation';
import { CRM } from '@/pages/CRM';
import { HumanRequired } from '@/pages/HumanRequired';
import { Settings } from '@/pages/Settings';
import { PaymentRedirect } from '@/pages/PaymentRedirect';
import { PaymentSuccess } from '@/pages/PaymentSuccess';
import { PaymentFailed } from '@/pages/PaymentFailed';
import { PendingRequests } from '@/pages/PendingRequests';
import { LLMConfigs } from '@/pages/LLMConfigs';
import { QuestionBank } from '@/pages/QuestionBank';
import { AiConversations } from '@/pages/AiConversations';
import { Logs } from '@/pages/Logs';
import { InstalmentManager } from '@/pages/InstalmentManager';

function App() {
  const initAuth = useAuthStore((state) => state.initAuth);

  useEffect(() => {
    initAuth();
  }, [initAuth]);

  return (
    <BrowserRouter>
      <Toaster
        position="top-right"
        toastOptions={{
          duration: 4000,
          style: {
            background: '#363636',
            color: '#fff',
          },
          success: {
            duration: 3000,
            iconTheme: {
              primary: '#10b981',
              secondary: '#fff',
            },
          },
          error: {
            duration: 5000,
            iconTheme: {
              primary: '#ef4444',
              secondary: '#fff',
            },
          },
        }}
      />
      <Routes>
        {/* Public Routes */}
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<Register />} />
        <Route path="/payment-redirect" element={<PaymentRedirect />} />
        <Route path="/payment-success" element={<PaymentSuccess />} />
        <Route path="/payment-failed" element={<PaymentFailed />} />

        {/* Bot list — the post-login landing page */}
        <Route
          path="/bots"
          element={
            <ProtectedRoute>
              <BotsList />
            </ProtectedRoute>
          }
        />

        {/* Platform-admin only, outside any bot's workspace */}
        <Route
          path="/pending-requests"
          element={
            <ProtectedRoute>
              <PendingRequests />
            </ProtectedRoute>
          }
        />

        {/* One bot's independent workspace — its own pricing, negotiation
            stages, question bank, instalments, payments, CRM, automation,
            persona, and settings, plus a persistent test-chat panel. */}
        <Route
          path="/bots/:botId"
          element={
            <ProtectedRoute>
              <BotWorkspaceLayout />
            </ProtectedRoute>
          }
        >
          <Route index element={<Dashboard />} />
          <Route path="persona" element={<Persona />} />
          <Route path="pricing" element={<Pricing />} />
          <Route path="negotiations" element={<Negotiations />} />
          <Route path="negotiation-stages" element={<NegotiationStages />} />
          <Route path="full-script" element={<FullScript />} />
          <Route path="question-bank" element={<QuestionBank />} />
          <Route path="payments" element={<Payments />} />
          <Route path="instalments" element={<Instalments />} />
          <Route path="automation" element={<Automation />} />
          <Route path="crm" element={<CRM />} />
          <Route path="ai-conversations" element={<AiConversations />} />
          {/* Old direct routes (payments, instalments, automation, negotiations)
              are kept below for deep links; the sidebar now points here. */}
          <Route path="logs" element={<Logs />} />
          <Route path="instalment-manager" element={<InstalmentManager />} />
          <Route path="human-required" element={<HumanRequired />} />
          <Route path="llm-configs" element={<LLMConfigs />} />
          <Route path="settings" element={<Settings />} />
        </Route>

        {/* Catch all — land on the bot list */}
        <Route path="*" element={<Navigate to="/bots" replace />} />
      </Routes>
    </BrowserRouter>
  );
}

export default App;
