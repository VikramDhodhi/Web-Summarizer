import argparse
import hmac
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any, Literal, TypedDict
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from google.auth.exceptions import GoogleAuthError
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from oauthlib.oauth2.rfc6749.errors import OAuth2Error
from pydantic import BaseModel, Field, field_validator
from requests.exceptions import RequestException

import json



updated_doc = None



GOOGLE_CLIENT_FILE = os.getenv("GOOGLE_DOCS_CLIENT_FILE", "credentials.json")

GOOGLE_SCOPES = ["https://www.googleapis.com/auth/documents"]
GOOGLE_REDIRECT_URI = os.getenv(
    "GOOGLE_REDIRECT_URI",
    "http://localhost:5173/api/google-docs/oauth/callback",
).strip()
GOOGLE_DOCS_FRONTEND_URL = os.getenv(
    "GOOGLE_DOCS_FRONTEND_URL",
    "http://localhost:5173",
).rstrip("/")
GOOGLE_DOCS_COOKIE_SAMESITE = os.getenv("GOOGLE_DOCS_COOKIE_SAMESITE", "lax").lower()
GOOGLE_DOCS_SESSION_COOKIE = "google_docs_session"
GOOGLE_DOCS_SESSION_TTL_SECONDS = 12 * 60 * 60
GOOGLE_OAUTH_STATE_TTL_SECONDS = 10 * 60
GOOGLE_DOCS_COOKIE_PATH = "/"
GOOGLE_DOCS_COOKIE_SECURE = GOOGLE_REDIRECT_URI.lower().startswith("https://")

router = APIRouter(prefix="/api/google-docs")
os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"


@dataclass
class PendingGoogleOAuth:
    session_id: str
    flow: Flow
    created_at: float


_oauth_lock = Lock()
_pending_google_oauth: dict[str, PendingGoogleOAuth] = {}
_google_credentials_by_session: dict[str, Any] = {}


class DocumentTextRun(TypedDict, total=False):
    text: str
    bold: bool
    italics: bool


class DocumentContentItem(TypedDict, total=False):
    type: Literal["paragraph", "heading", "bullet"]
    text: str
    level: int
    runs: list[DocumentTextRun]


class DocumentJSON(TypedDict):
    title: str
    content: list[DocumentContentItem]


def get_document(service: Any, document_id: str) -> dict[str, Any]:
    """Fetch one Google Doc using an already-authorized Docs API service."""
    return service.documents().get(documentId=document_id).execute()


def _plain_markdown_text(text: str, *, strip: bool = True) -> str:
    """Remove common inline Markdown formatting while preserving its text."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    text = re.sub(r"(?<!\w)([*_])([^*_]+)\1(?!\w)", r"\2", text)
    return text.strip() if strip else text


def _markdown_text_and_runs(
    markdown_text: str,
) -> tuple[str, list[DocumentTextRun]]:
    """Convert bold Markdown spans to plain text and styled text runs."""
    emphasis_pattern = re.compile(r"`([^`]+)`|(\*\*|__)(.+?)\2")
    runs: list[DocumentTextRun] = []
    position = 0

    def append_run(text: str, *, bold: bool = False) -> None:
        clean_text = _plain_markdown_text(text, strip=bold)
        if clean_text:
            run: DocumentTextRun = {"text": clean_text}
            if bold:
                run["bold"] = True
            runs.append(run)

    for match in emphasis_pattern.finditer(markdown_text):
        append_run(markdown_text[position:match.start()])
        if match.group(1) is not None:
            append_run(match.group(0))
        else:
            append_run(match.group(3), bold=True)
        position = match.end()

    append_run(markdown_text[position:])
    text = "".join(run.get("text", "") for run in runs).strip()
    return text, runs if any(run.get("bold") for run in runs) else []


def _google_docs_index_length(text: str) -> int:
    """Return a string's length in Google Docs UTF-16 index units."""
    return len(text.encode("utf-16-le")) // 2


