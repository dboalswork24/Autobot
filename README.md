# Autobot — multi-source resale deal assistant

Autobot helps screen products sourced from multiple places for potential resale on any suitable marketplace (for example, eBay, Facebook Marketplace, or locally). It does not assume the item must be resold on the same site where it was found.

For research in ChatGPT, see the [personal plugin and setup guide](docs/CHATGPT.md). Scheduled Discord alerts continue independently.

## Sourcing paths

1. **eBay automated scan** — uses the eBay Browse API when approved production API credentials are configured.
2. **Amazon/manual deal intake** — submit an Amazon product URL and its current price through GitHub Actions. Autobot estimates whether the item could meet your resale profit target on another marketplace.
3. **Local/manual deal intake** — submit Facebook Marketplace, local pickup, or another HTTPS listing. Autobot estimates profit and sends a Discord alert. It does not scrape Facebook Marketplace or bypass marketplace access controls.

Amazon feed discovery continues silently for ChatGPT. Scheduled Amazon scans never post to Discord. Manual research requests still receive replies.

## GitHub Actions secrets

Required:
- `DISCORD_WEBHOOK_URL` — Discord channel webhook URL.

Optional for automated eBay scans:
- `EBAY_CLIENT_ID`
- `EBAY_CLIENT_SECRET`
- `SOLDCOMPS_API_KEY` — free SoldComps.io key for recent eBay sold-sale comparisons.

Never commit credentials or webhook URLs. Add `SOLDCOMPS_API_KEY` as a GitHub Actions repository secret; do not put it in code or share it in chat.

## Submit a product for automated resale research

Open **Actions → Manual Product Research → Run workflow**. Enter the source (Sam's Club, Walmart, Costco, Amazon, Facebook Marketplace, local pickup, or Other), exact product title/model, product URL, condition (new or used), and what you will pay. Add inbound shipping and purchase tax if applicable. Set outbound shipping, packing, and the selling-platform fee assumptions. When the workflow finishes, the report is sent to Discord.

The research compares the product against recent completed eBay sales through SoldComps.io and, when eBay developer credentials are configured, current eBay asking listings. It uses the 25th-percentile of clean matching sold prices as the conservative resale estimate and calculates estimated net profit at both that price and the sold median. It requires at least five clean matching sales before issuing a BUY CANDIDATE or PASS verdict. If there are fewer matches, it reports NEEDS RESEARCH rather than inventing a resale value. New and used searches have separate 30-day caches.

**Important source distinction:** completed-sale records are evidence of what buyers paid; active eBay listings are asking prices only. This workflow currently verifies completed sales on eBay, not across every marketplace. It does not scrape Facebook Marketplace, Amazon, Walmart, Sam's Club, or Costco. Other marketplace completed-sale records can be added later only from traceable, permitted data sources. The original **Submit Local Resale Deal** workflow remains available for a manual resale-price estimate, but it is explicitly labeled unverified.

### Checking sold evidence

Only distinct, dated SoldComps.io eBay records with a matching title and condition, a known USD sale amount, a listing ID and no provider flags contribute to resale calculations. Reports include sample listing links. Cached records are checked again against the 90-day window. A used Sony PlayStation 1 console search can retry with a shorter query after zero clean results. Each attempt, including a timeout, reserves one of the two daily lookups. A successful alternate query can be reused after the cap is reached.

When evidence is insufficient for a used PS1 console without an exact model number, manual and Discord research also check the public [PriceCharting loose console history](https://www.pricecharting.com/game/playstation/playstation-system). These are additional eBay records that can overlap SoldComps.io. They may include different accessories and are displayed for review only. A page change or outage can leave this section empty. Search links, price guides and active asking prices never count toward the five sales or projected profit. A profitable lead above $30 including inbound shipping requires separate review. Every purchase requires manual approval.

The scanner, manual workflow and Discord workflow queue together and share the SQLite file through GitHub Actions cache on the default branch. Cache eviction, failed saves and separate local databases can reset usage tracking. The limit is enforced per database, with no account-wide guarantee across lost or separate caches.

### Automatic eBay comparisons

With SoldComps.io enabled the scanner uses each target’s optional `sold_query` for eBay discovery. It checks identified TI-83/84 calculator and Xbox controller models first, other single items next and lots last. One search per model and condition can evaluate multiple asking prices. Game lots retain the platform and quantity when present. SoldComps.io may flag entire lots, so a bundle can still have zero acceptable matches. Individual sales cannot verify a bundle.

After the two daily requests are spent, the scanner continues checking cached sales for the rest of the queue. Unchecked listings stay queued. The scanner log distinguishes new searches, cache hits, raw results, clean matches, below-target listings and budget deferrals. The next UTC day restores the lookup allowance. A persistent backlog is possible when new models arrive faster than the available lookups.

## Calculation

Estimated net = conservative sold resale − purchase − inbound shipping − purchase tax − outbound shipping − packing − estimated marketplace fee − fixed fee.

ROI = estimated net / (purchase + inbound shipping + purchase tax) × 100.

Fee defaults are planning estimates, not universal or guaranteed fees. The Discord intake uses a 7% Florida purchase-tax planning estimate; actual tax may vary by item taxability, retailer checkout, and local surtax. The destination ZIP defaults to 34946 and can be changed in the Cloudflare Worker variable. ZIP-specific supplier shipping is only considered available when the retailer exposes a shipping quote for that exact ZIP; otherwise a shipping amount must be supplied before Autobot issues a buy/pass verdict. Set the selling fee rate and fixed fee for the marketplace/category where you expect to resell. Verify exact model, condition, authenticity, sold-record match quality, actual marketplace/category fees, taxes, shipping, platform resale restrictions and return risk before buying. The manual research workflow uses the configured SoldComps.io lookup budget (currently at most two new lookups per UTC day, 10 returned records per lookup) and caches results for 30 days. SoldComps.io is an independent third-party eBay sold-data provider, not affiliated with eBay. No purchase is ever made automatically; you approve every buy yourself.

## Alerts

Scheduled Discord summaries are eBay only. The first successful scan from 8 AM to before 6 PM and from 6 PM to midnight Eastern sends one summary per window, including a short update if nothing qualified. Other scans quietly accumulate verified results for up to 24 hours. Each summary shows the top four deals and the total count. Recheck availability and approve every purchase manually. Deal alerts are ranked with a transparent 0–100 quality score based on estimated net profit, ROI, number of matching sold examples, and verified-comps status; it is a screening priority, not a prediction of sale probability. SQLite deduplication is best-effort because GitHub Actions cache is not a permanent database.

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
### Pricing safeguards

The eBay scanner uses the 7% purchase-tax estimate, requests shipping context for ZIP 34946 and refreshes the queue after a successful set of searches. Listings outside the current search window drop out without being marked seen. They can return on later scans. The Amazon price screen includes 7% tax. For manual research leave tax blank for 7% or enter a dollar amount. Confirm actual checkout costs before purchase.

The secondary console history check also supports standard PS2 and Nintendo 64 consoles. Local lot comparisons require matching marketplace item links and dates within 90 days. Tracking variations of a single item count once. These checks validate submitted references only. Manually confirm completed sales and actual paid prices.
