import React, { useEffect, useState } from 'react'
import {
  Alert as MuiAlert, Box, Button, Card, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton,
  MenuItem, Stack, Switch, Table, ToggleButton, ToggleButtonGroup, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from '@mui/material'
import DeleteIcon from '@mui/icons-material/DeleteOutline'
import { api } from '../api'

const METRIC = {
  count: 'people', max_dwell_s: 'longest presence (s)', fallen_count: 'people on the floor', zone_diff: 'visual change',
}
const PARAM_LABEL = {
  duration_s: 'Continuous duration (s)', max_people: 'Maximum number of customers', max_wait_s: 'Maximum wait (s)',
  min_presence_s: 'Minimum presence before analysis (s)', min_change: 'Share of the zone that changed (0 to 1)',
}

/** Plain-language reading of a rule definition. */
export function describe(d) {
  const conds = d.conditions.map((c) => `${METRIC[c.metric]}${c.zone ? ` in "${c.zone}"` : ''} ${c.op} ${c.value}`)
  let text = conds.join(' AND ')
  if (d.duration_s) text += ` for ${d.duration_s} s`
  if (d.vlm) text += d.vlm.required ? ' → AI confirmation required' : ' → AI confirmation when available'
  return text
}

function Proposal({ proposal }) {
  if (!proposal) return null
  const v = proposal.validation
  return (
    <Stack spacing={1}>
      <Typography fontWeight={600}>{proposal.name}</Typography>
      <Typography variant="body2">{describe(proposal.definition)}</Typography>
      <Typography variant="body2" color="text.secondary">Alert text: {proposal.definition.message || '—'}</Typography>
      {proposal.definition.requires_review && <Chip size="small" color="warning" label="Human review mandatory" sx={{ alignSelf: 'start' }} />}
      {v.errors.map((e) => <MuiAlert key={e} severity="error">{e}</MuiAlert>)}
      {v.warnings.map((w) => <MuiAlert key={w} severity="warning">{w}</MuiAlert>)}
      {v.valid && !v.warnings.length && <MuiAlert severity="success">This rule can run on this camera.</MuiAlert>}
      <Box component="details">
        <summary>Show the rule as JSON</summary>
        <Box component="pre" sx={{ fontSize: 12, bgcolor: '#f4f6f8', p: 1, overflow: 'auto', maxHeight: 220 }}>
          {JSON.stringify(proposal.definition, null, 2)}
        </Box>
      </Box>
    </Stack>
  )
}

function RuleDialog({ mode, cameras, presets, onClose, onDone, notify }) {
  const [cameraId, setCameraId] = useState(cameras[0]?.id || '')
  const [useCase, setUseCase] = useState('CAI-02')
  const [zones, setZones] = useState({})
  const [params, setParams] = useState({})
  const [prompt, setPrompt] = useState('')
  const [kind, setKind] = useState('question')    // 'question': used as it is, no AI | 'ai': the model writes the rule
  const [proposal, setProposal] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const camera = cameras.find((c) => c.id === cameraId)
  const preset = presets[useCase]

  useEffect(() => { setZones({}); setParams(preset?.params || {}); setProposal(null) }, [useCase, cameraId, preset])

  const run = async (fn) => {
    setBusy(true); setError('')
    try { await fn() } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  const preview = () => run(async () => {
    setProposal(null)
    setProposal(mode === 'preset'
      ? await api.post('/rules/from-preset', { camera_id: cameraId, use_case: useCase, zones, params })
      : kind === 'question'
        ? await api.post('/rules/from-question', { camera_id: cameraId, question: prompt })
        : await api.post('/rules/interpret', { camera_id: cameraId, prompt }))
  })
  const activate = () => run(async () => {
    await api.post('/rules', {
      name: proposal.name, camera_id: cameraId, use_case: proposal.use_case,
      definition: proposal.definition, source_prompt: mode === 'prompt' ? prompt : null,
    })
    notify('Rule activated'); onDone()
  })
  const ready = mode === 'preset' ? preset.zones.every((z) => zones[z.role]) : prompt.trim().length >= 5

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>{mode === 'preset' ? 'Add a use case' : 'Describe a rule'}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} mt={1}>
          <TextField select label="Camera" value={cameraId} onChange={(e) => setCameraId(e.target.value)}>
            {cameras.map((c) => <MenuItem key={c.id} value={c.id}>{c.name}</MenuItem>)}
          </TextField>
          {mode === 'preset' ? (
            <>
              <TextField select label="Use case" value={useCase} onChange={(e) => setUseCase(e.target.value)}
                helperText={preset.description}>
                {Object.entries(presets).map(([k, p]) => <MenuItem key={k} value={k}>{k} — {p.name}</MenuItem>)}
              </TextField>
              {preset.zones.map((z) => (
                <TextField key={z.role} select label={z.label} value={zones[z.role] || ''}
                  onChange={(e) => { setZones({ ...zones, [z.role]: e.target.value }); setProposal(null) }}
                  helperText={camera?.zones.length ? '' : "This camera has no zone yet: draw them in the Cameras tab."}>
                  {(camera?.zones || []).map((cz) => <MenuItem key={cz.name} value={cz.name}>{cz.name}</MenuItem>)}
                </TextField>
              ))}
              {Object.keys(preset.params).map((k) => (
                <TextField key={k} type="number" label={PARAM_LABEL[k] || k} value={params[k] ?? ''}
                  onChange={(e) => { setParams({ ...params, [k]: e.target.value === '' ? '' : Number(e.target.value) }); setProposal(null) }} />
              ))}
            </>
          ) : (
            <>
              <ToggleButtonGroup exclusive fullWidth size="small" value={kind}
                onChange={(_, v) => { if (v) { setKind(v); setProposal(null) } }}>
                <ToggleButton value="question">A question about the picture</ToggleButton>
                <ToggleButton value="ai">A rule about people, written by the AI</ToggleButton>
              </ToggleButtonGroup>
              {kind === 'question' ? (
                <TextField multiline minRows={2} label="Question" value={prompt}
                  onChange={(e) => { setPrompt(e.target.value); setProposal(null) }}
                  placeholder="Is a red car passing?"
                  helperText="Asked as it is, every 2 seconds, on the whole picture: vehicles, objects, an open door, smoke… Creating the rule uses no GPU; the model is only called when you scan." />
              ) : (
                <TextField multiline minRows={3} label="Instruction" value={prompt}
                  onChange={(e) => { setPrompt(e.target.value); setProposal(null) }}
                  placeholder="Alert me when more than 4 people wait in the zone queue_till_1 for more than 30 seconds."
                  helperText={`Available zones: ${camera?.zones.map((z) => z.name).join(', ') || 'none'}. The model writes the rule and you check it before activating. This calls the big GPU: if it is asleep, it is woken first, which takes a few minutes.`} />
              )}
            </>
          )}
          {error && <MuiAlert severity="error">{error}</MuiAlert>}
          <Proposal proposal={proposal} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        {!proposal ? (
          <Button variant="contained" onClick={preview} disabled={busy || !ready || !cameraId}>
            {busy ? 'Checking…' : mode === 'preset' || kind === 'question' ? 'Check the rule' : 'Let the AI write the rule'}
          </Button>
        ) : (
          <Button variant="contained" onClick={activate} disabled={busy || !proposal.validation.valid}>Confirm and activate</Button>
        )}
      </DialogActions>
    </Dialog>
  )
}

