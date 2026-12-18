import random
import re
import unittest

from aos.core import local_config


class Fields(unittest.TestCase):
    def test_scanner_matches_the_published_pattern(self):
        self.assertIsInstance(local_config.FIELD, re.Pattern)
        pieces = [
            "AOS_",
            "AOS_X",
            "AOS_A_B",
            "AOS_a",
            "AOS_",
            "X",
            '="',
            '"',
            "=",
            "v",
            " ",
            "\n",
            "\n",
            "\r",
            "#",
            "\u00c9",
            "export ",
        ]
        rng = random.Random(11)
        samples = [
            'AOS_A="1"\nAOS_B="two words"\n',
            'AOS_A=""',
            'AOS_A="x"y"',
            'AOS_="x"',
            ' AOS_A="x"',
            'AOS_A="x" ',
            'AOS_A="x"\r\n',
            'AOS_A="x\n"',
        ]
        samples += [
            "".join(rng.choice(pieces) for _ in range(rng.randint(0, 12)))
            for _ in range(5000)
        ]
        for text in samples:
            self.assertEqual(
                local_config.fields(text), local_config.FIELD.findall(text), text
            )

    def test_unknown_attribute_still_raises(self):
        self.assertFalse(hasattr(local_config, "MISSING"))
