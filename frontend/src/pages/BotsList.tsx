import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { EngineBot } from '@/types';
import { Bot as BotIcon, Plus, MessageSquare, X, Pencil, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import clsx from 'clsx';
import { useAuthStore } from '@/stores/authStore';

const STATUS_STYLE: Record<EngineBot['status'], string> = {
  active: 'bg-emerald-50 text-emerald-700',
  draft: 'bg-amber-50 text-amber-700',
  archived: 'bg-slate-100 text-slate-500',
};

export const BotsList: React.FC = () => {
  const navigate = useNavigate();
  const { user, logout } = useAuthStore();
  const [bots, setBots] = useState<EngineBot[]>([]);
  const [loading, setLoading] = useState(true);
  const [showCreate, setShowCreate] = useState(false);
  const [newBotName, setNewBotName] = useState('');
  const [creating, setCreating] = useState(false);
  const [renameTarget, setRenameTarget] = useState<EngineBot | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [renaming, setRenaming] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  useEffect(() => {
    fetchBots();
  }, []);

  const fetchBots = async () => {
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/bots');
      setBots(response.data.bots || []);
    } catch (error) {
      console.error('Failed to fetch bots:', error);
    } finally {
      setLoading(false);
    }
  };

  const handleCreateBot = async () => {
    if (!newBotName.trim()) {
      toast.error('Give the bot a name');
      return;
    }
    setCreating(true);
    try {
      const response = await axiosInstance.post('/api/v1/engine-room/bots', { name: newBotName.trim() });
      toast.success(`"${newBotName.trim()}" created`);
      setShowCreate(false);
      setNewBotName('');
      // New bot starts in DRAFT status with every setting empty -- go straight
      // into its workspace so the admin can fill in persona, pricing, etc.
      navigate(`/bots/${response.data.id}`);
    } catch (error: any) {
      toast.error(error.response?.data?.detail || 'Failed to create bot');
    } finally {
      setCreating(false);
    }
  };

  const handleLogout = async () => {
    await logout();
    navigate('/login');
  };

  const openRename = (bot: EngineBot) => {
    setRenameTarget(bot);
    setRenameValue(bot.name);
  };

  const handleRenameSave = async () => {
    if (!renameTarget) return;
    if (!renameValue.trim()) {
      toast.error('Give the bot a name');
      return;
    }
    setRenaming(true);
    try {
      await axiosInstance.patch(`/api/v1/engine-room/bots/${renameTarget.id}`, { name: renameValue.trim() });
      setBots((prev) => prev.map((b) => (b.id === renameTarget.id ? { ...b, name: renameValue.trim() } : b)));
      toast.success('Bot renamed');
      setRenameTarget(null);
    } catch (error: any) {
      toast.error(error.response?.data?.detail || 'Failed to rename bot');
    } finally {
      setRenaming(false);
    }
  };

  const handleDeleteBot = async (bot: EngineBot) => {
    if (
      !window.confirm(
        `Delete "${bot.name}"? This removes the bot itself — its pricing, negotiation, instalment, payment, and CRM history is kept for records but will no longer be reachable from here. This can't be undone.`
      )
    ) {
      return;
    }
    setDeletingId(bot.id);
    try {
      await axiosInstance.delete(`/api/v1/engine-room/bots/${bot.id}`);
      setBots((prev) => prev.filter((b) => b.id !== bot.id));
      toast.success(`"${bot.name}" deleted`);
    } catch (error: any) {
      toast.error(error.response?.data?.detail || 'Failed to delete bot');
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <div className="min-h-screen bg-[#f8f8fc]">
      <header className="bg-white border-b border-slate-200/70">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between">
          <div className="flex items-center space-x-3">
            <div className="flex items-center justify-center w-9 h-9 rounded-xl bg-gradient-brand shadow-elevated">
              <BotIcon className="w-5 h-5 text-white" />
            </div>
            <span className="text-base font-bold text-slate-900 tracking-tight">Sales & Support Bot</span>
          </div>
          <div className="flex items-center gap-4">
            <span className="text-sm text-slate-500 hidden sm:block">{user?.email}</span>
            <button
              onClick={handleLogout}
              className="text-sm font-medium text-slate-600 hover:text-slate-900 transition-colors"
            >
              Logout
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-10">
        <div className="flex items-center justify-between mb-8">
          <div>
            <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Your Bots</h1>
            <p className="mt-1 text-sm text-slate-500">
              Each bot is fully independent — its own persona, pricing, negotiation stages, question
              bank, instalments, payments, CRM clients, and automation.
            </p>
          </div>
          <button
            onClick={() => setShowCreate(true)}
            className="flex items-center px-4 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all"
          >
            <Plus className="w-4 h-4 mr-2" />
            Create Bot
          </button>
        </div>

        {loading ? (
          <div className="flex items-center justify-center py-24">
            <div className="animate-spin rounded-full h-10 w-10 border-b-2 border-primary-600"></div>
          </div>
        ) : bots.length === 0 ? (
          <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-16 text-center">
            <div className="w-14 h-14 rounded-2xl bg-gradient-brand mx-auto flex items-center justify-center mb-4">
              <BotIcon className="w-7 h-7 text-white" />
            </div>
            <h3 className="text-base font-semibold text-slate-900">No bots yet</h3>
            <p className="mt-1 text-sm text-slate-500">Create your first bot to get started.</p>
            <button
              onClick={() => setShowCreate(true)}
              className="mt-6 inline-flex items-center px-4 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all"
            >
              <Plus className="w-4 h-4 mr-2" />
              Create Bot
            </button>
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
            {bots.map((bot) => (
              <div
                key={bot.id}
                role="button"
                tabIndex={0}
                onClick={() => navigate(`/bots/${bot.id}`)}
                onKeyDown={(e) => e.key === 'Enter' && navigate(`/bots/${bot.id}`)}
                className={clsx(
                  'text-left bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6 hover:shadow-card hover:-translate-y-0.5 transition-all duration-200 cursor-pointer',
                  deletingId === bot.id && 'opacity-50 pointer-events-none'
                )}
              >
                <div className="flex items-start justify-between">
                  <div className="w-11 h-11 rounded-xl bg-gradient-brand flex items-center justify-center shadow-soft">
                    <BotIcon className="w-5 h-5 text-white" />
                  </div>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        openRename(bot);
                      }}
                      title="Rename bot"
                      className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors"
                    >
                      <Pencil className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDeleteBot(bot);
                      }}
                      title="Delete bot"
                      className="p-1.5 rounded-lg text-slate-400 hover:text-red-600 hover:bg-red-50 transition-colors"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
                <div className="mt-3 flex items-center gap-2">
                  <h3 className="text-base font-semibold text-slate-900 truncate">{bot.name}</h3>
                  <span
                    className={clsx(
                      'px-2.5 py-1 rounded-full text-xs font-medium capitalize flex-shrink-0',
                      STATUS_STYLE[bot.status]
                    )}
                  >
                    {bot.status}
                  </span>
                </div>
                <p className="mt-1 text-xs text-slate-500">
                  Created {new Date(bot.created_at).toLocaleDateString()}
                </p>
                <div className="mt-4 flex items-center text-sm font-medium text-primary-600">
                  <MessageSquare className="w-4 h-4 mr-1.5" />
                  Open workspace
                </div>
              </div>
            ))}
          </div>
        )}
      </main>

      {/* Create Bot modal */}
      {showCreate && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-sm">
          <div className="bg-white rounded-2xl shadow-elevated border border-slate-200/70 p-6 w-full max-w-md animate-fadeIn">
            <div className="flex items-center justify-between mb-1">
              <h3 className="text-base font-semibold text-slate-900">Create a Bot</h3>
              <button
                onClick={() => setShowCreate(false)}
                className="text-slate-400 hover:text-slate-600 transition-colors"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <p className="text-xs text-slate-500 mb-4">
              Starts empty — you'll set up its persona, pricing, negotiation stages, question bank,
              instalments, and payments from inside its workspace. Nothing is copied from any other bot.
            </p>
            <label className="block text-sm font-medium text-slate-700 mb-2">Bot Name</label>
            <input
              type="text"
              autoFocus
              value={newBotName}
              onChange={(e) => setNewBotName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleCreateBot()}
              placeholder="e.g. UK Dissertations Bot"
              className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
            />
            <div className="mt-5 flex justify-end gap-3">
              <button
                onClick={() => setShowCreate(false)}
                className="px-4 py-2.5 text-sm font-medium text-slate-600 hover:text-slate-900 transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={handleCreateBot}
                disabled={creating}
                className="px-4 py-2.5 bg-gradient-brand text-white text-sm font-medium rounded-xl shadow-soft hover:brightness-110 transition-all disabled:opacity-60"
              >
                {creating ? 'Creating…' : 'Create Bot'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Rename Bot modal */}
      {renameTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-sm">
          <div className="bg-white rounded-2xl shadow-elevated border border-slate-200/70 p-6 w-full max-w-md animate-fadeIn">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-base font-semibold text-slate-900">Rename Bot</h3>
              <button
                onClick={() => setRenameTarget(null)}
                className="text-slate-400 hover:text-slate-600 transition-colors"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <label className="block text-sm font-medium text-slate-700 mb-2">Bot Name</label>
            <input
              type="text"
              autoFocus
              value={renameValue}
              onChange={(e) => setRenameValue(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleRenameSave()}
              className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
            />
            <div className="mt-5 flex justify-end gap-3">
              <button
                onClick={() => setRenameTarget(null)}
                className="px-4 py-2.5 text-sm font-medium text-slate-600 hover:text-slate-900 transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={handleRenameSave}
                disabled={renaming}
                className="px-4 py-2.5 bg-gradient-brand text-white text-sm font-medium rounded-xl shadow-soft hover:brightness-110 transition-all disabled:opacity-60"
              >
                {renaming ? 'Saving…' : 'Save'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
