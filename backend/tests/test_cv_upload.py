"""Uploaded CV document acceptance tests (issue #33)."""

import uuid
import zipfile
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app
from app.services.cv_uploads import MAX_DOCX_UNCOMPRESSED_BYTES, extract_text

PASSWORD = "correct-horse-battery"
PDF_TYPE = "application/pdf"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def app(engine) -> Iterator[TestClient]:
    yield TestClient(create_app())


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(get_settings(), "cv_upload_dir", str(tmp_path))
    return tmp_path


def _auth(client: TestClient, email: str) -> dict[str, str]:
    response = client.post("/auth/register", json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _upload(
    client: TestClient,
    headers: dict[str, str],
    filename: str,
    data: bytes,
    content_type: str,
):
    return client.post(
        "/cv/documents",
        headers=headers,
        files={"file": (filename, data, content_type)},
    )


@pytest.mark.parametrize(
    ("filename", "content_type", "expected"),
    [
        ("cv_sample.pdf", PDF_TYPE, "Python Engineer builds APIs"),
        ("cv_sample.docx", DOCX_TYPE, "Built FastAPI services"),
    ],
)
def test_extract_text_from_fixture(filename: str, content_type: str, expected: str) -> None:
    assert expected in extract_text((FIXTURES / filename).read_bytes(), content_type)


def test_upload_list_download_and_owner_isolation(app: TestClient, upload_dir: Path) -> None:
    owner = _auth(app, "cvupload-owner@example.com")
    other = _auth(app, "cvupload-other@example.com")
    pdf = (FIXTURES / "cv_sample.pdf").read_bytes()
    docx = (FIXTURES / "cv_sample.docx").read_bytes()

    first = _upload(app, owner, "../../resume.pdf", pdf, PDF_TYPE)
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["version"] == 1
    assert first_body["original_filename"] == "resume.pdf"
    assert "Python Engineer" in first_body["extracted_text"]

    second = _upload(app, owner, "resume.docx", docx, DOCX_TYPE)
    assert second.status_code == 201, second.text
    assert second.json()["version"] == 2

    listing = app.get("/cv/documents", headers=owner)
    assert listing.status_code == 200
    assert [item["version"] for item in listing.json()] == [2, 1]

    document_id = first_body["id"]
    metadata = app.get(f"/cv/documents/{document_id}", headers=owner)
    assert metadata.status_code == 200
    assert metadata.json()["id"] == document_id

    download = app.get(f"/cv/documents/{document_id}/download", headers=owner)
    assert download.status_code == 200
    assert download.content == pdf
    assert "resume.pdf" in download.headers["content-disposition"]

    assert app.get("/cv/documents", headers=other).json() == []
    assert app.get(f"/cv/documents/{document_id}", headers=other).status_code == 404
    assert app.get(f"/cv/documents/{document_id}/download", headers=other).status_code == 404
    assert list(upload_dir.glob("*.pdf")) and not list(upload_dir.parent.glob("*.pdf"))


def test_duplicate_upload_reuses_existing_version(app: TestClient, upload_dir: Path) -> None:
    headers = _auth(app, "cvupload-dedupe@example.com")
    pdf = (FIXTURES / "cv_sample.pdf").read_bytes()

    first = _upload(app, headers, "one.pdf", pdf, PDF_TYPE)
    second = _upload(app, headers, "two.pdf", pdf, PDF_TYPE)

    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert [item["version"] for item in app.get("/cv/documents", headers=headers).json()] == [1]
    assert len(list(upload_dir.iterdir())) == 1


def test_upload_validation_rejects_invalid_files(
    app: TestClient, upload_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = _auth(app, "cvupload-validation@example.com")
    pdf = (FIXTURES / "cv_sample.pdf").read_bytes()
    monkeypatch.setattr(get_settings(), "max_cv_upload_bytes", 1000)

    oversized = _upload(app, headers, "large.pdf", pdf + b"x" * 2000, PDF_TYPE)
    assert oversized.status_code == 413

    wrong_type = _upload(app, headers, "cv.txt", b"not a CV", "text/plain")
    assert wrong_type.status_code == 415

    wrong_magic = _upload(app, headers, "cv.docx", pdf, DOCX_TYPE)
    assert wrong_magic.status_code == 415

    monkeypatch.setattr(get_settings(), "max_cv_upload_bytes", 5_000_000)
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("word/document.xml", b"0" * (MAX_DOCX_UNCOMPRESSED_BYTES + 1))
    zip_bomb = _upload(app, headers, "bomb.docx", archive.getvalue(), DOCX_TYPE)
    assert zip_bomb.status_code == 422

    empty = _upload(app, headers, "empty.pdf", b"", PDF_TYPE)
    assert empty.status_code == 422

    monkeypatch.setattr(get_settings(), "max_cv_upload_bytes", 2000)
    assert _upload(app, headers, "small.pdf", pdf + b"x" * 2000, PDF_TYPE).status_code == 413
    assert list(upload_dir.iterdir()) == []


def test_uploaded_document_ids_are_user_scoped(app: TestClient, upload_dir: Path) -> None:
    owner = _auth(app, "cvupload-scope@example.com")
    other = _auth(app, "cvupload-scope-other@example.com")
    pdf = (FIXTURES / "cv_sample.pdf").read_bytes()
    document_id = uuid.UUID(_upload(app, owner, "cv.pdf", pdf, PDF_TYPE).json()["id"])

    assert app.get(f"/cv/documents/{document_id}", headers=other).status_code == 404
    assert app.get(f"/cv/documents/{document_id}/download", headers=other).status_code == 404
