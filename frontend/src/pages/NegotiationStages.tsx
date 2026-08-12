import React, { useState, useEffect } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { MessageSquare, Save, Info, Plus, Trash2, ArrowUp, ArrowDown } from 'lucide-react';
import toast from 'react-hot-toast';

/**
 * A stage's price behaviour is expressed in the tenant's own vocabulary.
 *
 * This used to be a fixed ten-value "Price behavior" dropdown whose every
 * option named a column of one business's pricing table — "Opening Quote
 * (Extra Amount 1)", "Fixed Cost (Third Offer)", "Pricing Table — 1st Discount
 * column". A tenant in any other industry had no option that meant anything to
 * them. Now the dropdown is populated from this bot's own price points
 * (`GET /pricing-items/schema`), and is simply empty until they have pricing.
 */
interface NegotiationStage {
  id: string;
  stage: number;
  name: string;
  template: string;
  kind: 'usp' | 'price';
  price_point: string | null;
  use_client_budget: boolean;
  allow_below_floor: boolean;
  discount_percentage: number | null;
  /** LEGACY, read-only — present only on stages saved before price points. */
  price_source?: string | null;
  can_offer_discount: boolean;
  can_offer_instalment: boolean;
  skip_if_urgent: boolean;
}

type StageDraft = Omit<NegotiationStage, 'id' | 'stage' | 'price_source'>;

const emptyDraft: StageDraft = {
  name: '',
  template: '',
  kind: 'usp',
  price_point: null,
  use_client_budget: false,
  allow_below_floor: false,
  discount_percentage: null,
  can_offer_discount: false,
  can_offer_instalment: false,
  skip_if_urgent: false,
};

const toDraft = (s: NegotiationStage): StageDraft => ({
  name: s.name,
  template: s.template,
  kind: s.kind,
  price_point: s.price_point,
  use_client_budget: s.use_client_budget,
  allow_below_floor: s.allow_below_floor,
  discount_percentage: s.discount_percentage,
  can_offer_discount: s.can_offer_discount,
  can_offer_instalment: s.can_offer_instalment,
  skip_if_urgent: s.skip_if_urgent,
});

const draftsEqual = (a: StageDraft, b: StageDraft) =>
  a.name === b.name &&
  a.template === b.template &&
  a.kind === b.kind &&
  (a.price_point ?? null) === (b.price_point ?? null) &&
  a.use_client_budget === b.use_client_budget &&
  a.allow_below_floor === b.allow_below_floor &&
  (a.discount_percentage ?? null) === (b.discount_percentage ?? null) &&
  a.can_offer_discount === b.can_offer_discount &&
  a.can_offer_instalment === b.can_offer_instalment &&
  a.skip_if_urgent === b.skip_if_urgent;

