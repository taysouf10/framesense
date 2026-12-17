import React, { useEffect, useMemo, useState } from 'react'
import {
  Alert as MuiAlert, Box, Button, ButtonBase, Card, Chip, CircularProgress, Dialog, DialogActions, DialogContent,
  DialogContentText, DialogTitle, IconButton, LinearProgress, Stack, Tooltip, Typography,
} from '@mui/material'
import BackIcon from '@mui/icons-material/ArrowBack'
import PlayIcon from '@mui/icons-material/PlayArrowRounded'
import StopIcon from '@mui/icons-material/StopRounded'
import ReplayIcon from '@mui/icons-material/ReplayRounded'
import DeleteIcon from '@mui/icons-material/DeleteOutline'
import DoneIcon from '@mui/icons-material/CheckCircle'
import ErrorIcon from '@mui/icons-material/ErrorOutline'
import DotIcon from '@mui/icons-material/RadioButtonUnchecked'
import { api, cameraState, fmtClock, fmtTime } from '../api'
import { amber, line, stage, tabular } from '../theme'
import { Corners } from '../components/Mark'
import { ZoneEditor } from './Cameras'

const REVIEW = { new: 'To review', confirmed: 'Theft confirmed', rejected: 'Not a theft' }
const REVIEW_COLOR = { new: 'warning', confirmed: 'error', rejected: 'default' }
const number = (n) => Number(n || 0).toLocaleString('en-GB')

/* ---------------------------------------------------------------- the picture */

function Viewer({ camera, state, stat, engine, alert }) {
  const fill = { width: '100%', height: '100%', objectFit: 'contain', display: 'block' }
  const streaming = !alert && stat && ['scanning', 'finishing', 'running'].includes(state)
  return (
    <Box sx={{ position: 'relative', bgcolor: stage, borderRadius: 2, overflow: 'hidden', aspectRatio: '16 / 9' }}>
      {alert ? (
        alert.clip
          ? <video key={alert.id} src={`/media/${alert.clip}`} controls autoPlay loop muted playsInline style={fill} />
          : <img src={`/media/${alert.snapshot}`} alt="Moment of the alert" style={fill} />
      ) : streaming ? (
        <img src={`/api/cameras/${camera.id}/stream`} alt={`Scan of ${camera.name} in progress`} style={fill} />
      ) : (
        <img src={`/api/cameras/${camera.id}/snapshot.jpg?raw=1&v=${camera.id}`} alt={`First frame of ${camera.name}`}
          style={{ ...fill, opacity: state === 'waking' ? 0.35 : 0.85 }} />
      )}
      {!alert && <Corners />}
      {state === 'waking' && !alert && (
        <Stack alignItems="center" justifyContent="center" spacing={1} sx={{ position: 'absolute', inset: 0, px: 3, textAlign: 'center' }}>
          <Typography variant="h5" color="#fff">
            {engine?.state === 'testing' ? 'Testing the GPU' : 'Waking the GPU'}
            {engine?.elapsed_s != null ? ` ${fmtClock(engine.elapsed_s)}` : ''}
          </Typography>
          <Typography color="rgba(255,255,255,0.75)">It was asleep. The scan starts by itself, usually within a few minutes.</Typography>
        </Stack>
      )}
      {alert && (
        <Box sx={{ position: 'absolute', left: 12, top: 12, bgcolor: 'error.main', color: '#fff', px: 1.25, py: 0.5, borderRadius: 1, fontWeight: 600, fontSize: 13.5, ...tabular }}>
          {alert.use_case === 'VOL-01' ? 'Suspected theft' : 'Alert'} at {fmtClock(alert.video_time)}
        </Box>
      )}
    </Box>
  )
}

/* ---------------------------------------------------------------- the video as a line of time */

