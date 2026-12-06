import React, { useEffect, useRef, useState } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import {
  GoogleLogin,
  GoogleOAuthProvider,
  type CredentialResponse,
} from '@react-oauth/google';
import rehypeKatex from 'rehype-katex';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import 'katex/dist/katex.min.css';
import './App.css';

const API_BASE_URL = import.meta.env.DEV ? '' : (import.meta.env.VITE_API_URL || '');
const GOOGLE_CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID?.trim() ?? '';

interface Message {
  id: string;
  sender: 'user' | 'assistant';
  text: string;
  model?: string;
}

interface TokenUsage {
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  session_input_tokens: number;
  session_output_tokens: number;
  session_total_tokens: number;
}

interface Conversation {
  session_id: string;
  name: string;
}

interface AuthResponse {
  user_id: number;
  name: string;
  email: string;
  conversations: Conversation[];
}

interface SavedSession {
  user_id: number;
  name: string;
  email: string;
  session_id: string;
}

interface StoredConversationMessage {
  role: 'user' | 'assistant';
  content: string;
}

interface DocumentConversation {
  id: string;
  title: string;
  messages: Message[];
}

interface ConvertedDocumentItem {
  type: 'paragraph' | 'heading' | 'bullet';
  text: string;
  level?: number;
}

interface ConvertedDocument {
  title: string;
  content: ConvertedDocumentItem[];
}

const SESSION_STORAGE_KEY = 'web-summarizer-session';
const GOOGLE_DOC_ID_STORAGE_KEY = 'google-docs-selected-id';
const GOOGLE_DOCS_RETURN_KEY = 'google-docs-return-to-workspace';

function readSavedSession(): SavedSession | null {
  const saved = sessionStorage.getItem(SESSION_STORAGE_KEY);
  if (!saved) return null;

  try {
    const value: unknown = JSON.parse(saved);
    if (
      typeof value === 'object' &&
      value !== null &&
      'user_id' in value &&
      typeof value.user_id === 'number' &&
      'name' in value &&
      typeof value.name === 'string' &&
      'email' in value &&
      typeof value.email === 'string' &&
      'session_id' in value &&
      typeof value.session_id === 'string'
    ) {
      return {
        user_id: value.user_id,
        name: value.name,
        email: value.email,
        session_id: value.session_id,
      };
    }
  } catch {
    sessionStorage.removeItem(SESSION_STORAGE_KEY);
  }

  return null;
}

type IconName =
  | 'chart'
  | 'check'
  | 'chevron'
  | 'collapse'
  | 'file'
  | 'message'
  | 'plus'
  | 'refresh'
  | 'search'
  | 'send'
  | 'trash';

function Icon({ name }: { name: IconName }) {
  const paths: Record<IconName, React.ReactNode> = {
    chart: <><path d="M4 19V9" /><path d="M10 19V5" /><path d="M16 19v-7" /><path d="M22 19H2" /></>,
    check: <><path d="m5 12 4 4L19 6" /><circle cx="12" cy="12" r="9" /></>,
    chevron: <path d="m7 10 5 5 5-5" />,
    collapse: <><path d="M4 6h16M4 12h16M4 18h16" /><path d="m15 9 3 3-3 3" /></>,
    file: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z" /><path d="M14 2v6h6M8 13h8M8 17h8" /></>,
    message: <><path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H6l-3 2v-6.5A7.5 7.5 0 1 1 20 11.5Z" /></>,
    plus: <><path d="M12 5v14M5 12h14" /></>,
    refresh: <><path d="M20 7v5h-5" /><path d="M19 12a7 7 0 1 1-2-5l3 5" /></>,
    search: <><circle cx="10.8" cy="10.8" r="6.8" /><path d="m16 16 4 4" /></>,
    send: <><path d="m22 2-7 20-4-9-9-4Z" /><path d="M22 2 11 13" /></>,
    trash: <><path d="M3 6h18" /><path d="M8 6V4h8v2" /><path d="m19 6-1 14H6L5 6" /><path d="M10 11v5M14 11v5" /></>,
  };

  return (
    <svg
      aria-hidden="true"
      className="icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {paths[name]}
    </svg>
  );
}

