"""Integration tests using FastAPI TestClient."""

from backend.models import AppConfig, Movie


def test_read_tags_empty(client):
    resp = client.get("/movies/tags")
    assert resp.status_code == 200
    assert resp.json() == []


def test_create_and_read_tag(client):
    resp = client.post("/movies/tags", json={"name": "test-tag"})
    assert resp.status_code == 200
    tag = resp.json()
    assert tag["name"] == "test-tag"

    resp2 = client.get("/movies/tags")
    assert resp2.status_code == 200
    assert len(resp2.json()) == 1


def test_delete_tag(client):
    resp = client.post("/movies/tags", json={"name": "to-delete"})
    tag_id = resp.json()["id"]

    resp2 = client.delete(f"/movies/tags/{tag_id}")
    assert resp2.status_code == 200
    assert resp2.json()["ok"] is True

    resp3 = client.get("/movies/tags")
    assert len(resp3.json()) == 0


def test_settings_crud(client, db_session):
    # Ensure config row exists
    config = db_session.get(AppConfig, 1)
    if not config:
        config = AppConfig(id=1)
        db_session.add(config)
        db_session.commit()

    resp = client.get("/movies/settings")
    assert resp.status_code == 200
    data = resp.json()
    assert "optimize_max_workers" in data

    resp2 = client.patch("/movies/settings", json={"optimize_max_workers": 2})
    assert resp2.status_code == 200
    assert resp2.json()["optimize_max_workers"] == 2


def test_generation_status(client):
    resp = client.get("/movies/generation-status")
    assert resp.status_code == 200
    data = resp.json()
    assert "is_running" in data


def test_auto_tag_status(client):
    resp = client.get("/movies/auto-tag-status")
    assert resp.status_code == 200


def test_auto_actress_status(client):
    resp = client.get("/movies/auto-actress-status")
    assert resp.status_code == 200


def test_optimize_batch_status(client):
    resp = client.get("/movies/optimize/batch-status")
    assert resp.status_code == 200


def test_faststart_batch_status(client):
    resp = client.get("/movies/faststart/batch-status")
    assert resp.status_code == 200


def test_read_movies_empty(client):
    resp = client.get("/movies")
    assert resp.status_code == 200
    assert resp.json() == []


def test_get_movie_not_found(client):
    resp = client.get("/movies/9999")
    assert resp.status_code == 404
