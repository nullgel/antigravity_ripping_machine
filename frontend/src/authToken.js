// Optional API-token support. If the backend has AGRM_API_TOKEN set it answers 401 until a token
// is supplied; we then ask once, remember it in localStorage and cookie, and attach it to every /api request
// and to the telemetry WebSocket. With auth disabled on the server or on trusted LAN, this module is transparent.

export const TOKEN_KEY = 'agrm_token';

// On initial script load, check if token was supplied in the URL query string (?token=... or ?auth=...)
try {
  if (typeof window !== 'undefined' && window.location && window.location.search) {
    const params = new URLSearchParams(window.location.search);
    const tokenFromUrl = params.get('token') || params.get('auth');
    if (tokenFromUrl && tokenFromUrl.trim()) {
      const cleanToken = tokenFromUrl.trim();
      try {
        localStorage.setItem(TOKEN_KEY, cleanToken);
      } catch (e) {
        console.warn('Unable to persist token to localStorage', e);
      }
      try {
        document.cookie = `${TOKEN_KEY}=${encodeURIComponent(cleanToken)}; path=/; max-age=31536000; SameSite=Lax`;
      } catch (e) {
        console.warn('Unable to set auth cookie', e);
      }
      // Strip token from address bar so it does not persist in history / TV bookmarks
      params.delete('token');
      params.delete('auth');
      const remaining = params.toString();
      const cleanUrl = window.location.pathname + (remaining ? `?${remaining}` : '') + window.location.hash;
      window.history.replaceState({}, document.title, cleanUrl);
    }
  }
} catch (err) {
  console.warn('Error processing URL auth token', err);
}

export const getToken = () => {
  try {
    const stored = localStorage.getItem(TOKEN_KEY);
    if (stored) return stored;
  } catch {}
  try {
    const match = document.cookie.match(new RegExp('(^|;\\s*)' + TOKEN_KEY + '=([^;]*)'));
    if (match) return decodeURIComponent(match[2]);
  } catch {}
  return '';
};

export const setToken = (token) => {
  try {
    if (token) {
      const val = token.trim();
      localStorage.setItem(TOKEN_KEY, val);
      document.cookie = `${TOKEN_KEY}=${encodeURIComponent(val)}; path=/; max-age=31536000; SameSite=Lax`;
    } else {
      localStorage.removeItem(TOKEN_KEY);
      document.cookie = `${TOKEN_KEY}=; path=/; max-age=0; SameSite=Lax`;
    }
  } catch {}
};

export async function copyTextToClipboard(text) {
  if (typeof window === 'undefined') return false;

  // 1. Modern Clipboard API (available in secure contexts: HTTPS / localhost)
  if (window.isSecureContext && navigator?.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (e) {
      console.warn('navigator.clipboard.writeText failed, falling back to execCommand', e);
    }
  }

  // 2. Fallback for non-secure contexts (e.g. LAN IP HTTP access http://192.168.x.x:8088)
  try {
    const textArea = document.createElement('textarea');
    textArea.value = text;
    textArea.setAttribute('readonly', '');
    textArea.style.position = 'fixed';
    textArea.style.top = '-9999px';
    textArea.style.left = '-9999px';
    textArea.style.opacity = '0';
    document.body.appendChild(textArea);
    textArea.focus();
    textArea.select();
    textArea.setSelectionRange(0, text.length);
    const successful = document.execCommand('copy');
    document.body.removeChild(textArea);
    return successful;
  } catch (err) {
    console.error('Clipboard copy failed:', err);
    return false;
  }
}

let modalShown = false;

