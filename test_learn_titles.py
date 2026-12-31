"""Tests for the held-out check of learned title suggestions."""
from unittest import TestCase, main

from engine import np
import learn_titles


class CheckTests(TestCase):
    def test_each_event_is_scored_without_its_own_tape(self):
        vectors = np.eye(3, dtype=np.float32)
        examples = (vectors, ['Halloween', 'halloween', 'Tee Ball'], ['', '', ''], ['a', 'b', 'c'], ['', '', ''])
        seen = []

        def choose(vector, date, examples, skip_key):
            seen.append(skip_key)
            # Offer the title of every other tape's event, closest first.
            return [(t, '') for t, k in zip(examples[1], examples[3]) if k != skip_key]

        counts = learn_titles.check(choose, examples)
        self.assertEqual(seen, ['a', 'b', 'c'])
        # Both Halloweens find each other (case does not count); Tee Ball finds nothing like it.
        self.assertEqual(counts, dict(events=3, first=2, any=2, offered=3))


if __name__ == '__main__':
    main()
