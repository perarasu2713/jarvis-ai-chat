import { Trash2 } from 'lucide-react';
import { useNavigate } from 'react-router';
import { useAppStore } from '../../lib/store';
import { Halo } from '../ui/Halo';

interface Props {
  searchQuery: string;
}

/** Which group a chat belongs to, by when it was last used. */
function groupOf(timestamp: number): string {
  const startOfToday = new Date();
  startOfToday.setHours(0, 0, 0, 0);
  const day = 24 * 60 * 60 * 1000;
  if (timestamp >= startOfToday.getTime()) return 'Today';
  if (timestamp >= startOfToday.getTime() - day) return 'Yesterday';
  if (timestamp >= startOfToday.getTime() - 7 * day) return 'Previous 7 days';
  return 'Older';
}

export function ConversationList({ searchQuery }: Props) {
  const navigate = useNavigate();
  const conversations = useAppStore((s) => s.conversations);
  const activeId = useAppStore((s) => s.activeId);
  const streamingConversationId = useAppStore((s) =>
    s.streamState.isStreaming ? s.streamState.conversationId : null,
  );
  const selectConversation = useAppStore((s) => s.selectConversation);
  const deleteConversation = useAppStore((s) => s.deleteConversation);

  const filtered = searchQuery
    ? conversations.filter((c) =>
        c.title.toLowerCase().includes(searchQuery.toLowerCase()),
      )
    : conversations;

  if (filtered.length === 0) {
    return (
      <div className="px-3 py-8 text-center text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
        {searchQuery ? 'No chats match your search' : 'Your chats will appear here'}
      </div>
    );
  }

  const groups: { label: string; items: typeof filtered }[] = [];
  for (const conv of filtered) {
    const label = groupOf(conv.updatedAt);
    const g = groups.find((x) => x.label === label);
    if (g) g.items.push(conv);
    else groups.push({ label, items: [conv] });
  }

  return (
    <div className="flex flex-col py-1">
      {groups.map((group) => (
        <section key={group.label} className="mb-3" aria-label={group.label}>
          <h3
            className="px-3 pt-2 pb-1 text-xs font-medium"
            style={{ color: 'var(--color-text-tertiary)' }}
          >
            {group.label}
          </h3>
          {group.items.map((conv) => {
            const isActive = conv.id === activeId;
            const isStreaming = conv.id === streamingConversationId;
            return (
              <div
                key={conv.id}
                className="group flex items-center rounded-[10px] transition-colors"
                style={{ background: isActive ? 'var(--color-bg-tertiary)' : 'transparent' }}
                onMouseEnter={(e) => {
                  if (!isActive) e.currentTarget.style.background = 'var(--color-bg-secondary)';
                }}
                onMouseLeave={(e) => {
                  if (!isActive) e.currentTarget.style.background = 'transparent';
                }}
              >
                <button
                  onClick={() => {
                    selectConversation(conv.id);
                    navigate('/');
                  }}
                  aria-current={isActive ? 'true' : undefined}
                  className="flex-1 flex items-center gap-2 text-left px-3 py-2 min-w-0 cursor-pointer"
                  title={conv.title}
                >
                  {isStreaming && <Halo size={12} ring={2} active />}
                  <span
                    className="text-sm truncate"
                    style={{
                      color: isActive ? 'var(--color-text)' : 'var(--color-text-secondary)',
                      fontWeight: isActive ? 500 : 400,
                    }}
                  >
                    {conv.title}
                  </span>
                </button>
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    deleteConversation(conv.id);
                  }}
                  disabled={isStreaming}
                  className="p-1.5 mr-1 rounded-md opacity-0 group-hover:opacity-100 focus-visible:opacity-100 transition-opacity cursor-pointer disabled:cursor-not-allowed disabled:opacity-30"
                  style={{ color: 'var(--color-text-tertiary)' }}
                  onMouseEnter={(e) => {
                    if (!isStreaming) e.currentTarget.style.color = 'var(--color-error)';
                  }}
                  onMouseLeave={(e) => (e.currentTarget.style.color = 'var(--color-text-tertiary)')}
                  title={
                    isStreaming
                      ? 'Stop generating before deleting this chat'
                      : 'Delete chat'
                  }
                  aria-label={`Delete chat: ${conv.title}`}
                >
                  <Trash2 size={14} />
                </button>
              </div>
            );
          })}
        </section>
      ))}
    </div>
  );
}
