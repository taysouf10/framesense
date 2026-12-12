import { useEffect, useRef, useState } from 'react'

async function request(method, path, body, isForm = false) {
  const res = await fetch('/api' + path, {
    method,
    headers: body && !isForm ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? (isForm ? body : JSON.stringify(body)) : undefined,
  })
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const d = data?.detail
    const msg = typeof d === 'string' ? d
      : d?.errors?.length ? d.errors.join(' ')
      : Array.isArray(d) ? d.map((e) => e.msg).join(' ')
      : `Erreur ${res.status}`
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
  upload: (p, form) => request('POST', p, form, true),
}

/** Live channel: camera statistics, new alerts and AI analyses pushed by the backend. */
export function useLive(onAlert) {
  const [stats, setStats] = useState({})
  const [checks, setChecks] = useState([])
  const [connected, setConnected] = useState(false)
  const handler = useRef(onAlert)
  handler.current = onAlert

  useEffect(() => {
    let ws, timer, ping, closed = false
    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${location.host}/ws`)
      ws.onopen = () => {
        setConnected(true)
        ping = setInterval(() => ws.readyState === 1 && ws.send('ping'), 20000)
      }
      ws.onmessage = (e) => {
        const m = JSON.parse(e.data)
        if (m.type === 'stats') setStats((s) => ({ ...s, [m.camera_id]: m }))
        else if (m.type === 'alert' || m.type === 'alert_clip') handler.current?.(m)
        else if (m.type === 'ai_check') setChecks((c) => [{ ...m, at: new Date() }, ...c].slice(0, 20))
      }
      ws.onclose = () => {
        setConnected(false)
        clearInterval(ping)
        if (!closed) timer = setTimeout(connect, 2000)
      }
    }
    connect()
    api.get('/status').then((s) => setStats(s.cameras)).catch(() => {})
    return () => { closed = true; clearTimeout(timer); clearInterval(ping); ws?.close() }
  }, [])

  return { stats, checks, connected }
}

export const SEVERITY = { info: 'info', warning: 'warning', critical: 'error' }
export const STATE_LABEL = {
  starting: 'Démarrage', running: 'Analyse en cours', reconnecting: 'Reconnexion',
  finished: 'Vidéo terminée', stopped: 'Arrêtée', error: 'Erreur',
}
export const STATE_COLOR = {
  running: 'success', starting: 'default', reconnecting: 'warning',
  finished: 'default', stopped: 'default', error: 'error',
}
export const fmtTime = (iso) => new Date(iso).toLocaleString('fr-FR', {
  day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
})
