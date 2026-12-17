import React, { useState } from 'react'
import {
  Alert as MuiAlert, Box, Button, ButtonBase, Card, Chip, Dialog, DialogActions, DialogContent, DialogTitle,
  Grid2 as Grid, LinearProgress, Stack, TextField, Typography,
} from '@mui/material'
import UploadIcon from '@mui/icons-material/FileUploadOutlined'
import CameraIcon from '@mui/icons-material/VideocamOutlined'
import { api, cameraState, fmtClock, STATE_LABEL } from '../api'
import { amber, stage, tabular } from '../theme'
import { Corners } from '../components/Mark'

const STATE_TONE = {
  ready: 'default', scanning: 'secondary', finishing: 'secondary', waking: 'secondary', running: 'success',
  finished: 'default', error: 'error', stopped: 'default', reconnecting: 'warning', starting: 'default',
}

function CameraDialog({ open, onClose, onDone, notify }) {
  const [name, setName] = useState('')
  const [url, setUrl] = useState('')
  const [probe, setProbe] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const run = async (fn) => {
    setBusy(true); setError('')
    try { await fn() } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  const test = () => run(async () => setProbe(await api.post('/cameras/test', { source: url })))
  const save = () => run(async () => {
    const camera = await api.post('/cameras', { name, source: url })
    notify('Camera added')
    setName(''); setUrl(''); setProbe(null)
    onDone(camera)
  })
  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} fullWidth maxWidth="sm">
      <DialogTitle>Add a live camera</DialogTitle>
      <DialogContent>
        <Stack spacing={2} mt={0.5}>
          <Typography variant="body2" color="text.secondary">
            The camera must be reachable from where FrameSense runs. A camera inside a store is reached by installing
            FrameSense on the store network, not from this online version.
          </Typography>
          <TextField label="Name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Aisle 4, cosmetics" fullWidth />
          <TextField label="Stream address" value={url} onChange={(e) => { setUrl(e.target.value); setProbe(null) }}
            placeholder="rtsp://user:password@192.168.1.20:554/stream1" fullWidth />
          {probe && (
            <MuiAlert severity={probe.ok ? 'success' : 'error'}>
              {probe.ok ? `The camera answers${probe.width ? ` (${probe.width}×${probe.height})` : ''}.` : (probe.detail || 'No picture received from this address.')}
            </MuiAlert>
          )}
          {error && <MuiAlert severity="error">{error}</MuiAlert>}
          {busy && <LinearProgress />}
        </Stack>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2 }}>
        <Button onClick={onClose} disabled={busy} color="inherit">Cancel</Button>
        <Button onClick={test} disabled={busy || !url}>Test the connection</Button>
        <Button onClick={save} disabled={busy || !url || !name} variant="contained">Add camera</Button>
      </DialogActions>
    </Dialog>
  )
}

function SourceCard({ camera, stat, toReview, total, onOpen }) {
  const state = cameraState(camera, stat)
  const busy = ['scanning', 'finishing', 'waking'].includes(state)
  return (
    <Card sx={{ height: '100%', transition: 'border-color .15s', '&:hover': { borderColor: 'primary.light' } }}>
      <ButtonBase onClick={onOpen} sx={{ display: 'block', width: '100%', textAlign: 'left', '&:focus-visible': { outline: `2px solid ${amber}`, outlineOffset: -2 } }}>
        <Box sx={{ position: 'relative', aspectRatio: '16 / 9', bgcolor: stage, overflow: 'hidden' }}>
          <img src={`/api/cameras/${camera.id}/snapshot.jpg?raw=1&v=${camera.id}`} alt="" loading="lazy"
            style={{ width: '100%', height: '100%', objectFit: 'cover', opacity: 0.9 }}
            onError={(e) => { e.currentTarget.style.visibility = 'hidden' }} />
          {camera.duration_s && (
            <Box sx={{ position: 'absolute', right: 8, bottom: 8, bgcolor: 'rgba(10,17,34,0.8)', color: '#fff', px: 0.75, borderRadius: 0.75, fontSize: 12.5, ...tabular }}>
              {fmtClock(camera.duration_s)}
            </Box>
          )}
          {toReview > 0 && (
            <Box sx={{ position: 'absolute', left: 8, top: 8, bgcolor: 'error.main', color: '#fff', px: 1, py: 0.25, borderRadius: 0.75, fontSize: 12.5, fontWeight: 600 }}>
              {toReview} to review
            </Box>
          )}
        </Box>
        {busy && <LinearProgress color="secondary" variant={stat?.progress != null && state === 'scanning' ? 'determinate' : 'indeterminate'}
          value={(stat?.progress || 0) * 100} sx={{ borderRadius: 0, height: 4 }} />}
        <Box sx={{ p: 2 }}>
          <Typography fontWeight={600} noWrap title={camera.name}>{camera.name}</Typography>
          <Stack direction="row" spacing={1} alignItems="center" mt={1}>
            <Chip size="small" color={STATE_TONE[state]} variant={STATE_TONE[state] === 'default' ? 'outlined' : 'filled'}
              label={state === 'finished' ? (total ? `${total} alert${total === 1 ? '' : 's'}` : 'Nothing found') : STATE_LABEL[state]} />
            <Typography variant="body2" color="text.secondary">{camera.kind === 'file' ? 'Video' : 'Live camera'}</Typography>
          </Stack>
        </Box>
      </ButtonBase>
    </Card>
  )
}

