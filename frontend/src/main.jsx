import React, { useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Alert as MuiAlert, Badge, BottomNavigation, BottomNavigationAction, Box, Button, ButtonBase, Card, CardContent,
  Container, CssBaseline, LinearProgress, Paper, Snackbar, Stack, TextField, ThemeProvider, Typography, useMediaQuery,
} from '@mui/material'
import VideoIcon from '@mui/icons-material/VideoLibraryOutlined'
import AlertIcon from '@mui/icons-material/NotificationsNoneOutlined'
import RulesIcon from '@mui/icons-material/TuneOutlined'
import GpuIcon from '@mui/icons-material/MemoryOutlined'
import { api, ENGINE_LABEL, fmtClock, isVideo, useLive } from './api'
import { amber, ink, theme } from './theme'
import { Mark } from './components/Mark'
import Home from './pages/Home'
import Workspace from './pages/Workspace'
import Rules from './pages/Rules'
import Alerts from './pages/Alerts'
import AISettings from './pages/AISettings'

const NAV = [
  { key: 'home', label: 'Videos', icon: <VideoIcon /> },
  { key: 'alerts', label: 'Alerts', icon: <AlertIcon /> },
  { key: 'rules', label: 'Rules', icon: <RulesIcon /> },
  { key: 'gpu', label: 'GPU', icon: <GpuIcon /> },
]
const ENGINE_DOT = { off: '#7C879B', asleep: '#7C879B', waking: amber, testing: amber, ready: '#35C28A', failed: '#F0705F' }

function Login({ onDone }) {
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e) => {
    e.preventDefault()
    setBusy(true); setError('')
    try { await api.post('/login', { password }); onDone() } catch (err) { setError(err.message) } finally { setBusy(false) }
  }
  return (
    <Box sx={{ minHeight: '100vh', bgcolor: ink, display: 'flex', alignItems: 'center' }}>
      <Container maxWidth="xs">
        <Stack direction="row" spacing={1.5} alignItems="center" mb={3}>
          <Mark size={34} />
          <Typography variant="h4" color="#fff">FrameSense</Typography>
        </Stack>
        <Card>
          <CardContent component="form" onSubmit={submit} sx={{ p: 3 }}>
            <Stack spacing={2}>
              <Typography color="text.secondary">Video analysis for store security. Enter the password to continue.</Typography>
              <TextField autoFocus type="password" label="Password" value={password}
                onChange={(e) => setPassword(e.target.value)} error={!!error} helperText={error} />
              <Button type="submit" variant="contained" size="large" disabled={busy || !password}>Sign in</Button>
            </Stack>
          </CardContent>
        </Card>
      </Container>
    </Box>
  )
}

function Root() {
  const [session, setSession] = useState(null)
  const check = useCallback(() => api.get('/session').then(setSession).catch(() => setSession({ authenticated: true })), [])
  useEffect(() => { check() }, [check])
  return (
    <ThemeProvider theme={theme}>
      <CssBaseline />
      {session && (session.authenticated ? <App /> : <Login onDone={check} />)}
    </ThemeProvider>
  )
}

function GpuStatus({ engine, onClick }) {
  if (!engine) return null
  const working = engine.state === 'waking' || engine.state === 'testing'
  return (
    <ButtonBase onClick={onClick} sx={{
      width: '100%', justifyContent: 'flex-start', textAlign: 'left', px: 2, py: 1.5, borderRadius: 1.5,
      bgcolor: 'rgba(255,255,255,0.06)', '&:hover': { bgcolor: 'rgba(255,255,255,0.1)' },
    }}>
      <Box sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: ENGINE_DOT[engine.state], mr: 1.5, flexShrink: 0 }} />
      <Box>
        <Typography variant="body2" color="#fff" fontWeight={600} lineHeight={1.3}>
          GPU {ENGINE_LABEL[engine.state].toLowerCase()}{working ? ` ${fmtClock(engine.elapsed_s || 0)}` : ''}
        </Typography>
        <Typography variant="caption" color="rgba(255,255,255,0.6)">
          {engine.state === 'off' ? 'Connect it to analyse videos' : engine.state === 'asleep' ? 'Wakes when a scan starts' : engine.model}
        </Typography>
      </Box>
    </ButtonBase>
  )
}

