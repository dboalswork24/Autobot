import unittest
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
    def test_feed_entry_without_price_is_still_a_candidate(self):
        xml='<rss><channel><item><title>Amazon gaming controller</title><link>https://amazon.com/dp/B000000000</link><guid>x</guid></item></channel></rss>'
        deal=amazon_deals.parse_feed(xml)[0]
        self.assertIsNone(deal["price"])

if __name__=="__main__": unittest.main()
