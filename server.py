import csv
import json
import os
import sys
from _thread import LockType
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Iterable, cast
from uuid import UUID
from dotenv import load_dotenv
import uuid
import re
import groq
import ollama
from openai import OpenAI
from groq.types.chat import ChatCompletionMessageParam

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from google.auth import exceptions as google_auth_exceptions
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from pydantic import BaseModel, Field, field_validator


from DataBase.create_db import (
    get_user_conversation,
    get_user_conversation_token_usage,
    get_user_conversations,
    get_user_profile,
    initialize_database,
    delete_user_conversation,
    save_conversation_message,
    save_user_conversation,
    save_user_conversation_summary,
    save_user_profile,
)

initialize_database()

load_dotenv(Path(__file__).resolve().with_name(".env"), override=True)
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
from Deliverables.Documents.Document_Implementation import (
    DocumentJSON,
    router as google_docs_router,
    GOOGLE_DOCS_SESSION_COOKIE,
)

MODEL = "openai/gpt-oss-120b"
client = groq.Client()

def count_tokens(text: str) -> int:
    return len(text) // 4  # Rough estimate: 1 token ≈ 4 characters


SUMMARY_TOKEN_THRESHOLD = 4000
SAVE_CSV = True
CSV_FILE = Path(__file__).resolve().parent / "token_usage.csv"
summaryCount = 0

Instructions = """Answer concisely by default, unless the user requests a different level of detail, avoiding repetition. Follow the user's requested detail level. Prioritize facts over assumptions. For recommended changes or new values, append `PROPOSALS: item;value, item;value` (no commas inside items or values). Include important AI-generated content under `GENAI:`. Omit either section if unnecessary. Never mention these labels elsewhere."""

DocumentInstructions = """You are in Document Mode. Always assume the user wants to edit the document. When the user asks to create or edit a document, explain your changes briefly in plain text, then append the COMPLETE rewritten JSON document at the very end under `DOC_JSON:` as valid single-line JSON matching this exact schema: {"title": "Document Title", "content": [{"type": "paragraph" | "heading" | "bullet", "text": "...", "level": 1}]}. Include "level" (1-6) only when "type" is "heading". Always output the entire updated JSON object under `DOC_JSON:`, never partial diffs. Omit `DOC_JSON:` if you are only asking a clarifying question."""

SummaryInstructions = """Max 220 words. Output only key: value pairs for facts and assumptions explicitly stated by the user. Do NOT list unmentioned unknowns. Never repeat a key. Preserve exact numbers, units, and corrections. Label fact, assumption, ai generated and unknowns. Preserve key personal anecdotes, specific examples, and user-provided draft text in as few concise sentences as possible so context is never lost."""


def safe_int(value: int | None) -> int:
    return value if value is not None else 0
    
class ChatRequest(BaseModel):
    message: str
    user_id: int
    session_id: UUID | None = None
    mode: str='chat'
    document_id: str | None = None
    document_json: DocumentJSON | None = None


class UserRegistration(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254)

    @field_validator("name", "email")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank.")
        return value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Enter a valid email address.")
        return value


class GoogleLoginRequest(BaseModel):
    credential: str = Field(min_length=1)


@dataclass
class ConversationState:
    track: list[dict[str, str]] = field(default_factory=list)
    summary: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    lock: LockType = field(default_factory=Lock, repr=False)
    summarized_index: int = 0
    summary_count: int = 0
    newtoken: int = 0
    proposals: dict[str, str] = field(default_factory=dict)
    genAI: list[str] = field(default_factory=list)

app = FastAPI()
app.state.conversations = {}
app.state.conversations_lock = Lock()
app.include_router(google_docs_router)



def restart_server():
    os.execv(sys.executable, [sys.executable, *sys.argv])

def clean_whitespace(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()

@app.get("/test")
def test_route():
    return {"message": "This is the correct server"}


@app.post("/api/restart")
def restart_server_route(background_tasks: BackgroundTasks):
    background_tasks.add_task(restart_server)
    return {"message": "Restarting server"}


# FIX CORS: This allows your TypeScript frontend to talk to this Python server!
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://vercel.app",
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5500",
    ],
    allow_origin_regex=r"https://web-summarizer-.*\.vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.post("/api/chat")
