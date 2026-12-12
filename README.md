# Autobot — multi-source resale deal assistant

Autobot helps screen products sourced from multiple places for potential resale on any suitable marketplace (for example, eBay, Facebook Marketplace, or locally). It does not assume the item must be resold on the same site where it was found.

## Sourcing paths

1. **eBay automated scan** — uses the eBay Browse API when approved production API credentials are configured.
2. **Amazon/manual deal intake** — submit an Amazon product URL and its current price through GitHub Actions. Autobot estimates whether the item could meet your resale profit target on another marketplace.
3. **Local/manual deal intake** — submit Facebook Marketplace, local pickup, or another HTTPS listing. Autobot estimates profit and sends a Discord alert. It does not scrape Facebook Marketplace or bypass marketplace access controls.

Amazon product discovery is not automated yet. Autobot currently does not scrape Amazon or have Amazon API credentials; Amazon products must be submitted manually until an approved data source is configured. A submitted product is only a lead, not a buy recommendation: verify current availability, condition, recent sold prices, restrictions, fees, shipping and return risk.

## GitHub Actions secrets

Required:
- `DISCORD_WEBHOOK_URL` — Discord channel webhook URL.

Optional for automated eBay scans:
- `EBAY_CLIENT_ID`
- `EBAY_CLIENT_SECRET`

Never commit credentials or webhook URLs.

## Submit a product for resale analysis

Open **Actions → Submit Local Resale Deal → Run workflow**. Select Amazon, Facebook Marketplace, Local pickup, or Other. Enter the product title, HTTPS listing URL, purchase price, conservative expected resale price on your intended selling platform, and shipping/packing costs. For Amazon-to-you shipping, enter the inbound shipping amount; use zero if free. Adjust the fee rate and fixed fee to the platform where you expect to resell. The alert is sent to Discord; duplicate source+URL submissions are suppressed.

For Facebook Marketplace, manually copy the listing URL and enter its details. Autobot does not scrape Facebook. Amazon products also require manual submission at present.

## Calculation

Estimated net = resale − purchase − inbound shipping − outbound shipping − packing − marketplace fee − fixed fee.

ROI = estimated net / (purchase + inbound shipping) × 100.

Fee defaults are planning estimates, not universal or guaranteed fees. Verify sold comparables, condition, authenticity, actual marketplace/category fees, taxes, shipping, platform resale restrictions and return risk before buying. The config resale prices are illustrative, not live sold-price data. No purchase is ever made automatically; you approve every buy yourself.

## Alerts

There is no daily alert cap. Discord messages are batched to at most 10 embeds per message due to Discord's message limit. SQLite deduplication is best-effort because GitHub Actions cache is not a permanent database.

## Tests

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```