function Timeline({ duration, checks, alerts, progress, selected, onSelect }) {
  if (!duration) return null
  const at = (t) => `${Math.min(Math.max(t / duration, 0), 1) * 100}%`
  return (
    <Box>
      <Box sx={{ position: 'relative', pt: 2.25 }}>
        <Box sx={{ position: 'relative', height: 38, bgcolor: '#E6EAF1', borderRadius: 1, overflow: 'hidden' }}>
          {progress != null && progress < 1 && (
            <Box sx={{ position: 'absolute', inset: 0, right: 'auto', width: `${progress * 100}%`, bgcolor: 'rgba(240,162,2,0.28)', borderRight: `2px solid ${amber}`, transition: 'width .6s linear' }} />
          )}
          {checks.map(([t, code], i) => (
            <Box key={i} sx={{
              position: 'absolute', left: at(t), top: code === 1 ? 0 : 9, bottom: code === 1 ? 0 : 9, width: code === 1 ? 3 : 2, ml: '-1px',
              bgcolor: code === 1 ? 'error.main' : code === 2 ? '#C3CAD6' : '#8C9BB5',
            }} />
          ))}
        </Box>
        {alerts.map((a) => (
          <Tooltip key={a.id} title={`${a.use_case === 'VOL-01' ? 'Suspected theft' : a.title} at ${fmtClock(a.video_time)}`} arrow>
            <ButtonBase onClick={() => onSelect(a.id)} aria-label={`Show the alert at ${fmtClock(a.video_time)}`} sx={{
              position: 'absolute', left: at(a.video_time), top: 0, width: 18, height: 18, ml: '-9px', borderRadius: '50%',
              bgcolor: a.status === 'rejected' ? '#9AA3B2' : 'error.main', border: '2px solid #fff',
              boxShadow: selected === a.id ? `0 0 0 3px ${amber}` : '0 1px 2px rgba(16,27,51,0.4)',
              '&:focus-visible': { outline: `2px solid ${amber}`, outlineOffset: 2 },
            }} />
          </Tooltip>
        ))}
      </Box>
      <Stack direction="row" justifyContent="space-between" mt={0.5}>
        <Typography variant="caption" color="text.secondary" sx={tabular}>0:00</Typography>
        <Typography variant="caption" color="text.secondary" sx={{ display: { xs: 'none', sm: 'block' } }}>
          {checks.length > 0 ? 'Each mark is a moment the AI examined. Red marks are the ones it flagged.' : ''}
        </Typography>
        <Typography variant="caption" color="text.secondary" sx={tabular}>{fmtClock(duration)}</Typography>
      </Stack>
    </Box>
  )
}

/* ---------------------------------------------------------------- what the scan is doing */

function Step({ status, title, detail, progress }) {
  const icon = status === 'done' ? <DoneIcon color="success" fontSize="small" />
    : status === 'active' ? <CircularProgress size={18} thickness={5} color="secondary" />
      : status === 'error' ? <ErrorIcon color="error" fontSize="small" />
        : <DotIcon fontSize="small" sx={{ color: '#B6BECB' }} />
  return (
    <Stack direction="row" spacing={1.5} alignItems="flex-start">
      <Box sx={{ width: 22, pt: '2px', display: 'flex', justifyContent: 'center' }}>{icon}</Box>
      <Box flexGrow={1} minWidth={0}>
        <Typography fontWeight={status === 'pending' ? 400 : 600} color={status === 'pending' ? 'text.secondary' : 'text.primary'}>{title}</Typography>
        {detail && <Typography variant="body2" color="text.secondary" sx={tabular}>{detail}</Typography>}
        {status === 'active' && progress != null && <LinearProgress variant="determinate" value={progress * 100} color="secondary" sx={{ mt: 0.75 }} />}
      </Box>
    </Stack>
  )
}

