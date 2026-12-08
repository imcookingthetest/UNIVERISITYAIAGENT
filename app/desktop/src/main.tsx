import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/inter";
import "@fontsource-variable/jetbrains-mono";
import "./styles/app.css";
import App from "./App";
import { applyPrefs } from "./prefs";

applyPrefs();      // before the first paint, so the motion and density settings (and the operating system's reduced-motion choice) apply from the first frame

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
