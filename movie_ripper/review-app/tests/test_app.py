import json

import pytest

import app as review_app_module


@pytest.fixture()
def client(tmp_path, monkeypatch):
    pending_root = tmp_path / "pending_review"
    pending_root.mkdir(parents=True)
    manifest_dir = pending_root / "disc123_manifest"
    manifest_dir.mkdir(parents=True)
    output_file = manifest_dir / "sample.mkv"
    output_file.write_bytes(b"fake video")

    manifest = {
        "disc_id": "disc123",
        "disc_label": "Sample Disc",
        "titles": [
            {
                "index": 1,
                "output_filename": "sample.mkv",
                "suggested": "review",
                "review_status": "pending",
                "duration": "01:00:00",
                "chapters": 10,
                "confidence": "low",
            }
        ],
    }
    (manifest_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    movies_base = tmp_path / "movies"
    shows_base = tmp_path / "shows"
    history_dir = tmp_path / "history"
    log_dir = tmp_path / "logs"
    movies_base.mkdir(parents=True)
    shows_base.mkdir(parents=True)
    (shows_base / "Demo Show" / "Season 01").mkdir(parents=True)
    (shows_base / "Demo Show" / "Season 01" / "Episode01.mkv").write_bytes(b"fake show video")
    history_dir.mkdir(parents=True)
    log_dir.mkdir(parents=True)

    monkeypatch.setattr(review_app_module, "PENDING_REVIEW_BASE", pending_root)
    monkeypatch.setattr(review_app_module, "LOG_DIR", log_dir)
    monkeypatch.setattr(review_app_module, "MOVIES_BASE", movies_base)
    monkeypatch.setattr(review_app_module, "SHOWS_BASE", shows_base)
    monkeypatch.setattr(review_app_module, "HISTORY_DIR", history_dir)
    monkeypatch.setattr(review_app_module, "CSV_FILE", log_dir / "rip-log.csv")
    monkeypatch.setattr(review_app_module, "AUDIT_LOG_PATH", log_dir / "review-audit.jsonl")
    review_app_module.app.config["AUDIT_LOG_PATH"] = log_dir / "review-audit.jsonl"

    review_app_module.app.config.update(TESTING=True)
    with review_app_module.app.test_client() as client:
        yield client


def test_finalize_redirects_to_queue_and_writes_audit_log(client):
    response = client.post(
        "/review/disc123/1",
        data={"action": "main_feature", "final_name": "Sample Name"},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["Location"].startswith("/review?notice=")
    assert "finalized" in response.headers["Location"].lower()

    audit_log = review_app_module.app.config["AUDIT_LOG_PATH"]
    audit_lines = audit_log.read_text(encoding="utf-8").splitlines()
    assert len(audit_lines) >= 1


def test_finalize_uses_unique_movie_folder_when_name_exists(client):
    existing = review_app_module.MOVIES_BASE / "Sample Name"
    existing.mkdir(parents=True)
    (existing / "existing.mkv").write_bytes(b"old")

    response = client.post(
        "/review/disc123/1",
        data={"action": "main_feature", "final_name": "Sample Name"},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert (existing / "existing.mkv").exists()

    unique_dir = review_app_module.MOVIES_BASE / "Sample Name_2"
    assert unique_dir.exists()
    moved_files = list(unique_dir.rglob("*.mkv"))
    assert moved_files


def test_shows_routes_render_and_move_entry(client):
    response = client.get("/shows")
    assert response.status_code == 200
    assert b"Demo Show" in response.data

    move_response = client.post(
        "/shows/Demo%20Show/move-entry",
        data={
            "relative_path": "Season 01/Episode01.mkv",
            "target_parent": "",
        },
        follow_redirects=False,
    )

    assert move_response.status_code == 302
    assert (review_app_module.SHOWS_BASE / "Demo Show" / "Episode01.mkv").exists()
