# Dashboard-Spezifikation – Adaptive Areas

Normative Referenz für das Dashboard. Verbindlich nach Approval Gate 1 (siehe §16).
Status-Begriffe: Implemented (im Code verifiziert), Approved (freigegeben), Planned (geplant, nicht umgesetzt), In Progress, Verified (durch Tests oder Prüfung belegt).

Ursprüngliche Analysebasis: `main` @ 3b1bd6a; damalige Testsuite `.tox/ha-stable` (Home Assistant 2026.10.4) mit 563 bestandenen Tests. Navigation und Design wurden gegen 1.7.0-rc.17 (`98b946a`) abgeglichen. JSON-Validierung ohne Fehlerausgabe.
Not verified: Lint und pre-commit (nicht in einer Kopie ausgeführt), Sichtprüfung in einer echten Home-Assistant-Instanz.
Alle normativen Aussagen stehen hier. Die Drei-Tab-Navigation und der in 1.7.0-rc.15 abgenommene Designstandard stehen in §2. §14 und die Gate-Vermerke in §16 sind historische Planungsstände.

---

## 0. Produktdefinition

Adaptive Areas is a monitoring, diagnostics and administration dashboard for Home Assistant, combining read-only runtime monitoring with permission-controlled configuration management.

Drei Modi, klar getrennt:
- **Monitoring** (alle angemeldeten Nutzer, soweit die bestehende Leseberechtigung reicht)
- **Runtime-Analyse** (Administrator)
- **Administration** (Administrator, Schreibpfade)

---

## 1. Traceability Matrix

Legende Status: Impl. = Implemented · Teil = teilweise implementiert · Offen = Planned · Entfall = nur mit Freigabe · Ersetzt = durch eine spätere freigegebene Entscheidung überholt. Die Begriffe entsprechen §0. Die Spalten „Existing“ und „New Requirement“ geben den Stand vor 1.7.0-rc.10 wieder.

| # | Existing Requirement (Soll-Bild / Phase E / Code) | New Requirement (Konzept) | Konflikt | Entscheidung | Status | Acceptance Criteria |
|---|---|---|---|---|---|---|
| T1 | Admin-Schreibpfade: `create_area`, `update_area`, `delete_area`, `update_global_configuration` | Konzept „read-only“ | Ja | Schreibpfade bleiben, als Administration abgegrenzt | Impl. | Non-Admin erhält `forbidden` bei allen 4 Befehlen (Test, s. §3) |
| T2 | Navigation: Überblick, Bereiche, Lichtsteuerung, Klimasteuerung, Einstellungen | Monitoring, Runtime, Admin-Gruppen | Ja (Struktur) | Ersetzt durch §2.1 (rc.10): drei Hauptreiter und Menü | Ersetzt | Navigation gemäß §2.1 |
| T3 | Lichtsteuerung nur über Funktions-Tab (Soll §Lichtsteuerung) | Lighting im Area-Detail | Doppelung | Ersetzt (rc.10): kein Funktions-Tab; Konfiguration unter „Konfiguration“, Laufzeitstatus unter „Analyse“ | Ersetzt | Keine doppelte Darstellung derselben Felder |
| T4 | Klima: genau 6 Felder, keine Sollwerte (Soll §Klimasteuerung) | Environment-Anzeige | keine | Ersetzt (rc.17): Klimaprofile mit Zieltemperaturen, siehe `DECISIONS.md` („Climate profiles“) | Ersetzt | Gemäß `DECISIONS.md` |
| T5 | Verbotene sichtbare Begriffe (Soll §Verboten) | Technische Begriffe nur in Admin-Diagnostik | keine | Übersetzte Anzeige; Keys nie sichtbar | Offen | Test: keine Keys/Enums im sichtbaren Text (DE/EN) |
| T6 | Eigenes EN/DE-Objekt im Panel (Ist) | Zentrale `dashboard_texts/*.json` (2026-11-22; vorher `translations/*.json`, siehe §8) | Ja | `adaptive_areas/get_dashboard_texts`, Fallback `en` (§8) | Offen | Test je Sprache; fehlende Schlüssel → EN |
| T7 | Keine Gerätesteuerung, keine generische Steuerung | Keine neuen Steuerpfade | keine | Nicht eingeführt | Impl. | Kein neuer Befehl mit Service-Aufruf |
| T8 | Area-Detail: Presence, Lights, Environment, Sources, Controls (Ist) | Area-Details gruppiert, Trace-Auszug | keine | Gruppierung, Trace-Auszug in Area-Detail | Teil | Gruppen im Bereichsdetail |
| T9 | Environment-Daten in Summary/Detail (Ist) | Environment-Ansicht | keine | Ersetzt (rc.10): keine eigene Ansicht; Werte auf Bereichskarten und im Bereichsdetail | Ersetzt | Nur vorhandene Felder |
| T10 | Cleaning-Daten in Summary (Ist) | Cleaning-Ansicht | keine | Menüansicht aus vorhandenen DTOs, kein Hauptreiter | Teil | Nur vorhandene Felder |
| T11 | Room Usage in Summary (Ist) | Room-Usage-Ansicht | keine | Menüansicht aus vorhandenen DTOs, kein Hauptreiter | Teil | Nur vorhandene Felder |
| T12 | Diagnostics: `get_diagnostics` (admin) + native HA-Diagnose | Diagnostics-Ansicht | keine | Teil des Reiters „Analyse“; Verweis auf native Diagnose, kein Duplikat | Teil | Kein doppeltes Diagnose-Panel |
| T13 | Decision Trace: Ringpuffer 20 je Area, nur native Diagnose (Ist) | Trace-Timeline + Befehl | Fehlt im Panel | Entscheidungsverlauf im Reiter „Analyse“, `get_decision_trace` (§4) | Teil | Siehe §4 |
| T14 | Reason-Codes (Ist, teilweise) | Erweiterung | Keine | Nur Mapping vorhandener Gründe, §5 | Offen | Siehe §5 |
| T15 | README: „read-only“ | Admin-Verwaltung vorhanden | Ja | README nach Freigabe korrigieren | Offen | README konsistent mit Produktdefinition |
| T16 | ROADMAP Phase E: Soll-Bild als lokale Referenz | Versionierte Referenz | Ja | Pfad auf `docs/specifications/dashboard.md` | Impl. | Keine Abhängigkeit von lokalen Agentendateien |
| T17 | CURRENT_STATE: „visuelle Prüfung in echter HA-Instanz ausstehend“ | Sichtprüfung | Offen | Plan Paket 19 | Offen | Dokumentierter Prüfbericht |
| T18 | Light/Climate/Settings nur Admin (Ist, Phase E) | Admin-only für Runtime, Konfiguration | keine | Beibehalten | Impl. | Test positiv/negativ (§3) |
| T19 | Non-Admin: Overview und Area-Detail lesbar (Ist) | Beibehalten (Freigabe Gate 2) | keine | Beibehalten | Impl. | Test positiv (§3) |
| T20 | `controls` und `sources` mit Entity-IDs für alle Nutzer (Ist) | Rollenabhängige Aufbereitung | Ja, Datenschutz | Entscheidung E2 (§3.1) | Approved, Planned | Non-Admin-Negativtests auf Entity-Felder; Admin-Antworten unverändert |
| T21 | Presence-Quelle `presence_hold` (Ist) | Presence Hold sichtbar als Grund | keine | Mapping, keine Änderung der Logik | Offen | §5 |
| T22 | Keine Dirty-State-Infrastruktur (Phase E, Non-Goal) | Dirty-State bei Live-Updates erhalten | Ja | Mindestens: Eingaben nicht überschreiben | Offen | Test: Live-Update überschreibt Formular nicht |
| T23 | Fehler lokal und verständlich (Soll §Fehler) | Zustandsbehandlung | keine | Übersetzte Fehlerkeys | Teil | §7 |
| T24 | Mobile: Formulare untereinander (Soll §Responsive) | Responsive Shell | keine | übernommen | Offen | Browser-Prüfung 390/768/1280 px |

---

## 2. Informationsarchitektur und Navigation

### 2.1 Navigation (verbindlich seit der Raumübersicht nach 1.7.0)

Genau zwei Hauptreiter (`MAIN_TABS`):

