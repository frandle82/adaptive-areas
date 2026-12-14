# Übergabe

Einstieg für die nächste Person oder den nächsten Agenten. Der technische Stand steht in
[CURRENT_STATE.md](CURRENT_STATE.md), die Entscheidungen in [DECISIONS.md](DECISIONS.md). Frühere
Fortsetzungspunkte, Testpläne und Befunde stehen unverändert in
[history/handover-log.md](history/handover-log.md). Sie sind **keine** aktuellen Arbeitsaufträge.

## Wo das Projekt steht

- Integration mit einem GlobalEntry (Config Entry 3.12), Manifest `1.7.0-rc.22`.
- Die Arbeitspakete A, D, B, C, E, F, G, H und I sind in `main` gemergt (I mit PR #91, `f8ccb99`).
- Gegenwärtiges Arbeitspaket: J (MIT-Lizenz im Installationspaket); mit dem Merge seines PR
  abgeschlossen. Die Lizenz liegt dann im Repository und, bytegleich, in
  `custom_components/adaptive_areas/LICENSE`; der ursprüngliche Copyright-Hinweis bleibt.
- Offen ist K, nur nach eigenem Auftrag. Ebenso offen: IQS-Gesamtprüfung.
- Nächste Version ist die stabile `1.7.0`: noch nicht vorbereitet, nicht veröffentlicht.
- Abnahme auf Home Assistant OS steht aus (Liste in `CURRENT_STATE.md`).

## Wo was liegt

Alle Pfade unter `custom_components/adaptive_areas/`:

| Thema | Ort |
| --- | --- |
| Setup, Versionsprüfung, Unload | `__init__.py`, `runtime_data.py`, `global_entry.py` |
| Areas und Meta-Areas | `base/adaptive.py` |
| Präsenz und Zustände | `binary_sensor/presence.py`, `helpers/sources.py`, `helpers/brightness.py` |
| Licht | `light.py`, `helpers/light_priority.py`, `helpers/light_ownership.py`, `helpers/light_hierarchy.py`, `helpers/meta_light_control.py` |
| Schaltergruppen | `switch/group_control.py` |
| Klima | `switch/climate_control.py`, `helpers/climate_override.py`, `helpers/climate_profile.py` |
| Speichern und Validieren | `area_config.py`, `config_flow.py` |
| Panel | `websocket.py`, `dashboard.py`, `frontend/`, `dashboard_texts/` |

Einstiege je Thema, Datei- und Funktionsbaum, Abhängigkeitsbefehle:
[graphify-out/README.md](../graphify-out/README.md). Architektur: [ARCHITECTURE.md](ARCHITECTURE.md). Dashboard:
[specifications/dashboard.md](specifications/dashboard.md) §2.

## Verbindliche Produktentscheidungen

- Einfache Erweiterung von Home Assistant (Präsenz und daraus abgeleitete Automationen), keine
  eigene Steuerplattform. Maßstab ist die Integration Quality Scale.
- Unbekannt bleibt unbekannt; fehlende Messwerte werden nicht geschätzt.
- Die Konfiguration des Nutzers ist maßgeblich; geteilte Lampen sind erlaubt (first come, first
  served). Eine Entität hat höchstens eine Home-Assistant-Area (eigene vor der des Geräts).
- Manuelle Eingriffe: je Funktion eigene Regeln, siehe Tabelle in `CURRENT_STATE.md`.
- Informative Module (Cleaning Tracker) steuern keine Geräte.
- Nur stabile Versionen `MAJOR.MINOR.PATCH`, keine weiteren Vorabversionen.

## Bekannte Grenzen

Gemeinsam genutzte Thermostate: Mehrere Areas am selben Thermostat können konkurrierende Befehle
senden; jeden Thermostat nur einer Area zuordnen. Weitere Grenzen unter „Open technical risks and
limits“ in `CURRENT_STATE.md`.

## Vor Änderungen

1. Git-Preflight: Worktree, Branch, `HEAD`, Status; bei Abweichungen anhalten und fragen.
2. Graphify-Analyse für funktionale Änderungen (`CLAUDE.md`), passender Projekt-Skill.
3. Tests nach [TESTING.md](TESTING.md): betroffene Tests, `scripts/test stable`, für Panel
   `node tests/frontend/run.mjs` und `cold-start.mjs`, `scripts/lint`,
   `python3 scripts/check_docs.py`.
4. Verhaltensänderungen mit Regressionstest; Übergabe und Stand nach größeren Änderungen
   nachführen.

## Nur nach ausdrücklicher Freigabe

- Commit, Push, Branch, Pull Request und Merge.
- Release: Vorbereitung nur auf Auftrag, Veröffentlichung nur auf eigenen Auftrag für genau diese
  Version nach Abnahme auf Home Assistant OS. Ablauf: [RELEASING.md](RELEASING.md). Keine Tags oder
  Releases von Hand; der alte Draft `1.7.0` wird nicht angeklickt.
- Jede Änderung an der HAOS-Testinstanz. Keine unaufgeforderten Backups.
- Repository-Einstellungen (auch die noch fehlende Umgebung `release`).
- Aufräumen: Branches, Worktrees, Stashes und Dateien bleiben unangetastet, bis ein Auftrag sie
  nennt.

## Arbeitsbereiche auf dem Entwicklungsrechner

Aktuell abfragen mit `git worktree list` und `git stash list`; Stand 2026-12-14: neben dem
Haupt-Checkout vier weitere Worktrees (`…-combined`, `…-combined8a`, `…-presence`, `…-rc22`) und
ein Stash, der veraltete lokale Agentenregeln enthält und nicht angewendet wird.
