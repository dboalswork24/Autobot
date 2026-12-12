# Autobot Dropshipping Research Module

This module is separate from the existing resale scanners. It does not change eBay sourcing, local-pickup analysis, or their schedules.

## First-stage workflow

1. Open **Actions → Dropship Product Review → Run workflow**.
2. Enter one product and its supplier's current quoted item cost, shipping, warehouse, delivery estimate, and HTTPS product URL.
3. Enter the intended selling price and optional customer shipping, ad cost, and per-order platform allocation.
4. Confirm US stock and supplier return terms only after checking them on the supplier listing or with the supplier.
5. The workflow calculates estimated unit economics and sends a Discord alert when `DISCORD_WEBHOOK_URL` is configured.

The action does not fetch supplier catalog data automatically. It evaluates the quote entered by the user. No supplier price, stock, delivery estimate, or sales demand is fabricated.

## Initial screening rules

A candidate passes the commercial screen only when all of these are true:

- Actual ship-from warehouse is in the United States.
- US warehouse stock has been confirmed.
- Supplier delivery estimate is seven days or less.
- Product plus supplier shipping is no more than $8.
- Planned selling price is $15–$25.
- Estimated net profit is at least $5 per order.
- Estimated net margin is at least 25%.
- Supplier return/replacement terms have been confirmed.

Publish readiness has additional gates: a sample must pass testing. Power adapters (including wall chargers, car chargers, and power banks) also require applicable safety documentation to be obtained and reviewed. A workflow result marked ready is still a human review status, not authorization to publish.

## Profit formula

Revenue = customer selling price + shipping collected from customer.

Estimated net = revenue − supplier item cost − supplier shipping − payment processing fee − refund reserve − advertising cost − allocated platform/software cost.

Defaults: payment processing estimate 2.9% + $0.30; refund reserve 5%; advertising and monthly platform allocation $0 until supplied. These are planning assumptions, not a quote of the user's actual processor fees or Shopify charges. Sales tax is excluded from revenue and profit; configure tax collection/remittance correctly in the storefront and confirm applicable obligations.

## Current research catalog

See `dropship_catalog.json` for ten initial product ideas and supplier search terms. Target prices are hypotheses for testing, not verified market prices. Do not treat the catalog as live supplier inventory or demand data.

## Supplier starting point

CJdropshipping is the first supplier to investigate. Its Shopify app is listed as free to install, and its help material describes US warehouses. Availability, exact ship-from location, shipping cost, processing time, and delivery estimate vary by SKU and must be confirmed for each product. See:
- https://www.cjdropshipping.com/
- https://www.cjdropshipping.com/integrations/shopify
- https://apps.shopify.com/cucheng

Do not install a paid Shopify plan or purchase inventory based only on a screening result. The initial budget is $0–$50, so validate supplier quotes first and consider one sample only after the economics and supplier terms look viable.

## Safety and customer protection

Do not list chargers or other mains-powered products based on a supplier's marketing claims alone. Request and review applicable safety test reports/certifications for the exact model and manufacturer, inspect a sample, and verify output specifications. Never claim a product is certified unless the documentation supports that exact claim.

The store owner remains responsible for customer communication, accurate delivery promises, returns/refunds, and applicable consumer-protection obligations even when the supplier ships the parcel.
