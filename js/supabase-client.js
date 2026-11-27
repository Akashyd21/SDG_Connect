(function () {
  const config = window.SDG_SUPABASE_CONFIG || {};
  const validConfig = config.url &&
    !config.url.includes("YOUR_PROJECT_ID") &&
    config.publishableKey &&
    !config.publishableKey.includes("YOUR_SUPABASE");

  if (validConfig) {
    // Migrate the temporary storage key used by the previous build so an
    // existing browser session is not lost during deployment.
    const projectRef = new URL(config.url).hostname.split(".")[0];
    const defaultStorageKey = `sb-${projectRef}-auth-token`;
    const legacySession = localStorage.getItem("sdg-connect-auth");
    if (legacySession && !localStorage.getItem(defaultStorageKey)) {
      localStorage.setItem(defaultStorageKey, legacySession);
    }
  }

  window.sdgSupabase = validConfig && window.supabase
    ? window.supabase.createClient(config.url, config.publishableKey, {
        auth: {
          persistSession: true,
          autoRefreshToken: true,
          detectSessionInUrl: true
        }
      })
    : null;

  window.sdgSupabaseEnabled = Boolean(window.sdgSupabase);
  let refreshPromise = null;

  const refreshAccessSession = async () => {
    if (!window.sdgSupabase) return null;
    if (!refreshPromise) {
      refreshPromise = window.sdgSupabase.auth.refreshSession()
        .then(result => result.data?.session || null)
        .finally(() => { refreshPromise = null; });
    }
    return refreshPromise;
  };

  // Attach the short-lived Supabase access token to API calls without ever
  // exposing the service-role key in the browser.
  window.sdgApiFetch = async function (url, options = {}) {
    const send = async (accessToken) => {
      const headers = new Headers(options.headers || {});
      if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
      return fetch(url, { ...options, headers });
    };

    let session = null;
    if (window.sdgSupabase) {
      const result = await window.sdgSupabase.auth.getSession();
      session = result.data?.session || null;
    }

    let response = await send(session?.access_token);
    // Access tokens are short-lived. Refresh once and retry the same request
    // so a dashboard left open overnight does not produce a 401 loop.
    if (response.status === 401 && window.sdgSupabase) {
      const nextSession = await refreshAccessSession();
      if (nextSession?.access_token) {
        response = await send(nextSession.access_token);
      } else {
        window.dispatchEvent(new CustomEvent("sdg-auth-expired"));
      }
    }
    return response;
  };
})();