def markdown_to_document(markdown_text: str) -> DocumentJSON:
    """Convert Markdown headings, paragraphs, and unordered lists to JSON data."""
    title = ""
    content: list[DocumentContentItem] = []
    paragraph_lines: list[str] = []

    def flush_paragraph() -> None:
        if not paragraph_lines:
            return

        text, runs = _markdown_text_and_runs(" ".join(paragraph_lines))
        if text:
            item: DocumentContentItem = {"type": "paragraph", "text": text}
            if runs:
                item["runs"] = runs
            content.append(item)
        paragraph_lines.clear()

    for raw_line in markdown_text.splitlines():
        line = raw_line.strip()
        if not line:
            flush_paragraph()
            continue

        heading_match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if heading_match:
            flush_paragraph()
            level = len(heading_match.group(1))
            heading_text, runs = _markdown_text_and_runs(heading_match.group(2))
            if level == 1 and not title:
                title = heading_text
            elif heading_text:
                item: DocumentContentItem = {
                    "type": "heading",
                    "level": level,
                    "text": heading_text,
                }
                if runs:
                    item["runs"] = runs
                content.append(item)
            continue

        bullet_match = re.match(r"^[-*+]\s+(.+)$", line)
        if bullet_match:
            flush_paragraph()
            bullet_text, runs = _markdown_text_and_runs(bullet_match.group(1))
            item: DocumentContentItem = {
                "type": "bullet",
                "text": bullet_text,
            }
            if runs:
                item["runs"] = runs
            content.append(item)
            continue

        paragraph_lines.append(line)

    flush_paragraph()
    return {"title": title, "content": content}


def google_doc_to_document(service: Any, document_id: str) -> DocumentJSON:
    """Convert text paragraphs in a Google Doc resource to the same JSON shape."""
    document = get_document(service, document_id)
    title = document.get("title")
    body = document.get("body")
    if not isinstance(title, str) or not isinstance(body, dict):
        raise ValueError("The Google Docs response is missing its title or body.")

    body_content = body.get("content")
    if not isinstance(body_content, list):
        raise ValueError("The Google Docs response has no readable body content.")

    content: list[DocumentContentItem] = []
    for element in body_content:
        if not isinstance(element, dict):
            raise ValueError("The Google Docs response contains an invalid body element.")
        if "sectionBreak" in element:
            continue

        paragraph = element.get("paragraph")
        if not isinstance(paragraph, dict):
            raise ValueError(
                "This converter supports text paragraphs only; tables and other "
                "Google Docs elements need a separate conversion rule."
            )

        paragraph_elements = paragraph.get("elements", [])
        if not isinstance(paragraph_elements, list):
            raise ValueError("A Google Docs paragraph contains invalid elements.")

        text_parts: list[str] = []
        text_runs: list[DocumentTextRun] = []
        for paragraph_element in paragraph_elements:
            if not isinstance(paragraph_element, dict):
                raise ValueError("A Google Docs paragraph contains an invalid text element.")
            text_run = paragraph_element.get("textRun")
            if not isinstance(text_run, dict) or not isinstance(text_run.get("content"), str):
                raise ValueError(
                    "This converter supports text runs only; inline objects need "
                    "a separate conversion rule."
                )
            run_text = text_run["content"]
            text_parts.append(run_text)
            run: DocumentTextRun = {"text": run_text}
            text_style = text_run.get("textStyle")
            if isinstance(text_style, dict) and text_style.get("bold") is True:
                run["bold"] = True
            text_runs.append(run)

        text = "".join(text_parts).rstrip("\n")
        if not text.strip():
            continue

        remaining_length = len(text)
        trimmed_runs: list[DocumentTextRun] = []
        for run in text_runs:
            run_text = run.get("text", "")[:remaining_length]
            remaining_length -= len(run_text)
            if run_text:
                trimmed_run: DocumentTextRun = {"text": run_text}
                if run.get("bold"):
                    trimmed_run["bold"] = True
                trimmed_runs.append(trimmed_run)

        item: DocumentContentItem
        if paragraph.get("bullet"):
            item = {"type": "bullet", "text": text}
        else:
            paragraph_style = paragraph.get("paragraphStyle", {})
            named_style = (
                paragraph_style.get("namedStyleType", "")
                if isinstance(paragraph_style, dict)
                else ""
            )
            heading_match = re.fullmatch(r"HEADING_([1-6])", named_style)
            if heading_match:
                item = {
                    "type": "heading",
                    "level": int(heading_match.group(1)),
                    "text": text,
                }
            else:
                item = {"type": "paragraph", "text": text}

        if any(run.get("bold") for run in trimmed_runs):
            item["runs"] = trimmed_runs
        content.append(item)

    return {"title": title, "content": content}


