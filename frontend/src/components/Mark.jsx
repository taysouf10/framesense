import React from 'react'
import { Box } from '@mui/material'
import { amber } from '../theme'

/** The FrameSense mark: the four corners of a viewfinder around a point of attention. */
export function Mark({ size = 26, color = '#fff' }) {
  return (
    <svg width={size} height={size} viewBox="0 0 26 26" fill="none" aria-hidden="true">
      <path d="M2 9V4a2 2 0 0 1 2-2h5M17 2h5a2 2 0 0 1 2 2v5M24 17v5a2 2 0 0 1-2 2h-5M9 24H4a2 2 0 0 1-2-2v-5"
        stroke={color} strokeWidth="2.2" strokeLinecap="round" />
      <circle cx="13" cy="13" r="3.4" fill={amber} />
    </svg>
  )
}

/** Viewfinder corners drawn over a video stage. */
export function Corners({ color = 'rgba(255,255,255,0.55)', inset = 12, length = 18 }) {
  const corner = (pos) => (
    <Box key={JSON.stringify(pos)} sx={{
      position: 'absolute', width: length, height: length, pointerEvents: 'none', ...pos,
      borderColor: color, borderStyle: 'solid', borderWidth: 0,
    }} />
  )
  return [
    corner({ top: inset, left: inset, borderTopWidth: 2, borderLeftWidth: 2 }),
    corner({ top: inset, right: inset, borderTopWidth: 2, borderRightWidth: 2 }),
    corner({ bottom: inset, left: inset, borderBottomWidth: 2, borderLeftWidth: 2 }),
    corner({ bottom: inset, right: inset, borderBottomWidth: 2, borderRightWidth: 2 }),
  ]
}
