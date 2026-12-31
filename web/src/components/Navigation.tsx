import type { CSSProperties } from "react";
import {
  Bell,
  Bot,
  CalendarRange,
  Network,
  NotebookPen,
  Sparkles,
} from "lucide-react";

const tabs = [
  { id: "today", label: "Activity", Icon: CalendarRange },
  { id: "notes", label: "Notes", Icon: NotebookPen },
  { id: "reminders", label: "Reminders", Icon: Bell },
  { id: "assistant", label: "Assistant", Icon: Bot },
  { id: "map", label: "Map", Icon: Network },
  { id: "cleanup", label: "Cleanup", Icon: Sparkles },
] as const;

export type Tab = (typeof tabs)[number]["id"];

export function Navigation({
  tab,
  onChange,
}: Readonly<{ tab: Tab; onChange: (tab: Tab) => void }>) {
  return (
    <nav
      className="bottom-nav chrome liquid"
      aria-label="Main navigation"
      style={
        {
          "--nav-index": tabs.findIndex((item) => item.id === tab),
        } as CSSProperties
      }
    >
      <span className="nav-indicator" aria-hidden="true" />
      {tabs.map(({ id, label, Icon }) => (
        <button
          key={id}
          type="button"
          aria-label={label}
          aria-current={tab === id ? "page" : undefined}
          className={tab === id ? "active" : ""}
          onClick={() => onChange(id)}
        >
          <Icon size={22} strokeWidth={tab === id ? 2 : 1.75} aria-hidden="true" />
          <span className="nav-label" aria-hidden="true">
            {label}
          </span>
        </button>
      ))}
    </nav>
  );
}
