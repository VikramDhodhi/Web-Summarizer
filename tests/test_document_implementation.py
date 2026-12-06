import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Deliverables.Documents import Document_Implementation as document_implementation
from Deliverables.Documents.Document_Implementation import (
    document_to_google_doc,
    google_doc_to_document,
    markdown_to_document,
    markdown_file_to_json,
)


MARKDOWN_SAMPLE = """# **Introduction to Aerodromes**

An aerodrome is an area of land or water used for aircraft arrivals, departures and surface movement.

## **Main Components**

Aerodromes contain several important components:

- Runways
- Taxiways
- Aprons
"""


class FakeRequest:
    def __init__(self, response: dict[str, object]) -> None:
        self.response = response

    def execute(self) -> dict[str, object]:
        return self.response


class FakeDocuments:
    def __init__(self, response: dict[str, object]) -> None:
        self.response = response
        self.requested_document_id = ""
        self.update_document_id = ""
        self.update_body: dict[str, Any] | None = None

    def get(self, *, documentId: str) -> FakeRequest:
        self.requested_document_id = documentId
        return FakeRequest(self.response)

    def batchUpdate(self, *, documentId: str, body: dict[str, object]) -> FakeRequest:
        self.update_document_id = documentId
        self.update_body = body
        return FakeRequest({"replies": []})


class FakeGoogleDocsService:
    def __init__(self, response: dict[str, object]) -> None:
        self.documents_resource = FakeDocuments(response)

    def documents(self) -> FakeDocuments:
        return self.documents_resource


