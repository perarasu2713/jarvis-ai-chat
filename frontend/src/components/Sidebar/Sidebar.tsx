import { useState } from 'react';
import { useAuth } from '../../lib/auth';
import { useNavigate, useLocation } from 'react-router';
import {
  MessageSquare,
  SquarePen,
  BarChart3,
  Settings,
  Search,
  PanelLeftClose,
  PanelLeft,
  Rocket,
  Bot,
  Sun,
  Moon,
  Monitor,
  ScrollText,
  Database,
} from 'lucide-react';
import { ConversationList } from './ConversationList';
import { AccountMenu } from './AccountMenu';
import { Halo } from '../ui/Halo';
import { useAppStore } from '../../lib/store';

export function Sidebar() {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchQuery, setSearchQuery] = useState('');

  const sidebarOpen = useAppStore((s) => s.sidebarOpen);
  const toggleSidebar = useAppStore((s) => s.toggleSidebar);
  const createConversation = useAppStore((s) => s.createConversation);
  const selectedModel = useAppStore((s) => s.selectedModel);
  const streaming = useAppStore((s) => s.streamState.isStreaming);

  const settings = useAppStore((s) => s.settings);
  const updateSettings = useAppStore((s) => s.updateSettings);

  const ThemeIcon = settings.theme === 'light' ? Sun : settings.theme === 'dark' ? Moon : Monitor;
  const nextTheme = settings.theme === 'light' ? 'dark' : settings.theme === 'dark' ? 'system' : 'light';

  const messages = useAppStore((s) => s.messages);
  const handleNewChat = () => {
    // Don't create a new chat if the current one is empty
    if (messages.length === 0) {
      navigate('/');
      return;
    }
    createConversation(selectedModel);
    navigate('/');
  };

  // Only the owner sees the admin pages; other accounts use the chat.
  const isOwner = useAuth((s) => s.user?.is_owner ?? true);
  const navItems = [
    { path: '/', icon: MessageSquare, label: 'Chat' },
    ...(isOwner
      ? [
          { path: '/dashboard', icon: BarChart3, label: 'Dashboard' },
          { path: '/data-sources', icon: Database, label: 'Data Sources' },
          { path: '/agents', icon: Bot, label: 'Agents' },
          { path: '/logs', icon: ScrollText, label: 'Logs' },
          { path: '/settings', icon: Settings, label: 'Settings' },
          { path: '/get-started', icon: Rocket, label: 'Get Started' },
        ]
      : []),
  ];

  return (
    <>
      {/* Open button when the sidebar is closed */}
      {!sidebarOpen && (
        <button
          onClick={toggleSidebar}
          className="icon-btn fixed top-3 left-3 z-30"
          style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}
          title="Open sidebar"
          aria-label="Open sidebar"
        >
          <PanelLeft size={17} />
        </button>
      )}

      <aside
        className={`
          flex flex-col h-full shrink-0 transition-all duration-200 ease-in-out overflow-hidden
          fixed md:relative z-30
          ${sidebarOpen ? 'w-[268px]' : 'w-0'}
        `}
        style={{
          background: 'var(--color-sidebar)',
          borderRight: sidebarOpen ? '1px solid var(--color-border-subtle)' : 'none',
        }}
        aria-label="Sidebar"
      >
        <div className="flex flex-col h-full w-[268px]">
          {/* Brand */}
          <div className="flex items-center justify-between pl-4 pr-2 pt-3.5 pb-3">
            <button
              onClick={() => navigate('/')}
              className="flex items-center gap-2.5 cursor-pointer"
              title="OpenJarvis"
            >
              <Halo size={22} active={streaming} title="Jarvis" />
              <span
                className="text-[17px] font-semibold"
                style={{ color: 'var(--color-text)', letterSpacing: '-0.025em' }}
              >
                Jarvis
              </span>
            </button>
            <button
              onClick={toggleSidebar}
              className="icon-btn"
              title="Close sidebar"
              aria-label="Close sidebar"
            >
              <PanelLeftClose size={17} />
            </button>
          </div>

          {/* New chat */}
          <div className="px-3 mb-2">
            <button
              onClick={handleNewChat}
              className="w-full flex items-center gap-2.5 px-3 h-10 rounded-xl text-sm font-medium cursor-pointer transition-colors"
              style={{
                background: 'var(--color-surface)',
                color: 'var(--color-text)',
                border: '1px solid var(--color-border)',
                boxShadow: 'var(--shadow-sm)',
              }}
              onMouseEnter={(e) => (e.currentTarget.style.borderColor = 'color-mix(in srgb, var(--color-accent) 40%, var(--color-border))')}
              onMouseLeave={(e) => (e.currentTarget.style.borderColor = 'var(--color-border)')}
            >
              <SquarePen size={16} />
              New chat
            </button>
          </div>

          {/* Search */}
          <div className="px-3 mb-1">
            <label
              className="flex items-center gap-2 px-3 h-9 rounded-xl text-sm"
              style={{ background: 'var(--color-bg-secondary)' }}
            >
              <Search size={14} style={{ color: 'var(--color-text-tertiary)' }} />
              <input
                type="text"
                placeholder="Search chats"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="flex-1 bg-transparent outline-none text-sm min-w-0"
                style={{ color: 'var(--color-text)' }}
                aria-label="Search chats"
              />
            </label>
          </div>

          {/* Conversation list */}
          <div className="flex-1 overflow-y-auto px-2">
            <ConversationList searchQuery={searchQuery} />
          </div>

          {/* Pages */}
          <nav
            className="px-2 pt-2 pb-1 flex flex-col gap-0.5"
            style={{ borderTop: '1px solid var(--color-border-subtle)' }}
            aria-label="Pages"
          >
            {navItems.map((item) => {
              const isActive = location.pathname === item.path;
              return (
                <button
                  key={item.path}
                  onClick={() => navigate(item.path)}
                  className="side-item"
                  aria-current={isActive ? 'page' : undefined}
                >
                  <item.icon
                    size={16}
                    style={{ color: isActive ? 'var(--color-accent)' : undefined }}
                  />
                  {item.label}
                </button>
              );
            })}
          </nav>

          {/* Theme */}
          <div className="px-2 pb-3">
            <button
              onClick={() => updateSettings({ theme: nextTheme })}
              className="side-item"
              title={`Theme: ${settings.theme}. Click for ${nextTheme}.`}
            >
              <ThemeIcon size={16} />
              {settings.theme === 'light' ? 'Light' : settings.theme === 'dark' ? 'Dark' : 'System'} theme
            </button>
          </div>
          <div className="px-2 pb-3" style={{ borderTop: '1px solid var(--color-border-subtle)', paddingTop: '0.5rem' }}>
            <AccountMenu />
          </div>
        </div>
      </aside>
    </>
  );
}
