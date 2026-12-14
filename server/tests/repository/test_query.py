import pytest

import model.repository.query as mod
from model.repository.query import QueryDTO


def test_querydto_from_row():
    dto = QueryDTO.from_row((7, "kw", '{"p":1}', 6))
    assert dto.id == 7
    assert dto.search_keyword == "kw"
    assert dto.query_params == '{"p":1}'
    assert dto.upload_id == 6


def test_querydto_from_short_row_has_no_upload():
    dto = QueryDTO.from_row((7, "kw", "{}"))
    assert dto.upload_id is None


def test_get_query_by_id_monkeypatch(monkeypatch):
    executed = []

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def cursor(self):
            return self

        def execute(self, sql, params):
            executed.append((sql, params))

        def fetchone(self):
            return (7, "k", "{}", None)

        def close(self):
            pass

    monkeypatch.setattr(mod, "db_connection", lambda: FakeConn())
    dto = mod.get_query_by_id(7)

    assert dto.id == 7
    assert dto.upload_id is None
    assert "WHERE id = ?" in executed[0][0]
    assert executed[0][1] == (7,)


def test_get_query_by_id_raises_when_missing(monkeypatch):
    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def cursor(self):
            return self

        def execute(self, sql, params):
            pass

        def fetchone(self):
            return None

        def close(self):
            pass

    monkeypatch.setattr(mod, "db_connection", lambda: FakeConn())
    with pytest.raises(ValueError, match="No query found for ID"):
        mod.get_query_by_id(7)


def test_get_query_by_upload_id_monkeypatch(monkeypatch):
    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def cursor(self):
            return self

        def execute(self, sql, params):
            pass

        def fetchone(self):
            return (3, "k", "{}", 1)

        def close(self):
            pass

    monkeypatch.setattr(mod, "db_connection", lambda: FakeConn())
    dto = mod.get_query_by_upload_id(1)
    assert dto.id == 3
    assert dto.upload_id == 1


def test_get_query_by_upload_id_returns_the_newest_query(monkeypatch):
    captured = {}

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def cursor(self):
            return self

        def execute(self, sql, params):
            captured["sql"] = sql

        def fetchone(self):
            return (3, "k", "{}", 1)

        def close(self):
            pass

    monkeypatch.setattr(mod, "db_connection", lambda: FakeConn())
    mod.get_query_by_upload_id(1)

    normalised = " ".join(captured["sql"].split()).upper()
    # timestamp only has 1s resolution, so the newest query must be picked by id
    assert "ORDER BY ID DESC" in normalised
    assert "LIMIT 1" in normalised