def write_document_json(
    document: DocumentJSON,
    output_path: str | Path,
) -> Path:
    """Write the converted document as UTF-8, human-readable JSON."""
    path = Path(output_path)
    path.write_text(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path


def markdown_file_to_json(
    input_path: str | Path,
    output_path: str | Path,
) -> Path:
    """Read a Markdown file, convert it, and write the resulting JSON file."""
    markdown_text = Path(input_path).read_text(encoding="utf-8")
    return write_document_json(markdown_to_document(markdown_text), output_path)


def google_doc_to_json_file(
    service: Any,
    document_id: str,
    output_path: str | Path,
) -> Path:
    """Fetch a Google Doc, convert its text, and write the resulting JSON file."""
    document = google_doc_to_document(service, document_id)
    return write_document_json(document, output_path)

def document_to_google_doc(
    service: Any,
    document_id: str,
    document_json: DocumentJSON,
) -> dict[str, Any]:
    """Overwrite a Google Doc's body content using a DocumentJSON structure."""
    # Fetch the current document to find the end index of its existing body.
    existing_doc = get_document(service, document_id)
    body_content = existing_doc.get("body", {}).get("content", [])
    end_index = body_content[-1].get("endIndex", 1) if body_content else 1

    requests: list[dict[str, Any]] = []

    # Google Docs requires keeping index 1 and the final newline.
    if end_index > 2:
        requests.append({
            "deleteContentRange": {
                "range": {
                    "startIndex": 1,
                    "endIndex": end_index - 1,
                }
            }
        })

    # Insert the entire body once, then style stable ranges in that inserted text.
    # This avoids index shifts caused by inserting individual lines at index 1.
    inserted_items: list[tuple[DocumentContentItem, int, int]] = []
    text_parts: list[str] = []
    current_index = 1
    for item in document_json.get("content", []):
        text = item.get("text", "").strip()
        if not text:
            continue

        item_runs = item.get("runs", [])
        if item_runs and "".join(run.get("text", "") for run in item_runs) != text:
            raise ValueError("Each content item's text must match the text in its runs.")

        line_text = f"{text}\n"
        line_end = current_index + _google_docs_index_length(line_text)
        text_parts.append(line_text)
        inserted_items.append((item, current_index, line_end))
        current_index = line_end

    if text_parts:
        requests.append({
            "insertText": {
                "location": {"index": 1},
                "text": "".join(text_parts),
            }
        })

    for item, start_index, end_index in inserted_items:
        item_type = item.get("type", "paragraph")
        line_range = {"startIndex": start_index, "endIndex": end_index - 1}
        run_offset = 0
        for run in item.get("runs", []):
            run_text = run.get("text", "")
            run_length = _google_docs_index_length(run_text)
            if run_text:
                requests.append({
                    "updateTextStyle": {
                        "range": {
                            "startIndex": start_index + run_offset,
                            "endIndex": start_index + run_offset + run_length,
                        },
                        "textStyle": {"bold": bool(run.get("bold", False))},
                        "fields": "bold",
                    }
                })
            run_offset += run_length

        if item_type == "heading":
            level = min(max(int(item.get("level", 1)), 1), 6)
            requests.append({
                "updateParagraphStyle": {
                    "range": line_range,
                    "paragraphStyle": {"namedStyleType": f"HEADING_{level}"},
                    "fields": "namedStyleType",
                }
            })
        elif item_type == "bullet":
            requests.append({
                "createParagraphBullets": {
                    "range": line_range,
                    "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE",
                }
            })
        else:
            requests.append({
                "updateParagraphStyle": {
                    "range": line_range,
                    "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                    "fields": "namedStyleType",
                }
            })

    if not requests:
        return {"status": "no_changes"}

    return (
        service.documents()
        .batchUpdate(documentId=document_id, body={"requests": requests})
        .execute()
    )


def _oauth_cookie_settings() -> dict[str, Any]:
    if GOOGLE_DOCS_COOKIE_SAMESITE not in {"lax", "strict", "none"}:
        raise HTTPException(
            status_code=500,
            detail="GOOGLE_DOCS_COOKIE_SAMESITE must be lax, strict, or none.",
        )
    if GOOGLE_DOCS_COOKIE_SAMESITE == "none" and not GOOGLE_DOCS_COOKIE_SECURE:
        raise HTTPException(
            status_code=500,
            detail="SameSite=None requires an HTTPS Google OAuth redirect URI.",
        )
    return {
        "httponly": True,
        "secure": GOOGLE_DOCS_COOKIE_SECURE,
        "samesite": GOOGLE_DOCS_COOKIE_SAMESITE,
        "path": GOOGLE_DOCS_COOKIE_PATH,
    }


def _remove_expired_oauth_states() -> None:
    cutoff = time.time() - GOOGLE_OAUTH_STATE_TTL_SECONDS
    with _oauth_lock:
        expired_states = [
            state
            for state, pending in _pending_google_oauth.items()
            if pending.created_at < cutoff
        ]
        for state in expired_states:
            del _pending_google_oauth[state]


def _frontend_redirect(result: str) -> RedirectResponse:
    query = urlencode({"google_docs": result})
    return RedirectResponse(
        url=f"{GOOGLE_DOCS_FRONTEND_URL}/?{query}",
        status_code=303,
    )


class GoogleDocumentConvertRequest(BaseModel):
    document_id: str = Field(min_length=1, max_length=256)

    @field_validator("document_id")
    @classmethod
    def validate_document_id(cls, value: str) -> str:
        value = value.strip()
        if not value or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
            raise ValueError("Enter a valid Google Docs document ID.")
        return value


@router.get("/oauth/start")
def start_google_docs_oauth() -> RedirectResponse:
    client_file = Path(GOOGLE_CLIENT_FILE)
    if not client_file.is_file():
        raise HTTPException(
            status_code=503,
            detail=(
                "Google Docs OAuth is not configured. Set GOOGLE_DOCS_CLIENT_FILE "
                "to your Google Web application client credentials JSON."
            ),
        )

    try:
        flow = Flow.from_client_secrets_file(
            str(client_file),
            scopes=GOOGLE_SCOPES,
            redirect_uri=GOOGLE_REDIRECT_URI,
        )
        authorization_url, state = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
        )
    except (OSError, ValueError) as error:
        raise HTTPException(
            status_code=503,
            detail="Google Docs OAuth client configuration could not be loaded.",
        ) from error

    session_id = secrets.token_urlsafe(32)
    _remove_expired_oauth_states()
    with _oauth_lock:
        _pending_google_oauth[state] = PendingGoogleOAuth(
            session_id=session_id,
            flow=flow,
            created_at=time.time(),
        )

    response = RedirectResponse(authorization_url, status_code=302)
    response.set_cookie(
        key=GOOGLE_DOCS_SESSION_COOKIE,
        value=session_id,
        max_age=GOOGLE_DOCS_SESSION_TTL_SECONDS,
        **_oauth_cookie_settings(),
    )
    return response


