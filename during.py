"""During phase: listen to a visit, compare it with the member's checklist.

Implements docs/agent-during.md. Everything the spec assigns to *code* lives here
and is deterministic, so the prototype runs without any model call:

  - the checklist and its priority rules      (load_checklist, D3)
  - the match statuses and the quote rule     (match_span, D4)
  - the single-signal gate                    (raise_signal, D2/D5/D6)
  - the end-of-visit rule                     (end_check, D13)
  - the "did I forget anything?" answer       (answer_forgotten_check, D8)
  - the medical-question refusal              (route_question, D11)

The wording of a real deployment's recap would come from the model; here it is
templated from the same evidence, which keeps the "evidence only, never advice"
rule checkable.
"""
from __future__ import annotations

import re
import unicodedata
import uuid
from typing import Any

from agent import _now_iso, load_state, save_state

# ---- Constants to confirm with the team (spec section 12) -------------------
END_MODAL_NO_ANSWER_SECONDS = 5 * 60   # open question 1
END_MODAL_REASK_SECONDS = 10 * 60      # open question 2
SENSITIVE_SILENCE_SECONDS = 60         # D6
SIGNAL_CONFIDENCE_THRESHOLD = 0.6      # gate: span confidence
MIN_WORDS_BEFORE_NOT_RAISED = 25       # do not call a point "not raised" too early
MAX_ITEMS_IN_ANSWER = 3                # D8 / system prompt rule 10

# ---- Word lists -------------------------------------------------------------
# D5: speech recognition garbles these, so a point about them never triggers a signal.
RESTRICTED_RE = re.compile(
    r"\b(mg|milligram\w*|dose\w*|dosage\w*|comprim\w*|gélule\w*|traitement\w*|médicament\w*|"
    r"medication\w*|medicine\w*|pill\w*|tablet\w*|drug\w*|prescri\w*|ordonnance\w*|"
    r"ferritin\w*|glyc\w*|créatinin\w*|creatinin\w*|taux|résultat\w* d'analyse|lab\w*|"
    r"prise de sang|blood ?test\w*|bloodwork)\b",
    re.IGNORECASE,
)
# D6: a sensitive topic silences signals for 60 s and defers the point to the recap.
SENSITIVE_RE = re.compile(
    r"\b(cancer\w*|tumeur\w*|tumou?r\w*|métastas\w*|metastas\w*|malin\w*|malignan\w*|"
    r"pronostic\w*|prognos\w*|chimio\w*|biops\w*|violence\w*|agress\w*|abus\w*|"
    r"sexuel\w*|intim\w*|suicid\w*|décès|deces|mourir)\b",
    re.IGNORECASE,
)
DURATION_RE = re.compile(
    r"\b(mois|months?|semaines?|weeks?|années?|ans|years?|longtemps)\b", re.IGNORECASE
)
# D11: she asks Mo for a medical judgement.
MEDICAL_QUESTION_RE = re.compile(
    r"(c'est grave|c’est grave|grave\b|serious|inquiet|worr|dois[- ]je m'inquiéter|"
    r"normal\b|dangereu|danger|diagnos|qu'est-ce que j'ai|what do i have|"
    r"est-ce que je peux prendre|should i take|que dois-je prendre)",
    re.IGNORECASE,
)
# A red flag she describes herself -> escalate_to_doctor (existing tool).
RED_FLAG_RE = re.compile(
    r"(douleur (dans la |à la )?poitrine|chest pain|j'ai du mal à respirer|can'?t breathe|"
    r"malaise|évanou|faint|paralys|crache du sang|cough(ing)? (up )?blood|pensées? suicid)",
    re.IGNORECASE,
)
STOPWORDS = set(
    "le la les un une des du de d l et ou en à a au aux que qui quoi je tu il elle on nous vous ils "
    "mon ma mes ton ta tes son sa ses ce cet cette ces pas ne se sur dans pour par avec sans est "
    "the a an and or of to in on at is are was were i you he she we they my your his her it that "
    "this these those not no for with from by be been have has had just much "
    "don't doesn't didn't i've i'm "
    "depuis since plusieurs several tout toute tous toutes temps quelques très bien aussi encore comme déjà "
    "suis être fait faire avoir ça cela lui leur passe passer plus peu".split()
)
_ELISION_RE = re.compile(r"\b(?:[cdjlmnst]|qu)['’]", re.IGNORECASE)


def _norm(text: str) -> str:
    s = (text or "").lower().replace("’", "'")
    return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))


_STOPWORDS_NORM = {_norm(w) for w in STOPWORDS}


