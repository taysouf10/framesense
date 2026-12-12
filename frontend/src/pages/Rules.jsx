import React, { useEffect, useState } from 'react'
import {
  Alert as MuiAlert, Box, Button, Card, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton,
  MenuItem, Stack, Switch, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from '@mui/material'
import DeleteIcon from '@mui/icons-material/DeleteOutline'
import { api } from '../api'

const METRIC = {
  count: 'personnes', max_dwell_s: 'présence max. (s)', fallen_count: 'personnes à terre', zone_diff: 'changement visuel',
}
const PARAM_LABEL = {
  duration_s: 'Durée continue (s)', max_people: 'Nombre maximal de clients', max_wait_s: "Attente maximale (s)",
  min_presence_s: 'Présence minimale avant analyse (s)', min_change: 'Part de la zone modifiée (0 à 1)',
}

/** Plain-French reading of a rule definition. */
export function describe(d) {
  const conds = d.conditions.map((c) => `${METRIC[c.metric]}${c.zone ? ` dans « ${c.zone} »` : ''} ${c.op} ${c.value}`)
  let text = conds.join(' ET ')
  if (d.duration_s) text += ` pendant ${d.duration_s} s`
  if (d.vlm) text += d.vlm.required ? ' → confirmation IA obligatoire' : ' → confirmation IA si disponible'
  return text
}

function Proposal({ proposal }) {
  if (!proposal) return null
  const v = proposal.validation
  return (
    <Stack spacing={1}>
      <Typography fontWeight={600}>{proposal.name}</Typography>
      <Typography variant="body2">{describe(proposal.definition)}</Typography>
      <Typography variant="body2" color="text.secondary">Message d'alerte : {proposal.definition.message || '—'}</Typography>
      {proposal.definition.requires_review && <Chip size="small" color="warning" label="Vérification humaine obligatoire" sx={{ alignSelf: 'start' }} />}
      {v.errors.map((e) => <MuiAlert key={e} severity="error">{e}</MuiAlert>)}
      {v.warnings.map((w) => <MuiAlert key={w} severity="warning">{w}</MuiAlert>)}
      {v.valid && !v.warnings.length && <MuiAlert severity="success">Règle exécutable sur cette caméra.</MuiAlert>}
      <Box component="details">
        <summary>Voir le JSON de la règle</summary>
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
      : await api.post('/rules/interpret', { camera_id: cameraId, prompt }))
  })
  const activate = () => run(async () => {
    await api.post('/rules', {
      name: proposal.name, camera_id: cameraId, use_case: proposal.use_case,
      definition: proposal.definition, source_prompt: mode === 'prompt' ? prompt : null,
    })
    notify('Règle activée'); onDone()
  })
  const ready = mode === 'preset' ? preset.zones.every((z) => zones[z.role]) : prompt.trim().length >= 5

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>{mode === 'preset' ? "Activer un cas d'usage" : 'Créer une règle par consigne'}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} mt={1}>
          <TextField select label="Caméra" value={cameraId} onChange={(e) => setCameraId(e.target.value)}>
            {cameras.map((c) => <MenuItem key={c.id} value={c.id}>{c.name}</MenuItem>)}
          </TextField>
          {mode === 'preset' ? (
            <>
              <TextField select label="Cas d'usage" value={useCase} onChange={(e) => setUseCase(e.target.value)}
                helperText={preset.description}>
                {Object.entries(presets).map(([k, p]) => <MenuItem key={k} value={k}>{k} — {p.name}</MenuItem>)}
              </TextField>
              {preset.zones.map((z) => (
                <TextField key={z.role} select label={z.label} value={zones[z.role] || ''}
                  onChange={(e) => { setZones({ ...zones, [z.role]: e.target.value }); setProposal(null) }}
                  helperText={camera?.zones.length ? '' : "Cette caméra n'a pas encore de zone : dessinez-les dans l'onglet Caméras."}>
                  {(camera?.zones || []).map((cz) => <MenuItem key={cz.name} value={cz.name}>{cz.name}</MenuItem>)}
                </TextField>
              ))}
              {Object.keys(preset.params).map((k) => (
                <TextField key={k} type="number" label={PARAM_LABEL[k] || k} value={params[k] ?? ''}
                  onChange={(e) => { setParams({ ...params, [k]: e.target.value === '' ? '' : Number(e.target.value) }); setProposal(null) }} />
              ))}
            </>
          ) : (
            <TextField multiline minRows={3} label="Consigne" value={prompt}
              onChange={(e) => { setPrompt(e.target.value); setProposal(null) }}
              placeholder="Préviens-moi si plus de 4 personnes attendent dans la zone file_caisse_1 pendant plus de 30 secondes."
              helperText={`Zones disponibles : ${camera?.zones.map((z) => z.name).join(', ') || 'aucune'}. Le moteur IA traduit la consigne en règle, que vous validez avant activation.`} />
          )}
          {error && <MuiAlert severity="error">{error}</MuiAlert>}
          <Proposal proposal={proposal} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Annuler</Button>
        {!proposal ? (
          <Button variant="contained" onClick={preview} disabled={busy || !ready || !cameraId}>
            {busy ? 'Analyse…' : mode === 'preset' ? 'Vérifier la règle' : 'Interpréter la consigne'}
          </Button>
        ) : (
          <Button variant="contained" onClick={activate} disabled={busy || !proposal.validation.valid}>Confirmer et activer</Button>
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
    if (!window.confirm(`Supprimer la règle « ${r.name} » ?`)) return
    try { await api.del(`/rules/${r.id}`); load() } catch (e) { notify(e.message, 'error') }
  }

  return (
    <Stack spacing={2}>
      <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap" useFlexGap>
        <Typography variant="h6" sx={{ flexGrow: 1 }}>Règles métier</Typography>
        <Button variant="outlined" disabled={!cameras.length || !presets} onClick={() => setDialog('prompt')}>Créer par consigne</Button>
        <Button variant="contained" disabled={!cameras.length || !presets} onClick={() => setDialog('preset')}>Activer un cas d'usage</Button>
      </Stack>
      {!cameras.length && <MuiAlert severity="info">Ajoutez d'abord une source vidéo et ses zones.</MuiAlert>}
      <Card variant="outlined" sx={{ overflowX: 'auto' }}>
        <Table sx={{ minWidth: 640 }}>
          <TableHead>
            <TableRow>
              <TableCell>Cas</TableCell><TableCell>Règle</TableCell><TableCell>Caméra</TableCell>
              <TableCell>Conditions</TableCell><TableCell>Active</TableCell><TableCell />
            </TableRow>
          </TableHead>
          <TableBody>
            {rules.length === 0 && (
              <TableRow><TableCell colSpan={6}><Typography color="text.secondary">Aucune règle. Activez un des six cas d'usage du POC ou décrivez une règle en langage naturel.</Typography></TableCell></TableRow>
            )}
            {rules.map((r) => (
              <TableRow key={r.id}>
                <TableCell><Chip size="small" label={r.use_case} /></TableCell>
                <TableCell>
                  {r.name}
                  {r.definition.requires_review && <Chip size="small" color="warning" label="Vérif. humaine" sx={{ ml: 1 }} />}
                </TableCell>
                <TableCell>{cameras.find((c) => c.id === r.camera_id)?.name || r.camera_id}</TableCell>
                <TableCell><Typography variant="body2">{describe(r.definition)}</Typography></TableCell>
                <TableCell><Switch checked={r.enabled} onChange={() => toggle(r)} inputProps={{ 'aria-label': `Activer ${r.name}` }} /></TableCell>
                <TableCell><IconButton aria-label={`Supprimer ${r.name}`} onClick={() => remove(r)}><DeleteIcon /></IconButton></TableCell>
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