| Reiter | Schlüssel | Sichtbar für | Inhalt |
|---|---|---|---|
| Übersicht | `dashboard` | alle | Kennzahlen (aktivierte, aktuell arbeitende Funktionen, Belegung, technische Probleme) als Filter, Suche, Raumkacheln nach Etage |
| Konfiguration | `areas` | Admin | Bereichsauswahl und Konfiguration in vier Gruppen: Allgemein; Präsenz & Zustände; Geräte & Automationen; Sensorik & Auswertung |

Raumdetails sind eine Unteransicht der Übersicht (`detail`), kein Hauptreiter. Sie öffnen sich nur durch Antippen einer Raumkachel, bei Meta-Bereichen (ohne Kachel) über ihren Namen in der Etagenzeile bzw. der Meta-Zeile. „Zurück zur Übersicht“ führt zurück. Drei Unterreiter, auf allen Breiten gleich benannt und angeordnet, für alle Nutzer sichtbar, Standard „Informationen“:

| Unterreiter | Inhalt |
|---|---|
| Informationen | Raumzustände, Umgebung, alle Sensorgruppen und Messwerte, 24-h-Belegung, Präsenzquellen und Diagnose im Umfang der Rolle, Funktionskarten |
| Steuerung | Nur was vorhanden ist und der Nutzer schalten darf: Automatikschalter, Lichtgruppen (Ein/Aus, nicht in Meta-Bereichen), Schaltergruppen (Ein/Aus), Klimasteuerung; sonst „Hier gibt es nichts zu schalten.“ |
| Entscheidungen | Decision Trace des Raums, neueste zuerst (nur Admins) |

#### Raumkachel

Alle Kacheln haben dieselbe Höhe und denselben Aufbau; die ganze Kachel ist eine Schaltfläche.

1. Raumname (immer sichtbar), bei veralteten Daten „Zuletzt bekannt“.
2. Feste Plätze: Belegung (Belegt, Frei, Unbekannt; höchste Priorität), Sekundärzustand (Schlaf vor Erweitert, sonst leer), Helligkeit (Hell/Dunkel, nur bei gültigem Zustand).
3. Steuerungszeilen nur für aktive, konfigurierte Funktionen: Licht (an von gesamt, plus nicht verfügbare), Klima (gemeldete `hvac_action`, sonst Betriebsart, plus Preset), Schalter (aktive von vorhandenen Gruppen). Deaktivierte Funktionen erscheinen nicht und nie als „Aus“. Keine Balken.
4. Drei feste Messwertplätze (Temperatur, Luftfeuchte, CO₂, Helligkeit, Leistung, Energie, dann weitere nach Schlüssel). Die Reihenfolge hängt nie vom Messwert ab; bei mehr als drei „+n Messwerte“. Fehlende Werte werden nicht geschätzt.

Nicht auf der Kachel: Quellen und Verfügbarkeit, Diagnose und Warnungszähler, Entity-IDs, Schalter und Konfiguration, Entscheidungen.

Lichtgruppen: je vorhandener Gruppe Name, gemeldeter Zustand (an, aus, nicht verfügbar, unbekannt), Automatikmodus, manuelle Übersteuerung, Meta-Anspruch und die Tasten Ein/Aus. Kein optimistischer Zustand: „gesendet“ bleibt stehen, bis die Gruppe den neuen Zustand meldet; ein Fehler lässt den alten Zustand stehen. Verhalten: `docs/source/features/light-groups.md`.

Schaltergruppen: je vorhandener Gruppe Name und Kategorie, gemeldeter Zustand, manuelle Übersteuerung und die Tasten Ein/Aus. Verhalten: `docs/source/features/switch-groups.md`.

Klimasteuerung: gemeldeter Thermostatzustand (Betriebsart, Solltemperatur, Preset, gemessene Temperatur), Verfügbarkeit, Automatik, vorgesehenes Profil, manuelle Übersteuerung und letzte Entscheidung; Auswahl nur konfigurierter Profile, „Profil anwenden“ und „Übersteuerung beenden“. Keine Thermostat-Fernbedienung, kein optimistischer Zustand. Verhalten: `docs/source/features/climate-control.md`.

Raumdetails trennen je Funktion strikt: konfiguriert, Laufzeitstatus, Auslöser, Bedingung, Entscheidung, Aktion. Unbekannte Bedingungen zeigen „Unbekannt“. Entscheidungen stammen nur aus `get_decision_trace`; „Befehl gesendet“ heißt, dass ein Dienstaufruf gesendet wurde, nicht dass das Gerät reagiert hat. „Gerät hat reagiert.“ erscheint nur unter „Steuerung“, wenn die gemeldete Lage dem Befehl entspricht und vorher eine andere war. Der Laufzeitstatus wird nur für Licht und Klima aus den Automatikschaltern abgeleitet; alle anderen Funktionen zeigen „Unbekannt“ oder „informativ“. Jede Funktion verlinkt auf ihren Konfigurationsabschnitt desselben Bereichs. Der Wechsel von Reiter, Bereich oder Editor speichert nie und verwirft keine ungespeicherte Eingabe. Browser-Zurück/Vorwärts wird nicht unterstützt, weil das Panel kein Routing hat.

Menü „Weitere Aktionen“: Analyse (Admin, wenn verfügbar), Reinigung und Raumnutzung (nur bei aktiver Funktion); für Admins Bereich hinzufügen, Meta-Bereich hinzufügen, Globale Einstellungen und Integrationsseite. Eigene Ansichten für Licht, Klima, Entscheidungsverlauf, Diagnose oder Umwelt gibt es nicht.

Zuordnung: Licht- und Klimakonfiguration unter „Konfiguration“; Laufzeitstatus und Entscheidungsverlauf je Bereich in den Raumdetails; Probleme und Diagnose unter „Analyse“ (Menü); Messwerte auf den Raumkacheln (höchstens drei) und vollständig unter „Informationen“.

Regeln:
- Ein Eintrag erscheint nur, wenn Berechtigung und Feature/Daten vorliegen. Verschwindet ein aktiver Eintrag: Fallback auf Übersicht.
- Keine Unteransichten über drei Ebenen.
- Meta-Bereiche: Die Anlage bietet nur nicht konfigurierte Typen und Etagen mit mindestens einem Mitglied. Mitglieder werden angezeigt, nie bearbeitet; einen Typ- oder Namenswähler gibt es nicht.

### 2.2 Designstandard (RC.15, verbindlich für das gesamte Dashboard)

Nach der praktischen Abnahme von 1.7.0-rc.15 (27 von 27 Punkten) gilt dieses Design für alle Ansichten.

- Karten mit dem gemeinsamen Stil `tone-box`: dezent in der Funktionsfarbe hinterlegte Fläche (7 %) mit dünnem Rahmen; kein farbiger Randbalken.
- Raumkacheln sind ruhig und einheitlich; ihr Hintergrund hängt von keinem Zustand ab. Zustände tragen immer Text, Symbol und Farbe nur zusätzlich.
- Je Funktion eine Farbe (`CFG_TONES`, `data-tone`) aus HA-Theme-Variablen mit Rückfallwert. Farbe ist nie der einzige Informationsträger.
- Konfiguration als eine Seite: ein Formular mit einklappbaren Abschnittskarten (Symbol, Titel, Kennzeichen), Seitennavigation als Sprungnavigation mit Hervorhebung, eine Leiste mit Speichern und Abbrechen. Sichtbarkeit folgt den Funktionen im Entwurf; eingeklappte oder verborgene Felder erzeugen keine unsichtbaren Validierungsfehler.
- Globale Einstellungen enthalten die Karte „Hierarchische Meta-Area-Lichtsteuerung“ (Schalter, Standard aus; Speichern über die gemeinsame Leiste). In der Lichtgruppen-Konfiguration eines Meta-Bereichs erscheinen die Regeln „Einschalten/Ausschalten in diesen Zuständen“; Claims und unterdrückte Wünsche erscheinen im Entscheidungsverlauf (Gruppe „hierarchy“).
- Bereichsauswahl nach Etagen; globale Einstellungen als Karte mit Abbrechen (setzt nur den Entwurf zurück). Die Analyse behält ihr eigenes Bereichs-Dropdown.
- Native `ha-switch` (CSS-Ersatz nur, wenn nicht verfügbar), ohne optimistischen Zustand: der Schalter folgt dem Entitätszustand.
- Keine zusätzlichen Requests, Listener, Timer oder Persistenz allein für die Darstellung.
- Raumdetails (Phase 15a): Funktionskarten sind neutrale Flächen mit dezenter Statusmarkierung (grün nur bei „Steuerung erlaubt“, gelb bei Einschränkung, neutral bei rein informativen oder unbekannten Funktionen); zugeklappt stehen Name, Status, höchstens drei Bedingungen und die letzte aufgezeichnete Entscheidung da, „Details anzeigen“ öffnet den Rest. Entscheidungen sind ein kompaktes Ereignisprotokoll (Zeit und Funktion, Entscheidung und Ergebnis); Auslöser, Übergang und Zustände sowie die Erklärung der Trace-Semantik erscheinen auf Wunsch.
- Farben: Text in Sekundär-, Link- und Fehlerfarbe wird aus Theme-Variablen abgeleitet (`--aa-muted`, `--aa-link`, `--aa-error`), damit WCAG AA in den Standard-Themes erreichbar ist; Statusfarben dienen als Markierung, nicht als Textfarbe.
- Kopfzeile: Titel und Reiter liegen auf kleinen Breiten in getrennten Zeilen; Reiterbezeichnungen brechen erst unter 240 px innerhalb von Wörtern.
- Konfiguration „Allgemein“: Raumeigenschaften, Entitäten und Analyse, Funktionen aktivieren (gleiche gespeicherte Werte wie zuvor).