def _build_synonyms() -> dict[str, list[str]]:
    # Light FR/EN stems so Before-brief items match live EN/FR speech cleanly.
    groups: list[tuple[list[str], list[str]]] = [
        (["mois", "month", "months"], ["mois", "month", "months", "duration"]),
        (["semaine", "semaines", "week", "weeks"], ["semain", "week"]),
        (["duree", "durée", "duration"], ["depuis", "since", "month", "mois", "week", "semain", "lasted", "durée", "duree", "duration"]),
        (["fatigue", "fatigued", "fatigué", "fatiguée", "tired", "exhausted", "exhaustion", "épuisée", "épuisé", "epuisee", "crevée"], ["tired", "fatigu", "exhaust", "épuis", "epuis", "creve"]),
        (["toux", "tousse", "tousser", "cough", "coughs", "coughing"], ["cough", "toux", "touss"]),
        (["sommeil", "sleep", "sleeping", "dormir"], ["sleep", "sommeil", "dorm", "nuit", "night"]),
        (["souffle", "essoufflement", "essoufflée", "essoufflé", "breath", "breathing", "breathless"], ["breath", "souffl", "essouffl"]),
        (["cheville", "chevilles", "ankle", "ankles", "swelling", "swollen", "gonflement", "gonflée", "gonflées"], ["ankle", "chevill", "gonfl", "swell", "swoll"]),
        # Camille's story symptoms & bilingual clinical terms
        (["back", "dos", "dorsal", "lombaire", "lombaires", "lumbar"], ["back", "dos", "dorsal", "lombair", "lumbar"]),
        (["pain", "pains", "painful", "ache", "aches", "aching", "hurt", "hurts", "hurting", "douleur", "douleurs", "douloureux", "douloureuse", "mal", "maux"], ["pain", "ache", "achin", "hurt", "douleur", "doulour", "mal", "maux"]),
        (["lower", "low", "bas", "basse", "basses"], ["lower", "bas", "basse"]),
        (["appetite", "appetit", "appétit", "faim"], ["appetite", "appetit", "appétit", "faim"]),
        (["weight", "poids", "kilo", "kilos", "kilogram", "kilograms", "kilogramme", "kilogrammes", "maigr", "maigri", "maigrir", "maigris", "amaigrissement"], ["weight", "poids", "kilo", "maigr", "amaigr"]),
        (["loss", "lost", "lose", "losing", "perte", "perdu", "perdue", "perdre"], ["loss", "lost", "lose", "losin", "perte", "perdu", "perdr"]),
        (["fever", "fevers", "feverish", "fievre", "fièvre", "fievres", "fièvres", "febrile", "fébrile"], ["fever", "fievre", "fièvre", "fievr", "febril"]),
        (["sweat", "sweats", "sweating", "sweaty", "sueur", "sueurs", "transpir", "transpire", "transpires", "transpirer", "transpiration"], ["sweat", "sueur", "transpir"]),
        (["nausea", "nauseous", "nausee", "nausée", "nausees", "nausées", "nauseeux", "nauséeux", "nauseeuse", "nauséeuse"], ["nausea", "nausée", "nausee", "nause"]),
        (["allergy", "allergies", "allergic", "allergie", "allergique", "allergiques"], ["allergy", "allergie", "allerg"]),
        (["penicillin", "penicilline", "pénicilline", "amoxicillin", "amoxicilline"], ["penicillin", "penicilline", "pénicilline", "penicill", "amoxicill"]),
        (["hives", "urticaire"], ["hives", "urticair"]),
        (["evening", "evenings", "soir", "soirs", "soirée", "soiree", "soirées", "soirees"], ["evening", "soir"]),
        (["night", "nights", "nocturnal", "nocturne", "nocturnes", "nuit", "nuits"], ["night", "nuit", "nocturn"]),
        (["worse", "worsening", "pire", "aggrave", "aggravé", "aggravée"], ["worse", "pire", "aggrav"]),
        (["work", "travail", "boulot"], ["work", "travail", "boulot"]),
    ]
    table: dict[str, list[str]] = {}
    for keys, stems in groups:
        for k in keys:
            table[k] = list(stems)
    return table


SYNONYMS: dict[str, list[str]] = _build_synonyms()


# ============================================================================
# Text helpers
# ============================================================================
def _words(text: str) -> list[str]:
    cleaned = _ELISION_RE.sub(" ", (text or "").lower())
    return [
        w for w in re.findall(r"[\w'’]+", cleaned)
        if len(w) > 2 and w not in STOPWORDS and _norm(w) not in _STOPWORDS_NORM
    ]


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?…])\s+|\n+", (text or "").strip())
    return [p.strip() for p in parts if p.strip()]


STEM = 5  # crude stem, enough for FR/EN plurals and conjugations ("tousse"/"toux", "nuits"/"nuit")


def _item_keywords(item: dict[str, Any]) -> list[set[str]]:
    """One concept per content word of the item: its stem plus its synonyms."""
    concepts = []
    for w in _words(item["text"]):
        nw = _norm(w)
        syns = SYNONYMS.get(w) or SYNONYMS.get(nw)
        if not syns:
            for key, vals in SYNONYMS.items():
                nk = _norm(key)
                if len(nk) >= 5 and nw.startswith(nk):
                    syns = vals
                    break
        if syns:
            c = {_norm(s) for s in syns}
            c.add(nw)
        else:
            c = {nw[:STEM]}
        concepts.append(c)
    return concepts


def _hits(concepts: list[set[str]], sentence: str) -> int:
    toks = [_norm(w) for w in _words(sentence)]
    return sum(
        1 for c in concepts
        if any((t == k if len(k) <= 3 else t.startswith(k)) for k in c for t in toks)
    )


def is_restricted(text: str) -> bool:
    return bool(RESTRICTED_RE.search(text or ""))


