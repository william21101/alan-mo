import asyncio
import json
import os
import secrets
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google.genai import types as genai_types
from pydantic import BaseModel, Field

import during
from agent import (
    DEFAULT_MODEL,
    LIVE_IDLE_SECONDS,
    LIVE_MAX_SECONDS,
    LIVE_TRANSCRIBE_MODEL,
    TRANSCRIBE_MODEL,
    _resolve_model,
    build_followup_payloads,
    build_live_transcribe_config,
    choose_phase,
    confirm_visit_ended,
    load_state as _load_state_for_during,
    save_state as _save_state_for_during,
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
    get_live_client,
    handle_appointment_changed,
    list_specialists_data,
    load_state,
    mark_followup_opened,
    normalize_lang,
    reset_session_id,
    reset_state,
    resolve_confirmation,
    review_before_brief,
    run_mo_chat,
    sanitize_session_id,
    save_before_draft,
    select_session,
    select_specialist,
    send_before_brief,
    set_demo_appointment_mode,
    set_language,
    set_member_consent,
    set_session_id,
    summarize_doctor_visit,
    toggle_memory_status,
    transcribe_audio,
)

app = FastAPI(title="Mo — Longitudinal Memory Sandbox")

SESSION_COOKIE_NAME = "mo_session_id"


@app.middleware("http")
async def session_state_middleware(request: Request, call_next):
    raw_sid = request.headers.get("X-Session-Id") or request.cookies.get(SESSION_COOKIE_NAME)
    sid = sanitize_session_id(raw_sid)
    created = False
    if not sid:
        sid = secrets.token_hex(16)
        created = True
    token = set_session_id(sid)
    try:
        response = await call_next(request)
    finally:
        reset_session_id(token)
    if created or request.cookies.get(SESSION_COOKIE_NAME) != sid:
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=sid,
            httponly=True,
            samesite="lax",
            path="/",
        )
    return response


STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# Optional `model` field kept for backwards compatibility; all calls route to the single default model.
ModelChoice = str


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    model: ModelChoice = Field(default=DEFAULT_MODEL, max_length=80)


class LangRequest(BaseModel):
    lang: Literal["en", "fr"]


class TranscribeRequest(BaseModel):
    audio_base64: str = Field(default="", max_length=20_000_000)
    mime_type: str = Field(default="audio/webm", max_length=120)
    lang: str = Field(default="en-US", max_length=20)


class NewSessionRequest(BaseModel):
    date_label: str = Field(..., min_length=1, max_length=40)


class MemoryStatusRequest(BaseModel):
    status: Literal["active", "resolved"]


class VisitSummarizeRequest(BaseModel):
    transcript: str = Field(..., min_length=10, max_length=25000)
    appointment_date: str = Field(..., min_length=4, max_length=30)
    doctor_name: str = Field(default="", max_length=120)
    specialty: str = Field(default="", max_length=120)
    model: ModelChoice = DEFAULT_MODEL
    followup_points: list[str] = Field(default_factory=list, max_length=30)
    uncovered_points: list[str] = Field(default_factory=list, max_length=30)


class MoVisitShareRequest(BaseModel):
    transcript: str = Field(default="", max_length=25000)
    prompt_text: str = Field(default="", max_length=1000)
    lang: str = Field(default="en-US", max_length=20)
    model: ModelChoice = DEFAULT_MODEL


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


def _json_seconds(seconds: float) -> int | float:
    val = float(seconds)
    return int(val) if val.is_integer() else val


def _format_timeout_duration(seconds: float) -> str:
    if seconds >= 60 and abs(seconds % 60) < 1e-6:
        return f"{int(round(seconds / 60))} min"
    if seconds >= 1:
        return f"{int(round(seconds))}s"
    return f"{seconds:.2f}s"


@app.get("/health")
def health():
    return {
        "status": "ok",
        "provider": "gemini",
        "ai_configured": bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")),
        "default_model": _resolve_model(),
        "transcribe_model": TRANSCRIBE_MODEL,
        "live_transcribe_model": LIVE_TRANSCRIBE_MODEL,
        "live_max_seconds": _json_seconds(LIVE_MAX_SECONDS),
        "live_idle_seconds": _json_seconds(LIVE_IDLE_SECONDS),
    }


