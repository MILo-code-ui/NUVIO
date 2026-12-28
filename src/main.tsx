import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./index.css";

class StartupErrorBoundary extends React.Component<{ children: React.ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error) {
    console.error("NUVIO failed to render:", error);
  }

  render() {
    if (this.state.failed) {
      return <main style={{minHeight:"100vh",display:"grid",placeContent:"center",gap:14,padding:24,background:"#07111f",color:"#edf6ff",fontFamily:"system-ui",textAlign:"center"}}>
        <strong style={{fontSize:28,letterSpacing:".18em"}}>NUVIO</strong>
        <h1>NUVIO could not start</h1>
        <p>The page loaded, but the interface encountered an error.</p>
        <button onClick={() => window.location.reload()}>Reload NUVIO</button>
        <a href="https://github.com/MILo-code-ui/NUVIO/issues" style={{color:"#75dcff"}}>Report this problem</a>
      </main>;
    }
    return this.props.children;
  }
}

const root = document.getElementById("root");
if (root) {
  ReactDOM.createRoot(root).render(
    <React.StrictMode><StartupErrorBoundary><App /></StartupErrorBoundary></React.StrictMode>
  );
}
