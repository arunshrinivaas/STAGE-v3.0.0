"""Centralized attachment validation service for Gmail MIME dispatch (Task 26.3).

Enforces configurable per-file and aggregate size limits, filename sanitization,
header-injection prevention, dangerous-file rejection, and magic-byte MIME
detection without trusting client-supplied MIME types.
"""
from __future__ import annotations

import base64
import hashlib
import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from fastapi import HTTPException

from app.config import settings

MAX_ATTACHMENTS_PER_MESSAGE = 10

DANGEROUS_EXTENSIONS = frozenset(
    {
        ".exe",
        ".bat",
        ".cmd",
        ".com",
        ".msi",
        ".scr",
        ".pif",
        ".vbs",
        ".vbe",
        ".js",
        ".jse",
        ".wsf",
        ".wsh",
        ".ps1",
        ".psm1",
        ".sh",
        ".bash",
        ".zsh",
        ".csh",
        ".ksh",
        ".dll",
        ".so",
        ".dylib",
        ".sys",
        ".drv",
        ".app",
        ".dmg",
        ".pkg",
        ".deb",
        ".rpm",
        ".jar",
        ".war",
        ".ear",
        ".apk",
        ".hta",
        ".cpl",
        ".reg",
        ".lnk",
        ".iso",
        ".img",
        ".html",
        ".htm",
        ".xhtml",
        ".svg",
        ".swf",
    }
)

ALLOWED_EXTENSION_TO_MIME: Dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}

ALLOWED_MIME_TYPES = frozenset(ALLOWED_EXTENSION_TO_MIME.values())

_CONTROL_OR_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f<>:\"|?*]")


@dataclass(frozen=True)
class ValidatedAttachment:
    filename: str
    mime_type: str
    size_bytes: int
    sha256_digest: str
    content_bytes: bytes

    def to_metadata(self, attachment_id: str) -> Dict[str, Any]:
        return {
            "attachment_id": attachment_id,
            "filename": self.filename,
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
            "sha256_digest": self.sha256_digest,
        }


def sanitize_attachment_filename(raw_name: str) -> str:
    """Validate and normalize an attachment filename; reject traversal/injection."""
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise HTTPException(status_code=400, detail="Attachment filename is required.")
    if "\x00" in raw_name or "\r" in raw_name or "\n" in raw_name:
        raise HTTPException(status_code=400, detail="Invalid characters in attachment filename.")
    if ".." in raw_name or "/" in raw_name or "\\" in raw_name:
        raise HTTPException(status_code=400, detail="Unsafe path characters in attachment filename.")
    cleaned = raw_name.strip()
    if _CONTROL_OR_UNSAFE_RE.search(cleaned):
        raise HTTPException(status_code=400, detail="Attachment filename contains disallowed characters.")
    if cleaned.startswith(".") or len(cleaned) > 255:
        raise HTTPException(status_code=400, detail="Invalid attachment filename length or format.")
    return cleaned


def _has_dangerous_executable_magic(data: bytes) -> bool:
    if data.startswith(b"MZ"):  # PE/DOS executable/DLL
        return True
    if data.startswith(b"\x7fELF"):  # ELF binary
        return True
    if data[:4] in (b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
        return True  # Mach-O / Java class
    if data.lstrip().startswith(b"#!"):  # Shell / script shebang
        return True
    return False


def _safe_parse_ooxml_xml(raw_xml: bytes) -> ET.Element:
    if len(raw_xml) > 512 * 1024:
        raise HTTPException(status_code=400, detail="OOXML metadata XML exceeds safe size limit.")
    upper = raw_xml[:2048].upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise HTTPException(status_code=400, detail="Unsafe XML entity declaration in OOXML package.")
    try:
        return ET.fromstring(raw_xml)
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail="Malformed XML in OOXML package.") from exc