---

## 3. Permission Matrix

Grundlage: `websocket.py` (registrierte Befehle, verifiziert in `async_register_websocket_commands`). Admin-Prüfung über Dekorator `require_admin`, serverseitig.

| WebSocket Command | Read/Write | Auth | Admin | Zugängliche Daten | Privacy | Vorhandene Tests | Zusätzlich nötig |
|---|---|---|---|---|---|---|---|
| `adaptive_areas/get_overview` | Read | ja | nein | Areas, Status, Lichtzählung, `controls` (entity_id, Name, Status), `sources`, Environment/Cleaning/Room-Usage-Teile | **Befund B1**: Entity-IDs für alle Nutzer | ja | Non-Admin-Positivtest; Negativtest auf Entity-Felder (nach Entscheidung) |
| `adaptive_areas/get_area` | Read | ja | nein | Detail inkl. `light_groups` mit `sources` (Entity-IDs und Status), `controls`, `sources`, Environment, Aggregates | **Befund B1** | ja | Non-Admin-Positivtest; Entity-Feld-Test nach Entscheidung |
| `adaptive_areas/get_diagnostics` | Read | ja | **ja** | Runtime-Issues, Aggregationen | intern | ja | Non-Admin-Negativtest |
| `adaptive_areas/get_area_configuration` | Read | ja | **ja** | vollständige Konfiguration | Konfiguration | ja | Non-Admin-Negativtest |
| `adaptive_areas/get_light_runtime_status` | Read | ja | **ja** | Licht-Runtime | Entity-Bezug | ja | Non-Admin-Negativtest |
| `adaptive_areas/get_climate_runtime_status` | Read | ja | **ja** | Klima-Runtime | Entity-Bezug | ja | Non-Admin-Negativtest |
| `adaptive_areas/get_global_configuration` | Read | ja | **ja** | Wetter-/Helligkeits-Entity | Entity-Bezug | ja | Non-Admin-Negativtest |
| `adaptive_areas/update_global_configuration` | Write | ja | **ja** | globale Optionen | Validierung | ja | Non-Admin-Negativtest |
| `adaptive_areas/create_area` | Write | ja | **ja** | neue Area | – | ja | Non-Admin-Negativtest |
| `adaptive_areas/update_area` | Write | ja | **ja** | Area-Konfiguration | Erhalt anderer Daten | ja | Non-Admin-Negativtest |
| `adaptive_areas/delete_area` | Write | ja | **ja** | Area löschen | irreversibel | ja | Non-Admin-Negativtest |
| `adaptive_areas/switch_light_group` | Aktion (`light.turn_on`/`turn_off` mit Kontext des Nutzers) | ja | **ja** | `{sent}`; Parameter `area_id`, `category`, `on`, keine Entity-ID vom Client | schreibt keine Konfiguration | ja (`tests/test_light_group_control.py`) | – |
| `adaptive_areas/switch_switch_group` | Aktion (`switch.turn_on`/`turn_off` mit Kontext des Nutzers) | ja | **ja** | `{sent}`; Parameter `area_id`, `category`, `on`, keine Entity-ID vom Client | schreibt keine Konfiguration | ja (`tests/test_switch_group_control.py`) | – |
| `adaptive_areas/apply_climate_profile` | Aktion (`climate.*` mit Kontext des Nutzers) | ja | **ja** | `{outcome}`; Parameter `area_id`, `profile`, keine Entity-ID vom Client | schreibt keine Konfiguration | ja (`tests/test_climate_manual_override.py`) | – |
| `adaptive_areas/end_climate_override` | Aktion (Automatik übernimmt) | ja | **ja** | `{ended}`; Parameter `area_id` | schreibt keine Konfiguration | ja (`tests/test_climate_manual_override.py`) | – |
| `adaptive_areas/subscribe_updates` | Read (Stream) | ja | nein | Änderungs-Signal ohne Daten | keine Nutzdaten | ja | Abmeldung bei Verbindungsende |
| `adaptive_areas/get_decision_trace` (neu) | Read | ja | **ja** | Trace-DTO (§4) | Allowlist | – | Siehe §4 |

**B1 – Entscheidung (Approved):** Die Leseberechtigungen für Nicht-Administratoren bleiben erhalten. Die Daten werden serverseitig rollenabhängig aufbereitet (§3.1). Das Frontend ist keine Datenschutzgrenze.

**Befund (Ist, Implemented):** `build_overview` und `build_area_summary` enthalten `controls` (mit `entity_id`, Anzeigename, Status, `actions`) und `sources` (Entity-IDs mit Status). `build_area_detail` enthält zusätzlich Entity-IDs in `light_groups[].sources` und `presence.sources`. Diese Felder sind heute für alle angemeldeten Nutzer lesbar.

**Prüfauftrag vor Umsetzung:** Die Textsuche im Panel fand keine Anzeige von `controls` oder `sources` in der Übersicht. Die Verwendung ist vor der Änderung vollständig zu prüfen (Paket 4).

**Befund B2:** `get_overview` und `get_area` sind ohne Admin-Prüfung. Das ist beabsichtigt (Entscheidung E2).

### 3.1 Rollenabhängige Datenaufbereitung (Approved, Planned)

Die Aufbereitung erfolgt in `dashboard.py` pro Verbindung anhand des Benutzers. Der Befehl bleibt derselbe; die Antwort hängt von der Rolle ab. Gleiche Top-Level-Schlüssel bleiben erhalten, wo möglich.

