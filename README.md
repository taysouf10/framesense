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
| VOL-01 | Product hidden in a pocket, clothing or personal bag | every person in the shelf zone is shown to Qwen3-VL as short back-to-back clips; **human review mandatory** |
| SEC-01 | A person falls | pose estimation for 2 s, confirmed by Qwen-VL when available |
| RAY-01 | Empty product slot for 60 s | zone compared with a "full shelf" reference image, confirmed by Qwen-VL when available |

All thresholds are editable. Rules can also be written in plain language ("Create from an instruction"):
the model proposes a JSON rule, the platform checks it can execute it, you confirm.

## Two ways of analysing

| | Uploaded video (scan) | Live camera (RTSP) |
|---|---|---|
| Finding people | on every frame, on the Modal GPU (`detect` service); on this machine if that service is not there | on the latest frame, about `FS_ANALYSIS_FPS` per second, on this machine |
| Shoplifting check | each person, the whole time they are in view: a clip of 8 images every 2 s of video, plus a last clip when they leave | each person in view every 2 s, on their last 3 s |
| Model slower than the video | the scan waits, nothing is skipped | the check is skipped (and counted), the stream goes on |
| End | summary: time taken, frames checked, clips examined, alerts | runs until stopped |

How a scan runs when the GPU services are connected:

1. The model server is woken and, at the same moment, the video is sent to the detection service.
2. The detection GPU reads every frame and returns who is where (`backend/app/detect_service.py`).
3. The application replays the file with those results: every frame goes through the rules, ten
   frames per second of video are kept as pictures for the model, the extracts and the screen.
4. Each person's clips go to the model, up to `FS_AI_PARALLEL` at once.

In both modes there is no minimum presence time, and a person who triggered an alert is not
examined again.

## Architecture

```
 cameras (RTSP) / MP4 uploads
          │
 ┌────────▼──────────────────────────────── one machine ──────────────┐
 │ backend (FastAPI)                                                  │
 │   ingestion   OpenCV/FFmpeg, reconnection, latest-frame grabbing   │
 │   vision      YOLO11 detector + ByteTrack, zones, pose for falls   │
 │   rules       JSON rules: counting, conditions, durations          │
 │   AI gateway  OpenAI-compatible client, strict JSON answers ───────┼──► Qwen3-VL 8B: Ollama on the
 │   events      dedup, snapshot + H.264 extract, SQLite, WebSocket   │    same machine, or your Modal GPU
 │ frontend (React + Material UI)                                     │
 └────────────────────────────────────────────────────────────────────┘
```

Everything runs on one machine that can reach the cameras. Detection and tracking use its GPU
when it has one (NVIDIA or Apple Silicon). The multimodal model is the same Qwen3-VL 8B in both
set-ups: served by Ollama on the machine itself, so no image leaves it, or by vLLM on a Modal GPU
that you own, starts on demand and handles more requests at once. Cameras never have to be exposed
to the internet.

## Run it

### On a Mac with Apple Silicon (everything local)

