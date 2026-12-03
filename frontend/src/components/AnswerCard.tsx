import ContentCopy from "@mui/icons-material/ContentCopy";
import ExpandMore from "@mui/icons-material/ExpandMore";
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  IconButton,
  Paper,
  Stack,
  Tooltip,
  Typography,
} from "@mui/material";
import { useState } from "react";
import type { ChatResult } from "../types";
import ChartView from "./ChartView";
import ResultsTable from "./ResultsTable";

const STATUS_ALERT = {
  unanswerable: { severity: "info", title: "Not in the data" },
  blocked: { severity: "warning", title: "Blocked by safety checks" },
  failed: { severity: "error", title: "Couldn't answer" },
} as const;

export default function AnswerCard({ result }: { result: ChatResult }) {
  const [copied, setCopied] = useState(false);

  if (result.status !== "ok") {
    const a = STATUS_ALERT[result.status];
    return (
      <Alert severity={a.severity} variant="outlined">
        <strong>{a.title}.</strong> {result.answer}
      </Alert>
    );
  }

  const copySql = async () => {
    try {
      await navigator.clipboard.writeText(result.sql ?? "");
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard not available: the SQL is still visible to select */
    }
  };

  return (
    <Stack spacing={2}>
      <Typography variant="body1" sx={{ whiteSpace: "pre-wrap" }}>
        {result.answer}
      </Typography>

      {result.warnings.map((w) => (
        <Alert key={w} severity="warning" variant="outlined">
          {w}
        </Alert>
      ))}

      {result.rows.length > 0 && (
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Stack spacing={2}>
            <ChartView spec={result.chart_spec} columns={result.columns} rows={result.rows} />
            <ResultsTable columns={result.columns} rows={result.rows} />
          </Stack>
        </Paper>
      )}

      {result.sql && (
        <Accordion variant="outlined" disableGutters sx={{ "&:before": { display: "none" } }}>
          <AccordionSummary expandIcon={<ExpandMore />}>
            <Typography variant="body2" color="text.secondary">
              SQL used{result.attempts > 1 ? ` (fixed after ${result.attempts - 1} retr${result.attempts > 2 ? "ies" : "y"})` : ""}
            </Typography>
          </AccordionSummary>
          <AccordionDetails>
            <Box sx={{ position: "relative" }}>
              <Tooltip title={copied ? "Copied" : "Copy SQL"}>
                <IconButton size="small" onClick={copySql} sx={{ position: "absolute", top: 4, right: 4 }} aria-label="Copy SQL">
                  <ContentCopy fontSize="small" />
                </IconButton>
              </Tooltip>
              <Box
                component="pre"
                sx={{
                  m: 0,
                  p: 1.5,
                  pr: 5,
                  overflowX: "auto",
                  fontSize: 13,
                  fontFamily: "ui-monospace, SFMono-Regular, Consolas, monospace",
                  bgcolor: "action.hover",
                  borderRadius: 1,
                  whiteSpace: "pre-wrap",
                  wordBreak: "break-word",
                }}
              >
                {result.sql}
              </Box>
            </Box>
          </AccordionDetails>
        </Accordion>
      )}

      <Typography variant="caption" color="text.secondary">
        Request {result.request_id}
      </Typography>
    </Stack>
  );
}