@app.post("/api/transcribe")
def api_transcribe(req: TranscribeRequest):
    try:
        return transcribe_audio(
            audio_base64=req.audio_base64,
            mime_type=req.mime_type,
            lang=req.lang,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.websocket("/ws/transcribe")
async def ws_transcribe(websocket: WebSocket, lang: str = "en-US"):
    """Real-time 16kHz PCM audio streaming proxy to Gemini 3.5 Transcribe Live with server timeouts."""
    await websocket.accept()
    try:
        client = get_live_client()
        config = build_live_transcribe_config(lang)
    except Exception as exc:
        try:
            await websocket.send_json({"type": "error", "message": str(exc)})
        except Exception:
            pass
        try:
            await websocket.close(code=1011)
        except Exception:
            pass
        return

    max_seconds = float(LIVE_MAX_SECONDS)
    idle_seconds = float(LIVE_IDLE_SECONDS)
    closed = False
    stop_event = asyncio.Event()
    final_after_stop = asyncio.Event()
    started_at = time.monotonic()
    last_speech_at = started_at

    async def _safe_send(payload: dict) -> bool:
        nonlocal closed
        if closed:
            return False
        try:
            await websocket.send_json(payload)
            return True
        except Exception:
            closed = True
            return False

    try:
        async with client.aio.live.connect(
            model=LIVE_TRANSCRIBE_MODEL,
            config=config,
        ) as session:
            started_at = time.monotonic()
            last_speech_at = started_at
            if not await _safe_send({
                "type": "ready",
                "model": LIVE_TRANSCRIBE_MODEL,
                "max_seconds": _json_seconds(max_seconds),
                "idle_seconds": _json_seconds(idle_seconds),
            }):
                return

            async def browser_to_gemini() -> None:
                nonlocal closed
                try:
                    while not closed:
                        msg = await websocket.receive()
                        if msg.get("type") == "websocket.disconnect":
                            closed = True
                            break
                        if stop_event.is_set():
                            continue
                        pcm_bytes = msg.get("bytes")
                        if pcm_bytes:
                            await session.send_realtime_input(
                                audio=genai_types.Blob(
                                    data=pcm_bytes,
                                    mime_type="audio/pcm;rate=16000",
                                )
                            )
                            continue
                        text_frame = msg.get("text")
                        if text_frame:
                            try:
                                ctrl = json.loads(text_frame)
                            except Exception:
                                continue
                            action = ctrl.get("type")
                            if action == "flush":
                                await session.send_realtime_input(audio_stream_end=True)
                            elif action == "stop":
                                stop_event.set()
                                await session.send_realtime_input(audio_stream_end=True)
                                try:
                                    await asyncio.wait_for(final_after_stop.wait(), timeout=1.2)
                                except asyncio.TimeoutError:
                                    pass
                                closed = True
                                break
                except WebSocketDisconnect:
                    closed = True
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await _safe_send({"type": "error", "message": str(exc)})
                    closed = True

            async def gemini_to_browser() -> None:
                nonlocal closed, last_speech_at
                try:
                    while not closed:
                        got_any = False
                        async for response in session.receive():
                            got_any = True
                            if closed:
                                break
                            sc = getattr(response, "server_content", None)
                            if not sc:
                                continue
                            interim = getattr(sc, "interim_input_transcription", None)
                            if interim and getattr(interim, "text", None):
                                interim_text = interim.text.strip()
                                if interim_text:
                                    last_speech_at = time.monotonic()
                                    if not await _safe_send({"type": "interim", "text": interim_text}):
                                        break
                            final = getattr(sc, "input_transcription", None)
                            if final and getattr(final, "text", None):
                                final_text = final.text.strip()
                                if final_text:
                                    last_speech_at = time.monotonic()
                                    if not await _safe_send({"type": "final", "text": final_text}):
                                        break
                                    if stop_event.is_set():
                                        final_after_stop.set()
                            if stop_event.is_set() and (
                                getattr(sc, "turn_complete", False)
                                or getattr(sc, "generation_complete", False)
                            ):
                                final_after_stop.set()
                        if not got_any:
                            break
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await _safe_send({"type": "error", "message": str(exc)})
                    closed = True

            async def timeout_watchdog() -> None:
                nonlocal closed
                is_fr = normalize_lang(lang) == "fr"
                try:
                    while not closed:
                        now = time.monotonic()
                        rem_max = max_seconds - (now - started_at)
                        rem_idle = idle_seconds - (now - last_speech_at)
                        if rem_max <= 0 or rem_idle <= 0:
                            reason = "max_duration" if rem_max <= 0 else "idle"
                            if reason == "max_duration":
                                dur = _format_timeout_duration(max_seconds)
                                msg = (
                                    f"Micro mis en pause après {dur} pour économiser l'usage. Appuie sur Reprendre pour continuer."
                                    if is_fr
                                    else f"Mic auto-paused after {dur} to save usage. Tap Resume to continue."
                                )
                            else:
                                dur = _format_timeout_duration(idle_seconds)
                                msg = (
                                    f"Micro mis en pause après {dur} de silence. Appuie sur Reprendre pour continuer."
                                    if is_fr
                                    else f"Mic auto-paused after {dur} of silence. Tap Resume to continue."
                                )
                            stop_event.set()
                            try:
                                await session.send_realtime_input(audio_stream_end=True)
                            except Exception:
                                pass
                            try:
                                await asyncio.wait_for(final_after_stop.wait(), timeout=0.6)
                            except asyncio.TimeoutError:
                                pass
                            await _safe_send({"type": "timeout", "reason": reason, "message": msg})
                            closed = True
                            return
                        await asyncio.sleep(max(0.02, min(rem_max, rem_idle, 1.0)))
                except asyncio.CancelledError:
                    raise

            recv_task = asyncio.create_task(gemini_to_browser())
            send_task = asyncio.create_task(browser_to_gemini())
            watchdog_task = asyncio.create_task(timeout_watchdog())
            all_tasks = (recv_task, send_task, watchdog_task)
            try:
                done, pending = await asyncio.wait(
                    set(all_tasks),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                closed = True
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                for task in done:
                    if not task.cancelled():
                        task.exception()
            finally:
                for task in all_tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*all_tasks, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        await _safe_send({"type": "error", "message": str(exc)})
    finally:
        try:
            await websocket.close(code=1000)
        except Exception:
            pass


@app.get("/api/state")
def api_state():
    return load_state()


@app.post("/api/lang")
def api_set_lang(req: LangRequest):
    return {"state": set_language(req.lang)}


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
            followup_points=req.followup_points,
            uncovered_points=req.uncovered_points,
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
    model: ModelChoice = DEFAULT_MODEL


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
    model: ModelChoice = DEFAULT_MODEL
    instruction: str = Field(default="", max_length=1000)


class ReviewBriefRequest(BaseModel):
    action: Literal["approve", "edit", "refuse"]
    edited_main: str = Field(default="", max_length=400)
    edited_brief: str = Field(default="", max_length=4000)
    instruction: str = Field(default="", max_length=1000)
    model: ModelChoice = DEFAULT_MODEL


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


# ============================================================================
# During phase (docs/agent-during.md). Deterministic: no model call needed.
# ============================================================================
class DuringAppointment(BaseModel):
    id: str = Field(..., max_length=40)
    doctor: str = Field(..., max_length=120)
    specialty: str = Field(default="", max_length=120)
    when: str = Field(default="", max_length=80)
    date: str = Field(default="", max_length=30)


class DuringStartRequest(BaseModel):
    appointment: DuringAppointment | None = None
    use_demo_brief: bool = False
    quick_answers: list[str] = Field(default_factory=list, max_length=3)
    end_in_seconds: int = Field(default=90, ge=10, le=7200)
    lang: str = Field(default="en-US", max_length=20)


class DuringConsentRequest(BaseModel):
    doctor: bool
    member: bool
    mic_available: bool = True


class DuringSpanRequest(BaseModel):
    span: str = Field(..., min_length=1, max_length=2000)
    t: int = Field(..., ge=0)
    confidence: float = Field(default=0.9, ge=0, le=1)


class DuringGapRequest(BaseModel):
    start: int = Field(..., ge=0)
    end: int = Field(..., ge=0)
    reason: Literal["listening_interrupted", "low_confidence"] = "listening_interrupted"


class DuringTickRequest(BaseModel):
    t: int = Field(..., ge=0)
    pressed_terminer: bool = False


class DuringEndAnswerRequest(BaseModel):
    answer: Literal["finished", "ongoing"]
    t: int = Field(..., ge=0)


class DuringTextRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=600)


class DuringPointsRequest(BaseModel):
    points: list[str] = Field(default_factory=list, max_length=10)


class DuringQuickRequest(BaseModel):
    answers: list[str] = Field(..., min_length=1, max_length=8)
    important: list[bool] = Field(default_factory=list, max_length=8)


class DuringLangRequest(BaseModel):
    lang: str = Field(..., min_length=2, max_length=20)


def _visit_or_404() -> dict:
    visit = during.get_visit()
    if visit is None:
        raise HTTPException(status_code=404, detail="No visit in progress")
    return visit


@app.get("/api/during")
def api_during_get():
    return {"visit": during.get_visit()}


@app.post("/api/during/start")
def api_during_start(req: DuringStartRequest):
    appt = req.appointment.model_dump() if req.appointment else None
    return {"visit": during.begin(req.use_demo_brief, req.quick_answers, req.end_in_seconds, appt, req.lang)}


@app.post("/api/during/quick-questions")
def api_during_quick(req: DuringQuickRequest):
    visit = during.finish_quick_questions(_visit_or_404(), req.answers, req.important)
    return {"visit": during._save(visit)}


@app.post("/api/during/consent")
def api_during_consent(req: DuringConsentRequest):
    visit = during.give_consent(_visit_or_404(), req.doctor, req.member, req.mic_available)
    return {"visit": during._save(visit)}


@app.post("/api/during/listen/start")
def api_during_listen_start():
    visit = _visit_or_404()
    try:
        during.press_start(visit)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    return {"visit": during._save(visit)}


@app.post("/api/during/span")
def api_during_span(req: DuringSpanRequest):
    visit = _visit_or_404()
    try:
        result = during.match_span(visit, req.span, req.t, req.confidence)
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"visit": during._save(visit), **result}


