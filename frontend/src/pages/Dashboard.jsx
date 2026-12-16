import React, { useState } from 'react'
import {
  Alert as MuiAlert, Box, Button, Card, CardContent, Chip, Grid2 as Grid, LinearProgress, List, ListItem,
  ListItemText, Stack, Typography,
} from '@mui/material'
import PlayIcon from '@mui/icons-material/PlayArrowRounded'
import ReplayIcon from '@mui/icons-material/ReplayRounded'
import { api, cameraState, SEVERITY, STATE_COLOR, STATE_LABEL, fmtClock, fmtTime } from '../api'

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

export function CameraCard({ camera, stat, engine, onStart, onStop, onQuick, goTo }) {
  const [stamp] = useState(Date.now())
  const state = cameraState(camera, stat)
  const isFile = camera.kind === 'file'
  const live = stat && ['running', 'finishing', 'finished', 'error'].includes(stat.state) && state !== 'ready'
  const busy = ['scanning', 'finishing', 'running'].includes(state)
  const rules = camera.rules || []
  return (
    <Card variant="outlined">
      <Box sx={{ position: 'relative', bgcolor: '#111', aspectRatio: '16 / 9', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        {live ? (
          <img src={`/api/cameras/${camera.id}/stream`} alt={`Live view of ${camera.name}`} style={fill} />
        ) : state === 'ready' || state === 'waking' ? (
          <img src={`/api/cameras/${camera.id}/snapshot.jpg?raw=1&t=${stamp}`} alt={`First frame of ${camera.name}`}
            style={{ ...fill, opacity: state === 'waking' ? 0.3 : 0.55 }} />
        ) : (
          <Typography color="grey.500">{stat?.detail || STATE_LABEL[state]}</Typography>
        )}
        {state === 'waking' && (
          <Stack alignItems="center" spacing={1.5} sx={{ position: 'absolute', inset: 0, justifyContent: 'center', px: 3 }}>
            <Typography variant="h6" color="#fff" textAlign="center">
              {engine?.state === 'testing' ? 'Testing the GPU' : 'Waking the GPU'}
              {engine?.elapsed_s != null ? ` · ${fmtClock(engine.elapsed_s)}` : ''}
            </Typography>
            <LinearProgress sx={{ width: '60%' }} />
            <Typography variant="body2" color="#fff" textAlign="center">
              It was asleep. The scan starts by itself as soon as the GPU has passed its test (a few minutes).
            </Typography>
          </Stack>
        )}
        {isFile && ['ready', 'finished', 'error'].includes(state) && (
          <Stack alignItems="center" spacing={1}
            sx={{ position: 'absolute', inset: 0, justifyContent: 'center', bgcolor: state === 'ready' ? 'transparent' : 'rgba(0,0,0,0.45)', px: 2 }}>
            {rules.length === 0 ? (
              <>
                <Typography variant="body1" color="#fff" textAlign="center" fontWeight={600} sx={{ textShadow: '0 1px 3px #000' }}>
                  Nothing to look for yet: no rule is active on this video.
                </Typography>
                <Button variant="contained" size="large" onClick={() => onQuick(camera)} startIcon={<PlayIcon />}>
                  Scan for shoplifting
                </Button>
                <Button size="small" onClick={() => goTo(2)} sx={{ color: '#fff' }}>Choose other use cases or zones</Button>
              </>
            ) : (
              <>
                <Button variant="contained" size="large" onClick={() => onStart(camera)}
                  startIcon={state === 'ready' ? <PlayIcon /> : <ReplayIcon />}>
                  {state === 'ready' ? 'Start the scan' : 'Scan again from the start'}
                </Button>
                {state === 'ready' && (
                  <Typography variant="body2" color="#fff" textAlign="center" sx={{ textShadow: '0 1px 3px #000' }}>
                    Looks for: {rules.map((r) => r.name).join(', ')}. The whole video is scanned from its first frame.
                  </Typography>
                )}
              </>
            )}
          </Stack>
        )}
      </Box>
      <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
        <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap" useFlexGap>
          <Typography fontWeight={600} sx={{ flexGrow: 1 }}>{camera.name}</Typography>
          <Chip size="small" label={STATE_LABEL[state]} color={STATE_COLOR[state]} />
          {live && <Chip size="small" variant="outlined" label={`${stat.persons} ${stat.persons === 1 ? 'person' : 'people'}`} />}
          {live && busy && <Chip size="small" variant="outlined" label={`${stat.fps} frames/s`} />}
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
        {isFile && stat && (state === 'scanning' || state === 'finishing') && (
          <Box mt={1}>
            <LinearProgress variant={stat.progress == null || state === 'finishing' ? 'indeterminate' : 'determinate'}
              value={(stat.progress || 0) * 100} />
            <Typography variant="caption" color="text.secondary">
              {state === 'finishing' ? 'Video read to the end' : `${Math.round((stat.progress || 0) * 100)}% of the video (${fmtClock(stat.t)})`}
              {stat.speed ? ` · ${stat.speed}× real time` : ''}
              {` · AI checks: ${stat.ai_done} done, ${stat.ai_pending} waiting`}
            </Typography>
          </Box>
        )}
        {!isFile && live && busy && stat.ai_done + stat.ai_skipped > 0 && (
          <Typography variant="caption" color="text.secondary" display="block" mt={0.5}>
            AI checks: {stat.ai_done} done{stat.ai_skipped ? `, ${stat.ai_skipped} skipped because the model was busy` : ''}
          </Typography>
        )}
        {stat?.detail && state !== 'ready' && state !== 'waking' && (
          <Typography variant="caption" display="block" mt={0.5}
            color={state === 'error' ? 'error.main' : state === 'finished' ? 'text.secondary' : 'warning.main'}>
            {stat.detail}
          </Typography>
        )}
      </CardContent>
    </Card>
  )
}

export default function Dashboard({ cameras, alerts, live, goTo, loadCameras, notify }) {
  const today = new Date().toDateString()
  const todays = alerts.filter((a) => new Date(a.created_at).toDateString() === today)
  const running = cameras.filter((c) => c.enabled && ['running', 'finishing'].includes(live.stats[c.id]?.state)).length
  const run = (action) => async (cam) => {
    try { await api.post(`/cameras/${cam.id}/${action}`); loadCameras() } catch (e) { notify(e.message, 'error') }
  }
  // one click: watch the whole image (or the only zone drawn) for shoplifting, then start the scan
  const quick = async (cam) => {
    try {
      await api.post(`/cameras/${cam.id}/quick-rule`, { use_case: 'VOL-01' })
      await api.post(`/cameras/${cam.id}/start`)
      loadCameras()
    } catch (e) { notify(e.message, 'error'); loadCameras() }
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
                <CameraCard camera={c} stat={live.stats[c.id]} engine={live.engine} onStart={run('start')} onStop={run('stop')} onQuick={quick} goTo={goTo} />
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
                          {!c.error && (
                            <Typography variant="caption">
                              {c.video_time != null ? `at ${fmtClock(c.video_time)} · ` : ''}{Math.round(c.confidence * 100)}% · {c.latency_s} s
                            </Typography>
                          )}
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