function ScanSteps({ state, stat, engine }) {
  const onGpu = stat?.detector === 'gpu'
  const found = onGpu ? stat?.detect_progress : stat?.progress
  const scanning = state === 'scanning'
  const over = state === 'finished'
  const gpu = engine?.state === 'ready' || scanning || state === 'finishing' || over ? 'done'
    : engine?.state === 'failed' || state === 'error' ? 'error' : 'active'
  const people = over || state === 'finishing' || (scanning && found >= 1) ? 'done' : scanning ? 'active' : 'pending'
  const checks = over ? 'done' : scanning || state === 'finishing' ? 'active' : 'pending'
  return (
    <Stack spacing={2}>
      <Step status={gpu} title={gpu === 'done' ? 'GPU awake' : gpu === 'error' ? 'GPU not available' : 'Waking the GPU'}
        detail={gpu === 'active' ? `${fmtClock(engine?.elapsed_s || 0)} so far. A cold start usually takes a few minutes.` : null} />
      <Step status={people} title="Finding people on every frame" progress={found}
        detail={people === 'pending' ? null
          : `${found != null ? `${Math.round(found * 100)}% of the video` : 'Starting'}${stat?.detector ? (onGpu ? ', on the GPU' : ', on this server') : ''}`} />
      <Step status={checks} title="Examining each person with the AI"
        detail={checks === 'pending' ? null
          : `${number(stat?.ai_done)} clip${stat?.ai_done === 1 ? '' : 's'} examined${stat?.ai_pending ? `, ${stat.ai_pending} waiting` : ''}`
            + `${stat?.ai_alerts ? `, ${stat.ai_alerts} suspected theft${stat.ai_alerts === 1 ? '' : 's'}` : ''}`} />
    </Stack>
  )
}

/* ---------------------------------------------------------------- what the scan cost */

const money = (v) => (v < 0.995 ? `${Math.max(Math.round(v * 100), 1)} cent${Math.round(v * 100) > 1 ? 's' : ''}` : `$${v.toFixed(2)}`)

function ScanCost({ summary }) {
  const w = summary.walkers || {}
  const share = Math.round((100 * (w.clips || 0)) / Math.max(summary.ai_checks + summary.saved, 1))
  return (
    <Box sx={{ border: `1px solid ${line}`, borderRadius: 1, p: 1.5 }}>
      <Typography variant="subtitle2">Cost of this scan: about {money(summary.gpu_cost)} of GPU time</Typography>
      <Typography variant="body2" color="text.secondary" sx={tabular}>
        The GPUs then stay awake {summary.idle_cost ? `a few minutes, about ${money(summary.idle_cost)} more unless another scan follows` : 'a few minutes'}.
        {summary.tokens_in > 0 && ` The model read ${number(summary.tokens_in)} tokens: the same work at a pay-per-use provider would be about ${money(summary.api_cost)}.`}
        {summary.saved > 0 && ` ${number(summary.saved)} clip${summary.saved === 1 ? ' was' : 's were'} not sent to the model${w.on ? '' : ' because the person had already been flagged'}.`}
      </Typography>
      {!w.on && w.clips > 0 && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, ...tabular }}>
          Skipping people who only walk past would have saved {share}% of the clips and
          {w.alerts_lost ? ` lost ${w.alerts_lost} of these alerts` : ' kept every alert'}. It can be switched on in the GPU page.
        </Typography>
      )}
    </Box>
  )
}

/* ---------------------------------------------------------------- one alert in the list */

function AlertRow({ alert, isFile, selected, onSelect, onReview }) {
  const theft = alert.use_case === 'VOL-01'
  const label = { new: 'To review', confirmed: theft ? 'Theft confirmed' : 'Confirmed', rejected: theft ? 'Not a theft' : 'Dismissed' }
  return (
    <Card sx={{ borderColor: selected ? 'primary.main' : line, boxShadow: selected ? '0 0 0 1px #16264A' : 'none' }}>
      <ButtonBase onClick={onSelect} sx={{ display: 'flex', width: '100%', textAlign: 'left', alignItems: 'stretch', '&:focus-visible': { outline: `2px solid ${amber}`, outlineOffset: -2 } }}>
        <Box sx={{ width: 128, flexShrink: 0, bgcolor: stage }}>
          <img src={`/media/${alert.snapshot}`} alt="" loading="lazy" style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block', minHeight: 84 }} />
        </Box>
        <Box sx={{ p: 1.5, minWidth: 0, flexGrow: 1 }}>
          <Stack direction="row" spacing={1} alignItems="center">
            <Typography fontWeight={600} sx={tabular}>{isFile ? `At ${fmtClock(alert.video_time)}` : fmtTime(alert.created_at)}</Typography>
            <Chip size="small" label={label[alert.status]} color={REVIEW_COLOR[alert.status]} variant={alert.status === 'new' ? 'filled' : 'outlined'} />
          </Stack>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, display: '-webkit-box', WebkitLineClamp: 3, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
            {alert.ai?.explanation || alert.title}
          </Typography>
        </Box>
      </ButtonBase>
      <Stack direction="row" spacing={1} sx={{ px: 1.5, py: 1, borderTop: `1px solid ${line}`, alignItems: 'center' }}>
        <Typography variant="caption" color="text.secondary" flexGrow={1} sx={tabular}>
          {alert.ai?.confidence != null ? `AI confidence ${Math.round(alert.ai.confidence * 100)}%` : ''}
          {alert.details?.clips > 1 ? `, flagged ${alert.details.clips} times from ${fmtClock(alert.details.t_from)} to ${fmtClock(alert.details.t_to)}` : ''}
        </Typography>
        <Button size="small" variant={alert.status === 'confirmed' ? 'contained' : 'outlined'} color="error"
          onClick={() => onReview(alert, alert.status === 'confirmed' ? 'new' : 'confirmed')}>
          {alert.status === 'confirmed' ? 'Confirmed' : theft ? 'Confirm theft' : 'Confirm'}
        </Button>
        <Button size="small" variant={alert.status === 'rejected' ? 'contained' : 'outlined'} color="inherit"
          onClick={() => onReview(alert, alert.status === 'rejected' ? 'new' : 'rejected')}>
          {theft ? 'Not a theft' : 'Dismiss'}
        </Button>
      </Stack>
    </Card>
  )
}