def get_chat_response(request: ChatRequest, raw_request: Request):
    conversation_id = str(request.session_id or uuid.uuid4())
    conversation_name = clean_whitespace(request.message)
    if len(conversation_name) > 35:
        conversation_name = conversation_name[:35].rstrip() + "…"
    if not conversation_name:
        conversation_name = "New conversation"
    if not save_user_conversation(request.user_id, conversation_id, conversation_name):
        raise HTTPException(status_code=404, detail="User not found")
    with app.state.conversations_lock:
        state = app.state.conversations.get(conversation_id)
        if state is None:
            stored_conversation = get_user_conversation(
                request.user_id,
                conversation_id,
            )
            if stored_conversation is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            stored_messages = stored_conversation[1]
            summarized_message_count = stored_conversation[3]
            if not 0 <= summarized_message_count <= len(stored_messages):
                raise HTTPException(
                    status_code=500,
                    detail="Stored conversation summary is inconsistent with its messages.",
                )
            stored_usage = get_user_conversation_token_usage(
                request.user_id,
                conversation_id,
            )
            state = ConversationState(
                track=stored_messages,
                summary=stored_conversation[2],
                input_tokens=stored_usage["session_input_tokens"],
                output_tokens=stored_usage["session_output_tokens"],
                summarized_index=summarized_message_count,
                newtoken=sum(
                    count_tokens(message["content"])
                    for message in stored_messages[summarized_message_count:]
                ),
            )
            app.state.conversations[conversation_id] = state
    with state.lock:
        save_conversation_message(
            request.user_id,
            conversation_id,
            "user",
            request.message,
        )
        google_docs_session_id = raw_request.cookies.get(GOOGLE_DOCS_SESSION_COOKIE)
        response: dict[str, object] = respond_to_chat(
            request.message,
            conversation_id,
            state,
            request.user_id,
            request.mode,
            google_docs_session_id=google_docs_session_id,
            document_id=request.document_id,
            document_json=request.document_json,
        )
        reply = response.get("reply")
        if isinstance(reply, str):
            response_usage = response.get("usage")
            token_counts = {}
            if isinstance(response_usage, dict):
                token_counts = {
                    key: value
                    for key in ("input_tokens", "output_tokens", "total_tokens")
                    if isinstance((value := response_usage.get(key)), int)
                }
            save_conversation_message(
                request.user_id,
                conversation_id,
                "assistant",
                reply,
                input_tokens=token_counts.get("input_tokens"),
                output_tokens=token_counts.get("output_tokens"),
                total_tokens=token_counts.get("total_tokens"),
            )
    response["conversations"] = get_user_conversations(request.user_id)
    return response


@app.post("/api/users", status_code=201)
def register_user(request: UserRegistration):
    try:
        user_id = save_user_profile(request.name, request.email)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    profile = get_user_profile(user_id)
    if profile is None:
        raise HTTPException(status_code=500, detail="The user profile could not be loaded.")
    return {
        "message": "User registered",
        "user_id": user_id,
        "name": profile[0],
        "email": profile[1],
        "conversations": get_user_conversations(user_id),
    }


@app.post("/api/auth/google")
def login_with_google(request: GoogleLoginRequest):
    if not GOOGLE_CLIENT_ID:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured.")
    try:
        claims = id_token.verify_oauth2_token(
            request.credential,
            google_requests.Request(),
            GOOGLE_CLIENT_ID,
        )
    except ValueError as error:
        raise HTTPException(status_code=401, detail="Invalid Google credential.") from error
    except google_auth_exceptions.GoogleAuthError as error:
        raise HTTPException(
            status_code=503,
            detail="Google credential verification is unavailable.",
        ) from error

    name = claims.get("name")
    email = claims.get("email")
    if (
        not isinstance(name, str)
        or not name.strip()
        or not isinstance(email, str)
        or claims.get("email_verified") is not True
    ):
        raise HTTPException(
            status_code=401,
            detail="Google must provide a name and a verified email.",
        )

    try:
        user_id = save_user_profile(name, email, update_existing_name=False)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    profile = get_user_profile(user_id)
    if profile is None:
        raise HTTPException(status_code=500, detail="The user profile could not be loaded.")
    return {
        "message": "Google login successful",
        "user_id": user_id,
        "name": profile[0],
        "email": profile[1],
        "conversations": get_user_conversations(user_id),
    }


