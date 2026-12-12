import { createVerify } from "node:crypto";

const ENDPOINT = "https://autobot-ebay-notifications.dboalswork24.workers.dev";
const TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token";
const PUBLIC_KEY_URL = "https://api.ebay.com/commerce/notification/v1/public_key/";

const json = (value, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { "content-type": "application/json; charset=utf-8" },
  });

function decodeBase64Json(value) {
  const binary = atob(value);
  const bytes = Uint8Array.from(binary, (c) => c.charCodeAt(0));
  return JSON.parse(new TextDecoder().decode(bytes));
}

async function challengeResponse(challengeCode, token) {
  const bytes = new TextEncoder().encode(challengeCode + token + ENDPOINT);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (b) =>
    b.toString(16).padStart(2, "0")
  ).join("");
}

async function getEbayAccessToken(env) {
  const credentials = btoa(env.EBAY_CLIENT_ID + ":" + env.EBAY_CLIENT_SECRET);
  const response = await fetch(TOKEN_URL, {
    method: "POST",
    headers: {
      authorization: "Basic " + credentials,
      "content-type": "application/x-www-form-urlencoded",
    },
    body: new URLSearchParams({
      grant_type: "client_credentials",
      scope: "https://api.ebay.com/oauth/api_scope",
    }),
  });
  if (!response.ok) throw new Error("eBay OAuth token request failed: " + response.status);
  const body = await response.json();
  if (!body.access_token) throw new Error("eBay OAuth response did not include access_token");
  return body.access_token;
}

async function verifyEbayNotification(rawBody, signatureHeader, env) {
  if (!signatureHeader) return false;

  const signatureInfo = decodeBase64Json(signatureHeader);
  if (!signatureInfo.kid || !signatureInfo.signature) return false;

  const cache = caches.default;
  const cacheKey = new Request("https://autobot-internal.invalid/ebay-public-key/" +
    encodeURIComponent(signatureInfo.kid));
  let keyResponse = await cache.match(cacheKey);

  if (!keyResponse) {
    const accessToken = await getEbayAccessToken(env);
    const response = await fetch(PUBLIC_KEY_URL + encodeURIComponent(signatureInfo.kid), {
      headers: { authorization: "Bearer " + accessToken, accept: "application/json" },
    });
    if (!response.ok) throw new Error("eBay public-key lookup failed: " + response.status);
    const keyData = await response.json();
    keyResponse = new Response(JSON.stringify(keyData), {
      headers: { "content-type": "application/json", "cache-control": "public, max-age=3600" },
    });
    await cache.put(cacheKey, keyResponse.clone());
  }

  const keyData = await keyResponse.json();
  if (!keyData.key) throw new Error("eBay public-key response did not include key");

  const publicKeyPem = keyData.key
    .replace("-----BEGIN PUBLIC KEY-----", "")
    .replace("-----END PUBLIC KEY-----", "")
    .replace(/\\s/g, "");
  const der = Uint8Array.from(atob(publicKeyPem), (c) => c.charCodeAt(0));
  const verifier = createVerify("ssl3-sha1");
  verifier.update(rawBody);
  verifier.end();
  return verifier.verify(
    "-----BEGIN PUBLIC KEY-----\\n" +
      keyData.key.replace(/-----BEGIN PUBLIC KEY-----|-----END PUBLIC KEY-----|\\s/g, "")
        .match(/.{1,64}/g).join("\\n") +
      "\\n-----END PUBLIC KEY-----",
    signatureInfo.signature,
    "base64"
  );
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "GET") {
      const challengeCode = url.searchParams.get("challenge_code");
      if (!challengeCode) return new Response("Missing challenge_code", { status: 400 });
      if (!env.EBAY_VERIFICATION_TOKEN) return new Response("Worker secret missing", { status: 500 });
      const responseHash = await challengeResponse(challengeCode, env.EBAY_VERIFICATION_TOKEN);
      return json({ challengeResponse: responseHash }, 200);
    }

    if (request.method === "POST") {
      const rawBody = await request.text();
      const signature = request.headers.get("x-ebay-signature");
      try {
        const valid = await verifyEbayNotification(rawBody, signature, env);
        if (!valid) return new Response("Invalid eBay notification signature", { status: 412 });

        const payload = JSON.parse(rawBody);
        if (payload?.metadata?.topic !== "MARKETPLACE_ACCOUNT_DELETION") {
          return new Response("Unsupported notification topic", { status: 204 });
        }

        // Autobot does not store eBay buyer/user profiles or notification payloads.
        // Do not log or persist username, userId, eiasToken, or raw notification data.
        return new Response(null, { status: 204 });
      } catch (error) {
        console.error("eBay notification validation/processing failed:", error.message);
        return new Response("Notification could not be validated", { status: 500 });
      }
    }

    return new Response("Method not allowed", { status: 405 });
  },
};
