import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from DataBase import create_db


class ConversationSummaryStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self._original_database_path = create_db.DATABASE_PATH
        create_db.DATABASE_PATH = Path(self._temporary_directory.name) / "test.db"
        with closing(sqlite3.connect(create_db.DATABASE_PATH)) as connection:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE conversations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL,
                        session_id TEXT NOT NULL,
                        name TEXT NOT NULL DEFAULT 'New conversation',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE (user_id, session_id)
                    )
                    """
                )
        create_db.initialize_database()

    def tearDown(self) -> None:
        create_db.DATABASE_PATH = self._original_database_path
        self._temporary_directory.cleanup()

    def test_summary_and_summarized_message_count_survive_database_reinitialization(
        self,
    ) -> None:
        user_id = create_db.save_user_profile("Test User", "test@example.com")
        self.assertTrue(create_db.save_user_conversation(user_id, "session-1", "Test"))
        create_db.save_conversation_message(
            user_id,
            "session-1",
            "user",
            "A stored message",
        )
        create_db.save_user_conversation_summary(
            user_id,
            "session-1",
            "topic: stored",
            1,
        )

        create_db.initialize_database()

        self.assertEqual(
            create_db.get_user_conversation(user_id, "session-1"),
            (
                "Test",
                [{"role": "user", "content": "A stored message"}],
                "topic: stored",
                1,
            ),
        )

    def test_existing_conversations_default_to_no_summary(self) -> None:
        user_id = create_db.save_user_profile("Test User", "test@example.com")
        self.assertTrue(create_db.save_user_conversation(user_id, "session-1", "Test"))

        self.assertEqual(
            create_db.get_user_conversation(user_id, "session-1"),
            ("Test", [], "", 0),
        )


if __name__ == "__main__":
    unittest.main()
