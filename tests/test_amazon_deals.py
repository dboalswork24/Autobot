import unittest
from unittest.mock import Mock, patch
import amazon_deals

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Xbox controller Amazon deal $19.99</title><link>https://slickdeals.net/f/123</link><description>Amazon price today</description><guid>deal-1</guid></item>
<item><title>Garden hose $12</title><link>https://example.com/hose</link><description>Outdoor deal</description><guid>deal-2</guid></item>
<item><title>Amazon coffee maker $29.99</title><link>https://slickdeals.net/f/456</link><description>Kitchen deal</description><guid>deal-3</guid></item>
</channel></rss>"""

class AmazonFeedTests(unittest.TestCase):
    def test_finds_amazon_product_in_supported_resale_categories(self):
        deals=amazon_deals.parse_feed(RSS)
        self.assertEqual(len(deals),1)
        self.assertIn("Xbox controller",deals[0]["title"])
        self.assertEqual(deals[0]["price"],19.99)
    def test_ignores_non_amazon_and_unrelated_deals(self):
        self.assertEqual(len(amazon_deals.parse_feed(RSS)),1)

    def test_required_sale_price_covers_target_profit_and_costs(self):
        # $20 buy + $1.40 tax + $15 target + $0.40 fixed fee + $1 packing + $7 shipping,
        # grossed up for a 13.6% selling fee.
        self.assertEqual(amazon_deals.required_sale_price(20), 51.86)

    def test_unpriced_candidate_has_no_profit_screen(self):
        self.assertIsNone(amazon_deals.required_sale_price(None))

    def test_candidates_rank_by_required_resale_price(self):
        deals = [{"price": 30}, {"price": 10}, {"price": None}]
        ranked = amazon_deals.rank_candidates(deals)
        self.assertEqual([d["price"] for d in ranked], [10, 30, None])

    @patch("amazon_deals.save_seen")
    @patch("amazon_deals.load_seen", return_value=set())
    @patch("amazon_deals.requests.get")
    @patch("amazon_deals.requests.post")
    def test_both_new_and_repeat_scans_are_silent(self, post, get, load, save):
        get.return_value.text = RSS
        amazon_deals.main()
        self.assertEqual(len(load.return_value), 1)
        amazon_deals.main()
        post.assert_not_called()
        self.assertEqual(save.call_count, 2)

    def test_feed_entry_without_price_is_still_a_candidate(self):
        xml='<rss><channel><item><title>Amazon gaming controller</title><link>https://amazon.com/dp/B000000000</link><guid>x</guid></item></channel></rss>'
        deal=amazon_deals.parse_feed(xml)[0]
        self.assertIsNone(deal["price"])

    def test_filter_keeps_only_known_prices_within_buy_cap(self):
        deals = [{"price": 19.99}, {"price": 30.01}, {"price": None}, {"price": 0}]
        filtered = amazon_deals.filter_candidates(deals, max_buy_price=30)
        self.assertEqual([d["price"] for d in filtered], [19.99, 0])

    def test_filter_rejects_negative_prices(self):
        self.assertEqual(amazon_deals.filter_candidates([{"price": -1}]), [])

if __name__=="__main__": unittest.main()
