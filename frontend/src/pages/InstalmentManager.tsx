import React, { useState, useEffect, useMemo } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { Calendar, Plus, Trash2, Pencil, X, Link2, Copy, Eye } from 'lucide-react';
import toast from 'react-hot-toast';

/**
 * Instalment Manager — the admin's control over payment plans.
 *
 * Two halves:
 *  1. Plan rules — how many instalments a task may be paid in and how the
 *     amounts divide. A rule applies to every task, or to one specific task
 *     from the pricing table. Editable, deletable. What is saved here flows
 *     into the compiled Full Script, same as every other config page.
 *  2. Link generation — pick a rule, an amount and a deadline, preview the
 *     exact schedule, and generate a real payment link for each instalment.
 */

interface PlanTemplate {
  code: string;
  name: string;
  description: string | null;
  task_name: string | null;
  split_rule: 'equal' | 'percentages';
  cadence: 'monthly' | 'weekly' | 'spread_to_deadline' | 'on_supplied_dates';
  instalment_count: number | null;
  max_instalments: number | null;
  percentages: number[] | null;
  first_due_on_sale: boolean;
  due_buffer_days: number;
  max_months_span: number | null;
  milestone_labels: string[] | null;
}

interface ScheduleRow {
  instalment_number: number;
  amount: number;
  due_date: string;
  milestone_label?: string;
}

interface PlanDraft {
  name: string;
  task_name: string; // '' = all tasks
  split_rule: 'equal' | 'percentages';
  percentagesText: string;
  instalment_count: string;
  cadence: PlanTemplate['cadence'];
  first_due_on_sale: boolean;
  due_buffer_days: string;
  max_months_span: string;
  milestone_labels: string;
  description: string;
}

const EMPTY_DRAFT: PlanDraft = {
  name: '',
  task_name: '',
  split_rule: 'equal',
  percentagesText: '',
  instalment_count: '2',
  cadence: 'monthly',
  first_due_on_sale: true,
  due_buffer_days: '3',
  max_months_span: '12',
  milestone_labels: '',
  description: '',
};

const CADENCE_LABELS: Record<PlanTemplate['cadence'], string> = {
  monthly: 'Monthly',
  weekly: 'Weekly',
  spread_to_deadline: 'Spread to deadline',
  on_supplied_dates: 'On milestone dates',
};

const slugify = (v: string) =>
  v.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');

const describeSplit = (p: PlanTemplate) => {
  if (p.split_rule === 'percentages' && p.percentages?.length)
    return p.percentages.map((x) => `${x}%`).join(' / ');
  if (p.instalment_count) return `${p.instalment_count} equal payments`;
  if (p.max_instalments) return `equal, up to ${p.max_instalments}`;
  return 'equal, per milestone';
};

