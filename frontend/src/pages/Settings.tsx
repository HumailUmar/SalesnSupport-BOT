import React, { useState, useEffect } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { Settings as SettingsIcon, CreditCard, Key, Webhook, Save, AlertTriangle, Mail, SlidersHorizontal, Plus, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';

/** One `custom_settings` entry, held as an ordered row rather than an object
 *  so a half-typed or temporarily-duplicate key doesn't collapse the list
 *  while the admin is editing it. Collapsed to an object only on save. */
interface CustomSettingRow {
  key: string;
  value: string;
}

interface SettingsData {
  stripe_api_key?: string;
  meezan_api_key?: string;
  crm_api_url?: string;
  crm_api_key?: string;
  vat_percentage: number;
  transaction_fee_percentage: number;
  webhook_secret?: string;
  urgent_deadline_days: number;
}

interface EscalationContacts {
  escalation_sales_contact: string;
  escalation_support_contact: string;
}

export const Settings: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [activeTab, setActiveTab] = useState<'general' | 'payment' | 'crm' | 'webhooks' | 'escalation' | 'custom'>('general');
  const [settings, setSettings] = useState<SettingsData>({
    vat_percentage: 5.0,
    transaction_fee_percentage: 4.0,
    urgent_deadline_days: 3,
  });
  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);

  const [escalation, setEscalation] = useState<EscalationContacts>({
    escalation_sales_contact: '',
    escalation_support_contact: '',
  });
  const [escalationLoading, setEscalationLoading] = useState(true);
  const [escalationSaving, setEscalationSaving] = useState(false);

  const [customRows, setCustomRows] = useState<CustomSettingRow[]>([]);
  const [customSaving, setCustomSaving] = useState(false);
  const [negotiationEnabled, setNegotiationEnabled] = useState(true);

  /**
   * Conversation memory window — how many past messages the bot keeps in
   * context. Lives on the AI_module persona (`memory_window_n`), not on
   * ProductConfig, so saving it is a read-modify-write of the whole persona:
   * AI_module's PUT replaces the entire CustomerConfig, and sending one field
   * alone would blank the rest. The fetched persona is kept in full for that.
   */
  const [memoryWindow, setMemoryWindow] = useState<number | ''>('');
  const [personaConfig, setPersonaConfig] = useState<Record<string, any> | null>(null);
  const [aiConfigId, setAiConfigId] = useState<string | null>(null);

  const fetchPersonaMemory = async () => {
    if (!botId) return;
    try {
      const bot = await axiosInstance.get(`/api/v1/engine-room/bots/${botId}`);
      const cfgId = bot.data.ai_customer_config_id;
      if (!cfgId) return; // no persona yet — field stays disabled with a hint
      const persona = await axiosInstance.get(`/api/v1/engine-room/ai-module/bots/${cfgId}`);
      setAiConfigId(cfgId);
      setPersonaConfig(persona.data);
      setMemoryWindow(
        typeof persona.data.memory_window_n === 'number' ? persona.data.memory_window_n : ''
      );
    } catch (error) {
      console.error('Failed to fetch persona memory window:', error);
    }
  };

  const saveMemoryWindow = async () => {
    if (!aiConfigId || !personaConfig || memoryWindow === '') return;
    if (personaConfig.memory_window_n === memoryWindow) return; // unchanged — skip the round-trip
    const payload: Record<string, any> = { ...personaConfig, memory_window_n: memoryWindow };
    // Server-managed fields AI_module rejects on a round-trip.
    delete payload.id;
    delete payload.created_at;
    delete payload.updated_at;
    await axiosInstance.put(`/api/v1/engine-room/ai-module/bots/${aiConfigId}`, payload);
    setPersonaConfig({ ...personaConfig, memory_window_n: memoryWindow });
  };

  useEffect(() => {
    fetchSettings();
    fetchEscalationContacts();
    fetchPersonaMemory();
  }, [botId]);

  const fetchSettings = async () => {
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/settings', { params: { bot_id: botId } });
      setSettings(response.data);
    } catch (error) {
      console.error('Failed to fetch settings:', error);
    } finally {
      setIsLoading(false);
    }
  };

  const handleSave = async () => {
    setIsSaving(true);
    try {
      await axiosInstance.put('/api/v1/engine-room/settings', settings, { params: { bot_id: botId } });
      // `negotiation_enabled` lives on the product config rather than the
      // dashboard settings blob, so it saves through the config endpoint.
      if (botId) {
        try {
          await axiosInstance.put(`/api/v1/engine-room/config/${botId}`, {
            negotiation_enabled: negotiationEnabled,
          });
        } catch (error: any) {
          if (error?.response?.status === 404) {
            await axiosInstance.post('/api/v1/engine-room/config', {
              product_id: botId,
              negotiation_enabled: negotiationEnabled,
            });
          } else {
            throw error;
          }
        }
      }
      // Persona-side setting; separate endpoint, same Save button. A failure
      // here shouldn't mask that the rest saved fine, so it warns specifically.
      try {
        await saveMemoryWindow();
      } catch (error) {
        console.error('Failed to save memory window:', error);
        toast.error('Settings saved, but the memory window could not be updated');
      }
      toast.success('Settings saved successfully!');
    } catch (error) {
      console.error('Failed to save settings:', error);
    } finally {
      setIsSaving(false);
    }
  };

  const fetchEscalationContacts = async () => {
    if (!botId) return;
    try {
      const response = await axiosInstance.get(`/api/v1/engine-room/config/${botId}`);
      setEscalation({
        escalation_sales_contact: response.data.escalation_sales_contact || '',
        escalation_support_contact: response.data.escalation_support_contact || '',
      });
      setNegotiationEnabled(response.data.negotiation_enabled !== false);
      const custom = response.data.custom_settings || {};
      setCustomRows(
        Object.keys(custom)
          .sort()
          .map((key) => ({ key, value: custom[key] === null ? '' : String(custom[key]) }))
      );
    } catch (error) {
      console.error('Failed to fetch escalation contacts:', error);
    } finally {
      setEscalationLoading(false);
    }
  };

  const handleSaveCustom = async () => {
    const trimmed = customRows
      .map((row) => ({ key: row.key.trim(), value: row.value }))
      .filter((row) => row.key !== '');

    const duplicate = trimmed.find(
      (row, i) => trimmed.findIndex((other) => other.key === row.key) !== i
    );
    if (duplicate) {
      toast.error(`Duplicate key: "${duplicate.key}"`);
      return;
    }

    // Sent as a whole map, not a patch — the backend replaces the dict, so a
    // row the admin deleted here is genuinely gone after saving.
    const custom_settings = Object.fromEntries(trimmed.map((row) => [row.key, row.value]));

    setCustomSaving(true);
    try {
      try {
        await axiosInstance.put(`/api/v1/engine-room/config/${botId}`, { custom_settings });
      } catch (error: any) {
        if (error?.response?.status === 404) {
          await axiosInstance.post('/api/v1/engine-room/config', { product_id: botId, custom_settings });
        } else {
          throw error;
        }
      }
      toast.success('Business rules saved successfully!');
    } catch (error) {
      console.error('Failed to save custom settings:', error);
      toast.error('Failed to save business rules');
    } finally {
      setCustomSaving(false);
    }
  };

  const handleSaveEscalation = async () => {
    setEscalationSaving(true);
    const payload = {
      escalation_sales_contact: escalation.escalation_sales_contact.trim() || null,
      escalation_support_contact: escalation.escalation_support_contact.trim() || null,
    };
    try {
      try {
        await axiosInstance.put(`/api/v1/engine-room/config/${botId}`, payload);
      } catch (error: any) {
        // No saved config row exists yet for this product — create one instead.
        if (error?.response?.status === 404) {
          await axiosInstance.post('/api/v1/engine-room/config', { product_id: botId, ...payload });
        } else {
          throw error;
        }
      }
      toast.success('Escalation contacts saved successfully!');
    } catch (error) {
      console.error('Failed to save escalation contacts:', error);
      toast.error('Failed to save escalation contacts');
    } finally {
      setEscalationSaving(false);
    }
  };

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary-600"></div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Settings</h1>
        <p className="mt-1 text-sm text-slate-500">Configure your bot and integrations</p>
      </div>

      {/* Tabs */}
      <div className="border-b border-slate-200">
        <nav className="-mb-px flex space-x-8">
          {[
            { id: 'general', name: 'General', icon: SettingsIcon },
            { id: 'payment', name: 'Payment Gateways', icon: CreditCard },
            { id: 'crm', name: 'CRM Integration', icon: Key },
            { id: 'webhooks', name: 'Webhooks', icon: Webhook },
            { id: 'escalation', name: 'Escalation Contacts', icon: AlertTriangle },
            { id: 'custom', name: 'Business Rules', icon: SlidersHorizontal },
          ].map((tab) => (
            <button
              key={tab.id}
              onClick={() => setActiveTab(tab.id as any)}
              className={`${
                activeTab === tab.id
                  ? 'border-primary-600 text-primary-600'
                  : 'border-transparent text-slate-500 hover:text-slate-700 hover:border-slate-300'
              } flex items-center whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm transition-colors`}
            >
              <tab.icon className="w-4 h-4 mr-2" />
              {tab.name}
            </button>
          ))}
        </nav>
      </div>

      {/* General Settings */}
      {activeTab === 'general' && (
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <h3 className="text-base font-semibold text-slate-900 mb-4">General Settings</h3>
          <div className="space-y-6">
            {/* Not every business haggles. Without this toggle a fixed-list-price
                bot still carried the whole stage ladder, floor enforcement and
                discount rounds with no way to opt out. */}
            <div>
              <label className="flex items-center gap-2.5 text-sm font-medium text-slate-700">
                <input
                  type="checkbox"
                  checked={negotiationEnabled}
                  onChange={(e) => setNegotiationEnabled(e.target.checked)}
                  className="rounded border-slate-300"
                />
                This bot negotiates on price
              </label>
              <p className="text-xs text-slate-500 mt-1.5 ml-6">
                Turn off for fixed list pricing — the bot quotes its price and holds it.
                Negotiation stages and discounts are then unused.
              </p>
            </div>

            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">
                Conversation memory window (messages)
              </label>
              <input
                type="number"
                min={1}
                step={1}
                value={memoryWindow}
                onChange={(e) => {
                  const value = e.target.value;
                  setMemoryWindow(value === '' ? '' : Math.max(1, parseInt(value, 10) || 1));
                }}
                disabled={!aiConfigId}
                className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition disabled:opacity-50"
              />
              <p className="text-xs text-slate-500 mt-1.5">
                {aiConfigId
                  ? 'How many past messages the bot keeps in context per conversation.'
                  : 'Set up the Persona page first — this is stored on the bot’s persona.'}
              </p>
            </div>

            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">
                VAT Percentage (%)
              </label>
              <input
                type="number"
                value={settings.vat_percentage}
                onChange={(e) => {
                  const value = e.target.value === '' ? 0 : parseFloat(e.target.value);
                  if (!Number.isNaN(value)) setSettings({ ...settings, vat_percentage: value });
                }}
                step="0.1"
                className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
              />
              <p className="text-xs text-slate-500 mt-1.5">Applied to all payments</p>
            </div>

            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">
                Transaction Fee Percentage (%)
              </label>
              <input
                type="number"
                value={settings.transaction_fee_percentage}
                onChange={(e) => {
                  const value = e.target.value === '' ? 0 : parseFloat(e.target.value);
                  if (!Number.isNaN(value)) setSettings({ ...settings, transaction_fee_percentage: value });
                }}
                step="0.1"
                className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
              />
              <p className="text-xs text-slate-500 mt-1.5">Payment gateway processing fee</p>
            </div>

            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">
                Urgent Order Threshold (days)
              </label>
              <input
                type="number"
                min={0}
                value={settings.urgent_deadline_days}
                onChange={(e) => {
                  const value = e.target.value === '' ? 0 : parseInt(e.target.value, 10);
                  if (!Number.isNaN(value)) setSettings({ ...settings, urgent_deadline_days: value });
                }}
                step="1"
                className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
              />
              <p className="text-xs text-slate-500 mt-1.5">
                Orders with a deadline fewer than this many days away are treated as urgent:
                full payment only, no instalment plan of any kind is offered or created.
              </p>
            </div>
          </div>
        </div>
      )}

      {/* Payment Gateway Settings */}
      {activeTab === 'payment' && (
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <h3 className="text-base font-semibold text-slate-900 mb-4">Payment Gateway Configuration</h3>
          <div className="space-y-6">
            <div>
              <h4 className="text-sm font-semibold text-slate-900 mb-3">Stripe</h4>
              <div className="space-y-4">
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-2">
                    Stripe API Key
                  </label>
                  <input
                    type="password"
                    value={settings.stripe_api_key || ''}
                    onChange={(e) => setSettings({ ...settings, stripe_api_key: e.target.value })}
                    placeholder="sk_live_..."
                    className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                  />
                  <p className="text-xs text-slate-500 mt-1.5">Your Stripe secret API key</p>
                </div>
              </div>
            </div>

            <div className="border-t border-slate-100 pt-6">
              <h4 className="text-sm font-semibold text-slate-900 mb-3">Meezan Bank</h4>
              <div className="space-y-4">
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-2">
                    Meezan API Key
                  </label>
                  <input
                    type="password"
                    value={settings.meezan_api_key || ''}
                    onChange={(e) => setSettings({ ...settings, meezan_api_key: e.target.value })}
                    placeholder="meezan_..."
                    className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                  />
                  <p className="text-xs text-slate-500 mt-1.5">Your Meezan Bank API key</p>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* CRM Integration Settings */}
      {activeTab === 'crm' && (
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <h3 className="text-base font-semibold text-slate-900 mb-4">CRM Integration</h3>
          <div className="space-y-6">
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">
                CRM API URL
              </label>
              <input
                type="url"
                value={settings.crm_api_url || ''}
                onChange={(e) => setSettings({ ...settings, crm_api_url: e.target.value })}
                placeholder="https://crm.example.com/api"
                className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
              />
              <p className="text-xs text-slate-500 mt-1.5">Base URL for your CRM API</p>
            </div>

            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">
                CRM API Key
              </label>
              <input
                type="password"
                value={settings.crm_api_key || ''}
                onChange={(e) => setSettings({ ...settings, crm_api_key: e.target.value })}
                placeholder="Your CRM API key"
                className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
              />
              <p className="text-xs text-slate-500 mt-1.5">Authentication key for CRM access</p>
            </div>

            <div className="bg-primary-50 border border-primary-100 rounded-xl p-4">
              <h4 className="text-sm font-semibold text-primary-900 mb-2">CRM Sync Information</h4>
              <p className="text-xs text-primary-700">
                Orders and client information will be automatically synced to your CRM after successful payments.
              </p>
            </div>
          </div>
        </div>
      )}

      {/* Webhook Settings */}
      {activeTab === 'webhooks' && (
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <h3 className="text-base font-semibold text-slate-900 mb-4">Webhook Configuration</h3>
          <div className="space-y-6">
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">
                Webhook Secret
              </label>
              <input
                type="password"
                value={settings.webhook_secret || ''}
                onChange={(e) => setSettings({ ...settings, webhook_secret: e.target.value })}
                placeholder="whsec_..."
                className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
              />
              <p className="text-xs text-slate-500 mt-1.5">Webhook signing secret for verification</p>
            </div>

            <div className="bg-slate-50 border border-slate-200 rounded-xl p-4">
              <h4 className="text-sm font-semibold text-slate-900 mb-3">Webhook Endpoints</h4>
              <div className="space-y-2 text-sm">
                <div className="flex items-center justify-between py-2 border-b border-slate-200">
                  <span className="text-slate-600">Stripe Webhook:</span>
                  <code className="bg-white px-2 py-1 rounded-lg text-xs text-primary-600 border border-slate-200">
                    {window.location.origin}/api/v1/engine-room/webhooks/stripe
                  </code>
                </div>
                <div className="flex items-center justify-between py-2">
                  <span className="text-slate-600">Meezan Webhook:</span>
                  <code className="bg-white px-2 py-1 rounded-lg text-xs text-primary-600 border border-slate-200">
                    {window.location.origin}/api/v1/engine-room/webhooks/meezan
                  </code>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Escalation Contacts */}
      {activeTab === 'escalation' && (
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <h3 className="text-base font-semibold text-slate-900 mb-4">Escalation Contacts</h3>

          {escalationLoading ? (
            <div className="flex items-center justify-center h-32">
              <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary-600"></div>
            </div>
          ) : (
            <div className="space-y-6">
              <div className="bg-blue-50 border border-blue-100 rounded-xl p-4 flex items-start gap-3">
                <AlertTriangle className="w-5 h-5 text-blue-600 mt-0.5 flex-shrink-0" />
                <p className="text-sm text-blue-800">
                  When a conversation is escalated to a human, it's routed to
                  whichever of these matches the conversation's mode at the
                  time — a support issue goes to the Support contact, a sales
                  issue goes to the Sales contact. If only one is set, every
                  escalation falls back to it regardless of mode.
                </p>
              </div>

              <div>
                <label className="block text-sm font-medium text-slate-700 mb-2">
                  Support Escalation Contact
                </label>
                <div className="relative">
                  <Mail className="w-4 h-4 text-slate-400 absolute left-4 top-1/2 -translate-y-1/2" />
                  <input
                    type="email"
                    value={escalation.escalation_support_contact}
                    onChange={(e) =>
                      setEscalation({ ...escalation, escalation_support_contact: e.target.value })
                    }
                    placeholder="support-lead@example.com"
                    className="w-full pl-11 pr-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                  />
                </div>
                <p className="text-xs text-slate-500 mt-1.5">
                  Notified when a support conversation (order status, feedback,
                  complaints) is handed over to a human.
                </p>
              </div>

              <div>
                <label className="block text-sm font-medium text-slate-700 mb-2">
                  Sales Escalation Contact
                </label>
                <div className="relative">
                  <Mail className="w-4 h-4 text-slate-400 absolute left-4 top-1/2 -translate-y-1/2" />
                  <input
                    type="email"
                    value={escalation.escalation_sales_contact}
                    onChange={(e) =>
                      setEscalation({ ...escalation, escalation_sales_contact: e.target.value })
                    }
                    placeholder="sales-lead@example.com"
                    className="w-full pl-11 pr-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                  />
                </div>
                <p className="text-xs text-slate-500 mt-1.5">
                  Notified when a sales conversation (pricing, negotiation,
                  payment disputes) is handed over to a human.
                </p>
              </div>

              <div className="flex justify-end pt-2">
                <button
                  onClick={handleSaveEscalation}
                  disabled={escalationSaving}
                  className="flex items-center px-6 py-3 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  <Save className="w-4 h-4 mr-2" />
                  {escalationSaving ? 'Saving...' : 'Save Escalation Contacts'}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Business Rules — free-form per-bot settings */}
      {activeTab === 'custom' && (
        <div className="bg-white rounded-2xl shadow-soft border border-slate-100 p-6">
          {escalationLoading ? (
            <div className="flex items-center justify-center h-32">
              <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary-600"></div>
            </div>
          ) : (
            <div className="space-y-5">
              <div>
                <h2 className="text-lg font-semibold text-slate-900">Business Rules</h2>
                <p className="text-sm text-slate-500 mt-1">
                  Settings specific to your business that aren't part of the standard
                  set above. Add whatever your bot needs — a refund threshold, a
                  plan limit, an integration toggle. Keys are used verbatim, so
                  keep them stable once something depends on one.
                </p>
              </div>

              {customRows.length === 0 && (
                <p className="text-sm text-slate-400 italic py-4">
                  No business rules configured for this bot yet.
                </p>
              )}

              {customRows.map((row, index) => (
                <div key={index} className="flex items-start gap-3">
                  <div className="flex-1">
                    <input
                      type="text"
                      value={row.key}
                      onChange={(e) => {
                        const next = [...customRows];
                        next[index] = { ...next[index], key: e.target.value };
                        setCustomRows(next);
                      }}
                      placeholder="key_name"
                      className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl font-mono text-sm focus:ring-2 focus:ring-primary-500 outline-none transition"
                    />
                  </div>
                  <div className="flex-1">
                    <input
                      type="text"
                      value={row.value}
                      onChange={(e) => {
                        const next = [...customRows];
                        next[index] = { ...next[index], value: e.target.value };
                        setCustomRows(next);
                      }}
                      placeholder="value"
                      className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:ring-2 focus:ring-primary-500 outline-none transition"
                    />
                  </div>
                  <button
                    onClick={() => setCustomRows(customRows.filter((_, i) => i !== index))}
                    className="p-2.5 text-slate-400 hover:text-red-600 transition-colors"
                    aria-label={`Remove ${row.key || 'setting'}`}
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              ))}

              <button
                onClick={() => setCustomRows([...customRows, { key: '', value: '' }])}
                className="flex items-center px-4 py-2 text-sm text-primary-600 hover:text-primary-700 transition-colors"
              >
                <Plus className="w-4 h-4 mr-1.5" />
                Add setting
              </button>

              <div className="flex justify-end pt-2">
                <button
                  onClick={handleSaveCustom}
                  disabled={customSaving}
                  className="flex items-center px-6 py-3 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  <Save className="w-4 h-4 mr-2" />
                  {customSaving ? 'Saving...' : 'Save Business Rules'}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Save Button */}
      {activeTab !== 'escalation' && activeTab !== 'custom' && (
        <div className="flex justify-end">
          <button
            onClick={handleSave}
            disabled={isSaving}
            className="flex items-center px-6 py-3 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <Save className="w-4 h-4 mr-2" />
            {isSaving ? 'Saving...' : 'Save Settings'}
          </button>
        </div>
      )}
    </div>
  );
};
