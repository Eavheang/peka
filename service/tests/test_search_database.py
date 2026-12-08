"""Role-based access in the search SQL, tested against a real PostgreSQL with pgvector.

The other tests mock the database, so the `access_level = ANY(...)` filters were never run against
real SQL. These use the real repositories and a dedicated database, and are skipped unless
TEST_DATABASE_URL points at one (its name must contain "test"). Locally:

    docker compose exec postgres psql -U peka -d postgres -c "CREATE DATABASE peka_test"
    TEST_DATABASE_URL=postgresql://peka:$POSTGRES_PASSWORD@postgres:5432/peka_test python -m pytest
"""
import math
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pgvector.psycopg import register_vector
from psycopg.types.json import Jsonb

from app.auth.routes import authenticated
from app.config import settings
from app.engine.chunks.chunker import CHUNKER_VERSION, Chunk
from app.engine.chunks import repository as chunks_repository
from app.engine.chunks.repository import knowledge_chunks_repository
from app.engine.indexing.job_repository import index_jobs_repository
from app.engine.search import service as search_service
from app.engine.search.repository import search_repository
from app.files.repository import files_repository
from app.main import app

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="needs a PostgreSQL with pgvector: set TEST_DATABASE_URL"
)
SERVICE_DIR = Path(__file__).resolve().parents[1]


def unit_vector(*weights: float) -> list[float]:
    vector = [0.0] * settings.embedding_dimensions
    vector[: len(weights)] = weights
    norm = math.sqrt(sum(w * w for w in vector))
    return [w / norm for w in vector]


# The query is closer to the confidential chunk (cosine 0.8) than to the general one (0.6); both
# are above the similarity floor, so only the access filter can keep the closer one out.
QUERY = unit_vector(0.6, 0.8)


def execute(sql: str, *params):
    """Run one statement on the test database, committed; returns the first row if it has one."""
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as connection:
        cursor = connection.execute(sql, params)
        return cursor.fetchone() if cursor.description else None


@pytest.fixture(scope="module")
def database():
    name = urlparse(TEST_DATABASE_URL).path.lstrip("/")
    assert "test" in name, "TEST_DATABASE_URL must point at a dedicated test database"
    original = settings.database_url
    settings.database_url = TEST_DATABASE_URL  # the repositories connect through settings
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=SERVICE_DIR, env={**os.environ, "DATABASE_URL": TEST_DATABASE_URL},
        check=True, capture_output=True,
    )
    yield
    settings.database_url = original


@pytest.fixture(scope="module")
def corpus(database):
    run = uuid4().hex[:8]
    user_id = execute(
        "INSERT INTO users (email, password_hash, role) VALUES (%s, 'x', 'admin') RETURNING id",
        f"role-filter-{run}@example.test",
    )[0]
    general, secret, expenses = files_repository.create_many(
        [
            (f"role-filter/{run}-handbook.txt", "text/plain", f"sha-general-{run}", "general"),
            (f"role-filter/{run}-salaries.txt", "text/plain", f"sha-secret-{run}", "confidential"),
            (f"role-filter/{run}-expenses.txt", "text/plain", f"sha-expenses-{run}", "general"),
        ],
        user_id,
    )
    for file, heading, content, vector in (
        (general, "Leave policy", "Every employee gets 20 days of leave.", unit_vector(1, 0)),
        (secret, "Pay bands", "Senior engineers earn between 90k and 120k.", unit_vector(0, 1)),
        # A second general chunk: staff's reranker request should hold every row they may see.
        (expenses, "Receipts", "Receipts are required above 50 dollars.", unit_vector(1, 0)),
    ):
        chunk = Chunk(title=file["path"], heading=heading, content=content, source_locations=({"page": 1},))
        knowledge_chunks_repository.swap_active_set(file["id"], [chunk], [vector])
    yield SimpleNamespace(general=general, secret=secret, run=run)
    ids = [general["id"], secret["id"], expenses["id"]]
    for table in ("knowledge_chunks", "chunk_sets", "index_jobs", "files"):
        column = "id" if table == "files" else "file_id"
        execute(f"DELETE FROM {table} WHERE {column} = ANY(%s)", ids)
    execute("DELETE FROM users WHERE id = %s", user_id)