function App() {
  const [view, setView] = useState('home')
  const [openId, setOpenId] = useState(null)          // the video or camera whose workspace is shown
  const [cameras, setCameras] = useState([])
  const [alerts, setAlerts] = useState([])
  const [toast, setToast] = useState(null)
  const [uploading, setUploading] = useState(null)    // { name, progress }
  const [rulesVersion, setRulesVersion] = useState(0)
  const [dragging, setDragging] = useState(false)
  const wide = useMediaQuery('(min-width:900px)')
  const picker = useRef(null)

  const loadCameras = useCallback(() => api.get('/cameras').then(setCameras).catch(() => {}), [])
  const loadAlerts = useCallback(() => api.get('/alerts?limit=300').then(setAlerts).catch(() => {}), [])
  useEffect(() => { loadCameras(); loadAlerts() }, [loadCameras, loadAlerts])
  const notify = useCallback((message, severity = 'success') => setToast({ title: message, severity }), [])

  const goTo = useCallback((key) => { setOpenId(null); setView(key); window.scrollTo(0, 0) }, [])
  const open = useCallback((id) => { setView('home'); setOpenId(id); window.scrollTo(0, 0) }, [])

  // A video goes straight in: upload, then its own page, ready to scan.
  const uploadVideo = useCallback(async (file) => {
    if (!file) return
    if (!isVideo(file)) return notify('This file is not a video (mp4, mov, avi, mkv, webm).', 'error')
    const name = file.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ').slice(0, 60)
    const form = new FormData()
    form.append('name', name); form.append('file', file)
    setUploading({ name, progress: 0 })
    try {
      const camera = await api.upload('/cameras/upload', form, (p) => setUploading({ name, progress: p }))
      await loadCameras()
      open(camera.id)
    } catch (e) {
      notify(e.message, 'error'); loadCameras()
    } finally { setUploading(null) }
  }, [loadCameras, notify, open])

  // Drop a video anywhere on the page.
  useEffect(() => {
    let depth = 0
    const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files')
    const enter = (e) => { if (hasFiles(e)) { depth += 1; setDragging(true) } }
    const leave = (e) => { if (hasFiles(e)) { depth = Math.max(depth - 1, 0); if (!depth) setDragging(false) } }
    const over = (e) => { if (hasFiles(e)) e.preventDefault() }   // also stops the browser from opening the file
    const drop = (e) => {
      if (!hasFiles(e)) return
      e.preventDefault(); depth = 0; setDragging(false)
      uploadVideo(e.dataTransfer.files?.[0])
    }
    window.addEventListener('dragenter', enter); window.addEventListener('dragleave', leave)
    window.addEventListener('dragover', over); window.addEventListener('drop', drop)
    return () => {
      window.removeEventListener('dragenter', enter); window.removeEventListener('dragleave', leave)
      window.removeEventListener('dragover', over); window.removeEventListener('drop', drop)
    }
  }, [uploadVideo])

  const live = useLive((m) => {
    if (m.type === 'alert') {
      setAlerts((a) => (a.some((x) => x.id === m.alert.id) ? a : [m.alert, ...a]))
    } else if (m.type === 'alert_clip') {
      setAlerts((a) => a.map((x) => (x.id === m.id ? { ...x, clip: m.clip } : x)))
    } else if (m.type === 'changed' || m.type === 'resync') {
      // Shared data was edited (possibly from another device) or events may have been missed: reload it.
      const all = m.type === 'resync'
      if (all || m.scope === 'cameras' || m.scope === 'rules') loadCameras()   // a camera lists its active rules
      if (all || m.scope === 'alerts') loadAlerts()
      if (all || m.scope === 'rules') setRulesVersion((v) => v + 1)
    }
  })

  const pending = alerts.filter((a) => a.status === 'new').length
  const camera = cameras.find((c) => c.id === openId)
  const shared = { cameras, alerts, live, loadCameras, loadAlerts, setAlerts, notify, goTo, open, rulesVersion }
  const pickVideo = () => picker.current?.click()

  const page = camera ? (
    <Workspace key={camera.id} camera={camera} {...shared} onBack={() => setOpenId(null)} />
  ) : view === 'home' ? (
    <Home {...shared} uploading={uploading} pickVideo={pickVideo} />
  ) : view === 'alerts' ? <Alerts {...shared} />
    : view === 'rules' ? <Rules {...shared} />
      : <AISettings {...shared} />

  return (
    <Box sx={{ display: 'flex', minHeight: '100vh' }}>
      <input ref={picker} type="file" hidden accept="video/*,.mkv,.avi,.mov"
        onChange={(e) => { uploadVideo(e.target.files?.[0]); e.target.value = '' }} />

      {wide && (
        <Box component="nav" sx={{
          width: 232, flexShrink: 0, bgcolor: ink, color: '#fff', position: 'sticky', top: 0, height: '100vh',
          display: 'flex', flexDirection: 'column', p: 2,
        }}>
          <Stack direction="row" spacing={1.25} alignItems="center" sx={{ px: 1, py: 1.5, mb: 2 }}>
            <Mark />
            <Typography variant="h6" fontSize="1.15rem">FrameSense</Typography>
          </Stack>
          <Stack spacing={0.5} flexGrow={1}>
            {NAV.map((n) => {
              const active = view === n.key
              return (
                <ButtonBase key={n.key} onClick={() => goTo(n.key)} aria-current={active ? 'page' : undefined} sx={{
                  justifyContent: 'flex-start', gap: 1.5, px: 1.5, py: 1.1, borderRadius: 1.5, fontSize: '0.95rem',
                  fontWeight: active ? 600 : 500, color: active ? '#fff' : 'rgba(255,255,255,0.68)',
                  bgcolor: active ? 'rgba(255,255,255,0.1)' : 'transparent', position: 'relative',
                  '&:hover': { bgcolor: 'rgba(255,255,255,0.08)', color: '#fff' },
                  '&:focus-visible': { outline: `2px solid ${amber}`, outlineOffset: 2 },
                  '&::before': active ? {
                    content: '""', position: 'absolute', left: -16, top: 8, bottom: 8, width: 4, bgcolor: amber, borderRadius: 2,
                  } : undefined,
                }}>
                  {n.icon}
                  <Box flexGrow={1} textAlign="left">{n.label}</Box>
                  {n.key === 'alerts' && pending > 0 && (
                    <Box sx={{ bgcolor: 'error.main', color: '#fff', borderRadius: 5, px: 1, fontSize: 12, fontWeight: 600, lineHeight: '20px' }}>
                      {pending > 99 ? '99+' : pending}
                    </Box>
                  )}
                </ButtonBase>
              )
            })}
          </Stack>
          <GpuStatus engine={live.engine} onClick={() => goTo('gpu')} />
          <Typography variant="caption" sx={{ px: 1, pt: 1.5, color: live.connected ? 'rgba(255,255,255,0.5)' : amber }}>
            {live.connected ? 'Connected' : 'Reconnecting…'}
          </Typography>
        </Box>
      )}

      <Box component="main" sx={{ flexGrow: 1, minWidth: 0, pb: wide ? 0 : 9 }}>
        {!wide && (
          <Stack direction="row" spacing={1} alignItems="center" sx={{ bgcolor: ink, color: '#fff', px: 2, py: 1.25, position: 'sticky', top: 0, zIndex: 10 }}>
            <Mark size={22} />
            <Typography fontWeight={600} flexGrow={1}>FrameSense</Typography>
            {live.engine && (
              <ButtonBase onClick={() => goTo('gpu')} sx={{ gap: 0.75, fontSize: 13, color: 'rgba(255,255,255,0.85)' }}>
                <Box sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: ENGINE_DOT[live.engine.state] }} />
                GPU {ENGINE_LABEL[live.engine.state].toLowerCase()}
              </ButtonBase>
            )}
          </Stack>
        )}
        <Container maxWidth="xl" sx={{ py: { xs: 2, md: 4 }, px: { xs: 2, md: 4 } }}>{page}</Container>
      </Box>

      {!wide && (
        <Paper elevation={0} sx={{ position: 'fixed', bottom: 0, left: 0, right: 0, zIndex: 10, borderTop: 1, borderColor: 'divider' }}>
          <BottomNavigation showLabels value={camera ? 'home' : view} onChange={(_, v) => goTo(v)}>
            {NAV.map((n) => (
              <BottomNavigationAction key={n.key} value={n.key} label={n.label}
                icon={n.key === 'alerts' ? <Badge badgeContent={pending} color="error" max={99}>{n.icon}</Badge> : n.icon} />
            ))}
          </BottomNavigation>
        </Paper>
      )}

      {dragging && (
        <Box sx={{
          position: 'fixed', inset: 0, zIndex: 2000, pointerEvents: 'none', display: 'flex', alignItems: 'center',
          justifyContent: 'center', bgcolor: 'rgba(16, 27, 51, 0.9)',
        }}>
          <Box sx={{ border: `2px dashed ${amber}`, borderRadius: 3, px: 6, py: 5, textAlign: 'center' }}>
            <Typography variant="h5" color="#fff">Drop the video to analyse it</Typography>
          </Box>
        </Box>
      )}
      {uploading && (
        <Paper elevation={6} sx={{ position: 'fixed', bottom: wide ? 24 : 80, right: 24, left: wide ? 'auto' : 24, zIndex: 1500, p: 2, width: wide ? 360 : 'auto' }}>
          <Typography variant="subtitle2" noWrap>Uploading {uploading.name}</Typography>
          <LinearProgress variant="determinate" value={uploading.progress * 100} color="secondary" sx={{ my: 1 }} />
          <Typography variant="caption" color="text.secondary">
            {uploading.progress < 1 ? `${Math.round(uploading.progress * 100)}%` : 'Preparing the video…'}
          </Typography>
        </Paper>
      )}
      <Snackbar open={!!toast} autoHideDuration={6000} onClose={() => setToast(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: wide ? 'right' : 'center' }} sx={{ mb: wide ? 0 : 8 }}>
        {toast ? <MuiAlert variant="filled" onClose={() => setToast(null)} severity={toast.severity}>{toast.title}</MuiAlert> : undefined}
      </Snackbar>
    </Box>
  )
}

createRoot(document.getElementById('root')).render(<Root />)