Needs [Homebrew](https://brew.sh) and about 12 GB of free disk. Sized for 24 GB of memory.

```bash
git clone https://github.com/taysouf10/framesense.git && cd framesense
./scripts/mac-setup.sh        # once: tools, the AI model (about 6 GB), Python environment, interface
./scripts/mac-run.sh          # every time: starts Ollama and FrameSense, opens http://localhost:8000
```

It runs natively, not in Docker: a container on macOS cannot use the Apple GPU. Settings are in
`backend/.env`. If the Ollama app is already running it may answer one request at a time; quit it
from the menu bar and let `mac-run.sh` start Ollama with `FS_AI_PARALLEL` requests at once.

### With Docker (Linux, NVIDIA or CPU)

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

### Qwen3-VL on Modal (your own cloud GPU, asleep until called)

```bash
./scripts/modal-deploy.sh
```

One command from a Mac or Linux terminal: it installs the Modal tool, signs you in (a browser
window opens the first time), creates the access key, deploys `gpu/qwen_vlm.py` and prints the
three values to paste in the **GPU** page (address, model `qwen-vl`, key). It deploys two services:
the model (`serve`) and the people detector (`detect`), which FrameSense finds by itself from the
model's address.

The GPU costs nothing while asleep. It starts on the first call, stops after five minutes without
requests, and never runs more than one machine. The model is Qwen3-VL 30B on an 80 GB GPU: the
8B model is cheaper to run but missed most concealment gestures on real store footage. In FrameSense:

- **Wake GPU** (GPU page) starts it and shows the steps: wake-up call sent, GPU started and
  model loaded, test image analysed. "Ready" means a real request with an image has just been
  answered. A wake-up takes a few minutes; the very first one also downloads the model.
- **Start the scan** on a video does the same by itself when the GPU is asleep: the card shows
  "Waking the GPU", and the scan begins when the test has passed. If the GPU falls asleep or is
  restarted in the middle of a long video, the scan wakes it again and carries on.
- The chip at the top right shows the state at all times: asleep, waking up, ready.

Set `FS_AI_PARALLEL` to 16 with this server (it batches requests). Without any AI engine
the four non-theft cases still work (SEC-01 and RAY-01 alert without AI confirmation); VOL-01 does
not run, because it never alerts without the model.

Any other OpenAI-compatible endpoint works the same way.

## Using the interface

1. **Cameras** — add an RTSP address (with a connection test) or upload a recording.
   A recording waits for you: nothing is analysed until you press **Start the scan**.
2. **Zones** — click on the image to draw each zone (queue, cashier position, shelf slot…).
   For RAY-01, press "Capture the reference" while the shelf is full.
3. **Rules** — "Activate a use case", pick the zones and thresholds, check, confirm.
4. **Dashboard** — press **Start the scan** on a recording; annotated video, progress, counts per zone,
   alerts and AI checks as they happen. "Scan again" restarts it from its first frame.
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
| 4 | branch `release/v4` | Local AI model (Qwen3-VL 8B with Ollama on a Mac, or on Modal) instead of a hosted provider. Uploaded videos are scanned frame by frame at full speed with every moment of every person examined; live cameras are checked every 2 s. No minimum presence time. Parallel AI requests. Apple GPU support. On-demand GPU: "Wake GPU" with a readiness test, scans wake it by themselves. |
| 5 | branch `release/v5` | Shoplifting recall: the model is asked whether concealment is *likely* (pocket, under clothing, own bag) instead of clearly visible, alerts from 50% confidence, a clip every 2 s with 8 images, each person cut out of the full-size frame and enlarged when small. A video cannot be scanned without a rule; one-click "Scan for shoplifting". Expect more alerts to review, including false ones. |
| 6 | branch `release/v6` | Uploaded videos: people are found on every frame by a detection service on the Modal GPU, started together with the model; the application replays the video with those results, far faster than the video plays. New interface: one page per video with the scan steps, a timeline of what the AI examined and the alerts to review. A rescan replaces the previous results; deleting a video deletes its alerts and files. One-time data reset with `FS_RESET_TOKEN`. |
| 7 | branch `release/v7` | Cost. Each scan shows what it cost (GPU time, tokens, pay-per-use equivalent). Clips of a person already flagged are no longer sent. Two cost settings in the GPU page, off by default and measured on every scan before you switch them on: skip people who only walk past, look for people 10 times per second instead of on every frame. The detector sleeps after 2 minutes. `./scripts/modal-deploy.sh --economy` deploys the 8-bit copy of the model on a cheaper GPU. |

Rules created from a use case keep their zones and thresholds in the database, but their name, alert
text, the question asked to the AI model and its pacing come from the running code. Nothing in the database changes
between versions, so going back is only a matter of deploying the older branch: on Railway,
redeploy the service from the last commit of `release/v1` (or roll back to its deployment).
The version in use is shown at the bottom of the **GPU** page.

## Known limits of this POC

- Access control is a single shared password (`FS_PASSWORD`), off by default. Keycloak is in the target architecture, not the POC.
- Fall detection is a posture heuristic; RAY-01 is a visual difference against a reference.
  Both are meant to be measured on real footage, then tuned or replaced.
- Recall cannot be measured from the alert list alone: the benchmark needs annotated videos.
- Version 4 on macOS (Apple GPU, Ollama) and the Modal script were written without access to a Mac or a Modal
  account: the scan logic is tested with a stand-in model, the real model speed and accuracy are still to be measured.
- On a host without a GPU a full-frame scan is slow; set `FS_SCAN_FPS` (for example 6) to scan fewer frames.
- SQLite and local files, one process: sized for 1–2 cameras, as in the POC plan.
