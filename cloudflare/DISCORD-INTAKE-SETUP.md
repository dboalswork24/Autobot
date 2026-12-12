# Discord product intake (one-time setup)
Autobot accepts product links through a Discord slash command and starts the existing sold-comps research workflow. It never purchases products.

## Deploy the Cloudflare Worker
Create a Worker named `autobot-discord-intake` and paste `cloudflare/discord-intake-worker.js`.
Add these Worker secrets/variables:
- `DISCORD_PUBLIC_KEY`: Discord Developer Portal > application > General Information > Public Key.
- `GITHUB_TOKEN`: fine-grained GitHub token for this repository with Contents: Read and write permission (needed for repository_dispatch).
- `GITHUB_REPOSITORY`: `dboalswork24/Autobot`.
- `DESTINATION_ZIP`: `34946` (shipping destination; change this if your delivery ZIP changes).
- `FL_PURCHASE_TAX_RATE`: `0.07` (7% planning estimate; actual checkout tax can vary by item and local rules).
Deploy and copy the Worker URL.

## Configure Discord
In Discord Developer Portal, open the application > General Information and set Interactions Endpoint URL to the deployed Worker URL. Discord validates it with a PING request.
Register the slash command (replace APP_ID, BOT_TOKEN, GUILD_ID):
```bash
curl -X PUT "https://discord.com/api/v10/applications/APP_ID/guilds/GUILD_ID/commands" \
 -H "Authorization: Bot BOT_TOKEN" -H "Content-Type: application/json" \
 -d '[{"name":"research","description":"Research a product link for resale","options":[{"type":3,"name":"url","description":"Product page URL","required":true},{"type":10,"name":"price","description":"What you pay, if page price cannot be read","required":false},{"type":3,"name":"condition","description":"Product condition","required":false,"choices":[{"name":"New","value":"new"},{"name":"Used","value":"used"}]},{"type":10,"name":"shipping","description":"Checkout shipping to your ZIP if the product page does not show it","required":false}]}]'
```
Keep BOT_TOKEN private; the Worker does not need it. Restrict command permissions to your own Discord account/server.

## Use it
In Discord, type `/research`, paste the product URL, and submit. The Worker tries to read title and price from public page metadata. If it cannot read price, it asks for only the price. It applies a 7% Florida purchase-tax estimate and uses destination ZIP 34946. It looks for published shipping metadata explicitly tied to that ZIP; if none is available, the report is marked NEEDS SHIPPING QUOTE instead of pretending shipping is free. You can rerun `/research` with the optional `shipping` amount from the retailer's checkout to complete the calculation. Default outbound shipping is $7, packing $1, and selling fees 13.6% + $0.40. The existing Discord webhook posts the report after GitHub Actions finishes.

## Security and limitations
- Discord request signatures are verified and timestamps older than five minutes rejected.
- Store GitHub token only as a Cloudflare Worker secret.
- Retailer pages may block automated access or omit price metadata; then price entry is required.
- Many retailers do not expose a ZIP-specific shipping quote in public page metadata. In that case, Autobot requires the checkout shipping amount before it can issue a BUY CANDIDATE or PASS verdict.
- The 7% Florida tax is a planning estimate; actual tax may vary by item taxability, retailer checkout calculation, and local surtax.
- Page metadata does not prove availability or final checkout price/tax/shipping.
- No purchase or listing publication is automated.