def found(results, corpus) -> set[str]:
    """Which of this module's two files appear in the results (other data in the DB is ignored)."""
    ours = {str(corpus.general["id"]): "general", str(corpus.secret["id"]): "confidential"}
    return {ours[str(row["file_id"])] for row in results if str(row["file_id"]) in ours}


def test_general_only_search_never_returns_the_closer_confidential_chunk(corpus):
    results = search_repository.search_chunks(QUERY, ("general",), top_k=10)

    assert found(results, corpus) == {"general"}


def test_full_access_search_returns_both_with_the_closer_confidential_chunk_first(corpus):
    results = search_repository.search_chunks(QUERY, ("general", "confidential"), top_k=10)
    ours = {str(corpus.general["id"]): "general", str(corpus.secret["id"]): "confidential"}

    assert [ours[str(r["file_id"])] for r in results if str(r["file_id"]) in ours] == [
        "confidential", "general"]


@pytest.mark.parametrize(
    "role, expected",
    [("staff", {"general"}), ("senior", {"general", "confidential"}),
     ("admin", {"general", "confidential"}), ("unknown-role", {"general"})],
)
def test_search_knowledge_applies_the_role_mapping_end_to_end(monkeypatch, corpus, role, expected):
    monkeypatch.setattr(search_service, "embed_query", lambda query: QUERY)

    results = search_service.search_knowledge("what are the rules?", role)

    assert found(results, corpus) == expected


@pytest.mark.parametrize("role, sees_secret", [("staff", False), ("admin", True)])
def test_reranker_only_receives_rows_the_role_may_see(monkeypatch, corpus, role, sees_secret):
    monkeypatch.setattr(search_service, "embed_query", lambda query: QUERY)
    sent = []

    def post(url, **kwargs):
        sent.extend(kwargs["json"]["texts"])
        ranks = [{"index": index, "score": 0.0} for index in range(len(sent))]
        return httpx.Response(200, json=ranks, request=httpx.Request("POST", url))

    monkeypatch.setattr(search_service.httpx, "post", post)

    search_service.search_knowledge("what are the rules?", role)

    passages = "\n".join(sent)
    assert "Every employee gets 20 days" in passages and "Receipts are required" in passages
    assert ("Senior engineers" in passages) is sees_secret


def test_one_format_of_a_document_keeps_all_its_sections_and_hides_its_copies(database):
    run = uuid4().hex[:8]
    user_id = execute(
        "INSERT INTO users (email, password_hash, role) VALUES (%s, 'x', 'admin') RETURNING id",
        f"formats-{run}@example.test",
    )[0]
    pdf, docx = files_repository.create_many(
        [
            (f"formats/{run}-report.pdf", "application/pdf", f"sha-pdf-{run}", "general"),
            (f"formats/{run}-report.docx", "application/octet-stream", f"sha-docx-{run}", "general"),
        ],
        user_id,
    )
    try:
        for file, heading, vector in ((pdf, "Page 1", unit_vector(0.6, 0.8)), (docx, "Costs", unit_vector(1, 0.6))):
            chunks = [Chunk(file["path"], heading, f"Fact {part}.", ()) for part in (1, 2)]
            knowledge_chunks_repository.swap_active_set(file["id"], chunks, [vector, vector])

        results = search_repository.search_chunks(QUERY, ("general",), top_k=10)

        ours = [row for row in results if row["stem"] == f"{run}-report"]
        assert [row["heading"] for row in ours] == ["Page 1", "Page 1"]
        assert {row["content"] for row in ours} == {"Fact 1.", "Fact 2."}
    finally:
        ids = [pdf["id"], docx["id"]]
        for table in ("knowledge_chunks", "chunk_sets", "index_jobs", "files"):
            execute(f"DELETE FROM {table} WHERE {'id' if table == 'files' else 'file_id'} = ANY(%s)", ids)
        execute("DELETE FROM users WHERE id = %s", user_id)


