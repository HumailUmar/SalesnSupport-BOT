import React, { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { AI_MODULE_URL } from '@/lib/axios';
import { EngineBot, BotMessage } from '@/types';
import { Bot as BotIcon, Send, User, Loader2, Plus, Cpu, Paperclip, Shuffle, X, FileText } from 'lucide-react';
import { format } from 'date-fns';
import toast from 'react-hot-toast';

/** A fresh client identity for a brand-new test conversation, shaped like a
 * UAE mobile number rather than an opaque UUID -- AI_module derives the
 * client's pricing region (UAE vs International) by parsing the visitor
 * token AS a phone number, so a random UUID would never match either and
 * always fell through to whatever the default region is. Mirrors the demo
 * script's own `_fresh_client_phone()`: "+9715" + 8 random digits. */
function randomVisitorPhone(): string {
  const digits = Math.floor(Math.random() * 1e8)
    .toString()
    .padStart(8, '0');
  return `+9715${digits}`;
}

/** File types the widget's upload endpoint accepts (TRD §4.5 File & Image
 * Reading) -- kept in step with the demo script's own `UPLOAD_TYPES`. */
const UPLOAD_ACCEPT = '.pdf,.docx,.txt,.md,.csv,.jpg,.jpeg,.png';

/** Streams AI_module's widget SSE reply -- identical wire format to
 * BotChat.tsx's streamBotChat, duplicated here rather than shared since this
 * panel's lifecycle (mount/unmount with the workspace layout) and UI are
 * different enough that sharing state would be awkward. */
async function streamBotChat(
  customerId: string,
  message: string,
  conversationId: string | null,
  visitorToken: string,
  onToken: (text: string) => void
): Promise<{ conversationId: string; messageId: string }> {
  const response = await fetch(`${AI_MODULE_URL}/api/widget/${customerId}/chat/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message,
      conversationId: conversationId || undefined,
      visitorToken,
    }),
  });

  if (!response.ok || !response.body) {
    throw new Error(`Bot chat stream failed with status ${response.status}`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let result: { conversationId: string; messageId: string } | null = null;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const frames = buffer.split('\n\n');
    buffer = frames.pop() || '';

    for (const frame of frames) {
      const line = frame.trim();
      if (!line.startsWith('data:')) continue;
      const jsonStr = line.slice(5).trim();
      if (!jsonStr) continue;

      let event: any;
      try {
        event = JSON.parse(jsonStr);
      } catch {
        continue;
      }

      if (event.type === 'token' && event.content) {
        onToken(event.content);
      } else if (event.type === 'error') {
        throw new Error(event.message || 'The bot returned an error');
      } else if (event.type === 'done') {
        result = { conversationId: event.conversationId, messageId: event.messageId };
      }
    }
  }

  if (!result) {
    throw new Error('Bot chat stream ended without a completion event');
  }
  return result;
}

/** POSTs every picked file in ONE request (a repeated `file` field) to the
 * widget upload endpoint -- the server treats them as a single turn, same
 * reasoning as the demo script's `_upload_widget_files`: one enquiry is
 * routinely split across a brief, a screenshot, and an attachment, and
 * uploading them separately would produce three replies to one question.
 * Unlike the streamed chat call, this endpoint answers with one plain JSON
 * response once every file has been read (a vision call per image), not
 * token-by-token. */
async function uploadWidgetFiles(
  customerId: string,
  files: File[],
  caption: string,
  conversationId: string | null,
  visitorToken: string
): Promise<{ conversationId: string; response: string }> {
  const formData = new FormData();
  files.forEach((file) => formData.append('file', file));
  formData.append('visitorToken', visitorToken);
  if (conversationId) formData.append('conversationId', conversationId);
  if (caption) formData.append('content', caption);

  const response = await fetch(`${AI_MODULE_URL}/api/widget/${customerId}/upload`, {
    method: 'POST',
    body: formData,
  });

  if (!response.ok) {
    throw new Error(`Bot upload failed with status ${response.status}`);
  }
  return response.json();
}

/** Matches a bare URL inside reply text. Trailing sentence punctuation is
 * deliberately excluded from the match so "pay here: https://x.co/y." doesn't
 * swallow the full stop into the link. */
const URL_PATTERN = /((?:https?:\/\/|www\.)[^\s<]*[^\s<.,:;!?"')\]}])/gi;

/** Bot replies carry bare URLs -- payment links above all, which AI_module
 * sends as a raw Stripe/Meezan URL -- and this app has no markdown renderer
 * to turn them into anchors. Split the text on URL boundaries and wrap only
 * those runs; every other run stays a plain string, so nothing in a message
 * can inject markup. `String.split` with a single capturing group puts the
 * captured URLs at the odd indices. */
function renderWithLinks(text: string, isUser: boolean): React.ReactNode {
  return text.split(URL_PATTERN).map((part, i) =>
    i % 2 === 1 ? (
      <a
        key={i}
        href={part.startsWith('www.') ? `https://${part}` : part}
        target="_blank"
        rel="noopener noreferrer"
        className={`underline underline-offset-2 break-all transition-colors ${
          isUser ? 'text-white hover:text-primary-100' : 'text-primary-600 hover:text-primary-700'
        }`}
      >
        {part}
      </a>
    ) : (
      part
    )
  );
}

