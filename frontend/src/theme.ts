import { createTheme, type PaletteMode } from "@mui/material/styles";

// Chart palette: the dataviz skill's validated reference palette (8 categorical slots in a
// fixed, CVD-checked order). Light and dark are separately stepped, not an automatic flip.
// Validated with validate_palette.js: all checks pass in both modes; four light-mode slots are
// under 3:1 contrast, so every chart is shown with its full table view underneath.
const SERIES = {
  light: ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
  dark: ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
};

const CHROME = {
  light: { surface: "#ffffff", page: "#f9f9f9", ink: "#191919", ink2: "#666666", grid: "#e7e7e7", axis: "#c2c2c2" },
  dark: { surface: "#191919", page: "#0b0b0b", ink: "#efefef", ink2: "#9c9c9c", grid: "#303030", axis: "#474747" },
};

export interface ChartTokens {
  series: string[];
  surface: string;
  ink: string;
  ink2: string;
  grid: string;
  axis: string;
}

export function chartTokens(mode: PaletteMode): ChartTokens {
  const c = CHROME[mode];
  return { series: SERIES[mode], surface: c.surface, ink: c.ink, ink2: c.ink2, grid: c.grid, axis: c.axis };
}

export function makeTheme(mode: PaletteMode) {
  const c = CHROME[mode];
  return createTheme({
    palette: {
      mode,
      primary: { main: SERIES[mode][0] },
      background: { default: c.page, paper: c.surface },
      text: { primary: c.ink, secondary: c.ink2 },
    },
    shape: { borderRadius: 10 },
    typography: {
      fontFamily: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
    },
    components: {
      MuiPaper: { defaultProps: { elevation: 0 } },
      MuiButton: { defaultProps: { disableElevation: true }, styleOverrides: { root: { textTransform: "none" } } },
    },
  });
}