| Feld | Admin | Nicht-Admin | Begründung |
|---|---|---|---|
| `id`, `name`, `type`, `occupied`, `active_states` | unverändert | unverändert | Freigegebene Monitoring-Daten |
| `presence.state` | additiv: Wert `unknown` ergänzt | additiv: Wert `unknown` ergänzt | Presence State |
| `counts.physical_occupied`, `counts.physical_clear`, `counts.physical_unknown` | neu (additiv) | neu (additiv) | Physische Bereiche, dieselbe Präsenzsemantik wie die Karten; Meta-Bereiche nicht gezählt |
| `occupied` (Boolean) | unverändert (Entscheidung der Automatik) | unverändert | Kein Nullable-Wert; unbekannt wird über `presence.state` angezeigt |
| `presence.sources` (Detail) | Liste mit Entity-IDs | `{"total": n, "active": m}` | Aggregierte Presence-Information |
| `brightness.state`, `illuminance` | unverändert | unverändert | Freigegebener Messwert |
| `brightness_detail.dark_source` | unverändert | entfällt | Sensor-Identität |
| `warning_count` | unverändert | unverändert | Health-Hinweis |
| `lights.on`, `lights.total`, `lights.unavailable` | unverändert | unverändert | Aggregat |
| `climate` (`entity_id`) | nur bei aktiver, konfigurierter Klimafunktion | nur bei Leserecht auf die Entität | Live-Zustand der Kachel |
| `switch_groups` (Entity-IDs ohne Sammelgruppe) | nur vorhandene Gruppen | nur mit Leserecht | Live-Zustand der Kachel |
| `measurements` (Geräteklasse → Aggregat-Entität, alle Sensorklassen) | vorhanden | entfällt | Entity-IDs |
| `lights.groups[]` (id, name, on, total) | unverändert | entfällt | Geschützte Lighting-Daten |
| `light_groups[]` (Detail, mit `sources`) | unverändert | entfällt | Geschützte Lighting-Daten, Entity-IDs |
| `environment` | unverändert | unverändert | Freigegebene Monitoring-Messwerte |
| `room_usage`, `cleaning` | unverändert | unverändert | Freigegebene Monitoring-Daten |
| `aggregates` (Detail) | unverändert | unverändert | Aggregierte Messwerte |
| `enabled_features` | unverändert | unverändert | Allgemeiner funktionaler Zustand |
| `sources[]` (Summary, Detail) | Liste mit Entity-IDs und Status | `{"total": n, "available": m}` | Keine konkreten Quell-Identifikatoren |
| `controls[]` | unverändert | Schlüssel fehlt | Entity-IDs, Gerätenamen, Aktionen |

Regeln:
- Nicht-Admin: fehlende Schlüssel werden nicht als `0`, `false` oder leere Liste interpretiert. Das Frontend zeigt für Nicht-Admins keine Abschnitte, die auf entfernte Schlüssel angewiesen sind.
- Admin-Antworten bleiben byte-kompatibel zum heutigen Stand, außer einer ausdrücklich dokumentierten Änderung.
- `subscribe_updates` sendet nur ein Signal ohne Nutzdaten. Der anschließende Abruf läuft über den Befehl und damit über die Rolle der Verbindung.
- Clientseitiges Caching ist pro Verbindung und Benutzer. Ein Rollenwechsel erfordert eine neue Sitzung.
- Fehlermeldungen und Diagnosen dürfen keine Entity-IDs enthalten, die für Nicht-Admins sichtbar würden (Test: negative Tests auf Fehlertexte).
- Verbraucher: Prüfung aller Panel-Stellen und Tests in `tests/test_dashboard.py` vor der Umsetzung. Ergebnis wird in `CURRENT_STATE.md` dokumentiert.

Regeln:
- Navigation blendet Admin-Einträge für Nicht-Admins aus (Kosmetik). Serverseitige Prüfung bleibt die Grenze.
- Berechtigungstests: positiv (Admin erhält Daten) und negativ (Non-Admin erhält `unauthorized`/`forbidden` bei allen Admin-Befehlen) je Befehl.

---

## 4. Decision Trace API

### 4.1 Befehl

- Name: `adaptive_areas/get_decision_trace`
- Typ: Read-only, `require_admin`.
- Parameter:
  - `area_id` (Pflicht, `str`, muss existierende Area sein; sonst Fehler `area_not_found`, wie bei `get_area`).
  - `limit` (optional, `int`, Bereich 1–20, Standard 20). Die Validierung erfolgt über `vol.All(vol.Coerce(int), vol.Range(min=1, max=20))`.
- Keine Zeit-, Cursor- oder Typfilter in v1. Begründung: Der Puffer ist klein und in-memory; Filter nach Typ können im Frontend erfolgen.

### 4.2 Antwort-DTO (Allowlist)

| Feld | Typ | Quelle | Validierung |
|---|---|---|---|
| `timestamp` | `str` ISO-8601 UTC mit `Z` | `entry["timestamp"]` | Format prüfen, sonst Eintrag verwerfen |
| `feature` | `str` | `entry["feature"]` | Allowlist Feature-Namen (§4.3) |
| `trigger` | `str` | `entry["trigger"]` | Allowlist Trigger (§4.3) |
| `area_state` | `list[str]` | `entry["area_state"]` | nur bekannte Zustandsnamen, max. 10 |
| `decision` | `str` | `entry["decision"]` | Allowlist (§4.3) |
| `outcome` | `str` | `entry["outcome"]` | Allowlist: `observed`, `evaluated`, `considered`, `skipped`, `executed`, `failed`, `tracked` |
| `reason_codes` | `list[str]` | `entry["reason_codes"]` | Allowlist (§5), max. 5 |
| `target_count` | `int` ≥ 0 | `entry["target_count"]` | Obergrenze 1000 |
| `from` | `str \| null` | `entry.get("from")` | nur Zustandsnamen aus Allowlist, sonst `null` |
| `to` | `str \| null` | `entry.get("to")` | nur Zustandsnamen aus Allowlist, sonst `null` |
| `exception_class` | `str \| null` | `entry.get("exception_class")` | Regex `^[A-Za-z_][A-Za-z0-9_]{0,63}$`, sonst `null` |

Nicht im DTO: `area_id` als Feld (steht außen), jegliche Entity-ID, Name, Quelle, Attribut, Freitext.

Antwort: `{"area_id": "<id>", "entries": [ ... ], "capacity": 20}`. `capacity` ist eine Konstante aus dem Puffer, keine Berechnung.

### 4.3 Begründung der Validierung

Eine Feldliste allein reicht nicht. Die Inhalte sind heute teils freie Strings:
- `decision` ist in einigen Stellen dynamisch: `service` (switch_groups, fan_control) und `f"primary_{key}_source_…"` (environment). Ohne Allowlist könnte dort jeder Wert landen.
- `trigger` ist für Teile des Codes dynamisch (`trigger=trigger` in `light.py`, `fan_control.py`).
- `exception_class` ist der Klassenname einer Ausnahme. Drittanbieter-Ausnahmen können beliebige Namen liefern. Die Regex begrenzt Länge und Zeichen.
- `from`/`to` werden aus Zustandsnamen gebildet, aber nicht geprüft.

**Entscheidung:** Der Trace wird beim Export (`get_decision_trace`) validiert. Unbekannte Werte werden nicht angezeigt, sondern als `"other"` ersetzt. Das Frontend zeigt dann „Unbekannte Entscheidung“. Der Ringpuffer selbst bleibt unverändert. Die Validierung am Export verhindert keine Logik, sondern nur die Anzeige. Eine Validierung bei `record()` wäre eine Änderung der Instrumentierung und ist nicht nötig.

Allowlist-Quelle: eine Konstantenliste in einem Modul, das die bestehenden Werte abdeckt. Ein Test muss prüfen, dass jeder Aufruf von `trace_decision` nur Werte aus dieser Liste erzeugt (statische Suche über `custom_components/`).

### 4.4 Datenschutz

- Keine Entity-IDs, Namen, MAC-Adressen, BLE-IDs, Personenbezüge. Die Instrumentierung enthält laut Lesung keine solchen Werte; die Allowlist stellt das sicher.
- Keine neue Persistenz. Kein Export in eine Datei.
- Admin-only.

### 4.5 Frontend

- Entscheidungsverlauf im Reiter „Analyse“, eingeklappt, für den dort gewählten Bereich; neueste zuerst, mit Zeitstempel, Feature, Trigger, Entscheidung, Ergebnis und Gründen (übersetzt).
- Fehlt `reason_codes` oder ist leer: „Keine Begründung aufgezeichnet.“
- Zeitbereichsfilter nicht in v1.
- Nicht umgesetzt (Stand rc.17): Filter nach Feature und Ergebnis; Auszug der letzten 5 Einträge im Bereichsdetail.
- Eine bereichsübergreifende Ansicht ist nicht Bestandteil der ersten Version (Entscheidung E4). Die Architektur erlaubt eine spätere Erweiterung ohne neue Persistenz. Keine Simulation durch Einzelabfragen aller Areas.

---

## 5. Reason-Code-Erweiterung

### 5.1 Bestehende Gründe

Quelle: `binary_sensor/presence.py`.

- `_reason_for_source(entity_id)` ermittelt den Grund bereits aus dem Quelltyp:
  - Meta-Area-Kind: `meta_child_occupied`
  - `ble_tracker` im Entity-Namen: `ble_presence`
  - `wasp_in_a_box` im Entity-Namen: `wasp_presence`
  - `presence_hold` im Entity-Namen: `presence_source_on`
  - Gerätklasse `motion`: `motion_detected`
  - sonst: `presence_source_on`