interface TestChatPanelProps {
  bot: EngineBot | null;
}

export const TestChatPanel: React.FC<TestChatPanelProps> = ({ bot }) => {
  const { botId } = useParams<{ botId: string }>();
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<BotMessage[]>([]);
  const [inputMessage, setInputMessage] = useState('');
  const [isSending, setIsSending] = useState(false);
  const [visitorToken, setVisitorToken] = useState(randomVisitorPhone);
  const [pendingFiles, setPendingFiles] = useState<File[]>([]);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const customerId = bot?.ai_customer_config_id || null;
  // The visitor identity is only ever chosen before the first message of a
  // conversation -- same rule the demo script follows ("an OPEN conversation
  // owns its client"). Once a reply has come back, editing it further would
  // silently start talking to AI_module as a different client mid-thread.
  const canEditVisitor = !conversationId && messages.length === 0;

  useEffect(() => {
    // Switching bots (or the bot's linked persona changing) starts a fresh test conversation.
    setConversationId(null);
    setMessages([]);
    setPendingFiles([]);
    setVisitorToken(randomVisitorPhone());
  }, [botId, customerId]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  const startNewConversation = () => {
    setConversationId(null);
    setMessages([]);
    setPendingFiles([]);
    setVisitorToken(randomVisitorPhone());
  };

  const handleFilesSelected = (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files || []);
    if (picked.length) setPendingFiles((prev) => [...prev, ...picked]);
    e.target.value = '';
  };

  const removePendingFile = (index: number) => {
    setPendingFiles((prev) => prev.filter((_, i) => i !== index));
  };

  const handleSendMessage = async () => {
    if (!customerId || isSending) return;
    if (pendingFiles.length > 0) {
      await sendFiles();
      return;
    }
    if (!inputMessage.trim()) return;

    const now = new Date().toISOString();
    const userMessage: BotMessage = {
      id: `local-user-${Date.now()}`,
      conversation_id: conversationId || 'pending',
      role: 'USER',
      content: inputMessage,
      created_at: now,
    };
    const assistantLocalId = `local-assistant-${Date.now()}`;
    const assistantMessage: BotMessage = {
      id: assistantLocalId,
      conversation_id: conversationId || 'pending',
      role: 'ASSISTANT',
      content: '',
      created_at: now,
    };

    setMessages((prev) => [...prev, userMessage, assistantMessage]);
    const messageToSend = inputMessage;
    setInputMessage('');
    setIsSending(true);

    try {
      const result = await streamBotChat(customerId, messageToSend, conversationId, visitorToken, (chunk) => {
        setMessages((prev) =>
          prev.map((m) => (m.id === assistantLocalId ? { ...m, content: m.content + chunk } : m))
        );
      });
      if (!conversationId && result.conversationId) {
        setConversationId(result.conversationId);
      }
    } catch (error) {
      console.error('Failed to send message:', error);
      toast.error('Failed to get a response from the bot');
    } finally {
      setIsSending(false);
    }
  };

  /**
 * True when a bot message says a payment link is coming but carries no URL.
 *
 * The bot sometimes emits "Here's your payment link:" and then nothing — the
 * client is ready to pay and has no way to. Rendering that as a completed reply
 * hides the failure; treating it as "still working" at least shows the message
 * is unfinished, and the real link usually follows on the next turn.
 *
 * Deliberately narrow: it only fires when a link is explicitly promised AND no
 * `http(s)://` appears anywhere in the message, so ordinary replies are never
 * mistaken for incomplete ones.
 */
const promisesLinkWithoutUrl = (content: string): boolean => {
  if (!content) return false;
  const promisesLink = /payment link\s*:?\s*$|payment link\s*:\s*$|here'?s your (secure )?payment link/i.test(
    content.trim()
  );
  const hasUrl = /https?:\/\/\S+/i.test(content);
  return promisesLink && !hasUrl;
};

