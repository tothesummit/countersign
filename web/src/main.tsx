import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import Popout from "./chart/Popout";
import Ask from "./lib/Ask";
import "./styles.css";

const alone = new URLSearchParams(location.search).get("chart");
createRoot(document.getElementById("root")!).render(<StrictMode>{alone ? <Popout start={alone.toUpperCase().slice(0, 80)} /> : <App />}<Ask /></StrictMode>);
