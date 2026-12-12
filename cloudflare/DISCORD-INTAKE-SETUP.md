# Discord product intake (one-time setup)
Autobot accepts product links through a Discord slash command and starts the existing sold-comps research workflow. It never purchases products.

## Deploy the Cloudflare Worker
Create a Worker named `autobot-discord-intake` and paste `cloudflare/discord-intake-worker.js`.
Add these Worker secrets/variables:
- `DISCORD_PUBLIC_KEY`: Discord Developer Portal > application > General Information > Public Key.
- `GITHUB_TOKEN`: fine-grained GitHub token for this repository with Contents: Read and write permission (needed for repository_dispatch).
- `GITHUB_REPOSITORY`: `dboalswork24/Autobot`.
Deploy and copy the Worker URL.

## Configure Discord
In Discord Developer Portal, open the application > General Information and set Interactions Endpoint URL to the deployed Worker URL. Discord validates it with a PING request.
Register the slash command (replace APP_ID, BOT_TOKEN, GUILD_ID):
```bash
curl -X PUT "https://discord.com/api/v10/applications/APP_ID/guilds/GUILD_ID/commands" \
 -H "Authorization: Bot BOT_TOKEN" -H "Content-Type: application/json" \
 -d '[{"name":"research","description":"Research a product link for resale","options":[{"type":3,"name":"url","description":"Product page URL","required":true},{"type":10,"name":"price","description":"What you pay, if page price cannot be read","required":false},{"type":3,"name":"condition","description":"Product condition","required":false,"choices":[{"name":"New","value":"new"},{"name":"Used","value":"used"}]}]}]'
```
Keep BOT_TOKEN private; the Worker does not need it. Restrict command permissions to your own Discord account/server.

## Use it
In Discord, type `/research`, paste the product URL, and submit. The Worker tries to read title and price from public page metadata. If it cannot read price, it asks for only the price. Default planning assumptions: $0 inbound shipping, $0 purchase tax, $7 outbound shipping, $1 packing, 13.6% + $0.40 selling fees. The existing Discord webhook posts the report after GitHub Actions finishes.

## Security and limitations
- Discord request signatures are verified and timestamps older than five minutes rejected.
- Store GitHub token only as a Cloudflare Worker secret.
- Retailer pages may block automated access or omit price metadata; then price entry is required.
- Page metadata does not prove availability or final checkout price/tax/shipping.
- No purchase or listing publication is automated.
