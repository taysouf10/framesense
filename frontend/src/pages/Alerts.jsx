import React, { useState } from 'react'
import {
  Box, Button, Card, Chip, Grid2 as Grid, Stack, ToggleButton, ToggleButtonGroup, Typography,
} from '@mui/material'
import { api, fmtClock, fmtTime } from '../api'
import { stage, tabular } from '../theme'

// The words follow what the rule looks for: only a shoplifting alert is called a theft.
const isTheft = (alert) => alert.use_case === 'VOL-01'
const statusLabel = (alert) => ({
  new: 'To review',
  confirmed: isTheft(alert) ? 'Theft confirmed' : 'Confirmed',
  rejected: isTheft(alert) ? 'Not a theft' : 'Dismissed',
}[alert.status])
const STATUS_COLOR = { new: 'warning', confirmed: 'error', rejected: 'default' }

function AlertCard({ alert, camera, onReview, onOpen }) {
  const [showClip, setShowClip] = useState(false)
  const isFile = camera?.kind === 'file'
  return (
    <Card sx={{ height: '100%', display: 'flex', flexDirection: 'column' }}>
      <Box sx={{ bgcolor: stage, aspectRatio: '16 / 9', position: 'relative' }}>
        {showClip && alert.clip ? (
          <video src={`/media/${alert.clip}`} controls autoPlay loop muted playsInline style={{ width: '100%', height: '100%' }} />
        ) : (
          <img src={`/media/${alert.snapshot}`} alt="" loading="lazy" style={{ width: '100%', height: '100%', objectFit: 'contain' }} />
        )}
        {!showClip && (
          <Button size="small" variant="contained" color="secondary" disabled={!alert.clip} onClick={() => setShowClip(true)}
            sx={{ position: 'absolute', left: 12, bottom: 12 }}>
            {alert.clip ? 'Play the extract' : 'Preparing the extract…'}
          </Button>
        )}
      </Box>
      <Box sx={{ p: 2, flexGrow: 1 }}>
        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          <Chip size="small" color={STATUS_COLOR[alert.status]} variant={alert.status === 'new' ? 'filled' : 'outlined'} label={statusLabel(alert)} />
          <Typography variant="body2" color="text.secondary" sx={tabular}>
            {isFile ? `at ${fmtClock(alert.video_time)} of the video` : fmtTime(alert.created_at)}
          </Typography>
        </Stack>
        <Typography fontWeight={600} mt={1}>{alert.title}</Typography>
        {alert.ai?.explanation && <Typography variant="body2" color="text.secondary" mt={0.5}>{alert.ai.explanation}</Typography>}
        <Button size="small" onClick={() => onOpen(alert.camera_id)} disabled={!camera} sx={{ mt: 1, ml: -0.75 }}>
          {camera ? camera.name : 'Source deleted'}
        </Button>
      </Box>
      <Stack direction="row" spacing={1} sx={{ px: 2, py: 1.5, borderTop: 1, borderColor: 'divider', alignItems: 'center' }}>
        <Typography variant="caption" color="text.secondary" flexGrow={1}>
          {alert.ai?.confidence != null ? `AI confidence ${Math.round(alert.ai.confidence * 100)}%` : ''}
        </Typography>
        <Button size="small" color="error" variant={alert.status === 'confirmed' ? 'contained' : 'outlined'}
          onClick={() => onReview(alert, alert.status === 'confirmed' ? 'new' : 'confirmed')}>
          {alert.status === 'confirmed' ? 'Confirmed' : isTheft(alert) ? 'Confirm theft' : 'Confirm'}
        </Button>
        <Button size="small" color="inherit" variant={alert.status === 'rejected' ? 'contained' : 'outlined'}
          onClick={() => onReview(alert, alert.status === 'rejected' ? 'new' : 'rejected')}>
          {isTheft(alert) ? 'Not a theft' : 'Dismiss'}
        </Button>
      </Stack>
    </Card>
  )
}

export default function Alerts({ alerts, cameras, setAlerts, notify, open }) {
  const [status, setStatus] = useState('new')
  const review = async (alert, next) => {
    try {
      const updated = await api.patch(`/alerts/${alert.id}`, { status: next })
      setAlerts((list) => list.map((a) => (a.id === updated.id ? updated : a)))
    } catch (e) { notify(e.message, 'error') }
  }
  const count = (s) => alerts.filter((a) => a.status === s).length
  const shown = alerts.filter((a) => status === 'all' || a.status === status)
  const reviewed = count('confirmed') + count('rejected')

  return (
    <Stack spacing={3}>
      <Stack direction={{ xs: 'column', md: 'row' }} spacing={2} alignItems={{ md: 'center' }}>
        <Box flexGrow={1}>
          <Typography variant="h4">Alerts</Typography>
          <Typography color="text.secondary">
            {alerts.length === 0 ? 'Everything your rules flag, on every video and camera, arrives here for your review.'
              : reviewed ? `You confirmed ${count('confirmed')} of the ${reviewed} alerts you reviewed.`
                : 'An alert is what the AI thinks it saw. Play the extract, then confirm or dismiss it.'}
          </Typography>
        </Box>
        <ToggleButtonGroup exclusive size="small" value={status} onChange={(_, v) => v && setStatus(v)} sx={{ bgcolor: 'background.paper' }}>
          <ToggleButton value="new">To review ({count('new')})</ToggleButton>
          <ToggleButton value="confirmed">Confirmed ({count('confirmed')})</ToggleButton>
          <ToggleButton value="rejected">Dismissed ({count('rejected')})</ToggleButton>
          <ToggleButton value="all">All</ToggleButton>
        </ToggleButtonGroup>
      </Stack>
      {shown.length === 0 && (
        <Typography color="text.secondary" sx={{ py: 6, textAlign: 'center' }}>
          {status === 'new' ? (alerts.length ? 'Everything has been reviewed.' : 'No alert yet. Scan a video to get started.') : 'No alert in this list.'}
        </Typography>
      )}
      <Grid container spacing={2.5}>
        {shown.slice(0, 90).map((a) => (
          <Grid key={a.id} size={{ xs: 12, md: 6, xl: 4 }}>
            <AlertCard alert={a} camera={cameras.find((c) => c.id === a.camera_id)} onReview={review} onOpen={open} />
          </Grid>
        ))}
      </Grid>
    </Stack>
  )
}
