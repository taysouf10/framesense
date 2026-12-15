import React, { useEffect, useState } from 'react'
import {
  Alert as MuiAlert, Button, Card, CardContent, FormControlLabel, Stack, Switch, TextField, Typography,
} from '@mui/material'
import { api } from '../api'

export default function AISettings({ notify }) {
  const [cfg, setCfg] = useState(null)
  const [key, setKey] = useState('')
  const [test, setTest] = useState(null)
  const [busy, setBusy] = useState(false)
  const [info, setInfo] = useState(null)

  useEffect(() => {
    api.get('/ai/config').then(setCfg).catch(() => {})
    api.get('/status').then(setInfo).catch(() => {})
  }, [])
  if (!cfg) return null

  const save = async () => {
    try {
      setCfg(await api.put('/ai/config', {
        base_url: cfg.base_url, model: cfg.model, enabled: cfg.enabled, api_key: key || null,
      }))
      setKey(''); notify('AI settings saved')
    } catch (e) { notify(e.message, 'error') }
  }
  const runTest = async () => {
    setBusy(true); setTest(null)
    try { setTest(await api.post('/ai/test')) } catch (e) { setTest({ ok: false, detail: e.message }) } finally { setBusy(false) }
  }

  return (
    <Stack spacing={2} maxWidth={760}>
      <Typography variant="h6">Multimodal AI engine</Typography>
      <Card variant="outlined">
        <CardContent>
          <Stack spacing={2}>
            <Typography variant="body2" color="text.secondary">
              FrameSense asks a vision-language model (Qwen3-VL) through an OpenAI-compatible API. The model runs
              on this machine with Ollama, or on your own cloud GPU with Modal. Only short sequences of images
              are sent to it, and only when a rule asks for it.
            </Typography>
            <TextField label="API address" value={cfg.base_url} onChange={(e) => setCfg({ ...cfg, base_url: e.target.value })}
              placeholder="http://localhost:11434/v1" fullWidth disabled={cfg.env_only}
              helperText="Must end with /v1. Leave empty to switch the AI analysis off." />
            <TextField label="Model" value={cfg.model} disabled={cfg.env_only} onChange={(e) => setCfg({ ...cfg, model: e.target.value })} />
            <TextField label="API key" type="password" value={key} onChange={(e) => setKey(e.target.value)}
              autoComplete="off" disabled={cfg.env_only}
              placeholder={cfg.has_api_key ? 'Leave empty to keep the current key' : 'No key saved'}
              helperText={cfg.has_api_key
                ? `Key in use: ends with "${cfg.key_hint}" (${cfg.key_source === 'interface' ? 'entered on this page' : 'set on the server'})`
                : 'No key in use'} />
            {cfg.env_only && (
              <MuiAlert severity="info">These settings are fixed by the server configuration and cannot be changed here.</MuiAlert>
            )}
            <FormControlLabel label="AI analysis enabled" disabled={cfg.env_only}
              control={<Switch checked={cfg.enabled} onChange={(e) => setCfg({ ...cfg, enabled: e.target.checked })} />} />
            <Stack direction="row" spacing={1}>
              <Button variant="contained" onClick={save} disabled={cfg.env_only}>Save</Button>
              <Button onClick={runTest} disabled={busy || !cfg.configured}>{busy ? 'Testing…' : 'Test the connection'}</Button>
            </Stack>
            {busy && <MuiAlert severity="info">An on-demand GPU can take one to three minutes to start on the first call.</MuiAlert>}
            {test && (
              <MuiAlert severity={test.ok ? 'success' : 'error'}>
                {test.ok ? `Model reachable (${test.model}) — answered in ${test.latency_s} s` : test.detail}
              </MuiAlert>
            )}
          </Stack>
        </CardContent>
      </Card>
      {info && (
        <Card variant="outlined">
          <CardContent>
            <Typography fontWeight={600} gutterBottom>Computer vision</Typography>
            <Typography variant="body2">
              Model {info.model} · running on {info.device === 'cpu' ? 'CPU' : `GPU (${info.device})`} ·
              {' '}live cameras analysed at {info.analysis_fps} frames per second, uploaded videos frame by frame ·
              {' '}{info.ai_parallel} AI requests at the same time.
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
