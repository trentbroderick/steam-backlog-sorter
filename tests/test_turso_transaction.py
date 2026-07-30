import pytest
from libsql_client.hrana.convert import _batch_to_proto

import server


class FakeClient:
    def __init__(self, fail=False):
        self.fail = fail
        self.batches = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, _exc_type, _exc, _traceback):
        return False

    async def batch(self, statements):
        self.batches.append(statements)
        if self.fail:
            raise RuntimeError("simulated batch failure")
        return []


@pytest.mark.asyncio
async def test_execute_turso_transaction_submits_one_atomic_http_batch(monkeypatch):
    client = FakeClient()
    client_options = []

    def create_client(**kwargs):
        client_options.append(kwargs)
        return client

    monkeypatch.setattr(server, "TURSO_URL", "https://database.example.test")
    monkeypatch.setattr(server.libsql_client, "create_client", create_client)

    statements = [
        ("DELETE FROM game_scores", None),
        ("INSERT INTO game_scores VALUES (?)", [1]),
    ]
    await server._execute_turso_transaction(statements)

    assert [
        [(statement.sql, statement.args) for statement in batch]
        for batch in client.batches
    ] == [statements]
    assert client_options[0]["url"] == "https://database.example.test"


@pytest.mark.asyncio
async def test_execute_turso_transaction_propagates_batch_failure(monkeypatch):
    client = FakeClient(fail=True)
    monkeypatch.setattr(
        server.libsql_client,
        "create_client",
        lambda **_kwargs: client,
    )

    with pytest.raises(RuntimeError, match="simulated batch failure"):
        await server._execute_turso_transaction(
            [("DELETE FROM game_scores", None), ("BROKEN", None)]
        )


def test_libsql_http_batch_protocol_commits_or_rolls_back_atomically():
    batch = _batch_to_proto(
        [
            ("DELETE FROM game_scores", None),
            ("INSERT INTO game_scores VALUES (?)", [1]),
        ]
    )
    steps = batch["steps"]

    assert steps[0]["stmt"]["sql"] == "BEGIN"
    assert steps[-2]["stmt"]["sql"] == "COMMIT"
    assert steps[-1]["stmt"]["sql"] == "ROLLBACK"
    assert steps[-2]["condition"]["type"] == "ok"
    assert steps[-1]["condition"]["type"] == "not"