/** Every file picked in this turn goes up together, same as a text
   * message would, with the client's typed caption (if any) riding along. */
  const sendFiles = async () => {
    if (!customerId) return;
    const files = pendingFiles;
    const caption = inputMessage.trim();
    const now = new Date().toISOString();

    const fileNames = files.map((f) => `📎 **${f.name}**`).join('  \n');
    const userMessage: BotMessage = {
      id: `local-user-${Date.now()}`,
      conversation_id: conversationId || 'pending',
      role: 'USER',
      content: caption ? `${fileNames}\n\n${caption}` : fileNames,
      created_at: now,
    };
    const assistantLocalId = `local-assistant-${Date.now()}`;
    const assistantMessage: BotMessage = {
      id: assistantLocalId,
      conversation_id: conversationId || 'pending',
      role: 'ASSISTANT',
      content: '',
      created_at: now,
    };

    setMessages((prev) => [...prev, userMessage, assistantMessage]);
    setInputMessage('');
    setPendingFiles([]);
    setIsSending(true);

    try {
      const result = await uploadWidgetFiles(customerId, files, caption, conversationId, visitorToken);
      if (!conversationId && result.conversationId) {
        setConversationId(result.conversationId);
      }
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantLocalId ? { ...m, content: result.response || '(empty reply)' } : m
        )
      );
    } catch (error) {
      console.error('Failed to upload files:', error);
      toast.error('Failed to send the file(s) to the bot');
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantLocalId ? { ...m, content: '⚠️ Upload failed — please try again.' } : m
        )
      );
    } finally {
      setIsSending(false);
    }
  };

  const handleKeyPress = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSendMessage();
    }
  };

  if (!customerId) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center p-6 text-center">
        <div className="w-12 h-12 rounded-2xl bg-primary-50 flex items-center justify-center mb-3">
          <Cpu className="w-6 h-6 text-primary-500" />
        </div>
        <p className="text-sm font-medium text-slate-900 mb-1">Set up a persona to test this bot</p>
        <p className="text-xs text-slate-500 mb-4">
          This bot has no persona/LLM config linked yet — test chat needs one to talk to.
        </p>
        <Link
          to={`/bots/${botId}/persona`}
          className="text-sm font-medium text-primary-600 hover:text-primary-700 transition-colors"
        >
          Go to Persona setup →
        </Link>
      </div>
    );
  }

  return (
    <div className="flex-1 flex flex-col min-h-0">
      <div className="px-4 py-3 border-b border-slate-100 flex items-center justify-between">
        <div className="flex items-center gap-2 min-w-0">
          <div className="w-8 h-8 bg-gradient-brand rounded-full flex items-center justify-center shadow-soft flex-shrink-0">
            <BotIcon className="w-4 h-4 text-white" />
          </div>
          <div className="min-w-0">
            <p className="text-sm font-semibold text-slate-900 truncate">Test Bot</p>
            <p className="text-xs text-slate-500 truncate">
              {conversationId ? `Conversation ${conversationId.slice(0, 8)}…` : 'New conversation'}
            </p>
          </div>
        </div>
        <button
          onClick={startNewConversation}
          title="Start a new test conversation"
          className="p-2 rounded-lg border border-slate-200 hover:bg-slate-50 transition-colors flex-shrink-0"
        >
          <Plus className="w-4 h-4 text-slate-500" />
        </button>
      </div>

      <div className="px-4 py-2 border-b border-slate-100 flex items-center gap-2">
        <span className="text-xs text-slate-400 flex-shrink-0">Visitor:</span>
        {canEditVisitor ? (
          <>
            <input
              value={visitorToken}
              onChange={(e) => setVisitorToken(e.target.value)}
              placeholder="+971501234567"
              className="flex-1 min-w-0 px-2 py-1 bg-slate-50 border border-slate-200 rounded-lg text-xs font-mono focus:ring-2 focus:ring-primary-500 focus:border-transparent outline-none transition"
            />
            <button
              onClick={() => setVisitorToken(randomVisitorPhone())}
              title="Generate a new random number"
              className="p-1.5 rounded-lg border border-slate-200 hover:bg-slate-50 transition-colors flex-shrink-0"
            >
              <Shuffle className="w-3.5 h-3.5 text-slate-500" />
            </button>
          </>
        ) : (
          <span className="text-xs font-mono text-slate-600 truncate">{visitorToken}</span>
        )}
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-3">
        {messages.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-full text-center px-4">
            <div className="w-12 h-12 rounded-2xl bg-primary-50 flex items-center justify-center mb-3">
              <BotIcon className="w-6 h-6 text-primary-500" />
            </div>
            <p className="text-sm font-medium text-slate-900 mb-1">Try it out</p>
            <p className="text-xs text-slate-500">
              Message this bot the way a real customer would, using whatever you've configured so far.
              Edit the visitor number above to test a specific region, or shuffle for a fresh client.
            </p>
          </div>
        ) : (
          messages.map((message, index) => {
            const isUser = message.role?.toLowerCase() === 'user';
            const isLast = index === messages.length - 1;
            // Nothing streamed back yet — the bubble is pure typing dots.
            const isTypingPlaceholder = !isUser && !message.content && isSending;
            // The bot promised a payment link but no URL arrived with it. Keep
            // showing activity rather than rendering "here's your payment link:"
            // followed by nothing, which reads as a finished — and broken — reply.
            const awaitingLink = !isUser && promisesLinkWithoutUrl(message.content);
            // Tokens have started but the stream is still open. Happens while the
            // bot runs a pricing lookup mid-reply, which can take several seconds;
            // without this the last bubble just sits there looking finished and
            // the tester assumes the bot has hung.
            const isStillStreaming =
              !isUser && !!message.content && isLast && (isSending || awaitingLink);
            return (
              <div key={message.id} className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}>
                <div
                  className={`flex items-start gap-2 max-w-[85%] ${isUser ? 'flex-row-reverse' : ''}`}
                >
                  <div
                    className={`flex-shrink-0 w-6 h-6 rounded-full flex items-center justify-center ${
                      isUser ? 'bg-gradient-brand' : 'bg-slate-100'
                    }`}
                  >
                    {isUser ? <User className="w-3.5 h-3.5 text-white" /> : <BotIcon className="w-3.5 h-3.5 text-slate-600" />}
                  </div>
                  <div
                    className={`px-3 py-2 rounded-2xl text-sm ${
                      isUser ? 'bg-gradient-brand text-white' : 'bg-slate-100 text-slate-900'
                    }`}
                  >
                    {isTypingPlaceholder ? (
                      <div className="flex items-center gap-1.5 py-0.5" aria-label="Bot is typing">
                        <span className="typing-dot" />
                        <span className="typing-dot" />
                        <span className="typing-dot" />
                      </div>
                    ) : (
                      <>
                        <p className="whitespace-pre-wrap break-words">
                          {renderWithLinks(message.content, isUser)}
                          {isStillStreaming && (
                            <span
                              className="inline-flex items-center gap-1 ml-1.5 align-middle"
                              aria-label="Bot is still typing"
                            >
                              <span className="typing-dot" />
                              <span className="typing-dot" />
                              <span className="typing-dot" />
                            </span>
                          )}
                        </p>
                        <p className={`text-[10px] mt-1 ${isUser ? 'text-primary-100' : 'text-slate-400'}`}>
                          {format(new Date(message.created_at), 'HH:mm')}
                        </p>
                      </>
                    )}
                  </div>
                </div>
              </div>
            );
          })
        )}
        <div ref={messagesEndRef} />
      </div>

      <div className="p-3 border-t border-slate-100">
        {pendingFiles.length > 0 && (
          <div className="flex flex-wrap gap-1.5 mb-2">
            {pendingFiles.map((file, i) => (
              <span
                key={`${file.name}-${i}`}
                className="flex items-center gap-1 pl-2 pr-1 py-1 bg-slate-100 rounded-lg text-xs text-slate-700"
              >
                <FileText className="w-3 h-3 text-slate-400 flex-shrink-0" />
                <span className="truncate max-w-[120px]">{file.name}</span>
                <button
                  onClick={() => removePendingFile(i)}
                  className="p-0.5 rounded hover:bg-slate-200 transition-colors flex-shrink-0"
                >
                  <X className="w-3 h-3 text-slate-500" />
                </button>
              </span>
            ))}
          </div>
        )}
        <div className="flex items-end gap-2">
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept={UPLOAD_ACCEPT}
            onChange={handleFilesSelected}
            className="hidden"
          />
          <button
            onClick={() => fileInputRef.current?.click()}
            disabled={isSending}
            title="Attach a file (PDF, DOCX, TXT, MD, CSV, JPG, PNG)"
            className="p-2.5 rounded-xl border border-slate-200 hover:bg-slate-50 transition-colors disabled:opacity-50 disabled:cursor-not-allowed flex-shrink-0"
          >
            <Paperclip className="w-4 h-4 text-slate-500" />
          </button>
          <textarea
            value={inputMessage}
            onChange={(e) => setInputMessage(e.target.value)}
            onKeyPress={handleKeyPress}
            placeholder={pendingFiles.length > 0 ? 'Add a caption (optional)…' : 'Message this bot…'}
            rows={1}
            className="flex-1 px-3 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 focus:border-transparent outline-none resize-none transition text-sm"
            style={{ minHeight: '42px', maxHeight: '140px' }}
          />
          <button
            onClick={handleSendMessage}
            disabled={(!inputMessage.trim() && pendingFiles.length === 0) || isSending}
            className="p-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all disabled:opacity-50 disabled:cursor-not-allowed flex-shrink-0"
          >
            {isSending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
          </button>
        </div>
      </div>
    </div>
  );
};