/* ---------------------------------------------------------------- the page */

export default function Workspace({ camera, alerts, live, notify, loadCameras, setAlerts, goTo, onBack }) {
  const isFile = camera.kind === 'file'
  const stat = live.stats[camera.id]
  const engine = live.engine
  const state = cameraState(camera, stat)
  const active = ['waking', 'scanning', 'finishing', 'running', 'starting', 'reconnecting'].includes(state)
  const mine = useMemo(() => alerts.filter((a) => a.camera_id === camera.id)
    .sort((a, b) => (isFile ? a.video_time - b.video_time : b.id - a.id)), [alerts, camera.id, isFile])

  const [selected, setSelected] = useState(null)
  const [timeline, setTimeline] = useState({ duration_s: camera.duration_s, checks: [] })
  const [editingZones, setEditingZones] = useState(false)
  const [ask, setAsk] = useState(null)          // 'rescan' | 'delete'
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let gone = false
    const load = () => api.get(`/cameras/${camera.id}/timeline`).then((t) => { if (!gone) setTimeline(t) }).catch(() => {})
    load()
    const timer = active && isFile ? setInterval(load, 2000) : null
    return () => { gone = true; clearInterval(timer) }
  }, [camera.id, active, isFile, state])

  // the alert shown must still exist (a new scan replaces the previous results)
  const current = mine.find((a) => a.id === selected) || null
  useEffect(() => { if (selected && !current) setSelected(null) }, [selected, current])
  // when a scan ends with results, show the first one
  useEffect(() => { if (state === 'finished' && mine.length && selected == null) setSelected(mine[0].id) }, [state])  // eslint-disable-line react-hooks/exhaustive-deps

  const call = async (fn) => {
    setBusy(true)
    try { await fn(); await loadCameras() } catch (e) { notify(e.message, 'error'); loadCameras() } finally { setBusy(false) }
  }
  const start = () => call(async () => {
    setSelected(null)
    if (!camera.rules.length) await api.post(`/cameras/${camera.id}/quick-rule`, { use_case: 'VOL-01' })
    await api.post(`/cameras/${camera.id}/start`)
  })
  const stop = () => call(() => api.post(`/cameras/${camera.id}/stop`))
  const remove = () => call(async () => { await api.del(`/cameras/${camera.id}`); onBack() })
  const review = async (alert, status) => {
    try {
      const updated = await api.patch(`/alerts/${alert.id}`, { status })
      setAlerts((list) => list.map((a) => (a.id === updated.id ? updated : a)))
    } catch (e) { notify(e.message, 'error') }
  }

  const looksFor = camera.rules.length ? camera.rules.map((r) => r.name) : ['Product hidden in a pocket, clothing or personal bag']
  const area = camera.zones?.length ? camera.zones.map((z) => z.name).join(', ') : 'Whole image'
  const summary = stat?.summary
  const toReview = mine.filter((a) => a.status === 'new').length
  // the words follow what is being looked for: thefts by default, anything else is an "alert"
  const theft = camera.rules.every((r) => r.use_case === 'VOL-01')
  const noun = (n) => (theft ? `suspected theft${n === 1 ? '' : 's'}` : `alert${n === 1 ? '' : 's'}`)

  return (
    <Stack spacing={2.5}>
      <Stack direction="row" spacing={1} alignItems="center">
        <Button startIcon={<BackIcon />} onClick={onBack} color="inherit" sx={{ ml: -1 }}>Videos</Button>
        <Box flexGrow={1} />
        <Tooltip title={isFile ? 'Delete this video and its results' : 'Delete this camera and its alerts'}>
          <span><IconButton onClick={() => setAsk('delete')} disabled={busy} aria-label="Delete"><DeleteIcon /></IconButton></span>
        </Tooltip>
      </Stack>
      <Box>
        <Typography variant="h4" sx={{ overflowWrap: 'anywhere' }}>{camera.name}</Typography>
        <Typography color="text.secondary" sx={tabular}>
          {isFile ? `Recorded video${camera.duration_s ? `, ${fmtClock(camera.duration_s)} long` : ''}` : 'Live camera'}
        </Typography>
      </Box>

      <Box sx={{ display: 'grid', gap: 3, gridTemplateColumns: { xs: '1fr', lg: 'minmax(0, 1.65fr) minmax(340px, 1fr)' }, alignItems: 'start' }}>
        {/* left: the picture and the line of time */}
        <Stack spacing={2}>
          <Viewer camera={camera} state={state} stat={stat} engine={engine} alert={current} />
          {isFile && (
            <Timeline duration={timeline.duration_s} checks={timeline.checks} alerts={mine} selected={selected}
              onSelect={setSelected} progress={active ? (stat?.progress ?? 0) : null} />
          )}
          {current && (
            <Stack direction="row" spacing={2} alignItems="center">
              <Typography variant="body2" color="text.secondary" flexGrow={1}>{current.ai?.explanation}</Typography>
              <Button size="small" onClick={() => setSelected(null)} color="inherit">Close</Button>
            </Stack>
          )}
        </Stack>

        {/* right: what to do, what is happening, what was found */}
        <Stack spacing={2.5}>
          <Card sx={{ p: 2.5 }}>
            {!active && (
              <Stack spacing={2}>
                <Box>
                  <Typography variant="subtitle2" color="text.secondary">This {isFile ? 'scan' : 'camera'} looks for</Typography>
                  {looksFor.map((name) => <Typography key={name} fontWeight={600}>{name}</Typography>)}
                  <Typography variant="body2" color="text.secondary" mt={0.5}>Area watched: {area}</Typography>
                </Box>
                {state === 'error' && <MuiAlert severity="error">{stat?.detail || 'The scan stopped on an error.'}</MuiAlert>}
                {state === 'finished' && summary && (
                  <MuiAlert severity={toReview ? 'warning' : 'success'} icon={false}>
                    <Typography fontWeight={600}>
                      {!mine.length ? (theft ? 'No suspected theft found' : 'Nothing found')
                        : toReview ? `${toReview} ${noun(toReview)} to review`
                          : `${mine.length} ${noun(mine.length)}, all reviewed`}
                    </Typography>
                    <Typography variant="body2" sx={tabular}>
                      {fmtClock(summary.video_s)} of video scanned in {fmtClock(summary.took_s)}. People were looked for on
                      {summary.detector === 'gpu'
                        ? (summary.frames_looked < summary.frames ? ` ${number(summary.frames_looked)} of the ${number(summary.frames)} frames, on the GPU` : ` all ${number(summary.frames)} frames, on the GPU`)
                        : ` ${number(summary.frames)} frames, on this server`},
                      and the AI examined {number(summary.ai_checks)} clip{summary.ai_checks === 1 ? '' : 's'}
                      {summary.positives > mine.length ? `; the ${summary.positives} it flagged are grouped by incident` : ''}.
                    </Typography>
                  </MuiAlert>
                )}
                {state === 'finished' && summary?.gpu_cost != null && <ScanCost summary={summary} />}
                <Button variant="contained" size="large" disabled={busy}
                  startIcon={mine.length || state === 'finished' || state === 'error' ? <ReplayIcon /> : <PlayIcon />}
                  onClick={() => (isFile && mine.length ? setAsk('rescan') : start())}>
                  {isFile ? (mine.length || state === 'finished' || state === 'error' ? 'Scan again' : 'Start scan') : 'Start watching'}
                </Button>
                <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                  <Button size="small" onClick={() => setEditingZones(true)}>Draw the area to watch</Button>
                  <Button size="small" onClick={() => goTo('rules')}>Other things to detect</Button>
                </Stack>
              </Stack>
            )}
            {active && (
              <Stack spacing={2.5}>
                {isFile ? <ScanSteps state={state} stat={stat} engine={engine} /> : (
                  <Box>
                    <Typography fontWeight={600}>{state === 'running' ? 'Watching' : state === 'reconnecting' ? 'Reconnecting to the camera' : 'Starting'}</Typography>
                    <Typography variant="body2" color="text.secondary" sx={tabular}>
                      {stat ? `${stat.persons} ${stat.persons === 1 ? 'person' : 'people'} in view. Each one is examined every 2 seconds. ${number(stat.ai_done)} clips examined so far.` : 'Connecting…'}
                    </Typography>
                    {stat?.detail && <Typography variant="body2" color="warning.main" mt={0.5}>{stat.detail}</Typography>}
                  </Box>
                )}
                <Button variant="outlined" color="inherit" startIcon={<StopIcon />} onClick={stop} disabled={busy}>
                  {isFile ? 'Stop the scan' : 'Stop watching'}
                </Button>
              </Stack>
            )}
          </Card>

          <Box>
            <Stack direction="row" alignItems="baseline" spacing={1} mb={1.5}>
              <Typography variant="h6">{theft ? 'Suspected thefts' : 'Alerts'}</Typography>
              {mine.length > 0 && <Typography color="text.secondary">{toReview ? `${toReview} to review` : 'all reviewed'}</Typography>}
            </Stack>
            {mine.length === 0 ? (
              <Typography color="text.secondary">
                {active ? 'Nothing so far. Alerts appear here as the scan finds them.'
                  : state === 'finished' ? 'Nothing was flagged in this video.'
                    : theft ? `Start the ${isFile ? 'scan' : 'camera'}: each moment where someone appears to hide a product is listed here, with its video extract.`
                      : `Start the ${isFile ? 'scan' : 'camera'}: each moment that matches is listed here, with its video extract.`}
              </Typography>
            ) : (
              <Stack spacing={1.5}>
                {mine.map((a) => (
                  <AlertRow key={a.id} alert={a} isFile={isFile} selected={selected === a.id}
                    onSelect={() => setSelected(a.id)} onReview={review} />
                ))}
              </Stack>
            )}
          </Box>
        </Stack>
      </Box>

      {editingZones && (
        <ZoneEditor camera={camera} notify={notify} onClose={() => setEditingZones(false)}
          onSaved={() => { setEditingZones(false); loadCameras() }} />
      )}
      <Dialog open={!!ask} onClose={() => setAsk(null)}>
        <DialogTitle>{ask === 'delete' ? `Delete "${camera.name}"?` : 'Scan this video again?'}</DialogTitle>
        <DialogContent>
          <DialogContentText>
            {ask === 'delete'
              ? `The ${isFile ? 'video' : 'camera'}, its ${mine.length} alert${mine.length === 1 ? '' : 's'} and their video extracts are deleted. This cannot be undone.`
              : `The ${mine.length} result${mine.length === 1 ? '' : 's'} of the previous scan, with ${mine.length === 1 ? 'its' : 'their'} review, will be replaced by the new ones.`}
          </DialogContentText>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setAsk(null)} color="inherit">Cancel</Button>
          <Button variant="contained" color={ask === 'delete' ? 'error' : 'primary'}
            onClick={() => { const what = ask; setAsk(null); what === 'delete' ? remove() : start() }}>
            {ask === 'delete' ? 'Delete' : 'Scan again'}
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  )
}
