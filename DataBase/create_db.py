import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal, TypedDict


DATABASE_PATH = Path(__file__).resolve().parent / "database.db"


class ConversationTokenUsage(TypedDict):
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    session_input_tokens: int
    session_output_tokens: int
    session_total_tokens: int


def initialize_database() -> None:
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS userbase (user, email)")
            conn.execute(
                """
                DELETE FROM userbase
                WHERE email IS NOT NULL AND TRIM(email) <> ''
                    AND rowid NOT IN (
                        SELECT MAX(rowid)
                        FROM userbase
                        WHERE email IS NOT NULL AND TRIM(email) <> ''
                        GROUP BY LOWER(TRIM(email))
                    )
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_userbase_email_normalized
                ON userbase (LOWER(TRIM(email)))
                WHERE email IS NOT NULL AND TRIM(email) <> ''
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_normalized
                ON users (LOWER(TRIM(email)))
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_users_name_normalized
                ON users (LOWER(TRIM(name)))
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    session_id TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT 'New conversation',
                    summary TEXT NOT NULL DEFAULT '',
                    summarized_message_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (user_id, session_id)
                )
                """
            )
            conversation_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(conversations)")
            }
            if "name" not in conversation_columns:
                conn.execute(
                    "ALTER TABLE conversations ADD COLUMN name TEXT NOT NULL DEFAULT 'New conversation'"
                )
            if "summary" not in conversation_columns:
                conn.execute(
                    "ALTER TABLE conversations ADD COLUMN summary TEXT NOT NULL DEFAULT ''"
                )
            if "summarized_message_count" not in conversation_columns:
                conn.execute(
                    """
                    ALTER TABLE conversations
                    ADD COLUMN summarized_message_count INTEGER NOT NULL DEFAULT 0
                    """
                )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversation_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    legacy_message_id INTEGER UNIQUE,
                    input_tokens INTEGER,
                    output_tokens INTEGER,
                    total_tokens INTEGER,
                    FOREIGN KEY (user_id, session_id)
                        REFERENCES conversations (user_id, session_id)
                )
                """
            )
            message_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(conversation_messages)")
            }
            if "legacy_message_id" not in message_columns:
                conn.execute(
                    "ALTER TABLE conversation_messages ADD COLUMN legacy_message_id INTEGER"
                )
            for column in ("input_tokens", "output_tokens", "total_tokens"):
                if column not in message_columns:
                    conn.execute(
                        f"ALTER TABLE conversation_messages ADD COLUMN {column} INTEGER"
                    )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_conversation_messages_session
                ON conversation_messages (user_id, session_id, id)
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_conversation_messages_legacy_id
                ON conversation_messages (legacy_message_id)
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO users (name, email)
                SELECT TRIM("user"), LOWER(TRIM(email))
                FROM userbase
                WHERE "user" IS NOT NULL AND email IS NOT NULL
                    AND TRIM("user") <> '' AND TRIM(email) <> ''
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO conversation_messages
                    (user_id, session_id, role, content, created_at, legacy_message_id)
                SELECT c.user_id, m.session_id, 'user', m.message, m.created_at, m.id
                FROM chat_messages AS m
                JOIN conversations AS c ON c.session_id = m.session_id
                ORDER BY m.id
                """
            )
            conn.execute(
                """
                UPDATE conversations
                SET name = COALESCE(
                    (
                        SELECT CASE
                            WHEN LENGTH(TRIM(m.content)) > 35
                                THEN SUBSTR(TRIM(m.content), 1, 35) || '…'
                            ELSE TRIM(m.content)
                        END
                        FROM conversation_messages AS m
                        WHERE m.user_id = conversations.user_id
                            AND m.session_id = conversations.session_id
                            AND m.role = 'user'
                        ORDER BY m.id
                        LIMIT 1
                    ),
                    name
                )
                WHERE name = 'New conversation'
                """
            )


def save_user_profile(
    name: str,
    email: str,
    *,
    update_existing_name: bool = True,
) -> int:
    normalized_name = name.strip()
    normalized_email = email.strip().lower()
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            existing_email = conn.execute(
                "SELECT id, name FROM users WHERE LOWER(TRIM(email)) = ?",
                (normalized_email,),
            ).fetchone()
            existing_name = conn.execute(
                "SELECT id FROM users WHERE LOWER(TRIM(name)) = ?",
                (normalized_name.lower(),),
            ).fetchone()

            if existing_email is not None:
                user_id = existing_email[0]
                if (
                    update_existing_name
                    and existing_email[1].strip().lower() != normalized_name.lower()
                ):
                    if existing_name is not None and existing_name[0] != user_id:
                        raise ValueError("That name is already associated with another email.")
                    conn.execute(
                        "UPDATE users SET name = ? WHERE id = ?",
                        (normalized_name, user_id),
                    )
            else:
                if existing_name is not None:
                    raise ValueError("That name is already associated with another email.")
                cursor = conn.execute(
                    "INSERT INTO users (name, email) VALUES (?, ?)",
                    (normalized_name, normalized_email),
                )
                if cursor.lastrowid is None:
                    raise RuntimeError("Failed to retrieve the inserted user ID.")
                user_id = cursor.lastrowid
    return user_id


