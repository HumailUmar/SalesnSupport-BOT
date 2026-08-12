import React, { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { EngineBot, BotCreateInput, AiConfig } from '@/types';
import { Cpu, Loader2 } from 'lucide-react';
import toast from 'react-hot-toast';

const emptyForm: BotCreateInput = {
  name: '',
  agent_name: '',
  role: '',
  business_name: '',
  tone: '',
  response_style: '',
  ai_identity_script: '',
  out_of_context_message: '',
  emoji_enabled: true,
  language_default: 'en',
  language_auto_detect: true,
  memory_window_n: 20,
  session_timeout_hours: 24,
  price_validity_hours: 24,
  debounce_window_seconds: 2,
  support_keywords: [],
  question_bank_confidence_threshold: 0.5,
  escalation_keywords: [],
  escalation_handover_message: '',
  escalate_on_unpriceable_quote: true,
  feature_voice_enabled: false,
  feature_file_reading_enabled: false,
  chunk_size: 1000,
  welcome_message: '',
  offline_message: '',
  enabled: true,
};

/** This bot's persona/LLM config, LLM/question-bank/conversation history --
 * all of which live in the external AI_module service as one CustomerConfig
 * ("AI_module bot"), linked to our native Bot via `ai_customer_config_id`.
 * A bot with no persona set up yet gets the create form; once linked, this
 * edits that same CustomerConfig in place. */
export const Persona: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [bot, setBot] = useState<EngineBot | null>(null);
  const [llmConfigs, setLlmConfigs] = useState<AiConfig[]>([]);
  const [form, setForm] = useState<BotCreateInput>(emptyForm);
  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    if (botId) load();
    fetchLlmConfigs();
  }, [botId]);

  const load = async () => {
    setIsLoading(true);
    try {
      const botRes = await axiosInstance.get(`/api/v1/engine-room/bots/${botId}`);
      setBot(botRes.data);
      if (botRes.data.ai_customer_config_id) {
        const personaRes = await axiosInstance.get(
          `/api/v1/engine-room/ai-module/bots/${botRes.data.ai_customer_config_id}`
        );
        setForm({ ...emptyForm, ...personaRes.data });
      } else {
        setForm({ ...emptyForm, name: botRes.data.name });
      }
    } catch (error) {
      console.error('Failed to load persona:', error);
    } finally {
      setIsLoading(false);
    }
  };

  const fetchLlmConfigs = async () => {
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/ai-module/llm-configs');
      setLlmConfigs(response.data || []);
    } catch (error) {
      console.error('Failed to fetch LLM configs:', error);
    }
  };

  const handleSave = async () => {
    if (!form.name?.trim()) {
      toast.error('Persona name is required');
      return;
    }
    setIsSaving(true);
    try {
      // engine_room_bot_id round-trips this native bot's id onto the AI_module
      // CustomerConfig -- AI_module stores it and echoes it back as `bot_id` on
      // every call it makes into Engine Room for conversations driven by this
      // persona, which is what actually scopes pricing/negotiation/instalment/
      // payment/CRM records to this bot instead of landing untagged.
      const payload = { ...form, engine_room_bot_id: botId };
      if (bot?.ai_customer_config_id) {
        await axiosInstance.put(`/api/v1/engine-room/ai-module/bots/${bot.ai_customer_config_id}`, payload);
        toast.success('Persona updated');
      } else {
        const created = await axiosInstance.post('/api/v1/engine-room/ai-module/bots', payload);
        // Link this bot to the persona we just created, and mark it active
        // -- a bot with a persona set up is no longer just a draft.
        await axiosInstance.patch(`/api/v1/engine-room/bots/${botId}`, {
          ai_customer_config_id: created.data.id,
          status: 'active',
        });
        toast.success('Persona created and linked to this bot');
      }
      load();
    } catch (error) {
      console.error('Failed to save persona:', error);
      toast.error('Failed to save persona');
    } finally {
      setIsSaving(false);
    }
  };

  const keywordsToText = (arr?: string[] | null) => (arr || []).join(', ');
  const textToKeywords = (text: string) => text.split(',').map((s) => s.trim()).filter(Boolean);

  const set = <K extends keyof BotCreateInput>(key: K, value: BotCreateInput[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <Loader2 className="w-8 h-8 text-primary-600 animate-spin" />
      </div>
    );
  }

  return (
    <div className="space-y-6 max-w-4xl">
      <div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Persona</h1>
        <p className="mt-1 text-sm text-slate-500">
          {bot?.ai_customer_config_id
            ? "This bot's persona, language, memory, mode-switching, and escalation behavior."
            : 'No persona set up yet — fill this in to activate the bot and enable test chat.'}
        </p>
      </div>

      <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6 space-y-6">
        <Section title="Identity / Persona">
          <Field label="Persona Name *">
            <input className="input" value={form.name} onChange={(e) => set('name', e.target.value)} />
          </Field>
          <Field label="Agent Name">
            <input className="input" value={form.agent_name || ''} onChange={(e) => set('agent_name', e.target.value)} />
          </Field>
          <Field label="Role">
            <input className="input" value={form.role || ''} onChange={(e) => set('role', e.target.value)} />
          </Field>
          <Field label="Business Name">
            <input className="input" value={form.business_name || ''} onChange={(e) => set('business_name', e.target.value)} />
          </Field>
          <Field label="Tone">
            <input className="input" value={form.tone || ''} onChange={(e) => set('tone', e.target.value)} />
          </Field>
          <Field label="Response Style">
            <input className="input" value={form.response_style || ''} onChange={(e) => set('response_style', e.target.value)} />
          </Field>
          <Field label="Identity Script" full>
            <textarea className="input" rows={2} value={form.ai_identity_script || ''} onChange={(e) => set('ai_identity_script', e.target.value)} />
          </Field>
          <Field label="Out-of-Context Message" full>
            <textarea className="input" rows={2} value={form.out_of_context_message || ''} onChange={(e) => set('out_of_context_message', e.target.value)} />
          </Field>
          <Checkbox label="Emoji Enabled" checked={!!form.emoji_enabled} onChange={(v) => set('emoji_enabled', v)} />
        </Section>

        <Section title="Language">
          <Field label="Default Language">
            <input className="input" value={form.language_default} onChange={(e) => set('language_default', e.target.value)} />
          </Field>
          <Checkbox label="Auto-detect Language" checked={!!form.language_auto_detect} onChange={(v) => set('language_auto_detect', v)} />
        </Section>

        <Section title="Memory / Session / Mimicry">
          <Field label="Memory Window (messages)">
            <input type="number" className="input" value={form.memory_window_n} onChange={(e) => set('memory_window_n', Number(e.target.value))} />
          </Field>
          <Field label="Session Timeout (hours)">
            <input type="number" className="input" value={form.session_timeout_hours} onChange={(e) => set('session_timeout_hours', Number(e.target.value))} />
          </Field>
          <Field label="Price Validity (hours)">
            <input type="number" className="input" value={form.price_validity_hours} onChange={(e) => set('price_validity_hours', Number(e.target.value))} />
          </Field>
          <Field label="Debounce Window (seconds)">
            <input type="number" className="input" value={form.debounce_window_seconds} onChange={(e) => set('debounce_window_seconds', Number(e.target.value))} />
          </Field>
          <Field label="Chunk Size">
            <input type="number" className="input" value={form.chunk_size} onChange={(e) => set('chunk_size', Number(e.target.value))} />
          </Field>
        </Section>

        <Section title="Mode Switching / Question Bank">
          <Field label="Support Keywords (comma-separated)" full>
            <input
              className="input"
              value={keywordsToText(form.support_keywords)}
              onChange={(e) => set('support_keywords', textToKeywords(e.target.value))}
            />
          </Field>
          <Field label="Question Bank Confidence Threshold">
            <input
              type="number" step="0.05" min="0" max="1"
              className="input"
              value={form.question_bank_confidence_threshold}
              onChange={(e) => set('question_bank_confidence_threshold', Number(e.target.value))}
            />
          </Field>
        </Section>

        <Section title="Escalation">
          <Field label="Escalation Keywords (comma-separated, additive)" full>
            <input
              className="input"
              value={keywordsToText(form.escalation_keywords)}
              onChange={(e) => set('escalation_keywords', textToKeywords(e.target.value))}
            />
          </Field>
          <Field label="Escalation Handover Message" full>
            <textarea className="input" rows={2} value={form.escalation_handover_message || ''} onChange={(e) => set('escalation_handover_message', e.target.value)} />
          </Field>
          <Checkbox label="Escalate on Unpriceable Quote" checked={!!form.escalate_on_unpriceable_quote} onChange={(v) => set('escalate_on_unpriceable_quote', v)} />
        </Section>

        <Section title="Voice / File Reading">
          <Checkbox label="Voice Enabled" checked={!!form.feature_voice_enabled} onChange={(v) => set('feature_voice_enabled', v)} />
          <Checkbox label="File Reading Enabled" checked={!!form.feature_file_reading_enabled} onChange={(v) => set('feature_file_reading_enabled', v)} />
        </Section>

        <Section title="LLM">
          <Field label="LLM Config">
            <select
              className="input"
              value={form.ai_config_id || ''}
              onChange={(e) => set('ai_config_id', e.target.value || null)}
            >
              <option value="">— none —</option>
              {llmConfigs.map((c) => (
                <option key={c.id} value={c.id}>{c.name} ({c.provider}/{c.model})</option>
              ))}
            </select>
          </Field>
        </Section>

        <Section title="Widget Basics">
          <Field label="Welcome Message" full>
            <input className="input" value={form.welcome_message || ''} onChange={(e) => set('welcome_message', e.target.value)} />
          </Field>
          <Field label="Offline Message" full>
            <input className="input" value={form.offline_message || ''} onChange={(e) => set('offline_message', e.target.value)} />
          </Field>
          <Checkbox label="Enabled" checked={!!form.enabled} onChange={(v) => set('enabled', v)} />
        </Section>

        <div className="flex justify-end pt-2 border-t border-slate-100">
          <button
            onClick={handleSave}
            disabled={isSaving}
            className="px-5 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 text-sm disabled:opacity-50 flex items-center"
          >
            {isSaving && <Loader2 className="w-4 h-4 mr-2 animate-spin" />}
            {bot?.ai_customer_config_id ? 'Save Changes' : 'Create Persona'}
          </button>
        </div>
      </div>
    </div>
  );
};

const Section: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div>
    <div className="flex items-center gap-2 mb-3">
      <Cpu className="w-3.5 h-3.5 text-slate-400" />
      <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wider">{title}</h3>
    </div>
    <div className="grid grid-cols-2 gap-4">{children}</div>
  </div>
);

const Field: React.FC<{ label: string; full?: boolean; children: React.ReactNode }> = ({
  label,
  full,
  children,
}) => (
  <div className={full ? 'col-span-2' : ''}>
    <label className="block text-xs font-medium text-slate-600 mb-1">{label}</label>
    {children}
  </div>
);

const Checkbox: React.FC<{ label: string; checked: boolean; onChange: (v: boolean) => void }> = ({
  label,
  checked,
  onChange,
}) => (
  <label className="flex items-center gap-2 text-sm text-slate-700">
    <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
    {label}
  </label>
);
