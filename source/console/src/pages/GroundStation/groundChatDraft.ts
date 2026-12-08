/** One tab's explicit handoff to a fresh, editable native chat. The text is
 * kept in memory. Only a short opaque ticket uses the native new-chat flag. */
export const newChatFlag = "qwenpaw_pending_new_chat";

export interface GroundChatDraft {
  ticket: string;
  agentId: string;
  text: string;
  expiresAt: number;
  sessionId?: string;
}

let pending: GroundChatDraft | undefined;
let sequence = 0;

export function stageGroundDraft(agentId: string, text?: string): string {
  pending = undefined;
  const trimmed = text?.trim();
  if (!trimmed) return "1";
  if (trimmed.length > 16000)
    throw new Error("专业对话草稿过长，请缩短任务或模拟数据摘要。");
  const ticket = `ground-${Date.now().toString(36)}-${++sequence}`;
  pending = { ticket, agentId, text: trimmed, expiresAt: Date.now() + 120_000 };
  return ticket;
}

export function findGroundDraft(
  ticket: string | null,
  agentId: string | undefined,
) {
  if (pending && Date.now() >= pending.expiresAt) pending = undefined;
  if (pending?.ticket === ticket && pending.agentId === agentId) return pending;
}

export function markGroundDraftReady(
  ticket: string,
  agentId: string,
  sessionId: string | null,
) {
  const entry = findGroundDraft(ticket, agentId);
  if (entry && sessionId) entry.sessionId = sessionId;
}

export function takeGroundDraft(
  entry: GroundChatDraft,
  agentId: string,
  sessionId: string | null,
) {
  if (
    !sessionId ||
    entry.sessionId !== sessionId ||
    findGroundDraft(entry.ticket, agentId) !== entry
  )
    return;
  const text = entry.text;
  entry.text = "";
  pending = undefined;
  return text;
}

export function bindGroundDraftEditor(
  entry: GroundChatDraft,
  getTextarea: () => HTMLTextAreaElement | null,
  getScope: () => { agentId: string; sessionId: string | null },
  setText: (textarea: HTMLTextAreaElement, value: string) => void,
  onDismiss?: () => void,
) {
  let filled: HTMLTextAreaElement | null = null;
  let userTyped = false;
  const onTyping = (event: Event) => {
    if (event.isTrusted && event.target === getTextarea()) userTyped = true;
  };
  const interval = window.setInterval(() => {
    if (Date.now() >= entry.expiresAt || !entry.text) {
      window.clearInterval(interval);
      return;
    }
    const textarea = getTextarea();
    if (!textarea) return;
    const scope = getScope();
    const text = takeGroundDraft(entry, scope.agentId, scope.sessionId);
    if (text === undefined) return;
    window.clearInterval(interval);
    filled = textarea;
    setText(
      textarea,
      userTyped && textarea.value ? text + "\n\n" + textarea.value : text,
    );
  }, 100);
  const clear = () => {
    window.clearInterval(interval);
    if (filled?.isConnected) setText(filled, "");
    filled = null;
  };
  const dismiss = () => {
    clear();
    onDismiss?.();
  };
  document.addEventListener("input", onTyping, true);
  window.addEventListener("qwenpaw:sidebar-new-chat", dismiss);
  window.addEventListener("qwenpaw:sidebar-select-session", dismiss);
  return () => {
    document.removeEventListener("input", onTyping, true);
    window.removeEventListener("qwenpaw:sidebar-new-chat", dismiss);
    window.removeEventListener("qwenpaw:sidebar-select-session", dismiss);
    clear();
  };
}
