from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent import load_state, reset_state, resolve_action, run_mo_turn

app = FastAPI(title="Mo Agent Sandbox")

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    model: Literal["claude-sonnet", "claude-haiku"] = "claude-sonnet"


class EventRequest(BaseModel):
    event: str = Field(..., min_length=1, max_length=4000)
    model: Literal["claude-sonnet", "claude-haiku"] = "claude-sonnet"


class ActionResolveRequest(BaseModel):
    status: Literal["approved", "dismissed"]


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/state")
def api_state():
    return load_state()


@app.post("/api/chat")
def api_chat(req: ChatRequest):
    try:
        return run_mo_turn(content=req.message.strip(), mode="chat", model=req.model)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/event")
def api_event(req: EventRequest):
    try:
        return run_mo_turn(content=req.event.strip(), mode="event", model=req.model)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/actions/{action_id}/resolve")
def api_resolve_action(action_id: str, req: ActionResolveRequest):
    try:
        state = resolve_action(action_id, req.status)
        return {"state": state}
    except KeyError:
        raise HTTPException(status_code=404, detail="Action not found")


@app.post("/api/reset")
def api_reset():
    return {"state": reset_state()}
