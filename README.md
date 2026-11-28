# Mo — Alan Health Companion (AI Health Hack #2)

A minimalist, pull-based AI health companion built for **AI Health Hack #2 (Alan × Qovery × AWS)** with:

- **Longitudinal Memory & Judgment:** Remembers durable health context across dated sessions, resolves temporary issues over time, explicitly declines non-clinical noise, and escalates red flags to an Alan doctor with a structured pre-visit brief (never diagnosing).
- **Doctor's Visit Listening & Medical History Timeline:** Listens to appointments with consent, saves full transcripts & grounded summaries under the appointment date, and syncs key clinical updates to memory.
- **iPhone 16 Pro iOS Demo Shell:** Responsive titanium frame on desktop with reactive Dynamic Island, native full-bleed PWA on real phones.

## Stack
- Python FastAPI + official `anthropic` SDK (`claude-sonnet` / `claude-haiku` on Amazon Bedrock via the hackathon gateway)
- Deployed on AWS EKS via **Qovery** with per-PR preview environments
