/**
 * The standalone replay viewer's entry: the page fills the document, and
 * nothing of the site comes with it.
 */

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import ReplayApp from "./ReplayApp";
import "../index.css";
import "./standalone.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ReplayApp />
  </StrictMode>,
);
