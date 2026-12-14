# FrameSense — POC

Intelligent video analysis for retail. Live cameras (RTSP) or recorded videos go in;
alerts with a snapshot, a video extract and, where relevant, an explanation from a
multimodal model come out.

This POC covers the six use cases of the POC scope:

| Case | What triggers it | How |
|---|---|---|
| CAI-01 | Customer at an open till with no cashier for 30 s | detection + zones + timer |
| CAI-02 | More than 5 customers in a queue for 20 s | detection + zones + timer |
| CAI-03 | A customer waits more than 5 min | tracking + dwell time |
| VOL-01 | Product put in a pocket or personal bag | presence in shelf zone, then Qwen-VL on a 6-frame sequence; **human review mandatory** |
| SEC-01 | A person falls | pose estimation for 2 s, confirmed by Qwen-VL when available |
| RAY-01 | Empty product slot for 60 s | zone compared with a "full shelf" reference image, confirmed by Qwen-VL when available |

All thresholds are editable. Rules can also be written in plain French ("Créer par consigne"):
the model proposes a JSON rule, the platform checks it can execute it, you confirm.

## Architecture

```
 cameras (RTSP) / MP4 uploads
          │
 ┌────────▼──────────────────────────── Docker Compose (one machine) ─┐
 │ backend (FastAPI)                                                  │
 │   ingestion   OpenCV/FFmpeg, reconnection, latest-frame grabbing   │
 │   vision      YOLO11 detector + ByteTrack, zones, pose for falls   │
 │   rules       JSON rules: counting, conditions, durations          │
 │   AI gateway  OpenAI-compatible client, strict JSON answers ───────┼──► Qwen-VL on a
 │   events      dedup, snapshot + H.264 extract, SQLite, WebSocket   │    serverless GPU (Modal)
 │ frontend (React + Material UI, served by nginx)                    │
 └────────────────────────────────────────────────────────────────────┘
```

The Compose stack runs on any machine that can reach the cameras (a PC in the store,
a laptop, a server). Detection and tracking run there, on CPU or on a local GPU.
Only the multimodal model needs a large GPU, and it is called on demand with a handful
of frames, so it lives on Modal and costs nothing while idle. Cameras never have to be
exposed to the internet.

## Run it

```bash
cp .env.example .env            # optional
docker compose up -d --build
# open http://localhost:8080
```

With an NVIDIA GPU on the host (faster detection, more cameras):

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```

### Single container on a cloud host (Railway and similar)

The root `Dockerfile` builds one image with the interface and the backend. Mount a volume
at `/data` and set `FS_PASSWORD`: the interface then asks for that password. Always set it
when the URL is public. A cloud host only sees cameras that are reachable from the internet,
so this mode is mainly for uploaded recordings.

For a demo instance that should cost nothing between demos, set `FS_IDLE_PAUSE_MIN=3`: all
analysis stops three minutes after the last interface is closed and resumes when one is opened.
A paused instance sends nothing out, so hosts that sleep idle containers (Railway "serverless")
can put it to sleep; the first page load after a sleep takes a few seconds. Leave it at `0`
for a real deployment that must watch cameras around the clock.

### Qwen-VL on Modal

```bash
pip install modal && modal setup
modal secret create framesense-vlm VLM_API_KEY=<long-random-key>
modal deploy gpu/qwen_vlm.py
```

Paste the printed URL followed by `/v1`, the model name `qwen-vl` and the key in the
**AI engine** tab, then press "Test the connection". The first call starts the GPU and
can take a few minutes; later calls take seconds. Without this step the four
non-theft cases still work (SEC-01 and RAY-01 alert without AI confirmation); VOL-01
stays inactive because it never alerts without the model.

Any other OpenAI-compatible endpoint works the same way (Ollama: `http://host:11434/v1`).

## Using the interface

1. **Cameras** — add an RTSP address (with a connection test) or upload a recording.
   A recording waits for you: nothing is analysed until you press **Start analysis**.
2. **Zones** — click on the image to draw each zone (queue, cashier position, shelf slot…).
   For RAY-01, press "Capture the reference" while the shelf is full.
3. **Rules** — "Activate a use case", pick the zones and thresholds, check, confirm.
4. **Dashboard** — press **Start analysis** on a recording; live annotated video, counts per zone,
   alerts and AI checks as they happen. A recording plays once; "Play again" restarts it from its first second.
5. **Alerts** — snapshot, video extract, measurements, AI explanation; confirm or reject each
   alert. The table at the top gives precision per use case on the alerts you reviewed.

## Development

```bash
cd backend && pip install -r requirements.txt && uvicorn app.main:app --reload
cd frontend && npm install && npm run dev        # http://localhost:5173
cd backend && pytest                              # rule engine and AI gateway tests
```

Settings are environment variables prefixed `FS_` (see `.env.example` and `backend/app/config.py`).

## Versions and rollback

| Version | Where | What changed |
|---|---|---|
| 1 | branch `release/v1` | Baseline. Shoplifting check: each person every 6 s, one AI request at a time. |
| 2 | branch `release/v2` | Each person every 3 s, two AI requests at once, plastic bags and carrier bags count as personal bags. |
| 3 | branch `release/v3` | A person who triggered an alert is no longer examined, everyone else is (no pause after an alert). Uploaded videos wait for Start and play once. Interface, alerts and AI answers in English. |

Rules created from a use case keep their zones and thresholds in the database, but their name, alert
text, the question asked to the AI model and its pacing come from the running code. Nothing in the database changes
between versions, so going back is only a matter of deploying the older branch: on Railway,
redeploy the service from the last commit of `release/v1` (or roll back to its deployment).
The version in use is shown at the bottom of the **AI engine** tab.

## Known limits of this POC

- Access control is a single shared password (`FS_PASSWORD`), off by default. Keycloak is in the target architecture, not the POC.
- Fall detection is a posture heuristic; RAY-01 is a visual difference against a reference.
  Both are meant to be measured on real footage, then tuned or replaced.
- Recall cannot be measured from the alert list alone: the benchmark needs annotated videos.
- SQLite and local files, one process: sized for 1–2 cameras, as in the POC plan.