export default function Rules({ cameras, notify, rulesVersion }) {
  const [rules, setRules] = useState([])
  const [presets, setPresets] = useState(null)
  const [dialog, setDialog] = useState(null)

  const load = () => api.get('/rules').then(setRules).catch(() => {})
  useEffect(() => {
    load()
    if (!presets) api.get('/rules/capabilities').then((c) => setPresets(c.presets)).catch(() => {})
  }, [rulesVersion, cameras.length])  // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = async (r) => {
    try { await api.patch(`/rules/${r.id}`, { enabled: !r.enabled }); load() } catch (e) { notify(e.message, 'error') }
  }
  const remove = async (r) => {
    if (!window.confirm(`Delete the rule "${r.name}"?`)) return
    try { await api.del(`/rules/${r.id}`); load() } catch (e) { notify(e.message, 'error') }
  }

  return (
    <Stack spacing={3}>
      <Stack direction={{ xs: 'column', md: 'row' }} alignItems={{ md: 'center' }} spacing={2}>
        <Box flexGrow={1}>
          <Typography variant="h4">Rules</Typography>
          <Typography color="text.secondary">
            What each video or camera is watched for. Shoplifting is set up for you when you start a scan; queues,
            crowding, falls and empty shelves are added here.
          </Typography>
        </Box>
        <Stack direction="row" spacing={1}>
          <Button variant="outlined" disabled={!cameras.length || !presets} onClick={() => setDialog('prompt')}>Describe a rule</Button>
          <Button variant="contained" disabled={!cameras.length || !presets} onClick={() => setDialog('preset')}>Add a use case</Button>
        </Stack>
      </Stack>
      {!cameras.length && <MuiAlert severity="info">Add a video or a camera first: a rule always belongs to one of them.</MuiAlert>}
      <Card variant="outlined" sx={{ overflowX: 'auto' }}>
        <Table sx={{ minWidth: 640 }}>
          <TableHead>
            <TableRow>
              <TableCell>Case</TableCell><TableCell>Rule</TableCell><TableCell>Video or camera</TableCell>
              <TableCell>Conditions</TableCell><TableCell>Active</TableCell><TableCell />
            </TableRow>
          </TableHead>
          <TableBody>
            {rules.length === 0 && (
              <TableRow><TableCell colSpan={6}><Typography color="text.secondary">No rule yet. Add one of the six use cases, or describe what to detect in plain language.</Typography></TableCell></TableRow>
            )}
            {rules.map((r) => (
              <TableRow key={r.id}>
                <TableCell><Chip size="small" label={r.use_case} /></TableCell>
                <TableCell>
                  {r.name}
                  {r.definition.requires_review && <Chip size="small" color="warning" label="Human review" sx={{ ml: 1 }} />}
                </TableCell>
                <TableCell>{cameras.find((c) => c.id === r.camera_id)?.name || r.camera_id}</TableCell>
                <TableCell><Typography variant="body2">{describe(r.definition)}</Typography></TableCell>
                <TableCell><Switch checked={r.enabled} onChange={() => toggle(r)} inputProps={{ 'aria-label': `Enable ${r.name}` }} /></TableCell>
                <TableCell><IconButton aria-label={`Delete ${r.name}`} onClick={() => remove(r)}><DeleteIcon /></IconButton></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>
      {dialog && (
        <RuleDialog mode={dialog} cameras={cameras} presets={presets} notify={notify}
          onClose={() => setDialog(null)} onDone={() => { setDialog(null); load() }} />
      )}
    </Stack>
  )
}
