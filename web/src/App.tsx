import { useEffect, useRef, useState } from "react";
import { Assistant } from "./features/assistant/Assistant";
import { useCalendar } from "./features/calendar/useCalendar";
import { CleanPill } from "./features/cleanup/CleanPill";
import { Cleanup } from "./features/cleanup/Cleanup";
import { MapView } from "./features/map/MapView";
import { Notes, createNote, useWide } from "./features/notes/NotesView";
import { finalizeNote, folderOf, isAssistant, shownFolder, useDocs } from "./features/notes/notes";
import { EMPTY_REMINDER_DRAFT, Reminders } from "./features/reminders/RemindersView";
import { stem, type Reminder } from "./features/reminders/reminders";
import { SearchBox, SearchResults } from "./features/search/SearchBox";
import { Activity } from "./features/activity/Activity";
import { QuickTimer } from "./features/timers/QuickTimer";
import { TimerBar } from "./features/timers/TimerBar";
import { timerCommand } from "./features/timers/timers";
import { Dialog } from "./components/Dialog";
import { Navigation, type Tab } from "./components/Navigation";
import { Wallpaper } from "./features/wallpaper/Wallpaper";
import { useAppUpdate } from "./lib/appUpdate";
import { useOpenRequest } from "./lib/openRequest";
import { useEscape } from "./components/useEscape";
import { useScreens } from "./components/useScreens";

const TAB_ORDER: Tab[] = ["today", "notes", "reminders", "assistant", "map", "cleanup"];
import type { Store } from "./sync/db";
import { getStore, useSync } from "./sync/useSync";
import "./styles/screens.css";
import "./styles/organise.css";