- `_last_reason` wird öffentlich als Attribut `last_reason` ausgegeben (`ATTR_LAST_REASON`).
- Timeout: `clear_timeout_expired`.
- Sekundärzustände: `secondary_state_change`, `extended_state_entered`.

**Kernbefund:** Die Trace-Transitionen in `_trace_state_transitions` verwenden generische Gründe (`presence_detected`, `presence_cleared`), obwohl `self._pending_reason` zu dem Zeitpunkt den Quellgrund enthält. Die Trace-Methode wird in `_update_area_states` aufgerufen, bevor `_update_explanation` den `_pending_reason` verbraucht. Das muss im Test bestätigt werden.

### 5.2 Matrix

| # | Existing Decision | Existing Trigger | Existing Reason-Code | Proposed Reason-Code | Recording Location | Data Availability | Privacy Impact | Required Tests |
|---|---|---|---|---|---|---|---|---|
| R1 | `state_transition` (Occupied) | `state_recalculated` | `presence_detected` (generisch) | Ersetzen durch vorhandenen `_pending_reason` (`motion_detected`, `ble_presence`, `wasp_presence`, `presence_source_on`, `meta_child_occupied`) | `presence.py::_trace_state_transitions` | Ja, bereits berechnet | Keine: nur Konstanten | Quelle je Typ; Fallback ohne Quelle |
| R2 | `state_transition` (Clear) | `state_recalculated` | `presence_cleared` (generisch) | `clear_timeout_expired` (vorhanden) bzw. `meta_child_cleared` | wie R1 | Ja | keine | Timeout vs. Meta-Kind |
| R3 | `state_transition` Extended/Sleep/Accent | `state_recalculated` | teils generisch | vorhandene Codes `extended_state_entered`, `secondary_state_change`, `*_state_inactive` | wie R1 | Ja | keine | Je Zustand ein Test |
| R4 | `presence_started` (Room Usage) | `area_state_changed` | vorhandene Codes in `room_usage.py` | keine Änderung | `room_usage.py:211` | Ja | keine | Bestehende Tests |
| R5 | `play_media` (Media) | `play_media` | `eligible_area_active` | Keine Ergänzung; `media_active` ist vorhandenes Konzept, aber kein Code im Presence-Pfad | `area_aware_media_player.py` | Ja | keine | – |
| R6 | Presence über Medienplayer-Quelle | Presence-Update | `presence_source_on` (Default) | `media_active` **nur** bei Medienquelle, ergänzt in `_reason_for_source` | `presence.py::_reason_for_source` | Ja (Entity-Domain, kein Name) | keine Entity-ID im Ergebnis | Medienquelle mit/ohne Gerätklasse |
| R7 | Presence über Hold | Presence-Update | `presence_source_on` | `presence_hold_active` bei `presence_hold` im Entity-Namen | `_reason_for_source` | Ja | keine | Hold an/aus |
| R8 | Wasp in a Box (Tür) | Presence-Update | `wasp_presence` | Kein neuer Code; Tür-Verriegelung nur mit eigenem Trace-Aufruf in `wasp_in_a_box.py` | `wasp_in_a_box.py` (Ort noch nicht im Detail gelesen) | Teilweise, zu prüfen | keine | **Offen**: Ob der Zustand „Tür geschlossen hält Belegung“ im Code eindeutig erkennbar ist |
| R9 | Dunkel und belegt (Licht) | `presence_activity` / `area_state_changed` | `darkness_requirement_not_met` (vorhanden) | **Kein neuer Code**: `occupied_and_dark` wäre eine Kombination aus `occupied` und `dark_state_active` | `light.py` | Ja | keine | Bestehende Licht-Tests |
| R10 | Presence-Abschaltung | `state_recalculated` | `clear_timeout_expired` | **Kein neuer Code**: `presence_timeout_elapsed` = vorhanden | `presence.py` | Ja | keine | Timeout-Test |
| R11 | Area frei | `state_recalculated` | `presence_cleared` | **Kein neuer Code**: `area_cleared` = Dublette | `presence.py` | Ja | keine | – |
| R12 | Fan/Switch-Service fehlgeschlagen | `aggregate_sensor_changed` | `action_failed` (+ `exception_class`) | keine | `fan_control.py`, `switch/__init__.py` | Ja | `exception_class` als Klassenname, validiert | Fehlerpfad |

**Konsequenzen:**
- **Öffentliche Attribute (Entscheidung E5):** `last_reason` bleibt unverändert. Neue Gründe (`media_active`, `presence_hold_active`) werden ausschließlich im Trace erfasst, über eine separate Zuordnung, die nicht in `_reason_for_source` liegt. Nur Gründe, die zum Entscheidungszeitpunkt eindeutig bekannt sind, werden erfasst.
- Die fachliche Logik (Zustände, Timer, Entscheidungen) bleibt unverändert. Die Instrumentierung darf keine Entscheidung auslösen (Test: gleiche Zustandsfolge mit und ohne Trace).

**Ergebnis der Prüfung:** Von den acht vorgeschlagenen Codes sind fünf bereits als Konzept vorhanden (`motion_detected`, `ble_presence`, `presence_timeout_elapsed` = `clear_timeout_expired`, `area_cleared` = Dublette, `occupied_and_dark` = Kombination). Neu wären nur `media_active` und `presence_hold_active`. `door_interlock_active` ist Wasp-spezifisch und braucht eine Prüfung.

**Trigger statt Reason:** Für „welche Quelle“ eignet sich das Feld `trigger` oder ein Quelltyp besser als ein weiterer Reason-Code, wenn die Quelle mehrere Gründe betrifft. Der Trace kann mehrere `reason_codes` je Eintrag tragen (Liste), daher ist die Mehrquellen-Darstellung ohne Erfindung möglich (z. B. `motion_detected` und `ble_presence` im selben Ereignis, wenn beide aktiv waren). Aktuell wird nur ein Grund je Transition gespeichert. Mehrquellen-Darstellung setzt voraus, dass alle aktiven Quellen tatsächlich bekannt sind (Test).

---

## 6. Data Mapping

