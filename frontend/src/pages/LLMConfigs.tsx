import React, { useState, useEffect } from 'react';
import axiosInstance from '@/lib/axios';
import { AiConfig, AiConfigInput } from '@/types';
import { Cpu, Plus, Pencil, Trash2, X, Loader2, CheckCircle2, XCircle } from 'lucide-react';
import toast from 'react-hot-toast';

const PROVIDERS = ['openai', 'anthropic', 'google', 'litellm', 'groq', 'ollama', 'deepseek', 'openai-compatible'];

const emptyForm: AiConfigInput = {
  name: '',
  provider: 'openai',
  model: '',
  api_key: '',
  api_base: '',
  system_prompt: '',
  temperature: 0.7,
  max_tokens: 2048,
  is_default: false,
};

export const LLMConfigs: React.FC = () => {
  const [configs, setConfigs] = useState<AiConfig[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<AiConfigInput>(emptyForm);
  const [isSaving, setIsSaving] = useState(false);
  const [isTesting, setIsTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [isFetchingModels, setIsFetchingModels] = useState(false);

  useEffect(() => {
    fetchConfigs();
  }, []);

  const fetchConfigs = async () => {
    setIsLoading(true);
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/ai-module/llm-configs');
      setConfigs(response.data || []);
    } catch (error) {
      console.error('Failed to fetch LLM configs:', error);
    } finally {
      setIsLoading(false);
    }
  };

  const openCreate = () => {
    setEditingId(null);
    setForm(emptyForm);
    setTestResult(null);
    setModels([]);
    setShowForm(true);
  };

  const openEdit = (config: AiConfig) => {
    setEditingId(config.id);
    setForm({ ...config });
    setTestResult(null);
    setModels([]);
    setShowForm(true);
  };

  const set = <K extends keyof AiConfigInput>(key: K, value: AiConfigInput[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const handleTestConnection = async () => {
    setIsTesting(true);
    setTestResult(null);
    try {
      const response = await axiosInstance.post('/api/v1/engine-room/ai-module/llm-configs/test', {
        provider: form.provider,
        api_key: form.api_key,
        api_base: form.api_base || null,
        model: form.model || null,
      });
      setTestResult(response.data);
    } catch (error) {
      console.error('Connection test failed:', error);
      setTestResult({ ok: false, message: 'Test request failed' });
    } finally {
      setIsTesting(false);
    }
  };

  const handleFetchModels = async () => {
    setIsFetchingModels(true);
    try {
      const response = await axiosInstance.post('/api/v1/engine-room/ai-module/llm-configs/models', {
        provider: form.provider,
        api_key: form.api_key,
        api_base: form.api_base || null,
      });
      setModels(response.data?.models || []);
    } catch (error) {
      console.error('Failed to fetch models:', error);
    } finally {
      setIsFetchingModels(false);
    }
  };

  const handleSave = async () => {
    if (!form.name.trim() || !form.model.trim()) {
      toast.error('Name and model are required');
      return;
    }
    setIsSaving(true);
    try {
      const payload = { ...form };
      if (editingId && !payload.api_key) delete (payload as any).api_key;
      if (editingId) {
        await axiosInstance.put(`/api/v1/engine-room/ai-module/llm-configs/${editingId}`, payload);
        toast.success('LLM config updated');
      } else {
        await axiosInstance.post('/api/v1/engine-room/ai-module/llm-configs', payload);
        toast.success('LLM config created');
      }
      setShowForm(false);
      fetchConfigs();
    } catch (error) {
      console.error('Failed to save LLM config:', error);
    } finally {
      setIsSaving(false);
    }
  };

  const handleDelete = async (config: AiConfig) => {
    if (!confirm(`Delete LLM config "${config.name}"?`)) return;
    try {
      await axiosInstance.delete(`/api/v1/engine-room/ai-module/llm-configs/${config.id}`);
      toast.success('LLM config deleted');
      fetchConfigs();
    } catch (error) {
      console.error('Failed to delete LLM config:', error);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 tracking-tight">LLM Configuration</h1>
          <p className="mt-1 text-sm text-slate-500">
            Manage the language-model providers/credentials bots pick from via their
            "LLM Config" field.
          </p>
        </div>
        <button
          onClick={openCreate}
          className="flex items-center px-4 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all text-sm"
        >
          <Plus className="w-4 h-4 mr-2" />
          New LLM Config
        </button>
      </div>

      <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 overflow-hidden">
        {isLoading ? (
          <div className="flex items-center justify-center h-32">
            <Loader2 className="w-8 h-8 text-primary-600 animate-spin" />
          </div>
        ) : configs.length === 0 ? (
          <div className="text-center py-12">
            <Cpu className="w-12 h-12 text-slate-300 mx-auto mb-4" />
            <p className="text-sm text-slate-500">No LLM configs yet</p>
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-slate-500 text-xs uppercase tracking-wider">
              <tr>
                <th className="text-left px-6 py-3">Name</th>
                <th className="text-left px-6 py-3">Provider</th>
                <th className="text-left px-6 py-3">Model</th>
                <th className="text-left px-6 py-3">Default</th>
                <th className="text-right px-6 py-3">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {configs.map((config) => (
                <tr key={config.id} className="hover:bg-slate-50">
                  <td className="px-6 py-4 font-medium text-slate-900">{config.name}</td>
                  <td className="px-6 py-4 text-slate-600 capitalize">{config.provider}</td>
                  <td className="px-6 py-4 text-slate-600 font-mono text-xs">{config.model}</td>
                  <td className="px-6 py-4">
                    {config.is_default && (
                      <span className="px-2 py-0.5 text-xs font-semibold rounded-full bg-primary-50 text-primary-700">
                        default
                      </span>
                    )}
                  </td>
                  <td className="px-6 py-4">
                    <div className="flex items-center justify-end gap-2">
                      <button
                        onClick={() => openEdit(config)}
                        className="p-2 rounded-lg border border-slate-200 hover:bg-slate-50 text-slate-500"
                      >
                        <Pencil className="w-4 h-4" />
                      </button>
                      <button
                        onClick={() => handleDelete(config)}
                        className="p-2 rounded-lg border border-slate-200 hover:bg-red-50 text-red-500"
                      >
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
                {editingId ? 'Edit LLM Config' : 'New LLM Config'}
              </h2>
              <button onClick={() => setShowForm(false)} className="text-slate-400 hover:text-slate-600">
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-6 space-y-4">
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Name</label>
                <input className="input" value={form.name} onChange={(e) => set('name', e.target.value)} />
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Provider</label>
                  <select className="input" value={form.provider} onChange={(e) => set('provider', e.target.value)}>
                    {PROVIDERS.map((p) => (
                      <option key={p} value={p}>{p}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Model</label>
                  <input className="input" value={form.model} onChange={(e) => set('model', e.target.value)} placeholder="gpt-4o-mini" />
                </div>
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">
                  API Key {editingId && '(leave blank to keep existing)'}
                </label>
                <input
                  type="password"
                  className="input"
                  value={form.api_key}
                  onChange={(e) => set('api_key', e.target.value)}
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">API Base (optional)</label>
                <input className="input" value={form.api_base || ''} onChange={(e) => set('api_base', e.target.value)} />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">System Prompt</label>
                <textarea className="input" rows={2} value={form.system_prompt || ''} onChange={(e) => set('system_prompt', e.target.value)} />
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Temperature</label>
                  <input
                    type="number" step="0.1" min="0" max="1"
                    className="input"
                    value={form.temperature}
                    onChange={(e) => set('temperature', Number(e.target.value))}
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Max Tokens</label>
                  <input
                    type="number"
                    className="input"
                    value={form.max_tokens}
                    onChange={(e) => set('max_tokens', Number(e.target.value))}
                  />
                </div>
              </div>
              <label className="flex items-center gap-2 text-sm text-slate-700">
                <input type="checkbox" checked={form.is_default} onChange={(e) => set('is_default', e.target.checked)} />
                Set as default
              </label>

              <div className="flex items-center gap-3 pt-2 border-t border-slate-100">
                <button
                  onClick={handleTestConnection}
                  disabled={isTesting || !form.api_key}
                  className="px-3 py-2 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50 text-xs disabled:opacity-50"
                >
                  {isTesting ? 'Testing…' : 'Test Connection'}
                </button>
                <button
                  onClick={handleFetchModels}
                  disabled={isFetchingModels || !form.api_key}
                  className="px-3 py-2 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50 text-xs disabled:opacity-50"
                >
                  {isFetchingModels ? 'Fetching…' : 'Fetch Models'}
                </button>
                {testResult && (
                  <span className={`flex items-center gap-1 text-xs ${testResult.ok ? 'text-emerald-600' : 'text-rose-600'}`}>
                    {testResult.ok ? <CheckCircle2 className="w-4 h-4" /> : <XCircle className="w-4 h-4" />}
                    {testResult.message}
                  </span>
                )}
              </div>
              {models.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {models.map((m) => (
                    <button
                      key={m}
                      onClick={() => set('model', m)}
                      className="px-2 py-1 text-xs rounded-lg bg-slate-100 hover:bg-primary-50 hover:text-primary-700 text-slate-600"
                    >
                      {m}
                    </button>
                  ))}
                </div>
              )}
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
                {isSaving ? 'Saving…' : editingId ? 'Save Changes' : 'Create'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
