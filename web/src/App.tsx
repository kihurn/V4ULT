// Placeholder until the screens exist: the cached notes, the sync state and a way to add a note.
import { useEffect, useState, type FormEvent } from "react";
import { DotText } from "./components/DotText";
import { PixelBackground } from "./components/PixelBackground";
import type { LocalDoc } from "./sync/db";
import { nameFromFirstLine } from "./sync/names";
import { getStore, useSync } from "./sync/useSync";

function useDocs() {
  const [docs, setDocs] = useState<LocalDoc[]>([]);
  useEffect(() => {
    let leave = () => {};
    let unmounted = false;
    getStore()
      .then((store) => {
        if (unmounted) return;
        const load = () => void store.docs().then(setDocs);
        leave = store.subscribe(load);
        load();
      })
      .catch(console.error);
    return () => {
      unmounted = true;
      leave();
    };
  }, []);
  return docs;
}

export default function App() {
  const sync = useSync();
  const docs = useDocs();
  const [line, setLine] = useState("");

  async function add(event: FormEvent) {
    event.preventDefault();
    if (!line.trim()) return;
    const store = await getStore();
    const name = nameFromFirstLine(line, "Notes", await store.paths());
    await store.saveLocal(`Notes/${name}`, `${line}\n`);
    setLine("");
    sync.syncNow();
  }

  return (
    <>
      <PixelBackground />
      <main className="login-page">
        <section className="glass login-card">
          <h1>
            <DotText text="V4ULT" />
          </h1>
          <p className="muted" role="status">
            {sync.denied ? "not allowed" : sync.state}
            {sync.pending > 0 && ` · ${sync.pending} waiting`}
          </p>
          <form onSubmit={add}>
            <label>
              New note
              <input value={line} onChange={(event) => setLine(event.target.value)} />
            </label>
          </form>
          <ul aria-label="Notes">
            {docs.map((doc) => (
              <li key={doc.path}>{doc.path}</li>
            ))}
          </ul>
        </section>
      </main>
    </>
  );
}