export default function Home({ cameras, alerts, live, open, notify, loadCameras, uploading, pickVideo }) {
  const [adding, setAdding] = useState(false)
  const empty = cameras.length === 0

  return (
    <Stack spacing={3}>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} alignItems={{ sm: 'center' }}>
        <Box flexGrow={1}>
          <Typography variant="h4">Videos</Typography>
          <Typography color="text.secondary">Recordings and live cameras, and what was found in them.</Typography>
        </Box>
        {!empty && (
          <Stack direction="row" spacing={1}>
            <Button variant="outlined" startIcon={<CameraIcon />} onClick={() => setAdding(true)}>Add a live camera</Button>
            <Button variant="contained" startIcon={<UploadIcon />} onClick={pickVideo} disabled={!!uploading}>Analyse a video</Button>
          </Stack>
        )}
      </Stack>

      {empty && (
        <Box sx={{ position: 'relative', bgcolor: stage, color: '#fff', borderRadius: 2, px: { xs: 3, md: 8 }, py: { xs: 6, md: 9 } }}>
          <Corners inset={18} length={26} color="rgba(240,162,2,0.9)" />
          <Box maxWidth={620}>
            <Typography variant="h4" sx={{ fontSize: { xs: '1.6rem', md: '2.2rem' } }}>Drop a store recording here</Typography>
            <Typography sx={{ mt: 1.5, color: 'rgba(255,255,255,0.75)', fontSize: '1.05rem' }}>
              FrameSense follows every person in the video, frame by frame, and shows you the moments where someone
              appears to hide a product. You decide what is a theft.
            </Typography>
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} mt={4}>
              <Button variant="contained" color="secondary" size="large" startIcon={<UploadIcon />} onClick={pickVideo} disabled={!!uploading}>
                Choose a video
              </Button>
              <Button size="large" sx={{ color: '#fff' }} startIcon={<CameraIcon />} onClick={() => setAdding(true)}>
                Add a live camera
              </Button>
            </Stack>
            <Typography variant="body2" sx={{ mt: 2, color: 'rgba(255,255,255,0.55)' }}>mp4, mov, avi, mkv or webm</Typography>
          </Box>
        </Box>
      )}

      <Grid container spacing={2.5}>
        {cameras.map((c) => {
          const mine = alerts.filter((a) => a.camera_id === c.id)
          return (
            <Grid key={c.id} size={{ xs: 12, sm: 6, lg: 4, xl: 3 }}>
              <SourceCard camera={c} stat={live.stats[c.id]} total={mine.length}
                toReview={mine.filter((a) => a.status === 'new').length} onOpen={() => open(c.id)} />
            </Grid>
          )
        })}
      </Grid>

      <CameraDialog open={adding} onClose={() => setAdding(false)} notify={notify}
        onDone={(camera) => { setAdding(false); loadCameras().then(() => open(camera.id)) }} />
    </Stack>
  )
}