def get_user_profile(user_id: int) -> tuple[str, str] | None:
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        row = conn.execute(
            "SELECT name, email FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return None if row is None else (row[0], row[1])


def save_user_conversation(user_id: int, session_id: str, name: str) -> bool:
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            user_exists = conn.execute(
                "SELECT 1 FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if user_exists is None:
                return False
            conn.execute(
                """
                INSERT OR IGNORE INTO conversations (user_id, session_id, name)
                VALUES (?, ?, ?)
                """,
                (user_id, session_id, name),
            )
            conn.execute(
                """
                UPDATE conversations
                SET name = ?
                WHERE user_id = ? AND session_id = ? AND name = 'New conversation'
                """,
                (name, user_id, session_id),
            )
    return True


def save_user_conversation_summary(
    user_id: int,
    session_id: str,
    summary: str,
    summarized_message_count: int,
) -> None:
    if summarized_message_count < 0:
        raise ValueError("The summarized message count cannot be negative.")

    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        with conn:
            cursor = conn.execute(
                """
                UPDATE conversations
                SET summary = ?, summarized_message_count = ?
                WHERE user_id = ? AND session_id = ?
                """,
                (summary, summarized_message_count, user_id, session_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("Conversation not found.")


def get_user_conversations(user_id: int) -> list[dict[str, str]]:
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        rows = conn.execute(
            "SELECT session_id, name FROM conversations WHERE user_id = ? ORDER BY id DESC",
            (user_id,),
        ).fetchall()
    return [{"session_id": row[0], "name": row[1]} for row in rows]


def get_user_conversation(
    user_id: int, session_id: str
) -> tuple[str, list[dict[str, str]], str, int] | None:
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        conversation = conn.execute(
            """
            SELECT name, summary, summarized_message_count
            FROM conversations
            WHERE user_id = ? AND session_id = ?
            """,
            (user_id, session_id),
        ).fetchone()
        if conversation is None:
            return None
        rows = conn.execute(
            """
            SELECT role, content FROM conversation_messages
            WHERE user_id = ? AND session_id = ? ORDER BY id
            """,
            (user_id, session_id),
        ).fetchall()
    return (
        conversation[0],
        [{"role": row[0], "content": row[1]} for row in rows],
        conversation[1],
        conversation[2],
    )


def get_user_conversation_token_usage(
    user_id: int, session_id: str
) -> ConversationTokenUsage:
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        row = conn.execute(
            """
            WITH session_messages AS (
                SELECT id, role, input_tokens, output_tokens, total_tokens
                FROM conversation_messages
                WHERE user_id = ? AND session_id = ?
            )
            SELECT
                (
                    SELECT input_tokens FROM session_messages
                    WHERE role = 'assistant' ORDER BY id DESC LIMIT 1
                ),
                (
                    SELECT output_tokens FROM session_messages
                    WHERE role = 'assistant' ORDER BY id DESC LIMIT 1
                ),
                (
                    SELECT total_tokens FROM session_messages
                    WHERE role = 'assistant' ORDER BY id DESC LIMIT 1
                ),
                COALESCE(SUM(input_tokens), 0),
                COALESCE(SUM(output_tokens), 0)
            FROM session_messages
            """,
            (user_id, session_id),
        ).fetchone()
    if row is None:
        raise RuntimeError("The conversation token usage query returned no result.")

    input_tokens = row[0] if isinstance(row[0], int) else None
    output_tokens = row[1] if isinstance(row[1], int) else None
    total_tokens = row[2] if isinstance(row[2], int) else None
    session_input_tokens = row[3]
    session_output_tokens = row[4]
    if not isinstance(session_input_tokens, int) or not isinstance(session_output_tokens, int):
        raise RuntimeError("The conversation token totals could not be calculated.")

    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "session_input_tokens": session_input_tokens,
        "session_output_tokens": session_output_tokens,
        "session_total_tokens": session_input_tokens + session_output_tokens,
    }


def get_user_conversation_messages(user_id: int, session_id: str) -> list[dict[str, str]]:
    conversation = get_user_conversation(user_id, session_id)
    return [] if conversation is None else conversation[1]


def delete_user_conversation(user_id: int, session_id: str) -> bool:
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        with conn:
            exists = conn.execute(
                "SELECT 1 FROM conversations WHERE user_id = ? AND session_id = ?",
                (user_id, session_id),
            ).fetchone()
            if exists is None:
                return False
            conn.execute(
                "DELETE FROM conversation_messages WHERE user_id = ? AND session_id = ?",
                (user_id, session_id),
            )
            conn.execute(
                "DELETE FROM chat_messages WHERE session_id = ?",
                (session_id,),
            )
            conn.execute(
                "DELETE FROM conversations WHERE user_id = ? AND session_id = ?",
                (user_id, session_id),
            )
    return True


def save_conversation_message(
    user_id: int,
    session_id: str,
    role: Literal["user", "assistant"],
    content: str,
    *,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    total_tokens: int | None = None,
) -> None:
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            conn.execute(
                """
                INSERT INTO conversation_messages
                    (
                        user_id, session_id, role, content,
                        input_tokens, output_tokens, total_tokens
                    )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    session_id,
                    role,
                    content,
                    input_tokens,
                    output_tokens,
                    total_tokens,
                ),
            )