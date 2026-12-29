"""Repair guides: loading them into Postgres and finding the right one.

Load: uv run python -m oncall.guides
"""

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Literal

import psycopg
from pgvector.psycopg import register_vector
from pydantic_settings import BaseSettings, SettingsConfigDict

from oncall.tools import ToolProblem

ROOT = Path(__file__).parents[1]
GUIDES_FOLDER = ROOT / "guides"
MODEL = "BAAI/bge-small-en-v1.5"
DIMENSIONS = 384

Method = Literal["keywords", "embeddings", "both"]


class DbSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ONCALL_DB_", hide_input_in_errors=True)

    host: str = "127.0.0.1"
    port: int = 5433
    password: str = "local-demo-only"  # the database only listens on this computer


@dataclass(frozen=True)
class Guide:
    name: str
    title: str
    text: str


def read_guides(folder: Path) -> list[Guide]:
    found = []
    for path in sorted(folder.glob("*.md")):
        text = path.read_text().strip()
        if not text.startswith("# "):
            raise ValueError(f"{path.name}: the first line must be a title")
        found.append(Guide(path.stem, text.splitlines()[0][2:], text))
    return found


def connect(read_only: bool = True) -> psycopg.Connection:
    settings = DbSettings()
    try:
        return psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname="oncall",
            user="oncall",
            password=settings.password,
            connect_timeout=3,
            options="-c default_transaction_read_only=on" if read_only else "",
        )
    except psycopg.OperationalError as error:
        raise ToolProblem(
            "the guides are not available, run scripts/agent-db-up.sh. The other tools still work."
        ) from error


@cache
def _model():
    from fastembed import TextEmbedding  # slow to import, and only this tool needs it

    return TextEmbedding(MODEL, cache_dir=str(ROOT / ".models"), threads=2)


def embed_question(text: str):
    return next(iter(_model().query_embed([text])))


def load(guides: list[Guide]) -> None:
    """Replace everything, all or nothing, so that deleted guides disappear too."""
    vectors = list(_model().passage_embed([guide.text for guide in guides]))
    with connect(read_only=False) as db:
        db.execute("CREATE EXTENSION IF NOT EXISTS vector")
        register_vector(db)
        db.execute("DROP TABLE IF EXISTS guides")
        db.execute(
            f"""
            CREATE TABLE guides (
                name text PRIMARY KEY,
                title text NOT NULL,
                text text NOT NULL,
                embedding vector({DIMENSIONS}) NOT NULL,
                words tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
            )"""
        )
        with db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO guides (name, title, text, embedding) VALUES (%s, %s, %s, %s)",
                [(g.name, g.title, g.text, v) for g, v in zip(guides, vectors, strict=True)],
            )


# Two rankings, joined by reciprocal rank fusion: a guide gets 1 / (60 + place) from each one.
# Places can be added up; the raw scores of the two methods cannot, they have different scales.
_SEARCH = """
WITH matches AS (
    SELECT name, word, count(*) OVER (PARTITION BY word) AS guides_with_word
    FROM guides
    JOIN unnest(tsvector_to_array(to_tsvector('english', %(question)s))) AS word
        ON word = ANY (tsvector_to_array(words))
    WHERE %(method)s IN ('keywords', 'both')
),
scores AS (
    -- a rare word such as "oomkilled" says more than a common one such as "pod"
    SELECT name, sum(ln(1 + (total - guides_with_word + 0.5) / (guides_with_word + 0.5))) AS score
    FROM matches, (SELECT count(*) AS total FROM guides) AS counted
    GROUP BY name
),
keywords AS (
    SELECT name, row_number() OVER (ORDER BY score DESC, name) AS place
    FROM scores
),
embeddings AS (
    SELECT name, row_number() OVER (ORDER BY embedding <=> %(vector)s, name) AS place
    FROM guides
    WHERE %(method)s IN ('embeddings', 'both')
)
SELECT name, title, text
FROM guides
JOIN (keywords FULL JOIN embeddings USING (name)) USING (name)
ORDER BY coalesce(1.0 / (60 + keywords.place), 0) + coalesce(1.0 / (60 + embeddings.place), 0)
    DESC, name
LIMIT %(limit)s
"""


def search(question: str, limit: int = 3, method: Method = "both") -> list[dict]:
    with connect() as db:
        try:
            register_vector(db)  # fails if nothing was ever loaded
        except psycopg.ProgrammingError as error:
            raise ToolProblem("no guides are loaded, run scripts/agent-db-up.sh") from error
        values = {
            "question": question,
            "vector": embed_question(question),
            "method": method,
            "limit": limit,
        }
        rows = db.execute(_SEARCH, values).fetchall()
    return [{"guide": name, "title": title, "text": text} for name, title, text in rows]


if __name__ == "__main__":
    all_guides = read_guides(GUIDES_FOLDER)
    load(all_guides)
    print(f"loaded {len(all_guides)} guides")
