(() => {
  const base = new URL('.', document.currentScript.src).pathname;
  localStorage.setItem('openfilm.language', 'ko');
  document.documentElement.lang = 'ko';
  if (document.currentScript.dataset.assistant) installAssistant(base);

  function installAssistant(base) {
    const layout = 'openfilm.workspace.page.v1';
    // Use Studio's host panel contract so the AI panel participates in its layout and shortcuts.
    const listeners = new Set();
    const storedOpen = localStorage.getItem('speedcut.openfilm.assistant');
    let open = storedOpen === 'open' || storedOpen === null && innerWidth >= 1150;
    let storedLayout;
    try { storedLayout = JSON.parse(localStorage.getItem(layout)); } catch { /* use defaults */ }
    localStorage.setItem(layout, JSON.stringify({
      assets: innerWidth >= 1040, libraryDock: 'left', chatSide: 'right',
      assetsWidth: 235, libraryHeight: 280, chatWidth: 344, ...storedLayout, chat: open,
    }));
    let preferredWidth = 344;
    let side = storedLayout?.chatSide === 'left' ? 'left' : 'right';
    let bounds = null;
    let frame;
    let selection = [];
    let draft = '';
    function syncPanel() {
      if (!document.body) return;
      if (open && !frame) {
        frame = document.createElement('iframe');
        frame.src = base + 'assistant';
        frame.title = 'AI 편집';
        frame.allow = 'microphone';
        frame.setAttribute('data-studio-host-panel', '');
        document.body.appendChild(frame);
      }
      if (!frame) return;
      frame.hidden = !open;
      const width = panel.width;
      const top = document.querySelector('[data-titlebar]')?.getBoundingClientRect().bottom || 32;
      Object.assign(frame.style, {
        position: 'fixed', top: `${bounds?.top ?? top}px`, left: `${bounds?.left ?? (side === 'left' ? 0 : innerWidth - width)}px`,
        width: `${bounds?.width ?? width}px`, height: `${bounds?.height ?? innerHeight - top}px`,
        border: '0', zIndex: '32',
      });
    }
    function changed() {
      syncPanel();
      for (const listener of listeners) listener(panel);
    }
    const panel = {
      label: 'AI 편집',
      get open() { return open; },
      get width() { return open ? Math.min(preferredWidth, innerWidth) : 0; },
      get preferredWidth() { return preferredWidth; },
      get side() { return side; },
      libraryDock: 'left',
      setOpen(value) {
        open = Boolean(value);
        localStorage.setItem('speedcut.openfilm.assistant', open ? 'open' : 'closed');
        if (!open) frame?.contentWindow?.dispatchEvent(new Event('speedcut-panel-hidden'));
        changed();
      },
      setWidth(value) { preferredWidth = Math.min(560, Math.max(276, value)); changed(); },
      setBounds(value) { bounds = value; syncPanel(); },
      setPlacement(value) { side = value.side; syncPanel(); },
      onChange(listener) { listeners.add(listener); return () => listeners.delete(listener); },
    };
    function references(items) {
      return items.filter(Boolean).map(item => `${item.label} ${item.link || ''}`.trim().slice(0, 220)).slice(0, 12);
    }
    window.openfilmHost = {
      version: 1, name: '스피드컷', panel,
      onSelection(state) { selection = references([...(state.refs || []), state.range, state.moment]); },
      refer(ref) {
        draft = [draft, ...references([ref])].filter(Boolean).join(' ');
        panel.setOpen(true);
        frame?.contentWindow?.dispatchEvent(new Event('speedcut-assistant-draft'));
      },
      ask({ text, refs }) {
        draft = [text, ...references(refs)].filter(Boolean).join(' ');
        panel.setOpen(true);
        frame?.contentWindow?.dispatchEvent(new Event('speedcut-assistant-draft'));
      },
    };
    window.speedcutOpenFilmAssistant = {
      selection: () => selection,
      takeDraft: () => { const text = draft; draft = ''; return text; },
      close: () => panel.setOpen(false),
    };
    window.addEventListener('resize', changed);
    window.addEventListener('DOMContentLoaded', syncPanel, { once: true });
  }

  const browserFetch = globalThis.fetch.bind(globalThis);
  globalThis.fetch = (input, init) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    if (url.origin === location.origin && url.pathname.startsWith('/api/')) {
      url.pathname = base + url.pathname.slice(1);
      input = input instanceof Request ? new Request(url, input) : url;
      const method = init?.method || (input instanceof Request && input.method);
      if (method && !['GET', 'HEAD'].includes(method)) {
        const headers = new Headers(init?.headers || (input instanceof Request ? input.headers : undefined));
        if (!headers.has('content-type')) headers.set('content-type', 'application/json');
        init = { ...init, headers };
      }
      if ((!method || method === 'GET') && url.pathname.endsWith('/page') && url.searchParams.get('path')?.startsWith('looks/')) {
        // OpenFilm treats a missing optional color file as a 404. Keep that result inside its fetch call.
        return browserFetch(input, init).then(response => response.status === 204 ? new Response(null, { status: 404 }) : response);
      }
    }
    return browserFetch(input, init);
  };
  const BrowserSocket = globalThis.WebSocket;
  globalThis.WebSocket = class extends EventTarget {
    static CONNECTING = 0;
    static OPEN = 1;
    static CLOSING = 2;
    static CLOSED = 3;
    readyState = this.constructor.CONNECTING;
    constructor(input, protocols) {
      super();
      const url = new URL(input, location.href);
      if (!url.pathname.startsWith('/api/') || !url.pathname.endsWith('/events') && url.pathname !== '/api/events') {
        return new BrowserSocket(input, protocols);
      }
      this.stream = new EventSource(base + 'events?' + new URLSearchParams({ channel: url.pathname.slice(5) }));
      this.stream.onopen = () => {
        this.readyState = this.constructor.OPEN;
        this.emit('open', new Event('open'));
      };
      this.stream.onmessage = ({ data }) => this.emit('message', new MessageEvent('message', { data }));
      this.stream.onerror = () => this.close();
    }
    send() {} // Visibility reassignment affects the standalone Studio's app window only.
    emit(name, event) {
      this.dispatchEvent(event);
      this[`on${name}`]?.(event);
    }
    close() {
      if (this.readyState === this.constructor.CLOSED) return;
      this.stream.close();
      this.readyState = this.constructor.CLOSED;
      this.emit('close', new Event('close'));
    }
  };
})();