@router.get("/oauth/callback")
def complete_google_docs_oauth(
    request: Request,
    state: str | None = None,
    code: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    session_id = request.cookies.get(GOOGLE_DOCS_SESSION_COOKIE)
    if not state or not session_id:
        raise HTTPException(status_code=400, detail="Google OAuth state is missing.")

    with _oauth_lock:
        pending = _pending_google_oauth.pop(state, None)

    if (
        pending is None
        or pending.created_at < time.time() - GOOGLE_OAUTH_STATE_TTL_SECONDS
        or not hmac.compare_digest(session_id, pending.session_id)
    ):
        raise HTTPException(status_code=400, detail="Google OAuth state is invalid or expired.")

    if error:
        return _frontend_redirect("denied")
    if not code:
        raise HTTPException(status_code=400, detail="Google did not return an authorization code.")

    try:
        pending.flow.fetch_token(code=code)
    except (GoogleAuthError, OAuth2Error, RequestException, ValueError) as exception:
        raise HTTPException(
            status_code=502,
            detail="Google authorization could not be completed. Please try again.",
        ) from exception

    credentials = pending.flow.credentials
    if credentials is None or not credentials.token:
        raise HTTPException(
            status_code=502,
            detail="Google authorization did not return usable credentials.",
        )

    with _oauth_lock:
        _google_credentials_by_session[session_id] = credentials

    return _frontend_redirect("connected")


@router.get("/status")
def google_docs_connection_status(request: Request) -> dict[str, bool]:
    session_id = request.cookies.get(GOOGLE_DOCS_SESSION_COOKIE)
    with _oauth_lock:
        connected = session_id in _google_credentials_by_session if session_id else False
    return {"connected": connected}


@router.post("/disconnect")
def disconnect_google_docs(request: Request) -> Response:
    session_id = request.cookies.get(GOOGLE_DOCS_SESSION_COOKIE)
    if session_id:
        with _oauth_lock:
            _google_credentials_by_session.pop(session_id, None)

    response = Response(status_code=204)
    response.delete_cookie(
        key=GOOGLE_DOCS_SESSION_COOKIE,
        **_oauth_cookie_settings(),
    )
    return response


@router.post("/convert")
def convert_google_document(
    request: Request,
    document_request: GoogleDocumentConvertRequest,
) -> DocumentJSON:
    session_id = request.cookies.get(GOOGLE_DOCS_SESSION_COOKIE)
    with _oauth_lock:
        credentials = (
            _google_credentials_by_session.get(session_id)
            if session_id
            else None
        )
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Connect a Google account before converting a document.",
        )

    service = build("docs", "v1", credentials=credentials, cache_discovery=False)
    try:
        return google_doc_to_document(service, document_request.document_id)
    except HttpError as error:
        google_status = getattr(error.resp, "status", None)
        if google_status in {401, 403}:
            raise HTTPException(
                status_code=403,
                detail="Google cannot access this document. Check its sharing permissions.",
            ) from error
        if google_status == 404:
            raise HTTPException(
                status_code=404,
                detail="Google Docs could not find this document.",
            ) from error
        raise HTTPException(
            status_code=502,
            detail="The Google Docs API could not return this document.",
        ) from error
    except GoogleAuthError as error:
        raise HTTPException(
            status_code=401,
            detail="Google authorization expired. Reconnect your Google account.",
        ) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


