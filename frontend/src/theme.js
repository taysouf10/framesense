import { createTheme } from '@mui/material'
import '@fontsource/ibm-plex-sans/400.css'
import '@fontsource/ibm-plex-sans/500.css'
import '@fontsource/ibm-plex-sans/600.css'

/* FrameSense: a security desk tool. Deep ink for the frame around the work, a cool paper for the
   work itself, signal amber while something is being looked at, red only for a suspected theft. */
export const ink = '#101B33'
export const amber = '#F0A202'
export const line = '#DDE2EA'
export const stage = '#0A1122'      // behind video

const font = '"IBM Plex Sans", system-ui, "Segoe UI", Roboto, sans-serif'

export const theme = createTheme({
  palette: {
    primary: { main: '#16264A', dark: ink, light: '#2B4170', contrastText: '#fff' },
    secondary: { main: amber, contrastText: ink },
    error: { main: '#CF3A2B' },
    success: { main: '#1B8A5A' },
    warning: { main: '#B26B00', light: amber },
    info: { main: '#2A5BD7' },
    background: { default: '#F3F5F8', paper: '#FFFFFF' },
    text: { primary: '#172033', secondary: '#5A6478' },
    divider: line,
  },
  shape: { borderRadius: 8 },
  typography: {
    fontFamily: font,
    fontSize: 14.5,
    h4: { fontWeight: 600, letterSpacing: '-0.015em', fontSize: '1.7rem' },
    h5: { fontWeight: 600, letterSpacing: '-0.01em', fontSize: '1.3rem' },
    h6: { fontWeight: 600, letterSpacing: '-0.005em', fontSize: '1.05rem' },
    subtitle2: { fontWeight: 600 },
    button: { textTransform: 'none', fontWeight: 600, letterSpacing: 0 },
  },
  components: {
    MuiCssBaseline: { styleOverrides: { body: { fontFeatureSettings: '"tnum" 0' }, '::selection': { background: '#FBE3A6' } } },
    MuiButton: {
      defaultProps: { disableElevation: true },
      styleOverrides: {
        root: { borderRadius: 6, paddingInline: 16 },
        sizeLarge: { paddingBlock: 10, fontSize: '1rem' },
        outlined: { borderColor: line },
      },
    },
    MuiCard: { defaultProps: { variant: 'outlined' }, styleOverrides: { root: { borderColor: line } } },
    MuiPaper: { styleOverrides: { outlined: { borderColor: line } } },
    MuiChip: { styleOverrides: { root: { borderRadius: 6, fontWeight: 500 } } },
    MuiTooltip: { styleOverrides: { tooltip: { backgroundColor: ink, fontSize: 12.5 } } },
    MuiDialog: { styleOverrides: { paper: { borderRadius: 10 } } },
    MuiAlert: { styleOverrides: { root: { borderRadius: 6 } } },
    MuiLinearProgress: { styleOverrides: { root: { borderRadius: 4, height: 6 } } },
    MuiTableCell: { styleOverrides: { head: { fontWeight: 600, color: '#5A6478' } } },
  },
})

export const tabular = { fontVariantNumeric: 'tabular-nums' }
