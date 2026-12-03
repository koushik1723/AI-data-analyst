import CheckCircleOutline from "@mui/icons-material/CheckCircleOutlined";
import ErrorOutline from "@mui/icons-material/ErrorOutlined";
import { Box, CircularProgress, Stack, Typography } from "@mui/material";
import type { Step } from "../types";

interface Props {
  steps: Step[];
  pending: boolean;
}

/** Live pipeline progress from the SSE `step` events. */
export default function ProgressSteps({ steps, pending }: Props) {
  return (
    <Stack spacing={0.5} aria-live="polite">
      {steps.map((step, i) => {
        const failed = step.ok === false;
        return (
          <Stack key={i} direction="row" spacing={1} sx={{ alignItems: "center" }}>
            {failed ? (
              <ErrorOutline fontSize="small" color="warning" />
            ) : (
              <CheckCircleOutline fontSize="small" color="success" />
            )}
            <Typography variant="body2" color="text.secondary">
              {step.label}
              {step.attempt && step.attempt > 1 ? ` (attempt ${step.attempt})` : ""}
              {failed ? " - retrying after an error" : ""}
            </Typography>
          </Stack>
        );
      })}
      {pending && (
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <Box sx={{ width: 20, display: "flex", justifyContent: "center" }}>
            <CircularProgress size={14} />
          </Box>
          <Typography variant="body2" color="text.secondary">
            Working…
          </Typography>
        </Stack>
      )}
    </Stack>
  );
}