| View | UI-Komponente | WS-Befehl | DTO-Feld | Typ | Verfügbarkeit | Berechtigung | Fehlend | Übersetzungsschlüssel | Status |
|---|---|---|---|---|---|---|---|---|---|
| Übersicht | Etagen-Gruppierung | `get_overview` | `floor_id`, `floor_name` (Schritt 4.3) | str/null | immer | alle | `null` → „Ohne Etage“; ID ohne Name → „Etage unbekannt“ | `floor.*` | Vorhanden (additiv) |
| Übersicht | Meta-Mitglieder | `get_overview` | `members` (nur Meta-Bereiche, Schritt 4.3) | list[str] | immer für Meta | alle | nicht geladene Kinder fehlen | `meta.*` | Vorhanden (additiv) |
| Reinigung | Reinigungsstand | `get_overview` | `cleaning` (`cleaning_state`, `due`, `remaining_minutes_to_due`) | obj/null | optional (Feature `room_usage`) | alle | `null` → „Keine Reinigungsdaten“; Feature aus → ausgeblendet | `cleaning.*` | Vorhanden (Schritt 4.4) |
| Raumnutzung | Anwesenheit seit Reinigung, aktuelle Belegung | `get_overview` | `room_usage` (`presence_minutes_since_cleaning`, `current_occupancy_duration_seconds`) | obj/null | optional (Feature `room_usage`) | alle | `null` → „Keine Nutzungsdaten“ | `roomusage.*` | Vorhanden (Schritt 4.4) |
| Übersicht | Kennzahlfilter „Belegt“, „Unbekannt“ | `get_overview` | `occupied` | bool | immer | alle | – | `kpi.occupied` | Vorhanden |
| Übersicht | Area Card Name | `get_overview` | `name` | str | immer | alle | – | – | Vorhanden |
| Übersicht | Presence-Text | `get_overview` | `presence.state` | enum | immer | alle | – | `presence.occupied`/`clear` | Vorhanden |
| Übersicht | Helligkeit | `get_overview` | `brightness.state`, `illuminance` | enum, str | optional | alle | `null` → „Keine Daten“ | `brightness.*` | Vorhanden |
| Übersicht | Klima- und Schalterzeile | `get_overview` | `climate`, `switch_groups` (Zustand aus Home Assistant) | obj, list | optional | §3.1 | Schlüssel fehlt → Zeile fehlt; `unavailable` → „Nicht verfügbar“ | `tile.*`, `hvacAction_*` | Vorhanden (additiv) |
| Übersicht | Messwerte | `get_overview` | `measurements` | obj | optional | Admin | Nicht-Admin: nur `illuminance` | `tile.*` | Vorhanden |
| Übersicht | Licht-Zähler | `get_overview` | `lights.on`, `lights.total`, `lights.unavailable` | int | optional | alle | `total = 0` → Ausblenden | `lights.count` | Vorhanden |
| Übersicht | Kennzahlfilter „Hinweise“, „Technische Auffälligkeiten“ | `get_overview` | `warning_count` | int | immer | alle | – | `kpi.warnings` | Vorhanden |
| Übersicht | Secondary States | `get_overview` | `active_states` | list[str] | immer | alle | leer → nichts | `state.*` | Vorhanden |
| Area-Detail | Presence-Quellen | `get_area` | `presence.sources` | list | immer | alle | – | `source.*` | Vorhanden (Befund B1 bei Entity-IDs) |
| Area-Detail | Helligkeit | `get_area` | `brightness_detail.dark_source` | obj | optional | alle | `null` | `brightness.*` | Vorhanden |
| Area-Detail | Licht-Gruppen | `get_area` | `light_groups[]` | list | optional | alle (Befund B1) | leer → ausblenden | `lightgroup.*` | Vorhanden |
| Area-Detail | Aggregate | `get_area` | `aggregates` | list | optional | alle | leer → ausblenden | `aggregate.*` | Vorhanden |
| Area-Detail | Environment | `get_area` | `environment` | obj | optional | alle | `null` → ausblenden | `env.*` | Vorhanden |
| Area-Detail | Sources | `get_area` | `sources[]` | list | immer | alle (Befund B1) | – | `source.*` | Vorhanden |
| Area-Detail | Controls | `get_area` | `controls[]` | list | immer | alle (Befund B1) | – | `control.*` | Vorhanden |
| Bereichsdetail | Umweltwerte | `get_area` | `environment.*` | obj | optional | alle | `null` = „Keine Daten“ | `env.*` | Vorhanden; Felder noch zu prüfen |
| Reinigung | Fälligkeit | `get_overview` / `get_area` | `cleaning.cleaning_state`, `due`, `remaining_minutes_to_due` | str/bool/int | optional | alle | `null` → ausblenden | `cleaning.*` | Vorhanden |
| Raumnutzung | Nutzung | `get_overview` / `get_area` | `room_usage` (Felder im Code zu prüfen) | obj | optional | alle | `null` → ausblenden | `roomusage.*` | Vorhanden; Felder noch zu prüfen |
| Analyse | Licht-Laufzeitstatus | `get_light_runtime_status` | `light.presence`, `light.illuminance`, `light.thresholds`, `light.override` (`mode`, `groups`), `light.control_path` (`group_active`, `groups`); seit Phase 2 ohne Policy- und Dispatch-Felder | enum | optional | Admin | Fehler → lokale Meldung | `light.runtime.*` | Vorhanden |
| Analyse | Klima-Laufzeitstatus | `get_climate_runtime_status` | Automatik, Bereichszustand, Entscheidung, `current_preset`, `configured_preset` | enum/str | optional | Admin | Fehler → lokale Meldung | `climate.runtime.*` | Vorhanden |
| Analyse | Issues, Aggregation | `get_diagnostics` | Dashboard-Diagnose | obj | immer | Admin | – | `diag.*` | Vorhanden |
| Analyse | Entscheidungsverlauf | `get_decision_trace` | §4.2 | obj | optional | Admin | leer → „Keine Einträge“ | `trace.*` | Vorhanden |
| Globale Einstellungen (Menü) | Felder | `get_global_configuration` | Wetter-/Helligkeits-Entity | str | immer | Admin | veraltete ID bleibt sichtbar | `settings.*` | Vorhanden |
| Konfiguration | Formular | `get_area_configuration` / `update_area` | Konfigurationsfelder | obj | immer | Admin | Validierung serverseitig | `area.*` | Vorhanden |
| Live | Aktualisierung | `subscribe_updates` | Signal | – | immer | alle | Verbindung verloren | `status.*` | Vorhanden |

Zur ersten Fassung kamen `get_decision_trace` und die unten beschriebene additive Erweiterung der Übersicht (Schritt 4.3) hinzu.

**Diagnose-Erweiterung (Schritt 5.4, 2026-11-20):** Jede Quelle in Bereichs- und Diagnose-DTOs trägt `status` (`available`, `unavailable`, `unknown`, `missing`). `get_diagnostics` liefert zusätzlich `unknown_source_count` und `data_complete` (false bei unbekannten Quellen oder fehlgeschlagener Bereichsdiagnose). Unbekannte Quellen sind Hinweise mit Schweregrad `info`, keine Warnungen. `warning_count` zählt nur Schweregrad `warning`. Bedeutungsänderung: `unavailable_source_count` zählt keine unbekannten Quellen mehr (vorher doppelt gezählt als Störung).

**Additive Erweiterung der Übersicht (Schritt 4.3, 2026-11-20):** Jede Bereichszusammenfassung in `get_overview` und in den Aktualisierungsereignissen enthält `floor_id` (Etagen-ID des Bereichs oder `null`) und `floor_name` (Name aus der Home-Assistant-Etagenregistrierung, `null` bei fehlender Etage oder unbekannter Etage). Meta-Bereiche enthalten zusätzlich `members`: die IDs der geladenen physischen Bereiche, die sie aggregieren. Nicht geladene Kinder werden ausgelassen, nicht erfunden. Nicht-Administratoren erhalten dieselben Felder; es handelt sich um Bereichs- und Etagenkennungen, keine Entitäts-IDs. Keine Speicher- oder Konfigurationsänderung. Bestehende Felder bleiben unverändert (rückwärtskompatibel). Die Gruppierung nach Etagen in der Übersicht wird damit umgesetzt; ohne Etage ausgewiesene Bereiche stehen in einer eigenen Gruppe „Ohne Etage“, unbekannte Etagen als „Etage unbekannt“.

---

### 6.1 Präsenzstatus und Gate (DECIDED / CLOSED)

- `belegt`: bestätigte Belegung durch die Automatik.
- `frei`: mindestens eine auswertbare Quelle ist vorhanden und keine Belegung ist bestätigt. Ein geschlossenes Präsenz-Steuerungs-Gate bestätigt keine Belegung, ist aber kein Grund für `unbekannt`.
- `unbekannt`: keine auswertbare Quelle (nur `unknown` oder `unavailable`).
- Rohsignal und bestätigter Bereichsstatus werden in der Diagnose getrennt dargestellt (`presence.evaluation`).
- Ursache des Fehlers auf der Testinstanz: **UNRESOLVED** bis Laufzeitdaten vorliegen.

## 7. State Matrix

