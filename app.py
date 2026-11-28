from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent import (
    build_followup_payloads,
    choose_phase,
    confirm_visit_ended,
    create_session,
    delete_memory,
    delete_my_copy,
    delete_visit,
    draft_followup_emails,
    due_commitments,
    followup_send_status,
    generate_before_brief,
    generate_mo_visit_share,
    get_appointments_data,
    handle_appointment_changed,
    list_specialists_data,
    load_state,
    mark_followup_opened,
    reset_state,
    resolve_confirmation,
    review_before_brief,
    run_mo_chat,
    save_before_draft,
    select_session,
    select_specialist,
    send_before_brief,
    set_demo_appointment_mode,
    set_member_consent,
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


class MoVisitShareRequest(BaseModel):
    transcript: str = Field(default="", max_length=25000)
    prompt_text: str = Field(default="", max_length=1000)
    lang: str = Field(default="en-US", max_length=20)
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


@app.post("/api/visits/mo-share")
def api_mo_visit_share(req: MoVisitShareRequest):
    try:
        return generate_mo_visit_share(
            transcript=req.transcript,
            prompt_text=req.prompt_text,
            lang=req.lang,
            model=req.model,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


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


# ============================================================================
# Before-Phase Routes (docs/agent-before.md)
# ============================================================================
class PhaseRequest(BaseModel):
    phase: Literal["onboarding", "before", "during", "after"]


class BeforeDraftRequest(BaseModel):
    draft_text: str = Field(default="", max_length=4000)


class GenerateBriefRequest(BaseModel):
    model: Literal["claude-sonnet", "claude-haiku"] = "claude-sonnet"
    instruction: str = Field(default="", max_length=1000)


class ReviewBriefRequest(BaseModel):
    action: Literal["approve", "edit", "refuse"]
    edited_main: str = Field(default="", max_length=400)
    edited_brief: str = Field(default="", max_length=4000)
    instruction: str = Field(default="", max_length=1000)
    model: Literal["claude-sonnet", "claude-haiku"] = "claude-sonnet"


class SelectSpecialistRequest(BaseModel):
    specialist_id: str = Field(..., min_length=1, max_length=80)
    appointment_id: str | None = Field(default=None, max_length=80)


class ConsentRequest(BaseModel):
    consented: bool


class SendBriefRequest(BaseModel):
    specialist_id: str = Field(..., min_length=1, max_length=80)


class AppointmentChangedRequest(BaseModel):
    reason: str = Field(default="Appointment moved or cancelled", max_length=300)


class DemoAppointmentsRequest(BaseModel):
    mode: Literal["one", "two", "none"]


@app.post("/api/phase")
def api_choose_phase(req: PhaseRequest):
    try:
        return {"state": choose_phase(req.phase)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/before/draft")
def api_save_before_draft(req: BeforeDraftRequest):
    return {"state": save_before_draft(req.draft_text)}


@app.post("/api/before/brief/generate")
def api_generate_before_brief(req: GenerateBriefRequest):
    try:
        return generate_before_brief(model=req.model, instruction=req.instruction)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/before/brief/{brief_id}/review")
def api_review_before_brief(brief_id: str, req: ReviewBriefRequest):
    try:
        return review_before_brief(
            brief_id=brief_id,
            action=req.action,
            edited_main=req.edited_main,
            edited_brief=req.edited_brief,
            instruction=req.instruction,
            model=req.model,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="Brief not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/before/appointments")
def api_before_appointments():
    return get_appointments_data(load_state())


@app.get("/api/before/specialists")
def api_before_specialists(query: str = ""):
    return list_specialists_data(load_state(), query=query)


@app.post("/api/before/specialist")
def api_select_specialist(req: SelectSpecialistRequest):
    try:
        return select_specialist(specialist_id=req.specialist_id, appointment_id=req.appointment_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/before/consent")
def api_before_consent(req: ConsentRequest):
    return {"state": set_member_consent(req.consented)}


@app.post("/api/before/brief/{brief_id}/send")
def api_send_before_brief(brief_id: str, req: SendBriefRequest):
    return send_before_brief(brief_id=brief_id, specialist_id=req.specialist_id)


@app.post("/api/before/appointment-changed")
def api_appointment_changed(req: AppointmentChangedRequest):
    return {"state": handle_appointment_changed(reason=req.reason)}


@app.post("/api/before/demo-appointments")
def api_demo_appointments(req: DemoAppointmentsRequest):
    try:
        return {"state": set_demo_appointment_mode(req.mode)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/reset")
def api_reset():
    return {"state": reset_state()}
