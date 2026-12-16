# Übergabe

Einstieg für die nächste Person oder den nächsten Agenten. Der technische Stand steht in
[CURRENT_STATE.md](CURRENT_STATE.md), die Entscheidungen in [DECISIONS.md](DECISIONS.md). Frühere
Fortsetzungspunkte, Testpläne und Befunde stehen unverändert in
[history/handover-log.md](history/handover-log.md). Sie sind **keine** aktuellen Arbeitsaufträge.

## Wo das Projekt steht

- Umbau des Dashboards (Branch `feat/dashboard-room-overview`, Pull Request): Übersicht und
  Konfiguration, Raumkacheln gleicher Höhe, Raumdetails mit Informationen, Steuerung,
  Entscheidungen. Regeln: `specifications/dashboard.md` §2. Offen: Sichtprüfung in einer echten
  Home-Assistant-Instanz und mit fremden Themes; Merge nur auf Auftrag.

- Integration mit einem GlobalEntry (Config Entry 3.12). Das Manifest des Release-Commits ist `1.7.0`;
  veröffentlicht ist bisher nur die Vorabversion `1.7.0-rc.22`.
- In `main` gemergt: die Arbeitspakete A, D, B, C, E, F, G, H, I, J und K2-B1 (PR #93) sowie M1
  (PR #94, zentrale Koordination der Schaltergruppen mit gemeinsamen Schaltern,
  `SwitchGroupCoordinator` in `switch/group_control.py`), M1b (PR #95), M2a (PR #96), M2b (PR #97),
  M2c-B (PR #101) und die Startphasen-Korrektur (PR #103, `5813f2a`).
- M2c-A (Nachholen der Abwesenheitsaktion nach Start, Reload und Neustart) ist für `1.7.0` bewusst
  zurückgestellt und nicht umgesetzt; die Grenze steht in `CHANGELOG.md` und `CURRENT_STATE.md`.
- Die vollständige MIT-Lizenz liegt im Repository und, bytegleich, in
  `custom_components/adaptive_areas/LICENSE` (Test `tests/test_license.py`). Die HACS-Auslieferung
  ist am HACS-Quellcode und per Nachstellung geprüft; eine echte HACS-Installation auf HAOS fehlt.
- Bereinigung (K): K1 (Inventar), K2-0 (Sicherung mit geprüfter Wiederherstellung), K2-A (vier alte
  Worktrees entfernt, Branches erhalten) und K2-B1 (drei Dokumentationsfehler, PR #93) sind erledigt.
  Weitere Bereinigungen sind nicht freigegeben.
- Aktueller Arbeitsschritt: Release `1.7.0` (Pull Request `chore(release): 1.7.0` mit Manifest,
  Änderungsprotokoll und Statusdokumenten). Die IQS-Selbstbewertung ist aktualisiert; eine Stufe
  ist nicht nachgewiesen und wird nicht behauptet.
- Offen, jeweils nur auf eigenen Auftrag: Merge des Release-PR, `release.yml` mit `mode=verify`, die
  Umgebung `release` mit Required Reviewer (sonst scheitert `publish`), die Veröffentlichung für
  genau diese Version und danach die Abnahme auf Home Assistant OS (Liste in `CURRENT_STATE.md`;
  offener Nachweis, Fehler führen zu einer Patch-Version). Es gibt keine neue Entwicklungsserie.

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

Unbekannte Präsenz (M2a): Fallen alle messenden Präsenzquellen aus, wird die Area nach dem Timeout
intern `clear`, Licht und Schaltergruppen handeln dann nicht (keine Abwesenheitsaktion, keine
Freigabe manueller Sperren); bei wieder gemessener Abwesenheit wird die Aktion einmal nachgeholt.
Ein Reload vergisst die nachzuholende Aktion.

M2c-B: Die Zirkulationsanforderung von Area Climate bleibt bei ausgefallener Präsenzmessung erhalten,
solange die Komfortbedingungen sie tragen; sie startet nicht allein wegen unbekannter Präsenz.
Offen (M2c-A): Nachholen nach Start, Reload und Neustart mit gespeichertem `clear` für Lüfter,
Medienplayer und Teile der Schaltergruppen; ohne Besitzinformation nicht sicher, Produktentscheidung nötig.

M2b: Lüfter und Medienplayer folgen derselben Regel (`helpers/absence_gate.py`). Eine Meta Area gilt
nur als frei, wenn kein Mitglied anwesend und keines ausgefallen ist (`off` überstimmt kein
`unknown`); ein Mitglied ohne eigene Messquelle zählt nicht als ausgefallen. Offen: ein Bereich, der
beim Start schon mit ausgefallenen Quellen `clear` ist, holt die Aktion nicht nach; die Zirkulations-
anforderung von Area Climate siehe M2c-B; Meta-Area-
Lichtsteuerung nutzt Sekundärzustände, nicht `clear`; keine HAOS-Abnahme.

Manuelle Sperren von Schaltergruppen (M1b): Eine Sperre der ganzen Gruppe übersteht Reload und
Neustart; sie wird einmal beim ersten Area-Ereignis nach der ersten Präsenzauswertung beurteilt (frei:
endet, belegt: bleibt). Teilsperren leben nur im Speicher. Nach einem Absturz kann der gespeicherte
Zustand älter sein als die letzte manuelle Bedienung.

Startphase (2026-12-15): Klima-, Lüfter-, Medienplayer- und Schaltergruppensteuerung senden keinen automatischen Befehl, solange Home Assistant startet (`CoreState.running` fehlt). Klima bewertet den Zustand danach einmal (`async_at_started`); die übrigen spielen Ereignisse der Startphase nicht nach, der nächste Zustandswechsel entscheidet. Meta-Area-Lichtsteuerung wurde nicht untersucht. Einzelheiten: `DECISIONS.md`, „Start-up: no automatic device command“.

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
  Version nach der automatischen Verifikation; die Abnahme auf Home Assistant OS folgt danach. Ablauf: [RELEASING.md](RELEASING.md). Keine Tags oder
  Releases von Hand; der alte Draft `1.7.0` wird nicht angeklickt.
- Jede Änderung an der HAOS-Testinstanz. Keine unaufgeforderten Backups.
- Repository-Einstellungen (auch die noch fehlende Umgebung `release`).
- Aufräumen: Branches, Worktrees, Stashes und Dateien bleiben unangetastet, bis ein Auftrag sie
  nennt.

## Arbeitsbereiche auf dem Entwicklungsrechner

Aktuell abfragen mit `git worktree list` und `git stash list`; Stand 2026-12-14: nur der
Haupt-Checkout (keine weiteren Worktrees), neun lokale Branches und ein Stash, der veraltete lokale
Agentenregeln enthält und nicht angewendet wird. Neben dem Repository liegen drei lokale Ordner
(`adaptive-areas-graphify-backup-2026-12-05`, `adaptive-areas-local-archive`,
`adaptive-areas-local-backup-2026-12-05`), die noch nicht geprüft und nicht in der Sicherung aus
K2-0 enthalten sind.
