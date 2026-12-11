"""HTTP API (port 8000). Shapes follow API_CONTRACT.md exactly."""
import logging

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.db import Database
from app.ingest.feed_client import FeedError
from app.chat.router import ChatEngine
from app.service import Service

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Market News Assistant")
db = Database()
service = Service(db)
chat_engine = ChatEngine(service)


class IngestRequest(BaseModel):
    feed_url: str = "http://localhost:9000"


class ChatRequest(BaseModel):
    session_id: str
    message: str


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/reset")
def reset():
    service.reset()
    return {"status": "ok"}


@app.post("/ingest")
def ingest(req: IngestRequest | None = None):
    req = req or IngestRequest()
    try:
        return service.ingest(req.feed_url)
    except FeedError as exc:
        return JSONResponse(status_code=502, content={"error": str(exc)})


def _ticker(ticker: str) -> str:
    t = ticker.strip().upper()
    if not service.known_ticker(t):
        raise HTTPException(status_code=404, detail=f"unknown ticker {t}")
    return t


@app.get("/companies/{ticker}/timeline")
def timeline(ticker: str):
    return service.timeline(_ticker(ticker))


@app.get("/companies/{ticker}/sentiment")
def sentiment(ticker: str):
    return service.sentiment(_ticker(ticker))


@app.post("/chat")
def chat(req: ChatRequest):
    return chat_engine.handle(req.session_id, req.message)
