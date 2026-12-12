# Autobot — multi-source resale deal assistant

Autobot has two sourcing paths:

1. **eBay automated scan** — uses the eBay Browse API when approved production API credentials are configured.
2. **Local/manual deal intake** — submit a Facebook Marketplace, local pickup, or other HTTPS listing through GitHub Actions. Autobot estimates profit and sends a Discord alert. It does not scrape Facebook Marketplace or bypass marketplace access controls.

## GitHub Actions secrets

Required:
- `DISCORD_WEBHOOK_URL` — Discord channel webhook URL.

Optional for automated eBay scans:
- `EBAY_CLIENT_ID`
- `EBAY_CLIENT_SECRET`

Never commit credentials or webhook URLs.

## Submit a local deal

Open **Actions → Submit Local Resale Deal → Run workflow**. Enter source, title, HTTPS listing URL, purchase price, conservative resale estimate, and shipping/packing costs. For local pickup use zero inbound shipping. Adjust fee assumptions to the actual marketplace/category. The alert is sent to Discord; duplicate source+URL submissions are suppressed.

For Facebook Marketplace, manually copy the listing URL and enter its details. Autobot does not scrape Facebook.

## Calculation

Estimated net = resale − purchase − inbound shipping − outbound shipping − packing − marketplace fee − fixed fee.

ROI = estimated net / (purchase + inbound shipping) × 100.

Fee defaults are planning estimates, not universal or guaranteed fees. Verify sold comparables, condition, authenticity, actual marketplace fees, taxes, shipping and return risk before buying. The config resale prices are illustrative, not live sold-price data.

## Alerts

There is no daily alert cap. Discord messages are batched to at most 10 embeds per message due to Discord's message limit. SQLite deduplication is best-effort because GitHub Actions cache is not a permanent database.

## Tests

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```