function getGoogleDocsDocumentId(value: string): string | null {
  const input = value.trim();
  if (!input) return null;

  let documentId = input;
  if (/^https?:\/\//i.test(input)) {
    try {
      const url = new URL(input);
      if (url.protocol !== 'https:' || url.hostname !== 'docs.google.com') return null;

      const match = url.pathname.match(/^\/document\/d\/([^/]+)(?:\/|$)/);
      if (!match) return null;
      documentId = match[1];
    } catch {
      return null;
    }
  } else if (/[/?#]/.test(input)) {
    return null;
  }

  return /^[A-Za-z0-9_-]+$/.test(documentId) ? documentId : null;
}

const GoogleDocsPreview = React.memo(function GoogleDocsPreview({
  documentId,
  document,
  previewMode,
}: {
  documentId: string;
  document: ConvertedDocument | null;
  previewMode: 'draft' | 'google';
}) {
  if (document && previewMode === 'draft') {
    return (
      <article className="google-docs-draft-preview" aria-label="Local document draft preview">
        <span className="google-docs-draft-badge">LOCAL DRAFT PREVIEW</span>
        <h3 className="google-docs-draft-title" contentEditable="true">{document.title}</h3>
        <div className="google-docs-draft-content" contentEditable="true">
          {document.content.map((item, index) => {
            const key = `${item.type}-${index}`;
            if (item.type === 'heading') {
              const Heading = `h${Math.min(Math.max(item.level ?? 1, 1), 6)}` as keyof React.JSX.IntrinsicElements;
              return <Heading key={key}>{item.text}</Heading>;
            }
            if (item.type === 'bullet') return <div className="google-docs-draft-bullet" key={key}>{item.text}</div>;
            return <p key={key}>{item.text}</p>;
          })}
        </div>
      </article>
    );
  }



  const input = documentId.trim();
  if (!input) {
    return (
      <div className="google-docs-empty-state">
        <Icon name="file" />
        <strong>Select or create a Google Doc to get started.</strong>
        <span>Enter a document ID or Google Docs URL above to preview it here.</span>
      </div>
    );
  }

  const validDocumentId = getGoogleDocsDocumentId(input);
  if (!validDocumentId) {
    return (
      <div className="google-docs-empty-state" role="alert">
        <Icon name="file" />
        <strong>That doesn’t look like a valid Google Docs ID or URL.</strong>
        <span>Check the ID or paste a link in the format docs.google.com/document/d/…</span>
      </div>
    );
  }

  return (
    <iframe
      className="google-docs-preview-frame"
      src={`https://docs.google.com/document/d/${encodeURIComponent(validDocumentId)}/preview`}
      title="Google Docs document preview"
      loading="lazy"
    />
  );
});

function isConvertedDocument(value: unknown): value is ConvertedDocument {
  return (
    typeof value === 'object' &&
    value !== null &&
    'title' in value &&
    typeof value.title === 'string' &&
    'content' in value &&
    Array.isArray(value.content) &&
    value.content.every(
      (item) =>
        typeof item === 'object' &&
        item !== null &&
        'type' in item &&
        (item.type === 'paragraph' || item.type === 'heading' || item.type === 'bullet') &&
        'text' in item &&
        typeof item.text === 'string' &&
        (item.type !== 'heading' ||
          ('level' in item && typeof item.level === 'number' && item.level >= 1 && item.level <= 6)),
    )
  );
}

function isTokenUsage(value: unknown): value is TokenUsage {
  if (typeof value !== 'object' || value === null) return false;

  return (
    'input_tokens' in value &&
    (typeof value.input_tokens === 'number' || value.input_tokens === null) &&
    'output_tokens' in value &&
    (typeof value.output_tokens === 'number' || value.output_tokens === null) &&
    'total_tokens' in value &&
    (typeof value.total_tokens === 'number' || value.total_tokens === null) &&
    'session_input_tokens' in value &&
    typeof value.session_input_tokens === 'number' &&
    'session_output_tokens' in value &&
    typeof value.session_output_tokens === 'number' &&
    'session_total_tokens' in value &&
    typeof value.session_total_tokens === 'number'
  );
}

function isConversationList(value: unknown): value is Conversation[] {
  return (
    Array.isArray(value) &&
    value.every(
      (item) =>
        typeof item === 'object' &&
        item !== null &&
        'session_id' in item &&
        typeof item.session_id === 'string' &&
        'name' in item &&
        typeof item.name === 'string',
    )
  );
}

function isAuthResponse(value: unknown): value is AuthResponse {
  return (
    typeof value === 'object' &&
    value !== null &&
    'user_id' in value &&
    typeof value.user_id === 'number' &&
    'name' in value &&
    typeof value.name === 'string' &&
    'email' in value &&
    typeof value.email === 'string' &&
    'conversations' in value &&
    isConversationList(value.conversations)
  );
}

function isConversationHistory(
  value: unknown,
): value is {
  session_id: string;
  name: string;
  messages: StoredConversationMessage[];
  summary: string;
  usage: TokenUsage;
} {
  return (
    typeof value === 'object' &&
    value !== null &&
    'session_id' in value &&
    typeof value.session_id === 'string' &&
    'name' in value &&
    typeof value.name === 'string' &&
    'summary' in value &&
    typeof value.summary === 'string' &&
    'usage' in value &&
    isTokenUsage(value.usage) &&
    'messages' in value &&
    Array.isArray(value.messages) &&
    value.messages.every(
      (message) =>
        typeof message === 'object' &&
        message !== null &&
        'role' in message &&
        (message.role === 'user' || message.role === 'assistant') &&
        'content' in message &&
        typeof message.content === 'string',
    )
  );
}

const markdownComponents: Components = {
  a: ({ children, href }) => (
    <a href={href} target="_blank" rel="noreferrer noopener">
      {children}
    </a>
  ),
  table: ({ children }) => (
    <div className="markdown-table-wrap">
      <table>{children}</table>
    </div>
  ),
};

function normalizeMarkdownSource(text: string): string {
  const codeSegments = /(```[\s\S]*?```|~~~[\s\S]*?~~~|`+[^`\n]*`+)/g;
  return text
    .split(codeSegments)
    .map((segment, index) => {
      if (index % 2 === 1) {
        return segment;
      }

      return segment
        .replace(/<br\b[^>]*\/?>/gi, '  \n')
        .replace(/\\\(([\s\S]+?)\\\)/g, (_, formula: string) => `$${formula}$`)
        .replace(/\\\[([\s\S]+?)\\\]/g, (_, formula: string) => `$$\n${formula}\n$$`);
    })
    .join('');
}

const remarkPlugins = [remarkGfm, remarkMath];
const rehypePlugins = [rehypeKatex];

const MarkdownContent = React.memo(function MarkdownContent({ text }: { text: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={remarkPlugins}
      rehypePlugins={rehypePlugins}
      components={markdownComponents}
    >
      {normalizeMarkdownSource(text)}
    </ReactMarkdown>
  );
});

const ConversationMessage = React.memo(function ConversationMessage({
  message,
}: {
  message: Message;
}) {
  return (
    <div className={`message-row ${message.sender}`}>
      {message.sender === 'assistant' && (
        <div className="assistant-avatar" aria-hidden="true">
          <Icon name="message" />
        </div>
      )}
      <div className={`message-bubble ${message.sender}`}>
        <div className="message-meta">
          <span>{message.sender === 'user' ? 'You' : 'Assistant'}</span>
        </div>
        <div className="markdown-content">
          <MarkdownContent text={message.text} />
        </div>
      </div>
    </div>
  );
});

const starterPrompts = [
  'Summarize an article',
  'Compare two papers',
  'Tidy up my notes',
];

const TITLE_LENGTH = 35;
const formatTokens = (tokens: number) => new Intl.NumberFormat('en-US').format(tokens);

function ChatInterface() {
  const [savedSession] = useState(readSavedSession);
  const [messages, setMessages] = useState<Message[]>([
    {
      id: '1',
      sender: 'assistant',
      text: 'Hey, what would you like to summarize?',
      model: '',
    },
  ]);
  const [input, setInput] = useState('');
  const [registrationName, setRegistrationName] = useState(savedSession?.name ?? '');
  const [registrationEmail, setRegistrationEmail] = useState(savedSession?.email ?? '');
  const [userId, setUserId] = useState<number | null>(savedSession?.user_id ?? null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [isRegistering, setIsRegistering] = useState(false);
  const [isRegistered, setIsRegistered] = useState(savedSession !== null);
  const [registrationError, setRegistrationError] = useState('');
  const [isSending, setIsSending] = useState(false);
  const [isLoadingConversation, setIsLoadingConversation] = useState(false);
  const [deletingSessionId, setDeletingSessionId] = useState<string | null>(null);
  const [isTyping, setIsTyping] = useState(false);
  const [isRestarting, setIsRestarting] = useState(false);
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(false);
  const [conversationSearch, setConversationSearch] = useState('');
  const [requestError, setRequestError] = useState('');
  const [restartError, setRestartError] = useState('');
  const [model, setModel] = useState('Loading…');
  const [usage, setUsage] = useState<TokenUsage | null>(null);
  const [conversationSummary, setConversationSummary] = useState('');
  const [sessionId, setSessionId] = useState<string>(
    () => savedSession?.session_id ?? crypto.randomUUID(),
  );
  const [sessionTotalTokens, setSessionTotalTokens] = useState(0);
  const [isDocumentsMode, setIsDocumentsMode] = useState(
    () => sessionStorage.getItem(GOOGLE_DOCS_RETURN_KEY) === 'true',
  );
  const [documentConversations, setDocumentConversations] = useState<DocumentConversation[]>([]);
  const [activeDocumentId, setActiveDocumentId] = useState<string | null>(null);
  const [documentInput, setDocumentInput] = useState('');
  const [googleDocsInput, setGoogleDocsInput] = useState(
    () => sessionStorage.getItem(GOOGLE_DOC_ID_STORAGE_KEY) ?? '',
  );
  const [selectedGoogleDocId, setSelectedGoogleDocId] = useState(
    () => sessionStorage.getItem(GOOGLE_DOC_ID_STORAGE_KEY) ?? '',
  );
  const [isGoogleDocsConnected, setIsGoogleDocsConnected] = useState(
    () => new URLSearchParams(window.location.search).get('google_docs') === 'connected',
  );
  const [googleDocsStatusError, setGoogleDocsStatusError] = useState('');
  const [googleDocsError, setGoogleDocsError] = useState(
    () => new URLSearchParams(window.location.search).get('google_docs') === 'denied'
      ? 'Google Docs access was not granted.'
      : '',
  );
  const [isConvertingGoogleDoc, setIsConvertingGoogleDoc] = useState(false);
  const [isApplyingGoogleDoc, setIsApplyingGoogleDoc] = useState(false);
  const [convertedGoogleDoc, setConvertedGoogleDoc] = useState<ConvertedDocument | null>(null);
  const [lastAppliedGoogleDoc, setLastAppliedGoogleDoc] = useState<ConvertedDocument | null>(null);
  const [googleDocsSuccess, setGoogleDocsSuccess] = useState('');
  const latestMessageRef = useRef<HTMLDivElement>(null);
  const [previewMode, setPreviewMode] = useState<'draft' | 'google'>('draft');


  const firstUserMessage = messages.find((message) => message.sender === 'user');
  const currentConversation = conversations.find(
    (conversation) => conversation.session_id === sessionId,
  );
  const conversationTitle = currentConversation?.name ?? (
    firstUserMessage
      ? firstUserMessage.text.length > TITLE_LENGTH
        ? `${firstUserMessage.text.slice(0, TITLE_LENGTH)}…`
        : firstUserMessage.text
      : 'New conversation'
  );
  const visibleConversations = conversations.filter((conversation) => {
    const search = conversationSearch.trim().toLowerCase();
    return (
      conversation.name.toLowerCase().includes(search) ||
      conversation.session_id.toLowerCase().includes(search)
    );
  });
  const sessionInputTokens = usage?.session_input_tokens ?? 0;
  const sessionOutputTokens = usage?.session_output_tokens ?? 0;
  const tokenSplit = sessionInputTokens + sessionOutputTokens;
  const inputShare = tokenSplit ? (sessionInputTokens / tokenSplit) * 100 : 50;
  const activeDocumentConversation = documentConversations.find(
    (conversation) => conversation.id === activeDocumentId,
  );

  useEffect(() => {
    latestMessageRef.current?.scrollIntoView({ block: 'end', behavior: 'smooth' });
  }, [messages]);

  useEffect(() => {
    if (userId === null) return;

    sessionStorage.setItem(
      SESSION_STORAGE_KEY,
      JSON.stringify({
        user_id: userId,
        name: registrationName,
        email: registrationEmail,
        session_id: sessionId,
      } satisfies SavedSession),
    );
  }, [registrationEmail, registrationName, sessionId, userId]);

  useEffect(() => {
    if (userId === null || savedSession === null) return;

    let isCurrent = true;
    const restoreSession = async () => {
      try {
        const response = await fetch(`${API_BASE_URL}/api/users/${userId}/conversations`);
        const payload: unknown = await response.json().catch(() => null);
        if (!response.ok) {
          const detail =
            typeof payload === 'object' &&
            payload !== null &&
            'detail' in payload &&
            typeof payload.detail === 'string'
              ? payload.detail
              : `The server returned ${response.status}.`;
          throw new Error(detail);
        }
        if (
          typeof payload !== 'object' ||
          payload === null ||
          !('conversations' in payload) ||
          !isConversationList(payload.conversations)
        ) {
          throw new Error('The server returned invalid conversation data.');
        }

        if (!isCurrent) return;
        setConversations(payload.conversations);
        const activeConversation = payload.conversations.find(
          (conversation) => conversation.session_id === savedSession.session_id,
        );
        if (!activeConversation) {
          setSessionId(crypto.randomUUID());
          return;
        }

        const historyResponse = await fetch(
          `${API_BASE_URL}/api/users/${userId}/conversations/${encodeURIComponent(activeConversation.session_id)}`,
        );
        const history: unknown = await historyResponse.json().catch(() => null);
        if (!historyResponse.ok) {
          const detail =
            typeof history === 'object' &&
            history !== null &&
            'detail' in history &&
            typeof history.detail === 'string'
              ? history.detail
              : `The server returned ${historyResponse.status}.`;
          throw new Error(detail);
        }
        if (!isCurrent) return;
        if (
          !isConversationHistory(history) ||
          history.session_id !== activeConversation.session_id
        ) {
          throw new Error('The server returned invalid conversation data.');
        }

        const restoredMessages: Message[] = history.messages.map((message, index) => ({
          id: `${activeConversation.session_id}-${index}`,
          sender: message.role,
          text: message.content,
        }));
        setConversations((current) =>
          current.map((conversation) =>
            conversation.session_id === activeConversation.session_id
              ? { ...conversation, name: history.name }
              : conversation,
          ),
        );
        setMessages(
          restoredMessages.length > 0
            ? restoredMessages
            : [{
                id: `${activeConversation.session_id}-welcome`,
                sender: 'assistant',
                text: 'Hey, what would you like to summarize?',
              }],
        );
        setUsage(history.usage);
        setConversationSummary(history.summary);
        setSessionTotalTokens(history.usage.session_total_tokens);
      } catch (error) {
        if (!isCurrent) return;
        setRequestError(
          error instanceof TypeError
            ? 'Could not reach the Python server. Start it with "python server.py".'
            : error instanceof Error
              ? error.message
              : 'Could not restore your conversation.',
        );
      }
    };

    void restoreSession();
    return () => {
      isCurrent = false;
    };
  }, [savedSession, userId]);

  useEffect(() => {
    const url = new URL(window.location.href);
    const oauthResult = url.searchParams.get('google_docs');
    if (oauthResult) {
      url.searchParams.delete('google_docs');
      window.history.replaceState(
        {},
        '',
        `${url.pathname}${url.search}${url.hash}`,
      );
    }
  }, []);

  useEffect(() => {
    sessionStorage.removeItem(GOOGLE_DOCS_RETURN_KEY);
  }, []);

  useEffect(() => {
    if (!isDocumentsMode || !isRegistered) return;

    const controller = new AbortController();
    const loadGoogleDocsStatus = async () => {
      setGoogleDocsStatusError('');
      try {
        const response = await fetch(`${API_BASE_URL}/api/google-docs/status`, {
          credentials: 'include',
          signal: controller.signal,
        });
        const payload: unknown = await response.json().catch(() => null);
        if (!response.ok) {
          throw new Error(`Could not check Google Docs connection (${response.status}).`);
        }
        if (
          typeof payload !== 'object' ||
          payload === null ||
          !('connected' in payload) ||
          typeof payload.connected !== 'boolean'
        ) {
          throw new Error('The server returned invalid Google Docs connection data.');
        }
        setIsGoogleDocsConnected(payload.connected);
      } catch (error) {
        if (controller.signal.aborted) return;
        setGoogleDocsStatusError(
          error instanceof TypeError
            ? 'Could not reach the Python server.'
            : error instanceof Error
              ? error.message
              : 'Could not check Google Docs connection.',
        );
      }
    };

    void loadGoogleDocsStatus();
    return () => controller.abort();
  }, [isDocumentsMode, isRegistered]);

  const handleRegistration = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isRegistering) return;

    setIsRegistering(true);
    setRegistrationError('');

    try {
      const response = await fetch(`${API_BASE_URL}/api/users`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: registrationName.trim(),
          email: registrationEmail.trim(),
        }),
      });

      const payload: unknown = await response.json().catch(() => null);
      if (!response.ok) {
        const detail =
          typeof payload === 'object' &&
          payload !== null &&
          'detail' in payload &&
          typeof payload.detail === 'string'
            ? payload.detail
            : `The server returned ${response.status}.`;
        throw new Error(detail);
      }

      if (!isAuthResponse(payload)) {
        throw new Error('The server returned invalid registration data.');
      }

      setUserId(payload.user_id);
      setRegistrationName(payload.name);
      setRegistrationEmail(payload.email);
      setConversations(payload.conversations);
      setIsRegistered(true);
    } catch (error) {
      setRegistrationError(
        error instanceof TypeError
          ? 'Could not reach the Python server. Start it with "python server.py".'
          : error instanceof Error
            ? error.message
            : 'Could not submit your information.',
      );
    } finally {
      setIsRegistering(false);
    }
  };

  const handleGoogleSuccess = async ({ credential }: CredentialResponse) => {
    if (isRegistering) return;
    if (!credential) {
      setRegistrationError('Google did not return a sign-in credential.');
      return;
    }

    setIsRegistering(true);
    setRegistrationError('');
    try {
      const response = await fetch(`${API_BASE_URL}/api/auth/google`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ credential }),
      });
      const payload: unknown = await response.json().catch(() => null);

      if (!response.ok) {
        const detail =
          typeof payload === 'object' &&
          payload !== null &&
          'detail' in payload &&
          typeof payload.detail === 'string'
            ? payload.detail
            : `The server returned ${response.status}.`;
        throw new Error(detail);
      }
      if (!isAuthResponse(payload)) {
        throw new Error('The server returned invalid Google sign-in data.');
      }

      setUserId(payload.user_id);
      setRegistrationName(payload.name);
      setRegistrationEmail(payload.email);
      setConversations(payload.conversations);
      setIsRegistered(true);
    } catch (error) {
      setRegistrationError(
        error instanceof TypeError
          ? 'Could not reach the Python server. Start it with "python server.py".'
          : error instanceof Error
            ? error.message
            : 'Google sign-in failed.',
      );
    } finally {
      setIsRegistering(false);
    }
  };

  const handleSelectConversation = async (conversation: Conversation) => {
    if (
      userId === null ||
      conversation.session_id === sessionId ||
      isSending ||
      isLoadingConversation ||
      deletingSessionId !== null ||
      isRestarting
    ) {
      return;
    }

    setIsLoadingConversation(true);
    setRequestError('');

    try {
      const response = await fetch(
        `${API_BASE_URL}/api/users/${userId}/conversations/${encodeURIComponent(conversation.session_id)}`,
      );
      const payload: unknown = await response.json().catch(() => null);

      if (!response.ok) {

        const detail =
          typeof payload === 'object' &&
          payload !== null &&
          'detail' in payload &&
          typeof payload.detail === 'string'
            ? payload.detail
            : `The server returned ${response.status}.`;
          if (
                typeof payload !== 'object' ||
                payload === null ||
                !('document' in payload) ||
                !isConvertedDocument(payload.document)
          ) {
                throw new Error('Google Docs did not confirm the exported document.');
          }

            setConvertedGoogleDoc(payload.document);
            setLastAppliedGoogleDoc(payload.document);
            setPreviewMode('google');
            setGoogleDocsSuccess(`Exported and verified “${payload.document.title}” in Google Docs.`);
        throw new Error(detail);
        // Inside handleExportToGoogleDocs, AFTER response.ok is confirmed:

      }
      if (!isConversationHistory(payload) || payload.session_id !== conversation.session_id) {
        throw new Error('The server returned invalid conversation data.');
      }

      const loadedMessages: Message[] = payload.messages.map((message, index) => ({
        id: `${conversation.session_id}-${index}`,
        sender: message.role,
        text: message.content,
      }));
      setSessionId(conversation.session_id);
      setConversations((current) =>
        current.map((item) =>
          item.session_id === conversation.session_id
            ? { ...item, name: payload.name }
            : item,
        ),
      );
      setMessages(
        loadedMessages.length > 0
          ? loadedMessages
          : [{
              id: `${conversation.session_id}-welcome`,
              sender: 'assistant',
              text: 'Hey, what would you like to summarize?',
            }],
      );
      setInput('');
      setUsage(payload.usage);
      setConversationSummary(payload.summary);
      setSessionTotalTokens(payload.usage.session_total_tokens);
      setModel('Loading…');
    } catch (error) {
      setRequestError(
        error instanceof TypeError
          ? 'Could not reach the Python server. Start it with "python server.py".'
          : error instanceof Error
            ? error.message
            : 'Could not load this conversation.',
      );
    } finally {
      setIsLoadingConversation(false);
    }
  };

  const handleDeleteConversation = async (conversation: Conversation) => {
    if (
      userId === null ||
      isSending ||
      isLoadingConversation ||
      deletingSessionId !== null ||
      isRestarting ||
      !window.confirm(`Delete "${conversation.name}" and all its messages?`)
    ) {
      return;
    }

    setDeletingSessionId(conversation.session_id);
    setRequestError('');

    try {
      const response = await fetch(
        `${API_BASE_URL}/api/users/${userId}/conversations/${encodeURIComponent(conversation.session_id)}`,
        { method: 'DELETE' },
      );
      const payload: unknown = await response.json().catch(() => null);

      if (!response.ok) {
        const detail =
          typeof payload === 'object' &&
          payload !== null &&
          'detail' in payload &&
          typeof payload.detail === 'string'
            ? payload.detail
            : `The server returned ${response.status}.`;
        throw new Error(detail);
      }
      if (
        typeof payload !== 'object' ||
        payload === null ||
        !('conversations' in payload) ||
        !isConversationList(payload.conversations)
      ) {
        throw new Error('The server returned invalid conversation data.');
      }

      setConversations(payload.conversations);
      if (conversation.session_id === sessionId) {
        setSessionId(crypto.randomUUID());
        setMessages([{
          id: `${Date.now()}-welcome`,
          sender: 'assistant',
          text: 'Hey, what would you like to summarize?',
        }]);
        setInput('');
        setUsage(null);
        setConversationSummary('');
        setSessionTotalTokens(0);
        setModel('Loading…');
      }
    } catch (error) {
      setRequestError(
        error instanceof TypeError
          ? 'Could not reach the Python server. Start it with "python server.py".'
          : error instanceof Error
            ? error.message
            : 'Could not delete this conversation.',
      );
    } finally {
      setDeletingSessionId(null);
    }
  };

  const handleNewConversation = () => {
    if (isSending || isLoadingConversation || deletingSessionId !== null || isRestarting) return;

    setMessages([
      {
        id: `${Date.now()}-welcome`,
        sender: 'assistant',
        text: 'Hey, what would you like to summarize?',
      },
    ]);
    setInput('');
    setSessionId(crypto.randomUUID());
    setUsage(null);
    setConversationSummary('');
    setSessionTotalTokens(0);
    setRequestError('');
    setRestartError('');
    setModel('Loading…');
  };

  const handleSend = async () => {
    const message = input.trim();
    if (
      !message ||
      isSending ||
      isLoadingConversation ||
      deletingSessionId !== null ||
      isRestarting
    ) {
      return;
    }
    if (userId === null) {
      setRequestError('Register before starting a conversation.');
      return;
    }

    const userMsg: Message = {
      id: Date.now().toString(),
      sender: 'user',
      text: message,
    };

    setMessages((prev) => [...prev, userMsg]);
    setInput('');
    setRequestError('');
    setIsSending(true);

    try {
      const response = await fetch(`${API_BASE_URL}/api/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message, session_id: sessionId, user_id: userId, mode: isDocumentsMode ? 'document' : 'chat' }),
      });
      const responseText = await response.text();
      let payload: unknown;
      try {
        payload = JSON.parse(responseText);
      } catch {
        if (!response.ok) {
          throw new Error(responseText || `The server returned ${response.status}.`);
        }
        throw new Error('The server returned an invalid response.');
      }

      if (!response.ok) {
        const detail =
          typeof payload === 'object' &&
          payload !== null &&
          'detail' in payload &&
          typeof payload.detail === 'string'
            ? payload.detail
            : `The server returned ${response.status}.`;
        throw new Error(detail);
      }
      if (typeof payload !== 'object' || payload === null || !('reply' in payload)) {
        throw new Error('Missing "reply".');
      }
      if ('conversations' in payload && isConversationList(payload.conversations)) {
        setConversations(payload.conversations);
      }

      const reply = payload.reply;
      if (typeof reply !== 'string') {
        throw new Error(`"reply" should be a string, received: ${typeof reply}`);
      }

      setConversationSummary(
        'summary' in payload && typeof payload.summary === 'string'
          ? payload.summary
          : '',
      );

      const assistantId = `${Date.now()}-assistant`;
      setMessages((prev) => [...prev, { id: assistantId, sender: 'assistant', text: '' }]);

      const responseModel =
        'model' in payload && typeof payload.model === 'string'
          ? payload.model
          : 'Unknown Model';

      setModel(responseModel);
      const responseUsage = 'usage' in payload ? payload.usage : undefined;
      const tokenUsage = isTokenUsage(responseUsage) ? responseUsage : null;
      setUsage(tokenUsage);
      setSessionTotalTokens(tokenUsage?.session_total_tokens ?? 0);

      setIsTyping(true);
      const chunkSize = 30;
      for (let index = 0; index < reply.length; index += chunkSize) {
        const visibleText = reply.slice(0, index + chunkSize);
        setMessages((prev) =>
          prev.map((msg) =>
            msg.id === assistantId ? { ...msg, text: visibleText } : msg,
          ),
        );
        await new Promise((resolve) => window.setTimeout(resolve, 15));
      }
    } catch (error) {
      setRequestError(
        error instanceof TypeError
          ? 'Could not reach the Python server. Start it with "python server.py".'
          : error instanceof Error
            ? error.message
            : 'The request failed unexpectedly.',
      );
    } finally {
      setIsTyping(false);
      setIsSending(false);
    }
  };

  const handleRestart = async () => {
    if (
      isRestarting ||
      isLoadingConversation ||
      deletingSessionId !== null ||
      !window.confirm('Restart the Python server? This will clear the current conversation.')
    ) {
      return;
    }

    setIsRestarting(true);
    setRestartError('');
    setRequestError('');

    try {
      const response = await fetch(`${API_BASE_URL}/api/restart`, { method: 'POST' });
      if (!response.ok) {
        throw new Error(`The server returned ${response.status}.`);
      }

      setMessages([
        {
          id: Date.now().toString(),
          sender: 'assistant',
          text: 'Server restarted. Start a new conversation whenever you’re ready.',
        },
      ]);
      setInput('');
      setModel('Loading…');
      setUsage(null);
      setConversationSummary('');
      setSessionTotalTokens(0);
      setSessionId(crypto.randomUUID());
    } catch (error) {
      setRestartError(
        error instanceof Error ? error.message : 'The server could not be restarted.',
      );
    } finally {
      setIsRestarting(false);
    }
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      handleSend();
    }
  };

  const handleNewDocumentConversation = () => {
    const id = crypto.randomUUID();
    setDocumentConversations((current) => [
      ...current,
      { id, title: 'New document', messages: [] },
    ]);
    setActiveDocumentId(id);
    setDocumentInput('');
  };

  const handleOpenDocuments = () => {
    handleNewDocumentConversation();
    setIsDocumentsMode(true);
  };

    const handleDocumentRequest = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const request = documentInput.trim();
    if (!request || userId === null || isSending) return;

    const conversationId = activeDocumentId ?? crypto.randomUUID();
    const userMessage: Message = {
      id: crypto.randomUUID(),
      sender: 'user',
      text: request,
    };

    // 1. Show your message in the document thread right away
    setDocumentConversations((current) => {
      const exists = current.some((item) => item.id === conversationId);
      if (!exists) {
        return [
          ...current,
          {
            id: conversationId,
            title: request.length > TITLE_LENGTH ? `${request.slice(0, TITLE_LENGTH)}…` : request,
            messages: [userMessage],
          },
        ];
      }
      return current.map((item) =>
        item.id === conversationId
          ? {
              ...item,
              title: item.messages.length === 0
                ? (request.length > TITLE_LENGTH ? `${request.slice(0, TITLE_LENGTH)}…` : request)
                : item.title,
              messages: [...item.messages, userMessage],
            }
          : item,
      );
    });
    setActiveDocumentId(conversationId);
    setDocumentInput('');
    setIsSending(true);
    setGoogleDocsError('');

    try {
      // 2. Send the request and current draft to Python. This never writes to Google Docs.
      const response = await fetch(`${API_BASE_URL}/api/chat`, {
        method: 'POST',
        credentials: 'include', // Sends your Google Docs OAuth cookie to Python
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message: request,
          session_id: conversationId,
          user_id: userId,
          mode: 'document',
          document_json: convertedGoogleDoc,
        }),
      });

      const payload: unknown = await response.json();
      if (!response.ok || typeof payload !== 'object' || payload === null || !('reply' in payload)) {
        throw new Error('The server failed to process your document request.');
      }

      const assistantMessage: Message = {
        id: crypto.randomUUID(),
        sender: 'assistant',
        text: String(payload.reply),
      };

      // 3. Display the AI's explanation in the document chat
      setDocumentConversations((current) =>
        current.map((item) =>
          item.id === conversationId
            ? { ...item, messages: [...item.messages, assistantMessage] }
            : item,
        ),
      );

      // 4. Save the rewritten JSON returned by Python
      if ('updated_doc' in payload && isConvertedDocument(payload.updated_doc)) {
        setConvertedGoogleDoc(payload.updated_doc);
        setPreviewMode('draft')
        setGoogleDocsSuccess('Changes are shown in the local preview. Export when you are ready to publish them.');
      }
    } catch (error) {
      setGoogleDocsError(
        error instanceof Error ? error.message : 'Could not send document request.',
      );
    } finally {
      setIsSending(false);
    }
  };


  const handleSelectGoogleDoc = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const input = googleDocsInput.trim();
    const documentId = getGoogleDocsDocumentId(input);
    setSelectedGoogleDocId(documentId ?? input);
    if (documentId) {
      sessionStorage.setItem(GOOGLE_DOC_ID_STORAGE_KEY, documentId);
    } else {
      sessionStorage.removeItem(GOOGLE_DOC_ID_STORAGE_KEY);
    }
    setConvertedGoogleDoc(null);
    setLastAppliedGoogleDoc(null);
    setGoogleDocsError('');
    setGoogleDocsSuccess('');
  };

  const handleClearGoogleDoc = () => {
    setGoogleDocsInput('');
    setSelectedGoogleDocId('');
    sessionStorage.removeItem(GOOGLE_DOC_ID_STORAGE_KEY);
    setConvertedGoogleDoc(null);
    setLastAppliedGoogleDoc(null);
    setGoogleDocsError('');
    setGoogleDocsSuccess('');
  };

  const handleConnectGoogleDocs = () => {
    sessionStorage.setItem(GOOGLE_DOCS_RETURN_KEY, 'true');
    window.location.assign(`${API_BASE_URL}/api/google-docs/oauth/start`);
  };

  const handleConvertGoogleDoc = async () => {
    const documentId = getGoogleDocsDocumentId(selectedGoogleDocId);
    if (!documentId) {
      setGoogleDocsError('Enter a valid Google Docs document ID or URL first.');
      return;
    }
    if (!isGoogleDocsConnected) {
      setGoogleDocsError('Connect your Google account before converting this document.');
      return;
    }

    setIsConvertingGoogleDoc(true);
    setGoogleDocsError('');
    setGoogleDocsSuccess('');
    setConvertedGoogleDoc(null);
    setLastAppliedGoogleDoc(null);
    try {
      const response = await fetch(`${API_BASE_URL}/api/google-docs/convert`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ document_id: documentId, mode: 'document', document_json: convertedGoogleDoc }),
      });
      const payload: unknown = await response.json().catch(() => null);
      if (!response.ok) {
        const detail =
          typeof payload === 'object' &&
          payload !== null &&
          'detail' in payload &&
          typeof payload.detail === 'string'
            ? payload.detail
            : `The server returned ${response.status}.`;
        if (response.status === 401) setIsGoogleDocsConnected(false);
        throw new Error(detail);
      }
      if (!isConvertedDocument(payload)) {
        throw new Error('The server returned invalid converted document data.');
      }
      setConvertedGoogleDoc(payload);
      setLastAppliedGoogleDoc(payload);
      setGoogleDocsSuccess(`Loaded “${payload.title}” into the local preview.`);
    } catch (error) {
      setGoogleDocsError(
        error instanceof TypeError
          ? 'Could not reach the Python server.'
          : error instanceof Error
            ? error.message
            : 'Could not convert this Google Doc.',
      );
    } finally {
      setIsConvertingGoogleDoc(false);
    }
  };
  useEffect(() => {
    if (!isDocumentsMode || !isGoogleDocsConnected || !selectedGoogleDocId || convertedGoogleDoc) return;
    if (!getGoogleDocsDocumentId(selectedGoogleDocId)) return;

    void handleConvertGoogleDoc();
  }, [isDocumentsMode, isGoogleDocsConnected, selectedGoogleDocId, convertedGoogleDoc]);


  const handleDisconnectGoogleDocs = async () => {
    setGoogleDocsError('');
    try {
      const response = await fetch(`${API_BASE_URL}/api/google-docs/disconnect`, {
        method: 'POST',
        credentials: 'include',
      });
      if (!response.ok) {
        throw new Error(`The server returned ${response.status}.`);
      }
      setIsGoogleDocsConnected(false);
      setConvertedGoogleDoc(null);
    } catch (error) {
      setGoogleDocsError(
        error instanceof TypeError
          ? 'Could not reach the Python server.'
          : error instanceof Error
            ? error.message
            : 'Could not disconnect Google Docs.',
      );
    }
  };

  const handleDownloadGoogleDocJson = () => {
    if (!convertedGoogleDoc) return;

    const fileName =
      convertedGoogleDoc.title
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '-')
        .replace(/^-|-$/g, '') || 'document';
    const blob = new Blob(
      [`${JSON.stringify(convertedGoogleDoc, null, 2)}\n`],
      { type: 'application/json' },
    );
    const downloadUrl = window.URL.createObjectURL(blob);
    const link = window.document.createElement('a');
    link.href = downloadUrl;
    link.download = `${fileName}.json`;
    link.click();
    window.setTimeout(() => window.URL.revokeObjectURL(downloadUrl), 0);
  };

  const handleExportToGoogleDocs = async () => {
    const documentId = getGoogleDocsDocumentId(selectedGoogleDocId);
    if (!documentId || !convertedGoogleDoc) {
      setGoogleDocsError('Select a Google Doc and create a local draft before exporting.');
      return;
    }
    if (!isGoogleDocsConnected) {
      setGoogleDocsError('Connect your Google account before exporting this document.');
      return;
    }

    setIsApplyingGoogleDoc(true);
    setGoogleDocsError('');
    setGoogleDocsSuccess('');
    setPreviewMode('google')
    try {
      const response = await fetch(`${API_BASE_URL}/api/google-docs/update`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ document_id: documentId, document: convertedGoogleDoc }),
      });
      const payload: unknown = await response.json().catch(() => null);
      if (!response.ok) {
        const detail =
          typeof payload === 'object' &&
          payload !== null &&
          'detail' in payload &&
          typeof payload.detail === 'string'
            ? payload.detail
            : `The server returned ${response.status}.`;
        if (response.status === 401) setIsGoogleDocsConnected(false);
        throw new Error(detail);
      }
      if (
        typeof payload !== 'object' ||
        payload === null ||
        !('document' in payload) ||
        !isConvertedDocument(payload.document)
      ) {
        throw new Error('Google Docs did not confirm the exported document.');
      }
      setConvertedGoogleDoc(payload.document);
      setLastAppliedGoogleDoc(payload.document);
      setGoogleDocsSuccess(`Exported and verified “${payload.document.title}” in Google Docs.`);
    } catch (error) {
      setGoogleDocsError(
        error instanceof TypeError
          ? 'Could not reach the Python server.'
          : error instanceof Error
            ? error.message
            : 'Could not export this document to Google Docs.',
      );
    } finally {
      setIsApplyingGoogleDoc(false);
    }
  };

  if (!isRegistered) {
    return (
      <main className="registration-screen">
        <section className="registration-card" aria-labelledby="registration-title">
          <div className="registration-mark" aria-hidden="true">
            <Icon name="message" />
          </div>
          <p className="eyebrow">WELCOME TO SUMARIZE</p>
          <h1 id="registration-title">Let’s get started</h1>
          <p className="registration-description">
            Enter your name and email to start your conversation.
          </p>
          {GOOGLE_CLIENT_ID ? (
            <div className="google-login">
              <GoogleLogin
                onSuccess={handleGoogleSuccess}
                onError={() => setRegistrationError('Google sign-in failed. Please try again.')}
                useOneTap={false}
                theme="filled_black"
                shape="pill"
                size="large"
                text="continue_with"
                width="342"
              />
            </div>
          ) : (
            <p className="google-login-setup">
              Google sign-in needs a VITE_GOOGLE_CLIENT_ID in your local .env file.
            </p>
          )}
          <div className="registration-divider"><span>or continue with email</span></div>
          <form className="registration-form" onSubmit={handleRegistration}>
            <label htmlFor="registration-name">Name</label>
            <input
              id="registration-name"
              type="text"
              autoComplete="name"
              maxLength={100}
              value={registrationName}
              onChange={(event) => setRegistrationName(event.target.value)}
              required
            />
            <label htmlFor="registration-email">Email</label>
            <input
              id="registration-email"
              type="email"
              autoComplete="email"
              maxLength={254}
              value={registrationEmail}
              onChange={(event) => setRegistrationEmail(event.target.value)}
              required
            />
            {registrationError && (
              <p className="registration-error" role="alert">{registrationError}</p>
            )}
            <button type="submit" disabled={isRegistering}>
              {isRegistering ? 'Saving…' : 'Continue'}
            </button>
          </form>
        </section>
      </main>
    );
  }

  if (isDocumentsMode) {
    return (
      <div className={`chat-app documents-mode${isSidebarCollapsed ? ' sidebar-collapsed' : ''}`}>
        <aside className="sidebar documents-sidebar" aria-label="Document conversations">
          <div className="sidebar-top">
            <div className="brand">
              <div className="brand-mark" aria-hidden="true">
                <Icon name="file" />
              </div>
              <span className="brand-name">Documents</span>
            </div>
            <button
              className="icon-button sidebar-toggle"
              onClick={() => setIsSidebarCollapsed((collapsed) => !collapsed)}
              aria-label={isSidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              title={isSidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            >
              <Icon name="collapse" />
            </button>
          </div>

          <button className="new-chat-button" onClick={handleNewDocumentConversation}>
            <Icon name="plus" />
            <span>New document</span>
          </button>

          <div className="recent-heading">
            <span>Document conversations</span>
            <Icon name="chevron" />
          </div>
          <div className="recent-list">
            {documentConversations.map((conversation) => (
              <button
                key={conversation.id}
                type="button"
                className={`recent-item${conversation.id === activeDocumentId ? ' active' : ''}`}
                title={conversation.title}
                aria-current={conversation.id === activeDocumentId ? 'page' : undefined}
                onClick={() => {
                  setActiveDocumentId(conversation.id);
                  setDocumentInput('');
                }}
              >
                <Icon name="file" />
                <span className="recent-title">{conversation.title}</span>
                {conversation.id === activeDocumentId && <span className="active-indicator" />}
              </button>
            ))}
            {documentConversations.length === 0 && (
              <p className="empty-search">Your document conversations will appear here</p>
            )}
          </div>

          <div className="sidebar-bottom">
            <div className="workspace-status">
              <span className="status-orb" />
              <div>
                <span className="status-label">Document workspace</span>
                <span className="status-value">Frontend preview</span>
              </div>
            </div>
            <div className="profile-row">
              <div className="profile-avatar">{registrationName.trim().charAt(0).toUpperCase()}</div>
              <div className="profile-copy">
                <span>{registrationName.trim()}</span>
                <small>{registrationEmail.trim()}</small>
              </div>
              <Icon name="chevron" />
            </div>
          </div>
        </aside>

        <main className="workspace documents-workspace">
          <header className="topbar">
            <div className="project-heading">
              <span className="breadcrumb">WORKSPACE <span>/</span> DOCUMENTS</span>
              <h1 title={activeDocumentConversation?.title ?? 'Document workspace'}>
                {activeDocumentConversation?.title ?? 'Document workspace'}
              </h1>
            </div>
            <button
              className="documents-chat-button"
              onClick={() => {
                sessionStorage.removeItem(GOOGLE_DOCS_RETURN_KEY);
                setIsDocumentsMode(false);
              }}
              aria-label="Return to chat"
              title="Return to chat"
            >
              <Icon name="message" />
              <span>Chat</span>
            </button>
          </header>

          <div className="documents-content">
            <section className="document-thread" aria-label="Document conversation">
              <div className="document-thread-heading">
                <span className="document-heading-icon"><Icon name="file" /></span>
                <div>
                  <p className="eyebrow">DOCUMENT STUDIO</p>
                  <h2>What would you like to create?</h2>
                  <p>Describe the document you need and we’ll keep your brief here.</p>
                </div>
              </div>

              {activeDocumentConversation?.messages.length ? (
                <div className="document-message-list" aria-live="polite">
                  {activeDocumentConversation.messages.map((message) => (
                    <ConversationMessage key={message.id} message={message} />
                  ))}
                </div>
              ) : (
                <div className="document-empty-state">
                  <Icon name="file" />
                  <strong>Start with a document brief</strong>
                  <span>For example: a project proposal, meeting agenda, or study guide.</span>
                </div>
              )}

              <form className="document-composer" onSubmit={handleDocumentRequest}>
                <label htmlFor="document-request">Your document brief</label>
                <textarea
                  id="document-request"
                  rows={3}
                  value={documentInput}
                  onChange={(event) => setDocumentInput(event.target.value)}
                  placeholder="Describe the document you want to create…"
                />
                <div className="document-composer-footer">
                  <span>Frontend prototype · No files are generated</span>
                  <button type="submit" disabled={!documentInput.trim()}>
                    <Icon name="send" />
                    <span>Send brief</span>
                  </button>
                </div>
              </form>
            </section>

            <aside className="document-preview" aria-label="Document preview area">
              <div className="document-preview-top">
                <span className="document-heading-icon"><Icon name="file" /></span>
                <div>
                  <span>GOOGLE DOCS PREVIEW</span>
                  <small>View-only embed</small>
                </div>
              </div>

              <form
                className="google-docs-selector"
                onSubmit={(event) => {
                  handleSelectGoogleDoc(event);
                  const docId = getGoogleDocsDocumentId(googleDocsInput.trim());
                  if (docId && isGoogleDocsConnected) {
                    void handleConvertGoogleDoc();
                  }
              }}>
                <label htmlFor="google-doc-id">Google Docs document ID or URL</label>
                <div className="google-docs-selector-controls">
                  <input
                    id="google-doc-id"
                    type="text"
                    value={googleDocsInput}
                    onChange={(event) =>
                      setGoogleDocsInput(event.target.value)
                    }
                    placeholder="Paste an ID or Google Docs link"
                    autoComplete="url"
                  />
                  <button type="submit" disabled={!googleDocsInput.trim() || isConvertingGoogleDoc} onClick = {() => setPreviewMode('draft')}>
                    {isConvertingGoogleDoc ? 'Loading…' : 'Preview'}
                  </button>
                  {selectedGoogleDocId && (
                    <button
                      className="google-docs-clear-button"
                      type="button"
                      onClick={
                        handleClearGoogleDoc
                      }
                    >
                      Clear
                    </button>
                  )}
                </div>
              </form>

              <section className="google-docs-controls" aria-label="Google Docs conversion">
                <div className="google-docs-connection" role="status" aria-live="polite">
                  <span className={`google-docs-status-dot${isGoogleDocsConnected ? ' is-connected' : ''}`} />
                  <span>
                    {googleDocsStatusError
                      ? googleDocsStatusError
                      : isGoogleDocsConnected
                        ? 'Google Docs connected'
                        : 'Connect a Google account to convert'}
                  </span>
                </div>
                <div className="google-docs-action-buttons">
                  {!isGoogleDocsConnected ? (
                    <button
                      className="google-docs-action-button"
                      type="button"
                      onClick={handleConnectGoogleDocs}
                    >
                      Connect Google
                    </button>
                  ) : (
                    <button
                      className="google-docs-action-button is-secondary"
                      type="button"
                      onClick={() => void handleDisconnectGoogleDocs()}
                    >
                      Disconnect
                    </button>
                  )}
                  {convertedGoogleDoc && (
                    <button
                      className="google-docs-action-button is-secondary"
                      type="button"
                      onClick={handleDownloadGoogleDocJson}
                    >
                      Download JSON
                    </button>
                  )}
                  {convertedGoogleDoc && (
                    <button
                      className="google-docs-action-button"
                      type="button"
                      onClick={() => void handleExportToGoogleDocs()}
                      disabled={
                        isApplyingGoogleDoc ||
                        !isGoogleDocsConnected ||
                        !getGoogleDocsDocumentId(selectedGoogleDocId)
                      }
                    >
                      {isApplyingGoogleDoc ? 'Exporting…' : 'Export to Google Docs'}
                    </button>
                  )}
                </div>
                {googleDocsError && (
                  <p className="google-docs-error" role="alert">{googleDocsError}</p>
                )}
                {googleDocsSuccess && (
                  <p className="google-docs-success" role="status">{googleDocsSuccess}</p>
                )}
                {convertedGoogleDoc && (
                  <p className="google-docs-success" role="status">
                    {lastAppliedGoogleDoc === convertedGoogleDoc
                      ? `Google Docs is up to date with “${convertedGoogleDoc.title}”.`
                      : `Local draft: “${convertedGoogleDoc.title}” (${convertedGoogleDoc.content.length} content items). Export to publish it.`}
                  </p>
                )}
              </section>

              <div className="google-docs-embed-area">
                <GoogleDocsPreview
                  documentId={selectedGoogleDocId}
                  document={convertedGoogleDoc}
                  previewMode={previewMode}
                />
              </div>

              <div className="google-docs-note">
                Prompts only update this local draft preview. Google Docs changes only when you press Export to Google Docs.
              </div>
            </aside>
          </div>
        </main>
      </div>
    );
  }

  return (
    <div className={`chat-app${isSidebarCollapsed ? ' sidebar-collapsed' : ''}`}>
      <aside className="sidebar" aria-label="Workspace navigation">
        <div className="sidebar-top">
          <div className="brand">
            <div className="brand-mark" aria-hidden="true">
              <Icon name="message" />
            </div>
            <span className="brand-name">Sumarize</span>
          </div>
          <button
            className="icon-button sidebar-toggle"
            onClick={() => setIsSidebarCollapsed((collapsed) => !collapsed)}
            aria-label={isSidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            title={isSidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            <Icon name="collapse" />
          </button>
        </div>

        <button
          className="new-chat-button"
          onClick={handleNewConversation}
          disabled={
            isSending ||
            isLoadingConversation ||
            deletingSessionId !== null ||
            isRestarting
          }
        >
          <Icon name="plus" />
          <span>New conversation</span>
        </button>

        <label className="search-box">
          <Icon name="search" />
          <input
            type="search"
            value={conversationSearch}
            onChange={(event) => setConversationSearch(event.target.value)}
            placeholder="Search conversations"
            aria-label="Search current conversation"
          />
        </label>

        <div className="recent-heading">
          <span>Recent conversations</span>
          <Icon name="chevron" />
        </div>
        <div className="recent-list">
          {visibleConversations.map((conversation) => (
            <div className="recent-row" key={conversation.session_id}>
              <button
                type="button"
                className={`recent-item${conversation.session_id === sessionId ? ' active' : ''}`}
                title={conversation.session_id}
                aria-current={conversation.session_id === sessionId ? 'page' : undefined}
                onClick={() => void handleSelectConversation(conversation)}
                disabled={
                  isSending ||
                  isLoadingConversation ||
                  deletingSessionId !== null ||
                  isRestarting
                }
              >
                <Icon name="message" />
                <span className="recent-title">{conversation.name}</span>
                {conversation.session_id === sessionId && <span className="active-indicator" />}
              </button>
              <button
                type="button"
                className="conversation-delete-button"
                aria-label={`Delete ${conversation.name}`}
                title="Delete conversation"
                onClick={() => void handleDeleteConversation(conversation)}
                disabled={
                  isSending ||
                  isLoadingConversation ||
                  deletingSessionId !== null ||
                  isRestarting
                }
              >
                <Icon name="trash" />
              </button>
            </div>
          ))}
          {visibleConversations.length === 0 && (
            <p className="empty-search">No conversations yet</p>
          )}
        </div>

        <div className="sidebar-bottom">
          <div className="workspace-status">
            <span className="status-orb" />
            <div>
              <span className="status-label">Current session</span>
              <span className="status-value">Token counts at a glance</span>
            </div>
          </div>
          <div className="profile-row">
            <div className="profile-avatar">{registrationName.trim().charAt(0).toUpperCase()}</div>
            <div className="profile-copy">
              <span>{registrationName.trim()}</span>
              <small>{registrationEmail.trim()}</small>
            </div>
            <Icon name="chevron" />
          </div>
        </div>
      </aside>

      <main className="workspace">
        <header className="topbar">
          <div className="project-heading">
            <span className="breadcrumb">WORKSPACE <span>/</span> CONVERSATION</span>
            <h1 title={conversationTitle}>{conversationTitle}</h1>
          </div>
          <div className="header-actions">
            <button
              className="documents-nav-button"
              onClick={handleOpenDocuments}
              aria-label="Documents"
              title="Documents"
            >
              <Icon name="file" />
              <span>Documents</span>
            </button>
            <div className="model-badge" aria-label={`Active model: ${model}`}>
              <span className="status-dot" aria-hidden="true" />
              <span className="model-details">
                <span className="model-label">MODEL</span>
                <span className="model-name">{model}</span>
              </span>
              <Icon name="chevron" />
            </div>
            <button
              className="restart-button"
              onClick={handleRestart}
              disabled={isRestarting || isSending}
              aria-label="Restart Python server"
              title="Restart Python server"
            >
              <Icon name="refresh" />
              <span>{isRestarting ? 'Restarting…' : 'Restart'}</span>
            </button>
          </div>
        </header>

        {restartError && (
          <div className="restart-error" role="alert">
            Could not restart server: {restartError}
          </div>
        )}

        <section className="conversation" aria-label="Conversation">
          <div className="conversation-intro">
            <div>
              <p className="eyebrow">YOUR CONVERSATION</p>
              <h2>What are we <span>working on?</span></h2>
              <p className="conversation-subtitle">
                Paste something to summarize or start with a question.
              </p>
            </div>
          </div>

          {conversationSummary && (
            <section className="conversation-summary" aria-live="polite">
              <div className="summary-icon"><Icon name="message" /></div>
              <div>
                <p className="eyebrow">CONVERSATION SUMMARY</p>
                <div className="markdown-content">
                  <MarkdownContent text={conversationSummary} />
                </div>
              </div>
            </section>
          )}

          <div className="message-list" aria-live="polite">
            {messages.map((message) => (
              <ConversationMessage key={message.id} message={message} />
            ))}
            <div ref={latestMessageRef} />
          </div>

          {messages.length === 1 && (
            <div className="starter-prompts" aria-label="Suggested prompts">
              <span className="starter-label">Try one of these</span>
              <div className="starter-list">
                {starterPrompts.map((prompt) => (
                  <button key={prompt} onClick={() => setInput(prompt)}>
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )}
        </section>

        <footer className="composer-wrap">
          <div className="composer">
            <div className="composer-box">
              <textarea
                rows={2}
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={handleKeyDown}
                disabled={isRestarting}
                placeholder="Write a message or paste text…"
                aria-label="Message your assistant"
              />
              <div className="composer-controls">
                <span className="composer-hint">Shift + Enter for a new line</span>
                <button
                  onClick={handleSend}
                  disabled={!input.trim() || isSending || isRestarting}
                  aria-label="Send message"
                  title="Send message"
                >
                  <Icon name="send" />
                </button>
              </div>
            </div>
            {requestError && <p className="request-error" role="alert">{requestError}</p>}
            <div className="composer-footer">
              <span><span className="footer-status-dot" /> Model: {model}</span>
              <span>
                {isTyping
                  ? 'Writing response…'
                  : isSending
                    ? 'Contacting Python server…'
                    : usage
                      ? `This reply · ${formatTokens(usage.total_tokens ?? 0)} tokens`
                      : 'Ready when you are'}
              </span>
            </div>
          </div>
        </footer>
      </main>

      <aside className="insights-rail" aria-label="Conversation insights">
        <div className="insights-header">
          <div className="insights-title">
            <span className="insights-icon"><Icon name="chart" /></span>
            <span>Token usage</span>
          </div>
          <span className="live-label">SESSION</span>
        </div>

        <section className="stats-card token-card">
          <div className="card-overline">THIS SESSION</div>
          <div className="total-token-value">{formatTokens(sessionTotalTokens)}</div>
          <div className="token-caption">
            {usage ? 'Tokens used so far' : 'No replies yet'}
          </div>
          <div className="token-breakdown">
            <div className="token-breakdown-item">
              <span className="token-key"><span className="token-dot input-dot" />Input</span>
              <strong>{formatTokens(sessionInputTokens)}</strong>
            </div>
            <div className="token-breakdown-item">
              <span className="token-key"><span className="token-dot output-dot" />Output</span>
              <strong>{formatTokens(sessionOutputTokens)}</strong>
            </div>
          </div>
          <div
            className="token-comparison"
            role="img"
            aria-label={`${Math.round(inputShare)} percent input tokens and ${Math.round(100 - inputShare)} percent output tokens`}
          >
            <span style={{ width: `${inputShare}%` }} />
            <span style={{ width: `${100 - inputShare}%` }} />
          </div>
        </section>

        <section className="stats-card saved-card">
          <div className="saved-card-heading">
            <span className="saved-icon"><Icon name="message" /></span>
            <span>Summary</span>
          </div>
          <div className={`summary-state${conversationSummary ? ' is-ready' : ''}`}>
            <span className="summary-state-dot"><Icon name={conversationSummary ? 'check' : 'message'} /></span>
            <span>{conversationSummary ? 'Ready' : 'Not started'}</span>
          </div>
          <p>
            {conversationSummary
              ? 'Key details from this conversation.'
              : 'A summary appears as the conversation grows.'}
          </p>
          {conversationSummary && <div className="summary-preview">{conversationSummary}</div>}
        </section>

        <section className="stats-card response-card">
          <div className="response-card-heading">
            <span className="response-icon"><Icon name="message" /></span>
            <span>Most recent reply</span>
          </div>
          <div className="response-stat">
            <span>Input</span>
            <strong>{usage?.input_tokens == null ? '—' : formatTokens(usage.input_tokens)}</strong>
          </div>
          <div className="response-stat">
            <span>Output</span>
            <strong>{usage?.output_tokens == null ? '—' : formatTokens(usage.output_tokens)}</strong>
          </div>
          <div className="response-stat">
            <span>Total</span>
            <strong>{usage?.total_tokens == null ? '—' : formatTokens(usage.total_tokens)}</strong>
          </div>
          <div className="response-footnote">
            <Icon name="check" />
            {usage ? 'Tokens reported by the model' : 'Waiting for first response'}
          </div>
        </section>

        <div className="insights-footer">
          <span className="footer-check"><Icon name="check" /></span>
          <span>Counts update after each reply</span>
        </div>
      </aside>

      <div className="compact-token-pill" aria-live="polite">
        <Icon name="chart" />
        {formatTokens(sessionTotalTokens)} tokens
      </div>
    </div>
  );
}

export default function App() {
  return GOOGLE_CLIENT_ID ? (
    <GoogleOAuthProvider clientId={GOOGLE_CLIENT_ID}>
      <ChatInterface />
    </GoogleOAuthProvider>
  ) : (
    <ChatInterface />
  );
}
