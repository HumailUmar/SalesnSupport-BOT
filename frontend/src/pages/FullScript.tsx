import React, { useEffect, useState, useCallback } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import {
  RefreshCw,
  Copy,
  FileText,
  Loader2,
  Save,
  Undo2,
  Pencil,
  AlertTriangle,
  UploadCloud,
  CloudOff,
  Check,
} from 'lucide-react';
import toast from 'react-hot-toast';

/**
 * The complete script this bot runs on.
 *
 * By default it is *generated* from the Persona page, the Negotiation Stages
 * ladder, and Pricing/Instalment/Escalation config. It can also be edited by
 * hand and saved, which pins that text as the bot's script.
 *
 * That distinction is surfaced prominently rather than hidden: a saved edit
 * stops tracking the pages it was generated from, so changing a negotiation
 * stage will no longer change what the bot says until the edit is reverted.
 * The generated version stays available so reverting isn't a leap of faith.
 */
export const FullScript: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();

  /** Text currently in the editor — may differ from what's saved. */
  const [draft, setDraft] = useState('');
  /** The last text the server confirmed, used to detect unsaved changes. */
  const [saved, setSaved] = useState('');
  const [generated, setGenerated] = useState('');
  const [isEdited, setIsEdited] = useState(false);
  const [editedAt, setEditedAt] = useState<string | null>(null);

  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [reverting, setReverting] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [showGenerated, setShowGenerated] = useState(false);

  /**
   * Outcome of the last push to AI_module. `null` = nothing pushed this session.
   *
   * `synced` and `stored` are deliberately separate. AI_module returns 200 for
   * the update but currently has no `full_script` field on its CustomerConfig
   * schema, so the value is silently dropped — accepted is not the same as
   * delivered, and only `stored` (verified by reading it back) means the bot
   * will actually run this script.
   */
  const [synced, setSynced] = useState<boolean | null>(null);
  const [stored, setStored] = useState<boolean | null>(null);
  const [syncError, setSyncError] = useState<string | null>(null);

  const dirty = draft !== saved;

  /** Saving and reverting both push to AI_module; the response reports how it went. */
  const applySync = (data: any) => {
    if (typeof data?.synced === 'boolean') {
      setSynced(data.synced);
      setStored(typeof data.stored === 'boolean' ? data.stored : null);
      setSyncError(data.sync_error || null);
    }
  };

  const applyResponse = useCallback((data: any) => {
    setDraft(data.script || '');
    setSaved(data.script || '');
    setGenerated(data.generated_script || '');
    setIsEdited(Boolean(data.is_edited));
    setEditedAt(data.edited_at || null);
  }, []);

  const fetchScript = useCallback(async () => {
    try {
      const response = await axiosInstance.get(`/api/v1/engine-room/bots/${botId}/full-script`);
      applyResponse(response.data);
    } catch (error) {
      console.error('Failed to fetch full script:', error);
      toast.error('Failed to load the script');
    }
  }, [botId, applyResponse]);

  useEffect(() => {
    if (!botId) return;
    setLoading(true);
    fetchScript().finally(() => setLoading(false));
  }, [botId, fetchScript]);

  // Browsers only honour this on a real navigation, so it's a safety net for
  // closing the tab mid-edit — not a substitute for the Save button.
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  const handleRefresh = async () => {
    if (dirty && !window.confirm('You have unsaved changes. Reload and discard them?')) return;
    setRefreshing(true);
    await fetchScript();
    setRefreshing(false);
    toast.success('Reloaded');
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const response = await axiosInstance.put(
        `/api/v1/engine-room/bots/${botId}/full-script`,
        { script: draft }
      );
      applyResponse(response.data);
      applySync(response.data);

      if (response.data.stored) {
        toast.success('Saved and delivered to AI_module');
      } else {
        // The save succeeded — only the delivery didn't. Saying "saved" alone
        // would imply the bot picked it up, which is exactly the confusion this
        // feature exists to remove.
        toast('Saved, but AI_module did not take it — see the banner', { icon: '⚠️' });
      }
    } catch (error) {
      console.error('Failed to save full script:', error);
      toast.error('Failed to save');
    } finally {
      setSaving(false);
    }
  };

  const handleSync = async () => {
    setSyncing(true);
    try {
      const response = await axiosInstance.post(
        `/api/v1/engine-room/bots/${botId}/full-script/sync`
      );
      applySync(response.data);
      toast[response.data.stored ? 'success' : 'error'](
        response.data.stored ? 'Delivered to AI_module' : 'AI_module did not take the script'
      );
    } catch (error) {
      console.error('Failed to sync full script:', error);
      toast.error('Could not send to AI_module');
    } finally {
      setSyncing(false);
    }
  };

  const handleRevert = async () => {
    if (
      !window.confirm(
        'Discard your edited script and go back to the generated one?\n\n' +
          'Your edits are not kept.'
      )
    )
      return;

    setReverting(true);
    try {
      const response = await axiosInstance.delete(
        `/api/v1/engine-room/bots/${botId}/full-script`
      );
      applyResponse(response.data);
      applySync(response.data);
      toast.success('Reverted to the generated script');
    } catch (error) {
      console.error('Failed to revert full script:', error);
      toast.error('Failed to revert');
    } finally {
      setReverting(false);
    }
  };

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(draft);
      toast.success('Copied to clipboard');
    } catch (error) {
      console.error('Failed to copy script:', error);
      toast.error('Could not copy — try selecting the text manually');
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <Loader2 className="w-8 h-8 text-primary-600 animate-spin" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Full Script</h1>
          <p className="mt-1 text-sm text-slate-500 max-w-2xl">
            The complete script this bot runs on. Generated from Persona, Negotiation
            Stages and Pricing/Escalation config — edit it here to override that.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={handleCopy}
            disabled={!draft}
            className="flex items-center gap-1.5 px-4 py-2.5 text-sm font-medium text-slate-600 hover:text-slate-900 rounded-xl hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed transition"
          >
            <Copy className="w-4 h-4" />
            Copy
          </button>
          <button
            onClick={handleRefresh}
            disabled={refreshing}
            className="flex items-center gap-1.5 px-4 py-2.5 text-sm font-medium text-slate-600 hover:text-slate-900 rounded-xl hover:bg-slate-100 disabled:opacity-50 transition"
          >
            <RefreshCw className={`w-4 h-4 ${refreshing ? 'animate-spin' : ''}`} />
            Reload
          </button>
          {isEdited && (
            <button
              onClick={handleRevert}
              disabled={reverting}
              className="flex items-center gap-1.5 px-4 py-2.5 text-sm font-medium text-slate-600 hover:text-slate-900 rounded-xl hover:bg-slate-100 disabled:opacity-50 transition"
            >
              <Undo2 className="w-4 h-4" />
              {reverting ? 'Reverting…' : 'Revert to generated'}
            </button>
          )}
          {/* Saving pushes automatically. This covers the other direction — the
              generated script changes when Persona/Stages/Pricing change, and
              those pages don't push on their own. */}
          <button
            onClick={handleSync}
            disabled={syncing || dirty}
            title={dirty ? 'Save your changes first' : 'Send the current script to AI_module now'}
            className="flex items-center gap-1.5 px-4 py-2.5 text-sm font-medium text-slate-600 hover:text-slate-900 rounded-xl hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed transition"
          >
            <UploadCloud className={`w-4 h-4 ${syncing ? 'animate-pulse' : ''}`} />
            {syncing ? 'Sending…' : 'Send to AI_module'}
          </button>
          <button
            onClick={handleSave}
            disabled={saving || !dirty}
            className="flex items-center gap-1.5 px-5 py-2.5 bg-primary-600 text-white text-sm font-medium rounded-xl hover:bg-primary-700 disabled:opacity-50 disabled:cursor-not-allowed transition"
          >
            <Save className="w-4 h-4" />
            {saving ? 'Saving…' : dirty ? 'Save changes' : 'Saved'}
          </button>
        </div>
      </div>

      {/* An edit silently detaching the script from its source pages would be a
          nasty surprise later, so it's stated up front rather than in a tooltip. */}
      {isEdited && (
        <div className="flex items-start gap-3 bg-amber-50 border border-amber-200 rounded-xl p-4">
          <AlertTriangle className="w-5 h-5 text-amber-600 flex-shrink-0 mt-0.5" />
          <div className="text-sm">
            <p className="font-medium text-amber-900">
              This bot is running on your edited script
              {editedAt && (
                <span className="font-normal">
                  {' '}
                  (saved {new Date(editedAt).toLocaleString()})
                </span>
              )}
            </p>
            <p className="text-amber-800 mt-1">
              It no longer updates when you change Persona, Negotiation Stages or
              Pricing. Revert to go back to the generated version.
            </p>
            <button
              onClick={() => setShowGenerated((v) => !v)}
              className="mt-2 text-amber-900 underline hover:no-underline"
            >
              {showGenerated ? 'Hide' : 'Show'} the generated version
            </button>
          </div>
        </div>
      )}

      {/* A script that didn't reach AI_module leaves the bot running the OLD one
          while this page says "Saved" — the most misleading state this feature
          can be in, so it gets a persistent banner, not a toast that vanishes. */}
      {stored === false && (
        <div className="flex items-start gap-3 bg-red-50 border border-red-200 rounded-xl p-4">
          <CloudOff className="w-5 h-5 text-red-600 flex-shrink-0 mt-0.5" />
          <div className="text-sm">
            <p className="font-medium text-red-900">
              {/* Two different failures needing two different fixes: we couldn't
                  reach AI_module (retry), or it took the request and threw the
                  script away (needs a change on the AI_module side). */}
              {synced
                ? 'AI_module received the update but discarded the script'
                : 'Saved here — but not sent to AI_module'}
            </p>
            <p className="text-red-800 mt-1">
              {syncError || 'The script could not be delivered.'}
            </p>
            <p className="text-red-800 mt-1">
              {synced
                ? 'Retrying will not help until that field exists — your text stays saved here in the meantime.'
                : 'Your text is safely saved and will be sent again on the next Persona save, or with “Send to AI_module”.'}
            </p>
          </div>
        </div>
      )}

      {stored === true && !dirty && (
        <div className="flex items-center gap-2 text-sm text-emerald-700">
          <Check className="w-4 h-4" />
          Delivered to AI_module — the bot is running this script
        </div>
      )}

      {dirty && (
        <div className="flex items-center gap-2 text-sm text-slate-600">
          <Pencil className="w-4 h-4 text-primary-600" />
          Unsaved changes
        </div>
      )}

      <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          spellCheck={false}
          placeholder="Nothing compiled yet — configure Persona and Negotiation Stages, or write the script here."
          className="w-full min-h-[60vh] font-mono text-sm text-slate-800 bg-transparent outline-none resize-y leading-relaxed"
        />
      </div>

      {showGenerated && (
        <div className="bg-slate-50 rounded-2xl border border-slate-200 p-6">
          <div className="flex items-center gap-2 mb-3">
            <FileText className="w-4 h-4 text-slate-400" />
            <h2 className="text-sm font-semibold text-slate-700">
              Generated version (what reverting would restore)
            </h2>
          </div>
          <pre className="whitespace-pre-wrap break-words font-mono text-sm text-slate-600 max-h-[50vh] overflow-y-auto">
            {generated || '_(nothing to generate — Persona and Stages are empty)_'}
          </pre>
        </div>
      )}
    </div>
  );
};
