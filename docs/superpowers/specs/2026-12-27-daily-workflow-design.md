# V4ULT daily workflow: plan, version 3

Status: proposal. Nothing is built. Version 1 was reviewed by four independent reviewers
(daily use, code and data safety, rival apps, AI control) and changed a lot; see "What the review changed".

## Aim

Open V4ULT each morning, see what matters today, press Start, and be told what comes next. Change
any of it by tapping, or by asking an AI.

**It works if** V4ULT is opened on most days for three weeks, and work on a deadline starts before its last day.

**It fails if** looking after the plan takes longer than it saves, or the notifications get turned off.

**Not in scope:** the AI agents or a chatbot. V4ULT gives them safe controls.

## Decided by the user (version 3)

- Focus, planner and AI control are all wanted, not one of them.
- Talking to an AI is the main way in. Typing things into forms is what they want to avoid.
- Timers should pop up on Windows, not only in the browser.

So the first three parts below are built in one go, in this order, each tested before the next:

1. **Engine, timers, AI tools and Windows popups.** "Set a timer for 10 minutes" works from a chat.
2. **Today, focus, to-dos and calmer reminders.** The screen shows whatever the AI or the user changed, live.
3. **Plan my day.** The AI asks for class times once, or reads them from a pasted timetable, so there is no form to fill.

"Break big work down" and "Look back" follow after some weeks of real use.

## A chat for V4ULT

- Any new AI chat on the desktop that has the V4ULT tools can do this. A chat kept only for V4ULT works the same way.
- The hub keeps the state, not the chat. An old chat, a new chat and the app always agree.
- The AI only acts when spoken to. Timers, reminders and block starts come from the hub, with no AI running.
- An AI takes a few seconds and some usage for each request. So the app also has one box that understands
  simple lines such as "timer 10m pasta" without any AI.

## Windows popups

- Browser notifications already appear as Windows popups, but only while the browser is running, and their timing
  goes through Google's servers.
- A small helper in the Windows tray fixes both. It asks the hub for running timers over the existing cable link,
  counts down by itself, and shows a real popup with sound, **Done** and **+5 min**.
- It keeps the timers it knows, so they still ring if the laptop drops off after they were set.
- The computer must be awake. The phone still gets its own push.
- With the helper running, the browser on that computer stays quiet for timers, so nothing shows twice.

## The logic

Five kinds of thing, and one rule each:

| Thing | Example | Rule |
| --- | --- | --- |
| Event | Class, dinner, an exam to sit | Takes up time. Over when it ends. Never "overdue". |
| Deadline | Report due Friday | Must be finished by a time. Stays open until ticked. |
| To-do | Buy tape | No nagging. Can have a day. |
| Work block | 14:00 to 15:00, report | Time set aside for a deadline or to-do. |
| Session | Worked 25 min on the report | What really happened. Logged by itself. |

- A deadline in Apple Calendar **is** the work item. It is never typed again as a task.
- Finishing a block or a session never finishes the deadline. Only a tick does.
- A block that was missed asks "move, or drop?" once. It does not pile up.
- V4ULT suggests and says why. It never moves a block you placed, or one that is done or running.
- Code does the date and time sums. An AI only says what should change.

## The Today screen

The Activity tab grows into this. There is no extra tab.

```
TODAY                              Sun 27 Dec
----------------------------------------------
NOW    Report                     [Start 25 min]
       due Friday, last worked on 2 days ago
NEXT   18:00  Dinner

DEADLINES
  Report        5 days left    2 h 10 done
  Slides        1 day left     not started   (!)

TO-DO
  [ ] Buy tape
----------------------------------------------
Timer: Pasta 07:42                    [Cancel]
```

A focus session fills the screen: one thing, a countdown, and the note that goes with it. At the end:
**Done**, **More time** or **Stop**. Stop asks "what's the next step?" and shows the answer at the next start.

## Releases

Each one is useful alone and goes live alone.

### 1. Today, focus and timers (parts 1 and 2)
- Today screen from the calendar deadlines that already exist.
- Start a focus session on any deadline or to-do. Time is logged by itself.
- Quick timers with a name, several at once, from 5 seconds to 24 hours.
- Plain to-dos that do not nag.
- Fewer, better notifications: one morning summary, one the evening before a deadline or exam, and the
  end of a timer. These replace the push every two hours. Deadline pushes wait while a session runs.
- An exam is something to attend, so it stops being "overdue" once it starts.
- AI tools: see today, find, start and cancel a timer, add or change a to-do, finish, undo.

