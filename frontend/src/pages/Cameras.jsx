import React, { useEffect, useState } from 'react'
import {
  Alert as MuiAlert, Box, Button, Card, CardActions, CardContent, Chip, Dialog, DialogActions, DialogContent,
  DialogTitle, FormControlLabel, Grid2 as Grid, IconButton, LinearProgress, MenuItem, Stack, Switch, Tab, Tabs,
  TextField,
  Tooltip, Typography, useMediaQuery,
} from '@mui/material'
import DeleteIcon from '@mui/icons-material/DeleteOutline'
import UploadIcon from '@mui/icons-material/CloudUploadOutlined'
import { api, isVideo, STATE_COLOR, STATE_LABEL } from '../api'

const COLORS = ['#ffaa00', '#00b8d9', '#36b37e', '#ff5630', '#6554c0', '#ff8b00']

const fmtSize = (bytes) => (bytes > 1e9 ? `${(bytes / 1e9).toFixed(1)} Go` : `${Math.max(bytes / 1e6, 0.1).toFixed(1)} Mo`)

function AddDialog({ open, onClose, onDone, notify, reload, droppedFile }) {
  const [mode, setMode] = useState(0)
  const [name, setName] = useState('')
  const [url, setUrl] = useState('')
  const [file, setFile] = useState(null)
  const [probe, setProbe] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [progress, setProgress] = useState(null)

  const pick = (f) => {
    if (!f) return
    if (!isVideo(f)) return setError("Ce fichier n'est pas une vidéo (mp4, mov, avi, mkv, webm).")
    setError(''); setMode(1); setFile(f)
    setName((n) => n || f.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ').slice(0, 60))
  }
  useEffect(() => { if (droppedFile) pick(droppedFile) }, [droppedFile])  // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (fn) => {
    setBusy(true); setError('')
    // reload even on error: a slow upload can succeed on the server after the browser gave up
    try { await fn() } catch (e) { setError(e.message); reload?.() } finally { setBusy(false) }
  }
  const test = () => run(async () => setProbe(await api.post('/cameras/test', { source: url })))
  const save = () => run(async () => {
    if (mode === 0) await api.post('/cameras', { name, source: url })
    else {
      const form = new FormData()
      form.append('name', name); form.append('file', file)
      setProgress(0)
      try { await api.upload('/cameras/upload', form, setProgress) } finally { setProgress(null) }
    }
    notify('Source vidéo ajoutée, analyse démarrée')
    setName(''); setUrl(''); setFile(null); setProbe(null)
    onDone()
  })

  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} fullWidth maxWidth="sm">
      <DialogTitle>Ajouter une source vidéo</DialogTitle>
      <DialogContent>
        <Tabs value={mode} onChange={(_, v) => setMode(v)} sx={{ mb: 2 }}>
          <Tab label="Caméra en direct (RTSP)" />
          <Tab label="Vidéo enregistrée" />
        </Tabs>
        <Stack spacing={2}>
          <TextField label="Nom" value={name} onChange={(e) => setName(e.target.value)} placeholder="Caisses 1 à 4" fullWidth />
          {mode === 0 ? (
            <>
              <TextField label="Adresse du flux" value={url} onChange={(e) => { setUrl(e.target.value); setProbe(null) }}
                placeholder="rtsp://utilisateur:motdepasse@192.168.1.64:554/Streaming/Channels/101" fullWidth
                helperText="Flux RTSP ou HTTP de la caméra ou de l'enregistreur. Le serveur FrameSense doit pouvoir joindre cette adresse." />
              <Box>
                <Button onClick={test} disabled={busy || !url}>Tester la connexion</Button>
                {probe && (
                  <Chip sx={{ ml: 1 }} color={probe.ok ? 'success' : 'error'}
                    label={probe.ok ? `Flux reçu : ${probe.width}×${probe.height}` : probe.detail} />
                )}
              </Box>
            </>
          ) : (
            <Box component="label" sx={{
              display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 0.5, p: 3, textAlign: 'center',
              border: '2px dashed', borderColor: file ? 'primary.main' : 'divider', borderRadius: 2, cursor: 'pointer',
              transition: 'border-color .15s', position: 'relative',
              '&:hover': { borderColor: 'primary.main' }, '&:focus-within': { borderColor: 'primary.main' },
            }}>
              <UploadIcon color={file ? 'primary' : 'action'} sx={{ fontSize: 40 }} />
              {file ? (
                <>
                  <Typography fontWeight={600} sx={{ wordBreak: 'break-all' }}>{file.name}</Typography>
                  <Typography variant="body2" color="text.secondary">{fmtSize(file.size)} · cliquez ou déposez pour remplacer</Typography>
                </>
              ) : (
                <>
                  <Typography fontWeight={600}>Glissez-déposez une vidéo ici</Typography>
                  <Typography variant="body2" color="text.secondary">ou cliquez pour choisir un fichier (mp4, mov, avi, mkv, webm)</Typography>
                </>
              )}
              <input type="file" accept="video/*,.mkv,.avi" onChange={(e) => { pick(e.target.files[0]); e.target.value = '' }}
                style={{ position: 'absolute', width: 1, height: 1, opacity: 0 }} />
            </Box>
          )}
          {progress !== null && (
            <Box>
              <LinearProgress variant={progress < 1 ? 'determinate' : 'indeterminate'} value={progress * 100} />
              <Typography variant="caption" color="text.secondary">
                {progress < 1 ? `Envoi : ${Math.round(progress * 100)} %` : 'Vidéo reçue, vérification en cours…'}
              </Typography>
            </Box>
          )}
          {error && <MuiAlert severity="error">{error}</MuiAlert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Annuler</Button>
        <Button variant="contained" onClick={save} disabled={busy || !name || (mode === 0 ? !url : !file)}>
          {busy ? 'En cours…' : 'Ajouter'}
        </Button>
      </DialogActions>
    </Dialog>
  )
}

