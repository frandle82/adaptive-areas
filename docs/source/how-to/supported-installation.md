# Supported installation

Adaptive Areas supports one installation shape: a single "Adaptive Areas" entry that holds
all your Areas and that you set up and configure in the Adaptive Areas panel. Its
configuration version is 3.12.

Installations of earlier versions are not migrated. This release starts from a fresh
installation of this shape.

## Before you install or update

Create a Home Assistant backup. It is the way back.

## What is supported

| | |
| --- | --- |
| One "Adaptive Areas" entry for all Areas (version 3.12) | supported |
| Settings, Areas and Meta Areas of that entry | configured in the panel; kept across restarts and reloads |
| Areas you add | store cleaning and energy data of their own |
| Areas whose energy is recorded for the first time | start at 0; the current meter readings are the baseline |

## What is not supported

| | What happens |
| --- | --- |
| An older entry with one Area each (versions up to 2.12) | not loaded |
| An "Adaptive Areas" entry of version 3 below 3.12 | not loaded |
| The import from Magic Areas | no longer offered |

An unsupported entry is **not changed and not deleted**. Home Assistant shows it as failed
("Migration error"), and the log says: "Configuration version ... is not supported any
more. The entry is left unchanged; remove it and set up Adaptive Areas anew." A
single-Area entry that carries the current version number fails to set up with the message
"This Adaptive Areas entry uses a configuration format of an earlier version, which is no
longer supported. It was not changed." Its Areas and entities are missing, and automations
that use them do not work. Adaptive Areas does not convert its settings, does not move its
entities and does not remove anything from the entity registry, the device registry or
`.storage`.

Settings of an unsupported entry are not carried over. Create the Areas again in the panel.
Data stored for an earlier installation stays on disk. A new Area starts with data of its
own, so it does not pick up the old cleaning history or energy total.

## Starting anew

1. Create a Home Assistant backup.
2. Remove the unsupported "Adaptive Areas" entries (**Settings → Devices & services**).
   Adaptive Areas never does this for you.
3. Add **Adaptive Areas** once. The integration creates the single entry.
4. Open the Adaptive Areas panel and create your Areas and Meta Areas.

Add the integration only once: a second entry is refused ("already configured").

## If the energy data of an Area is lost

Adaptive Areas does not guess and does not start again on its own. When the stored
total is missing or unreadable, the energy sensor is **unavailable**, nothing is added to
the statistics, and **Settings → Repairs** shows which Area is affected.

1. Preferably restore a Home Assistant backup that still contains
   `.storage/energy_aggregate.<area>`. Adaptive Areas keeps no copy of the data of an Area
   in use.
2. Without such a backup, open the repair and confirm that the count starts at 0. The
   former total of the sensor cannot be recovered from this. Long-term statistics are not
   deleted and continue without a drop, but automations that read the sensor value see
   it jump to 0.

The same repair appears once if an Area has an energy sensor from an older version
(1.6.8 or earlier, which stored no total) or one that never wrote its data: Adaptive
Areas cannot tell whether data was lost, so you decide.

## Deleting and adding an Area again

The data of the deleted Area stays stored and is not taken over. The new Area starts
without cleaning history and with an energy total of 0. Home Assistant's history and
long-term statistics are not deleted.

The energy sensor of the new Area keeps its entity ID and therefore its statistic: the
Energy dashboard shows the former and the new Area as one series. It continues without
a drop or a jump, because the new Area reports a new meter cycle (`last_reset`). The
sensor value itself starts at 0, so automations or templates that read the value see the
step.

The same applies if you remove the whole integration and set it up again.

## Copies of kept data

When an Area is removed, Adaptive Areas also writes a copy of its cleaning data and
energy total and checks it by reading it back. The originals stay.

- Included: the two stored values per Area. Not included: Area settings, entity states,
  Home Assistant's history and statistics.
- The copies are in Home Assistant's `.storage` folder, next to the originals, and are
  part of a Home Assistant backup. They do not protect against losing that folder.
- There is no function to restore a copy or to delete it. Restore a Home Assistant
  backup to get data back.

## Going back to an older release

An older release does not load the version 3 entry. Home Assistant shows a migration
error, the Areas and their entities are missing, and automations that use them do not
work. Nothing stored is changed by this.

- **To use the newer release again:** install it and restart Home Assistant.
- **To stay on the older release:** restore the backup made before the update.

Do not remove the entry in the older release to set it up anew: Areas added there can
overwrite the cleaning and energy data of your earlier Areas.

If Adaptive Areas stays unloaded for more than seven days, Home Assistant discards the
last states of its entities, such as the position of its switches.
