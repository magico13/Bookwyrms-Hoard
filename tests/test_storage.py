"""Unit tests for the SQLite-backed BookshelfStorage."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Optional

from bookwyrms.models import BookInfo
from bookwyrms.shelf_models import BookRecord, Bookshelf
from bookwyrms.storage import BookshelfStorage


class BookshelfStorageTests(unittest.TestCase):
    """Exercise the primary storage flows against an ephemeral SQLite DB."""

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test.db"
        self.storage = BookshelfStorage(db_path=self.db_path)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_add_and_fetch_book(self) -> None:
        shelf = Bookshelf(location="Library", name="Test Shelf", rows=2, columns=2)
        self.storage.add_bookshelf(shelf)

        book_info = BookInfo(
            isbn="TEST-ISBN",
            title="Test Driven Development",
            authors=["Kent Beck"],
            published_date="2002",
        )
        location = shelf.get_shelf_location(0, 0)
        record = BookRecord(book_info=book_info, home_location=location)
        self.storage.add_or_update_book(record)

        # Direct fetch
        stored = self.storage.get_book("TEST-ISBN")
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(stored.book_info.title, "Test Driven Development")
        self.assertEqual(stored.home_location, location)

        # Shelf query ignores checked-out items
        on_shelf = self.storage.get_books_on_shelf("Library", "Test Shelf")
        self.assertEqual(len(on_shelf), 1)
        self.assertEqual(on_shelf[0].book_info.isbn, "TEST-ISBN")

    def test_hyphenated_isbn_lookup_and_dedupe(self) -> None:
        """Hyphenated/spaced ISBNs resolve to the stored canonical form."""
        shelf = Bookshelf(location="Library", name="Hyphen Shelf", rows=2, columns=2)
        self.storage.add_bookshelf(shelf)
        location = shelf.get_shelf_location(0, 0)

        record = BookRecord(
            book_info=BookInfo(
                isbn="978-0-393-31604-9",
                title="Surely You're Joking, Mr. Feynman!",
                authors=["Richard Feynman"],
            ),
            home_location=location,
        )
        self.storage.add_or_update_book(record)

        # Stored under the canonical form, not the hyphenated one
        stored = self.storage.get_book("9780393316049")
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(stored.book_info.isbn, "9780393316049")

        # Hyphenated and spaced lookups find the same book
        for query in ("978-0-393-31604-9", "978 0 393 31604 9"):
            found = self.storage.get_book(query)
            self.assertIsNotNone(found, f"lookup failed for {query}")
            assert found is not None
            self.assertEqual(found.book_info.isbn, "9780393316049")

        # Re-saving with the hyphenated form updates instead of duplicating
        record.book_info.isbn = "978-0-393-31604-9"
        self.storage.add_or_update_book(record)
        self.assertEqual(len(self.storage.get_books()), 1)

        # Removal works with the hyphenated form too
        self.assertTrue(self.storage.remove_book("978-0-393-31604-9"))
        self.assertIsNone(self.storage.get_book("9780393316049"))

    def test_fake_isbn_passes_through_unchanged(self) -> None:
        """Fake ISBNs are not mangled by canonicalization."""
        fake_isbn = "FAKEabc12345"
        record = BookRecord(
            book_info=BookInfo(isbn=fake_isbn, title="Fake Book", authors=["Nobody"])
        )
        self.storage.add_or_update_book(record)
        self.assertIsNotNone(self.storage.get_book(fake_isbn))

    def _add_checked_out_book(self, isbn: str, borrower: Optional[str]) -> BookRecord:
        record = BookRecord(
            book_info=BookInfo(isbn=isbn, title=f"Book {isbn}", authors=["Someone"]),
            checked_out_to=borrower,
        )
        self.storage.add_or_update_book(record)
        return record

    def test_checkout_records_known_people(self) -> None:
        """Checkouts populate the pick list and de-duplicate names case-insensitively."""
        self._add_checked_out_book("9780000000101", "Ada Lovelace")

        people = self.storage.get_people()
        self.assertEqual(len(people), 1)
        self.assertEqual(people[0].name, "Ada Lovelace")
        self.assertEqual(people[0].checkout_count, 1)
        self.assertIsNotNone(people[0].last_used_at)

        # Same borrower, different spacing/casing, on another book -> same entry
        self._add_checked_out_book("9780000000102", "  ada   lovelace ")
        people = self.storage.get_people()
        self.assertEqual(len(people), 1)
        self.assertEqual(people[0].checkout_count, 2)
        self.assertEqual(people[0].name, "ada lovelace")

        # Re-saving an already checked-out book is not a new checkout
        stored = self.storage.get_book("9780000000101")
        self.assertIsNotNone(stored)
        assert stored is not None
        stored.notes = "updated notes"
        self.storage.add_or_update_book(stored)
        self.assertEqual(self.storage.get_people()[0].checkout_count, 2)

        # Checking in and back out to the same person counts again
        self.storage.add_or_update_book(
            BookRecord(
                book_info=BookInfo(isbn="9780000000101", title="Book 9780000000101", authors=["Someone"]),
                checked_out_to=None,
            )
        )
        self.storage.add_or_update_book(
            BookRecord(
                book_info=BookInfo(isbn="9780000000101", title="Book 9780000000101", authors=["Someone"]),
                checked_out_to="Ada Lovelace",
            )
        )
        self.assertEqual(self.storage.get_people()[0].checkout_count, 3)

        # Blank borrowers are never recorded
        self._add_checked_out_book("9780000000103", "   ")
        self.assertEqual(len(self.storage.get_people()), 1)

    def test_remove_person_forgets_borrower(self) -> None:
        self._add_checked_out_book("9780000000201", "Grace Hopper")
        self.assertTrue(self.storage.remove_person("grace   hopper"))
        self.assertFalse(self.storage.remove_person("Grace Hopper"))
        self.assertEqual(self.storage.get_people(), [])

        # Books keep their checkout record even after the name is forgotten
        stored = self.storage.get_book("9780000000201")
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(stored.checked_out_to, "Grace Hopper")

    def test_people_backfilled_from_existing_checkouts(self) -> None:
        """Existing checkouts seed the pick list, most recently used first."""
        older = BookRecord(
            book_info=BookInfo(isbn="9780000000301", title="Old Borrow", authors=["Someone"]),
            checked_out_to="Legacy User",
            checked_out_date="2024-01-01T00:00:00+00:00",
        )
        newer = BookRecord(
            book_info=BookInfo(isbn="9780000000302", title="New Borrow", authors=["Someone"]),
            checked_out_to="Recent User",
            checked_out_date="2025-06-01T00:00:00+00:00",
        )
        # Written with a storage instance whose people table didn't exist yet
        legacy_storage = BookshelfStorage(db_path=self.db_path)
        legacy_storage.add_or_update_book(older)
        legacy_storage.add_or_update_book(newer)
        legacy_storage.remove_person("Legacy User")  # simulate partial backfill state
        legacy_storage.remove_person("Recent User")

        # Reopening the same database backfills the missing names
        reopened = BookshelfStorage(db_path=self.db_path)
        people = reopened.get_people()
        self.assertEqual([p.name for p in people], ["Recent User", "Legacy User"])
        self.assertEqual([p.checkout_count for p in people], [0, 0])
        self.assertEqual(people[0].last_used_at, "2025-06-01T00:00:00+00:00")

        # Backfill is idempotent and doesn't clobber usage counts
        reopened_again = BookshelfStorage(db_path=self.db_path)
        self.assertEqual(len(reopened_again.get_people()), 2)

    def test_search_ranks_multi_term_queries(self) -> None:
        shelf = Bookshelf(location="Library", name="Sci-Fi", rows=2, columns=2)
        self.storage.add_bookshelf(shelf)
        location = shelf.get_shelf_location(0, 0)

        matches = [
            ("9780000000001", "Fourth Consort", ["Edward Ashton"], "Fourth book"),
            ("9780000000002", "Third Consort", ["Edward Ashton"], "Third book"),
            ("9780000000003", "Random Title", ["Some Author"], "Unrelated"),
        ]

        for isbn_value, title, authors, desc in matches:
            info = BookInfo(
                isbn=isbn_value,
                title=title,
                authors=authors,
                description=desc,
            )
            record = BookRecord(book_info=info, home_location=location)
            self.storage.add_or_update_book(record)

        results = self.storage.search_books("Edward Ashton Fourth Consort")
        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].book_info.title, "Fourth Consort")

        # ISBN partial search still returns matches
        isbn_results = self.storage.search_books("978000000000")
        self.assertTrue(any(r.book_info.title == "Fourth Consort" for r in isbn_results))


if __name__ == "__main__":  # pragma: no cover - manual execution helper
    unittest.main()
