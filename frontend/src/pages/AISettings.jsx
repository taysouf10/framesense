import React, { useEffect, useState } from 'react'
import {
  Alert as MuiAlert, Box, Button, Card, CardContent, Chip, FormControlLabel, LinearProgress, Stack, Step, StepLabel,
  Stepper, Switch, TextField, Typography,
} from '@mui/material'
import BoltIcon from '@mui/icons-material/Bolt'
import { api, ENGINE_COLOR, ENGINE_LABEL, fmtClock, minutes } from '../api'

const STEPS = ['Wake-up call sent', 'GPU started, model loaded', 'Test image analysed']
const ACTIVE_STEP = { off: 0, asleep: 0, failed: 0, waking: 1, testing: 2, ready: 3 }

function EngineCard({ live, notify }) {
  const engine = live.engine
  const [sending, setSending] = useState(false)
  const state = engine?.state || 'off'
  const working = state === 'waking' || state === 'testing'

  const wake = async () => {
    setSending(true)
    try { live.setEngine(await api.post('/ai/wake')) } catch (e) { notify(e.message, 'error') } finally { setSending(false) }
  }

  if (!engine) return null
  const idle = minutes(engine.idle_min)
  return (
    <Card variant="outlined">
      <CardContent>
        <Stack spacing={2}>
          <Stack direction="row" alignItems="center" spacing={1.5} flexWrap="wrap" useFlexGap>
            <Typography fontWeight={600}>Model server</Typography>
            <Chip size="small" color={ENGINE_COLOR[state]}
              label={working ? `${ENGINE_LABEL[state]} · ${fmtClock(engine.elapsed_s || 0)}` : ENGINE_LABEL[state]} />
            <Box flexGrow={1} />
            <Button variant="contained" size="large" startIcon={<BoltIcon />} onClick={wake}
              disabled={state === 'off' || working || sending}>
              {working ? 'Waking…' : state === 'ready' ? 'Test again' : 'Wake GPU'}
            </Button>
          </Stack>

          {state !== 'off' && (
            <Stepper activeStep={ACTIVE_STEP[state]} alternativeLabel>
              {STEPS.map((label) => <Step key={label}><StepLabel>{label}</StepLabel></Step>)}
            </Stepper>
          )}
          {working && <LinearProgress />}

          {state === 'off' && (
            <MuiAlert severity="info">Enter the address of the model server below and save: the GPU can then be woken from here.</MuiAlert>
          )}
          {state === 'asleep' && (
            <MuiAlert severity="info">
              The GPU sleeps when nobody has called it for {idle}, and costs nothing meanwhile.
              Wake it before a demo{engine.local ? '' : ' (allow a few minutes)'}, or simply start a scan: the scan wakes it and waits for it.
            </MuiAlert>
          )}
          {state === 'waking' && (
            <MuiAlert severity="info">
              {engine.local
                ? 'Loading the model.'
                : 'The GPU is starting and loading the model. This usually takes a few minutes; you can leave this page, it carries on.'}
            </MuiAlert>
          )}
          {state === 'testing' && <MuiAlert severity="info">The model is loaded. A test image is being analysed.</MuiAlert>}
          {state === 'ready' && (
            <MuiAlert severity={engine.warning ? 'warning' : 'success'}>
              {engine.latency_s != null
                ? `Ready to analyse videos. Test image analysed in ${engine.latency_s} s.`
                : 'Ready to analyse videos: the model answered recently.'}
              {' '}It goes back to sleep after {idle} without requests.
              {engine.warning ? ` ${engine.warning}` : ''}
            </MuiAlert>
          )}
          {state === 'failed' && <MuiAlert severity="error">{engine.message}</MuiAlert>}
        </Stack>
      </CardContent>
    </Card>
  )
}

function CostCard({ notify }) {
  const [tuning, setTuning] = useState(null)
  useEffect(() => { api.get('/tuning').then(setTuning).catch(() => {}) }, [])
  if (!tuning) return null
  const change = async (patch) => {
    try { setTuning(await api.put('/tuning', patch)); notify('Saved. It applies to the next scan.') } catch (e) { notify(e.message, 'error') }
  }
  return (
    <Card variant="outlined">
      <CardContent>
        <Stack spacing={2}>
          <Box>
            <Typography fontWeight={600}>Cost</Typography>
            <Typography variant="body2" color="text.secondary">
              Both settings are off by default. After each scan, the video's page says what it cost and what these
              settings would have saved and lost, so you can switch them on with evidence. Scan the same video
              before and after to compare.
            </Typography>
          </Box>
          <FormControlLabel sx={{ alignItems: 'flex-start', m: 0 }}
            control={<Switch checked={!!tuning.skip_walkers} onChange={(e) => change({ skip_walkers: e.target.checked })} />}
            label={(
              <Box>
                <Typography>Do not examine people who only walk past</Typography>
                <Typography variant="body2" color="text.secondary">
                  Someone who crosses the picture without stopping is not shown to the model. People who stand, bend
                  or reach at a shelf always are. This is the largest saving on ordinary store footage.
                </Typography>
              </Box>
            )} />
          <FormControlLabel sx={{ alignItems: 'flex-start', m: 0 }}
            control={<Switch checked={!!tuning.detect_fps} onChange={(e) => change({ detect_fps: e.target.checked ? 10 : 0 })} />}
            label={(
              <Box>
                <Typography>Look for people 10 times per second instead of on every frame</Typography>
                <Typography variant="body2" color="text.secondary">
                  About a third of the detection GPU's work on a 30 frames-per-second video. The model still receives
                  the same pictures. Worth it for long recordings; on a short video the difference is under a cent.
                </Typography>
              </Box>
            )} />
        </Stack>
      </CardContent>
    </Card>
  )
}

