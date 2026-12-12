---
name: sprint-case
description: Turn a remembered tight connection ("made the 08:03 at Rotterdam from 6 to 14 with 10 s spare") or an impossible one into a golden or negative case file in data/golden/ or data/negative/, checked against the frozen timetable. Use when the user describes a transfer they made, missed, or know is impossible.
allowed-tools: Read, Write, Edit, Bash(make lookup *), Bash(make cases)
---

# Writing a golden or negative case

Golden cases are tight connections the engine must find. Negative cases are transfers it must
never offer. The format is in `docs/golden-cases.md`; read it first.

## Steps

1. **Collect what the user remembers:**
   - transfer station
   - arriving train (time, train number, platform)
   - departing train
   - the journey's origin and destination
   - profile (default `running`)
   - outcome (`room` / `just` / `missed`), seconds to spare, and the date they did it

   For a negative case, also get *why* it is impossible.
2. **Pick the fixture** (a frozen timetable):
   - `tt2027_20261214`: the NS 2027 timetable (valid from 13 Dec 2026). Dates 2026-12-14 (Mon) or 2026-12-15 (Tue).
   - `tt2026_20261211`: the NS 2026 timetable. Dates 2026-12-11 (Fri) or 2026-12-12 (Sat).

   If the user's date is not covered, use a matching weekday in the fixture and keep the real
   date in `observed.on`. Tell the user you did this.
3. **Look it up; never invent train numbers or platforms:**
   `make lookup FIXTURE=<fixture> DATE=<YYYY-MM-DD> STATION=<name or code> TIME=<HH:MM>`
   It lists the calls within 20 minutes of `TIME` (all calls without it; `TRAIN=<number>`
   filters on one train) with arrival, departure, platform, train number, product and route.
   Use NS station names ("Schiedam Centrum", not "Schiedam Centraal") or NS codes (`sdm`).
4. **Write `data/<golden|negative>/<id>.yaml`:**
   - The file name must equal `id`.
   - Start the file with the schema line from `docs/examples/`.
   - Quote names that begin with an apostrophe (`"'s-Hertogenbosch"`) or use the code.
   - Identify each train by number and/or time, and add the platform when only a time is known.
5. **Run `make cases`.** Fix every error it reports; the messages say what to change. Then
   report the resolved transfer: both trains, both platforms, and the seconds available.
6. **If the timetable disagrees with the user's memory** (another platform, another time),
   show them the lookup output and ask. Never "fix" their memory silently.

## Rules

- Never edit the transfer model or the engine to make a case pass. A case records reality.
- Times after midnight continue counting on the service date: `24:15`.
- One case per file; ids are lowercase with `-`, `.` or `_`.
