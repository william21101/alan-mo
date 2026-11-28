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
    build_followup_payloads,
    confirm_visit_ended,
    delete_my_copy,
    draft_followup_emails,
    followup_send_status,
    mark_followup_opened,
    due_commitments,
    resolve_confirmation,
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


class ConfirmationRequest(BaseModel):
    action: Literal["confirm", "correct", "drop"]
    corrected_text: str = Field(default="", max_length=400)


@app.post("/api/confirmations/{item_id}")
def api_resolve_confirmation(item_id: str, req: ConfirmationRequest):
    """The only route by which a gated clinical fact reaches longitudinal memory."""
    try:
        return {"state": resolve_confirmation(item_id, req.action, req.corrected_text)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Pending item not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/visits/{visit_id}/followups")
def api_followups(visit_id: str):
    """Rule-selected content for the patient note and the doctor note."""
    state = load_state()
    visit = next((v for v in state.get("visits", []) if v["id"] == visit_id), None)
    if visit is None:
        raise HTTPException(status_code=404, detail="Visit not found")
    return {"followups": build_followup_payloads(state, visit)}


class DraftRequest(BaseModel):
    model: Literal["claude-sonnet", "claude-haiku"] = "claude-sonnet"


@app.post("/api/visits/{visit_id}/followups/draft")
def api_draft_followups(visit_id: str, req: DraftRequest):
    """Phrase the two follow-up emails. Rules chose the content; this writes it."""
    try:
        return draft_followup_emails(visit_id, req.model)
    except KeyError:
        raise HTTPException(status_code=404, detail="Visit not found")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


class EndVisitRequest(BaseModel):
    source: Literal["member_button", "end_modal", "after_picker"] = "member_button"


class OpenedRequest(BaseModel):
    which: Literal["patient", "doctor"]


@app.post("/api/visits/{visit_id}/end")
def api_confirm_visit_ended(visit_id: str, req: EndVisitRequest):
    """Camille's only gesture after the visit. Gate A1 depends on it."""
    try:
        return {"state": confirm_visit_ended(visit_id, req.source)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Visit not found")


@app.post("/api/visits/{visit_id}/followups/opened")
def api_followup_opened(visit_id: str, req: OpenedRequest):
    try:
        return {"state": mark_followup_opened(visit_id, req.which)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Visit not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/visits/{visit_id}/delete-my-copy")
def api_delete_my_copy(visit_id: str):
    """Erase her copy and state what is already outside Alan's reach."""
    try:
        return delete_my_copy(visit_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Visit not found")


@app.get("/api/commitments/due")
def api_due_commitments():
    return {"due": due_commitments(load_state())}


@app.post("/api/reset")
def api_reset():
    return {"state": reset_state()}