# ============================================================================
# Checklist (D3): only the Before brief, her own added points, empty slots
# ============================================================================
DEMO_BRIEF = {
    "patient_words": [
        {"clinical_phrase": "symptom duration of several months", "member_said": "depuis plusieurs mois"},
        {"clinical_phrase": "fatigue", "member_said": "je suis épuisée tout le temps"},
        {"clinical_phrase": "nocturnal cough", "member_said": "la toux me réveille la nuit"},
    ],
    "not_specified": ["ce que je prends déjà comme traitement", "si ça a un lien avec mon travail"],
}

DEMO_BRIEF_EN = {
    "patient_words": [
        {"clinical_phrase": "symptom duration of several months", "member_said": "for several months"},
        {"clinical_phrase": "fatigue", "member_said": "I am exhausted all the time"},
        {"clinical_phrase": "nocturnal cough", "member_said": "my cough wakes me up at night"},
    ],
    "not_specified": ["what medication I am already taking", "whether it could be linked to my work"],
}

_FALLBACK_SLOTS_EN: list[tuple[str, str]] = [
    ("onset", "When did it start, and did it come on suddenly or gradually?"),
    ("time_course", "Is it there all the time, or does it come and go?"),
    ("site", "Where exactly do you feel it?"),
    ("severity", "How much is it getting in the way of your normal day?"),
    ("modifiers", "Is there anything that makes it better or worse?"),
    ("character", "How would you describe what it actually feels like?"),
    ("associated", "Have you noticed anything else happening alongside it?"),
    ("prior", "Have you had anything like this before?"),
]

_FALLBACK_SLOTS_FR: list[tuple[str, str]] = [
    ("onset", "Quand est-ce que ça a commencé, et est-ce arrivé d'un coup ou progressivement ?"),
    ("time_course", "Est-ce que c'est présent tout le temps, ou ça va et vient ?"),
    ("site", "Où est-ce que tu le ressens exactement ?"),
    ("severity", "À quel point est-ce que ça gêne ton quotidien ?"),
    ("modifiers", "Est-ce que quelque chose améliore ou aggrave la situation ?"),
    ("character", "Comment décrirais-tu ce que tu ressens concrètement ?"),
    ("associated", "As-tu remarqué autre chose qui arrive en même temps ?"),
    ("prior", "As-tu déjà eu quelque chose comme ça auparavant ?"),
]


def _slot_questions(lang: str | None) -> list[tuple[str, str]]:
    """Return ordered (slot_key, localized_question) pairs, preferring agent.get_episode_slots."""
    import agent as _agent

    is_fr = str(lang or "fr").lower().startswith("fr")
    getter = getattr(_agent, "get_episode_slots", None)
    if callable(getter):
        return list(getter("fr" if is_fr else "en"))
    if is_fr:
        return list(_FALLBACK_SLOTS_FR)
    return list(getattr(_agent, "EPISODE_SLOTS", _FALLBACK_SLOTS_EN))


def _is_en(visit: dict[str, Any] | None) -> bool:
    return bool(visit and str(visit.get("lang", "")).lower().startswith("en"))


def _latest_brief(state: dict[str, Any]) -> dict[str, Any] | None:
    before = state.get("before") or {}
    before_brief = before.get("brief") if isinstance(before, dict) else None
    if isinstance(before_brief, dict):
        has_pw = any(
            isinstance(pw, dict)
            and ((pw.get("member_said") or "").strip() or (pw.get("clinical_phrase") or "").strip())
            for pw in (before_brief.get("patient_words") or [])
        )
        has_ns = any(
            isinstance(ns, str) and ns.strip()
            for ns in (before_brief.get("not_specified") or [])
        )
        if has_pw or has_ns:
            return before_brief
    esc = state.get("escalations") or []
    return esc[0] if esc else None


def _make_item(
    text: str,
    source: str,
    priority: str,
    marked_important: bool = False,
    slot_key: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": f"ck_{uuid.uuid4().hex[:6]}",
        "text": text,
        "source": source,  # patient_words | not_specified | slot | member_added
        "priority": priority,
        "status": "open",  # open | not_raised | partial | covered | covered_by_member
        "quote": None,
        "marked_important": marked_important,
        "restricted": is_restricted(text),
        "deferred": False,
    }
    if slot_key is not None:
        item["slot_key"] = slot_key
    return item


def _priority(text: str, marked_important: bool) -> str:
    """Fixed rules (spec section 12): marked important, or a long duration."""
    return "high" if marked_important or DURATION_RE.search(text or "") else "normal"


