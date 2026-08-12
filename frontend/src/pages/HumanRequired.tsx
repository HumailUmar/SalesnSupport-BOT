import React, { useState, useEffect, useRef } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { EscalatedConversation, BotMessage } from '@/types';
import { AlertTriangle, Send, User, Bot, RefreshCw, CheckCircle2, Clock } from 'lucide-react';
import { format, formatDistanceToNow } from 'date-fns';
import toast from 'react-hot-toast';

const REASON_LABELS: Record<string, string> = {
  refund_cancellation: 'Refund / cancellation',
  aggression: 'Client frustrated',
  agent_handling: 'Requested a human',
  unrecognised_query: 'Unresolved question',
  payment_dispute: 'Payment dispute',
  manager_request: 'Requested a manager',
};

function reasonLabel(reason: string): string {
  return REASON_LABELS[reason] || reason.replace(/_/g, ' ');
}

export const HumanRequired: React.FC = () => {
  // Escalation events are tagged with AI_module's product id, not this bot's
  // id, so the backend needs botId to resolve which of them are ours --
  // without it the queue showed every bot's escalations in every workspace.
  const { botId } = useParams<{ botId: string }>();
  const [escalations, setEscalations] = useState<EscalatedConversation[]>([]);
  const [isLoadingList, setIsLoadingList] = useState(false);

  const [selected, setSelected] = useState<EscalatedConversation | null>(null);
  const [messages, setMessages] = useState<BotMessage[]>([]);
  const [isLoadingTranscript, setIsLoadingTranscript] = useState(false);

  const [replyText, setReplyText] = useState('');
  const [isSending, setIsSending] = useState(false);
  const [isResuming, setIsResuming] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (botId) fetchEscalations();
  }, [botId]);

  useEffect(() => {
    scrollToBottom();
  }, [messages]);

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  };

  const fetchEscalations = async () => {
    if (!botId) return;
    setIsLoadingList(true);
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/escalation/active', {
        params: { bot_id: botId },
      });
      const list: EscalatedConversation[] = Array.isArray(response.data) ? response.data : [];
      setEscalations(list);
      // Keep the open conversation's own row in sync (e.g. reason/preview refresh)
      // without losing the currently selected conversation from view.
      if (selected) {
        const stillActive = list.find((e) => e.conversation_id === selected.conversation_id);
        if (stillActive) setSelected(stillActive);
      }
    } catch (error) {
      console.error('Failed to fetch escalations:', error);
      toast.error('Failed to load conversations needing a human');
    } finally {
      setIsLoadingList(false);
    }
  };

  const openConversation = async (escalation: EscalatedConversation) => {
    setSelected(escalation);
    setIsLoadingTranscript(true);
    try {
      const response = await axiosInstance.get(
        `/api/v1/engine-room/conversations/${escalation.conversation_id}`,
        { params: { bot_id: botId } }
      );
      setMessages(response.data?.messages || []);
    } catch (error) {
      console.error('Failed to load conversation transcript:', error);
      toast.error('Failed to load that conversation');
      setMessages([]);
    } finally {
      setIsLoadingTranscript(false);
    }
  };

  const handleSendReply = async () => {
    if (!replyText.trim() || !selected || isSending) return;

    const now = new Date().toISOString();
    const localMessage: BotMessage = {
      id: `local-agent-${Date.now()}`,
      conversation_id: selected.conversation_id,
      role: 'ASSISTANT',
      content: replyText,
      created_at: now,
    };
    setMessages((prev) => [...prev, localMessage]);
    const textToSend = replyText;
    setReplyText('');
    setIsSending(true);

    try {
      await axiosInstance.post(
        `/api/v1/engine-room/escalation/${selected.conversation_id}/message`,
        { message: textToSend }
      );
    } catch (error) {
      console.error('Failed to send message:', error);
      toast.error('Failed to send message to client');
      // Roll back the optimistic bubble so the UI doesn't claim it went out.
      setMessages((prev) => prev.filter((m) => m.id !== localMessage.id));
      setReplyText(textToSend);
    } finally {
      setIsSending(false);
    }
  };

  const handleKeyPress = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSendReply();
    }
  };

  const handleResumeBot = async () => {
    if (!selected || isResuming) return;
    setIsResuming(true);
    try {
      await axiosInstance.post('/api/v1/engine-room/escalation/handover-to-bot', {
        conversation_id: selected.conversation_id,
        resolved: true,
      });
      toast.success('Bot resumed — conversation removed from Human Required');
      setSelected(null);
      setMessages([]);
      fetchEscalations();
    } catch (error) {
      console.error('Failed to resume bot:', error);
      toast.error('Failed to hand the conversation back to the bot');
    } finally {
      setIsResuming(false);
    }
  };

  return (
    <div className="space-y-4 h-[calc(100vh-8rem)] flex flex-col">
      <div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Human Required</h1>
        <p className="mt-1 text-sm text-slate-500">
          Conversations the bot flagged for a human — refund/cancellation requests, frustrated
          clients, unresolved questions, and renegotiation attempts. Open one to read the full
          history and reply directly to the client.
        </p>
      </div>

      <div className="flex-1 flex gap-6 min-h-0">
        {/* Escalated conversations sidebar */}
        <div className="w-96 bg-white rounded-2xl shadow-soft border border-slate-200/70 flex flex-col overflow-hidden">
          <div className="p-4 border-b border-slate-100 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-amber-500" />
              <span className="text-sm font-semibold text-slate-900">
                {escalations.length} awaiting a human
              </span>
            </div>
            <button
              onClick={fetchEscalations}
              title="Refresh"
              className="p-2 rounded-xl border border-slate-200 hover:bg-slate-50 transition-colors"
            >
              <RefreshCw className={`w-4 h-4 text-slate-500 ${isLoadingList ? 'animate-spin' : ''}`} />
            </button>
          </div>

          <div className="flex-1 overflow-y-auto">
            {isLoadingList && escalations.length === 0 ? (
              <div className="flex items-center justify-center h-32">
                <RefreshCw className="w-6 h-6 text-primary-600 animate-spin" />
              </div>
            ) : escalations.length === 0 ? (
              <div className="text-center py-10 px-4">
                <CheckCircle2 className="w-12 h-12 text-emerald-300 mx-auto mb-4" />
                <p className="text-sm text-slate-500">Nothing needs a human right now</p>
                <p className="text-xs text-slate-400 mt-1">Escalated chats will show up here</p>
              </div>
            ) : (
              <div className="p-2 space-y-1.5">
                {escalations.map((esc) => (
                  <button
                    key={esc.escalation_id}
                    onClick={() => openConversation(esc)}
                    className={`w-full text-left px-4 py-3 rounded-xl transition-all ${
                      selected?.escalation_id === esc.escalation_id
                        ? 'bg-primary-50 border border-primary-100'
                        : 'hover:bg-slate-50 border border-transparent'
                    }`}
                  >
                    <div className="flex items-center justify-between mb-1 gap-2">
                      <span className="text-sm font-medium text-slate-900 truncate">
                        {esc.client_name || esc.client_phone || `Client ${(esc.client_id || esc.conversation_id).slice(0, 8)}`}
                      </span>
                      <span className="px-2 py-0.5 text-xs font-semibold rounded-full bg-amber-50 text-amber-700 flex-shrink-0">
                        {reasonLabel(esc.reason)}
                      </span>
                    </div>
                    {esc.last_message_preview && (
                      <p className="text-xs text-slate-500 truncate mb-1">{esc.last_message_preview}</p>
                    )}
                    <p className="text-xs text-slate-400 flex items-center gap-1">
                      <Clock className="w-3 h-3" />
                      {formatDistanceToNow(new Date(esc.escalated_at), { addSuffix: true })}
                    </p>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Chat pane */}
        <div className="flex-1 bg-white rounded-2xl shadow-soft border border-slate-200/70 flex flex-col overflow-hidden">
          {!selected ? (
            <div className="flex-1 flex flex-col items-center justify-center text-center px-6">
              <div className="w-16 h-16 rounded-2xl bg-amber-50 flex items-center justify-center mb-4">
                <AlertTriangle className="w-8 h-8 text-amber-500" />
              </div>
              <p className="text-lg font-medium text-slate-900 mb-2">Select a conversation</p>
              <p className="text-sm text-slate-500 max-w-md">
                Pick one from the left to read the full history and reply directly to the client.
              </p>
            </div>
          ) : (
            <>
              <div className="px-6 py-4 border-b border-slate-100 flex items-center justify-between gap-4">
                <div className="flex items-center space-x-3 min-w-0">
                  <div className="w-10 h-10 bg-amber-100 rounded-full flex items-center justify-center flex-shrink-0">
                    <AlertTriangle className="w-5 h-5 text-amber-600" />
                  </div>
                  <div className="min-w-0">
                    <h3 className="text-base font-semibold text-slate-900 truncate">
                      {selected.client_name || selected.client_phone || `Client ${(selected.client_id || selected.conversation_id).slice(0, 8)}`}
                    </h3>
                    <p className="text-sm text-slate-500 truncate">
                      {reasonLabel(selected.reason)}
                      {selected.trigger_text && ` — "${selected.trigger_text}"`}
                    </p>
                  </div>
                </div>
                <button
                  onClick={handleResumeBot}
                  disabled={isResuming}
                  className="flex-shrink-0 px-4 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all text-sm disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {isResuming ? 'Resuming…' : 'Resume Bot'}
                </button>
              </div>

              <div className="flex-1 overflow-y-auto p-6 space-y-4">
                {isLoadingTranscript ? (
                  <div className="flex items-center justify-center h-full">
                    <RefreshCw className="w-6 h-6 text-primary-600 animate-spin" />
                  </div>
                ) : (
                  messages.map((message) => {
                    const isUser = message.role?.toLowerCase() === 'user';
                    return (
                      <div key={message.id} className={`flex ${isUser ? 'justify-start' : 'justify-end'}`}>
                        <div
                          className={`flex items-start space-x-3 max-w-2xl ${
                            !isUser ? 'flex-row-reverse space-x-reverse' : ''
                          }`}
                        >
                          <div
                            className={`flex-shrink-0 w-8 h-8 rounded-full flex items-center justify-center ${
                              isUser ? 'bg-slate-100' : 'bg-gradient-brand'
                            }`}
                          >
                            {isUser ? <User className="w-5 h-5 text-slate-600" /> : <Bot className="w-5 h-5 text-white" />}
                          </div>
                          <div
                            className={`px-4 py-3 rounded-2xl ${
                              isUser ? 'bg-slate-100 text-slate-900' : 'bg-gradient-brand text-white'
                            }`}
                          >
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
                <div ref={messagesEndRef} />
              </div>

              <div className="px-6 py-4 border-t border-slate-100">
                <div className="flex items-end space-x-3">
                  <textarea
                    value={replyText}
                    onChange={(e) => setReplyText(e.target.value)}
                    onKeyPress={handleKeyPress}
                    placeholder="Type a message to send directly to the client…"
                    rows={1}
                    className="flex-1 px-4 py-3 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 focus:border-transparent outline-none resize-none transition"
                    style={{ minHeight: '52px', maxHeight: '200px' }}
                  />
                  <button
                    onClick={handleSendReply}
                    disabled={!replyText.trim() || isSending}
                    className="px-6 py-3 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all disabled:opacity-50 disabled:cursor-not-allowed flex items-center"
                  >
                    {isSending ? (
                      <RefreshCw className="w-5 h-5 animate-spin" />
                    ) : (
                      <>
                        <Send className="w-5 h-5 mr-2" />
                        Send
                      </>
                    )}
                  </button>
                </div>
                <p className="text-xs text-slate-400 mt-2">
                  Press Enter to send, Shift + Enter for new line. This goes straight to the
                  client — the bot stays silent on this conversation until you click Resume Bot.
                </p>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