function ZoneEditor({ camera, onClose, onSaved, notify }) {
  const [zones, setZones] = useState(camera.zones || [])
  const [draft, setDraft] = useState([])
  const [name, setName] = useState('')
  const [anchor, setAnchor] = useState('feet')
  const [refs, setRefs] = useState(camera.references || [])
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState('')
  const [stamp] = useState(Date.now())
  const small = useMediaQuery('(max-width:700px)')

  const click = (e) => {
    const r = e.currentTarget.getBoundingClientRect()
    const p = [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height].map((v) => +v.toFixed(4))
    setDraft((d) => [...d, p])
  }
  const addZone = () => {
    if (zones.some((z) => z.name === name.trim())) return setError('Ce nom de zone existe déjà')
    setZones((z) => [...z, { name: name.trim(), anchor, points: draft }])
    setDraft([]); setName(''); setError(''); setDirty(true)
  }
  const save = async () => {
    try {
      await api.put(`/cameras/${camera.id}/zones`, zones)
      setDirty(false); notify('Zones enregistrées'); onSaved()
    } catch (e) { setError(e.message) }
  }
  const capture = async (zone) => {
    try {
      await api.post(`/cameras/${camera.id}/zones/${encodeURIComponent(zone)}/reference`)
      setRefs((r) => [...new Set([...r, zone])]); notify(`Image de référence capturée pour « ${zone} »`)
    } catch (e) { setError(e.message) }
  }
  const pts = (points) => points.map((p) => p.join(',')).join(' ')

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="lg" fullScreen={small}>
      <DialogTitle>Zones d'intérêt — {camera.name}</DialogTitle>
      <DialogContent>
        <Grid container spacing={2}>
          <Grid size={{ xs: 12, md: 8 }}>
            <Box sx={{ position: 'relative', bgcolor: '#111', lineHeight: 0 }}>
              <img src={`/api/cameras/${camera.id}/snapshot.jpg?raw=1&t=${stamp}`} alt="Image de la caméra"
                style={{ width: '100%', display: 'block', minHeight: 200 }} />
              <svg viewBox="0 0 1 1" preserveAspectRatio="none" onClick={click}
                style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', cursor: 'crosshair' }}>
                {zones.map((z, i) => (
                  <polygon key={z.name} points={pts(z.points)} fill={COLORS[i % COLORS.length] + '33'}
                    stroke={COLORS[i % COLORS.length]} strokeWidth="2" vectorEffect="non-scaling-stroke" />
                ))}
                {draft.length > 0 && (
                  <polyline points={pts(draft)} fill="none" stroke="#fff" strokeWidth="2"
                    strokeDasharray="6 4" vectorEffect="non-scaling-stroke" />
                )}
                {draft.map((p, i) => (
                  <circle key={i} cx={p[0]} cy={p[1]} r="0.006" fill="#fff" />
                ))}
              </svg>
            </Box>
            <Typography variant="caption" color="text.secondary">
              Cliquez sur l'image pour poser les sommets de la zone (3 au minimum), puis nommez-la.
            </Typography>
          </Grid>
          <Grid size={{ xs: 12, md: 4 }}>
            <Stack spacing={2}>
              <Typography fontWeight={600}>Nouvelle zone ({draft.length} point{draft.length > 1 ? 's' : ''})</Typography>
              <TextField size="small" label="Nom de la zone" value={name} onChange={(e) => setName(e.target.value)}
                placeholder="file_caisse_1" />
              <TextField size="small" select label="Une personne est dans la zone si" value={anchor}
                onChange={(e) => setAnchor(e.target.value)}>
                <MenuItem value="feet">ses pieds sont dans la zone (sol, allée, file)</MenuItem>
                <MenuItem value="center">son buste est dans la zone (poste de caisse, comptoir)</MenuItem>
              </TextField>
              <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                <Button variant="outlined" disabled={draft.length < 3 || !name.trim()} onClick={addZone}>Ajouter la zone</Button>
                <Button disabled={!draft.length} onClick={() => setDraft([])}>Effacer le tracé</Button>
              </Stack>
              {error && <MuiAlert severity="error">{error}</MuiAlert>}
              <Typography fontWeight={600}>Zones ({zones.length})</Typography>
              {zones.map((z, i) => (
                <Stack key={z.name} direction="row" alignItems="center" spacing={1}>
                  <Box sx={{ width: 12, height: 12, borderRadius: '50%', bgcolor: COLORS[i % COLORS.length] }} />
                  <Typography sx={{ flexGrow: 1 }}>{z.name}</Typography>
                  <Tooltip title="Enregistre l'aspect actuel de la zone comme état normal (rayon plein). Nécessaire pour la détection d'emplacement vide.">
                    <span>
                      <Button size="small" disabled={dirty} onClick={() => capture(z.name)}>
                        {refs.includes(z.name) ? 'Référence ✓' : 'Capturer la référence'}
                      </Button>
                    </span>
                  </Tooltip>
                  <IconButton size="small" aria-label={`Supprimer ${z.name}`}
                    onClick={() => { setZones((zs) => zs.filter((x) => x.name !== z.name)); setDirty(true) }}>
                    <DeleteIcon fontSize="small" />
                  </IconButton>
                </Stack>
              ))}
              {dirty && <MuiAlert severity="info">Enregistrez les zones avant de capturer une référence.</MuiAlert>}
            </Stack>
          </Grid>
        </Grid>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Fermer</Button>
        <Button variant="contained" onClick={save} disabled={!dirty}>Enregistrer les zones</Button>
      </DialogActions>
    </Dialog>
  )
}