def test_changing_a_file_to_confidential_hides_it_from_staff_immediately(corpus):
    files_repository.update_access_level(corpus.general["id"], "confidential")
    try:
        assert found(search_repository.search_chunks(QUERY, ("general",), top_k=10), corpus) == set()
        assert found(search_repository.search_chunks(QUERY, ("general", "confidential"), top_k=10), corpus) == {
            "general", "confidential"}
    finally:
        files_repository.update_access_level(corpus.general["id"], "general")
    assert found(search_repository.search_chunks(QUERY, ("general",), top_k=10), corpus) == {"general"}


def test_only_active_chunk_sets_are_searchable(corpus):
    execute("UPDATE chunk_sets SET status = 'superseded' WHERE file_id = %s", corpus.general["id"])
    try:
        assert found(search_repository.search_chunks(QUERY, ("general", "confidential"), top_k=10), corpus) == {
            "confidential"}
    finally:
        execute("UPDATE chunk_sets SET status = 'active' WHERE file_id = %s", corpus.general["id"])


def test_source_preview_lookup_respects_access_level(corpus):
    general_title, secret_title = f"{corpus.run}-handbook.txt", f"{corpus.run}-salaries.txt"

    assert search_repository.find_source(None, general_title, "Leave policy", ("general",)) is not None
    assert search_repository.find_source(None, secret_title, "Pay bands", ("general",)) is None
    preview = search_repository.find_source(None, secret_title, "Pay bands", ("general", "confidential"))
    assert preview is not None and "Senior engineers" in preview["content"]


def test_file_listing_hides_confidential_files_from_general_only_roles(corpus):
    def listed(levels):
        return {str(f["id"]) for f in files_repository.list_all(levels)}

    ids = {str(corpus.general["id"]), str(corpus.secret["id"])}
    assert listed(("general",)) & ids == {str(corpus.general["id"])}
    assert listed(("general", "confidential")) & ids == ids


def test_keyword_match_finds_a_chunk_the_vector_search_misses(corpus):
    unrelated = unit_vector(0, 0, 1)  # cosine 0 with both chunks: below the similarity floor

    assert found(search_repository.search_chunks(unrelated, ("general",), top_k=10), corpus) == set()
    assert found(
        search_repository.search_chunks(unrelated, ("general",), top_k=10, query_text="how many days of leave?"), corpus
    ) == {"general"}


def test_keyword_match_finds_a_chunk_by_its_file_name_and_returns_the_title(corpus):
    unrelated = unit_vector(0, 0, 1)  # below the similarity floor, so only the keyword search can match

    results = search_repository.search_chunks(unrelated, ("general",), top_k=10, query_text="handbook")

    assert found(results, corpus) == {"general"}
    assert next(row for row in results if row["file_id"] == corpus.general["id"])["file_path"] == corpus.general["path"]


def test_file_name_match_does_not_reveal_a_confidential_file_to_general_roles(corpus):
    unrelated = unit_vector(0, 0, 1)

    assert found(search_repository.search_chunks(unrelated, ("general",), top_k=10, query_text="salaries"), corpus) == set()
    assert found(
        search_repository.search_chunks(unrelated, ("general", "confidential"), top_k=10, query_text="salaries"), corpus
    ) == {"confidential"}


def index_file(path, access_level, user_id, sections):
    file = files_repository.create_many([(path, "text/plain", f"sha-{path}", access_level)], user_id)[0]
    chunks = [
        Chunk(title=path, heading=heading, content=f"{heading} text.", source_locations=({"page": 1},))
        for heading, _ in sections
    ]
    knowledge_chunks_repository.swap_active_set(file["id"], chunks, [vector for _, vector in sections])
    return file


