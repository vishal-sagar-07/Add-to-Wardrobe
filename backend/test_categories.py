r"""Run with: .venv\Scripts\python.exe -m unittest discover backend"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from categories import detect  # noqa: E402

CASES = {
    # plain garments
    "Men Short Sleeve Shirt": "upper",
    "Women Denim Jacket": "upper",
    "Sunset Print T-shirt": "upper",
    "TEAMSPIRIT Men Core Patterned Tipping Collar Polo T-Shirt": "upper",
    "Women Cable Knit Pullover": "upper",
    "Printed Midi Skirt": "lower",
    "Pleated Skirt Midi": "lower",
    "Men Cargo Shorts": "lower",
    "Flared Trousers": "lower",
    "High-Rise Mini Wrap Skorts": "lower",
    "Women Floral Maxi Dress": "overall",
    "Banarasi Silk Saree": "overall",
    "Embroidered Straight Kurta": "overall",
    "Women Off-Shoulder Romper": "overall",
    "Utility Jump Suit": "overall",
    # compounds
    "Denim Shirt Dress": "overall",
    "Polo T-Shirt Dress": "overall",
    "Knitted Sweater Dress": "overall",
    "Bodycon Dress Short": "overall",
    "Slim Fit Dress Pants": "lower",
    "Men Formal Dress Shirt": "upper",
    "Women Short Kurti": "upper",
    "Embroidered Saree Blouse": "upper",
    "Denim Shirt Jacket": "upper",
    # sets
    "Anarkali Kurta with Palazzos & Dupatta": "overall",
    "Sangria Embroidered Round Neck Kurta & Palazzos": "overall",
    "Embroidered A-Line Kurta With Skirt": "overall",
    "Crop Top and Skirt Co-Ord": "overall",
    "Crop Top with Skirt": "overall",
    "Skirt with Crop Top": "overall",
    "Shirt + Shorts": "overall",
    "Men T-Shirt & Joggers Set": "overall",
    "H&M Women Night suit": "overall",
    "Kurta Set": "overall",
    "Floral Co-ords": "overall",
    # words that should be ignored
    "Pack of 2 Cotton Leggings": "lower",
    "High-Rise Jeans with Belt": "lower",
    "Cotton T-Shirts Set of 3": "upper",
    "Pleated Skirt with Attached Shorts": "lower",
    "Tiered Skirt with Inner Shorts": "lower",
    "Cotton Shirt with Short Sleeves": "upper",
    "Wide Leg Trousers with Top Stitching": "lower",
    "Knit Top with Polo Collar": "upper",
    "Maxi Dress with Shirt Collar": "overall",
}


def photo(category, confidence):
    return lambda: {"category": category, "confidence": confidence, "reason": "seen in the photo"}


def never():
    raise AssertionError("the photo should not have been needed")


class Detect(unittest.TestCase):
    def test_titles(self):
        for title, expected in CASES.items():
            with self.subTest(title):
                self.assertEqual(detect(title).category, expected)

    def test_clear_words_do_not_need_the_photo(self):
        found = detect("Denim Shirt Dress", "https://x.com/dresses/denim-shirt-dress/1", look=never)
        self.assertEqual((found.category, found.sure), ("overall", True))

    def test_link_is_used_when_title_is_only_a_brand(self):
        url = "https://www.myntra.com/skirts/virgio/virgio-women-flared-midi-skirt/123/buy"
        self.assertEqual(detect("Virgio", url, look=never).category, "lower")
        self.assertEqual(detect("Libas", "https://www.myntra.com/kurta-sets/libas/libas-floral/1/buy").category, "overall")

    def test_photo_decides_when_words_are_missing_or_vague(self):
        self.assertEqual(detect("Rangriti", look=photo("lower", 0.9)).category, "lower")
        self.assertEqual(detect("Midi", look=photo("lower", 0.9)).category, "lower")

    def test_photo_breaks_a_tie_between_title_and_link(self):
        url = "https://shop.com/skirts/summer-edit/55"
        self.assertEqual(detect("Summer Top", url, look=photo("lower", 0.8)).category, "lower")
        self.assertEqual(detect("Summer Top", url, look=photo("upper", 0.8)).category, "upper")

    def test_guesses_admit_they_are_guesses(self):
        self.assertEqual(detect("Virgio", hint="lower").category, "lower")
        self.assertFalse(detect("Virgio", hint="lower").sure)
        self.assertFalse(detect("Virgio", look=lambda: None).sure)


if __name__ == "__main__":
    unittest.main()
