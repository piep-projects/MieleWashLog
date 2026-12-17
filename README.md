# Miele Wash Log

A Home Assistant custom integration that records **every wash cycle** of a Miele washing
machine or washer-dryer as one record, plus a Lovelace card that shows consumption per day,
month and year, the most recent cycles and averages per programme.

> **Unofficial.** This project is not made, endorsed or supported by Miele. It reads the
> entities of Home Assistant's built-in [Miele integration](https://www.home-assistant.io/integrations/miele/).

*Deutsch: siehe [unten](#deutsch).*

## Why

The Miele integration exposes energy and water consumption of the *current* programme.
Counting those values with `utility_meter` double-counts: at programme start the sensors
briefly jump back to the previous cycle's final value. Miele Wash Log instead stores one
record per cycle (start creates it, end completes it) and computes every total from the
records.

## Requirements

- Home Assistant **2026.11.3** or newer (the version it has been tested with).
- The Miele integration, set up with a **washing machine** or **washer-dryer**.
  Tested with a Miele WQ1000 only.

## Installation

1. HACS → ⋮ → *Custom repositories* → add `https://github.com/piep-projects/MieleWashLog`,
   category *Integration*.
2. Install **Miele Wash Log**, restart Home Assistant.
3. *Settings → Devices & services → Add integration → Miele Wash Log*, pick the machine.
   One entry per machine; several machines are possible.

## Card

The integration serves the card itself and registers it as a Lovelace resource
(storage-mode dashboards). In YAML-mode dashboards add the resource
`/miele_wash_log/miele-wash-log-card.js` (type `module`) yourself.

```yaml
type: custom:miele-wash-log-card
# all optional:
entry_id: 01ABC…            # needed only with more than one machine
title: Washing machine
sections: [running, summary, recent, programs]
recent_limit: 5
```

Texts follow the Home Assistant language (English, German); programme and phase names use
the Miele integration's translations.

## Energy dashboard

Each machine gets two sensors, shown on its Miele device: **Energy total** (kWh) and **Water
total** (L). They grow while a cycle is running and leave out the jump at programme start.

Add them under *individual devices* of the energy dashboard (electricity and water). If you
have a meter for the whole house, do not add the machine as a second water source: its
consumption is already part of the meter reading.

- The dashboard shows consumption from the installation of version 0.3.0 on; earlier cycles
  are not added.
- The sensors include `incomplete` cycles, so they can be higher than the totals in the card.

## How cycles are detected

- **Start**: machine status changes **to** `in_use`. **End**: status changes **away from**
  `in_use`.
- `unknown` / `unavailable` (e.g. a cloud outage) does not end a cycle.
- Only `finished` cycles count in the card's totals. A cycle that was running when Home Assistant
  restarted continues if the machine is still running, otherwise it is marked
  `incomplete` and shown but not counted.
- Averages per programme use only cycles that have that value; the count includes all.

**Known limitations**

- Pausing a programme (status leaves `in_use`) currently splits it into two records. The
  second one usually has no consumption values, so that part is missing from all totals.
- Aborted programmes are not yet detected; they are recorded as `finished`.
- Old cycles are not imported. Records cannot be edited or deleted.

## Data

All records are stored in `/config/miele_wash_log.db` (SQLite), separate from the recorder
database.

Services (all return a response, none change data): `miele_wash_log.get_summary`,
`get_recent` (`limit` 1–500), `get_by_program`, `get_entries`.

## Deutsch

Inoffizielle Home-Assistant-Integration (nicht von Miele): speichert jeden Waschgang einer
Miele-Waschmaschine oder eines Waschtrockners als Datensatz und zeigt Verbrauch je Tag, Monat
und Jahr, die letzten Waschgänge und Durchschnitte je Programm in einer Lovelace-Karte.
Installation über HACS als benutzerdefiniertes Repository (siehe oben), danach unter
*Einstellungen → Geräte & Dienste* „Miele Wash Log“ hinzufügen und die Maschine wählen.
Die Karte spricht Deutsch, wenn Home Assistant auf Deutsch eingestellt ist.

Für das Energie-Dashboard gibt es je Maschine die Sensoren „Energie gesamt“ und „Wasser gesamt“.
Trage sie dort bei den einzelnen Geräten (Strom und Wasser) ein. Gezählt wird ab der
Installation von Version 0.3.0.

## License

MIT — see [LICENSE](LICENSE). Icon: [Material Design Icons](https://pictogrammers.com/library/mdi/)
`washing-machine` (Apache-2.0).