@pytest.fixture
def owner(database):
    user_id = execute(
        "INSERT INTO users (email, password_hash, role) VALUES (%s, 'x', 'admin') RETURNING id",
        f"copies-{uuid4().hex[:8]}@example.test",
    )[0]
    files = []
    yield SimpleNamespace(id=user_id, files=files)
    ids = [file["id"] for file in files]
    for table in ("knowledge_chunks", "chunk_sets", "index_jobs", "files"):
        execute(f"DELETE FROM {table} WHERE {'id' if table == 'files' else 'file_id'} = ANY(%s)", ids)
    execute("DELETE FROM users WHERE id = %s", user_id)


def test_files_sharing_a_name_but_not_a_subject_both_stay_in_results(owner):
    run = uuid4().hex[:8]
    owner.files += [
        index_file(f"pdf/{run}-budget.pdf", "general", owner.id, [("Spending", unit_vector(1, 0))]),
        index_file(f"xlsx/{run}-budget.xlsx", "general", owner.id, [("Travel", unit_vector(1, 1))]),
    ]

    stems = [row for row in search_repository.search_chunks(QUERY, ("general",), top_k=10) if run in row["stem"]]

    assert {row["heading"] for row in stems} == {"Spending", "Travel"}


def test_copies_whose_names_differ_only_by_case_collapse(owner):
    run = uuid4().hex[:8]
    owner.files += [
        index_file(f"pdf/{run}-Report.pdf", "general", owner.id, [("Summary", unit_vector(1, 0))]),
        index_file(f"docx/{run}-report.docx", "general", owner.id, [("Summary", unit_vector(1, 0))]),
    ]

    results = search_repository.search_chunks(QUERY, ("general",), top_k=10)

    assert len([row for row in results if run in row["stem"]]) == 1


def test_format_copies_do_not_crowd_another_document_out_of_the_pool(owner):
    run = uuid4().hex[:8]
    sections = [(f"Section {index}", unit_vector(1, 0.01 * index)) for index in range(10)]
    owner.files += [
        index_file(f"{ext}/{run}-guide.{ext}", "general", owner.id, sections)
        for ext in ("pdf", "docx", "md", "txt", "pptx", "xlsx")
    ]
    owner.files.append(
        index_file(f"txt/{run}-other.txt", "general", owner.id, [("Other", unit_vector(1, -0.2))])
    )

    # 6 copies of 10 sections rank above "Other": 60 rows, more than the 56 rows the top 14 results keep.
    results = search_repository.search_chunks(QUERY, ("general",), top_k=14)

    assert "Other" in {row["heading"] for row in results}



def test_a_rare_query_word_outranks_a_name_found_everywhere(owner):
    run = uuid4().hex[:8]
    for name, content in (
        ("decoy1", "Zorblax Zorblax serves many industries."),
        ("decoy2", "Zorblax works across industries, Zorblax says."),
        ("decoy3", "Zorblax industries overview."),
        ("rules", "Zorblax refuses tobacco work."),
    ):
        path = f"keyword/{run}-{name}.txt"
        file = files_repository.create_many([(path, "text/plain", f"sha-{path}", "general")], owner.id)[0]
        owner.files.append(file)
        chunk = Chunk(title=path, heading="Section", content=content, source_locations=())
        # Orthogonal to the query vector, so only keyword search can find these.
        knowledge_chunks_repository.swap_active_set(file["id"], [chunk], [unit_vector(0, 0, 1)])

    results = search_repository.search_chunks(
        unit_vector(1, 0), ("general",), top_k=10, query_text="Which industries does Zorblax refuse?"
    )
    ours = {str(file["id"]): file["path"].rsplit("-", 1)[-1] for file in owner.files}

    assert [ours[str(r["file_id"])] for r in results if str(r["file_id"]) in ours][0] == "rules.txt"