### 2. Plan my day (part 3)
- Set up once, by telling the AI: class times, and the hours you are willing to work.
- "Plan my day" fills the free gaps, with breaks. You accept, drag or remove.
- "I'm behind" refits what is left and lists what no longer fits.
- A push when a block starts.
- A warning when a deadline needs more hours than are left. It uses a one-tap size: S, M or L.
- AI tools: plan the day, move a block or everything left.

### 3. Break big work down
- From a deadline, make sessions over the days before it, each with a first step.
- An AI that has read the project notes can suggest them. You approve.
- Quick capture: "buy tape tomorrow 5pm" in one box.

### 4. Look back
- Weekly review: hours by project, what slipped, how guesses compared with real time.
- A short summary note each week, so the second brain remembers it.
- Weekly targets, such as gym three times. No streaks.

## AI control

| Tool | What it does |
| --- | --- |
| `get_today(day)` | Now, next, later, deadlines, to-dos, timers, free gaps |
| `find(query)` | Matching items with their ids |
| `save_task(id?, title, due?, size?)` | Add or change a to-do. An unknown id is an error, never a new item |
| `finish(what)` | Tick it, or return choices if the name fits several |
| `start_timer(seconds, label?, item?)` | Returns the end time. Asked twice, returns the same timer |
| `cancel_timer(which?)` | Cancels, or returns choices if several run |
| `undo(change)` | Puts it back, unless it changed since |
| `plan_day(...)`, `move(...)` | Release 2 |

- **At once, with Undo in the app:** timers, to-dos, finishing, moving blocks.
- **After your OK:** anything in Apple Calendar, pushing a deadline later, deleting, clearing a day.
- Works the same over MCP and REST, so any AI that can call tools can use it.
- Titles from a shared calendar are passed on as data. A title cannot be trusted as an instruction.
- **Limit today:** only AIs on the desktop or the laptop can reach the hub. A phone chatbot needs a separate,
  careful access decision.

## How it is stored

| Option | For | Against |
| --- | --- | --- |
| Notes in the vault | Readable, already syncs | Phone and PC editing one day note make clashing copies; plans clutter memory search |
| Apple Calendar | Shows everywhere | The calendar is shared with other people |
| **The hub's own database (recommended)** | Safe with several devices and AIs; undo is possible | Needs its own offline copy and backup |

- New `planner.sqlite` in the data folder: blocks, sessions, timers, extra facts about work items, change log.
  It cannot be rebuilt, so it joins the backup.
- Extra facts hang on the calendar event's `uid`, plus the date for a repeating event, not on the list key,
  which changes when an event moves. A to-do note gets an `id:` the first time it is used.
- One planner service does the checks, the change log and undo. The app, REST and MCP all call it.
- The app keeps a copy of today and queues taps made offline, each with its own id so none counts twice.
- A session started offline counts from when Start was tapped.

## Timers, honestly

- The hub keeps the end time and wakes for it, instead of looking once a minute. Timers survive a restart.
- With V4ULT open, the countdown is exact and can chime.
- With an iPhone locked, the hub sends a notification. It usually takes seconds, but Apple does not promise when,
  Focus mode can hide it, and the laptop must be on. Fine for focus sessions. For something that must not be missed,
  use the iPhone's own timer.
- A timer notification more than two minutes late is dropped, and the app shows it as missed.
- V4ULT cannot block other apps. An iPhone Focus mode can.

## What the review changed

| Version 1 | Now | Why |
| --- | --- | --- |
| Day plan saved as a note | Saved in the hub's database | Notes would clash between devices |
| Tasks and estimates first | Calendar deadlines first, sizes later | Real deadlines are already in the calendar |
| "Plan my day" on guesses | After class times are set | It would book work during lectures |
| Morning and evening pushes added | They replace the two-hourly ones | Too many get muted |
| Minutes estimated for each task | S, M or L, compared with logged time | Nobody keeps typing estimates |
| Streaks | Weekly targets | Research links broken streaks to giving up |
| New Today tab | Activity becomes Today | It already does half of it |
| No way back from an AI mistake | Change log and Undo | AIs will get things wrong |

**Kept against advice:** two reviewers would postpone quick timers, since Siri does them well. They were asked for
by name, and focus sessions need the same machinery, so they stay in release 1.

## Order of work

Focus first, planner first and AI control first were offered. The user wants all three. AI control and timers go
first, because the other two are used through them.

## Checks before building release 1

- Try a 30-second and a 25-minute timer push on the real iPhone, locked and unlocked. If they are often late,
  timers are labelled "while V4ULT is open".
- Confirm the exam and submission split on the titles really in the calendar.
