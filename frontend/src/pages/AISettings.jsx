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
      setKey(''); notify('Configuration IA enregistrée')
    } catch (e) { notify(e.message, 'error') }
  }
  const runTest = async () => {
    setBusy(true); setTest(null)
    try { setTest(await api.post('/ai/test')) } catch (e) { setTest({ ok: false, detail: e.message }) } finally { setBusy(false) }
  }

  return (
    <Stack spacing={2} maxWidth={760}>
      <Typography variant="h6">Moteur IA multimodal</Typography>
      <Card variant="outlined">
        <CardContent>
          <Stack spacing={2}>
            <Typography variant="body2" color="text.secondary">
              FrameSense interroge un modèle de vision-langage (Qwen-VL) par une API compatible OpenAI. Le modèle peut
              tourner sur un GPU à la demande (Modal), sur un serveur local (Ollama, vLLM) ou chez tout autre
              fournisseur compatible. Seules de courtes séquences d'images sont envoyées, uniquement quand une règle le demande.
            </Typography>
            <TextField label="Adresse de l'API" value={cfg.base_url} onChange={(e) => setCfg({ ...cfg, base_url: e.target.value })}
              placeholder="https://votre-espace--framesense-qwen-serve.modal.run/v1" fullWidth
              helperText="Doit se terminer par /v1. Laissez vide pour désactiver l'analyse multimodale." />
            <TextField label="Modèle" value={cfg.model} onChange={(e) => setCfg({ ...cfg, model: e.target.value })} />
            <TextField label="Clé d'API" type="password" value={key} onChange={(e) => setKey(e.target.value)}
              autoComplete="off" disabled={cfg.env_only}
              placeholder={cfg.has_api_key ? 'Laisser vide pour conserver la clé actuelle' : 'Aucune clé enregistrée'}
              helperText={cfg.has_api_key
                ? `Clé utilisée : se termine par « ${cfg.key_hint} » (${cfg.key_source === 'interface' ? 'saisie dans cette page' : 'définie sur le serveur'})`
                : 'Aucune clé utilisée'} />
            {cfg.env_only && (
              <MuiAlert severity="info">Ces réglages sont fixés par la configuration du serveur et ne peuvent pas être modifiés ici.</MuiAlert>
            )}
            <FormControlLabel label="Analyse multimodale activée"
              control={<Switch checked={cfg.enabled} onChange={(e) => setCfg({ ...cfg, enabled: e.target.checked })} />} />
            <Stack direction="row" spacing={1}>
              <Button variant="contained" onClick={save} disabled={cfg.env_only}>Enregistrer</Button>
              <Button onClick={runTest} disabled={busy || !cfg.configured}>{busy ? 'Test en cours…' : 'Tester la connexion'}</Button>
            </Stack>
            {busy && <MuiAlert severity="info">Un GPU à la demande peut mettre une à trois minutes à démarrer lors du premier appel.</MuiAlert>}
            {test && (
              <MuiAlert severity={test.ok ? 'success' : 'error'}>
                {test.ok ? `Modèle joignable (${test.model}) — réponse en ${test.latency_s} s` : test.detail}
              </MuiAlert>
            )}
          </Stack>
        </CardContent>
      </Card>
      {info && (
        <Card variant="outlined">
          <CardContent>
            <Typography fontWeight={600} gutterBottom>Vision par ordinateur</Typography>
            <Typography variant="body2">
              Modèle {info.model} · exécution sur {info.device === 'cpu' ? 'processeur (CPU)' : `GPU (${info.device})`} ·
              {' '}{info.analysis_fps} images analysées par seconde et par caméra.
            </Typography>
            <Typography variant="body2" color="text.secondary" mt={1}>
              Version de l'application : {info.version || '1'}
            </Typography>
          </CardContent>
        </Card>
      )}
    </Stack>
  )
}
