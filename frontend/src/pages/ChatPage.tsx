import { ChatArea } from '../components/Chat/ChatArea';

/** The chat page: just the conversation. Usage statistics live on the
 * Dashboard page (the old side panel was removed from the chat). */
export function ChatPage() {
  return (
    <div className="flex h-full overflow-hidden">
      <div className="flex-1 min-w-0">
        <ChatArea />
      </div>
    </div>
  );
}