def _detect_ooxml_mime(data: bytes) -> str:
    """Safely inspect OOXML ZIP package in memory without extracting to disk."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Malformed Office document package.") from exc

    with zf:
        infos = zf.infolist()
        if not infos or len(infos) > 2000:
            raise HTTPException(status_code=400, detail="Invalid or oversized Office document entry count.")

        total_uncompressed = 0
        names: set[str] = set()
        for info in infos:
            total_uncompressed += max(0, info.file_size)
            if total_uncompressed > 50 * 1024 * 1024:
                raise HTTPException(status_code=400, detail="Office document uncompressed size exceeds safe limit.")
            member = info.filename
            if ".." in member or member.startswith("/") or "\\" in member or "\x00" in member:
                raise HTTPException(status_code=400, detail="Unsafe member path inside Office document.")
            lower_m = member.lower()
            if lower_m.endswith("vbaproject.bin") or any(lower_m.endswith(bad) for bad in DANGEROUS_EXTENSIONS):
                raise HTTPException(status_code=400, detail="Macro-enabled or executable content is not permitted in Office documents.")
            names.add(member)

        if "[Content_Types].xml" not in names or "_rels/.rels" not in names:
            raise HTTPException(status_code=400, detail="Archive is not a valid OOXML Office document.")

        ct_root = _safe_parse_ooxml_xml(zf.read("[Content_Types].xml"))
        rels_root = _safe_parse_ooxml_xml(zf.read("_rels/.rels"))

        ct_text = ET.tostring(ct_root, encoding="unicode").lower()
        targets: set[str] = set()
        for rel in rels_root:
            rel_type = (rel.attrib.get("Type") or "").lower()
            target = (rel.attrib.get("Target") or "").lstrip("/")
            if "officedocument" in rel_type and target:
                targets.add(target)

        has_word = "word/document.xml" in names
        has_excel = "xl/workbook.xml" in names
        has_ppt = "ppt/presentation.xml" in names

        if has_word and not has_excel and not has_ppt:
            if "word/document.xml" not in targets or "wordprocessingml" not in ct_text:
                raise HTTPException(status_code=400, detail="Invalid DOCX package relationships or content types.")
            return ALLOWED_EXTENSION_TO_MIME[".docx"]
        if has_excel and not has_word and not has_ppt:
            if "xl/workbook.xml" not in targets or "spreadsheetml" not in ct_text:
                raise HTTPException(status_code=400, detail="Invalid XLSX package relationships or content types.")
            return ALLOWED_EXTENSION_TO_MIME[".xlsx"]
        if has_ppt and not has_word and not has_excel:
            if "ppt/presentation.xml" not in targets or "presentationml" not in ct_text:
                raise HTTPException(status_code=400, detail="Invalid PPTX package relationships or content types.")
            return ALLOWED_EXTENSION_TO_MIME[".pptx"]

        raise HTTPException(status_code=400, detail="Package does not match a supported OOXML document type.")


def detect_mime_from_content(data: bytes, filename: str) -> str:
    """Detect MIME type strictly from file bytes and verify against extension allowlist."""
    if not data:
        raise HTTPException(status_code=400, detail="Attachment content cannot be empty.")

    _, ext = os.path.splitext(filename.lower())
    if ext in DANGEROUS_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Attachment file type '{ext}' is not permitted.")
    if ext not in ALLOWED_EXTENSION_TO_MIME:
        raise HTTPException(status_code=400, detail=f"Unsupported attachment file extension '{ext or '(none)'}'.")

    if _has_dangerous_executable_magic(data):
        raise HTTPException(status_code=400, detail="Executable or script content is not permitted in attachments.")

    detected: Optional[str] = None
    if data.startswith(b"%PDF-"):
        detected = "application/pdf"
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        detected = "image/png"
    elif data.startswith(b"\xff\xd8\xff"):
        detected = "image/jpeg"
    elif data.startswith((b"GIF87a", b"GIF89a")):
        detected = "image/gif"
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        detected = "image/webp"
    elif data.startswith(b"PK\x03\x04"):
        if ext in (".docx", ".xlsx", ".pptx"):
            detected = _detect_ooxml_mime(data)
        else:
            raise HTTPException(status_code=400, detail="Archive attachments are not permitted.")
    elif ext in (".txt", ".csv"):
        if b"\x00" in data:
            raise HTTPException(status_code=400, detail="Binary null bytes are not permitted in text attachments.")
        try:
            decoded = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=400, detail="Text attachment must be valid UTF-8.") from exc
        lowered = decoded.lower()
        if "<script" in lowered or "<html" in lowered:
            raise HTTPException(status_code=400, detail="Active HTML/script content is not permitted.")
        detected = ALLOWED_EXTENSION_TO_MIME[ext]

    if detected is None or detected not in ALLOWED_MIME_TYPES:
        raise HTTPException(status_code=400, detail="Attachment content does not match a permitted file format.")

    expected_for_ext = ALLOWED_EXTENSION_TO_MIME[ext]
    if detected != expected_for_ext:
        raise HTTPException(
            status_code=400,
            detail="Attachment content does not match its file extension.",
        )
    return detected


def validate_header_value(value: str, *, field_name: str) -> str:
    """Reject CR/LF/NUL header injection in email header fields."""
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail=f"Invalid {field_name}.")
    if "\r" in value or "\n" in value or "\x00" in value:
        raise HTTPException(status_code=400, detail=f"Header injection detected in {field_name}.")
    return value


def decode_attachment_bytes(raw: Dict[str, Any]) -> bytes:
    """Extract attachment bytes from `content_bytes` or `content_base64`."""
    if isinstance(raw.get("content_bytes"), (bytes, bytearray)):
        return bytes(raw["content_bytes"])
    b64 = raw.get("content_base64")
    if isinstance(b64, str) and b64.strip():
        try:
            return base64.b64decode(b64.strip(), validate=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid base64 encoding in attachment.") from exc
    raise HTTPException(status_code=400, detail="Attachment binary content is required.")


def validate_attachments(
    attachments: Optional[Sequence[Dict[str, Any]]],
    *,
    max_file_bytes: Optional[int] = None,
    max_aggregate_bytes: Optional[int] = None,
) -> List[ValidatedAttachment]:
    """Validate a batch of attachments against size, filename, MIME, and safety rules."""
    if not attachments:
        return []
    if len(attachments) > MAX_ATTACHMENTS_PER_MESSAGE:
        raise HTTPException(
            status_code=400,
            detail=f"At most {MAX_ATTACHMENTS_PER_MESSAGE} attachments are allowed per message.",
        )

    per_file_limit = max_file_bytes if max_file_bytes is not None else settings.gmail_max_attachment_bytes
    aggregate_limit = (
        max_aggregate_bytes
        if max_aggregate_bytes is not None
        else settings.gmail_max_aggregate_attachment_bytes
    )

    validated: List[ValidatedAttachment] = []
    total_bytes = 0
    for att in attachments:
        ref = str(att.get("source_ref") or "").strip()
        if ref and (".." in ref or ref.startswith("/etc") or ref.startswith("/System")):
            raise HTTPException(status_code=403, detail="Unsafe attachment path blocked.")
        raw_name = att.get("filename") or att.get("name") or ""
        filename = sanitize_attachment_filename(str(raw_name))
        data = decode_attachment_bytes(att)
        size_b = len(data)
        if size_b > per_file_limit:
            raise HTTPException(
                status_code=400,
                detail=f"Attachment '{filename}' exceeds the maximum allowed size ({per_file_limit} bytes).",
            )
        total_bytes += size_b
        if total_bytes > aggregate_limit:
            raise HTTPException(
                status_code=400,
                detail=f"Total attachment size exceeds the aggregate limit ({aggregate_limit} bytes).",
            )

        detected_mime = detect_mime_from_content(data, filename)
        claimed_mime = str(att.get("mime_type") or "").strip().lower()
        if claimed_mime:
            validate_header_value(claimed_mime, field_name="attachment mime_type")
            if claimed_mime != detected_mime:
                raise HTTPException(
                    status_code=400,
                    detail=f"Claimed MIME type for '{filename}' does not match detected content type.",
                )

        digest = hashlib.sha256(data).hexdigest()
        validated.append(
            ValidatedAttachment(
                filename=filename,
                mime_type=detected_mime,
                size_bytes=size_b,
                sha256_digest=digest,
                content_bytes=data,
            )
        )
    return validated
