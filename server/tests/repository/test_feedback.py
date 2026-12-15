from types import SimpleNamespace

import model.repository.feedback as mod
from model.repository.feedback import RerankFeedback


def test_rerankfeedback_from_row():
    row = ("http://a", "MORE")
    rf = RerankFeedback.from_row(row)
    assert rf.item_url == "http://a"


def test_rerankfeedback_from_row_with_aesthetic():
    row = ("http://a", "MORE", None, "formal")
    rf = RerankFeedback.from_row(row)
    assert rf.item_url == "http://a"
    assert rf.feedback_type == "MORE"
    assert rf.aesthetic == "formal"


def test_get_feedback_for_query_is_keyed_by_query_id(monkeypatch):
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

        def fetchall(self):
            return [("u1", "MORE"), ("u2", "LESS")]

        def close(self):
            pass

    monkeypatch.setattr(mod, "db_connection", lambda: FakeConn())
    res = mod.get_feedback_for_query(7)

    assert len(res) == 2
    assert res[0].feedback_type in ("MORE", "LESS")
    sql, params = executed[0]
    assert "WHERE query_id = ?" in sql
    assert params == (7,)


def test_insert_feedback_for_query_omits_the_upload_id(monkeypatch):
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

        def close(self):
            pass

    monkeypatch.setattr(mod, "db_connection", lambda: FakeConn())
    mod.insert_feedback_for_query(7, "u1", "MORE", "sleeves", "formal")

    sql, params = executed[0]
    assert "INSERT INTO rerank_feedback (query_id, upload_id" in sql
    assert "VALUES (?, NULL" in sql
    assert params == (7, "u1", "MORE", "sleeves", "formal", None)


def test_delete_last_feedback_deletes_max_id_row_for_query(monkeypatch):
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
            return (42,)

        def close(self):
            pass

    monkeypatch.setattr(mod, "db_connection", lambda: FakeConn())
    assert mod.delete_last_feedback_for_query(7) is True
    select_sql, select_params = executed[0]
    assert "WHERE query_id = ?" in select_sql
    assert select_params == (7,)
    delete_sql, delete_params = executed[-1]
    assert "DELETE FROM rerank_feedback WHERE id" in delete_sql
    assert delete_params == (42,)


def test_delete_last_feedback_noop_when_empty(monkeypatch):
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
    assert mod.delete_last_feedback_for_query(7) is False


def test_get_last_feedback_for_query_returns_most_recent(monkeypatch):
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
            return ("u2", "LESS", "sleeves", None)

        def close(self):
            pass

    monkeypatch.setattr(mod, "db_connection", lambda: FakeConn())
    fb = mod.get_last_feedback_for_query(7)

    assert fb.item_url == "u2"
    assert fb.feedback_type == "LESS"
    assert fb.concept == "sleeves"
    assert "WHERE query_id = ?" in executed[0][0]
    assert executed[0][1] == (7,)


def test_get_last_feedback_for_query_none_when_empty(monkeypatch):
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
    assert mod.get_last_feedback_for_query(7) is None


def test_upload_compatibility_wrappers_resolve_the_newest_query(monkeypatch):
    monkeypatch.setattr(mod, "get_query_by_upload_id", lambda uid: SimpleNamespace(id=7))
    inserted = []
    monkeypatch.setattr(mod, "insert_feedback_for_query", lambda *args: inserted.append(args))
    monkeypatch.setattr(mod, "get_feedback_for_query", lambda query_id: [query_id])
    monkeypatch.setattr(mod, "get_last_feedback_for_query", lambda query_id: query_id)
    monkeypatch.setattr(mod, "delete_last_feedback_for_query", lambda query_id: query_id == 7)

    mod.insert_rerank_feedback(6, "u1", "MORE")
    assert mod.get_feedback_for_upload(6) == [7]
    assert mod.get_last_feedback_for_upload(6) == 7
    assert mod.delete_last_feedback_for_upload(6) is True
    assert inserted == [(7, "u1", "MORE", None, None, None)]
