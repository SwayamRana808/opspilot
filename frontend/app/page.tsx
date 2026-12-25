"use client";

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";

type Workspace = { id: number; name: string; slug: string; role: string };
type Version = { id: string; number: number; status: string; job_status: string; error_code: string; can_retry: boolean; original_filename: string; indexed_at: string | null };
type DocumentRow = { id: string; title: string; original_filename: string; active_version: Version | null; latest_version: Version | null };
type Citation = { chunk_id: string; title: string; filename: string; page: string | null; section: string | null; excerpt: string };
type Message = { id: string; role: "user" | "assistant"; content: string; abstained: boolean; citations: Citation[]; created_at: string };
type Conversation = { id: string; title: string; last_message?: string };
type Trace = { request_id: string; created_at: string; provider: string; embedding_model: string; chat_model: string; status: string; error_code: string; retrieved_chunk_ids: string[]; retrieval_ms: number; generation_ms: number; input_tokens: number | null; output_tokens: number | null };

// Django answers 403 (SessionAuthentication has no 401 challenge) when a session is
// missing or expired, and also when an authenticated user lacks permission. The page
// registers this hook to re-check the session and tell those two cases apart.
let onAuthRejected: (() => void) | null = null;

async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  // Next.js canonicalizes API URLs without a trailing slash; the server-side proxy
  // restores Django's APPEND_SLASH path before forwarding the request.
  const requestPath = path.replace(/\/$/, "");
  const response = await fetch(requestPath, { ...options, credentials: "same-origin", cache: "no-store" });
  if ((response.status === 401 || response.status === 403) && !requestPath.startsWith("/api/auth/")) onAuthRejected?.();
  if (!response.ok) {
    let detail = `Request failed (${response.status}).`;
    try {
      const payload = await response.json();
      const candidate = payload.detail ?? Object.values(payload).flat().find((value) => typeof value === "string");
      if (typeof candidate === "string") detail = candidate;
    } catch { /* Keep the safe generic message for non-JSON errors. */ }
    throw new Error(detail);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export default function Home() {
  const [authenticated, setAuthenticated] = useState(false);
  const [checkingSession, setCheckingSession] = useState(true);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [csrf, setCsrf] = useState("");
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceSlug, setWorkspaceSlug] = useState("");
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [traces, setTraces] = useState<Trace[]>([]);
  const [conversationId, setConversationId] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const workspace = useMemo(() => workspaces.find((item) => item.slug === workspaceSlug), [workspaces, workspaceSlug]);

  async function ensureCsrf() {
    if (csrf) return csrf;
    const token = (await api<{ csrfToken: string }>("/api/auth/csrf/")).csrfToken;
    setCsrf(token);
    return token;
  }

  const refreshDocuments = useCallback(async (slug: string) => {
    const rows = await api<DocumentRow[]>(`/api/workspaces/${encodeURIComponent(slug)}/documents/`);
    setDocuments(rows);
  }, []);

  const refreshConversations = useCallback(async (slug: string) => {
    const rows = await api<Conversation[]>(`/api/workspaces/${encodeURIComponent(slug)}/conversations/`);
    setConversations(rows);
  }, []);

  const refreshTraces = useCallback(async (slug: string) => {
    const rows = await api<Trace[]>(`/api/workspaces/${encodeURIComponent(slug)}/traces/`);
    setTraces(rows);
  }, []);

  const loadWorkspace = useCallback(async (slug: string) => {
    setWorkspaceSlug(slug);
    setConversationId(""); setMessages([]);
    try {
      await Promise.all([refreshDocuments(slug), refreshConversations(slug), refreshTraces(slug)]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load this workspace.");
    }
  }, [refreshConversations, refreshDocuments, refreshTraces]);

  const checkSession = useCallback(async () => {
    try {
      const current = await api<{ workspaces: Workspace[] }>("/api/auth/me/");
      setAuthenticated(true);
      setWorkspaces(current.workspaces);
      const first = current.workspaces[0];
      if (first) await loadWorkspace(first.slug);
    } catch {
      setAuthenticated(false);
    } finally {
      setCheckingSession(false);
    }
  }, [loadWorkspace]);

  const resetToSignedOut = useCallback((message = "") => {
    setAuthenticated(false); setCsrf(""); setWorkspaces([]); setWorkspaceSlug(""); setDocuments([]); setConversations([]); setTraces([]); setMessages([]); setConversationId(""); setNotice("");
    setError(message);
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => { void checkSession(); }, 0);
    return () => window.clearTimeout(timer);
  }, [checkSession]);

  useEffect(() => {
    let checking = false;
    onAuthRejected = () => {
      if (checking) return;
      checking = true;
      void api("/api/auth/me/")
        .catch(() => resetToSignedOut("Your session has expired. Please sign in again."))
        .finally(() => { checking = false; });
    };
    return () => { onAuthRejected = null; };
  }, [resetToSignedOut]);

  useEffect(() => {
    if (!workspaceSlug || !documents.some((document) => ["queued", "processing"].includes(document.latest_version?.job_status ?? "") && document.latest_version?.error_code !== "queue_unavailable")) return;
    const timer = window.setInterval(() => { void refreshDocuments(workspaceSlug); }, 4000);
    return () => window.clearInterval(timer);
  }, [documents, refreshDocuments, workspaceSlug]);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true); setError(""); setNotice("");
    try {
      const token = await api<{ csrfToken: string }>("/api/auth/csrf/");
      setCsrf(token.csrfToken);
      const session = await api<{ csrfToken: string }>("/api/auth/login/", { method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": token.csrfToken }, body: JSON.stringify({ email, password }) });
      setCsrf(session.csrfToken);
      setPassword("");
      await checkSession();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Sign in failed.");
    } finally { setBusy(false); }
  }

  async function signOut() {
    setBusy(true); setError("");
    try {
      const token = await ensureCsrf();
      const response = await fetch("/api/auth/logout", { method: "POST", headers: { "X-CSRFToken": token }, credentials: "same-origin", cache: "no-store" });
      // A failed logout whose session is already gone server-side still means "signed out";
      // a 403 with a live session (e.g. CSRF rejection) must not pretend otherwise.
      const stillSignedIn = !response.ok && (await fetch("/api/auth/me", { credentials: "same-origin", cache: "no-store" })).ok;
      if (stillSignedIn) setError(`Sign out failed (${response.status}). Refresh the page and try again.`);
      else resetToSignedOut();
    } catch { setError("Sign out failed."); }
    finally { setBusy(false); }
  }

  async function uploadDocument(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fileInput = form.elements.namedItem("file") as HTMLInputElement;
    if (!fileInput.files?.[0] || !workspaceSlug) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const data = new FormData(); data.set("file", fileInput.files[0]);
      const title = (form.elements.namedItem("title") as HTMLInputElement).value;
      if (title) data.set("title", title);
      const token = await ensureCsrf();
      await api(`/api/workspaces/${encodeURIComponent(workspaceSlug)}/documents/`, { method: "POST", headers: { "X-CSRFToken": token }, body: data });
      form.reset(); setNotice("Upload accepted. Indexing will continue in the background.");
      await refreshDocuments(workspaceSlug);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Upload failed."); }
    finally { setBusy(false); }
  }

  async function documentAction(id: string, action: "retry" | "reprocess" | "delete") {
    setBusy(true); setError(""); setNotice("");
    try {
      const token = csrf || (await api<{ csrfToken: string }>("/api/auth/csrf/")).csrfToken;
      await api(`/api/documents/${id}/${action}/`, { method: action === "delete" ? "DELETE" : "POST", headers: { "X-CSRFToken": token } });
      setNotice(action === "delete" ? "Document deleted." : "Processing queued.");
      if (workspaceSlug) await refreshDocuments(workspaceSlug);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Document action failed."); }
    finally { setBusy(false); }
  }

  async function openConversation(id: string) {
    setError(""); setConversationId(id);
    try {
      const data = await api<{ messages: Message[] }>(`/api/conversations/${id}/`);
      setMessages(data.messages);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Conversation could not be opened."); }
  }

  async function newConversation() {
    if (!workspaceSlug) return;
    setError("");
    try {
      const conversation = await api<{ id: string }>(`/api/workspaces/${encodeURIComponent(workspaceSlug)}/conversations/`, {
        method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": await ensureCsrf() }, body: JSON.stringify({}),
      });
      await refreshConversations(workspaceSlug); setConversationId(conversation.id); setMessages([]);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not start a conversation."); }
  }

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = question.trim();
    if (!text || !workspaceSlug) return;
    setBusy(true); setError("");
    try {
      let id = conversationId;
      if (!id) {
        const created = await api<{ id: string }>(`/api/workspaces/${encodeURIComponent(workspaceSlug)}/conversations/`, {
          method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": await ensureCsrf() }, body: JSON.stringify({}),
        });
        id = created.id; setConversationId(id);
      }
      const response = await api<{ user_message: Message; assistant_message: Message }>(`/api/conversations/${id}/ask/`, {
        method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": await ensureCsrf() }, body: JSON.stringify({ question: text }),
      });
      setMessages((previous) => [...previous, response.user_message, response.assistant_message]); setQuestion("");
      await Promise.all([refreshConversations(workspaceSlug), refreshTraces(workspaceSlug)]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The question could not be answered.");
      await refreshTraces(workspaceSlug).catch(() => undefined);
    }
    finally { setBusy(false); }
  }

  if (checkingSession) return <main className="grid min-h-screen place-items-center p-6 text-sm text-slate-500">Checking your session…</main>;

  if (!authenticated) return (
    <main className="grid min-h-screen place-items-center px-5 py-12">
      <section className="w-full max-w-md rounded-3xl border border-slate-200 bg-white p-8 shadow-sm">
        <p className="text-xs font-bold uppercase tracking-[.2em] text-teal-700">Northstar Payments · OpsPilot</p>
        <h1 className="mt-5 text-3xl font-semibold tracking-tight">Your operations library</h1>
        <p className="mt-2 text-sm leading-6 text-slate-500">Sign in to search documents in your workspace. All sample content is fictional.</p>
        <form className="mt-8 space-y-4" onSubmit={signIn}>
          <label className="block text-sm font-medium">Email<input className="mt-1.5 w-full rounded-xl border border-slate-300 px-3 py-2.5" type="email" autoComplete="username" required value={email} onChange={(event) => setEmail(event.target.value)} /></label>
          <label className="block text-sm font-medium">Password<input className="mt-1.5 w-full rounded-xl border border-slate-300 px-3 py-2.5" type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} /></label>
          {error && <p role="alert" className="rounded-xl bg-rose-50 px-3 py-2 text-sm text-rose-800">{error}</p>}
          <button disabled={busy} className="w-full rounded-xl bg-teal-800 px-4 py-3 text-sm font-semibold text-white hover:bg-teal-700 disabled:opacity-50">{busy ? "Signing in…" : "Sign in"}</button>
        </form>
      </section>
    </main>
  );

  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[250px_minmax(0,1fr)]">
      <aside className="border-b border-slate-200 bg-[#102d37] px-5 py-6 text-white lg:min-h-screen lg:border-b-0 lg:px-4">
        <div className="flex items-center justify-between lg:block"><div><p className="text-xs font-bold uppercase tracking-[.18em] text-teal-300">OpsPilot</p><h1 className="mt-1 text-xl font-semibold">Knowledge</h1></div><button className="rounded-lg border border-white/20 px-3 py-2 text-xs text-white/80 hover:bg-white/10" onClick={() => void signOut()} disabled={busy}>Sign out</button></div>
        <p className="mt-5 rounded-xl bg-white/10 px-3 py-2 text-xs leading-5 text-teal-50">Fictional Northstar Payments workspace</p>
        <label className="mt-6 block text-xs font-semibold text-white/60">WORKSPACE<select aria-label="Workspace" value={workspaceSlug} onChange={(event) => void loadWorkspace(event.target.value)} className="mt-2 w-full rounded-lg border border-white/15 bg-[#173b46] px-3 py-2.5 text-sm text-white">{workspaces.map((item) => <option key={item.slug} value={item.slug}>{item.name}</option>)}</select></label>
        <div className="mt-8 flex items-center justify-between"><h2 className="text-xs font-bold uppercase tracking-wider text-white/60">Conversations</h2><button onClick={() => void newConversation()} className="rounded-md px-2 py-1 text-sm text-teal-200 hover:bg-white/10" aria-label="New conversation">＋</button></div>
        <nav className="mt-2 space-y-1">{conversations.map((item) => <button key={item.id} onClick={() => void openConversation(item.id)} className={`block w-full truncate rounded-lg px-3 py-2 text-left text-sm ${conversationId === item.id ? "bg-white/15 text-white" : "text-white/70 hover:bg-white/10"}`}>{item.title || item.last_message || "New conversation"}</button>)}{!conversations.length && <p className="px-3 py-2 text-xs text-white/50">Your recent chats will appear here.</p>}</nav>
        <div className="mt-10 border-t border-white/10 pt-4 text-xs leading-5 text-white/50">M1 DocQA · Evidence grounded in active workspace documents</div>
      </aside>

      <main className="min-w-0 px-4 py-6 sm:px-7 lg:px-10 lg:py-8">
        <header className="flex flex-wrap items-end justify-between gap-4"><div><p className="text-xs font-semibold uppercase tracking-[.16em] text-teal-700">Knowledge Assistant</p><h2 className="mt-1 text-2xl font-semibold tracking-tight sm:text-3xl">Ask with evidence</h2><p className="mt-1 text-sm text-slate-500">{workspace?.name ?? "Select a workspace"} · answers cite the source passage</p></div><div className="rounded-full border border-teal-200 bg-teal-50 px-3 py-1.5 text-xs font-medium text-teal-800">Synthetic data only</div></header>
        {error && <p role="alert" className="mt-5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">{error}</p>}
        {notice && <p role="status" className="mt-5 rounded-xl border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-900">{notice}</p>}

        <div className="mt-7 grid gap-6 xl:grid-cols-[minmax(0,1.25fr)_minmax(320px,.75fr)]">
          <section className="flex min-h-[620px] flex-col rounded-2xl border border-slate-200 bg-white shadow-sm">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4"><div><h3 className="font-semibold">Document chat</h3><p className="mt-0.5 text-xs text-slate-500">Only indexed, active versions are searched</p></div>{conversationId && <button className="text-xs font-medium text-teal-800 hover:underline" onClick={() => void newConversation()}>New chat</button>}</div>
            <div className="flex-1 space-y-5 overflow-y-auto p-5">
              {!messages.length && <div className="mx-auto mt-14 max-w-md text-center"><div className="mx-auto grid size-12 place-items-center rounded-2xl bg-teal-50 text-xl text-teal-800">⌕</div><h4 className="mt-4 font-semibold">Start with a document question</h4><p className="mt-2 text-sm leading-6 text-slate-500">For example: “What steps should an analyst follow when a settlement does not reconcile?”</p></div>}
              {messages.map((message) => <article key={message.id} className={`max-w-[92%] rounded-2xl px-4 py-3 ${message.role === "user" ? "ml-auto bg-[#143b47] text-white" : "bg-slate-50 text-slate-800"}`}><p className="whitespace-pre-wrap text-sm leading-6">{message.content}</p>{message.abstained && <p className="mt-2 text-xs font-medium text-amber-800">Insufficient document evidence</p>}{message.citations.map((citation) => <details key={citation.chunk_id} className="mt-3 rounded-xl border border-slate-200 bg-white p-3 text-slate-700"><summary className="cursor-pointer text-xs font-semibold text-teal-800">Source: {citation.title} · {citation.filename}{citation.page ? ` · page ${citation.page}` : ""}{citation.section ? ` · ${citation.section}` : ""}</summary><p className="mt-2 whitespace-pre-wrap text-xs leading-5 text-slate-600">{citation.excerpt}</p></details>)}</article>)}
            </div>
            <form onSubmit={ask} className="border-t border-slate-100 p-4 sm:p-5"><label htmlFor="question" className="sr-only">Ask a question about your documents</label><div className="flex items-end gap-3"><textarea id="question" value={question} onChange={(event) => setQuestion(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} rows={2} maxLength={2000} placeholder="Ask a question about your documents…" className="min-h-12 flex-1 resize-y rounded-xl border border-slate-300 px-3 py-2.5 text-sm" /><button disabled={busy || !question.trim()} className="rounded-xl bg-teal-800 px-4 py-3 text-sm font-semibold text-white hover:bg-teal-700 disabled:opacity-45">{busy ? "Working…" : "Ask"}</button></div><p className="mt-2 text-[11px] text-slate-400">Answers are limited to workspace evidence. Unsupported questions receive an abstention.</p></form>
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"><div className="flex items-start justify-between gap-3"><div><h3 className="font-semibold">Document library</h3><p className="mt-1 text-xs leading-5 text-slate-500">PDF, TXT or Markdown · up to 10 MiB · scanned PDFs are not supported</p></div><span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs text-slate-600">{documents.length} files</span></div>
            <form onSubmit={uploadDocument} className="mt-5 rounded-xl border border-dashed border-slate-300 bg-slate-50 p-4"><label className="block text-xs font-semibold text-slate-700">Add a document<input className="mt-2 block w-full text-xs file:mr-3 file:rounded-lg file:border-0 file:bg-teal-800 file:px-3 file:py-2 file:text-xs file:font-semibold file:text-white" type="file" name="file" accept=".pdf,.txt,.md,.markdown,application/pdf,text/plain,text/markdown" required /></label><input name="title" placeholder="Display title (optional)" maxLength={240} className="mt-3 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm" /><button disabled={busy} className="mt-3 w-full rounded-lg bg-[#143b47] px-3 py-2.5 text-sm font-semibold text-white hover:bg-[#1d5360] disabled:opacity-50">{busy ? "Please wait…" : "Upload and index"}</button></form>
            <div className="mt-5 space-y-3">{documents.map((document) => { const version = document.latest_version; const state = version?.job_status ?? "not indexed"; const queueError = version?.error_code === "queue_unavailable"; const stalled = state === "processing" && version?.can_retry === true; const retryable = state === "failed" || queueError || stalled; return <article key={document.id} className="rounded-xl border border-slate-200 p-3.5"><div className="flex items-start justify-between gap-2"><div className="min-w-0"><h4 className="truncate text-sm font-semibold">{document.title}</h4><p className="mt-1 truncate text-xs text-slate-500">{version?.original_filename ?? document.original_filename}{version ? ` · v${version.number}` : ""}</p></div><span className={`shrink-0 rounded-full px-2 py-1 text-[10px] font-semibold uppercase tracking-wide ${state === "succeeded" ? "bg-emerald-50 text-emerald-800" : state === "failed" ? "bg-rose-50 text-rose-800" : "bg-amber-50 text-amber-800"}`}>{state}</span></div>{version?.error_code && <p className="mt-2 text-xs text-rose-700">Processing failed ({version.error_code}).</p>}<div className="mt-3 flex flex-wrap gap-x-3 gap-y-2 text-xs font-medium text-teal-800"><button onClick={() => void documentAction(document.id, retryable ? "retry" : "reprocess")} disabled={busy || (state === "queued" && !queueError) || (state === "processing" && !stalled)} className="hover:underline disabled:text-slate-400">{retryable ? "Retry" : "Reprocess"}</button><button onClick={() => void documentAction(document.id, "delete")} disabled={busy} className="text-slate-500 hover:text-rose-700">Delete</button></div></article>; })}{!documents.length && <p className="rounded-xl bg-slate-50 px-4 py-6 text-center text-sm text-slate-500">No documents yet. Upload a synthetic procedure to get started.</p>}</div>
            <div className="mt-7 border-t border-slate-100 pt-5"><div className="flex items-baseline justify-between"><h3 className="text-sm font-semibold">Recent diagnostics</h3><span className="text-[10px] text-slate-400">metadata only</span></div><div className="mt-3 space-y-2">{traces.slice(0, 3).map((trace) => <article key={trace.request_id} className="rounded-lg bg-slate-50 px-3 py-2.5"><div className="flex items-center justify-between text-xs"><span className="font-medium text-slate-700">{trace.status === "failed" ? `Failed · ${trace.error_code}` : trace.chat_model}</span><span className="text-slate-400">{new Date(trace.created_at).toLocaleTimeString()}</span></div><p className="mt-1 text-[11px] text-slate-500">{trace.retrieved_chunk_ids.length} chunks · retrieval {trace.retrieval_ms} ms · generation {trace.generation_ms} ms</p><p className="mt-1 truncate font-mono text-[10px] text-slate-400">request {trace.request_id}</p></article>)}{!traces.length && <p className="rounded-lg bg-slate-50 px-3 py-3 text-xs text-slate-500">Assistant requests will appear here. Prompts and document text are not stored in traces.</p>}</div></div>
          </section>
        </div>
        <footer className="mt-6 text-center text-xs text-slate-400">OpsPilot is a portfolio demo for fictional Northstar Payments. It does not perform financial actions.</footer>
      </main>
    </div>
  );
}
