import React, { useState, useEffect } from 'react';
import { useParams, Link } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { QuestionBankScenario, QUESTION_BANK_ACTION_TYPES, EngineBot, Bot } from '@/types';
import { Plus, Pencil, Trash2, X, Loader2, RefreshCw, MessageSquareText, Cpu } from 'lucide-react';
import toast from 'react-hot-toast';

const emptyForm = {
  scenario_number: null as number | null,
  category: '',
  trigger_description: '',
  bot_response: '',
  action_type: 'response_only',
  order_id_required: true,
  confidence_threshold_override: null as number | null,
  sort_order: 0,
  active: true,
};

/** Question Bank scenarios live on the AI_module CustomerConfig
 * ("persona") linked to this native bot via `ai_customer_config_id` --
 * :botId in the route is the native bot id, so it's resolved to that
 * linked persona id before any AI_module call. */
export const QuestionBank: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [engineBot, setEngineBot] = useState<EngineBot | null>(null);
  const [bot, setBot] = useState<Bot | null>(null);
  const [scenarios, setScenarios] = useState<QuestionBankScenario[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState(emptyForm);
  const [isSaving, setIsSaving] = useState(false);
  const [isReseeding, setIsReseeding] = useState(false);

  const personaId = engineBot?.ai_customer_config_id || null;

  useEffect(() => {
    if (botId) fetchEngineBot();
  }, [botId]);

  useEffect(() => {
    if (personaId) {
      fetchBot();
      fetchScenarios();
    }
  }, [personaId]);

  const fetchEngineBot = async () => {
    try {
      const response = await axiosInstance.get(`/api/v1/engine-room/bots/${botId}`);
      setEngineBot(response.data);
    } catch (error) {
      console.error('Failed to fetch bot:', error);
    }
  };

  if (engineBot && !personaId) {
    return (
      <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-16 text-center">
        <div className="w-14 h-14 rounded-2xl bg-primary-50 mx-auto flex items-center justify-center mb-4">
          <Cpu className="w-7 h-7 text-primary-500" />
        </div>
        <h3 className="text-base font-semibold text-slate-900">Set up a persona first</h3>
        <p className="mt-1 text-sm text-slate-500">
          The question bank belongs to this bot's persona — set one up to start adding scenarios.
        </p>
        <Link
          to={`/bots/${botId}/persona`}
          className="mt-6 inline-flex items-center px-4 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all"
        >
          Go to Persona setup
        </Link>
      </div>
    );
  }

  const fetchBot = async () => {
    try {
      const response = await axiosInstance.get(`/api/v1/engine-room/ai-module/bots/${personaId}`);
      setBot(response.data);
    } catch (error) {
      console.error('Failed to fetch bot:', error);
    }
  };

  const fetchScenarios = async () => {
    setIsLoading(true);
    try {
      const response = await axiosInstance.get(`/api/v1/engine-room/ai-module/bots/${personaId}/question-bank`);
      setScenarios(
        (response.data || []).sort((a: QuestionBankScenario, b: QuestionBankScenario) => a.sort_order - b.sort_order)
      );
    } catch (error) {
      console.error('Failed to fetch scenarios:', error);
    } finally {
      setIsLoading(false);
    }
  };

  const openCreate = () => {
    setEditingId(null);
    setForm(emptyForm);
    setShowForm(true);
  };

  const openEdit = (scenario: QuestionBankScenario) => {
    setEditingId(scenario.id);
    setForm({
      scenario_number: scenario.scenario_number ?? null,
      category: scenario.category || '',
      trigger_description: scenario.trigger_description,
      bot_response: scenario.bot_response,
      action_type: scenario.action_type,
      order_id_required: scenario.order_id_required,
      confidence_threshold_override: scenario.confidence_threshold_override ?? null,
      sort_order: scenario.sort_order,
      active: scenario.active,
    });
    setShowForm(true);
  };

  const handleSave = async () => {
    if (!form.trigger_description.trim() || !form.bot_response.trim()) {
      toast.error('Trigger description and bot response are required');
      return;
    }
    setIsSaving(true);
    try {
      if (editingId) {
        await axiosInstance.patch(
          `/api/v1/engine-room/ai-module/bots/${personaId}/question-bank/${editingId}`,
          form
        );
        toast.success('Scenario updated');
      } else {
        await axiosInstance.post(`/api/v1/engine-room/ai-module/bots/${personaId}/question-bank`, form);
        toast.success('Scenario created');
      }
      setShowForm(false);
      fetchScenarios();
    } catch (error) {
      console.error('Failed to save scenario:', error);
    } finally {
      setIsSaving(false);
    }
  };

  const handleDelete = async (scenario: QuestionBankScenario) => {
    if (!confirm(`Delete scenario "${scenario.trigger_description.slice(0, 40)}…"?`)) return;
    try {
      await axiosInstance.delete(`/api/v1/engine-room/ai-module/bots/${personaId}/question-bank/${scenario.id}`);
      toast.success('Scenario deleted');
      fetchScenarios();
    } catch (error) {
      console.error('Failed to delete scenario:', error);
    }
  };

  const handleReseed = async () => {
    if (!confirm('Reseed the 40 default scenarios? This is a no-op if scenarios already exist.')) return;
    setIsReseeding(true);
    try {
      const response = await axiosInstance.post(
        `/api/v1/engine-room/ai-module/bots/${personaId}/question-bank/reseed-defaults`
      );
      toast.success(`${response.data?.scenario_count ?? 0} scenario(s) present`);
      fetchScenarios();
    } catch (error) {
      console.error('Failed to reseed:', error);
    } finally {
      setIsReseeding(false);
    }
  };

  const set = <K extends keyof typeof emptyForm>(key: K, value: (typeof emptyForm)[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  return (
    <div className="space-y-4">
      <div>
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-bold text-slate-900 tracking-tight">
              Question Bank {bot ? `— ${bot.name}` : ''}
            </h1>
            <p className="mt-1 text-sm text-slate-500">{scenarios.length} scenario(s)</p>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={handleReseed}
              disabled={isReseeding}
              className="flex items-center px-4 py-2.5 rounded-xl border border-slate-200 text-slate-600 hover:bg-slate-50 text-sm disabled:opacity-50"
            >
              <RefreshCw className={`w-4 h-4 mr-2 ${isReseeding ? 'animate-spin' : ''}`} />
              Reseed Defaults
            </button>
            <button
              onClick={openCreate}
              className="flex items-center px-4 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all text-sm"
            >
              <Plus className="w-4 h-4 mr-2" />
              Add Scenario
            </button>
          </div>
        </div>
      </div>

      <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 overflow-hidden">
        {isLoading ? (
          <div className="flex items-center justify-center h-32">
            <Loader2 className="w-8 h-8 text-primary-600 animate-spin" />
          </div>
        ) : scenarios.length === 0 ? (
          <div className="text-center py-12">
            <MessageSquareText className="w-12 h-12 text-slate-300 mx-auto mb-4" />
            <p className="text-sm text-slate-500">No scenarios yet — reseed defaults or add one</p>
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-slate-500 text-xs uppercase tracking-wider">
              <tr>
                <th className="text-left px-4 py-3 w-12">#</th>
                <th className="text-left px-4 py-3">Trigger</th>
                <th className="text-left px-4 py-3">Action Type</th>
                <th className="text-left px-4 py-3">Category</th>
                <th className="text-left px-4 py-3">Active</th>
                <th className="text-right px-4 py-3">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {scenarios.map((s) => (
                <tr key={s.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3 text-slate-400">{s.scenario_number ?? '—'}</td>
                  <td className="px-4 py-3 text-slate-900 max-w-xs truncate">{s.trigger_description}</td>
                  <td className="px-4 py-3 text-slate-600 text-xs font-mono">{s.action_type}</td>
                  <td className="px-4 py-3 text-slate-600">{s.category || '—'}</td>
                  <td className="px-4 py-3">
                    <span
                      className={`px-2 py-0.5 text-xs font-semibold rounded-full ${
                        s.active ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600'
                      }`}
                    >
                      {s.active ? 'active' : 'inactive'}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex items-center justify-end gap-2">
                      <button onClick={() => openEdit(s)} className="p-2 rounded-lg border border-slate-200 hover:bg-slate-50 text-slate-500">
                        <Pencil className="w-4 h-4" />
                      </button>
                      <button onClick={() => handleDelete(s)} className="p-2 rounded-lg border border-slate-200 hover:bg-red-50 text-red-500">
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {showForm && (
        <div className="fixed inset-0 bg-slate-900/60 backdrop-blur-sm z-40 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl shadow-elevated max-w-lg w-full max-h-[90vh] overflow-y-auto">
            <div className="px-6 py-4 border-b border-slate-100 flex items-center justify-between">
              <h2 className="text-lg font-semibold text-slate-900">
                {editingId ? 'Edit Scenario' : 'Add Scenario'}
              </h2>
              <button onClick={() => setShowForm(false)} className="text-slate-400 hover:text-slate-600">
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-6 space-y-4">
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Scenario Number</label>
                  <input
                    type="number"
                    className="input"
                    value={form.scenario_number ?? ''}
                    onChange={(e) => set('scenario_number', e.target.value ? Number(e.target.value) : null)}
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Category</label>
                  <input className="input" value={form.category || ''} onChange={(e) => set('category', e.target.value)} />
                </div>
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Trigger Description</label>
                <textarea className="input" rows={2} value={form.trigger_description} onChange={(e) => set('trigger_description', e.target.value)} />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Bot Response</label>
                <textarea className="input" rows={3} value={form.bot_response} onChange={(e) => set('bot_response', e.target.value)} />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Action Type</label>
                <select className="input" value={form.action_type} onChange={(e) => set('action_type', e.target.value)}>
                  {QUESTION_BANK_ACTION_TYPES.map((t) => (
                    <option key={t} value={t}>{t}</option>
                  ))}
                </select>
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Confidence Override</label>
                  <input
                    type="number" step="0.05" min="0" max="1"
                    className="input"
                    value={form.confidence_threshold_override ?? ''}
                    onChange={(e) => set('confidence_threshold_override', e.target.value ? Number(e.target.value) : null)}
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Sort Order</label>
                  <input
                    type="number"
                    className="input"
                    value={form.sort_order}
                    onChange={(e) => set('sort_order', Number(e.target.value))}
                  />
                </div>
              </div>
              <div className="flex items-center gap-6">
                <label className="flex items-center gap-2 text-sm text-slate-700">
                  <input type="checkbox" checked={form.order_id_required} onChange={(e) => set('order_id_required', e.target.checked)} />
                  Order ID Required
                </label>
                <label className="flex items-center gap-2 text-sm text-slate-700">
                  <input type="checkbox" checked={form.active} onChange={(e) => set('active', e.target.checked)} />
                  Active
                </label>
              </div>
            </div>

            <div className="px-6 py-4 border-t border-slate-100 flex justify-end gap-3">
              <button
                onClick={() => setShowForm(false)}
                className="px-4 py-2.5 rounded-xl border border-slate-200 text-slate-600 hover:bg-slate-50 text-sm"
              >
                Cancel
              </button>
              <button
                onClick={handleSave}
                disabled={isSaving}
                className="px-5 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 text-sm disabled:opacity-50"
              >
                {isSaving ? 'Saving…' : editingId ? 'Save Changes' : 'Add Scenario'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
