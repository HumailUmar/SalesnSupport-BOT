import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Outlet, Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { EngineBot } from '@/types';
import { TestChatPanel } from './TestChatPanel';
import {
  LayoutDashboard,
  DollarSign,
  Users,
  AlertTriangle,
  Settings,
  ArrowLeft,
  Menu,
  X,
  ScrollText,
  FileText,
  Calendar,
  BookOpen,
  Cpu,
  MessagesSquare,
  History,
  PanelRightClose,
  PanelRightOpen,
} from 'lucide-react';
import clsx from 'clsx';

// Two labelled groups. Sales carries setup and day-to-day sales operation;
// Support carries the support-mode surfaces (Question Bank, CRM).
// Negotiations / Payments / Instalments / Automation are activity history, not
// configuration — they moved into the single "Logs" page as sections.
const navigationSections = [
  {
    label: 'Sales',
    items: [
      { name: 'Dashboard', href: '', icon: LayoutDashboard, end: true },
      { name: 'Persona', href: 'persona', icon: Cpu },
      { name: 'Pricing', href: 'pricing', icon: DollarSign },
      { name: 'Instalment Manager', href: 'instalment-manager', icon: Calendar },
      { name: 'Negotiation Stages', href: 'negotiation-stages', icon: ScrollText },
      { name: 'Full Script', href: 'full-script', icon: FileText },
      { name: 'AI Conversations', href: 'ai-conversations', icon: MessagesSquare },
      { name: 'Human Required', href: 'human-required', icon: AlertTriangle },
      { name: 'Logs', href: 'logs', icon: History },
      { name: 'Settings', href: 'settings', icon: Settings },
    ],
  },
  {
    label: 'Support',
    items: [
      { name: 'Question Bank', href: 'question-bank', icon: BookOpen },
      { name: 'CRM', href: 'crm', icon: Users },
    ],
  },
];

// Flat list retained for the places that look an item up by path (the header
// title). Old routes (/payments, /negotiations, …) still exist for deep links;
// they just have no sidebar entry any more.
const navigation = navigationSections.flatMap((section) => section.items);

const CHAT_MIN_WIDTH = 320;
const CHAT_DEFAULT_WIDTH = 380;
/** Narrowest the page content may be squeezed to while dragging the test
 * chat wider. Every workspace page is responsive, so this only exists to
 * stop the content column being dragged away to nothing entirely. */
const MAIN_MIN_WIDTH = 320;
const CHAT_WIDTH_STORAGE_KEY = 'botWorkspace.testChatWidth';
/** How far one arrow-key press moves the divider. */
const CHAT_RESIZE_STEP = 24;

function readStoredChatWidth(): number {
  const stored = Number(localStorage.getItem(CHAT_WIDTH_STORAGE_KEY));
  return Number.isFinite(stored) && stored > 0 ? stored : CHAT_DEFAULT_WIDTH;
}

