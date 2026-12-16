import React, { useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Alert as MuiAlert, AppBar, Badge, Box, Button, Card, CardContent, Chip, Container, CssBaseline, Snackbar,
  Stack, Tab, Tabs, TextField, ThemeProvider, Toolbar, Typography, createTheme,
} from '@mui/material'
import { api, ENGINE_COLOR, ENGINE_LABEL, isVideo, useLive } from './api'
import Dashboard from './pages/Dashboard'
import Cameras from './pages/Cameras'
import Rules from './pages/Rules'
import Alerts from './pages/Alerts'
import AISettings from './pages/AISettings'

const theme = createTheme({
  palette: { primary: { main: '#0f4c81' }, background: { default: '#f4f6f8' } },
  shape: { borderRadius: 10 },
  typography: { fontFamily: 'Inter, system-ui, "Segoe UI", Roboto, sans-serif', h6: { fontWeight: 600 } },
})

const TABS = ['Dashboard', 'Cameras', 'Rules', 'Alerts', 'AI engine']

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
    <Container maxWidth="xs" sx={{ pt: 14 }}>
      <Card variant="outlined">
        <CardContent component="form" onSubmit={submit}>
          <Stack spacing={2}>
            <Typography variant="h6">FrameSense</Typography>
            <TextField autoFocus type="password" label="Password" value={password}
              onChange={(e) => setPassword(e.target.value)} error={!!error} helperText={error} />
            <Button type="submit" variant="contained" disabled={busy || !password}>Sign in</Button>
          </Stack>
        </CardContent>
      </Card>
    </Container>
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

function App() {
  const [tab, setTab] = useState(0)
  const [cameras, setCameras] = useState([])
  const [alerts, setAlerts] = useState([])
  const [toast, setToast] = useState(null)

  const loadCameras = useCallback(() => api.get('/cameras').then(setCameras).catch(() => {}), [])
  const loadAlerts = useCallback(() => api.get('/alerts?limit=200').then(setAlerts).catch(() => {}), [])
  useEffect(() => { loadCameras(); loadAlerts() }, [loadCameras, loadAlerts])

  const [rulesVersion, setRulesVersion] = useState(0)
  const [droppedFile, setDroppedFile] = useState(null)
  const [dragging, setDragging] = useState(false)

  // Drop a video anywhere on the page: opens the "add source" dialog with the file ready to send.
  useEffect(() => {
    let depth = 0
    const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files')
    const enter = (e) => { if (hasFiles(e)) { depth += 1; setDragging(true) } }
    const leave = (e) => { if (hasFiles(e)) { depth = Math.max(depth - 1, 0); if (!depth) setDragging(false) } }
    const over = (e) => { if (hasFiles(e)) e.preventDefault() }   // also stops the browser from opening the file
    const drop = (e) => {
      if (!hasFiles(e)) return
      e.preventDefault(); depth = 0; setDragging(false)
      const file = e.dataTransfer.files?.[0]
      if (!isVideo(file)) return notify('This file is not a video (mp4, mov, avi, mkv, webm).', 'error')
      setDroppedFile(file); setTab(1)
    }
    window.addEventListener('dragenter', enter); window.addEventListener('dragleave', leave)
    window.addEventListener('dragover', over); window.addEventListener('drop', drop)
    return () => {
      window.removeEventListener('dragenter', enter); window.removeEventListener('dragleave', leave)
      window.removeEventListener('dragover', over); window.removeEventListener('drop', drop)
    }
  }, [])  // eslint-disable-line react-hooks/exhaustive-deps
  const live = useLive((m) => {
    if (m.type === 'alert') {
      setAlerts((a) => (a.some((x) => x.id === m.alert.id) ? a : [m.alert, ...a]))
      setToast(m.alert)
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
  const notify = useCallback((message, severity = 'success') => setToast({ title: message, severity, plain: true }), [])
  const pending = alerts.filter((a) => a.status === 'new').length
  const shared = { cameras, alerts, live, loadCameras, loadAlerts, setAlerts, notify, goTo: setTab, rulesVersion }

  return (
    <>
      <AppBar position="sticky" elevation={0}>
        <Toolbar sx={{ columnGap: 3, flexWrap: 'wrap', justifyContent: 'space-between' }}>
          <Typography variant="h6" sx={{ py: { xs: 1, md: 0 } }}>FrameSense</Typography>
          <Tabs value={tab} onChange={(_, v) => { setTab(v); loadCameras() }} textColor="inherit"
            variant="scrollable" scrollButtons="auto" allowScrollButtonsMobile
            TabIndicatorProps={{ style: { background: '#fff' } }}
            sx={{ flexGrow: 1, order: { xs: 3, md: 0 }, width: { xs: '100%', md: 'auto' }, minWidth: 0,
              '& .MuiTabs-scrollButtons.Mui-disabled': { opacity: 0.3 } }}>
            {TABS.map((t, i) => (
              <Tab key={t} label={i === 3 ? <Badge badgeContent={pending} color="error" max={99}>{t}&nbsp;&nbsp;</Badge> : t} />
            ))}
          </Tabs>
          <Stack direction="row" spacing={1} alignItems="center">
            {live.engine && live.engine.state !== 'off' && (
              <Chip size="small" onClick={() => setTab(4)} color={ENGINE_COLOR[live.engine.state]}
                label={`GPU: ${ENGINE_LABEL[live.engine.state].toLowerCase()}`}
                sx={live.engine.state === 'asleep' ? { bgcolor: 'rgba(255,255,255,0.18)', color: '#fff' } : undefined} />
            )}
            <Chip size="small" label={live.connected ? 'Live' : 'Offline'}
              color={live.connected ? 'success' : 'default'} />
          </Stack>
        </Toolbar>
      </AppBar>
      <Container maxWidth="xl" sx={{ py: { xs: 2, md: 3 } }}>
        <Box hidden={tab !== 0}>{tab === 0 && <Dashboard {...shared} />}</Box>
        {tab === 1 && <Cameras {...shared} droppedFile={droppedFile} clearDropped={() => setDroppedFile(null)} />}
        {tab === 2 && <Rules {...shared} />}
        {tab === 3 && <Alerts {...shared} />}
        {tab === 4 && <AISettings {...shared} />}
      </Container>
      {dragging && (
        <Box sx={{
          position: 'fixed', inset: 0, zIndex: 2000, pointerEvents: 'none', display: 'flex', alignItems: 'center',
          justifyContent: 'center', bgcolor: 'rgba(15, 76, 129, 0.82)', border: '4px dashed #fff',
        }}>
          <Typography variant="h5" color="#fff" textAlign="center" px={2}>Drop the video to add it as a source</Typography>
        </Box>
      )}
      <Snackbar open={!!toast} autoHideDuration={6000} onClose={() => setToast(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}>
        {toast ? (
          <MuiAlert variant="filled" onClose={() => setToast(null)}
            severity={toast.plain ? toast.severity : toast.severity === 'critical' ? 'error' : toast.severity}>
            {toast.plain ? toast.title : `${toast.use_case} — ${toast.title}`}
          </MuiAlert>
        ) : undefined}
      </Snackbar>
    </>
  )
}

createRoot(document.getElementById('root')).render(<Root />)
