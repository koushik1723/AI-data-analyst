import Add from "@mui/icons-material/Add";
import Logout from "@mui/icons-material/Logout";
import Send from "@mui/icons-material/Send";
import {
  Alert,
  AppBar,
  Box,
  Button,
  Chip,
  Container,
  IconButton,
  Paper,
  Stack,
  TextField,
  Toolbar,
  Tooltip,
  Typography,
} from "@mui/material";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, streamChat } from "../api";
import type { Turn } from "../types";
import AnswerCard from "./AnswerCard";
import ProgressSteps from "./ProgressSteps";

const EXAMPLES = [
  "Which region's sales dropped last month?",
  "Show monthly revenue for the last 6 full months",
  "What are the top 5 products by revenue?",
  "Break down last month's revenue by product category",
];

interface Props {
  token: string;
  onLogout: () => void;
}

export default function ChatPage({ token, onLogout }: Props) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const bottomRef = useRef<HTMLDivElement>(null);
  const busy = turns.some((t) => t.pending);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns]);

  const update = (id: string, change: (t: Turn) => Turn) =>
    setTurns((all) => all.map((t) => (t.id === id ? change(t) : t)));

  const ask = async (question: string) => {
    const q = question.trim();
    if (q.length < 3 || busy) return;
    const id = crypto.randomUUID();
    setTurns((all) => [...all, { id, question: q, steps: [], pending: true }]);
    setInput("");
    try {
      const result = await streamChat(q, threadId, token, (step) =>
        update(id, (t) => ({ ...t, steps: [...t.steps, step] })),
      );
      setThreadId(result.thread_id);
      update(id, (t) => ({ ...t, result, pending: false }));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onLogout();
        return;
      }
      const message = err instanceof ApiError ? err.message : "Can't reach the server. Is the API running?";
      update(id, (t) => ({ ...t, error: message, pending: false }));
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void ask(input);
  };

  const newChat = () => {
    setTurns([]);
    setThreadId(null);
  };

  return (
    <Box sx={{ minHeight: "100vh", display: "flex", flexDirection: "column" }}>
      <AppBar position="sticky" color="inherit" elevation={0} sx={{ borderBottom: 1, borderColor: "divider" }}>
        <Toolbar sx={{ gap: 1 }}>
          <Typography variant="h6" sx={{ fontWeight: 600, flexGrow: 1 }}>
            AI Data Analyst
          </Typography>
          <Button startIcon={<Add />} onClick={newChat} disabled={busy || turns.length === 0}>
            New chat
          </Button>
          <Tooltip title="Sign out">
            <IconButton onClick={onLogout} aria-label="Sign out">
              <Logout />
            </IconButton>
          </Tooltip>
        </Toolbar>
      </AppBar>

      <Container maxWidth="md" sx={{ flexGrow: 1, py: 3 }}>
        {turns.length === 0 ? (
          <Box sx={{ textAlign: "center", mt: { xs: 4, sm: 10 } }}>
            <Typography variant="h5" sx={{ fontWeight: 600, mb: 1 }}>
              What would you like to know?
            </Typography>
            <Typography color="text.secondary" sx={{ mb: 3 }}>
              Ask about sales, orders, products, customers and regions. You'll get an answer, a chart, the data and
              the SQL used.
            </Typography>
            <Stack direction="row" sx={{ flexWrap: "wrap", gap: 1, justifyContent: "center" }}>
              {EXAMPLES.map((q) => (
                <Chip key={q} label={q} onClick={() => void ask(q)} variant="outlined" clickable />
              ))}
            </Stack>
          </Box>
        ) : (
          <Stack spacing={4}>
            {turns.map((turn) => (
              <Stack key={turn.id} spacing={2}>
                <Paper sx={{ alignSelf: "flex-end", maxWidth: "85%", px: 2, py: 1, bgcolor: "primary.main", color: "primary.contrastText" }}>
                  <Typography>{turn.question}</Typography>
                </Paper>
                {(turn.pending || !turn.result) && <ProgressSteps steps={turn.steps} pending={turn.pending} />}
                {turn.error && <Alert severity="error">{turn.error}</Alert>}
                {turn.result && <AnswerCard result={turn.result} />}
              </Stack>
            ))}
            <div ref={bottomRef} />
          </Stack>
        )}
      </Container>

      <Box
        component="form"
        onSubmit={submit}
        sx={{
          position: "sticky",
          bottom: 0,
          borderTop: 1,
          borderColor: "divider",
          bgcolor: "background.default",
          py: 2,
          pb: "calc(16px + env(safe-area-inset-bottom, 0px))",
        }}
      >
        <Container maxWidth="md">
          <Stack direction="row" spacing={1}>
            <TextField
              fullWidth
              size="small"
              placeholder={threadId ? "Ask a follow-up…" : "Ask a question about your data…"}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={busy}
              slotProps={{ htmlInput: { maxLength: 500, "aria-label": "Question" } }}
            />
            <Button type="submit" variant="contained" endIcon={<Send />} disabled={busy || input.trim().length < 3}>
              Ask
            </Button>
          </Stack>
        </Container>
      </Box>
    </Box>
  );
}
