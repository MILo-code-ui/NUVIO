import { useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";

type User = { username: string };
type ChatMessage = { role: "user" | "assistant"; content: string; createdAt: number; sources?: { title: string; url: string }[] };
type Conversation = { id: string; title: string; messages: ChatMessage[]; updatedAt: number };
type SearchResult = { title: string; url: string; description: string };

const API = (import.meta.env.VITE_API_URL || "").replace(/\/$/, "");
const API_ENABLED = Boolean(API) || import.meta.env.DEV;
const request = async (path: string, init: RequestInit = {}) => {
  if (!API_ENABLED) throw new Error("The NUVIO backend is not configured. Set VITE_API_URL to your backend URL and rebuild the frontend.");
  const response = await fetch(`${API}/api${path}`, {
    ...init,
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(init.headers || {}) }
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);
  return data;
};

function Logo({ small = false }: { small?: boolean }) {
  return <div className={`brand ${small ? "brand-small" : ""}`}>
    <svg viewBox="0 0 44 44" aria-hidden="true">
      <path d="M22 3 41 22 22 41 3 22 22 3Z" stroke="url(#ng)" strokeWidth="2.8" fill="none"/>
      <path d="m22 11 11 11-11 11-11-11 11-11Z" stroke="url(#ng)" strokeWidth="2.8" fill="none"/>
      <circle cx="22" cy="22" r="3.4" fill="#75dcff"/>
      <defs><linearGradient id="ng" x1="3" y1="3" x2="41" y2="41"><stop stopColor="#48d5ff"/><stop offset="1" stopColor="#9875ff"/></linearGradient></defs>
    </svg>
    <span>NUVIO</span>
  </div>;
}

const starters = [
  { icon: "⌘", title: "Code with me", detail: "Build, debug and understand code", prompt: "Help me plan and build a coding project." },
  { icon: "⌕", title: "Research a topic", detail: "Explore the public web", prompt: "Help me research a topic and find reliable sources." },
  { icon: "∑", title: "Learn something", detail: "Math, science and languages", prompt: "Teach me a topic step by step." },
  { icon: "✳", title: "Create something", detail: "Ideas, writing and planning", prompt: "Help me develop a creative idea." }
];

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [authMode, setAuthMode] = useState<"login" | "register">("register");
  const [showAuth, setShowAuth] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const [authError, setAuthError] = useState("");
  const [page, setPage] = useState("Chat");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState("");
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<SearchResult[]>([]);
  const [searchBusy, setSearchBusy] = useState(false);
  const [repo, setRepo] = useState("");
  const [repoInfo, setRepoInfo] = useState<any>(null);
  const [repoFiles, setRepoFiles] = useState<{path:string;size:number}[]>([]);
  const [filePreview, setFilePreview] = useState<{path:string;content:string;html_url:string} | null>(null);
  const [repoBusy, setRepoBusy] = useState(false);
  const [fileBusy, setFileBusy] = useState(false);
  const [health, setHealth] = useState<any>(null);

  const active = conversations.find(c => c.id === activeId) || null;
  const messages = active?.messages || [];

  useEffect(() => {
    if (!API_ENABLED) {
      setHealth({ status: "offline" });
      return;
    }
    request("/auth/me").then(data => setUser(data.user || null)).catch(() => setUser(null));
    request("/health").then(setHealth).catch(() => setHealth({ status: "offline" }));
  }, []);

  useEffect(() => {
    if (!user) return;
    request("/conversations").then(data => {
      setConversations(data.conversations || []);
      if (data.conversations?.length) setActiveId(data.conversations[0].id);
    }).catch(e => setError(e.message));
  }, [user]);

  const sortedConversations = useMemo(() => [...conversations].sort((a,b) => b.updatedAt-a.updatedAt), [conversations]);

  async function authenticate(e: FormEvent) {
    e.preventDefault(); setAuthError(""); setAuthBusy(true);
    try {
      const data = await request(`/auth/${authMode}`, { method: "POST", body: JSON.stringify({ username, password }) });
      setUser(data.user); setPassword("");
    } catch (e) { setAuthError(e instanceof Error ? e.message : "Unable to sign in."); }
    finally { setAuthBusy(false); }
  }

  async function logout() {
    try { await request("/auth/logout", { method: "POST" }); } finally {
      setUser(null); setConversations([]); setActiveId(""); setPage("Chat");
    }
  }

  async function newChat() {
    setError("");
    try {
      const data = await request("/conversations", { method: "POST", body: JSON.stringify({ title: "New conversation" }) });
      setConversations(prev => [data.conversation, ...prev]); setActiveId(data.conversation.id); setPage("Chat"); setSidebarOpen(false);
    } catch (e) { setError(e instanceof Error ? e.message : "Could not create conversation."); }
  }

  async function sendMessage(text = draft) {
    const content = text.trim();
    if (!content || busy) return;
    setDraft(""); setError(""); setPage("Chat");
    let conversation = active;
    try {
      if (!conversation) {
        const created = await request("/conversations", { method: "POST", body: JSON.stringify({ title: content.slice(0, 55) }) });
        conversation = created.conversation as Conversation;
        setConversations(prev => [conversation as Conversation, ...prev]); setActiveId((conversation as Conversation).id);
      }
      const currentConversation = conversation as Conversation;
      const userMessage: ChatMessage = { role: "user", content, createdAt: Date.now() };
      const optimistic: Conversation = { ...currentConversation, title: currentConversation.messages.length ? currentConversation.title : content.slice(0, 55), messages: [...currentConversation.messages, userMessage], updatedAt: Date.now() };
      setConversations(prev => [optimistic, ...prev.filter(c => c.id !== optimistic.id)]);
      setBusy(true);
      const data = await request("/chat", { method: "POST", body: JSON.stringify({ conversation_id: currentConversation.id, message: content }) });
      const answer: ChatMessage = { role: "assistant", content: data.answer, createdAt: Date.now(), sources: data.sources || [] };
      setConversations(prev => prev.map(c => c.id === currentConversation.id ? { ...c, messages: [...c.messages, answer], updatedAt: Date.now() } : c));
    } catch (e) {
      const failedConversationId = conversation?.id;
      if (failedConversationId) setConversations(prev => prev.map(c => c.id === failedConversationId ? { ...c, messages: c.messages.filter((m, i) => !(i === c.messages.length - 1 && m.role === "user" && m.content === content)) } : c));
      setError(e instanceof Error ? e.message : "The assistant could not respond.");
    } finally { setBusy(false); }
  }

  async function searchWeb(e: FormEvent) {
    e.preventDefault(); if (!searchQuery.trim()) return;
    setSearchBusy(true); setError(""); setSearchResults([]);
    try { const data = await request("/web/search", { method: "POST", body: JSON.stringify({ query: searchQuery }) }); setSearchResults(data.results || []); }
    catch (e) { setError(e instanceof Error ? e.message : "Web search failed."); }
    finally { setSearchBusy(false); }
  }

  async function inspectRepo(e: FormEvent) {
    e.preventDefault(); if (!repo.trim()) return;
    setRepoBusy(true); setError(""); setRepoInfo(null);
    try {
      const name = repo.trim();
      const info = await request(`/github/repository?name=${encodeURIComponent(name)}`);
      const tree = await request(`/github/tree?name=${encodeURIComponent(name)}`);
      setRepoInfo(info); setRepoFiles(tree.files || []); setFilePreview(null);
    } catch (e) { setError(e instanceof Error ? e.message : "Could not inspect repository."); }
    finally { setRepoBusy(false); }
  }

  async function openRepoFile(path: string) {
    setFileBusy(true); setError(""); setFilePreview(null);
    try {
      const data = await request(`/github/file?name=${encodeURIComponent(repo.trim())}&path=${encodeURIComponent(path)}`);
      setFilePreview(data);
    } catch (e) { setError(e instanceof Error ? e.message : "Could not load source file."); }
    finally { setFileBusy(false); }
  }

  function askAboutFile() {
    if (!filePreview) return;
    const excerpt = filePreview.content.slice(0, 8000);
    setDraft(`Please review this file from ${repo.trim()} (${filePreview.path}). Explain its purpose, identify bugs or improvements, and suggest a safe patch.\n\n\`\`\`\n${excerpt}\n\`\`\``);
    setPage("Chat");
  }

  if (!user && !showAuth) return <div className="landing-page">
    <div className="landing-orb landing-orb-one" /><div className="landing-orb landing-orb-two" />
    <header className="landing-nav"><Logo /><nav><a href="#capabilities">Capabilities</a><a href="#how-it-works">How it works</a></nav><button className="landing-signin" onClick={()=>{setAuthMode("login");setShowAuth(true);}}>Sign in <span>↗</span></button></header>
    <main className="landing-main">
      <div className="landing-kicker"><span className="live-dot" /> A NEW KIND OF AI WORKSPACE <span className="kicker-line" /></div>
      <h1>Make room for<br/><span>what’s next.</span></h1>
      <p className="landing-subtitle">One thoughtful space to explore ideas, research the web, learn new things and bring your projects to life.</p>
      <div className="landing-actions"><button className="landing-primary" onClick={()=>{setAuthMode("register");setShowAuth(true);}}>Enter NUVIO <span>→</span></button><a className="landing-secondary" href="#capabilities">Explore what you can do <span>↓</span></a></div>
      <div className="landing-preview">
        <div className="preview-top"><div className="preview-brand"><Logo small /></div><div className="preview-status"><i/> YOUR CREATIVE SPACE</div></div>
        <div className="preview-content"><div className="preview-side"><span className="preview-side-logo">◇</span><i/><i/><i/><i/></div><div className="preview-center"><span className="preview-overline">A LITTLE MORE POSSIBLE</span><b>Where will your<br/><em>curiosity</em> take you?</b><div className="preview-prompt"><span>Ask, imagine, build…</span><span className="preview-send">↑</span></div><div className="preview-chips"><span>⌘ &nbsp; Code</span><span>⌕ &nbsp; Research</span><span>∑ &nbsp; Learn</span></div></div></div>
      </div>
      <div className="landing-scroll-note"><span/> SCROLL TO EXPLORE <span/></div>
    </main>
    <section className="landing-capabilities" id="capabilities"><div className="section-intro"><span className="eyebrow">ONE WORKSPACE. MANY DIRECTIONS.</span><h2>From first thought<br/>to <span>finished work.</span></h2><p>Bring your questions and your curiosity. NUVIO gives you a focused place to make progress.</p></div><div className="capability-grid">
      <article><span>⌘</span><small>01 / BUILD</small><h3>Code with clarity.</h3><p>Explore repositories, understand source files and work through coding problems.</p></article>
      <article><span>⌕</span><small>02 / DISCOVER</small><h3>Research deeper.</h3><p>Explore public web information and follow sources back to where they began.</p></article>
      <article><span>∑</span><small>03 / LEARN</small><h3>Keep learning.</h3><p>Break down difficult ideas, practice new skills and follow your questions.</p></article>
      <article><span>✳</span><small>04 / CREATE</small><h3>Make it real.</h3><p>Shape ideas into plans, drafts and projects—one step at a time.</p></article>
    </div></section>
    <section className="landing-bottom" id="how-it-works"><span className="eyebrow">YOUR NEXT IDEA STARTS HERE</span><h2>Curiosity has<br/><span>a place to go.</span></h2><button className="landing-primary" onClick={()=>{setAuthMode("register");setShowAuth(true);}}>Get started with NUVIO <span>→</span></button><p>NUVIO is in private alpha. Features are still being developed.</p></section>
    <footer className="landing-footer"><Logo small/><span>© 2026 NUVIO · Built for curious minds.</span><a href="https://github.com/MILo-code-ui/NUVIO" target="_blank" rel="noreferrer">View on GitHub ↗</a></footer>
  </div>;

  if (!user) return <div className="auth-screen">
    <div className="auth-glow" />
    <div className="auth-card">
      <Logo />
      <div className="eyebrow">PRIVATE ALPHA</div>
      <h1>{authMode === "register" ? "Your space to explore." : "Welcome back."}</h1>
      <p className="muted">One AI workspace for ideas, research and building.</p>
      {!API_ENABLED && <div className="error-banner">Account access is unavailable until the NUVIO backend is configured. Set <code>VITE_API_URL</code> for the Pages deployment and rebuild.</div>}
      <form onSubmit={authenticate} className="auth-form">
        <label>Username<input value={username} onChange={e=>setUsername(e.target.value)} minLength={3} maxLength={24} autoComplete="username" required placeholder="Choose a username" /></label>
        <label>Password<input type="password" value={password} onChange={e=>setPassword(e.target.value)} minLength={10} autoComplete={authMode === "register" ? "new-password" : "current-password"} required placeholder="At least 10 characters" /></label>
        {authError && <div className="error-banner">{authError}</div>}
        <button className="primary-button full" disabled={authBusy || !API_ENABLED}>{authBusy ? "Please wait…" : authMode === "register" ? "Create alpha account" : "Sign in"}</button>
      </form>
      <button className="text-button" onClick={()=>{setAuthMode(authMode==="register"?"login":"register");setAuthError("");}}>
        {authMode === "register" ? "Already have an account? Sign in" : "New to NUVIO? Create an account"}
      </button>
      <p className="fine-print">Private alpha. Use a unique password and do not enter confidential information.</p>
    </div>
  </div>;

  return <div className="app-shell">
    <aside className={`sidebar ${sidebarOpen ? "sidebar-open" : ""}`}>
      <div className="sidebar-head"><Logo /><button className="icon-button mobile-only" onClick={()=>setSidebarOpen(false)}>×</button></div>
      <button className="new-chat" onClick={newChat}><span>＋</span> New conversation</button>
      <div className="side-label">WORKSPACE</div>
      {["Chat","Web research","GitHub","Projects","Settings"].map((item,i)=><button key={item} className={`nav-item ${page===item?"selected":""}`} onClick={()=>{setPage(item);setSidebarOpen(false);setError("");}}>
        <span className="nav-icon">{["◉","⌕","⌘","▦","⚙"][i]}</span>{item}
      </button>)}
      <div className="side-label history-label">RECENT CONVERSATIONS</div>
      <div className="history-list">{sortedConversations.slice(0,12).map(c=><button key={c.id} className={`history-item ${c.id===activeId?"history-active":""}`} onClick={()=>{setActiveId(c.id);setPage("Chat");setSidebarOpen(false);}}>{c.title || "New conversation"}</button>)}</div>
      <div className="sidebar-bottom">
        <div className="connection"><span className={health?.model_ready?"dot online":"dot"} /> <div><b>NUVIO Alpha</b><small>{health?.model_ready?"Model connected":"Model not configured"}</small></div></div>
        <div className="account-row"><div className="avatar">{user.username.slice(0,1).toUpperCase()}</div><div className="account-name">{user.username}<small>Alpha account</small></div><button className="icon-button" title="Sign out" onClick={logout}>↪</button></div>
      </div>
    </aside>
    {sidebarOpen && <button className="scrim" onClick={()=>setSidebarOpen(false)} aria-label="Close menu" />}
    <main className="main">
      <header className="topbar"><button className="icon-button mobile-only" onClick={()=>setSidebarOpen(true)} aria-label="Open navigation">☰</button><div className="topbar-title"><span>{page === "Chat" ? (active?.title || "New conversation") : page}</span><small>{page === "Chat" ? "A clear space to think, create and solve" : "NUVIO workspace"}</small></div><div className="topbar-actions">{page === "Chat" && <button className="topbar-new-chat" onClick={newChat}>＋ <span>New chat</span></button>}<div className="alpha-pill"><i /> PRIVATE ALPHA</div></div></header>
      {error && <div className="global-error">{error}<button onClick={()=>setError("")}>Dismiss</button></div>}
      {page === "Chat" && <section className="chat-layout">
        <div className="chat-scroll">
          {messages.length===0 ? <div className="welcome">
            <div className="welcome-mark"><Logo /></div><div className="eyebrow">YOUR AI WORKSPACE</div>
            <h1>What will you <span>discover today?</span></h1>
            <p className="welcome-copy">Think clearly. Explore the web. Build something remarkable.</p>
            <div className="starter-grid">{starters.map(s=><button className="starter" key={s.title} onClick={()=>setDraft(s.prompt)}><span className="starter-icon">{s.icon}</span><b>{s.title}</b><small>{s.detail}</small><span className="starter-arrow">↗</span></button>)}</div>
          </div> : <div className="messages">{messages.map((m,i)=><article className={`message ${m.role}`} key={i}><div className="message-avatar">{m.role==="user" ? user.username.slice(0,1).toUpperCase() : "N"}</div><div className="message-body"><b>{m.role==="user"?user.username:"NUVIO"}</b><p className="message-content">{m.content}</p>{m.sources?.length ? <div className="sources"><b>Sources</b>{m.sources.map(s=><a key={s.url} href={s.url} target="_blank" rel="noreferrer">{s.title} ↗</a>)}</div>:null}</div></article>)}{busy&&<div className="thinking"><span/> NUVIO is thinking…</div>}</div>}
        </div>
        <div className="composer-wrap">{health && !health.model_ready && <div className="model-notice"><span className="notice-dot" /> The chat model is not connected yet. The interface is ready; a server-side model endpoint is still required.</div>}<form className="composer" onSubmit={e=>{e.preventDefault();sendMessage();}}><textarea value={draft} onChange={e=>setDraft(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();sendMessage();}}} placeholder="Message NUVIO…" rows={2} aria-label="Message NUVIO" /><div className="composer-foot"><span>Enter to send · Shift + Enter for a new line</span><button className="send-button" disabled={!draft.trim()||busy} aria-label="Send message">{busy ? "…" : "↑"}</button></div></form><p className="disclaimer">NUVIO can make mistakes. Check important information. Never share passwords or secrets.</p></div>
      </section>}
      {page === "Web research" && <section className="tool-page"><div className="tool-heading"><span className="tool-symbol">⌕</span><div className="eyebrow">NUVIO RESEARCH</div><h1>Explore the open web.</h1><p>Search public web pages and open original sources.</p></div><form className="search-form" onSubmit={searchWeb}><input value={searchQuery} onChange={e=>setSearchQuery(e.target.value)} placeholder="What would you like to research?" /><button className="primary-button" disabled={searchBusy}>{searchBusy?"Searching…":"Search web"}</button></form><div className="result-list">{searchResults.map(r=><article className="result-card" key={r.url}><a href={r.url} target="_blank" rel="noreferrer">{r.title} ↗</a><small>{r.url}</small><p>{r.description}</p></article>)}</div><p className="fine-print">Search availability depends on the server's configured search provider.</p></section>}
      {page === "GitHub" && <section className="tool-page"><div className="tool-heading"><span className="tool-symbol">⌘</span><div className="eyebrow">NUVIO DEVELOPER</div><h1>Build with GitHub.</h1><p>Inspect public repositories, browse source files and prepare code questions for NUVIO.</p></div><form className="search-form" onSubmit={inspectRepo}><input value={repo} onChange={e=>setRepo(e.target.value)} placeholder="owner/repository (e.g. facebook/react)" /><button className="primary-button" disabled={repoBusy}>{repoBusy?"Loading…":"Inspect repository"}</button></form>{repoInfo&&<article className="repo-card"><div className="repo-title"><b>{repoInfo.full_name}</b><span>{repoInfo.private?"Private":"Public"}</span></div><p>{repoInfo.description || "No description provided."}</p><div className="repo-stats">★ {repoInfo.stars} &nbsp;⑂ {repoInfo.forks} &nbsp; {repoInfo.language || "Unknown language"}</div><a href={repoInfo.html_url} target="_blank" rel="noreferrer">Open on GitHub ↗</a></article>}{repoFiles.length>0&&<div className="file-browser"><b>Repository files</b><p>Select a source file to preview it.</p><div className="file-list">{repoFiles.map(file=><button key={file.path} onClick={()=>openRepoFile(file.path)} className={filePreview?.path===file.path?"file-selected":""}>{file.path}<small>{file.size.toLocaleString()} bytes</small></button>)}</div></div>}{fileBusy&&<p className="fine-print">Loading file…</p>}{filePreview&&<div className="file-preview"><div className="file-preview-head"><b>{filePreview.path}</b><button className="primary-button" onClick={askAboutFile}>Ask NUVIO about this file</button></div><pre>{filePreview.content}</pre></div>}<div className="notice-card"><b>GitHub permissions</b><p>NUVIO currently reads public repositories only. Private repository access and writing commits or pull requests need a dedicated GitHub App authorization and your explicit approval. Never paste a personal access token into chat.</p></div></section>}
      {page === "Projects" && <section className="tool-page"><div className="tool-heading"><span className="tool-symbol">▦</span><div className="eyebrow">YOUR WORKSPACE</div><h1>Projects</h1><p>Organize coding, research and creative work in one place.</p></div><div className="notice-card"><b>Project workspaces are coming next.</b><p>Your conversations are saved to your alpha account. Dedicated project folders, attachments and shared workspaces are not enabled yet.</p></div></section>}
      {page === "Settings" && <section className="tool-page"><div className="tool-heading"><span className="tool-symbol">⚙</span><div className="eyebrow">PREFERENCES</div><h1>Settings</h1><p>NUVIO account and service information.</p></div><div className="settings-card"><div><b>Signed in as</b><span>{user.username}</span></div><div><b>Model status</b><span>{health?.model_ready?"Connected":"Not configured"}</span></div><div><b>Web search</b><span>{health?.web_search_ready?"Available":"Not configured"}</span></div><div><b>Version</b><span>NUVIO Alpha 0.2.0</span></div><button className="secondary-button" onClick={logout}>Sign out</button></div></section>}
    </main>
  </div>;
}