export function showAuthModal() {
  if (modalShown || document.getElementById('agrm-auth-modal')) return;
  modalShown = true;

  const modal = document.createElement('div');
  modal.id = 'agrm-auth-modal';
  modal.style.cssText = [
    'position: fixed',
    'inset: 0',
    'z-index: 999999',
    'background: rgba(11, 15, 25, 0.88)',
    'backdrop-filter: blur(8px)',
    'display: flex',
    'align-items: center',
    'justify-content: center',
    'font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif',
    'padding: 16px',
    'box-sizing: border-box',
  ].join(';');

  modal.innerHTML = `
    <div style="background: #1e293b; border: 1px solid #334155; border-radius: 16px; padding: 28px; width: 100%; max-width: 440px; box-shadow: 0 20px 25px -5px rgba(0,0,0,0.5); text-align: center; color: #f8fafc; box-sizing: border-box;">
      <div style="width: 48px; height: 48px; border-radius: 12px; background: rgba(59, 130, 246, 0.15); border: 1px solid rgba(59, 130, 246, 0.3); display: inline-flex; align-items: center; justify-content: center; color: #60a5fa; margin-bottom: 16px;">
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3" y="11" width="18" height="11" rx="2" ry="2"></rect>
          <path d="M7 11V7a5 5 0 0 1 10 0v4"></path>
        </svg>
      </div>
      <h2 style="margin: 0 0 8px 0; font-size: 20px; font-weight: 600; color: #f8fafc;">Authentication Required</h2>
      <p style="margin: 0 0 20px 0; font-size: 14px; color: #94a3b8; line-height: 1.5;">This AGRM server requires an API token. Enter your access token below to connect:</p>
      <input type="password" id="agrm-auth-input" placeholder="Enter AGRM API Token..." style="width: 100%; box-sizing: border-box; background: #0f172a; border: 1px solid #334155; border-radius: 8px; padding: 12px 14px; color: #f8fafc; font-size: 15px; margin-bottom: 16px; outline: none;" />
      <div style="display: flex; gap: 10px;">
        <button type="button" id="agrm-auth-submit" style="flex: 1; background: #2563eb; color: #ffffff; border: none; border-radius: 8px; padding: 12px; font-size: 15px; font-weight: 600; cursor: pointer; transition: background 0.2s;">Log In</button>
        <button type="button" id="agrm-auth-cancel" style="background: transparent; color: #94a3b8; border: 1px solid #334155; border-radius: 8px; padding: 12px 18px; font-size: 14px; font-weight: 500; cursor: pointer;">Cancel</button>
      </div>
      <p style="margin: 16px 0 0 0; font-size: 12px; color: #64748b; line-height: 1.4;">
        Tip for TV browsers: You can also open <br/><code style="color: #93c5fd; word-break: break-all;">${typeof window !== 'undefined' ? window.location.origin : ''}/?token=YOUR_TOKEN</code>
      </p>
    </div>
  `;

  document.body.appendChild(modal);
  const input = document.getElementById('agrm-auth-input');
  const submit = document.getElementById('agrm-auth-submit');

  const doSubmit = () => {
    const val = input.value.trim();
    if (val) {
      setToken(val);
      window.location.reload();
    }
  };

  submit.onclick = doSubmit;
  const cancel = document.getElementById('agrm-auth-cancel');
  if (cancel) {
    cancel.onclick = () => {
      try { modal.remove(); } catch {}
      modalShown = false;
    };
  }
  input.onkeydown = (e) => {
    if (e.key === 'Enter') doSubmit();
  };
  setTimeout(() => {
    try { input.focus(); } catch {}
  }, 100);
}

export function installAuthFetch() {
  const originalFetch = window.fetch.bind(window);
  window.fetch = async (input, init = {}) => {
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    const isApi = url.startsWith('/api');
    const token = getToken();
    if (isApi && token) {
      const headers = new Headers(init.headers || (typeof input !== 'string' ? input.headers : undefined));
      headers.set('Authorization', `Bearer ${token}`);
      init = { ...init, headers };
    }
    const res = await originalFetch(input, init);
    if (isApi && res.status === 401 && !modalShown) {
      showAuthModal();
    }
    return res;
  };
}
