import { CssBaseline, ThemeProvider, useMediaQuery } from "@mui/material";
import { useMemo, useState } from "react";
import ChatPage from "./components/ChatPage";
import LoginPage from "./components/LoginPage";
import { makeTheme } from "./theme";

const TOKEN_KEY = "analyst_token";

// sessionStorage: the token is gone when the tab closes. Access can throw (private mode,
// blocked storage), in which case the user simply signs in each time.
function readToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

function writeToken(token: string | null) {
  try {
    if (token) sessionStorage.setItem(TOKEN_KEY, token);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable */
  }
}

export default function App() {
  const prefersDark = useMediaQuery("(prefers-color-scheme: dark)");
  const theme = useMemo(() => makeTheme(prefersDark ? "dark" : "light"), [prefersDark]);
  const [token, setToken] = useState<string | null>(readToken);

  const signIn = (t: string) => {
    writeToken(t);
    setToken(t);
  };
  const signOut = () => {
    writeToken(null);
    setToken(null);
  };

  return (
    <ThemeProvider theme={theme}>
      <CssBaseline />
      {token ? <ChatPage token={token} onLogout={signOut} /> : <LoginPage onLogin={signIn} />}
    </ThemeProvider>
  );
}
