import { Box, Typography, useTheme } from "@mui/material";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { formatCategory, formatNumber, formatTick, isNumber, prettyColumn } from "../format";
import { chartTokens } from "../theme";
import type { Cell, ChartSpec } from "../types";

const MAX_SERIES = 8; // categorical palette size: never generate a 9th hue
const HEIGHT = 280;

interface Props {
  spec: ChartSpec | null;
  columns: string[];
  rows: Cell[][];
}

/**
 * Renders the insight agent's chart_spec. Mark specs follow the dataviz skill:
 * bars <= 24px with 4px rounded data-ends, 2px lines, >= 8px markers with a 2px surface
 * ring, hairline recessive grid, legend only for 2+ series, tooltip on hover.
 * "pie" is drawn as bars: length compares shares more accurately than angle.
 */
export default function ChartView({ spec, columns, rows: allRows }: Props) {
  const theme = useTheme();
  const t = chartTokens(theme.palette.mode);

  // A spec may plot just one breakdown of a mixed table (the analyzer's evidence rows).
  const filterAt = spec?.filter ? columns.indexOf(spec.filter.column) : -1;
  const rows = spec?.filter && filterAt >= 0 ? allRows.filter((r) => r[filterAt] === spec.filter!.equals) : allRows;

  if (!spec || spec.type === "table" || rows.length === 0) return null;

  const yCols = spec.y.filter((c) => columns.includes(c) && rows.some((r) => isNumber(r[columns.indexOf(c)])));
  if (yCols.length === 0) return null;

  if (spec.type === "kpi") {
    const value = rows[0][columns.indexOf(yCols[0])];
    if (!isNumber(value)) return null;
    return (
      <Box sx={{ py: 1 }}>
        <Typography variant="body2" color="text.secondary">
          {spec.title || prettyColumn(yCols[0])}
        </Typography>
        <Typography component="p" sx={{ fontSize: 48, fontWeight: 600, lineHeight: 1.1 }}>
          {formatNumber(value)}
        </Typography>
      </Box>
    );
  }

  const xCol = spec.x && columns.includes(spec.x) ? spec.x : null;
  if (!xCol) return null;

  const series = yCols.slice(0, MAX_SERIES);
  const data = rows.map((row) => {
    const point: Record<string, Cell> = { __x: formatCategory(row[columns.indexOf(xCol)]) };
    for (const col of series) point[col] = row[columns.indexOf(col)];
    return point;
  });

  const axisProps = {
    stroke: t.axis,
    tick: { fill: t.ink2, fontSize: 12 },
    tickLine: false,
  } as const;
  const showLegend = series.length >= 2;
  const tooltip = (
    <Tooltip
      formatter={(value, name) => [isNumber(value) ? formatNumber(value) : String(value), prettyColumn(String(name))]}
      contentStyle={{
        background: t.surface,
        border: `1px solid ${t.grid}`,
        borderRadius: 8,
        color: t.ink,
        fontSize: 13,
      }}
      labelStyle={{ color: t.ink, fontWeight: 600 }}
      itemStyle={{ color: t.ink }} // text wears text ink, never the series color
      cursor={spec.type === "line" ? { stroke: t.axis, strokeWidth: 1 } : { fill: t.grid, opacity: 0.5 }}
    />
  );
  const legend = showLegend ? (
    <Legend
      verticalAlign="top"
      align="left"
      height={32}
      iconType="circle"
      iconSize={10}
      formatter={(value) => <span style={{ color: t.ink2, fontSize: 13 }}>{prettyColumn(String(value))}</span>}
    />
  ) : null;
  const many = data.length > 12;

  return (
    <Box>
      {spec.title && (
        <Typography variant="subtitle2" sx={{ mb: 1 }}>
          {spec.title}
        </Typography>
      )}
      <Box sx={{ width: "100%", height: HEIGHT }} role="img" aria-label={spec.title || "Chart of the results"}>
        <ResponsiveContainer>
          {spec.type === "line" ? (
            <LineChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 4 }}>
              <CartesianGrid vertical={false} stroke={t.grid} strokeWidth={1} />
              {/* padding keeps the first/last tick labels from being clipped at the edges */}
              <XAxis dataKey="__x" {...axisProps} interval={many ? "preserveStartEnd" : 0} padding={{ left: 24, right: 24 }} />
              <YAxis {...axisProps} axisLine={false} tickFormatter={formatTick} width={56} />
              {tooltip}
              {legend}
              {series.map((col, i) => (
                <Line
                  key={col}
                  dataKey={col}
                  name={col}
                  type="linear"
                  stroke={t.series[i]}
                  strokeWidth={2}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  dot={{ r: 4, fill: t.series[i], stroke: t.surface, strokeWidth: 2 }}
                  activeDot={{ r: 6, fill: t.series[i], stroke: t.surface, strokeWidth: 2 }}
                  isAnimationActive={false}
                />
              ))}
            </LineChart>
          ) : (
            <BarChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 4 }} barGap={2} barCategoryGap="25%">
              <CartesianGrid vertical={false} stroke={t.grid} strokeWidth={1} />
              <XAxis dataKey="__x" {...axisProps} interval={many ? "preserveStartEnd" : 0} />
              <YAxis {...axisProps} axisLine={false} tickFormatter={formatTick} width={56} />
              {tooltip}
              {legend}
              {series.map((col, i) => (
                <Bar
                  key={col}
                  dataKey={col}
                  name={col}
                  fill={t.series[i]}
                  maxBarSize={24}
                  radius={[4, 4, 0, 0]}
                  isAnimationActive={false}
                />
              ))}
            </BarChart>
          )}
        </ResponsiveContainer>
      </Box>
    </Box>
  );
}
