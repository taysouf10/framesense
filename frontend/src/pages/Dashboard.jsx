import React, { useState } from 'react'
import {
  Alert as MuiAlert, Box, Button, Card, CardContent, Chip, Grid2 as Grid, List, ListItem, ListItemText,
  Stack, Typography,
} from '@mui/material'
import PlayIcon from '@mui/icons-material/PlayArrowRounded'
import ReplayIcon from '@mui/icons-material/ReplayRounded'
import { api, cameraState, SEVERITY, STATE_COLOR, STATE_LABEL, fmtTime } from '../api'

function Kpi({ label, value, color }) {
  return (
    <Card variant="outlined" sx={{ flex: 1 }}>
      <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
        <Typography variant="body2" color="text.secondary">{label}</Typography>
        <Typography variant="h4" color={color}>{value}</Typography>
      </CardContent>
    </Card>
  )
}

const fill = { width: '100%', height: '100%', objectFit: 'contain' }

export function CameraCard({ camera, stat, onStart, onStop }) {
  const [stamp] = useState(Date.now())
  const state = cameraState(camera, stat)
  const isFile = camera.kind === 'file'
  const live = stat && ['running', 'finished'].includes(stat.state) && state !== 'ready'
  return (
    <Card variant="outlined">
      <Box sx={{ position: 'relative', bgcolor: '#111', aspectRatio: '16 / 9', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        {live ? (
          <img src={`/api/cameras/${camera.id}/stream`} alt={`Live view of ${camera.name}`} style={fill} />
        ) : state === 'ready' ? (
          <img src={`/api/cameras/${camera.id}/snapshot.jpg?raw=1&t=${stamp}`} alt={`First frame of ${camera.name}`}
            style={{ ...fill, opacity: 0.55 }} />
        ) : (
          <Typography color="grey.500">{stat?.detail || STATE_LABEL[state]}</Typography>
        )}
        {isFile && (state === 'ready' || state === 'finished') && (
          <Stack alignItems="center" spacing={1}
            sx={{ position: 'absolute', inset: 0, justifyContent: 'center', bgcolor: state === 'finished' ? 'rgba(0,0,0,0.45)' : 'transparent', px: 2 }}>
            <Button variant="contained" size="large" onClick={() => onStart(camera)}
              startIcon={state === 'finished' ? <ReplayIcon /> : <PlayIcon />}>
              {state === 'finished' ? 'Play again from the start' : 'Start analysis'}
            </Button>
            {state === 'ready' && (
              <Typography variant="body2" color="#fff" textAlign="center" sx={{ textShadow: '0 1px 3px #000' }}>
                Draw the zones and activate the rules first. The video starts at its first second.
              </Typography>
            )}
          </Stack>
        )}
      </Box>
      <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
        <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap" useFlexGap>
          <Typography fontWeight={600} sx={{ flexGrow: 1 }}>{camera.name}</Typography>
          <Chip size="small" label={STATE_LABEL[state]} color={STATE_COLOR[state]} />
          {live && <Chip size="small" variant="outlined" label={`${stat.persons} ${stat.persons === 1 ? 'person' : 'people'}`} />}
          {live && state === 'running' && <Chip size="small" variant="outlined" label={`${stat.fps} frames/s`} />}
          {isFile && camera.enabled && (
            <>
              <Button size="small" onClick={() => onStart(camera)}>Restart</Button>
              <Button size="small" color="inherit" onClick={() => onStop(camera)}>Stop</Button>
            </>
          )}
        </Stack>
        {live && stat.zones && Object.keys(stat.zones).length > 0 && (
          <Stack direction="row" spacing={1} mt={1} flexWrap="wrap" useFlexGap>
            {Object.entries(stat.zones).map(([z, n]) => (
              <Chip key={z} size="small" color="primary" variant="outlined" label={`${z}: ${n}`} />
            ))}
          </Stack>
        )}
        {state === 'running' && stat?.detail && (
          <Typography variant="caption" color="warning.main">{stat.detail}</Typography>
        )}
      </CardContent>
    </Card>
  )
}

export default function Dashboard({ cameras, alerts, live, goTo, loadCameras, notify }) {
  const today = new Date().toDateString()
  const todays = alerts.filter((a) => new Date(a.created_at).toDateString() === today)
  const running = cameras.filter((c) => c.enabled && live.stats[c.id]?.state === 'running').length
  const run = (action) => async (cam) => {
    try { await api.post(`/cameras/${cam.id}/${action}`); loadCameras() } catch (e) { notify(e.message, 'error') }
  }

  return (
    <Stack spacing={2}>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
        <Kpi label="Cameras being analysed" value={`${running} / ${cameras.length}`} />
        <Kpi label="Alerts today" value={todays.length} />
        <Kpi label="To review" value={alerts.filter((a) => a.status === 'new').length} color="error.main" />
        <Kpi label="Critical today" value={todays.filter((a) => a.severity === 'critical').length} />
      </Stack>
      {cameras.length === 0 && (
        <MuiAlert severity="info" action={<Button color="inherit" onClick={() => goTo(1)}>Add</Button>}>
          No video source yet. Add an RTSP camera or upload a recording to begin.
        </MuiAlert>
      )}
      <Grid container spacing={2}>
        <Grid size={{ xs: 12, lg: 8 }}>
          <Grid container spacing={2}>
            {cameras.map((c) => (
              <Grid key={c.id} size={{ xs: 12, md: cameras.length > 1 ? 6 : 12 }}>
                <CameraCard camera={c} stat={live.stats[c.id]} onStart={run('start')} onStop={run('stop')} />
              </Grid>
            ))}
          </Grid>
        </Grid>
        <Grid size={{ xs: 12, lg: 4 }}>
          <Stack spacing={2}>
            <Card variant="outlined">
              <CardContent>
                <Typography variant="h6" gutterBottom>Latest alerts</Typography>
                {alerts.length === 0 && <Typography color="text.secondary">No alert yet.</Typography>}
                <List dense disablePadding>
                  {alerts.slice(0, 8).map((a) => (
                    <ListItem key={a.id} disableGutters divider onClick={() => goTo(3)} sx={{ cursor: 'pointer' }}>
                      <ListItemText
                        primary={<Stack direction="row" spacing={1} alignItems="center">
                          <Chip size="small" color={SEVERITY[a.severity]} label={a.use_case} />
                          <span>{a.title}</span>
                        </Stack>}
                        secondary={`${fmtTime(a.created_at)} · ${cameras.find((c) => c.id === a.camera_id)?.name || 'Camera ' + a.camera_id}`
                          + (a.requires_review && a.status === 'new' ? ' · human review required' : '')}
                      />
                    </ListItem>
                  ))}
                </List>
              </CardContent>
            </Card>
            <Card variant="outlined">
              <CardContent>
                <Typography variant="h6" gutterBottom>Recent AI checks</Typography>
                {live.checks.length === 0 && (
                  <Typography color="text.secondary">Each check made by the AI model appears here as it happens.</Typography>
                )}
                <List dense disablePadding>
                  {live.checks.slice(0, 6).map((c, i) => (
                    <ListItem key={i} disableGutters divider>
                      <ListItemText
                        primary={<Stack direction="row" spacing={1} alignItems="center">
                          <Chip size="small" variant="outlined" label={c.use_case} />
                          <Chip size="small" color={c.error ? 'default' : c.positive ? 'error' : 'success'}
                            label={c.error ? 'Failed' : c.positive ? 'Detected' : 'Nothing to report'} />
                          {!c.error && <Typography variant="caption">{Math.round(c.confidence * 100)}% · {c.latency_s} s</Typography>}
                        </Stack>}
                        secondary={c.error || c.explanation}
                      />
                    </ListItem>
                  ))}
                </List>
              </CardContent>
            </Card>
          </Stack>
        </Grid>
      </Grid>
    </Stack>
  )
}
