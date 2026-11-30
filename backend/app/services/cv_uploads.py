"""Safe storage, validation and text extraction for uploaded CV files."""

import hashlib
import uuid
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Final

from docx import Document
from fastapi import UploadFile
from pypdf import PdfReader
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.cv_upload import UploadedCvDocument

ALLOWED_TYPES: Final[dict[str, tuple[str, bytes]]] = {
    "application/pdf": (".pdf", b"%PDF-"),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (
        ".docx",
        b"PK\x03\x04",
    ),
}
MAX_EXTRACTED_CHARS: Final = 50_000
MAX_DOCX_ENTRIES: Final = 1000
MAX_DOCX_UNCOMPRESSED_BYTES: Final = 20_000_000


class CvUploadError(Exception):
    status_code: int = 400


class CvUploadTooLarge(CvUploadError):
    status_code = 413


class CvUploadUnsupportedType(CvUploadError):
    status_code = 415


class CvUploadInvalid(CvUploadError):
    status_code = 422


def _safe_filename(filename: str, extension: str) -> str:
    name = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or name in {".", ".."}:
        name = f"cv{extension}"
    return name[:255]


def _validate(data: bytes, upload: UploadFile) -> tuple[str, str, str]:
    if not data:
        raise CvUploadInvalid("CV file is empty")
    content_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
    allowed = ALLOWED_TYPES.get(content_type)
    if allowed is None:
        raise CvUploadUnsupportedType("Only PDF and DOCX CV files are supported")
    extension = Path(_safe_filename(upload.filename or "", allowed[0])).suffix.lower()
    if extension != allowed[0] or not data.startswith(allowed[1]):
        raise CvUploadUnsupportedType("CV file contents do not match its declared type")
    return _safe_filename(upload.filename or "", allowed[0]), content_type, allowed[0]


def _check_docx_archive(data: bytes) -> None:
    with zipfile.ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_DOCX_ENTRIES:
            raise CvUploadInvalid("CV archive contains too many entries")
        if sum(entry.file_size for entry in entries) > MAX_DOCX_UNCOMPRESSED_BYTES:
            raise CvUploadInvalid("CV archive expands beyond the allowed size")


def extract_text(data: bytes, content_type: str) -> str:
    try:
        if content_type == "application/pdf":
            reader = PdfReader(BytesIO(data))
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        elif content_type in ALLOWED_TYPES:
            _check_docx_archive(data)
            document = Document(BytesIO(data))
            text = "\n".join(paragraph.text for paragraph in document.paragraphs)
        else:
            raise CvUploadUnsupportedType("Only PDF and DOCX CV files are supported")
    except (CvUploadUnsupportedType, CvUploadInvalid):
        raise
    except Exception as exc:
        raise CvUploadInvalid("CV file could not be read") from exc
    return text.strip()[:MAX_EXTRACTED_CHARS]


def storage_directory(settings: Settings) -> Path:
    return Path(settings.cv_upload_dir).resolve()


def document_path(document: UploadedCvDocument, settings: Settings) -> Path:
    directory = storage_directory(settings)
    path = (directory / document.storage_key).resolve()
    if path.parent != directory:
        raise CvUploadInvalid("Invalid CV storage key")
    return path


async def store_upload(
    session: Session, user_id: uuid.UUID, upload: UploadFile, settings: Settings
) -> UploadedCvDocument:
    data = await upload.read(settings.max_cv_upload_bytes + 1)
    if len(data) > settings.max_cv_upload_bytes:
        raise CvUploadTooLarge("CV file exceeds the upload limit")
    filename, content_type, extension = _validate(data, upload)
    extracted_text = extract_text(data, content_type)
    digest = hashlib.sha256(data).hexdigest()

    existing = session.scalar(
        select(UploadedCvDocument).where(
            UploadedCvDocument.user_id == user_id, UploadedCvDocument.sha256 == digest
        )
    )
    if existing is not None:
        return existing

    next_version = session.scalar(
        select(func.coalesce(func.max(UploadedCvDocument.version), 0) + 1).where(
            UploadedCvDocument.user_id == user_id
        )
    )
    directory = storage_directory(settings)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    storage_key = f"{uuid.uuid4()}{extension}"
    path = directory / storage_key
    path.write_bytes(data)
    path.chmod(0o600)

    document = UploadedCvDocument(
        user_id=user_id,
        version=next_version or 1,
        original_filename=filename,
        content_type=content_type,
        size_bytes=len(data),
        sha256=digest,
        storage_key=storage_key,
        extracted_text=extracted_text,
    )
    session.add(document)
    try:
        session.flush()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return document