export const BotWorkspaceLayout: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [chatOpen, setChatOpen] = useState(true);
  const [bot, setBot] = useState<EngineBot | null>(null);
  const [chatWidth, setChatWidth] = useState(readStoredChatWidth);
  const [isResizing, setIsResizing] = useState(false);
  const workspaceRowRef = useRef<HTMLDivElement>(null);
  const location = useLocation();
  const navigate = useNavigate();

  useEffect(() => {
    if (!botId) return;
    axiosInstance
      .get(`/api/v1/engine-room/bots/${botId}`)
      .then((res) => setBot(res.data))
      .catch(() => navigate('/bots'));
  }, [botId, navigate]);

  // Measured off the real row rather than the viewport, so the fixed
  // sidebar -- which only takes space from `lg` up -- is already accounted
  // for without this having to know the breakpoint.
  const clampChatWidth = useCallback((width: number) => {
    const rowWidth = workspaceRowRef.current?.clientWidth ?? window.innerWidth;
    const max = Math.max(CHAT_MIN_WIDTH, rowWidth - MAIN_MIN_WIDTH);
    return Math.min(Math.max(Math.round(width), CHAT_MIN_WIDTH), max);
  }, []);

  const commitChatWidth = useCallback((width: number) => {
    const next = clampChatWidth(width);
    setChatWidth(next);
    localStorage.setItem(CHAT_WIDTH_STORAGE_KEY, String(next));
    return next;
  }, [clampChatWidth]);

  // A width stored on a wide monitor would overflow a narrower one, so
  // re-clamp whenever the space available actually changes (and once on
  // open, since the row has no measurable width until then).
  useEffect(() => {
    if (!chatOpen) return;
    setChatWidth((current) => clampChatWidth(current));
    const onResize = () => setChatWidth((current) => clampChatWidth(current));
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [chatOpen, clampChatWidth]);

  const handleResizePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    setIsResizing(true);
  };

  const handleResizePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isResizing) return;
    // The panel is flush against the row's right edge, so its width is
    // simply how far the pointer sits from that edge.
    const right = workspaceRowRef.current?.getBoundingClientRect().right ?? window.innerWidth;
    setChatWidth(clampChatWidth(right - e.clientX));
  };

  const handleResizeEnd = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isResizing) return;
    setIsResizing(false);
    e.currentTarget.releasePointerCapture(e.pointerId);
    commitChatWidth(chatWidth);
  };

  const handleResizeKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    // Dragging the divider left widens the panel, so ArrowLeft does too.
    commitChatWidth(chatWidth + (e.key === 'ArrowLeft' ? CHAT_RESIZE_STEP : -CHAT_RESIZE_STEP));
  };

  const currentPath = location.pathname.split(`/bots/${botId}/`)[1] || '';

  return (
    <div className="h-screen overflow-hidden bg-[#f8f8fc] flex">
      {/* Mobile sidebar backdrop */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 bg-slate-900/60 backdrop-blur-sm z-20 lg:hidden"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      {/* Sidebar */}
      <aside
        className={clsx(
          'fixed inset-y-0 left-0 z-30 w-64 bg-[#211a3e] transform transition-transform duration-300 ease-in-out lg:translate-x-0 lg:sticky lg:top-0 lg:h-screen flex-shrink-0',
          sidebarOpen ? 'translate-x-0' : '-translate-x-full'
        )}
      >
        <div className="flex flex-col h-full">
          <div className="flex items-center justify-between h-16 px-4 border-b border-white/10">
            <Link
              to="/bots"
              className="flex items-center space-x-2 text-slate-300 hover:text-white transition-colors min-w-0"
            >
              <ArrowLeft className="w-4 h-4 flex-shrink-0" />
              <span className="text-sm font-medium truncate">{bot?.name || 'Loading…'}</span>
            </Link>
            <button
              onClick={() => setSidebarOpen(false)}
              className="lg:hidden text-slate-400 hover:text-white transition-colors flex-shrink-0"
            >
              <X className="w-6 h-6" />
            </button>
          </div>

          <nav className="flex-1 px-3 py-6 space-y-1 overflow-y-auto">
            {navigationSections.map((section) => (
              <div key={section.label}>
                <p className="px-3 pt-4 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  {section.label}
                </p>
                {section.items.map((item) => {
                  const isActive = item.end ? currentPath === '' : currentPath.startsWith(item.href);
                  return (
                    <Link
                      key={item.name}
                      to={`/bots/${botId}/${item.href}`}
                      onClick={() => setSidebarOpen(false)}
                      className={clsx(
                        'group flex items-center px-3 py-2.5 text-sm font-medium rounded-xl transition-all duration-150',
                        isActive
                          ? 'bg-gradient-brand text-white shadow-elevated'
                          : 'text-slate-300 hover:bg-white/5 hover:text-white'
                      )}
                    >
                      <item.icon
                        className={clsx(
                          'w-[18px] h-[18px] mr-3 transition-colors',
                          isActive ? 'text-white' : 'text-slate-400 group-hover:text-white'
                        )}
                      />
                      {item.name}
                    </Link>
                  );
                })}
              </div>
            ))}
          </nav>
        </div>
      </aside>

      {/* Main content + test chat panel */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="sticky top-0 z-10 bg-white/80 backdrop-blur-md border-b border-slate-200/70">
          <div className="flex items-center justify-between h-16 px-4 sm:px-6 lg:px-8">
            <button
              onClick={() => setSidebarOpen(true)}
              className="lg:hidden text-slate-500 hover:text-slate-700"
            >
              <Menu className="w-6 h-6" />
            </button>
            <div className="flex-1 flex items-center gap-3">
              <span className="hidden sm:block w-1 h-6 rounded-full bg-gradient-brand" />
              <h1 className="text-xl font-semibold text-slate-900 tracking-tight">
                {navigation.find((item) => (item.end ? currentPath === '' : currentPath.startsWith(item.href)))
                  ?.name || 'Dashboard'}
              </h1>
            </div>
            <button
              onClick={() => setChatOpen((v) => !v)}
              className="flex items-center gap-2 px-3 py-2 text-sm font-medium text-slate-600 hover:text-slate-900 rounded-lg hover:bg-slate-100 transition-colors"
              title={chatOpen ? 'Hide test chat' : 'Show test chat'}
            >
              {chatOpen ? <PanelRightClose className="w-4 h-4" /> : <PanelRightOpen className="w-4 h-4" />}
              <span className="hidden sm:inline">Test Bot</span>
            </button>
          </div>
        </header>

        <div
          ref={workspaceRowRef}
          className={clsx('flex-1 flex min-h-0', isResizing && 'select-none cursor-col-resize')}
        >
          <main className="flex-1 min-w-0 p-4 sm:p-6 lg:p-8 animate-fadeIn overflow-y-auto">
            {botId && <Outlet />}
          </main>

          {chatOpen && (
            <>
              {/* Doubles as the panel's left border and its drag handle --
                  widening the chat just reflows the page content, which is
                  responsive all the way down to MAIN_MIN_WIDTH. */}
              <div
                role="separator"
                aria-orientation="vertical"
                aria-label="Resize test chat panel"
                tabIndex={0}
                onPointerDown={handleResizePointerDown}
                onPointerMove={handleResizePointerMove}
                onPointerUp={handleResizeEnd}
                onPointerCancel={handleResizeEnd}
                onKeyDown={handleResizeKeyDown}
                onDoubleClick={() => commitChatWidth(CHAT_DEFAULT_WIDTH)}
                title="Drag to resize — double-click to reset"
                className={clsx(
                  'hidden md:block w-1.5 flex-shrink-0 cursor-col-resize transition-colors',
                  'focus:outline-none focus-visible:bg-primary-500',
                  isResizing ? 'bg-primary-500' : 'bg-slate-200/70 hover:bg-primary-400'
                )}
              />
              <div
                className="hidden md:flex flex-shrink-0 bg-white"
                style={{ width: `${chatWidth}px` }}
              >
                <TestChatPanel bot={bot} />
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
