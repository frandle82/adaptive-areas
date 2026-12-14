# Installation

Adaptive Areas can be installed in two ways: through [HACS](https://hacs.xyz) (recommended), or manually.

## 🚀 Installing via HACS (Recommended)

Download and install through [HACS (Home Assistant Community Store)](https://hacs.xyz/):

[![Open your Home Assistant instance and add the Adaptive Areas repository to HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=frandle82&repository=adaptive-areas&category=integration)

### Don't like clicking links? No problem!

Adaptive Areas is installed as a custom HACS repository. Use the button above, or add `https://github.com/frandle82/adaptive-areas` as an Integration repository in HACS. Then:

1. Open HACS in your Home Assistant interface.
2. Go to **Integrations**.
3. Click the **+ Explore & Download Repositories** button.
4. Search for `Adaptive Areas`.
5. Click **Download** to install.

Once downloaded and installed, restart Home Assistant.

## 🛠️ Manual Installation

Prefer to install manually? Here's how:

1. Download the `adaptive_areas` integration folder from the [GitHub repository](https://github.com/frandle82/adaptive-areas).
2. Copy the entire `adaptive_areas` folder into your Home Assistant's `custom_components/` directory:

```
<config>/custom_components/adaptive_areas
```

3. Restart Home Assistant.

The folder includes the MIT `LICENSE` file with the original copyright notice; copy it along with the other files.

## ⚙️ Setting Up Adaptive Areas

Once installed, setup is done entirely through the **Integrations UI**:

1. Go to **Settings > Devices & Services > Integrations**
2. Click **+ Add Integration**
3. Search for `Adaptive Areas`
4. Select the integration and submit. This creates the one Adaptive Areas entry

Then open **Adaptive Areas** in the sidebar and add your Areas and Meta Areas there; the entry has no **Configure** dialog. Only administrators see the configuration. See each [feature](../features/index.md) for its options. Installations of earlier formats are not migrated: [supported installation](supported-installation.md).

## 🐛 Enabling Debug Logs (Optional)

Having trouble or want to dive deeper? You can enable debug logs by adding the following to your `configuration.yaml`:
```yaml
logger:
  default: warning
  logs:
    custom_components.adaptive_areas: debug
```

Then restart Home Assistant. Debug messages will now appear in your logs.

## 🗑️ Removing Adaptive Areas

Remove the integration in this order so nothing is left half configured.

### 1. Remove the integration from Home Assistant

1. Go to **Settings > Devices & Services > Integrations**.
2. Open **Adaptive Areas**, open the **⋮** menu of the entry and choose **Delete**, then confirm.

Deleting the entry removes the Adaptive Areas devices and the entities Adaptive Areas created for every configured area, and its Repairs. Your own devices, the entities of other integrations, your Home Assistant areas and floors are not touched. If you only want to stop managing one area, delete that area in the Adaptive Areas panel instead of the whole entry.

Automations, scripts, dashboards and templates that use Adaptive Areas entities or the `adaptive_areas.*` actions will report missing entities afterwards. Update or remove them yourself; Adaptive Areas does not edit them.

### 2. Remove the files

- **Installed with HACS:** open **HACS**, select **Adaptive Areas**, choose **Remove** from the **⋮** menu, then restart Home Assistant.
- **Installed manually:** delete the folder `<config>/custom_components/adaptive_areas`, then restart Home Assistant.

If you enabled debug logging as described above, also remove the `custom_components.adaptive_areas: debug` line from your `logger:` configuration.

### 3. Stored data that remains

Home Assistant removes the configuration entry, the devices and the entities. It does not remove the following files, which Adaptive Areas wrote to the `.storage` folder of your configuration directory and which currently stay after removal:

| File | Content |
|---|---|
| `adaptive_areas.cleaning_tracker.<area_id>` | Cleaning Tracker values of one area (accumulated presence, last cleaned time) |
| `energy_aggregate.<area_id>` | Running total of the energy aggregate sensor of one area |

They are small and harmless. If you install Adaptive Areas again and use the same area, it picks these values up again. To delete them, stop Home Assistant first, remove the files you no longer want, and start Home Assistant again. Do not edit other files in `.storage` for this.

## ✅ What’s Next?
Once Adaptive Areas is installed and running, check out the [Getting Started](getting-started.md) guide to configure your first adaptive area and our [Implementation Ideas](library/implementation-ideas-for-every-room.md) for the other areas in your home.