def cite(owner_id, *chunks):
    """Save an answer citing these (chunk_id, path, heading) passages; returns its conversation."""
    conversation = execute("INSERT INTO conversations (owner_id, title) VALUES (%s, 't') RETURNING id", owner_id)[0]
    citations = [{"chunk_id": str(chunk_id), "title": path, "heading": heading} for chunk_id, path, heading in chunks]
    execute(
        "INSERT INTO messages (conversation_id, sequence, role, content, citations) "
        "VALUES (%s, 1, 'assistant', 'answer', %s)",
        conversation, Jsonb(citations),
    )
    return conversation


def chunk_id(file, heading):
    """The file's active chunk under this heading."""
    return execute(
        "SELECT kc.id FROM knowledge_chunks kc JOIN chunk_sets cs ON cs.id = kc.chunk_set_id AND cs.status = 'active' "
        "WHERE kc.file_id = %s AND kc.heading = %s",
        file["id"], heading,
    )[0]


def exists(chunk):
    return execute("SELECT 1 FROM knowledge_chunks WHERE id = %s", chunk) is not None


@pytest.fixture
def cited_then_reindexed(owner):
    """A file whose "Leave" chunk a saved answer cites, then re-indexed with new text."""
    path = f"citations/{uuid4().hex[:8]}-policy.txt"
    file = index_file(path, "general", owner.id, [("Leave", unit_vector(1, 0)), ("Pay", unit_vector(0, 1))])
    owner.files.append(file)
    cited, uncited = chunk_id(file, "Leave"), chunk_id(file, "Pay")
    conversation = cite(owner.id, (cited, path, "Leave"))
    new = Chunk(title=path, heading="Leave", content="Leave was rewritten.", source_locations=())
    knowledge_chunks_repository.swap_active_set(file["id"], [new], [unit_vector(1, 0)])
    return SimpleNamespace(
        file=file, path=path, title=path.rsplit("/", 1)[-1], cited=cited, uncited=uncited,
        conversation=conversation, owner_id=owner.id,
    )


def preview(role, chunk, title, heading):
    app.dependency_overrides[authenticated] = lambda: {"id": "u1", "role": role}
    try:
        return TestClient(app).post(
            "/chat/source-preview", json={"chunk_id": str(chunk) if chunk else None, "title": title, "heading": heading}
        )
    finally:
        app.dependency_overrides.clear()


def test_a_cited_chunk_still_opens_after_its_file_is_re_indexed(cited_then_reindexed):
    case = cited_then_reindexed

    response = preview("staff", case.cited, case.title, "Leave")
    assert response.status_code == 200 and response.json()["content"] == "Leave text."
    assert not exists(case.uncited)
    results = search_repository.search_chunks(unit_vector(1, 0), ("general",), top_k=10)
    assert [row["content"] for row in results if row["file_id"] == case.file["id"]] == ["Leave was rewritten."]
    # Without a chunk ID, the preview reads the current passage, never the kept one.
    assert preview("staff", None, case.title, "Leave").json()["content"] == "Leave was rewritten."


def test_a_kept_chunk_follows_the_files_current_access_level(cited_then_reindexed):
    case = cited_then_reindexed
    files_repository.update_access_level(case.file["id"], "confidential")

    assert preview("staff", case.cited, case.title, "Leave").status_code == 404
    assert preview("admin", case.cited, case.title, "Leave").json()["content"] == "Leave text."


def test_a_kept_chunk_is_deleted_with_the_last_message_citing_it(cited_then_reindexed):
    case = cited_then_reindexed
    other = cite(case.owner_id, (case.cited, case.path, "Leave"))
    current = chunk_id(case.file, "Leave")
    citing_current = cite(case.owner_id, (current, case.path, "Leave"))

    execute("DELETE FROM messages WHERE conversation_id = %s", case.conversation)
    assert exists(case.cited)  # another answer still cites it
    execute("DELETE FROM conversations WHERE id = %s", other)  # cascades to its messages
    assert not exists(case.cited)
    execute("DELETE FROM conversations WHERE id = %s", citing_current)
    assert exists(current)  # active chunks are never released