export default function AISettings({ notify, live }) {
  const [cfg, setCfg] = useState(null)
  const [key, setKey] = useState('')
  const [info, setInfo] = useState(null)

  useEffect(() => {
    api.get('/ai/config').then(setCfg).catch(() => {})
    api.get('/status').then(setInfo).catch(() => {})
    api.get('/ai/status').then(live.setEngine).catch(() => {})
  }, [])  // eslint-disable-line react-hooks/exhaustive-deps
  if (!cfg) return null

  const save = async () => {
    try {
      setCfg(await api.put('/ai/config', {
        base_url: cfg.base_url, model: cfg.model, enabled: cfg.enabled, api_key: key || null,
      }))
      setKey(''); notify('AI settings saved. Press "Wake GPU" to start and test it.')
      api.get('/ai/status').then(live.setEngine).catch(() => {})
    } catch (e) { notify(e.message, 'error') }
  }

  return (
    <Stack spacing={2} maxWidth={760}>
      <Box>
        <Typography variant="h4">GPU</Typography>
        <Typography color="text.secondary">
          The model that examines each person runs on your own cloud GPU. It sleeps when unused and costs nothing meanwhile.
        </Typography>
      </Box>
      <EngineCard live={live} notify={notify} />
      <Card variant="outlined">
        <CardContent>
          <Stack spacing={2}>
            <Typography fontWeight={600}>Connection</Typography>
            <Typography variant="body2" color="text.secondary">
              FrameSense asks a vision-language model (Qwen3-VL) through an OpenAI-compatible API. The model runs
              on your own cloud GPU with Modal, or on this machine with Ollama. Only short sequences of images
              are sent to it, and only when a rule asks for it.
            </Typography>
            <TextField label="API address" value={cfg.base_url} onChange={(e) => setCfg({ ...cfg, base_url: e.target.value })}
              placeholder="https://your-workspace--framesense-qwen-serve.modal.run/v1" fullWidth disabled={cfg.env_only}
              helperText="The address printed by Modal (the /v1 at the end is added for you), or http://localhost:11434/v1 for Ollama. Leave empty to switch the AI analysis off." />
            <TextField label="Model" value={cfg.model} disabled={cfg.env_only} onChange={(e) => setCfg({ ...cfg, model: e.target.value })}
              helperText="qwen-vl with Modal, qwen3-vl:8b-instruct with Ollama." />
            <TextField label="API key" type="password" value={key} onChange={(e) => setKey(e.target.value)}
              autoComplete="off" disabled={cfg.env_only}
              placeholder={cfg.has_api_key ? 'Leave empty to keep the current key' : 'No key saved'}
              helperText={cfg.has_api_key
                ? `A key is in use${cfg.key_hint ? ` (ends with "${cfg.key_hint}")` : ''}, ${cfg.key_source === 'interface' ? 'entered on this page' : 'set on the server'}.`
                : 'No key in use'} />
            {cfg.env_only && (
              <MuiAlert severity="info">These settings are fixed by the server configuration and cannot be changed here.</MuiAlert>
            )}
            <FormControlLabel label="AI analysis enabled" disabled={cfg.env_only}
              control={<Switch checked={cfg.enabled} onChange={(e) => setCfg({ ...cfg, enabled: e.target.checked })} />} />
            <Stack direction="row" spacing={1}>
              <Button variant="contained" onClick={save} disabled={cfg.env_only}>Save</Button>
            </Stack>
          </Stack>
        </CardContent>
      </Card>
      <CostCard notify={notify} />
      {info && (
        <Card variant="outlined">
          <CardContent>
            <Typography fontWeight={600} gutterBottom>Finding people</Typography>
            <Typography variant="body2" gutterBottom>
              {live.engine?.gpu_detection
                ? 'Uploaded videos: every frame is checked for people on the Modal GPU, next to the model. If that service is not deployed, this server does it instead, more slowly.'
                : 'Uploaded videos: people are found by this server. Connect the Modal GPU above to check every frame there, much faster.'}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              On this server: model {info.model} on {info.device === 'cpu' ? 'CPU' : `GPU (${info.device})`}, live cameras
              at {info.analysis_fps} frames per second, {info.ai_parallel} AI requests at the same time.
            </Typography>
            <Typography variant="body2" color="text.secondary" mt={1}>
              Application version: {info.version || '1'}
            </Typography>
          </CardContent>
        </Card>
      )}
    </Stack>
  )
}
