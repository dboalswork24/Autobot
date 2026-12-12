# eBay Flip Scanner

This repository runs a scheduled eBay Browse API scanner and sends qualifying listings to Discord.

## Required GitHub Actions secrets

In **Settings → Secrets and variables → Actions**, add:

- `EBAY_CLIENT_ID` — eBay Developer application client ID
- `EBAY_CLIENT_SECRET` — matching eBay Developer application client secret
- `DISCORD_WEBHOOK_URL` — Discord channel webhook URL

Never commit credentials, `.env` files, or webhook URLs to the repository.

## Run it

- GitHub Actions runs the scan every five minutes (UTC schedule).
- You can also run it manually from **Actions → eBay Flip Scanner → Run workflow**.
- The scanner requires all three secrets to be configured.
- The seen-listing SQLite database is cached between workflow runs. GitHub Actions cache is best-effort, not a durable database; for stronger long-term deduplication, move this state to a managed database.

## Local test

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

For a real local scan, set the three environment variables and run:

```bash
python bot.py
```

## Important about estimates

The resale prices, outbound shipping costs, selling-fee percentage, and profit threshold in `config.yaml` are assumptions. They are not live sold-comparable prices or guaranteed fees. Check recent eBay sold listings, item condition, shipping, taxes, and your actual seller fee before buying. The scanner filters obvious damaged/parts-only listings, but it cannot verify condition or authenticity.