export default function Cameras({ cameras, live, loadCameras, notify, droppedFile, clearDropped }) {
  const [adding, setAdding] = useState(false)
  useEffect(() => { if (droppedFile) setAdding(true) }, [droppedFile])
  const closeAdd = () => { setAdding(false); clearDropped?.() }
  const [editing, setEditing] = useState(null)

  const patch = async (cam, body) => {
    try { await api.patch(`/cameras/${cam.id}`, body); loadCameras() } catch (e) { notify(e.message, 'error') }
  }
  const remove = async (cam) => {
    if (!window.confirm(`Supprimer « ${cam.name} » et ses règles ?`)) return
    try { await api.del(`/cameras/${cam.id}`); loadCameras() } catch (e) { notify(e.message, 'error') }
  }

  return (
    <Stack spacing={2}>
      <Stack direction="row" alignItems="center" flexWrap="wrap" useFlexGap rowGap={1}>
        <Typography variant="h6" sx={{ flexGrow: 1 }}>Sources vidéo</Typography>
        <Button variant="contained" onClick={() => setAdding(true)}>Ajouter une source</Button>
      </Stack>
      {cameras.length === 0 && (
        <MuiAlert severity="info">Aucune source vidéo pour l'instant. Glissez-déposez une vidéo n'importe où sur la page pour commencer.</MuiAlert>
      )}
      <Grid container spacing={2}>
        {cameras.map((cam) => {
          const stat = live.stats[cam.id]
          const state = stat?.state || (cam.enabled ? 'starting' : 'stopped')
          return (
            <Grid key={cam.id} size={{ xs: 12, md: 6, lg: 4 }}>
              <Card variant="outlined">
                <CardContent>
                  <Stack direction="row" spacing={1} alignItems="center">
                    <Typography fontWeight={600} sx={{ flexGrow: 1 }}>{cam.name}</Typography>
                    <Chip size="small" label={cam.kind === 'file' ? 'Enregistrement' : 'Direct'} variant="outlined" />
                    <Chip size="small" label={STATE_LABEL[state]} color={STATE_COLOR[state]} />
                  </Stack>
                  <Typography variant="body2" color="text.secondary" sx={{ wordBreak: 'break-all', mt: 1 }}>{cam.source}</Typography>
                  {stat?.detail && <Typography variant="body2" color="warning.main">{stat.detail}</Typography>}
                  <Typography variant="body2" mt={1}>
                    {cam.zones.length ? `Zones : ${cam.zones.map((z) => z.name).join(', ')}` : 'Aucune zone définie'}
                  </Typography>
                </CardContent>
                <CardActions sx={{ flexWrap: 'wrap', rowGap: 0.5 }}>
                  <FormControlLabel sx={{ ml: 0.5, flexGrow: 1 }} label="Analyse active"
                    control={<Switch checked={cam.enabled} onChange={(e) => patch(cam, { enabled: e.target.checked })} />} />
                  {cam.kind === 'file' && (
                    <FormControlLabel label="En boucle"
                      control={<Switch checked={cam.loop} onChange={(e) => patch(cam, { loop: e.target.checked })} />} />
                  )}
                  <Button onClick={() => setEditing(cam)} disabled={!stat || !['running', 'finished'].includes(state)}>Zones</Button>
                  <IconButton aria-label={`Supprimer ${cam.name}`} onClick={() => remove(cam)}><DeleteIcon /></IconButton>
                </CardActions>
              </Card>
            </Grid>
          )
        })}
      </Grid>
      <AddDialog open={adding} onClose={closeAdd} notify={notify} reload={loadCameras} droppedFile={droppedFile}
        onDone={() => { closeAdd(); loadCameras() }} />
      {editing && (
        <ZoneEditor camera={cameras.find((c) => c.id === editing.id) || editing} notify={notify}
          onClose={() => setEditing(null)} onSaved={loadCameras} />
      )}
    </Stack>
  )
}