class DocumentImplementationTests(unittest.TestCase):
    def test_markdown_example_converts_to_the_requested_json_shape(self) -> None:
        self.assertEqual(
            markdown_to_document(MARKDOWN_SAMPLE),
            {
                "title": "Introduction to Aerodromes",
                "content": [
                    {
                        "type": "paragraph",
                        "text": (
                            "An aerodrome is an area of land or water used for aircraft "
                            "arrivals, departures and surface movement."
                        ),
                    },
                    {
                        "type": "heading",
                        "level": 2,
                        "text": "Main Components",
                        "runs": [{"text": "Main Components", "bold": True}],
                    },
                    {
                        "type": "paragraph",
                        "text": "Aerodromes contain several important components:",
                    },
                    {"type": "bullet", "text": "Runways"},
                    {"type": "bullet", "text": "Taxiways"},
                    {"type": "bullet", "text": "Aprons"},
                ],
            },
        )

    def test_markdown_bold_is_preserved_in_text_runs(self) -> None:
        self.assertEqual(
            markdown_to_document("Before **bold** and __also bold__."),
            {
                "title": "",
                "content": [
                    {
                        "type": "paragraph",
                        "text": "Before bold and also bold.",
                        "runs": [
                            {"text": "Before "},
                            {"text": "bold", "bold": True},
                            {"text": " and "},
                            {"text": "also bold", "bold": True},
                            {"text": "."},
                        ],
                    }
                ],
            },
        )

    def test_markdown_file_is_written_as_readable_utf8_json(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "document.md"
            output_path = Path(temporary_directory) / "document.json"
            input_path.write_text(MARKDOWN_SAMPLE, encoding="utf-8")

            written_path = markdown_file_to_json(input_path, output_path)

            self.assertEqual(written_path, output_path)
            self.assertEqual(
                json.loads(output_path.read_text(encoding="utf-8")),
                markdown_to_document(MARKDOWN_SAMPLE),
            )

    def test_google_doc_text_styles_map_to_the_same_content_types(self) -> None:
        response: dict[str, object] = {
            "title": "Aerodrome Guide",
            "body": {
                "content": [
                    {
                        "paragraph": {
                            "elements": [
                                {"textRun": {"content": "An aerodrome is an area.\n"}}
                            ]
                        }
                    },
                    {
                        "paragraph": {
                            "paragraphStyle": {"namedStyleType": "HEADING_2"},
                            "elements": [{"textRun": {"content": "Main Components\n"}}],
                        }
                    },
                    {
                        "paragraph": {
                            "bullet": {"listId": "list-1", "nestingLevel": 0},
                            "elements": [{"textRun": {"content": "Runways\n"}}],
                        }
                    },
                    {
                        "paragraph": {
                            "elements": [
                                {"textRun": {"content": "This is "}},
                                {
                                    "textRun": {
                                        "content": "bold",
                                        "textStyle": {"bold": True},
                                    }
                                },
                                {"textRun": {"content": " text.\n"}},
                            ]
                        }
                    },
                    {"sectionBreak": {}},
                ]
            },
        }
        service = FakeGoogleDocsService(response)

        document = google_doc_to_document(service, "doc-id")

        self.assertEqual(service.documents_resource.requested_document_id, "doc-id")
        self.assertEqual(
            document,
            {
                "title": "Aerodrome Guide",
                "content": [
                    {"type": "paragraph", "text": "An aerodrome is an area."},
                    {"type": "heading", "level": 2, "text": "Main Components"},
                    {"type": "bullet", "text": "Runways"},
                    {
                        "type": "paragraph",
                        "text": "This is bold text.",
                        "runs": [
                            {"text": "This is "},
                            {"text": "bold", "bold": True},
                            {"text": " text."},
                        ],
                    },
                ],
            },
        )

    def test_google_doc_tables_fail_explicitly_instead_of_being_dropped(self) -> None:
        service = FakeGoogleDocsService({
            "title": "Table document",
            "body": {"content": [{"table": {}}]},
        })

        with self.assertRaisesRegex(ValueError, "text paragraphs only"):
            google_doc_to_document(service, "doc-id")

    def test_google_doc_export_replaces_content_with_one_insert_and_styles(self) -> None:
        service = FakeGoogleDocsService({
            "body": {"content": [{"endIndex": 18}]},
        })

        document_to_google_doc(
            service,
            "doc-id",
            {
                "title": "Ignored by Docs API",
                "content": [
                    {"type": "heading", "level": 2, "text": "Overview"},
                    {"type": "paragraph", "text": "A short introduction."},
                    {"type": "bullet", "text": "First item"},
                ],
            },
        )

        self.assertEqual(service.documents_resource.update_document_id, "doc-id")
        self.assertEqual(
            service.documents_resource.update_body,
            {
                "requests": [
                    {"deleteContentRange": {"range": {"startIndex": 1, "endIndex": 17}}},
                    {"insertText": {"location": {"index": 1}, "text": "Overview\nA short introduction.\nFirst item\n"}},
                    {"updateParagraphStyle": {"range": {"startIndex": 1, "endIndex": 9}, "paragraphStyle": {"namedStyleType": "HEADING_2"}, "fields": "namedStyleType"}},
                    {"updateParagraphStyle": {"range": {"startIndex": 10, "endIndex": 31}, "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"}, "fields": "namedStyleType"}},
                    {"createParagraphBullets": {"range": {"startIndex": 32, "endIndex": 42}, "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE"}},
                ]
            },
        )

    def test_google_doc_export_applies_bold_to_the_marked_run(self) -> None:
        service = FakeGoogleDocsService({
            "body": {"content": [{"endIndex": 2}]},
        })

        document_to_google_doc(
            service,
            "doc-id",
            {
                "title": "",
                "content": [
                    {
                        "type": "paragraph",
                        "text": "Go 😀 bold",
                        "runs": [
                            {"text": "Go 😀 "},
                            {"text": "bold", "bold": True},
                        ],
                    }
                ],
            },
        )

        update_body = service.documents_resource.update_body
        assert update_body is not None
        requests = update_body["requests"]
        bold_requests = [
            request["updateTextStyle"]
            for request in requests
            if "updateTextStyle" in request
            and request["updateTextStyle"]["textStyle"]["bold"]
        ]
        self.assertEqual(
            bold_requests,
            [
                {
                    "range": {"startIndex": 7, "endIndex": 11},
                    "textStyle": {"bold": True},
                    "fields": "bold",
                }
            ],
        )

    def test_google_docs_conversion_endpoint_requires_connection(self) -> None:
        app = FastAPI()
        app.include_router(document_implementation.router)

        with patch.dict(document_implementation._google_credentials_by_session, {}, clear=True):
            with TestClient(app) as client:
                response = client.post(
                    "/api/google-docs/convert",
                    json={"document_id": "doc-id"},
                )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json()["detail"],
            "Connect a Google account before converting a document.",
        )

    def test_google_docs_conversion_endpoint_returns_converted_document(self) -> None:
        app = FastAPI()
        app.include_router(document_implementation.router)
        service = FakeGoogleDocsService({
            "title": "Aerodrome Guide",
            "body": {
                "content": [
                    {
                        "paragraph": {
                            "elements": [
                                {"textRun": {"content": "An aerodrome is an area.\n"}}
                            ]
                        }
                    }
                ]
            },
        })

        with patch.dict(
            document_implementation._google_credentials_by_session,
            {"test-session": object()},
            clear=True,
        ):
            with patch.object(document_implementation, "build", return_value=service):
                with TestClient(app) as client:
                    client.cookies.set(
                        document_implementation.GOOGLE_DOCS_SESSION_COOKIE,
                        "test-session",
                    )
                    response = client.post(
                        "/api/google-docs/convert",
                        json={"document_id": "doc-id"},
                    )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "title": "Aerodrome Guide",
                "content": [
                    {"type": "paragraph", "text": "An aerodrome is an area."}
                ],
            },
        )


if __name__ == "__main__":
    unittest.main()
