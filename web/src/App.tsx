import { useEffect, useState } from "react";

type Health = { status: string; version: string; model_version: string | null };

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [apiDown, setApiDown] = useState(false);

  useEffect(() => {
    fetch("/api/healthz")
      .then((r) => r.json())
      .then(setHealth)
      .catch(() => setApiDown(true));
  }, []);

  return (
    <main className="shell">
      <header>
        <h1>floodalley</h1>
        <p className="tagline">Flash Flood Alley nowcaster — San Marcos &amp; Blanco basins</p>
      </header>

      <section className="status">
        {health && (
          <p>
            API <span className="ok">●</span> v{health.version} · model:{" "}
            {health.model_version ?? "none yet (M5)"}
          </p>
        )}
        {apiDown && (
          <p>
            API <span className="down">●</span> not reachable — run <code>make api</code>
          </p>
        )}
        {!health && !apiDown && <p>checking API…</p>}
      </section>

      <p className="placeholder">The live map arrives in M7. This is the M1 shell.</p>

      <footer className="disclaimer">
        ⚠️ Experimental student project — <strong>not an official warning system</strong>. Always
        follow the National Weather Service and local emergency management.{" "}
        <strong>Turn Around, Don&apos;t Drown.</strong> This site never declares a crossing or
        river safe.
      </footer>
    </main>
  );
}
