import { Box } from "@mui/material";
import { DataGrid, type GridColDef } from "@mui/x-data-grid";
import { formatCategory, formatNumber, isNumber, prettyColumn } from "../format";
import type { Cell } from "../types";

interface Props {
  columns: string[];
  rows: Cell[][];
}

const ROW_HEIGHT = 36;
const PAGE_SIZE = 10;

/** Sortable results table: the always-available table view behind every chart. */
export default function ResultsTable({ columns, rows }: Props) {
  const gridColumns: GridColDef[] = columns.map((name, i) => {
    const numeric = rows.length > 0 && rows.every((r) => r[i] === null || isNumber(r[i]));
    return {
      field: `c${i}`,
      headerName: prettyColumn(name),
      flex: 1,
      minWidth: 120,
      type: numeric ? "number" : "string",
      valueFormatter: (value: Cell) =>
        numeric ? (isNumber(value) ? formatNumber(value) : "") : formatCategory(value),
    };
  });
  const gridRows = rows.map((row, id) => ({
    id,
    ...Object.fromEntries(row.map((value, i) => [`c${i}`, value])),
  }));

  const paged = rows.length > PAGE_SIZE;
  const visible = Math.min(rows.length, PAGE_SIZE);
  const height = 40 + Math.max(visible, 1) * ROW_HEIGHT + (paged ? 52 : 2);

  return (
    <Box sx={{ height, width: "100%", "& .MuiDataGrid-cell": { fontVariantNumeric: "tabular-nums" } }}>
      <DataGrid
        columns={gridColumns}
        rows={gridRows}
        rowHeight={ROW_HEIGHT}
        columnHeaderHeight={40}
        disableRowSelectionOnClick
        hideFooter={!paged}
        pageSizeOptions={[PAGE_SIZE, 25, 100]}
        initialState={{ pagination: { paginationModel: { pageSize: PAGE_SIZE } } }}
      />
    </Box>
  );
}