export default function App() {
  const sync = useSync();
  const docs = useDocs();
  const calendar = useCalendar();
  const wide = useWide();
  const [store, setStore] = useState<Store | null>(null);
  const [query, setQuery] = useState("");
  const [reminderDraft, setReminderDraft] = useState(EMPTY_REMINDER_DRAFT);
  const [missing, setMissing] = useState<string | null>(null);
  const { screen, previous, go, back, replace } = useScreens({
    docs,
    onTraverse: () => (setQuery(""), setMissing(null)),
  });
  const { tab, folder, open } = screen;
  useEscape({ query, clearSearch: () => (setQuery(""), (document.activeElement as HTMLElement | null)?.blur()), back });
  const setOpen = (path: string | null) => (path === null ? back() : go({ open: path }));
  // Screens slide in from the side of the tab they come from.
  const [moved, setMoved] = useState<{ tab: Tab; dir?: "next" | "prev" }>({ tab });
  if (moved.tab !== tab)
    setMoved({ tab, dir: TAB_ORDER.indexOf(tab) > TAB_ORDER.indexOf(moved.tab) ? "next" : "prev" });
  // A note shows in an editor: a new build waits for it to close.
  const editorOpen =
    !query.trim() &&
    open !== null &&
    ((tab === "notes" && !isAssistant(open)) || (tab === "assistant" && isAssistant(open)));
  const shown = useRef<string | null>(null);
  if (editorOpen) shown.current = open;
  const reloading = useRef(false);
  /**
   * Loads the new build once the last note shown is saved, however it closed: its editor's flush lands first,
   * then its draft is named or dropped, as back does. Another call while this one waits does nothing.
   */
  async function reload() {
    if (reloading.current) return;
    reloading.current = true;
    await new Promise((resolve) => setTimeout(resolve, 0)); // the editor's flush is queued before what follows
    if (store && shown.current) await finalizeNote(store, shown.current).catch(console.error);
    location.reload();
  }
  const updateReady = useAppUpdate(editorOpen, { reload });

  useEffect(() => {
    // Before any note opens: drafts left open by an app that was killed are closed now.
    getStore()
      .then(async (s) => (await s.settleDrafts().catch(console.error), s))
      .then(setStore, console.error);
  }, []);
  // Edits only reach the outbox: send them soon after the user stops, not at the next 30 s tick.
  // A run that changes nothing in the store (offline, too large) does not set this off again.
  const { syncNow } = sync;
  useEffect(() => {
    if (!store) return;
    let timer: ReturnType<typeof setTimeout>;
    const leave = store.subscribe(() => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        if ((await store.outbox()).length) syncNow();
      }, 1500);
    });
    return () => (leave(), clearTimeout(timer));
  }, [store, syncNow]);
  // A tapped reminder notification: opened like any link, so an open note closes and saves as usual.
  useOpenRequest({
    store,
    docs,
    syncing: sync.state === "syncing",
    syncNow, // the reminder may be newer than this device's copy
    open: openNote,
    missing: (path) => setMissing(stem(path)),
  });
  if (!store) return <Wallpaper />;
  const command = timerCommand(query);

  function openNote(path: string) {
    if (sync.conflicts.includes(path)) sync.dismissConflict(path);
    setQuery("");
    go(isAssistant(path) ? { tab: "assistant", open: path } : { tab: "notes", folder: folderOf(path), open: path });
  }

  /** The map hears of a new note before the next sync brings it here. */
  function openFromMap(path: string) {
    if (!docs.some((d) => d.path === path)) syncNow()
    openNote(path)
  }

  function openLink(target: string) {
    const name = target.split(/[#|]/)[0].trim();
    const hit = docs.find((d) => stem(d.path).toLowerCase() === name.toLowerCase());
    if (hit) openNote(hit.path);
    else if (name) setMissing(name);
  }

  function tick(item: Reminder) {
    void store!.queueTick(item.path, !item.done).then(sync.syncNow);
  }

  const noteOpen =
    !wide && open !== null && ((tab === "notes" && !isAssistant(open)) || (tab === "assistant" && isAssistant(open)));

  return (
    <>
      <Wallpaper />
      <div className="status-band" aria-hidden="true" />
      <div className={`app ${noteOpen ? "note-open" : ""}`}>
        {/* A solid band under the status bar on every tab; search only where there is something to find. */}
        <header className="app-top">
          {(tab === "today" || tab === "notes" || tab === "reminders") && <SearchBox value={query} onChange={setQuery} />}
          <TimerBar />
          {tab !== "cleanup" && <CleanPill onOpen={() => (setQuery(""), go({ tab: "cleanup" }))} />}
        </header>
        <main className="app-main" data-dir={moved.dir}>
          {command !== null ? (
            <QuickTimer
              command={command}
              onStarted={() => (setQuery(""), (document.activeElement as HTMLElement | null)?.blur())}
            />
          ) : query.trim() ? (
            <SearchResults query={query} docs={docs} onOpen={openNote} />
          ) : tab === "today" ? (
            <Activity docs={docs} sync={sync} calendar={calendar} onTick={tick} onOpen={openNote} />
          ) : tab === "notes" ? (
            <Notes
              docs={docs}
              store={store}
              folder={folder}
              open={open && !isAssistant(open) ? open : null}
              previous={previous}
              setFolder={(f) => go({ folder: f, open: null })}
              setOpen={setOpen}
              onOpenLink={openLink}
              onOpen={openNote}
              onChanged={sync.syncNow}
            />
          ) : tab === "reminders" ? (
            <Reminders
              docs={docs}
              store={store}
              calendar={calendar}
              draft={reminderDraft}
              setDraft={setReminderDraft}
              onTick={tick}
              onOpen={openNote}
              onChanged={sync.syncNow}
            />
          ) : tab === "assistant" ? (
            <Assistant docs={docs} store={store} open={open} setOpen={setOpen} onOpenLink={openLink} onOpen={openNote} />
          ) : tab === "map" ? (
            <MapView onOpen={openFromMap} />
          ) : (
            <Cleanup docs={docs} onOpen={openNote} onChanged={sync.syncNow} />
          )}
        </main>
        <Navigation
          tab={tab}
          onChange={(next) => {
            setQuery("");
            go({ tab: next });
          }}
        />
      </div>
      {updateReady && editorOpen && (
        // Closing the note is enough: with no editor open, the new build loads.
        <button type="button" className="update-pill chrome" onClick={() => replace({ open: null })}>
          Update ready
        </button>
      )}
      {missing && (
        <Dialog title="No such note" onClose={() => setMissing(null)}>
          <p>There is no note called “{missing}”. Create it?</p>
          <div className="dialog-actions">
            <button type="button" className="ghost" onClick={() => setMissing(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="primary"
              onClick={async () => {
                const name = missing;
                setMissing(null);
                const path = await createNote(store, shownFolder(folder), `${name}\n`);
                openNote(path);
                sync.syncNow();
              }}
            >
              Create
            </button>
          </div>
        </Dialog>
      )}
    </>
  );
}
