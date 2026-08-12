import React, { useState, useEffect } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { AiConversation, AiConversationSummary, AiConversationMemory } from '@/types';
import {
  MessageSquare,
  RefreshCw,
  Search,
  Download,
  Lock,
  UserCheck,
  Loader2,
  Bot as BotIcon,
  User,
} from 'lucide-react';
import { format } from 'date-fns';
import toast from 'react-hot-toast';

export const AiConversations: React.FC = () => {
  // Every call below is scoped to this bot -- conversations live in a
  // collection shared with AI_module, keyed by AI_module's own product id, so
  // without botId the backend has no way to tell one bot's history from another's.
  const { botId } = useParams<{ botId: string }>();
  const [conversations, setConversations] = useState<AiConversation[]>([]);
  const [total, setTotal] = useState(0);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [isLoadingList, setIsLoadingList] = useState(false);

  const [selected, setSelected] = useState<AiConversation | null>(null);
  const [isLoadingDetail, setIsLoadingDetail] = useState(false);
  const [summary, setSummary] = useState<AiConversationSummary | null>(null);
  const [memory, setMemory] = useState<AiConversationMemory | null>(null);
  const [isClosing, setIsClosing] = useState(false);
  const [isHandingOver, setIsHandingOver] = useState(false);

  useEffect(() => {
    if (botId) fetchConversations();
  }, [statusFilter, botId]);

  const fetchConversations = async () => {
    if (!botId) return;
    setIsLoadingList(true);
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/ai-module/conversations', {
        params: {
          bot_id: botId,
          limit: 100,
          search: search || undefined,
          status_filter: statusFilter || undefined,
        },
      });
      setConversations(response.data?.items || []);
      setTotal(response.data?.total || 0);
    } catch (error) {
      console.error('Failed to fetch AI_module conversations:', error);
    } finally {
      setIsLoadingList(false);
    }
  };

  const openConversation = async (conv: AiConversation) => {
    setSelected(conv);
    setSummary(null);
    setMemory(null);
    setIsLoadingDetail(true);
    try {
      const params = { bot_id: botId };
      const [detailRes, summaryRes, memoryRes] = await Promise.all([
        axiosInstance.get(`/api/v1/engine-room/ai-module/conversations/${conv.id}`, { params }),
        axiosInstance.get(`/api/v1/engine-room/ai-module/conversations/${conv.id}/summary`, { params }),
        axiosInstance.get(`/api/v1/engine-room/ai-module/conversations/${conv.id}/memory`, { params }),
      ]);
      setSelected(detailRes.data);
      setSummary(summaryRes.data);
      setMemory(memoryRes.data);
    } catch (error) {
      console.error('Failed to load conversation detail:', error);
      toast.error('Failed to load conversation');
    } finally {
      setIsLoadingDetail(false);
    }
  };

  const handleClose = async () => {
    if (!selected || isClosing) return;
    setIsClosing(true);
    try {
      await axiosInstance.post(
        `/api/v1/engine-room/ai-module/conversations/${selected.id}/close`,
        null,
        { params: { bot_id: botId } }
      );
      toast.success('Conversation closed');
      fetchConversations();
      openConversation(selected);
    } catch (error) {
      console.error('Failed to close conversation:', error);
    } finally {
      setIsClosing(false);
    }
  };

  const handleHandOver = async () => {
    if (!selected || isHandingOver) return;
    setIsHandingOver(true);
    try {
      await axiosInstance.post(
        `/api/v1/engine-room/ai-module/conversations/${selected.id}/hand-over`,
        null,
        { params: { bot_id: botId } }
      );
      toast.success('Handed back to the bot');
    } catch (error) {
      console.error('Failed to hand over:', error);
    } finally {
      setIsHandingOver(false);
    }
  };

  const handleExport = (format: 'csv' | 'json') => {
    if (!selected) return;
    const base = axiosInstance.defaults.baseURL || '';
    const url = `${base}/api/v1/engine-room/ai-module/conversations/${selected.id}/export?format=${format}&bot_id=${botId}`;
    window.open(url, '_blank');
  };

  return (
    <div className="space-y-4 h-[calc(100vh-8rem)] flex flex-col">
      <div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight">AI Conversations</h1>
        <p className="mt-1 text-sm text-slate-500">
          Full conversation history from AI_module — {total} total. Includes summary,
          memory/session state, export, and hand-over.
        </p>
      </div>

      <div className="flex-1 flex gap-6 min-h-0">
        <div className="w-96 bg-white rounded-2xl shadow-soft border border-slate-200/70 flex flex-col overflow-hidden">
          <div className="p-4 border-b border-slate-100 space-y-2">
            <div className="flex items-center gap-2">
              <div className="relative flex-1">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
                <input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && fetchConversations()}
                  placeholder="Search name/phone/title…"
                  className="input pl-9"
                />
              </div>
              <button
                onClick={fetchConversations}
                className="p-2.5 rounded-xl border border-slate-200 hover:bg-slate-50"
              >
                <RefreshCw className={`w-4 h-4 text-slate-500 ${isLoadingList ? 'animate-spin' : ''}`} />
              </button>
            </div>
            <select className="input" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="">All statuses</option>
              <option value="active">Active</option>
              <option value="closed">Closed</option>
            </select>
          </div>

          <div className="flex-1 overflow-y-auto">
            {isLoadingList && conversations.length === 0 ? (
              <div className="flex items-center justify-center h-32">
                <Loader2 className="w-6 h-6 text-primary-600 animate-spin" />
              </div>
            ) : conversations.length === 0 ? (
              <div className="text-center py-10">
                <MessageSquare className="w-10 h-10 text-slate-300 mx-auto mb-3" />
                <p className="text-sm text-slate-500">No conversations found</p>
              </div>
            ) : (
              <div className="p-2 space-y-1.5">
                {conversations.map((conv) => (
                  <button
                    key={conv.id}
                    onClick={() => openConversation(conv)}
                    className={`w-full text-left px-4 py-3 rounded-xl transition-all ${
                      selected?.id === conv.id
                        ? 'bg-primary-50 border border-primary-100'
                        : 'hover:bg-slate-50 border border-transparent'
                    }`}
                  >
                    <div className="flex items-center justify-between mb-1">
                      <span className="text-sm font-medium text-slate-900 truncate">
                        {conv.title || conv.client_id || conv.id.slice(0, 8)}
                      </span>
                      <span
                        className={`px-2 py-0.5 text-xs font-semibold rounded-full flex-shrink-0 ml-2 ${
                          conv.status === 'active' ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600'
                        }`}
                      >
                        {conv.status}
                      </span>
                    </div>
                    {conv.first_user_message_preview && (
                      <p className="text-xs text-slate-500 truncate mb-1">{conv.first_user_message_preview}</p>
                    )}
                    <p className="text-xs text-slate-400">
                      {conv.total_message_count} messages
                      {conv.last_activity_at && ` · ${format(new Date(conv.last_activity_at), 'MMM dd, HH:mm')}`}
                    </p>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="flex-1 bg-white rounded-2xl shadow-soft border border-slate-200/70 flex flex-col overflow-hidden">
          {!selected ? (
            <div className="flex-1 flex items-center justify-center text-center px-6">
              <div>
                <MessageSquare className="w-12 h-12 text-slate-300 mx-auto mb-4" />
                <p className="text-sm text-slate-500">Select a conversation to view its transcript</p>
              </div>
            </div>
          ) : (
            <>
              <div className="px-6 py-4 border-b border-slate-100 flex items-center justify-between gap-4">
                <div className="min-w-0">
                  <h3 className="text-base font-semibold text-slate-900 truncate">
                    {selected.title || selected.client_id || selected.id.slice(0, 8)}
                  </h3>
                  <p className="text-xs text-slate-500">
                    mode={selected.mode || '—'} · order={selected.order_id || '—'} · status={selected.status}
                  </p>
                </div>
                <div className="flex items-center gap-2 flex-shrink-0">
                  <button onClick={() => handleExport('csv')} title="Export CSV" className="p-2 rounded-lg border border-slate-200 hover:bg-slate-50 text-slate-500">
                    <Download className="w-4 h-4" />
                  </button>
                  <button
                    onClick={handleHandOver}
                    disabled={isHandingOver}
                    title="Hand back to bot"
                    className="flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-200 hover:bg-slate-50 text-slate-600 text-xs disabled:opacity-50"
                  >
                    <UserCheck className="w-4 h-4" />
                    Hand to Bot
                  </button>
                  <button
                    onClick={handleClose}
                    disabled={isClosing || selected.status !== 'active'}
                    title="Close conversation"
                    className="flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-200 hover:bg-slate-50 text-slate-600 text-xs disabled:opacity-50"
                  >
                    <Lock className="w-4 h-4" />
                    Close
                  </button>
                </div>
              </div>

              {(summary?.summary || memory) && (
                <div className="px-6 py-3 bg-slate-50 border-b border-slate-100 space-y-1 text-xs text-slate-600">
                  {summary?.summary && <p><span className="font-semibold">Summary:</span> {summary.summary}</p>}
                  {memory && (
                    <p>
                      <span className="font-semibold">Memory:</span> {memory.recent_message_count}/{memory.total_message_count} messages in window ({memory.memory_window_n} max)
                      {memory.session_expired && <span className="text-amber-600"> · session expired</span>}
                    </p>
                  )}
                </div>
              )}

              <div className="flex-1 overflow-y-auto p-6 space-y-4">
                {isLoadingDetail ? (
                  <div className="flex items-center justify-center h-full">
                    <Loader2 className="w-6 h-6 text-primary-600 animate-spin" />
                  </div>
                ) : (
                  (selected.messages || []).map((message) => {
                    const isUser = message.role?.toLowerCase() === 'user';
                    return (
                      <div key={message.id} className={`flex ${isUser ? 'justify-start' : 'justify-end'}`}>
                        <div className={`flex items-start space-x-3 max-w-2xl ${!isUser ? 'flex-row-reverse space-x-reverse' : ''}`}>
                          <div className={`flex-shrink-0 w-8 h-8 rounded-full flex items-center justify-center ${isUser ? 'bg-slate-100' : 'bg-gradient-brand'}`}>
                            {isUser ? <User className="w-5 h-5 text-slate-600" /> : <BotIcon className="w-5 h-5 text-white" />}
                          </div>
                          <div className={`px-4 py-3 rounded-2xl ${isUser ? 'bg-slate-100 text-slate-900' : 'bg-gradient-brand text-white'}`}>
                            <p className="text-sm whitespace-pre-wrap">{message.content}</p>
                            <p className={`text-xs mt-2 ${isUser ? 'text-slate-500' : 'text-primary-100'}`}>
                              {format(new Date(message.created_at), 'HH:mm')}
                            </p>
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