@app.get("/api/users/{user_id}/conversations")
def list_user_conversations(user_id: int):
    return {"conversations": get_user_conversations(user_id)}


@app.get("/api/users/{user_id}/conversations/{session_id}")
def load_user_conversation(user_id: int, session_id: UUID):
    conversation = get_user_conversation(user_id, str(session_id))
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    name, messages, summary, _ = conversation
    usage = get_user_conversation_token_usage(user_id, str(session_id))
    return {
        "session_id": str(session_id),
        "name": name,
        "messages": messages,
        "summary": summary,
        "usage": usage,
    }


@app.delete("/api/users/{user_id}/conversations/{session_id}")
def delete_user_conversation_route(user_id: int, session_id: UUID):
    session_id_string = str(session_id)
    if not delete_user_conversation(user_id, session_id_string):
        raise HTTPException(status_code=404, detail="Conversation not found")
    with app.state.conversations_lock:
        app.state.conversations.pop(session_id_string, None)
    return {"conversations": get_user_conversations(user_id)}


def respond_to_chat(
    user_question: str,
    conversation_id: str,
    state: ConversationState,
    user_id: int,
    mode: str = "chat",
    google_docs_session_id: str | None = None,
    document_id: str | None = None,
    document_json: DocumentJSON | None = None,
) -> dict[str, object]:
    if user_question.strip() == "/bye":
        return {"reply": "Goodbye!", "session_id": conversation_id}

    user_question = clean_whitespace(user_question)
    instructions = Instructions
    if mode == "document":
        instructions = DocumentInstructions
    elif mode == "summary":
        instructions = SummaryInstructions


    state.track.append({"role": "user", "content": user_question})

    summary_input = 0
    summary_output = 0
    updated_summary = ""
    estimated_question_tokens = count_tokens(user_question)
    print("Input tokens:", state.input_tokens, flush=True)
    print("Output tokens:", state.output_tokens, flush=True)
    print("New token count:", state.newtoken, flush=True)

    if (
        state.track
        and state.newtoken + estimated_question_tokens > SUMMARY_TOKEN_THRESHOLD
    ):
        # The newest item is the current user message; leave it out of summarization.
        older_messages = [
            msg for msg in state.track[state.summarized_index:]
            if msg["role"] == "user"
        ]

        older_tokens = sum(count_tokens(m["content"]) for m in older_messages)
        print(len(state.track), flush=True)
        print(f"Older messages: {older_messages}", flush=True)
        print(f"Older tokens: {older_tokens}", flush=True)
        print(state.proposals)
        print(state.genAI)
        if older_tokens >= 1:
            sumresponse = client.chat.completions.create(
                model="openai/gpt-oss-20b",
                messages=[
                    {"role": "system", "content": SummaryInstructions},
                    {
                        "role": "user",
                        "content": (
                            "\n\nConversation to summarize:\n"
                            "Existing Summary:\n"
                            + state.summary
                            + "\n\nNew Messages\n"
                            + "\n".join(
                                f"{item['role']}: {item['content']}"
                                for item in older_messages
                            )
                            +"\n\nChanges to include:\n"
                            + "\n".join(
                                f"{item}"
                                for item in state.genAI
                            )
                            +""
                        )
                    }
                ],
                temperature=0,
                extra_body={"reasoning_effort": "low"},
                frequency_penalty=0.3,
            )

            summary_input = safe_int(
                sumresponse.usage.prompt_tokens if sumresponse.usage else None
            )
            summary_output = safe_int(
                sumresponse.usage.completion_tokens if sumresponse.usage else None
            )

            state.newtoken = 0
            state.input_tokens += summary_input
            state.output_tokens += summary_output
            updated_summary = sumresponse.choices[0].message.content or ""
            

            state.proposals = {}


            if updated_summary and updated_summary.strip():
                updated_summary = clean_whitespace(updated_summary)
                summarized_message_count = len(state.track)
                save_user_conversation_summary(
                    user_id,
                    conversation_id,
                    updated_summary,
                    summarized_message_count,
                )
                state.summary = updated_summary
                state.summarized_index = summarized_message_count
                state.summary_count += 1
            else:
                print("Summary returned empty; retaining the original messages in context.")

    messages: list[dict[str, str]] = [{"role": "system", "content": instructions}]
    if state.summary:
        messages.append({"role": "system", "content": "Conversation summary:\n" + state.summary})

    unsummarized = state.track[state.summarized_index:]
    messages.extend(unsummarized)
    if not unsummarized:
        messages.append({"role": "user", "content": "Answer the user's request using the summary above."})

    print(mode)

    # 1. Right before calling client.chat.completions.create(...), inject the current JSON if in document mode:
    if mode == "document":
        if mode == "document":
            messages.append({
                "role": "system",
                "content": f"Current JSON document:\n{json.dumps(document_json, ensure_ascii=False)}",
            })
            



    response = client.chat.completions.create(
        model=MODEL,
        messages=cast(Iterable[ChatCompletionMessageParam], messages),
        temperature=0.7,
        frequency_penalty=0.2,
    )
    response_content = response.choices[0].message.content or ""
    proposals = ""
    reply = response_content
    if "PROPOSALS:" in response_content:
            reply, raw_proposals = response_content.rsplit("PROPOSALS:", 1)
            reply = reply.strip()
            for pair in raw_proposals.split(","):
                if ";" in pair:
                    k, v = pair.split(";", 1)
                    if k.strip() and v.strip():
                        state.proposals[k.strip()] = v.strip()
    if "PROPOSALS:" in response_content:
        reply, proposals = response_content.rsplit("PROPOSALS:", 1)
        reply = reply.strip()
    if "GENAI:" in response_content:
                _, raw_genAI = response_content.rsplit("GENAI:", 1)
                raw_genAI = raw_genAI.strip()
                if ";" in raw_genAI.split():
                    state.genAI.append(raw_genAI)
        # 2. Extract the full rewritten JSON and pass it to Document_Implementation.py
    updated_doc = None
    if mode == "document" and "DOC_JSON:" in reply:
        reply, raw_doc_json = reply.rsplit("DOC_JSON:", 1)
        reply = reply.strip()
        try:
            rewritten_doc = json.loads(raw_doc_json.strip())
            # Keep AI edits as a draft. The client explicitly writes it only
            # when the user chooses to apply the changes.
            updated_doc = rewritten_doc
        except json.JSONDecodeError:
            print("Invalid JSON in DOC_JSON:", raw_doc_json, flush=True)

  

    input_tokens = safe_int(response.usage.prompt_tokens if response.usage else None)
    output_tokens = safe_int(response.usage.completion_tokens if response.usage else None)

    print(proposals, flush=True)

    state.input_tokens += input_tokens
    state.output_tokens += output_tokens
    state.newtoken += input_tokens + output_tokens

    if not reply or not reply.strip():
        raise HTTPException(
            status_code=502,
            detail="The model returned an empty response. No automatic retry was made to avoid extra token usage.",
        )

    genresponse = clean_whitespace(reply)
    state.track.append({"role": "assistant", "content": genresponse})

    print(state.newtoken, flush=True)
    print(len(state.track) - state.summarized_index, flush=True)
    print("Input tokens:", input_tokens, flush=True)
    print("Output tokens:", output_tokens, flush=True)
    print("Total tokens this turn:", input_tokens + output_tokens, flush=True)
    print("Cumulative total tokens:", state.input_tokens + state.output_tokens, flush=True)
    print("Summary count:", state.summary_count)

    return {
            "reply": genresponse,
            "model": MODEL,
            "session_id": conversation_id,
            "usage": {
                "input_tokens": input_tokens + summary_input,
                "output_tokens": output_tokens + summary_output,
                "total_tokens": input_tokens + output_tokens + summary_input + summary_output,
                "session_input_tokens": state.input_tokens,
                "session_output_tokens": state.output_tokens,
                "session_total_tokens": state.input_tokens + state.output_tokens,
            },
            "summary": state.summary,
            "conversation_history": state.track,
            "updated_doc": updated_doc,
    }



if __name__ == "__main__":
    from threading import Thread

    def listen_for_restart():
        for command in sys.stdin:
            if command.strip() == "/restart":
                restart_server()

    if sys.stdin is not None:
        print("Type /restart in this terminal to restart the server.", flush=True)
        Thread(target=listen_for_restart, daemon=True).start()

    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
