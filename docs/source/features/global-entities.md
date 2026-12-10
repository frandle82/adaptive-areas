# 🌐 Global Entities

The Global Meta-Area can provide entities of its own (presence, aggregates, health, light groups, climate switch, cover groups, media player groups and the area-aware media player). The setting **Global entities** in **Global settings** decides whether it does.

## What you can set

* **Enable global entities** (default: on, so existing installations behave as before).
* **Selection** of the kinds that are provided. It is shown and editable only while the master switch is on. Without a stored selection, every kind is provided.
* For each kind the panel shows a short description, whether it is selected, and whether its entities are currently available. *Enabled* means selected; *available* means the entities exist and are running now.

## Dependencies

Light groups and the climate switch read the presence of their Area. They therefore require **Presence**. The panel and the backend refuse a selection that contains one of them without presence.

## Switching off is a suspension

* The entities are **not deleted**. They are marked "disabled by integration" and removed from the running state machine; their registry identity (entity ID, unique ID) is kept.
* Entities you disabled yourself stay disabled when you switch the setting on again.
* Nothing else changes: the GlobalEntry, all Areas and their entities, other Meta-Areas, the Global Meta-Area itself and its hierarchy, energy baselines and automatic light control stay as they are. No light or switch is commanded.
* Switching on again reuses the stored selection and the same entity IDs; no duplicates are created.
* A save reloads the integration entry, as every save does.

The Global Meta-Area itself cannot be switched off with this setting.
