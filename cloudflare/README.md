# Cloudflare eBay notification Worker

Worker source: `cloudflare/ebay-notifications-worker.js`

## Required Cloudflare Worker secrets

Add these under Worker > Settings > Variables and Secrets. All three must be Secrets:

- `EBAY_VERIFICATION_TOKEN`: the exact private token already created for this Worker. Use the same value in eBay's Marketplace Account Deletion notification settings.
- `EBAY_CLIENT_ID`: the eBay **Production App ID** from the same production keyset as the Cert ID.
- `EBAY_CLIENT_SECRET`: the matching eBay **Production Cert ID**.

Never commit these values to GitHub or send them in chat.

## Runtime compatibility

The Worker imports `node:crypto` to match eBay's official Event Notification SDK signature-verification algorithm. In Worker Settings > Runtime, enable the `nodejs_compat` compatibility flag if the Worker compatibility date is earlier than 2026-08-04. Newer compatibility dates enable Node.js compatibility by default.

## Deploy

1. Open the Cloudflare Worker `autobot-ebay-notifications`.
2. Choose Edit code.
3. Replace the editor contents with this file.
4. Deploy.
5. Confirm the three Secrets above are present.

## Behavior

- GET with `challenge_code`: returns eBay's SHA-256 challenge response using challengeCode + verificationToken + the exact Worker endpoint URL.
- POST: obtains/caches eBay's notification public key, validates the `X-EBAY-SIGNATURE` header using the same `ssl3-sha1` verification procedure used by eBay's Node.js SDK, and returns 204 only for a valid notification. Invalid signatures return 412.
- The Worker does not store or log notification payloads or user identifiers. Autobot does not maintain eBay buyer/user profiles.

## Important

Do not register the endpoint in eBay until the Worker is deployed with all three Secrets and the challenge request has been tested. After eBay accepts the endpoint, use eBay's **Send Test Notification** control and confirm the Worker returns a successful response. The Worker acknowledges valid account-deletion notifications but has no user-profile database to delete from.
