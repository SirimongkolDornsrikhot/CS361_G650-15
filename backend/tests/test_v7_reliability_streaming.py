"""F13 (stale ImportBatch recovery) and F14 (memory-safe streaming PDF download) tests."""

from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from config import settings
from imports_service import STALE_IMPORT_ERROR_MESSAGE, recover_stale_imports
from main import app, run_startup_tasks
import models
from routers import imports as imports_router
import storage
from tests.test_auth import bearer, cognito, token_for  # noqa: F401


# ---------------------------------------------------------------------------
# F13: Stale Import Recovery
# ---------------------------------------------------------------------------

def test_routers_imports_reexports_recover_stale_imports():
    assert imports_router.recover_stale_imports is recover_stale_imports


def test_recover_stale_imports_transitions_only_processing_and_cleans_storage(db_session):
    source = db_session.query(models.FeedbackSource).filter_by(code="coop_system").one()
    now = datetime.now(timezone.utc)
    stale_key = "imports/stale/crash.csv"
    storage.put_file(stale_key, b"external_id\n1\n")

    processing_batch = models.ImportBatch(
        kind="feedback",
        feedback_source_id=source.id,
        file_name="crash.csv",
        storage_key=stale_key,
        status="processing",
        total_rows=0,
        valid_rows=0,
        invalid_rows=0,
        errors=[],
        preview_data=[],
        created_at=now,
    )
    previewed_batch = models.ImportBatch(
        kind="feedback",
        feedback_source_id=source.id,
        file_name="ok.csv",
        status="previewed",
        total_rows=1,
        valid_rows=1,
        invalid_rows=0,
        errors=[],
        preview_data=[{"external_id": "1"}],
        created_at=now,
    )
    committed_batch = models.ImportBatch(
        kind="outcome",
        feedback_source_id=source.id,
        file_name="done.csv",
        status="committed",
        total_rows=1,
        valid_rows=1,
        invalid_rows=0,
        errors=[],
        preview_data=[],
        created_at=now,
        committed_at=now,
    )
    rolled_back_batch = models.ImportBatch(
        kind="feedback",
        feedback_source_id=source.id,
        file_name="rb.csv",
        status="rolled_back",
        created_at=now,
        rolled_back_at=now,
    )
    failed_batch = models.ImportBatch(
        kind="feedback",
        feedback_source_id=source.id,
        file_name="err.csv",
        status="failed",
        errors=[{"row": None, "message": "existing failure"}],
        created_at=now,
    )
    db_session.add_all(
        [processing_batch, previewed_batch, committed_batch, rolled_back_batch, failed_batch]
    )
    db_session.commit()

    assert recover_stale_imports(db_session) == 1
    assert recover_stale_imports(db_session) == 0

    db_session.expire_all()
    assert processing_batch.status == "failed"
    assert processing_batch.storage_key is None
    assert processing_batch.errors == [{"row": None, "message": STALE_IMPORT_ERROR_MESSAGE}]
    with pytest.raises(storage.StorageError):
        storage.get_file(stale_key)

    assert previewed_batch.status == "previewed"
    assert committed_batch.status == "committed"
    assert rolled_back_batch.status == "rolled_back"
    assert failed_batch.status == "failed"
    assert failed_batch.errors == [{"row": None, "message": "existing failure"}]


def test_run_startup_tasks_recovers_stale_imports_on_isolated_engine(tmp_path):
    isolated = create_engine(f"sqlite:///{tmp_path / 'stale_recovery.db'}")
    try:
        run_startup_tasks(isolated)
        with Session(bind=isolated) as session:
            source = session.query(models.FeedbackSource).filter_by(code="coop_system").one()
            stale = models.ImportBatch(
                kind="feedback",
                feedback_source_id=source.id,
                file_name="interrupted.csv",
                status="processing",
                created_at=datetime.now(timezone.utc),
            )
            session.add(stale)
            session.commit()
            stale_id = stale.id

        run_startup_tasks(isolated)

        with Session(bind=isolated) as session:
            recovered = session.get(models.ImportBatch, stale_id)
            assert recovered.status == "failed"
            assert recovered.errors == [{"row": None, "message": STALE_IMPORT_ERROR_MESSAGE}]
    finally:
        isolated.dispose()


