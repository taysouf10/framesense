import React, { useState } from 'react'
import {
  Alert as MuiAlert, Box, Button, Card, CardContent, Chip, Grid2 as Grid, MenuItem, Stack, Table, TableBody,
  TableCell, TableHead, TableRow, TextField, Typography,
} from '@mui/material'
import { api, SEVERITY, fmtTime } from '../api'

const STATUS = { new: 'À vérifier', confirmed: 'Confirmée', rejected: 'Fausse alerte' }
const STATUS_COLOR = { new: 'warning', confirmed: 'success', rejected: 'default' }

function AlertCard({ alert, camera, onReview }) {
  const [showClip, setShowClip] = useState(false)
  const m = alert.details?.metrics || {}
  return (
    <Card variant="outlined">
      <Box sx={{ bgcolor: '#111', aspectRatio: '16 / 9' }}>
        {showClip && alert.clip ? (
          <video src={`/media/${alert.clip}`} controls autoPlay loop muted style={{ width: '100%', height: '100%' }} />
        ) : (
          <img src={`/media/${alert.snapshot}`} alt={alert.title} loading="lazy"
            style={{ width: '100%', height: '100%', objectFit: 'contain' }} />
        )}
      </Box>
      <CardContent>
        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          <Chip size="small" color={SEVERITY[alert.severity]} label={alert.use_case} />
          <Chip size="small" color={STATUS_COLOR[alert.status]} label={STATUS[alert.status]} />
          {alert.requires_review && <Chip size="small" variant="outlined" color="warning" label="Vérification humaine obligatoire" />}
        </Stack>
        <Typography fontWeight={600} mt={1}>{alert.title}</Typography>
        <Typography variant="body2" color="text.secondary">
          {fmtTime(alert.created_at)} · {camera?.name || `Caméra ${alert.camera_id}`}
        </Typography>
        {Object.keys(m).length > 0 && (
          <Typography variant="body2" mt={0.5}>
            Mesures : {Object.entries(m).map(([k, v]) => `${k} = ${v}`).join(' · ')}
          </Typography>
        )}
        {alert.ai && (
          <MuiAlert severity={alert.ai.detected ? 'info' : 'warning'} sx={{ mt: 1 }} icon={false}>
            <strong>IA{alert.ai.model ? ` (${alert.ai.model})` : ''} :</strong> {alert.ai.explanation}
            {alert.ai.confidence != null && ` — confiance ${Math.round(alert.ai.confidence * 100)} %, ${alert.ai.latency_s} s`}
          </MuiAlert>
        )}
        <Stack direction="row" spacing={1} mt={1.5} flexWrap="wrap" useFlexGap>
          <Button size="small" disabled={!alert.clip} onClick={() => setShowClip((s) => !s)}>
            {showClip ? "Voir l'image" : alert.clip ? "Voir l'extrait vidéo" : 'Extrait en préparation…'}
          </Button>
          <Box flexGrow={1} />
          {alert.status !== 'confirmed' && <Button size="small" color="success" variant="outlined" onClick={() => onReview(alert, 'confirmed')}>Confirmer</Button>}
          {alert.status !== 'rejected' && <Button size="small" color="inherit" variant="outlined" onClick={() => onReview(alert, 'rejected')}>Fausse alerte</Button>}
        </Stack>
      </CardContent>
    </Card>
  )
}

export default function Alerts({ alerts, cameras, setAlerts, notify }) {
  const [status, setStatus] = useState('all')
  const [useCase, setUseCase] = useState('all')

  const review = async (alert, next) => {
    try {
      const updated = await api.patch(`/alerts/${alert.id}`, { status: next })
      setAlerts((list) => list.map((a) => (a.id === updated.id ? updated : a)))
    } catch (e) { notify(e.message, 'error') }
  }

  const cases = [...new Set(alerts.map((a) => a.use_case))].sort()
  const shown = alerts.filter((a) => (status === 'all' || a.status === status) && (useCase === 'all' || a.use_case === useCase))
  const summary = cases.map((c) => {
    const rows = alerts.filter((a) => a.use_case === c)
    const ok = rows.filter((a) => a.status === 'confirmed').length
    const ko = rows.filter((a) => a.status === 'rejected').length
    return { c, total: rows.length, ok, ko, precision: ok + ko ? Math.round((100 * ok) / (ok + ko)) + ' %' : '—' }
  })

  return (
    <Stack spacing={2}>
      <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap" useFlexGap>
        <Typography variant="h6" sx={{ flexGrow: 1 }}>Alertes ({shown.length})</Typography>
        <TextField select size="small" label="Statut" value={status} onChange={(e) => setStatus(e.target.value)} sx={{ minWidth: 160 }}>
          <MenuItem value="all">Tous</MenuItem>
          {Object.entries(STATUS).map(([k, v]) => <MenuItem key={k} value={k}>{v}</MenuItem>)}
        </TextField>
        <TextField select size="small" label="Cas d'usage" value={useCase} onChange={(e) => setUseCase(e.target.value)} sx={{ minWidth: 160 }}>
          <MenuItem value="all">Tous</MenuItem>
          {cases.map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}
        </TextField>
      </Stack>
      {summary.length > 0 && (
        <Card variant="outlined" sx={{ overflowX: 'auto' }}>
          <Table size="small" sx={{ minWidth: 560 }}>
            <TableHead>
              <TableRow>
                <TableCell>Cas d'usage</TableCell><TableCell align="right">Alertes</TableCell>
                <TableCell align="right">Confirmées</TableCell><TableCell align="right">Fausses alertes</TableCell>
                <TableCell align="right">Précision (sur alertes vérifiées)</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {summary.map((s) => (
                <TableRow key={s.c}>
                  <TableCell>{s.c}</TableCell><TableCell align="right">{s.total}</TableCell>
                  <TableCell align="right">{s.ok}</TableCell><TableCell align="right">{s.ko}</TableCell>
                  <TableCell align="right">{s.precision}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      )}
      {shown.length === 0 && <MuiAlert severity="info">Aucune alerte ne correspond.</MuiAlert>}
      <Grid container spacing={2}>
        {shown.slice(0, 60).map((a) => (
          <Grid key={a.id} size={{ xs: 12, md: 6, lg: 4 }}>
            <AlertCard alert={a} camera={cameras.find((c) => c.id === a.camera_id)} onReview={review} />
          </Grid>
        ))}
      </Grid>
    </Stack>
  )
}
