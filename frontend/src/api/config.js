import { readFrontendConfig } from "./configValues";

export const {
  IS_DEV,
  ADS_ENABLED,
  ADSENSE_CLIENT,
  ADSENSE_SLOT,
  BACKEND_URL,
  API_URL,
  USERS_URL,
  WEBSOCKET_URL,
} = readFrontendConfig(import.meta.env);