@app.post("/api/during/gap")
def api_during_gap(req: DuringGapRequest):
    visit = during.record_gap(_visit_or_404(), req.start, req.end, req.reason)
    return {"visit": during._save(visit)}


@app.post("/api/during/tick")
def api_during_tick(req: DuringTickRequest):
    visit = _visit_or_404()
    result = during.end_check(visit, req.t, req.pressed_terminer)
    return {"visit": during._save(visit), **result}


@app.post("/api/during/end-answer")
def api_during_end_answer(req: DuringEndAnswerRequest):
    visit = during.confirm_end_of_visit(_visit_or_404(), req.answer, req.t)
    return {"visit": during._save(visit)}


class DuringResumeRequest(BaseModel):
    t: int = Field(default=0, ge=0)


@app.post("/api/during/resume")
def api_during_resume(req: DuringResumeRequest):
    return {"visit": during._save(during.resume(_visit_or_404(), req.t))}


@app.post("/api/during/finish")
def api_during_finish():
    return {"visit": during._save(during.finish_listening(_visit_or_404()))}


@app.post("/api/during/no-audio")
def api_during_no_audio(req: DuringPointsRequest):
    return {"visit": during._save(during.go_no_audio_recap(_visit_or_404(), req.points))}


@app.post("/api/during/covered-by-member/{item_id}")
def api_during_covered(item_id: str):
    visit = _visit_or_404()
    try:
        during.mark_covered_by_member(visit, item_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Item not found")
    return {"visit": during._save(visit)}


@app.post("/api/during/point")
def api_during_point(req: DuringTextRequest):
    visit = _visit_or_404()
    res = during.add_member_point(visit, req.text)
    return {"visit": during._save(visit), "item": res}


@app.post("/api/during/ask")
def api_during_ask(req: DuringTextRequest):
    """Post-visit chat. Never appended to the visit transcript (D9)."""
    visit = _visit_or_404()
    if visit["state"] == "RECAP":
        visit["state"] = "ASK_MO"
    result = during.route_question(visit, req.text)
    return {"visit": during._save(visit), "reply": result}


@app.post("/api/during/left-office")
def api_during_left_office():
    return {"visit": during._save(during.set_left_office(_visit_or_404(), True))}


@app.post("/api/during/handoff")
def api_during_handoff():
    visit = _visit_or_404()
    payload = during.handoff_payload(visit)
    during._save(visit)
    return {"visit": visit, "handoff": payload}


@app.post("/api/during/lang")
def api_during_lang(req: DuringLangRequest):
    visit = during.set_lang(_visit_or_404(), req.lang)
    return {"visit": during._save(visit)}


@app.post("/api/during/reset")
def api_during_reset():
    state = _load_state_for_during()
    state.pop("during", None)
    _save_state_for_during(state)
    return {"visit": None}