export const InstalmentManager: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [plans, setPlans] = useState<PlanTemplate[]>([]);
  const [tasks, setTasks] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);

  const [showForm, setShowForm] = useState(false);
  const [editingCode, setEditingCode] = useState<string | null>(null);
  const [draft, setDraft] = useState<PlanDraft>(EMPTY_DRAFT);
  const [saving, setSaving] = useState(false);
  const [deletingCode, setDeletingCode] = useState<string | null>(null);

  // Link generator state
  const [genPlan, setGenPlan] = useState('');
  const [genAmount, setGenAmount] = useState('');
  const [genDeadline, setGenDeadline] = useState('');
  const [genDescription, setGenDescription] = useState('');
  const [schedule, setSchedule] = useState<ScheduleRow[]>([]);
  const [previewing, setPreviewing] = useState(false);
  const [links, setLinks] = useState<Record<number, string>>({});
  const [generatingRow, setGeneratingRow] = useState<number | null>(null);

  useEffect(() => {
    fetchAll();
  }, [botId]);

  const fetchAll = async () => {
    setLoading(true);
    try {
      const [plansRes, rulesRes, itemsRes] = await Promise.all([
        axiosInstance.get('/api/v1/engine-room/instalment-plans', { params: { bot_id: botId } }),
        // Task names come from BOTH pricing systems, so this bot's real table
        // is covered whichever one it uses.
        axiosInstance
          .get('/api/v1/engine-room/pricing/rules', { params: { bot_id: botId } })
          .catch(() => ({ data: [] })),
        axiosInstance
          .get('/api/v1/engine-room/pricing-items', { params: { bot_id: botId } })
          .catch(() => ({ data: [] })),
      ]);
      setPlans(plansRes.data);
      const names = new Set<string>();
      for (const r of rulesRes.data || []) if (r.task_name) names.add(r.task_name);
      for (const i of itemsRes.data || []) if (i.name) names.add(i.name);
      setTasks([...names].sort());
    } catch (error) {
      console.error('Failed to load instalment manager data:', error);
      toast.error('Failed to load instalment plans');
    } finally {
      setLoading(false);
    }
  };

  const openCreate = () => {
    setEditingCode(null);
    setDraft(EMPTY_DRAFT);
    setShowForm(true);
  };

  const openEdit = (p: PlanTemplate) => {
    setEditingCode(p.code);
    setDraft({
      name: p.name,
      task_name: p.task_name || '',
      split_rule: p.split_rule,
      percentagesText: (p.percentages || []).join(', '),
      instalment_count: p.instalment_count ? String(p.instalment_count) : '',
      cadence: p.cadence,
      first_due_on_sale: p.first_due_on_sale,
      due_buffer_days: String(p.due_buffer_days),
      max_months_span: p.max_months_span ? String(p.max_months_span) : '',
      milestone_labels: (p.milestone_labels || []).join(', '),
      description: p.description || '',
    });
    setShowForm(true);
  };

  const buildPayload = () => {
    const percentages =
      draft.split_rule === 'percentages'
        ? draft.percentagesText
            .split(',')
            .map((s) => Number(s.trim()))
            .filter((n) => !Number.isNaN(n) && n > 0)
        : null;

    if (draft.split_rule === 'percentages') {
      const total = (percentages || []).reduce((a, b) => a + b, 0);
      if (Math.abs(total - 100) > 0.01) {
        toast.error(`Percentages must add up to 100 (currently ${total})`);
        return null;
      }
    }

    return {
      name: draft.name.trim(),
      description: draft.description.trim() || null,
      // '*' is the API's explicit "all tasks" on update; null means it on create.
      task_name: draft.task_name || (editingCode ? '*' : null),
      split_rule: draft.split_rule,
      percentages,
      cadence: draft.cadence,
      instalment_count:
        draft.split_rule === 'equal' && draft.instalment_count
          ? parseInt(draft.instalment_count, 10)
          : null,
      first_due_on_sale: draft.first_due_on_sale,
      due_buffer_days: parseInt(draft.due_buffer_days, 10) || 3,
      max_months_span: draft.max_months_span ? parseInt(draft.max_months_span, 10) : null,
      milestone_labels: draft.milestone_labels
        ? draft.milestone_labels.split(',').map((s) => s.trim()).filter(Boolean)
        : null,
    };
  };

  const handleSave = async () => {
    if (!draft.name.trim()) {
      toast.error('Plan name is required');
      return;
    }
    const payload = buildPayload();
    if (!payload) return;

    setSaving(true);
    try {
      if (editingCode) {
        await axiosInstance.put(
          `/api/v1/engine-room/instalment-plans/${editingCode}`,
          payload,
          { params: { bot_id: botId } }
        );
        toast.success('Plan updated');
      } else {
        await axiosInstance.post(
          '/api/v1/engine-room/instalment-plans',
          { ...payload, code: slugify(draft.name) || `plan_${Date.now()}` },
          { params: { bot_id: botId } }
        );
        toast.success('Plan created');
      }
      setShowForm(false);
      await fetchAll();
    } catch (error: any) {
      console.error('Failed to save plan:', error);
      toast.error(error?.response?.data?.detail || 'Failed to save plan');
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (code: string) => {
    if (!window.confirm('Delete this instalment plan?')) return;
    setDeletingCode(code);
    try {
      await axiosInstance.delete(`/api/v1/engine-room/instalment-plans/${code}`, {
        params: { bot_id: botId },
      });
      toast.success('Plan deleted');
      if (genPlan === code) {
        setGenPlan('');
        setSchedule([]);
        setLinks({});
      }
      await fetchAll();
    } catch (error) {
      console.error('Failed to delete plan:', error);
      toast.error('Failed to delete plan');
    } finally {
      setDeletingCode(null);
    }
  };

  const handlePreview = async () => {
    if (!genPlan || !genAmount || !genDeadline) {
      toast.error('Pick a plan, an amount and a deadline first');
      return;
    }
    setPreviewing(true);
    setLinks({});
    try {
      const response = await axiosInstance.post(
        `/api/v1/engine-room/instalment-plans/${genPlan}/preview`,
        { total_amount: Number(genAmount), order_deadline: genDeadline },
        { params: { bot_id: botId } }
      );
      setSchedule(response.data.schedule);
    } catch (error: any) {
      console.error('Failed to preview schedule:', error);
      toast.error(error?.response?.data?.detail || 'Could not build the schedule');
      setSchedule([]);
    } finally {
      setPreviewing(false);
    }
  };

  const handleGenerateLink = async (row: ScheduleRow) => {
    setGeneratingRow(row.instalment_number);
    try {
      const plan = plans.find((p) => p.code === genPlan);
      const response = await axiosInstance.post(
        '/api/v1/engine-room/payments/create-link',
        {
          amount: row.amount,
          currency: 'AED',
          is_instalment: true,
          instalment_number: row.instalment_number,
          description:
            genDescription.trim() ||
            `${plan?.name || genPlan} — instalment ${row.instalment_number} of ${schedule.length}` +
              (row.milestone_label ? ` (${row.milestone_label})` : ''),
        },
        { params: { bot_id: botId } }
      );
      setLinks((prev) => ({ ...prev, [row.instalment_number]: response.data.payment_link }));
      toast.success(`Link ready for instalment ${row.instalment_number}`);
    } catch (error: any) {
      console.error('Failed to create payment link:', error);
      toast.error(error?.response?.data?.detail || 'Failed to create the payment link');
    } finally {
      setGeneratingRow(null);
    }
  };

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      toast.success('Copied');
    } catch {
      toast.error('Could not copy');
    }
  };

  const scheduleTotal = useMemo(
    () => schedule.reduce((a, r) => a + r.amount, 0),
    [schedule]
  );

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary-600"></div>
      </div>
    );
  }

  return (
    <div className="space-y-8">
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Instalment Manager</h1>
          <p className="mt-1 text-sm text-slate-500 max-w-2xl">
            Define how tasks may be paid in instalments — for every task or a specific one —
            and generate a payment link for each instalment. Plans defined here are written
            into the bot's Full Script.
          </p>
        </div>
        <button
          onClick={openCreate}
          className="flex items-center px-4 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all"
        >
          <Plus className="w-4 h-4 mr-2" />
          New plan
        </button>
      </div>

      {/* ── Plan rules ─────────────────────────────────────────────── */}
      <div className="bg-white rounded-2xl shadow-soft border border-slate-100 overflow-hidden">
        {plans.length === 0 ? (
          <div className="py-14 text-center">
            <Calendar className="w-10 h-10 text-slate-300 mx-auto mb-3" />
            <p className="text-slate-500">No instalment plans yet — the bot offers full payment only.</p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200">
              <thead className="bg-slate-50">
                <tr>
                  {['Plan', 'Applies to', 'Split', 'Cadence', 'First on sale', ''].map((h) => (
                    <th key={h} className="px-6 py-3 text-left text-xs font-semibold text-slate-600 uppercase tracking-wider">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {plans.map((p) => (
                  <tr key={p.code} className="hover:bg-slate-50 transition-colors">
                    <td className="px-6 py-4">
                      <p className="text-sm font-medium text-slate-900">{p.name}</p>
                      {p.description && <p className="text-xs text-slate-400">{p.description}</p>}
                    </td>
                    <td className="px-6 py-4 text-sm text-slate-600">
                      {p.task_name || <span className="text-slate-400">All tasks</span>}
                    </td>
                    <td className="px-6 py-4 text-sm text-slate-600">{describeSplit(p)}</td>
                    <td className="px-6 py-4 text-sm text-slate-600">{CADENCE_LABELS[p.cadence]}</td>
                    <td className="px-6 py-4 text-sm text-slate-600">{p.first_due_on_sale ? 'Yes' : 'No'}</td>
                    <td className="px-6 py-4 text-right whitespace-nowrap">
                      <button
                        onClick={() => openEdit(p)}
                        className="p-2 text-slate-400 hover:text-primary-600 transition-colors"
                        aria-label={`Edit ${p.name}`}
                      >
                        <Pencil className="w-4 h-4" />
                      </button>
                      <button
                        onClick={() => handleDelete(p.code)}
                        disabled={deletingCode === p.code}
                        className="p-2 text-slate-400 hover:text-red-600 transition-colors disabled:opacity-40"
                        aria-label={`Delete ${p.name}`}
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* ── Create / edit form ─────────────────────────────────────── */}
      {showForm && (
        <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center p-4 z-50">
          <div className="bg-white rounded-2xl shadow-xl w-full max-w-2xl max-h-[85vh] overflow-y-auto">
            <div className="flex items-center justify-between p-6 border-b border-slate-100">
              <h2 className="text-lg font-semibold text-slate-900">
                {editingCode ? 'Edit plan' : 'New instalment plan'}
              </h2>
              <button onClick={() => setShowForm(false)} className="text-slate-400 hover:text-slate-600">
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-6 space-y-5">
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-2">Plan name</label>
                  <input
                    type="text"
                    value={draft.name}
                    onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                    placeholder="e.g. 3 monthly payments"
                    className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-2">Applies to</label>
                  <select
                    value={draft.task_name}
                    onChange={(e) => setDraft({ ...draft, task_name: e.target.value })}
                    className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                  >
                    <option value="">All tasks</option>
                    {tasks.map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-2">How payments divide</label>
                  <select
                    value={draft.split_rule}
                    onChange={(e) =>
                      setDraft({ ...draft, split_rule: e.target.value as PlanDraft['split_rule'] })
                    }
                    className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                  >
                    <option value="equal">Equal amounts</option>
                    <option value="percentages">Custom percentages</option>
                  </select>
                </div>
                {draft.split_rule === 'equal' ? (
                  <div>
                    <label className="block text-sm font-medium text-slate-700 mb-2">
                      Number of instalments
                    </label>
                    <input
                      type="number"
                      min={1}
                      value={draft.instalment_count}
                      onChange={(e) => setDraft({ ...draft, instalment_count: e.target.value })}
                      className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                    />
                  </div>
                ) : (
                  <div>
                    <label className="block text-sm font-medium text-slate-700 mb-2">
                      Percentages <span className="text-slate-400 font-normal">(must total 100)</span>
                    </label>
                    <input
                      type="text"
                      value={draft.percentagesText}
                      onChange={(e) => setDraft({ ...draft, percentagesText: e.target.value })}
                      placeholder="e.g. 50, 25, 25"
                      className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                    />
                  </div>
                )}
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-2">When payments fall due</label>
                  <select
                    value={draft.cadence}
                    onChange={(e) => setDraft({ ...draft, cadence: e.target.value as PlanTemplate['cadence'] })}
                    className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                  >
                    {Object.entries(CADENCE_LABELS).map(([v, l]) => (
                      <option key={v} value={v}>
                        {l}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-2">
                    Days before deadline/milestone
                  </label>
                  <input
                    type="number"
                    min={0}
                    value={draft.due_buffer_days}
                    onChange={(e) => setDraft({ ...draft, due_buffer_days: e.target.value })}
                    className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <label className="flex items-center gap-2.5 text-sm text-slate-700 pt-7">
                  <input
                    type="checkbox"
                    checked={draft.first_due_on_sale}
                    onChange={(e) => setDraft({ ...draft, first_due_on_sale: e.target.checked })}
                    className="rounded border-slate-300"
                  />
                  First payment on the day of sale
                </label>
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-2">
                    Max months to spread <span className="text-slate-400 font-normal">(optional)</span>
                  </label>
                  <input
                    type="number"
                    min={1}
                    value={draft.max_months_span}
                    onChange={(e) => setDraft({ ...draft, max_months_span: e.target.value })}
                    className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                  />
                </div>
              </div>

              <div>
                <label className="block text-sm font-medium text-slate-700 mb-2">
                  Instalment labels <span className="text-slate-400 font-normal">(optional, comma-separated)</span>
                </label>
                <input
                  type="text"
                  value={draft.milestone_labels}
                  onChange={(e) => setDraft({ ...draft, milestone_labels: e.target.value })}
                  placeholder="e.g. Deposit, Interim, Final"
                  className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                />
              </div>

              <div>
                <label className="block text-sm font-medium text-slate-700 mb-2">
                  Description <span className="text-slate-400 font-normal">(optional)</span>
                </label>
                <input
                  type="text"
                  value={draft.description}
                  onChange={(e) => setDraft({ ...draft, description: e.target.value })}
                  className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                />
              </div>
            </div>

            <div className="flex justify-end gap-3 p-6 border-t border-slate-100">
              <button onClick={() => setShowForm(false)} className="px-5 py-2.5 text-slate-600 hover:text-slate-800">
                Cancel
              </button>
              <button
                onClick={handleSave}
                disabled={saving}
                className="px-6 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all disabled:opacity-50"
              >
                {saving ? 'Saving…' : editingCode ? 'Save changes' : 'Create plan'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── Payment link generator ─────────────────────────────────── */}
      <div className="bg-white rounded-2xl shadow-soft border border-slate-100 p-6 space-y-5">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 flex items-center gap-2">
            <Link2 className="w-5 h-5 text-primary-600" />
            Generate instalment payment links
          </h2>
          <p className="text-sm text-slate-500 mt-1">
            Preview the exact schedule a plan produces for an amount, then create a real
            payment link for each instalment.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-2">Plan</label>
            <select
              value={genPlan}
              onChange={(e) => {
                setGenPlan(e.target.value);
                setSchedule([]);
                setLinks({});
              }}
              className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
            >
              <option value="">Select…</option>
              {plans.map((p) => (
                <option key={p.code} value={p.code}>
                  {p.name}
                  {p.task_name ? ` (${p.task_name})` : ''}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-2">Total amount (AED)</label>
            <input
              type="number"
              min={1}
              value={genAmount}
              onChange={(e) => setGenAmount(e.target.value)}
              className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
            />
          </div>
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-2">Order deadline</label>
            <input
              type="date"
              value={genDeadline}
              onChange={(e) => setGenDeadline(e.target.value)}
              className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
            />
          </div>
          <div className="flex items-end">
            <button
              onClick={handlePreview}
              disabled={previewing}
              className="w-full flex items-center justify-center px-4 py-2.5 bg-white border border-slate-200 text-slate-700 rounded-xl hover:bg-slate-50 transition-colors disabled:opacity-50"
            >
              <Eye className="w-4 h-4 mr-2" />
              {previewing ? 'Building…' : 'Preview schedule'}
            </button>
          </div>
        </div>

        <div>
          <label className="block text-sm font-medium text-slate-700 mb-2">
            Link description <span className="text-slate-400 font-normal">(optional — shown on the payment page)</span>
          </label>
          <input
            type="text"
            value={genDescription}
            onChange={(e) => setGenDescription(e.target.value)}
            placeholder="Defaults to plan name + instalment number"
            className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
          />
        </div>

        {schedule.length > 0 && (
          <div className="border border-slate-200 rounded-xl overflow-hidden">
            <table className="min-w-full divide-y divide-slate-200">
              <thead className="bg-slate-50">
                <tr>
                  {['#', 'Amount', 'Due date', 'Label', 'Payment link'].map((h) => (
                    <th key={h} className="px-4 py-3 text-left text-xs font-semibold text-slate-600 uppercase tracking-wider">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {schedule.map((row) => (
                  <tr key={row.instalment_number}>
                    <td className="px-4 py-3 text-sm text-slate-700">{row.instalment_number}</td>
                    <td className="px-4 py-3 text-sm font-medium text-slate-900 tabular-nums">
                      AED {row.amount.toLocaleString()}
                    </td>
                    <td className="px-4 py-3 text-sm text-slate-600">{row.due_date}</td>
                    <td className="px-4 py-3 text-sm text-slate-600">{row.milestone_label || '—'}</td>
                    <td className="px-4 py-3">
                      {links[row.instalment_number] ? (
                        <div className="flex items-center gap-2">
                          <a
                            href={links[row.instalment_number]}
                            target="_blank"
                            rel="noreferrer"
                            className="text-sm text-primary-600 hover:underline truncate max-w-[220px]"
                          >
                            {links[row.instalment_number]}
                          </a>
                          <button
                            onClick={() => copy(links[row.instalment_number])}
                            className="p-1.5 text-slate-400 hover:text-slate-700"
                            aria-label="Copy link"
                          >
                            <Copy className="w-4 h-4" />
                          </button>
                        </div>
                      ) : (
                        <button
                          onClick={() => handleGenerateLink(row)}
                          disabled={generatingRow !== null}
                          className="flex items-center px-3 py-1.5 text-sm bg-primary-600 text-white rounded-lg hover:bg-primary-700 transition disabled:opacity-50"
                        >
                          <Link2 className="w-3.5 h-3.5 mr-1.5" />
                          {generatingRow === row.instalment_number ? 'Creating…' : 'Generate link'}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
                <tr className="bg-slate-50">
                  <td className="px-4 py-3 text-sm font-semibold text-slate-700">Total</td>
                  <td className="px-4 py-3 text-sm font-semibold text-slate-900 tabular-nums">
                    AED {scheduleTotal.toLocaleString()}
                  </td>
                  <td colSpan={3} className="px-4 py-3 text-xs text-slate-500">
                    VAT and transaction fee are added per instalment at payment time.
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
