from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent import (
    create_session,
    delete_memory,
    delete_visit,
    load_state,
    reset_state,
    run_mo_chat,
    select_session,
    summarize_doctor_visit,
    toggle_memory_status,
)

app = FastAPI(title="Mo — Longitudinal Memory Sandbox")

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    model: Literal["claude-sonnet", "claude-haiku"] = "claude-sonnet"


class NewSessionRequest(BaseModel):
    date_label: str = Field(..., min_length=1, max_length=40)


class MemoryStatusRequest(BaseModel):
    status: Literal["active", "resolved"]


class VisitSummarizeRequest(BaseModel):
    transcript: str = Field(..., min_length=10, max_length=25000)
    appointment_date: str = Field(..., min_length=4, max_length=30)
    doctor_name: str = Field(default="", max_length=120)
    specialty: str = Field(default="", max_length=120)
    model: Literal["claude-sonnet", "claude-haiku"] = "claude-sonnet"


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
        return run_mo_chat(message=req.message.strip(), model=req.model)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/sessions")
def api_create_session(req: NewSessionRequest):
    return {"state": create_session(req.date_label)}


@app.post("/api/sessions/{session_id}/select")
def api_select_session(session_id: str):
    try:
        return {"state": select_session(session_id)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Session not found")


@app.delete("/api/memories/{memory_id}")
def api_delete_memory(memory_id: str):
    try:
        return {"state": delete_memory(memory_id)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Memory not found")


@app.post("/api/memories/{memory_id}/status")
def api_toggle_memory_status(memory_id: str, req: MemoryStatusRequest):
    try:
        return {"state": toggle_memory_status(memory_id, req.status)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Memory not found")


@app.post("/api/visits/summarize")
def api_summarize_visit(req: VisitSummarizeRequest):
    try:
        return summarize_doctor_visit(
            transcript=req.transcript,
            appointment_date=req.appointment_date,
            doctor_name=req.doctor_name,
            specialty=req.specialty,
            model=req.model,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.delete("/api/visits/{visit_id}")
def api_delete_visit(visit_id: str):
    try:
        return {"state": delete_visit(visit_id)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Visit not found")


@app.post("/api/reset")
def api_reset():
    return {"state": reset_state()}
