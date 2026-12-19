import { ClerkProvider } from "@clerk/react";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { installDiagnostics } from "../diag";
import { initTheme } from "../theme";
import "../styles.css";
import { AdminApp } from "./AdminApp";

// The admin interface: a second page at /admin with its own bundle. It shares
// the sign-in with the workspace and nothing else. See AdminApp for the door.
initTheme();
installDiagnostics();

const CLERK_PUBLISHABLE_KEY = import.meta.env.VITE_CLERK_PUBLISHABLE_KEY;
if (!CLERK_PUBLISHABLE_KEY) {
  throw new Error(
    "VITE_CLERK_PUBLISHABLE_KEY is not set. Vite reads it at BUILD time; see main.tsx.",
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ClerkProvider publishableKey={CLERK_PUBLISHABLE_KEY} afterSignOutUrl="/">
      <AdminApp />
    </ClerkProvider>
  </StrictMode>,
);