| Zustand | Anzeige | Quelle | Gilt für | Test |
|---|---|---|---|---|
| Initial Loading | Spinner (`ha-spinner`), Text „Lädt…“ | Client | alle | Render-Test |
| Refreshing | bestehende Daten bleiben, kleiner Hinweis | Client | alle | Scroll/Filter bleiben |
| Loaded | Inhalt | Backend | alle | Render-Test |
| Empty (keine Areas) | Hinweis „Keine Adaptive Areas konfiguriert“ | `overview` leer | alle | Render-Test |
| Unknown | „Unbekannt“ | Zustand `unknown` | alle | Render-Test; nie `0`/`false` |
| Unavailable | „Nicht verfügbar“ | Zustand `unavailable` | alle | Render-Test |
| Partial Data | Teilwerte mit „Keine Daten“ je Feld | `null` je Feld | alle | Render-Test |
| Feature disabled | ausgeblendet | `enabled_features` | alle | Render-Test |
| Feature aktiv, Daten fehlen | sichtbarer Hinweis „Keine Daten“ | Backend | alle | Render-Test |
| No issues | „Keine Auffälligkeiten“ | `warning_count == 0` | alle | Render-Test |
| Connection lost | Banner „Verbindung unterbrochen. Daten können veraltet sein.“ plus Zeitpunkt | Client | alle | Simulierter Verbindungsabbruch |
| Error (Befehl) | lokale Meldung, Retry-Button | Backend-Fehler | alle | Fehlerpfad-Test |
| Permission denied | Admin-Einträge ausgeblendet; ein nicht verfügbarer Eintrag fällt auf „Übersicht“ zurück | Berechtigung | Non-Admin | Negativtest |
| Admin Save läuft | Button deaktiviert, Spinner | Client | Admin | Render-Test |
| Admin Save fehlgeschlagen | Fehlermeldung, Eingaben bleiben | Backend | Admin | Test: Eingabe bleibt |
| Admin Save erfolgreich | Erfolgsmeldung erst nach Backend-Bestätigung | Backend | Admin | Test: keine Meldung vor Bestätigung |
| Dirty-State + Live-Update | Formular wird nicht überschrieben; Hinweis „Neue Daten verfügbar“ | Client | Admin | Test: Live-Update überschreibt Eingabe nicht |
| Löschen | Bestätigungsdialog | Client | Admin | Test: ohne Bestätigung kein Befehl |

---

## 8. Localization

### 8.1 Ziel

Eine Quelle für die Paneltexte: `custom_components/adaptive_areas/dashboard_texts/{en,de}.json` (§8.2). Das Panel nutzt keine zweite Quelle.

### 8.2 Implementierter Weg

- Ursprünglicher Befehl: `frontend/get_translations` mit `language`, `category`, `integration`. **Überholt (2026-11-22):** Hassfest lehnt die Kategorie `dashboard` in `translations/*.json` ab. Die Texte stehen jetzt in `custom_components/adaptive_areas/dashboard_texts/{en,de}.json`, geladen über `adaptive_areas/get_dashboard_texts` (Antwort mit `resources`, flache Schlüssel `component.adaptive_areas.dashboard.*`, Englisch als Fallback, Fehler `dashboard_texts_unavailable`). Umgesetzt in `dashboard_texts.py`; Tests `tests/test_dashboard_texts.py`.
- Verifiziert in HA 2026.10.4: Der eigene Befehl ist ohne Admin-Pflicht verfügbar. Verhalten bei Sprachwechsel und Fallback ist durch die Dashboard-Text-Tests abgedeckt.

### 8.3 Anforderungen

- Fallback: fehlt ein Schlüssel, Englisch; fehlt auch der, zeige den Schlüssel nicht, sondern „Text nicht verfügbar“ und logge im Test.
- Zahlen, Datum und Zeit: über `Intl` mit der Sprache aus `hass.language`.
- Singular und Plural: über getrennte Schlüssel (`*_one`, `*_other`), kein String-Konkatenieren.
- Keine fest codierten nutzersichtbaren Texte. Test: statische Suche nach Umlauten und ASCII-Wörtern in Template-Strings.
- Keine Entity- oder Enum-Werte im sichtbaren Text.

---

## 9. Rendering-Architektur

### 9.1 Ist (Code-Befund)

- Das Panel setzt `this.innerHTML` bei jedem Render. Das zerstört DOM-Knoten, Fokus, Scrollposition und ungespeicherte Eingaben.
- `escape(` wird 59-mal verwendet. Ob jede dynamische Stelle erfasst ist, ist nicht geprüft.

### 9.2 Prinzipien

- Vanilla JavaScript, keine neue Abhängigkeit, keine Build-Kette.
- Dynamische Inhalte über `textContent` oder `createElement`. `innerHTML` nur für statische Gerüste ohne Daten.
- Stabile Shell: einmal aufbauen, danach gezielt aktualisieren.
- Zustand in einem Objekt, Änderung über eine Funktion, die nur betroffene Knoten aktualisiert.
- Listen mit Schlüsseln (Area-ID) wiederverwenden, nicht neu erzeugen.

### 9.3 Migrationsschritte (inkrementell)

1. Regressionstests für bestehende Funktionen (Filter, Dirty-State, Navigation, Speichern, Scroll). Muss vor dem Umbau grün sein.
2. Shell und Navigation: einmaliger Aufbau, View-Wechsel per Sichtbarkeit.
3. State: ein Zustandsobjekt, Ereignisse aus `subscribe_updates` aktualisieren nur betroffene Area-Karten.
4. Komponenten: Area Card, KPI, Metric, Source-Liste als Funktionen, die DOM-Knoten erzeugen.
5. Gezielte Aktualisierung von Karten und KPI bei Live-Updates.
6. Migration der übrigen Ansichten.
7. Erneute Regressionstests und Browser-Prüfung.

### 9.4 Messung

Vor Schritt 5 wird die Rendering-Häufigkeit gemessen (Anzahl Renders je Update-Ereignis, mit Konsolen-Zähler im Harness). Ohne Messwert wird keine Optimierung behauptet.

### 9.5 Sicherheit

- Test: dynamische Strings mit `<img onerror=…>`, Anführungszeichen und Umlauten in Area-Namen, Entity-Namen und Trace-Gründen. Erwartung: als Text angezeigt, kein Markup ausgeführt.
- Keine Verlass auf die Anzahl von `escape(`-Aufrufen.

---

## 10. Theme Specification

- Funktionsfarben nach §2.2 (`CFG_TONES`) sind HA-Theme-Variablen mit festem Rückfallwert.
- Farben: nur über HA-Theme-Variablen (`--primary-color`, `--secondary-text-color`, `--card-background-color`, `--divider-color`, `--error-color`, `--success-color`, `--warning-color`, `--info-color`, `--disabled-text-color`). Keine Hex-Werte außer als Rückfallwert.
- Semantik (Designreferenz, übersetzt auf Theme-Variablen):
  - Primary: `--primary-color` (Navigation, Auswahl)
  - Erfolg: `--success-color` (belegt/gesund, nur wenn Quelle bestätigt)
  - Neutral: `--disabled-text-color` (frei/inaktiv)
  - Warnung: `--warning-color`
  - Kritisch: `--error-color`
  - Sleep: Theme-Variable, falls im Theme vorhanden; sonst `--primary-color`. Keine fest codierte Farbe außer als Rückfallwert.
- Informationen niemals nur über Farbe: jeder Status hat Text und Symbol (MDI).
- Spacing: 4/8/12/16/24/32 px.
- Radius: `--ha-card-border-radius`, Standard 12 px.
- Schatten: keine oder minimal (HA-Standard).
- Dark Mode und Custom-Themes: nur über Variablen, keine eigene Dark-Palette.
- Typografie: HA-Schrift (`font-family: inherit`), tabellarische Ziffern (`font-variant-numeric: tabular-nums`) für Messwerte.
- Icons: `ha-icon` mit MDI-Namen, keine Icon-Bibliothek.
- Animationen: nur Fortschritt und Zustandswechsel; unter `prefers-reduced-motion: reduce` ohne Übergänge.
- Hex-Werte stehen im Panel nur als Rückfallwerte der Theme-Variablen oder der Funktionsfarben. Abstände und Schriftgrößen sind nicht geprüft.

---

## 11. Accessibility (WCAG 2.2 AA)

- Tastatur: alle Karten und Filter erreichbar, Enter/Space aktiviert. Area-Karte als `button` oder `a` mit Name.
- Fokus: sichtbarer Rahmen (`:focus-visible`), keine Entfernung ohne Ersatz.
- Name: jede Karte hat einen zugänglichen Namen mit Area-Name und Status („Wohnzimmer, belegt“).
- Semantik: Überschriften-Hierarchie h1 (Titel), h2 (Abschnitt), h3 (Karte). Listen als `ul`, Tabellen als `table` mit `th`.
- Kontrast: Text ≥ 4.5:1, nicht-Text ≥ 3:1. Prüfung mit Theme-Variablen im Browser-Test.
- Touch-Ziele: ≥ 44 × 44 px.
- Nicht nur Farbe: Status mit Text.
- Live-Bereiche: `aria-live="polite"` für Aktualisierungen und Speicher-Status, nicht für jede Kennzahl.
- Reduced Motion: siehe §10.
- Vergrößerte Schrift: Layout bleibt bei 200 % Zoom nutzbar (kein horizontaler Scroll der Seite).