class GoogleDocumentUpdateRequest(BaseModel):
    document_id: str = Field(min_length=1, max_length=256)
    document: DocumentJSON


def push_json_to_google_doc(
    session_id: str | None,
    document_id: str,
    document_json: DocumentJSON,
) -> dict[str, Any]:
    with _oauth_lock:
        credentials = (
            _google_credentials_by_session.get(session_id)
            if session_id
            else None
        )
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Connect a Google account before updating a document.",
        )

    service = build("docs", "v1", credentials=credentials, cache_discovery=False)
    try:
        document_to_google_doc(service, document_id, document_json)
        # Do not report a successful export until Google has returned the newly
        # written document. This makes a failed or stale write visible to the UI.
        return {
            "status": "updated",
            "document": google_doc_to_document(service, document_id),
        }
    except HttpError as error:
        google_status = getattr(error.resp, "status", None)
        if google_status == 401:
            raise HTTPException(
                status_code=401,
                detail="Google authorization expired. Reconnect your Google account.",
            ) from error
        if google_status == 403:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Google cannot edit this document. Make sure this account has "
                    "Editor access and is an approved Google OAuth test user."
                ),
            ) from error
        if google_status == 404:
            raise HTTPException(
                status_code=404,
                detail="Google Docs could not find this document.",
            ) from error
        raise HTTPException(
            status_code=502,
            detail="Could not write updates to the Google Doc.",
        ) from error


@router.post("/update")
def update_google_document(
    request: Request,
    update_request: GoogleDocumentUpdateRequest,
) -> dict[str, Any]:
    session_id = request.cookies.get(GOOGLE_DOCS_SESSION_COOKIE)
    return push_json_to_google_doc(
        session_id,
        update_request.document_id,
        update_request.document,
    )



def main() -> None:
    parser = argparse.ArgumentParser(
        description="Convert Markdown headings, paragraphs, and bullets to JSON."
    )
    parser.add_argument("input_markdown", type=Path, help="Path to a .md file")
    parser.add_argument("output_json", type=Path, help="Path for the output .json file")
    arguments = parser.parse_args()

    output_path = markdown_file_to_json(arguments.input_markdown, arguments.output_json)
    print(f"Wrote {output_path}")


if __name__ == "__main__":
    main()