@pytest.mark.parametrize("citations", ['{"chunk_id": "x"}', '"text"', '[{"chunk_id": "not-a-uuid"}, "text", 7, {"chunk_id": 5}]'])
def test_deleting_a_message_with_malformed_citations_still_works(cited_then_reindexed, citations):
    case = cited_then_reindexed
    execute(
        "INSERT INTO messages (conversation_id, sequence, role, content, citations) "
        "VALUES (%s, 2, 'assistant', 'old', %s::jsonb)",
        case.conversation, citations,
    )

    execute("DELETE FROM messages WHERE conversation_id = %s", case.conversation)

    assert execute("SELECT 1 FROM messages WHERE conversation_id = %s", case.conversation) is None
    assert not exists(case.cited)  # the well-formed citation in the same delete is still released

def test_a_failed_swap_keeps_the_active_set_and_every_chunk(cited_then_reindexed, monkeypatch):
    case = cited_then_reindexed
    before = execute("SELECT id FROM chunk_sets WHERE file_id = %s AND status = 'active'", case.file["id"])[0]
    real_connect = chunks_repository.get_connection

    class FailsOnActivate:
        def __init__(self):
            self.connection = real_connect()

        def __enter__(self):
            self.connection.__enter__()
            return self

        def __exit__(self, *error):
            return self.connection.__exit__(*error)

        def execute(self, sql, params=None):
            if sql.startswith("UPDATE chunk_sets SET status = 'active'"):
                raise RuntimeError("activation failed")
            return self.connection.execute(sql, params)

    monkeypatch.setattr(chunks_repository, "get_connection", FailsOnActivate)
    monkeypatch.setattr(chunks_repository, "register_vector", lambda proxy: register_vector(proxy.connection))
    newer = Chunk(title=case.path, heading="Leave", content="Newer text.", source_locations=())
    with pytest.raises(RuntimeError, match="activation failed"):
        knowledge_chunks_repository.swap_active_set(case.file["id"], [newer], [unit_vector(1, 0)])

    assert execute("SELECT id FROM chunk_sets WHERE file_id = %s AND status = 'active'", case.file["id"])[0] == before
    assert exists(case.cited) and exists(chunk_id(case.file, "Leave"))
    assert execute("SELECT 1 FROM knowledge_chunks WHERE content = 'Newer text.'") is None

@pytest.mark.parametrize("status", ["completed", "failed", "queued"])
def test_files_indexed_by_an_older_chunker_are_queued_again(owner, status):
    old, current = (
        index_file(f"versions/{uuid4().hex[:8]}-{name}.txt", "general", owner.id, [("Text", unit_vector(1, 0))])
        for name in ("old", "current")
    )
    owner.files.extend([old, current])
    execute(
        "UPDATE index_jobs SET status = %s, attempts = 3, last_error = 'x' WHERE file_id = ANY(%s)",
        status, [old["id"], current["id"]],
    )
    execute("UPDATE chunk_sets SET chunker_version = %s WHERE file_id = %s", CHUNKER_VERSION - 1, old["id"])

    index_jobs_repository.queue_outdated(CHUNKER_VERSION)

    state = lambda file: execute("SELECT status, attempts, last_error FROM index_jobs WHERE file_id = %s", file["id"])
    assert state(old) == ("queued", 0, None)
    assert state(current) == (status, 3, "x")


def test_one_file_does_not_crowd_another_out_of_the_top_results(owner):
    run = uuid4().hex[:8]
    dominant = index_file(
        f"div/{run}-first.txt",
        "general",
        owner.id,
        [(f"Part {i}", unit_vector(1, 0.01 * i)) for i in range(6)],
    )
    second = index_file(
        f"div/{run}-second.txt",
        "general",
        owner.id,
        [("Other fact", unit_vector(0.9, -0.3))],
    )
    owner.files.extend([dominant, second])

    results = search_repository.search_chunks(unit_vector(1, 0), ("general",), top_k=6)
    ours = [row for row in results if run in row["stem"]]

    assert any(row["file_id"] == second["id"] for row in ours)
    assert sum(row["file_id"] == dominant["id"] for row in ours[:4]) == 3
