# Upgrading and going back

From the release that introduces separate data per added Area, the Adaptive Areas
configuration uses version 3.12.

## Before updating

Create a Home Assistant backup. It is the way back.

## What the update does

| | Effect |
| --- | --- |
| Your single "Adaptive Areas" entry | moves from version 2.12 to 3.12 |
| Older entries with one Area each | stay on version 2.12 |
| Areas you already have | keep their settings, entities, cleaning data and energy total |
| Areas you add afterwards | store cleaning and energy data of their own |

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