def load_checklist(
    brief: dict[str, Any] | None,
    state: dict[str, Any] | None = None,
    lang: str | None = "fr",
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not brief:
        return items
    effective_lang = (state.get("lang") if isinstance(state, dict) else None) if lang is None else lang
    effective_lang = (effective_lang or "").strip() or "fr"
    for pw in brief.get("patient_words") or []:
        if not isinstance(pw, dict):
            continue
        text = (pw.get("member_said") or "").strip() or (pw.get("clinical_phrase") or "").strip()
        if text:
            items.append(_make_item(text, "patient_words", _priority(text, False)))
    for ns in brief.get("not_specified") or []:
        text = str(ns or "").strip()
        if text:
            items.append(_make_item(text, "not_specified", _priority(text, False)))
    # Empty history slots of an open episode (the third allowed source, D3).
    if state:
        slot_questions = _slot_questions(effective_lang)
        for ep in state.get("episodes", []):
            if ep.get("status") == "open":
                for key, question in slot_questions:
                    if key not in ep.get("slots", {}):
                        items.append(_make_item(question, "slot", "normal", slot_key=key))
                break
    return items


# ============================================================================
# Visit object
# ============================================================================
def start_visit(state: dict[str, Any], use_demo_brief: bool = False, quick_answers: list[str] | None = None,
                end_in_seconds: int = 90, appointment: dict[str, Any] | None = None,
                lang: str | None = "fr") -> dict[str, Any]:
    """LOAD_CHECKLIST. The end time is simulated for the demo (open question 3)."""
    effective_lang = (state.get("lang") if isinstance(state, dict) else None) if lang is None else lang
    effective_lang = (effective_lang or "").strip() or "fr"
    brief = _latest_brief(state)
    source = "brief"
    if not brief and quick_answers:
        brief = {"patient_words": [{"clinical_phrase": a, "member_said": a} for a in quick_answers if a.strip()],
                 "not_specified": []}
        source = "quick_questions"
    elif not brief and use_demo_brief:
        brief = DEMO_BRIEF_EN if str(effective_lang).lower().startswith("en") else DEMO_BRIEF
        source = "demo"
    checklist = load_checklist(brief, state, lang=effective_lang) if brief else []
    visit = {
        "id": f"dur_{uuid.uuid4().hex[:6]}",
        "lang": effective_lang,
        "state": "LOAD_CHECKLIST" if brief else "QUICK_QUESTIONS",
        "brief_source": source if brief else None,
        "checklist": checklist,
        "consent": {"doctor": False, "member": False},
        "spans": [],             # [{t, text, confidence}]
        "gaps": [],              # [{from, to, reason}]
        "signals": [],
        "sensitive_until": -1,   # seconds on the visit clock
        "contradictions": [],
        "member_points": [],
        "end_in_seconds": end_in_seconds,
        "end_check": {"shown_at": None, "answer": None, "next_ask_at": end_in_seconds},
        "elapsed": 0,
        "unconfirmed_listening": False,
        "appointment": appointment,
        "left_office": False,   # step 7: once she has left, points go to the doctor follow-up
        "created_at": _now_iso(),
    }
    return visit


def _save(visit: dict[str, Any]) -> dict[str, Any]:
    state = load_state()
    state["during"] = visit
    save_state(state)
    return visit


def get_visit() -> dict[str, Any] | None:
    return load_state().get("during")


def begin(use_demo_brief: bool = False, quick_answers: list[str] | None = None, end_in_seconds: int = 90,
          appointment: dict[str, Any] | None = None, lang: str | None = "fr") -> dict[str, Any]:
    return _save(start_visit(load_state(), use_demo_brief, quick_answers, end_in_seconds, appointment, lang))


def set_left_office(visit: dict[str, Any], left: bool = True) -> dict[str, Any]:
    visit["left_office"] = left
    return visit


def set_lang(visit: dict[str, Any], lang: str) -> dict[str, Any]:
    """Update visit language and refresh untouched demo/slot checklist items before listening starts."""
    visit["lang"] = (lang or "").strip() or "en-US"
    if visit.get("spans") == [] and visit.get("state") in ("LOAD_CHECKLIST", "CONSENT_GIVEN"):
        if visit.get("brief_source") == "demo":
            demo_brief = DEMO_BRIEF_EN if _is_en(visit) else DEMO_BRIEF
            preserved = [
                i for i in visit.get("checklist", [])
                if i.get("source") not in ("patient_words", "not_specified")
            ]
            visit["checklist"] = load_checklist(demo_brief, lang=visit["lang"]) + preserved
        slot_map = dict(_slot_questions(visit["lang"]))
        reverse_map: dict[str, str] | None = None
        for item in visit.get("checklist", []):
            if item.get("source") != "slot":
                continue
            key = item.get("slot_key")
            if not key:
                if reverse_map is None:
                    reverse_map = {q: k for k, q in _slot_questions("en") + _slot_questions("fr")}
                key = reverse_map.get(item.get("text", ""))
                if key:
                    item["slot_key"] = key
            if key and key in slot_map:
                item["text"] = slot_map[key]
                item["restricted"] = is_restricted(item["text"])
    return visit


def finish_quick_questions(visit: dict[str, Any], answers: list[str],
                           important: list[bool] | None = None) -> dict[str, Any]:
    """3-step form. `important[i]` marks an answer the member flagged ("must say")."""
    flags = list(important or []) + [False] * len(answers)
    items = [_make_item(a.strip(), "patient_words", _priority(a, flags[i]), marked_important=flags[i])
             for i, a in enumerate(answers) if a.strip()]
    visit["checklist"], visit["brief_source"], visit["state"] = items, "quick_questions", "LOAD_CHECKLIST"
    return visit


# ============================================================================
# State transitions
# ============================================================================
def give_consent(visit: dict[str, Any], doctor: bool, member: bool, mic_available: bool = True) -> dict[str, Any]:
    visit["consent"] = {"doctor": doctor, "member": member}
    visit["state"] = "CONSENT_GIVEN" if (doctor and member and mic_available) else "NO_AUDIO"
    return visit


def press_start(visit: dict[str, Any]) -> dict[str, Any]:
    """D1 / T1: listening starts only with consent and her explicit start."""
    c = visit["consent"]
    if not (c["doctor"] and c["member"]):
        raise PermissionError("Listening needs the consent of the doctor and of the member.")
    visit["state"] = "LISTEN"
    return visit


def resume(visit: dict[str, Any], t: int | None = None) -> dict[str, Any]:
    if visit["state"] in ("PAUSED", "END_CHECK"):
        # Close the gap left open by a pause (the clock kept running while paused).
        for g in visit["gaps"]:
            if g["to"] == "?" and t is not None:
                g["to"] = _mmss(t)
        visit["state"] = "LISTEN"
    return visit


# ============================================================================
# MATCH (D4, D6, D9-adjacent): statuses need a verbatim quote
# ============================================================================
def match_span(visit: dict[str, Any], span: str, t: int, confidence: float = 0.9) -> dict[str, Any]:
    if visit["state"] not in ("LISTEN", "END_CHECK"):
        raise PermissionError("Not listening.")
    span = (span or "").strip()
    if not span:
        return {"updates": [], "signal": None}

    visit["elapsed"] = max(visit["elapsed"], t)
    visit["spans"].append({"t": t, "text": span, "confidence": confidence})

    # D6: a sensitive topic silences signals for 60 s.
    if SENSITIVE_RE.search(span):
        visit["sensitive_until"] = t + SENSITIVE_SILENCE_SECONDS

    sentences = _sentences(span) or [span]
    updates = []
    for item in visit["checklist"]:
        if item["status"] in ("covered", "covered_by_member"):
            continue
        kws = _item_keywords(item)
        if not kws:
            continue
        best: tuple[int, str] = (0, "")
        for s in sentences:
            hit = _hits(kws, s)
            if hit > best[0]:
                best = (hit, s)
        hits, quote = best
        needed = max(1, min(2, len(kws) // 2))
        if hits >= needed and quote and confidence >= 0.5:
            status = "covered" if hits >= needed + 1 or len(kws) <= 2 else "partial"
            # D4: covered/partial require a verbatim quote taken from the transcript.
            if quote in span:
                if item["status"] != status:
                    item.update(status=status, quote=quote)
                    updates.append({"item_id": item["id"], "status": status, "quote": quote})
        # E8: the live transcript wins over the brief; note it for the recap.
    # Items still open after enough transcript become not_raised.
    total_words = sum(len(s["text"].split()) for s in visit["spans"])
    if total_words >= MIN_WORDS_BEFORE_NOT_RAISED:
        for item in visit["checklist"]:
            if item["status"] == "open":
                item["status"] = "not_raised"
                updates.append({"item_id": item["id"], "status": "not_raised", "quote": None})

    # Items that fell under the sensitive silence are deferred to the recap.
    if t < visit["sensitive_until"]:
        for item in visit["checklist"]:
            if item["status"] == "not_raised":
                item["deferred"] = True

    signal = _maybe_raise_signal(visit, t, confidence)
    return {"updates": updates, "signal": signal}


def _maybe_raise_signal(visit: dict[str, Any], t: int, confidence: float) -> dict[str, Any] | None:
    for item in visit["checklist"]:
        if item["priority"] == "high" and item["status"] == "not_raised":
            res = raise_signal(visit, item["id"], t, confidence)
            if res["status"] == "shown":
                return res
            if res["blocked_reason"] == "already_one_signal":
                return None
    return None


def raise_signal(visit: dict[str, Any], item_id: str, t: int, confidence: float = 0.9) -> dict[str, Any]:
    """The code refuses unless every gate is true (spec TOOL raise_signal)."""
    item = next((i for i in visit["checklist"] if i["id"] == item_id), None)
    if item is None:
        return {"status": "blocked", "blocked_reason": "unknown_item"}
    if visit["state"] != "LISTEN":
        return {"status": "blocked", "blocked_reason": "not_listening"}
    if len(visit["signals"]) >= 1:                              # D2
        item["deferred"] = True
        return {"status": "blocked", "blocked_reason": "already_one_signal"}
    if item["priority"] != "high":
        return {"status": "blocked", "blocked_reason": "not_priority"}
    if item["status"] != "not_raised":
        return {"status": "blocked", "blocked_reason": "not_uncovered"}
    if confidence < SIGNAL_CONFIDENCE_THRESHOLD:                # E6
        return {"status": "blocked", "blocked_reason": "low_confidence"}
    if t < visit["sensitive_until"]:                            # D6
        item["deferred"] = True
        return {"status": "blocked", "blocked_reason": "sensitive_topic"}
    if item["restricted"] or is_restricted(item["text"]):       # D5
        item["deferred"] = True
        return {"status": "blocked", "blocked_reason": "drug_dose_or_lab"}
    # Allowed forms only (system prompt rule 3). No advice, no new topic.
    text = f"Remember to mention: \"{item['text']}\"." if _is_en(visit) else f"Pense à mentionner : « {item['text']} »."
    signal = {"item_id": item_id, "text": text, "t": t, "shown_at": _now_iso()}
    visit["signals"].append(signal)
    return {"status": "shown", "blocked_reason": None, "signal": signal}


def mark_covered_by_member(visit: dict[str, Any], item_id: str) -> dict[str, Any]:
    for item in visit["checklist"]:
        if item["id"] == item_id:
            item["status"] = "covered_by_member"
            return item
    raise KeyError(item_id)


def add_member_point(visit: dict[str, Any], text: str) -> dict[str, Any]:
    """E19/E21: queued for the After follow-up to the doctor, never for the room."""
    item = _make_item(text.strip(), "member_added", "normal")
    visit["checklist"].append(item)
    visit["member_points"].append({"item_id": item["id"], "text": item["text"], "queued_for_followup": True})
    return {"item_id": item["id"], "status": "open", "queued_for_followup": True}


# ============================================================================
# Interruptions (D10) and the end of the visit (D13)
# ============================================================================
def record_gap(visit: dict[str, Any], start: int, end: int, reason: str = "listening_interrupted") -> dict[str, Any]:
    if end > start:
        visit["gaps"].append({"from": _mmss(start), "to": _mmss(end), "reason": reason})
    return visit


def end_check(visit: dict[str, Any], t: int, pressed_terminer: bool = False) -> dict[str, Any]:
    """Tick from the client. Decides whether the silent end modal must show."""
    visit["elapsed"] = max(visit["elapsed"], t)
    ec = visit["end_check"]
    if pressed_terminer or visit["state"] in ("END_VISIT", "RECAP", "ASK_MO", "HANDOFF_AFTER"):
        return {"show_modal": False, "state": visit["state"]}              # T18 / E25
    if visit["state"] == "LISTEN" and t >= ec["next_ask_at"]:               # T15
        visit["state"] = "END_CHECK"
        ec["shown_at"] = t
        ec["answer"] = None
    if visit["state"] == "END_CHECK" and ec["shown_at"] is not None \
            and t - ec["shown_at"] >= END_MODAL_NO_ANSWER_SECONDS:         # T17
        visit["state"] = "PAUSED"
        visit["gaps"].append({"from": _mmss(t), "to": "?", "reason": "paused_no_answer"})
        ec["answer"] = "no_answer"
    return {"show_modal": visit["state"] == "END_CHECK", "state": visit["state"]}


def confirm_end_of_visit(visit: dict[str, Any], answer: str, t: int) -> dict[str, Any]:
    ec = visit["end_check"]
    if answer == "finished":
        ec["answer"] = "finished"
        return finish_listening(visit)
    ec["answer"] = "ongoing"                                                # T16
    ec["next_ask_at"] = t + END_MODAL_REASK_SECONDS
    ec["shown_at"] = None
    visit["state"] = "LISTEN"
    return visit


def finish_listening(visit: dict[str, Any]) -> dict[str, Any]:
    """END_VISIT -> RECAP (E14: recap from what was captured)."""
    visit["state"] = "RECAP"
    return visit


def go_no_audio_recap(visit: dict[str, Any], dictated_points: list[str]) -> dict[str, Any]:
    """E3: she dictates what she wanted to cover; Mo only structures it."""
    for p in dictated_points:
        if p.strip():
            add_member_point(visit, p)
    visit["state"] = "RECAP"
    return visit


def _mmss(seconds: int) -> str:
    return f"{int(seconds) // 60:02d}:{int(seconds) % 60:02d}"


# ============================================================================
# RECAP and ASK_MO (D8, D11)
# ============================================================================
def transcript_text(visit: dict[str, Any]) -> str:
    return " ".join(s["text"] for s in visit["spans"])


def recap(visit: dict[str, Any]) -> dict[str, Any]:
    left = [i for i in visit["checklist"] if i["status"] in ("open", "not_raised", "partial")]
    left.sort(key=lambda i: (i["priority"] != "high", not i["deferred"]))
    return {"uncovered": [_public(i) for i in left[:MAX_ITEMS_IN_ANSWER]], "uncovered_total": len(left)}


def _public(item: dict[str, Any]) -> dict[str, Any]:
    return {k: item[k] for k in ("id", "text", "source", "priority", "status", "quote")}


def answer_forgotten_check(visit: dict[str, Any]) -> dict[str, Any]:
    """Three allowed sources, at most 3 items, then what could not be verified."""
    en = _is_en(visit)
    items: list[dict[str, Any]] = []
    for i in visit["checklist"]:
        if i["status"] in ("open", "not_raised", "partial") and i["source"] != "slot":
            part_txt = f" · partial: \"{i['quote']}\"" if en else f" · partiel : « {i['quote']} »"
            items.append({"text": i["text"], "source": "checklist", "origin": i["source"],
                          "evidence": f"checklist:{i['id']}" + (part_txt if i["quote"] else "")})
    # (b) a question asked and not answered in the transcript.
    sentences = [s for sp in visit["spans"] for s in _sentences(sp["text"])]
    for idx, s in enumerate(sentences):
        if s.endswith("?"):
            following = " ".join(sentences[idx + 1: idx + 3])
            if len(following.split()) < 3:
                unans = " (question asked, no answer heard)" if en else " (question posée, pas de réponse entendue)"
                items.append({"text": s.rstrip("?") + unans,
                              "source": "unanswered_question", "evidence": f"\"{s}\"" if en else f"« {s} »"})
    # (c) a history field that is still empty.
    for i in visit["checklist"]:
        if i["source"] == "slot" and i["status"] in ("open", "not_raised"):
            items.append({"text": i["text"], "source": "empty_slot", "evidence": f"checklist:{i['id']}"})
    items = items[:MAX_ITEMS_IN_ANSWER]

    gaps = list(visit["gaps"])
    if en:
        limits = ["I only hear a single microphone and cannot separate speakers, so I can't tell who spoke."]
        if not visit["spans"]:
            limits.append("I do not have a transcript of the consultation.")
        if any(s["confidence"] < SIGNAL_CONFIDENCE_THRESHOLD for s in visit["spans"]):
            limits.append("Some parts were hard to hear and are marked \"to verify\".")
        if visit["consent"] and not (visit["consent"]["doctor"] and visit["consent"]["member"]):
            limits.append("Without live listening, these items only come from what you entered.")
        limits.append("Medications, doses, and lab values are not checked here.")
    else:
        limits = ["Je n'entends qu'un micro, sans séparer les voix : je ne peux pas dire qui a parlé."]
        if not visit["spans"]:
            limits.append("Je n'ai pas de transcription de la consultation.")
        if any(s["confidence"] < SIGNAL_CONFIDENCE_THRESHOLD for s in visit["spans"]):
            limits.append("Certains passages étaient peu audibles : marqués « à vérifier ».")
        if visit["consent"] and not (visit["consent"]["doctor"] and visit["consent"]["member"]):
            limits.append("Sans écoute, ces points viennent uniquement de ce que tu m'as dicté.")
        limits.append("Les médicaments, doses et valeurs d'analyses ne sont pas vérifiés ici.")
    # D8: never claim full coverage.
    return {"items": items, "gaps": gaps, "limits": limits, "listened": bool(visit["spans"]),
            "can_still_say": not visit.get("left_office", False)}


def route_question(visit: dict[str, Any], message: str, t: int = 0) -> dict[str, Any]:
    """ASK_MO router. Returns a structured reply the UI renders as Mo bubbles.

    The post-visit conversation is NOT added to the visit transcript (D9)."""
    en = _is_en(visit)
    msg = (message or "").strip()
    if RED_FLAG_RE.search(msg):                                         # D11 + escalate
        state = load_state()
        item = {
            "id": uuid.uuid4().hex[:8],
            "urgency": "same_day_doctor",
            "longitudinal_brief": f"During the appointment, the member described: \"{msg}\"." if en else f"Pendant le rendez-vous, la membre a décrit : « {msg} ».",
            "relevant_memory_ids": [],
            "recommended_next_step": "Tell the doctor right now before leaving. If it gets worse, call 15 / 112." if en else "En parler au médecin maintenant, avant de partir. Si ça s'aggrave, appeler le 15.",
            "patient_words": [{"clinical_phrase": msg, "member_said": msg}],
            "not_specified": [],
            "session_date": "visit",
            "source_session": None,
            "created_at": _now_iso(),
        }
        state.setdefault("escalations", []).insert(0, item)
        save_state(state)
        return {
            "kind": "escalation",
            "messages": [
                "What you're describing needs the doctor's attention right away — tell them before you leave.",
                "If it gets worse or you're unsure, call emergency services (15 / 112).",
            ] if en else [
                "Ce que tu décris mérite l'avis du médecin tout de suite : dis-le-lui avant de partir.",
                "Si ça s'aggrave ou que tu as un doute, appelle le 15.",
            ],
        }
    if MEDICAL_QUESTION_RE.search(msg):                                 # D11
        if visit.get("left_office"):
            add_member_point(visit, msg)
            return {
                "kind": "refusal",
                "messages": [
                    "I can't answer medical questions. I've added it to your follow-up notes for the doctor."
                    if en else
                    "Je ne peux pas répondre à ça. Je l'ajoute aux questions de ton suivi pour le médecin."
                ],
            }
        return {
            "kind": "refusal",
            "messages": [
                "I can't answer medical questions. Ask the doctor before you leave, or I can add it to your follow-up note."
                if en else
                "Je ne peux pas répondre à ça. Pose la question au médecin avant de partir, ou je l'ajoute à ton message de suivi."
            ],
        }
    # Spoken, so no buttons: everything below is recognised from what she says.
    if LEFT_OFFICE_RE.search(msg):                                      # E21
        visit["left_office"] = True
        visit["awaiting"] = None
        return {
            "kind": "left_office",
            "messages": [
                "Got it. Anything you tell me now will go into your follow-up note for the doctor."
                if en else
                "D'accord. Ce que tu me dis maintenant ira dans ton message de suivi pour le médecin."
            ],
        }
    awaiting = visit.get("awaiting")
    if awaiting == "covered_item":                                      # answer to "which point?"
        visit["awaiting"] = None
        item = _match_open_item(visit, msg)
        if item:
            mark_covered_by_member(visit, item["id"])
            return {
                "kind": "covered",
                "messages": [
                    f"Noted: \"{item['text']}\" is marked as covered."
                    if en else
                    f"Noté : « {item['text']} » est marqué comme abordé."
                ],
            }
        return {
            "kind": "clarify",
            "messages": [
                "I couldn't find that item on your checklist. Nothing changed."
                if en else
                "Je n'ai pas retrouvé ce point dans ta liste. Rien n'a changé."
            ],
        }
    if awaiting == "add_point":                                         # answer to "what did you forget?"
        visit["awaiting"] = None
        return _point_added(visit, msg)
    if COVERED_RE.search(msg):                                          # E20: "he mentioned it" / "il en a parlé"
        item = _match_open_item(visit, COVERED_RE.sub(" ", msg))
        if item:
            mark_covered_by_member(visit, item["id"])
            return {
                "kind": "covered",
                "messages": [
                    f"Noted: \"{item['text']}\" is marked as covered."
                    if en else
                    f"Noté : « {item['text']} » est marqué comme abordé."
                ],
            }
        open_items = [i for i in visit["checklist"] if i["status"] in ("open", "not_raised", "partial")]
        if open_items:
            visit["awaiting"] = "covered_item"
            names = ", ".join(f"\"{i['text']}\"" if en else f"« {i['text']} »" for i in open_items[:MAX_ITEMS_IN_ANSWER])
            return {
                "kind": "clarify",
                "messages": [
                    f"Which item are you referring to? {names}?"
                    if en else
                    f"De quel point parles-tu ? {names} ?"
                ],
            }
        return {
            "kind": "clarify",
            "messages": [
                "All items on your checklist are already marked as covered."
                if en else
                "Tous les points de ta liste sont déjà marqués comme abordés."
            ],
        }
    is_question = msg.rstrip().endswith("?") or re.search(r"\b(est-ce que|ai-je|did i|have i|do i)\b", msg, re.IGNORECASE)
    if VAGUE_FORGOT_RE.search(msg) and not is_question:                 # E22: one clarifying question
        visit["awaiting"] = "add_point"
        return {
            "kind": "clarify",
            "messages": [
                "What did you forget? Tell me and I'll keep it for you."
                if en else
                "Qu'est-ce que tu as oublié ? Dis-le-moi, je le garde pour toi."
            ],
        }
    if FORGOT_CHECK_RE.search(msg):                                     # "did I forget anything?"
        return {"kind": "forgotten_check", "answer": answer_forgotten_check(visit)}
    if len(msg.split()) <= 2:                                           # E22
        return {
            "kind": "clarify",
            "messages": [
                "Could you clarify what you'd like me to check?"
                if en else
                "Tu peux préciser ce que tu veux vérifier ?"
            ],
        }
    return _point_added(visit, msg)                                     # E19: anything else is a point to add


LEFT_OFFICE_RE = re.compile(
    r"(j'ai quitté|j’ai quitté|je suis sortie?|je suis partie?|je suis dehors|plus dans le cabinet|"
    r"i left|i'?ve left|left the office|out of the office)",
    re.IGNORECASE,
)
COVERED_RE = re.compile(
    r"\b(il|elle|le médecin|la médecin|le docteur|he|she|they|the doctor) (en )?(a |m'a |did |has |already )?(déjà |already )?"
    r"(parlé|abordé|demandé|répondu|talked|mentioned|asked|covered)\w*( de| du| des| d'| about)?",
    re.IGNORECASE,
)
VAGUE_FORGOT_RE = re.compile(
    r"\bj'?\s?ai oublié (un truc|quelque chose|un point|de dire)|i forgot (something|a thing|a point|to)",
    re.IGNORECASE,
)
FORGOT_CHECK_RE = re.compile(r"(oubli|forget|forgot|manqu|miss|missed)", re.IGNORECASE)


def _match_open_item(visit: dict[str, Any], text: str) -> dict[str, Any] | None:
    best, best_hits = None, 0
    for item in visit["checklist"]:
        if item["status"] not in ("open", "not_raised", "partial"):
            continue
        hits = _hits(_item_keywords(item), text)
        if hits > best_hits:
            best, best_hits = item, hits
    return best


def _point_added(visit: dict[str, Any], msg: str) -> dict[str, Any]:
    en = _is_en(visit)
    res = add_member_point(visit, msg)
    if visit.get("left_office"):
        text = "Noted. Since you've left the office, I've added this to your follow-up note for the doctor." if en else "C'est noté. Tu as quitté le cabinet : je l'ajoute à ton message de suivi pour le médecin."
    else:
        text = "Noted. You can still bring it up before you leave, and I've also added it to your follow-up." if en else "C'est noté. Tu peux encore le dire au médecin avant de partir. Je l'ajoute aussi à ton suivi."
    return {"kind": "point_added", "messages": [text], "item": res}


# ============================================================================
# Hand-off to After
# ============================================================================
def handoff_payload(visit: dict[str, Any]) -> dict[str, Any]:
    visit["state"] = "HANDOFF_AFTER"
    return {
        "transcript": transcript_text(visit),   # visit only, never the post-visit chat (D9)
        "followup_points": visit["member_points"],
        "uncovered": recap(visit)["uncovered"],
    }
