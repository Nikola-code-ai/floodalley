import { useEffect, useRef, useState } from "react";
import type { AssistantAnswer } from "../types";

type Turn = { q: string; a?: AssistantAnswer; error?: string };

const SUGGESTIONS = [
  "What's happening on the Blanco near Wimberley?",
  "Are there any flood warnings right now?",
  "How fast did the river rise in past floods at Wimberley?",
  "What does action stage mean?",
];

type Props = { open: boolean; onClose: () => void; seed: string | null; focusSite: string | null };

export default function Assistant({ open, onClose, seed, focusSite }: Props) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLDivElement>(null);

  async function ask(q: string) {
    if (!q.trim() || busy) return;
    setBusy(true);
    setDraft("");
    setTurns((t) => [...t, { q }]);
    try {
      const r = await fetch("/api/assistant/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: q, site: focusSite }),
      });
      if (!r.ok) throw new Error(`${r.status}`);
      const a = (await r.json()) as AssistantAnswer;
      setTurns((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, a } : x)));
    } catch {
      setTurns((t) =>
        t.map((x, i) =>
          i === t.length - 1 ? { ...x, error: "The assistant needs the live API (make api). Check the NWS directly in the meantime." } : x,
        ),
      );
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (open && seed) void ask(seed);
    if (open) input.current?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, seed]);
  useEffect(() => {
    // braces matter: smooth scrollIntoView returns a Promise in current Chromium, and an
    // effect that returns a non-function crashes React on cleanup
    void end.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns]);

  if (!open) return null;
  return (
    <aside className="drawer" aria-label="Ask the river assistant">
      <header className="panel-head">
        <div>
          <p className="eyebrow">Assistant</p>
          <h2>Ask the river</h2>
        </div>
        <button className="icon-btn" onClick={onClose} aria-label="Close assistant">×</button>
      </header>
      <div className="chat">
        {turns.length === 0 && (
          <div className="suggest">
            <p className="muted">Answers use live gauge data and cited sources. It will never tell you a crossing is safe.</p>
            {SUGGESTIONS.map((s) => (
              <button key={s} className="chip" onClick={() => ask(s)}>{s}</button>
            ))}
          </div>
        )}
        {turns.map((t, i) => (
          <div key={i} className="turn">
            <p className="q">{t.q}</p>
            {!t.a && !t.error && <p className="a muted">Checking gauges and sources…</p>}
            {t.error && <p className="a warn">{t.error}</p>}
            {t.a && (
              <div className="a">
                <p>{t.a.text}</p>
                {t.a.data_timestamps.length > 0 && (
                  <p className="stamp">Data: {t.a.data_timestamps.join(" · ")}</p>
                )}
                {t.a.citations.length > 0 && (
                  <ol className="cites">
                    {t.a.citations.map((c) => (
                      <li key={c.id}>
                        <a href={c.url} target="_blank" rel="noreferrer">{c.title}</a>
                        <span className="muted"> — {c.publisher}, {c.as_of}</span>
                      </li>
                    ))}
                  </ol>
                )}
                <p className="stamp">{t.a.disclaimer}</p>
              </div>
            )}
          </div>
        ))}
        <div ref={end} />
      </div>
      <form className="ask" onSubmit={(e) => { e.preventDefault(); void ask(draft); }}>
        <label htmlFor="ask-input" className="sr-only">Your question</label>
        <textarea
          id="ask-input"
          ref={input}
          rows={2}
          value={draft}
          placeholder="Ask about a river, a town, or past floods…"
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void ask(draft); }
          }}
        />
        <button className="btn" type="submit" disabled={busy || !draft.trim()}>Ask</button>
      </form>
    </aside>
  );
}
