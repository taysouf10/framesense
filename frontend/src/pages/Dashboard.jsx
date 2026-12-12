import React from 'react'
import {
  Alert as MuiAlert, Box, Button, Card, CardContent, Chip, Grid2 as Grid, List, ListItem, ListItemText,
  Stack, Typography,
} from '@mui/material'
import { SEVERITY, STATE_COLOR, STATE_LABEL, fmtTime } from '../api'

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

export function CameraCard({ camera, stat }) {
  const state = stat?.state || (camera.enabled ? 'starting' : 'stopped')
  const showVideo = stat && ['running', 'finished'].includes(state)
  return (
    <Card variant="outlined">
      <Box sx={{ bgcolor: '#111', aspectRatio: '16 / 9', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        {showVideo ? (
          <img src={`/api/cameras/${camera.id}/stream`} alt={`Flux ${camera.name}`}
            style={{ width: '100%', height: '100%', objectFit: 'contain' }} />
        ) : (
          <Typography color="grey.500">{stat?.detail || STATE_LABEL[state]}</Typography>
        )}
      </Box>
      <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
        <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap" useFlexGap>
          <Typography fontWeight={600} sx={{ flexGrow: 1 }}>{camera.name}</Typography>
          <Chip size="small" label={STATE_LABEL[state]} color={STATE_COLOR[state]} />
          {stat && <Chip size="small" variant="outlined" label={`${stat.persons} pers.`} />}
          {stat && <Chip size="small" variant="outlined" label={`${stat.fps} img/s`} />}
        </Stack>
        {stat?.zones && Object.keys(stat.zones).length > 0 && (
          <Stack direction="row" spacing={1} mt={1} flexWrap="wrap" useFlexGap>
            {Object.entries(stat.zones).map(([z, n]) => (
              <Chip key={z} size="small" color="primary" variant="outlined" label={`${z} : ${n}`} />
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

export default function Dashboard({ cameras, alerts, live, goTo }) {
  const today = new Date().toDateString()
  const todays = alerts.filter((a) => new Date(a.created_at).toDateString() === today)
  const running = Object.values(live.stats).filter((s) => s.state === 'running').length

  return (
    <Stack spacing={2}>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
        <Kpi label="Caméras en analyse" value={`${running} / ${cameras.length}`} />
        <Kpi label="Alertes aujourd'hui" value={todays.length} />
        <Kpi label="À vérifier" value={alerts.filter((a) => a.status === 'new').length} color="error.main" />
        <Kpi label="Critiques aujourd'hui" value={todays.filter((a) => a.severity === 'critical').length} />
      </Stack>
      {cameras.length === 0 && (
        <MuiAlert severity="info" action={<Button color="inherit" onClick={() => goTo(1)}>Ajouter</Button>}>
          Aucune source vidéo. Ajoutez une caméra RTSP ou importez un enregistrement pour commencer.
        </MuiAlert>
      )}
      <Grid container spacing={2}>
        <Grid size={{ xs: 12, lg: 8 }}>
          <Grid container spacing={2}>
            {cameras.map((c) => (
              <Grid key={c.id} size={{ xs: 12, md: cameras.length > 1 ? 6 : 12 }}>
                <CameraCard camera={c} stat={live.stats[c.id]} />
              </Grid>
            ))}
          </Grid>
        </Grid>
        <Grid size={{ xs: 12, lg: 4 }}>
          <Stack spacing={2}>
            <Card variant="outlined">
              <CardContent>
                <Typography variant="h6" gutterBottom>Dernières alertes</Typography>
                {alerts.length === 0 && <Typography color="text.secondary">Aucune alerte pour l'instant.</Typography>}
                <List dense disablePadding>
                  {alerts.slice(0, 8).map((a) => (
                    <ListItem key={a.id} disableGutters divider onClick={() => goTo(3)} sx={{ cursor: 'pointer' }}>
                      <ListItemText
                        primary={<Stack direction="row" spacing={1} alignItems="center">
                          <Chip size="small" color={SEVERITY[a.severity]} label={a.use_case} />
                          <span>{a.title}</span>
                        </Stack>}
                        secondary={`${fmtTime(a.created_at)} · ${cameras.find((c) => c.id === a.camera_id)?.name || 'Caméra ' + a.camera_id}`
                          + (a.requires_review && a.status === 'new' ? ' · vérification humaine requise' : '')}
                      />
                    </ListItem>
                  ))}
                </List>
              </CardContent>
            </Card>
            <Card variant="outlined">
              <CardContent>
                <Typography variant="h6" gutterBottom>Analyses IA récentes</Typography>
                {live.checks.length === 0 && (
                  <Typography color="text.secondary">Les analyses du modèle multimodal apparaissent ici en direct.</Typography>
                )}
                <List dense disablePadding>
                  {live.checks.slice(0, 6).map((c, i) => (
                    <ListItem key={i} disableGutters divider>
                      <ListItemText
                        primary={<Stack direction="row" spacing={1} alignItems="center">
                          <Chip size="small" variant="outlined" label={c.use_case} />
                          <Chip size="small" color={c.error ? 'default' : c.positive ? 'error' : 'success'}
                            label={c.error ? 'Échec' : c.positive ? 'Détecté' : 'Rien à signaler'} />
                          {!c.error && <Typography variant="caption">{Math.round(c.confidence * 100)} % · {c.latency_s} s</Typography>}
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
