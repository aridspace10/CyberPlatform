export function readFrontendConfig(env) {
  if (env.VITE_ADS_ENABLED && !["true", "false"].includes(env.VITE_ADS_ENABLED)) {
    throw new Error("VITE_ADS_ENABLED must be true or false");
  }
  if (env.PROD && !env.VITE_BACKEND_URL) {
    throw new Error("VITE_BACKEND_URL is required for production builds");
  }

  const backendUrl = (env.VITE_BACKEND_URL || "http://localhost:8000").replace(/\/+$/, "");
  if (!/^https?:\/\/[^/]+$/.test(backendUrl)) {
    throw new Error("VITE_BACKEND_URL must be an HTTP(S) origin");
  }

  return {
    IS_DEV: Boolean(env.DEV),
    ADS_ENABLED: env.VITE_ADS_ENABLED === "true",
    ADSENSE_CLIENT: env.VITE_ADSENSE_CLIENT?.trim() || "",
    ADSENSE_SLOT: env.VITE_ADSENSE_SLOT?.trim() || "",
    BACKEND_URL: backendUrl,
    API_URL: `${backendUrl}/api`,
    USERS_URL: `${backendUrl}/users`,
    WEBSOCKET_URL: backendUrl.replace(/^http/, "ws"),
  };
}
