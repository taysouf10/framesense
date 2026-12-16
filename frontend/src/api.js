import { useEffect, useRef, useState } from 'react'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function request(method, path, body, isForm = false) {
  const send = () => fetch('/api' + path, {
    method,
    headers: body && !isForm ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? (isForm ? body : JSON.stringify(body)) : undefined,
  })
  // A sleeping or restarting server answers 502/503 for a few seconds: wait and try again.
  let res
  for (let attempt = 0; ; attempt += 1) {
    res = await send().catch(() => null)
    if (res && ![502, 503, 504].includes(res.status)) break
    if (attempt >= 6) {
      if (!res) throw new Error('Server unreachable. Check your connection and try again.')
      throw new Error('The server is starting up. Try again in a few seconds.')
    }
    await sleep(2500)
  }
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const d = data?.detail
    const msg = typeof d === 'string' ? d
      : d?.errors?.length ? d.errors.join(' ')
      : Array.isArray(d) ? d.map((e) => e.msg).join(' ')
      : `Error ${res.status}`
    throw new Error(msg)
  }
  return data
}

export const api = {
  get: (p) => request('GET', p),
  post: (p, b) => request('POST', p, b),
  put: (p, b) => request('PUT', p, b),
  patch: (p, b) => request('PATCH', p, b),
  del: (p) => request('DELETE', p),
  /** Multipart upload with progress (0..1) reported through onProgress. */
  upload: (p, form, onProgress) => new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api' + p)
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total)
    xhr.onload = () => {
      let data = null
      try { data = JSON.parse(xhr.responseText) } catch { /* not JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(data)
      reject(new Error(typeof data?.detail === 'string' ? data.detail : `Error ${xhr.status}`))
    }
    xhr.onerror = () => reject(new Error('Connection lost during the upload'))
    xhr.send(form)
  }),
}

/**
 * Live channel: camera statistics, new alerts and AI analyses pushed by the backend.
 * `onEvent` also receives {type: 'changed', scope} when another page or device edits shared data,
 * and {type: 'resync'} whenever the page may have missed events (connection restored, tab shown again).
 */
export function useLive(onEvent) {
  const [stats, setStats] = useState({})
  const [checks, setChecks] = useState([])
  const [connected, setConnected] = useState(false)
  const [engine, setEngine] = useState(null)      // the AI model server: off, asleep, waking, testing, ready, failed
  const handler = useRef(onEvent)
  handler.current = onEvent

  useEffect(() => {
    let ws, timer, ping, hideTimer, closed = false, parked = false
    const resync = () => {
      api.get('/status').then((s) => setStats(s.cameras)).catch(() => {})
      api.get('/ai/status').then(setEngine).catch(() => {})
      handler.current?.({ type: 'resync' })
    }
    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${location.host}/ws`)
      ws.onopen = () => {
        setConnected(true)
        ping = setInterval(() => ws.readyState === 1 && ws.send('ping'), 20000)
        resync()
      }
      ws.onmessage = (e) => {
        const m = JSON.parse(e.data)
        if (m.type === 'stats') setStats((s) => ({ ...s, [m.camera_id]: m }))
        else if (m.type === 'ai_check') setChecks((c) => [{ ...m, at: new Date() }, ...c].slice(0, 20))
        else if (m.type === 'ai_engine') setEngine(m)
        else handler.current?.(m)
      }
      ws.onclose = () => {
        setConnected(false)
        clearInterval(ping)
        if (!closed && !parked) timer = setTimeout(connect, 2000)
      }
    }
    connect()
    // Phones suspend background tabs and may silently drop the connection: catch up when shown again.
    // A tab left in the background releases its connection after 3 minutes, so a forgotten tab
    // does not keep a demo server (and its analysis) running.
    const onVisible = () => {
      if (document.visibilityState !== 'visible') {
        clearTimeout(hideTimer)
        hideTimer = setTimeout(() => { parked = true; ws?.close() }, 180000)
        return
      }
      clearTimeout(hideTimer)
      if (parked || (ws && ws.readyState > 1)) { parked = false; clearTimeout(timer); connect() } else resync()
    }
    document.addEventListener('visibilitychange', onVisible)
    window.addEventListener('pageshow', onVisible)
    const safety = setInterval(() => document.visibilityState === 'visible' && resync(), 30000)
    return () => {
      closed = true; clearTimeout(timer); clearTimeout(hideTimer); clearInterval(ping); clearInterval(safety)
      document.removeEventListener('visibilitychange', onVisible)
      window.removeEventListener('pageshow', onVisible)
      ws?.close()
    }
  }, [])

  // While the GPU starts, ask for its status every two seconds: the live channel only speaks when a
  // step changes, and the pages show the time elapsed.
  const starting = engine?.state === 'waking' || engine?.state === 'testing'
  useEffect(() => {
    if (!starting) return undefined
    const poll = setInterval(() => api.get('/ai/status').then(setEngine).catch(() => {}), 2000)
    return () => clearInterval(poll)
  }, [starting])

  return { stats, checks, connected, engine, setEngine }
}

export const VIDEO_EXT = ['mp4', 'mov', 'avi', 'mkv', 'webm']
export const isVideo = (f) => !!f && (f.type.startsWith('video/') || VIDEO_EXT.includes(f.name.split('.').pop().toLowerCase()))

export const SEVERITY = { info: 'info', warning: 'warning', critical: 'error' }
export const STATE_LABEL = {
  starting: 'Starting', running: 'Analysing', reconnecting: 'Reconnecting',
  finished: 'Scan complete', stopped: 'Stopped', error: 'Error', ready: 'Ready to start',
  scanning: 'Scanning', finishing: 'Finishing AI checks', waking: 'Waking the GPU',
}
export const STATE_COLOR = {
  running: 'success', starting: 'default', reconnecting: 'warning',
  finished: 'default', stopped: 'default', error: 'error', ready: 'info', scanning: 'success', finishing: 'success', waking: 'warning',
}
/**
 * What a camera is doing. A recorded video that is not switched on is "ready": it waits for Start,
 * or "finished" once it has played to the end.
 */
export const cameraState = (camera, stat) => {
  const isFile = camera.kind === 'file'
  if (camera.enabled) {
    const state = stat?.state || 'starting'
    return isFile && state === 'running' ? 'scanning' : state
  }
  if (!isFile) return 'stopped'
  return ['finished', 'error'].includes(stat?.state) ? stat.state : 'ready'
}
export const fmtClock = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`
export const fmtTime = (iso) => new Date(iso).toLocaleString('en-GB', {
  day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
})

export const ENGINE_LABEL = {
  off: 'Not configured', asleep: 'Asleep', waking: 'Waking up', testing: 'Testing', ready: 'Ready', failed: 'Failed',
}
export const ENGINE_COLOR = {
  off: 'default', asleep: 'default', waking: 'warning', testing: 'warning', ready: 'success', failed: 'error',
}
export const minutes = (n) => `${n} minute${Number(n) === 1 ? '' : 's'}`