def test_app_lifespan_recovers_stale_processing_import_on_boot(client, cognito, db_session):
    source = db_session.query(models.FeedbackSource).filter_by(code="coop_system").one()
    stale = models.ImportBatch(
        kind="feedback",
        feedback_source_id=source.id,
        file_name="lifespan-stale.csv",
        status="processing",
        created_at=datetime.now(timezone.utc),
    )
    db_session.add(stale)
    db_session.commit()
    stale_id = stale.id

    headers = bearer(token_for(client, "staff"))
    with TestClient(app) as boot_client:
        res = boot_client.get(f"/api/v1/imports/{stale_id}", headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "failed"
        assert body["errors"] == [{"row": None, "message": STALE_IMPORT_ERROR_MESSAGE}]


# ---------------------------------------------------------------------------
# F14: Memory-Safe Streaming PDF Download
# ---------------------------------------------------------------------------

def _create_published_doc(db_session, *, key="documents/large.pdf", file_name="รายงานความร่วมมือ.pdf", size_bytes=None):
    doc = models.Document(
        name="Large Agreement",
        document_kind="agreement",
        file_availability="available",
        storage_key=key,
        file_name=file_name,
        mime_type="application/pdf",
        size_bytes=size_bytes,
        uploaded_at=datetime.now(timezone.utc),
        is_published=True,
        cstu_status="keep",
        sources=[
            models.Source(
                source_url="https://example.test/doc-stream",
                source_type="official_document",
                source_checked_at=datetime.now(timezone.utc),
                verification_status="verified",
            )
        ],
    )
    db_session.add(doc)
    db_session.commit()
    return doc


def test_local_streaming_download_and_signed_download_chunked(client, db_session, cognito, monkeypatch):
    payload = b"%PDF-1.4\n" + (b"0123456789ABCDEF" * 13000)  # ~208 KB (> 3 x 64 KB chunks)
    key = "documents/multi-chunk.pdf"
    storage.put_file(key, payload)
    doc = _create_published_doc(db_session, key=key, file_name="สัญญา.pdf", size_bytes=len(payload))

    def forbid_get_file(_key):
        raise AssertionError("storage.get_file must not be called for document streaming")

    monkeypatch.setattr(storage, "get_file", forbid_get_file)

    dl = client.get(f"/api/v1/documents/{doc.id}/download")
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith("application/pdf")
    assert "filename*=UTF-8''" in dl.headers["content-disposition"]
    assert dl.content == payload

    signed_info = client.get(
        f"/api/v1/documents/{doc.id}/internal-url",
        headers=bearer(token_for(client, "staff")),
    ).json()
    parsed = urlparse(signed_info["url"])
    qs = parse_qs(parsed.query)
    signed = client.get(parsed.path, params={"expires": qs["expires"][0], "signature": qs["signature"][0]})
    assert signed.status_code == 200
    assert signed.headers["content-type"].startswith("application/pdf")
    assert "filename*=UTF-8''" in signed.headers["content-disposition"]
    assert signed.content == payload


def test_stream_file_local_yields_bounded_chunks_and_closes_handle_on_early_exit(monkeypatch):
    payload = b"%PDF-1.4\n" + (b"X" * 150_000)
    key = "documents/handle-close.pdf"
    storage.put_file(key, payload)

    opened_handles = []
    real_open = open

    def tracking_open(*args, **kwargs):
        handle = real_open(*args, **kwargs)
        opened_handles.append(handle)
        return handle

    monkeypatch.setattr("builtins.open", tracking_open)

    chunks = list(storage.stream_file(key, chunk_size=65536))
    assert len(chunks) == 3
    assert all(len(c) <= 65536 for c in chunks)
    assert b"".join(chunks) == payload
    assert opened_handles[-1].closed is True

    # Early close (simulating client disconnect) must still close the file handle
    gen = storage.stream_file(key, chunk_size=65536)
    first = next(gen)
    assert len(first) == 65536
    assert opened_handles[-1].closed is False
    gen.close()
    assert opened_handles[-1].closed is True


def test_streaming_download_missing_file_returns_pre_stream_404(client, db_session, cognito):
    key = "documents/missing-on-disk.pdf"
    storage.put_file(key, b"%PDF-1.4\ntemp")
    doc = _create_published_doc(db_session, key=key)
    signed_info = client.get(
        f"/api/v1/documents/{doc.id}/internal-url",
        headers=bearer(token_for(client, "staff")),
    ).json()
    storage.delete_file(key)

    res = client.get(f"/api/v1/documents/{doc.id}/download")
    assert res.status_code == 404
    assert "not found" in res.json()["detail"].lower()

    parsed = urlparse(signed_info["url"])
    qs = parse_qs(parsed.query)
    signed_res = client.get(parsed.path, params={"expires": qs["expires"][0], "signature": qs["signature"][0]})
    assert signed_res.status_code == 404


def test_s3_stream_file_and_missing_object_404(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "s3")
    monkeypatch.setattr(settings, "S3_BUCKET", "test-docs-bucket")

    class FakeBody:
        def __init__(self, chunks):
            self._chunks = chunks
            self.closed = False
            self.chunk_sizes = []

        def iter_chunks(self, chunk_size=65536):
            self.chunk_sizes.append(chunk_size)
            for chunk in self._chunks:
                yield chunk

        def close(self):
            self.closed = True

    bodies = []

    class FakeS3:
        def __init__(self):
            self.missing = False

        def get_object(self, Bucket, Key):
            assert Bucket == "test-docs-bucket"
            if self.missing:
                raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "Not found"}}, "GetObject")
            body = FakeBody([b"%PDF-1.4\n", b"chunk-two", b"", b"chunk-three"])
            bodies.append(body)
            return {"Body": body}

    fake_s3 = FakeS3()
    monkeypatch.setattr(storage, "_s3_client", lambda: fake_s3)

    doc = _create_published_doc(db_session, key="documents/s3-item.pdf", file_name="s3-report.pdf")
    res = client.get(f"/api/v1/documents/{doc.id}/download")
    assert res.status_code == 200
    assert res.content == b"%PDF-1.4\nchunk-twochunk-three"
    assert bodies[-1].chunk_sizes == [storage.STREAM_CHUNK_SIZE]
    assert bodies[-1].closed is True

    # Early GeneratorExit closes S3 StreamingBody too
    gen = storage.stream_file("documents/s3-item.pdf")
    assert next(gen) == b"%PDF-1.4\n"
    assert bodies[-1].closed is False
    gen.close()
    assert bodies[-1].closed is True

    # Missing S3 object -> pre-stream 404
    fake_s3.missing = True
    missing_res = client.get(f"/api/v1/documents/{doc.id}/download")
    assert missing_res.status_code == 404