---

## 12. Responsive Layout

| Containerbreite | Übersicht und Raumdetails | Konfiguration | Hauptreiter |
|---|---|---|---|
| > 870 px | Kartenraster mit automatischer Spaltenzahl | Bereichsauswahl nach Etagen, Seitennavigation neben dem Formular | in der Werkzeugleiste |
| 601–870 px | wie oben | einspaltig, ohne Seitennavigation; Bereichsauswahl horizontal scrollbar | in der Werkzeugleiste |
| ≤ 600 px | eine Spalte, soweit die Breite nicht reicht | einspaltig | eigene Zeile unter dem Titel, volle Breite, Touch ≥ 44 px |

Kein horizontales Scrollen der Seite; nur einzelne Leisten wie die Bereichsauswahl dürfen scrollen. Lange Namen: Zeilenumbruch, `overflow-wrap: anywhere`.

---

## 13. Ansichtsregeln

Die früheren Wireframes (Stand vor rc.10) sind entfallen; Struktur und Design folgen §2. Diese Regeln daraus gelten weiter:

- Übersicht: gleiche Struktur für Admins und Nicht-Admins.
- Unbekannte Werte werden als „Keine Daten“ oder „Unbekannt“ angezeigt, nie als `0`.
- Messwerte stammen aus vorhandenen Werten. Keine Bewertung im Frontend; Klassifizierungen nur aus Backend-Feldern. Außenwerte sind nur Referenz.
- Laufzeitstatus (Licht, Klima) ist reine Anzeige. Zwischen den beiden Helligkeitsgrenzen bleibt der aktuelle Zustand.
- Entitäten erscheinen mit Anzeigenamen, ersatzweise mit der Entity-ID.
- Analyse: Verweis auf die native Diagnose ohne Duplikat; Warnungen, technische Fehler und fehlende Daten bleiben unterscheidbar. Versionsangaben werden nie fest codiert.
- Globale Einstellungen: eine veraltete Entität bleibt sichtbar und gekennzeichnet; Speichern erhält die übrigen globalen Optionen; ungespeicherte Änderungen sind erkennbar.
- Bereich löschen: getrennt von Speichern und Abbrechen, mit Bestätigung.

---

## 14. Historischer Implementierungsplan

Der Plan vor 1.7.0-rc.10 ist abgeschlossen und keine normative Navigations- oder Designreferenz.
Die weiterhin gültigen Anforderungen stehen in §2 bis §13, die Prüfanforderungen in §15.

---

## 15. Teststrategie

### 15.1 Baseline (Stand 3b1bd6a, historisch)

- `.tox/ha-stable` (HA 2026.10.4): **563 passed** (Verified, Stand 3b1bd6a). `docs/TESTING.md` wird auf diesen Stand korrigiert.
- Dashboard-Tests: 39 passed.
- JSON-Validierung (`scripts/validate_json.py`): keine Fehlerausgabe.
- Nicht ausgeführt: `scripts/lint` und `pre-commit` (Begründung: Hooks können Dateien schreiben; Freigabe nötig oder Kopie), Browser-Harness (nicht in dieser Phase), HA 2026.8.x-Suite.

### 15.2 Pflichtfälle (aus Briefing)

| Fall | Test-Art | Status |
|---|---|---|
| Leere Installation | Pytest + Browser | offen |
| Einzelne Area | Pytest + Browser | offen |
| Viele Areas | Browser (Performance) | offen |
| Occupied und Clear | Pytest | teilweise |
| Unknown und Unavailable | Pytest + Browser | offen |
| Floors und Meta-Areas | Pytest (Zählung) | offen |
| Fehlende Sensorwerte | Pytest | teilweise |
| Deaktivierte Features | Pytest + Browser | offen |
| Environment-Warnungen | Pytest | teilweise |
| Health Issues | Pytest | teilweise |
| Cleaning Due | Pytest | teilweise |
| Decision-Trace-Ereignisse | Pytest | offen |
| Admin-Rechte | Pytest (pos./neg.) | offen (Paket 3) |
| WebSocket-Fehler | Pytest | offen |
| Verbindungsverlust | Browser | offen |
| Dynamische Aktualisierung | Browser | offen |
| Responsive | Browser | offen |
| Light/Dark/Custom-Theme | Browser | offen |
| Tastatur | Browser | offen |
| Übersetzungen | Pytest (Schlüssel) | offen |
| Lange Namen | Browser | offen |
| XSS in dynamischen Feldern | Browser + Unit | offen |

---

## 16. Entscheidungen (Approval Gate 1, freigegeben)

| # | Thema | Entscheidung | Status |
|---|---|---|---|
| E1 | Spezifikationsort | Diese Datei unter `docs/specifications/`. Eine lokale Langfassung wird nicht mehr geführt (2026-12-04). | Approved, Implemented (Dokumentation) |
| E2 | Non-Admin-Daten (B1) | Rollenabhängige serverseitige Aufbereitung nach §3.1. Keine pauschale Entfernung ganzer Bereiche. | Approved, Planned |
| E3 | Trace-Sichtbarkeit | Admin-only. | Approved, Planned |
| E4 | Globale Trace-Übersicht | Nicht in v1. Architektur erlaubt spätere Erweiterung. | Approved (zurückgestellt) |
| E5 | Reason-Codes | Trace-only. `last_reason` unverändert. Vorhandene Codes wiederverwenden, neue nur bei eindeutig bekanntem Grund. | Approved, Planned |
| E6 | Trace-Serialisierung | Feld- und Wert-Allowlist, neutraler Fallback. Unterscheidung: Unknown, Not recorded, Unsupported value, Other. Rohwerte nie über Fallback offenlegen. | Approved, Planned |
| E7 | Übersetzung | Eigene Paneltexte unter `dashboard_texts/{en,de}.json`, ausgeliefert über `adaptive_areas/get_dashboard_texts`; kein `frontend/get_translations`. | Approved, Implemented |
| E8 | Rendering | Gezielte DOM-Updates als Ziel. Umsetzung erst nach Approval Gate 2 und Regressionstests. Kein Rewrite. | Approved (konzeptionell) |
| E9 | Visueller Prototyp | Isoliert in `prototypes/dashboard/` (außerhalb von `custom_components/`), nur Mock-Daten, keine Abhängigkeiten, keine externen Ressourcen. | Delivered for review (Verified: Headless-Chrome-Screenshots, siehe `prototypes/dashboard/README.md`); Approval Gate 2 ausstehend |
| E10 | Dokumentation | `ROADMAP.md`, `CURRENT_STATE.md`, `DECISIONS.md`, `TESTING.md` verlinken oder korrigieren diese Spezifikation. | Approved, In Progress |

Historisch, Stand Approval Gate 1. Damals nicht freigegeben (bis Approval Gate 2 bzw. gesonderter Freigabe): produktive Frontend-Änderungen, produktive Backend-Änderungen, Änderungen an bestehenden WebSocket-Befehlen außer §3.1, neue produktive Abhängigkeiten, Commits, Pushes, Releases, Versionsänderungen.


## 17. Risiken

- Render-Umbau: hohes Regressionsrisiko. Schutz: Tests vor dem Umbau, inkrementell.
- Trace: Mehrquellen-Darstellung nur, wenn alle aktiven Quellen bekannt sind (Test).
- `last_reason`-Drift, falls Trace und Attribut vermischt werden.
- Befund B1: Datenschutz für Nicht-Admins. Entscheidung approved; Umsetzung Planned (Paket 4).
- Keine echte HA-Instanz für Sichtprüfung verfügbar.
- Dokumentation (`TESTING.md`) nennt veraltete Testzahl.

---

## 18. Compatibility

- Keine Änderung an Config Entries, Entity-IDs, Unique IDs oder gespeicherten Schemas.
- Keine Migration.
- `last_reason`-Werte bleiben unverändert (Entscheidung E5 in §16).
- Bestehende WebSocket-Befehle bleiben in Name, Parametern und Grundstruktur erhalten. Änderungen für Nicht-Admins gemäß §3.1 sind freigegeben; sie sind in `CURRENT_STATE.md` und im Changelog zu dokumentieren.
