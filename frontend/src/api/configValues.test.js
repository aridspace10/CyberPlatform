import assert from "node:assert/strict";
import test from "node:test";
import { readFrontendConfig } from "./configValues.js";

test("local defaults keep the API and WebSocket on localhost", () => {
  const config = readFrontendConfig({ DEV: true });
  assert.equal(config.BACKEND_URL, "http://localhost:8000");
  assert.equal(config.API_URL, "http://localhost:8000/api");
  assert.equal(config.WEBSOCKET_URL, "ws://localhost:8000");
  assert.equal(config.ADS_ENABLED, false);
});

test("hosted config uses HTTPS and trims public ad values", () => {
  const config = readFrontendConfig({
    PROD: true,
    VITE_BACKEND_URL: "https://api.example.com/",
    VITE_ADS_ENABLED: "true",
    VITE_ADSENSE_CLIENT: " ca-pub-123 ",
    VITE_ADSENSE_SLOT: " 456 ",
  });
  assert.equal(config.BACKEND_URL, "https://api.example.com");
  assert.equal(config.WEBSOCKET_URL, "wss://api.example.com");
  assert.equal(config.ADSENSE_CLIENT, "ca-pub-123");
  assert.equal(config.ADSENSE_SLOT, "456");
});

test("hosted config rejects a missing API origin or invalid flags", () => {
  assert.throws(() => readFrontendConfig({ PROD: true }), /VITE_BACKEND_URL/);
  assert.throws(
    () => readFrontendConfig({ VITE_BACKEND_URL: "https://api.example.com/path" }),
    /VITE_BACKEND_URL/,
  );
  assert.throws(
    () => readFrontendConfig({ VITE_ADS_ENABLED: "yes" }),
    /VITE_ADS_ENABLED/,
  );
});