export const NegotiationStages: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [stages, setStages] = useState<NegotiationStage[]>([]);
  const [drafts, setDrafts] = useState<Record<string, StageDraft>>({});
  const [loading, setLoading] = useState(true);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [movingId, setMovingId] = useState<string | null>(null);

  const [showAddForm, setShowAddForm] = useState(false);
  const [newDraft, setNewDraft] = useState<StageDraft>(emptyDraft);
  const [adding, setAdding] = useState(false);
  const [pricePoints, setPricePoints] = useState<string[]>([]);
  const [applyingKit, setApplyingKit] = useState(false);

  const applyStarterKit = async () => {
    setApplyingKit(true);
    try {
      await axiosInstance.post(
        '/api/v1/engine-room/starter-kit/apply',
        { include_stages: true, include_scenarios: false, include_plans: false },
        { params: { bot_id: botId } }
      );
      toast.success('Starter stages added — edit them to fit your business');
      await fetchStages();
    } catch (error) {
      console.error('Failed to apply starter kit:', error);
      toast.error('Could not add starter stages');
    } finally {
      setApplyingKit(false);
    }
  };

  useEffect(() => {
    if (botId) {
      fetchStages();
      fetchPricePoints();
    }
  }, [botId]);

  /** The price point dropdown is fed by whatever tiers this bot's pricing
   *  table actually defines. A bot with no pricing yet gets an empty list,
   *  which is a legitimate state — stages can be authored as pure guidance
   *  and given prices later. */
  const fetchPricePoints = async () => {
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/pricing-items/schema', {
        params: { bot_id: botId },
      });
      setPricePoints(response.data.price_point_keys || []);
    } catch (error) {
      console.error('Failed to fetch price points:', error);
      setPricePoints([]);
    }
  };

  const applyFetched = (fetched: NegotiationStage[]) => {
    setStages(fetched);
    const nextDrafts: Record<string, StageDraft> = {};
    fetched.forEach((s) => {
      nextDrafts[s.id] = toDraft(s);
    });
    setDrafts(nextDrafts);
  };

  const fetchStages = async () => {
    setLoading(true);
    try {
      const response = await axiosInstance.get(`/api/v1/engine-room/config/${botId}/negotiation-stages`);
      applyFetched(response.data.stages);
    } catch (error) {
      console.error('Failed to fetch negotiation stages:', error);
      toast.error('Failed to load negotiation stages');
    } finally {
      setLoading(false);
    }
  };

  const setDraftField = <K extends keyof StageDraft>(id: string, key: K, value: StageDraft[K]) => {
    setDrafts((prev) => ({ ...prev, [id]: { ...prev[id], [key]: value } }));
  };

  const handleSave = async (s: NegotiationStage) => {
    const draft = drafts[s.id];
    if (!draft.name.trim() || !draft.template.trim()) {
      toast.error('Name and script text are both required');
      return;
    }
    setSavingId(s.id);
    try {
      const response = await axiosInstance.put(
        `/api/v1/engine-room/config/${botId}/negotiation-stages/${s.id}`,
        draft
      );
      applyFetched(response.data.stages);
      toast.success(`Stage ${s.stage} updated`);
    } catch (error) {
      console.error('Failed to save stage:', error);
      toast.error('Failed to save — please try again');
    } finally {
      setSavingId(null);
    }
  };

  const handleMove = async (index: number, direction: -1 | 1) => {
    const targetIndex = index + direction;
    if (targetIndex < 0 || targetIndex >= stages.length) return;

    const reordered = [...stages];
    [reordered[index], reordered[targetIndex]] = [reordered[targetIndex], reordered[index]];
    const stageIds = reordered.map((s) => s.id);

    setMovingId(stages[index].id);
    try {
      const response = await axiosInstance.put(
        `/api/v1/engine-room/config/${botId}/negotiation-stages/reorder`,
        { stage_ids: stageIds }
      );
      applyFetched(response.data.stages);
    } catch (error) {
      console.error('Failed to reorder stages:', error);
      toast.error('Failed to reorder — please try again');
    } finally {
      setMovingId(null);
    }
  };

  const handleAdd = async () => {
    if (!newDraft.name.trim() || !newDraft.template.trim()) {
      toast.error('Name and script text are both required');
      return;
    }
    setAdding(true);
    try {
      const response = await axiosInstance.post(
        `/api/v1/engine-room/config/${botId}/negotiation-stages`,
        newDraft
      );
      applyFetched(response.data.stages);
      setNewDraft(emptyDraft);
      setShowAddForm(false);
      toast.success('Stage added');
    } catch (error) {
      console.error('Failed to add stage:', error);
      toast.error('Failed to add stage — please try again');
    } finally {
      setAdding(false);
    }
  };

  const handleDelete = async (s: NegotiationStage) => {
    if (stages.length <= 1) {
      toast.error('Cannot delete the only remaining stage');
      return;
    }
    if (!window.confirm(`Delete stage ${s.stage} ("${s.name}")? This can't be undone.`)) {
      return;
    }
    setDeletingId(s.id);
    try {
      const response = await axiosInstance.delete(
        `/api/v1/engine-room/config/${botId}/negotiation-stages/${s.id}`
      );
      applyFetched(response.data.stages);
      toast.success('Stage deleted');
    } catch (error) {
      console.error('Failed to delete stage:', error);
      toast.error('Failed to delete — please try again');
    } finally {
      setDeletingId(null);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary-600"></div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Negotiation Stages</h1>
          <p className="mt-1 text-sm text-slate-500">
            Every stage is fully yours — add, edit, delete, or reorder. A stage's position IS its
            number: move it up or down to change when it fires.
          </p>
        </div>
        <button
          onClick={() => setShowAddForm((v) => !v)}
          className="flex items-center gap-1.5 px-4 py-2.5 bg-primary-600 text-white text-sm font-medium rounded-xl hover:bg-primary-700 transition"
        >
          <Plus className="w-4 h-4" />
          Add Stage
        </button>
      </div>

      <div className="bg-blue-50 border border-blue-100 rounded-2xl p-4 flex items-start gap-3">
        <Info className="w-5 h-5 text-blue-600 mt-0.5 flex-shrink-0" />
        <p className="text-sm text-blue-800">
          Nothing here is hardcoded — name, script text, price behavior, discount %, instalment
          offer, and order are all admin-managed. Placeholders in the script text:{' '}
          <code className="px-1 py-0.5 bg-blue-100 rounded text-xs">{'{task_name}'}</code>,{' '}
          <code className="px-1 py-0.5 bg-blue-100 rounded text-xs">{'{current_price}'}</code>,{' '}
          <code className="px-1 py-0.5 bg-blue-100 rounded text-xs">{'{client_budget}'}</code>.
        </p>
      </div>

      {showAddForm && (
        <StageForm
          draft={newDraft}
          onChange={setNewDraft}
          onCancel={() => setShowAddForm(false)}
          onSubmit={handleAdd}
          submitting={adding}
          submitLabel="Add Stage"
          pricePoints={pricePoints}
        />
      )}

      <div className="space-y-4">
        {stages.map((s, index) => {
          const draft = drafts[s.id] ?? toDraft(s);
          const isDirty = !draftsEqual(draft, toDraft(s));
          return (
            <div key={s.id} className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
              <div className="flex items-start justify-between mb-3 flex-wrap gap-2">
                <div className="flex items-center gap-3">
                  <div className="px-3 py-1 rounded-full text-xs font-semibold bg-primary-50 text-primary-700">
                    Stage {s.stage}
                  </div>
                  <div className="flex flex-col">
                    <button
                      onClick={() => handleMove(index, -1)}
                      disabled={index === 0 || movingId === s.id}
                      className="text-slate-400 hover:text-slate-700 disabled:opacity-20 disabled:cursor-not-allowed"
                      title="Move up (earlier stage)"
                    >
                      <ArrowUp className="w-4 h-4" />
                    </button>
                    <button
                      onClick={() => handleMove(index, 1)}
                      disabled={index === stages.length - 1 || movingId === s.id}
                      className="text-slate-400 hover:text-slate-700 disabled:opacity-20 disabled:cursor-not-allowed"
                      title="Move down (later stage)"
                    >
                      <ArrowDown className="w-4 h-4" />
                    </button>
                  </div>
                </div>
                <button
                  onClick={() => handleDelete(s)}
                  disabled={deletingId === s.id || stages.length <= 1}
                  className="flex items-center gap-1.5 px-3 py-2 text-sm font-medium text-red-600 hover:text-red-700 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  <Trash2 className="w-4 h-4" />
                  {deletingId === s.id ? 'Deleting…' : 'Delete'}
                </button>
              </div>

              <StageFields
                draft={draft}
                onChange={(field, value) => setDraftField(s.id, field, value)}
                pricePoints={pricePoints}
              />

              <div className="flex items-center justify-end mt-3">
                <button
                  onClick={() => handleSave(s)}
                  disabled={!isDirty || savingId === s.id}
                  className="flex items-center gap-1.5 px-4 py-2 bg-primary-600 text-white text-sm font-medium rounded-xl hover:bg-primary-700 disabled:opacity-40 disabled:cursor-not-allowed transition"
                >
                  <Save className="w-4 h-4" />
                  {savingId === s.id ? 'Saving…' : 'Save'}
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {stages.length === 0 && (
        <div className="text-center py-12">
          <MessageSquare className="w-12 h-12 text-slate-300 mx-auto mb-4" />
          <p className="text-slate-500 mb-1">This bot has no negotiation stages yet.</p>
          <p className="text-sm text-slate-400 mb-5">
            Until you add some, the bot quotes its price and holds it — it won't
            improvise a script.
          </p>
          {/* New bots deliberately start empty rather than inheriting another
              business's script. A neutral starter ladder is offered here so
              "empty" isn't the only option. */}
          <button
            onClick={applyStarterKit}
            disabled={applyingKit}
            className="px-5 py-2.5 bg-white border border-slate-200 text-slate-700 rounded-xl hover:bg-slate-50 transition-colors disabled:opacity-50"
          >
            {applyingKit ? 'Adding…' : 'Start from a neutral 5-stage template'}
          </button>
        </div>
      )}
    </div>
  );
};

const StageFields: React.FC<{
  draft: StageDraft;
  onChange: <K extends keyof StageDraft>(field: K, value: StageDraft[K]) => void;
  /** This bot's own price point keys — empty until it has pricing configured. */
  pricePoints: string[];
}> = ({ draft, onChange, pricePoints }) => (
  <div className="space-y-4">
    <div className="grid grid-cols-2 gap-4">
      <div>
        <label className="block text-xs font-medium text-slate-600 mb-1">Name</label>
        <input
          className="input"
          value={draft.name}
          onChange={(e) => onChange('name', e.target.value)}
        />
      </div>
      <div>
        <label className="block text-xs font-medium text-slate-600 mb-1">Kind</label>
        <select
          className="input"
          value={draft.kind}
          onChange={(e) => onChange('kind', e.target.value as StageDraft['kind'])}
        >
          <option value="usp">No price change (USP / rebuttal)</option>
          <option value="price">May change price</option>
        </select>
      </div>
    </div>

    <div>
      <label className="block text-xs font-medium text-slate-600 mb-1">Script text</label>
      <textarea
        value={draft.template}
        onChange={(e) => onChange('template', e.target.value)}
        rows={3}
        className="w-full px-4 py-3 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition text-sm text-slate-800 resize-y"
        placeholder="Script text the bot will send at this stage…"
      />
    </div>

    <div className="grid grid-cols-2 gap-4">
      <div>
        <label className="block text-xs font-medium text-slate-600 mb-1">Price to quote</label>
        <select
          className="input"
          value={draft.use_client_budget ? '__budget__' : draft.price_point ?? ''}
          onChange={(e) => {
            const value = e.target.value;
            if (value === '__budget__') {
              onChange('use_client_budget', true);
              onChange('price_point', null);
            } else {
              onChange('use_client_budget', false);
              onChange('price_point', value === '' ? null : value);
            }
          }}
        >
          <option value="">No price change</option>
          {pricePoints.map((key) => (
            <option key={key} value={key}>
              {key.replace(/_/g, ' ')}
            </option>
          ))}
          <option value="__budget__">Accept the client's stated budget</option>
        </select>
        {pricePoints.length === 0 && (
          <p className="text-xs text-slate-400 mt-1">
            No price points yet — add pricing to choose one here.
          </p>
        )}
      </div>
      {(draft.price_point || draft.use_client_budget) && (
        <div>
          <label className="block text-xs font-medium text-slate-600 mb-1">
            Discount % <span className="text-slate-400 font-normal">(optional)</span>
          </label>
          <input
            type="number"
            min={0}
            max={100}
            step="0.5"
            className="input"
            value={draft.discount_percentage ?? ''}
            onChange={(e) => onChange('discount_percentage', e.target.value === '' ? null : Number(e.target.value))}
            disabled={draft.use_client_budget}
          />
        </div>
      )}
    </div>

    <div className="flex flex-wrap items-center gap-5 text-sm text-slate-700 pt-1">
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={draft.allow_below_floor}
          onChange={(e) => onChange('allow_below_floor', e.target.checked)}
        />
        May go below the floor price
      </label>
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={draft.can_offer_discount}
          onChange={(e) => onChange('can_offer_discount', e.target.checked)}
        />
        Can offer discount
      </label>
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={draft.can_offer_instalment}
          onChange={(e) => onChange('can_offer_instalment', e.target.checked)}
        />
        Can offer instalment
      </label>
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={draft.skip_if_urgent}
          onChange={(e) => onChange('skip_if_urgent', e.target.checked)}
        />
        Skip this stage for urgent orders
      </label>
    </div>
  </div>
);

const StageForm: React.FC<{
  draft: StageDraft;
  onChange: (draft: StageDraft) => void;
  onCancel: () => void;
  onSubmit: () => void;
  submitting: boolean;
  submitLabel: string;
  pricePoints: string[];
}> = ({ draft, onChange, onCancel, onSubmit, submitting, submitLabel, pricePoints }) => (
  <div className="bg-white rounded-2xl shadow-soft border border-primary-200 p-6 space-y-4">
    <h2 className="text-base font-semibold text-slate-900">New stage</h2>
    <p className="text-xs text-slate-500 -mt-2">
      Appended at the end of the ladder — use the ↑ arrow afterward to move it earlier.
    </p>
    <StageFields
      draft={draft}
      onChange={(field, value) => onChange({ ...draft, [field]: value })}
      pricePoints={pricePoints}
    />
    <div className="flex items-center gap-2 justify-end pt-2 border-t border-slate-100">
      <button onClick={onCancel} className="px-4 py-2 text-sm font-medium text-slate-600 hover:text-slate-900">
        Cancel
      </button>
      <button
        onClick={onSubmit}
        disabled={submitting}
        className="flex items-center gap-1.5 px-4 py-2 bg-primary-600 text-white text-sm font-medium rounded-xl hover:bg-primary-700 disabled:opacity-50 transition"
      >
        <Plus className="w-4 h-4" />
        {submitting ? 'Adding…' : submitLabel}
      </button>
    </div>
  </div>
);
