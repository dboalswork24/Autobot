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
- `SOLDCOMPS_API_KEY` — free SoldComps.io key for recent eBay sold-sale comparisons.

Never commit credentials or webhook URLs. Add `SOLDCOMPS_API_KEY` as a GitHub Actions repository secret; do not put it in code or share it in chat.

## Submit a product for resale analysis

Open **Actions → Submit Local Resale Deal → Run workflow**. Select Amazon, Facebook Marketplace, Local pickup, or Other. Enter the product title, HTTPS listing URL, purchase price, conservative expected resale price on your intended selling platform, and shipping/packing costs. For Amazon-to-you shipping, enter the inbound shipping amount; use zero if free. Adjust the fee rate and fixed fee to the platform where you expect to resell. The alert is sent to Discord; duplicate source+URL submissions are suppressed.

For Facebook Marketplace, manually copy the listing URL and enter its details. Autobot does not scrape Facebook. Amazon products also require manual submission at present.

## Calculation

Estimated net = resale − purchase − inbound shipping − outbound shipping − packing − marketplace fee − fixed fee.

ROI = estimated net / (purchase + inbound shipping) × 100.

Fee defaults are planning estimates, not universal or guaranteed fees. Purchase tax is included using `purchase_tax_rate` in `config.yaml` (default 0%; set this to your typical rate if applicable). Verify sold comparables, condition, authenticity, actual marketplace/category fees, taxes, shipping, platform resale restrictions and return risk before buying. When `SOLDCOMPS_API_KEY` is configured, eBay candidates are checked against recent completed sales from SoldComps.io (last 90 days). Autobot uses the 25th-percentile sold price as a conservative resale estimate, requires at least five matching sales, caches queries for 30 days, and performs at most two new sold-comp lookups per UTC day to protect the free monthly credit allowance. Candidates without at least five clean, item-level used-sale examples matching the candidate title are not treated as verified or alerted. Aggregate statistics alone are not enough. SoldComps.io is an independent third-party data provider, not affiliated with eBay. Without the key, eBay scanning falls back to the older illustrative config resale assumptions. No purchase is ever made automatically; you approve every buy yourself.

## Alerts

There is no daily alert cap. Discord messages are batched to at most 10 embeds per message due to Discord's message limit. Deal alerts are ranked with a transparent 0–100 quality score based on estimated net profit, ROI, number of matching sold examples, and verified-comps status; it is a screening priority, not a prediction of sale probability. SQLite deduplication is best-effort because GitHub Actions cache is not a permanent database.

## Tests

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

## Local pickup bundle checker

The **Local Pickup Deal Checker** workflow compares local in-person resale with eBay resale for a multi-item lot. It calculates a conservative 25th-percentile sale value per item, item counts, source counts, channel-specific estimated fees/costs, estimated profit at the asking price, and a maximum offer that preserves the configured profit target plus a 10% risk reserve. Facebook local pickup defaults to no platform fee only when the buyer pays you directly in person without Meta checkout; confirm the current terms for your account. The eBay default uses a 13.6% fee plus $0.40 per individually sold order, with editable shipping and packing assumptions.

Run it from **Actions → Local Pickup Deal Checker → Run workflow** by supplying the HTTPS listing URL, total lot asking price, and a JSON array of items. For the normal link-submission workflow, Autobot can also commit a researched deal file to `local-pickup-deals/active.json`; that file update automatically starts the checker and sends the report to Discord. Each item must contain a title and `sold_sales`, a list of individually traceable records with `marketplace`, `price`, `sold_at`, and an HTTPS `sale_url`. Supported marketplace names are `ebay`, `mercari`, `whatnot`, and `facebook_marketplace`. The checker requires at least five distinct completed-sale records across at least two supported marketplaces before treating that item's P25 as multi-marketplace verified. It deduplicates identical sale URLs. PriceCharting and SoldComps are aggregators, not independent marketplaces; GameStop is a retail reference, not a completed-sale marketplace. None count toward the two-marketplace threshold. Items without sufficient observations are excluded from verified gross and clearly flagged; the report does not claim the lot is profitable when evidence is missing. Facebook Marketplace is not scraped and no login protections are bypassed.

Example item JSON:

```json
[
  {
    "title": "Example PS3 game complete in box",
    "sold_sales": [
      {"marketplace": "ebay", "price": 12.00, "sold_at": "2026-12-01", "sale_url": "https://www.ebay.com/itm/example1"},
      {"marketplace": "ebay", "price": 13.50, "sold_at": "2026-12-02", "sale_url": "https://www.ebay.com/itm/example2"},
      {"marketplace": "ebay", "price": 14.00, "sold_at": "2026-12-03", "sale_url": "https://www.ebay.com/itm/example3"},
      {"marketplace": "mercari", "price": 11.99, "sold_at": "2026-12-04", "sale_url": "https://www.mercari.com/us/item/example4"},
      {"marketplace": "mercari", "price": 13.00, "sold_at": "2026-12-05", "sale_url": "https://www.mercari.com/us/item/example5"}
    ]
  }
]
```

The source names are recorded in the Discord report. Enter only genuine completed-sale observations, and keep a record of the source and matching edition/condition. This is a screening tool, not a guarantee of sale price or profit.

## Dropshipping research module

The separate **Dropship Product Review** workflow accepts a supplier quote, estimates landed cost, payment processing, refund reserve, ad cost, platform allocation, net profit, margin, and break-even revenue, then optionally sends the result to Discord. It does not place supplier orders or publish products. Start with `dropship_catalog.json` for ten research ideas; the listed price bands are hypotheses, not verified supplier quotes or demand data. See [the dropshipping setup guide](docs/DROPSHIPPING.md).