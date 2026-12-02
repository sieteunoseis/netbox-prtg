# NetBox PRTG Plugin

<img src="https://raw.githubusercontent.com/sieteunoseis/netbox-prtg/main/docs/icon.png" alt="NetBox PRTG Plugin" width="100" align="right">

A NetBox plugin that displays PRTG Network Monitor status on Device and Virtual Machine detail pages.

![NetBox Version](https://img.shields.io/badge/NetBox-4.0+-blue)
![Python Version](https://img.shields.io/badge/Python-3.10+-green)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![CI](https://github.com/sieteunoseis/netbox-prtg/actions/workflows/ci.yml/badge.svg)](https://github.com/sieteunoseis/netbox-prtg/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/netbox-prtg)](https://pypi.org/project/netbox-prtg/)

## Features

- **Device Tab**: Shows PRTG monitoring summary on device detail pages
- **Virtual Machine Tab**: Shows PRTG monitoring summary on VM detail pages
- **Sensor Summary**: Displays sensor counts by status (Up, Warning, Down, Paused)
- **Export to PRTG**: Create devices in PRTG directly from NetBox with auto-discovery
- **Virtual Chassis Support**: Monitors entire stack using VC name and master IP
- **Direct Links**: Quick link to view the device in PRTG
- **Caching**: Configurable caching to minimize API calls
- **Custom Field**: Optional `prtg_device_id` field for explicit device mapping
- **NetBox Sync**: Compare PRTG with NetBox, fill `prtg_device_id`, and set NetBox status from PRTG ping results (review before applying)

## Screenshots

### Device Tab
Shows sensor status summary with color-coded badges for quick status overview.

![Device Tab](https://raw.githubusercontent.com/sieteunoseis/netbox-prtg/main/screenshots/netbox-prtg-device.png)

### Export to PRTG
Export devices from NetBox to PRTG with one click.

![Export](https://raw.githubusercontent.com/sieteunoseis/netbox-prtg/main/screenshots/netbox-prtg-export.png)

### Export Confirmation
Confirmation dialog showing device details before export.

![Export Confirmation](https://raw.githubusercontent.com/sieteunoseis/netbox-prtg/main/screenshots/netbox-prtg-export-confirm.png)

### Settings Page
Displays current configuration and connection status.

![Settings Page](https://raw.githubusercontent.com/sieteunoseis/netbox-prtg/main/screenshots/netbox-prtg-settings.png)

### Dashboard Widget
PRTG status widget showing sensor counts by status.

![Dashboard Widget](https://raw.githubusercontent.com/sieteunoseis/netbox-prtg/main/screenshots/netbox-prtg-widget.png)

## Requirements

- NetBox 4.0.0 or higher
- PRTG Network Monitor with API access
- PRTG API Token

> **Note:** This plugin is developed and tested exclusively on NetBox 4.x. It is not compatible with NetBox 3.x due to API and model changes.

## Installation

### Via pip (recommended)

```bash
pip install netbox-prtg
```

### From source

```bash
git clone https://github.com/sieteunoseis/netbox-prtg.git
cd netbox-prtg
pip install .
```

## Configuration

1. Add the plugin to your NetBox `configuration.py`:

```python
PLUGINS = [
    'netbox_prtg',
]

PLUGINS_CONFIG = {
    'netbox_prtg': {
        'prtg_url': 'https://prtg.example.com',
        'prtg_api_token': 'your-api-token-here',
        'timeout': 30,
        'cache_timeout': 60,
        'verify_ssl': True,
    }
}
```

### Display Options

Optional `PLUGINS_CONFIG["netbox_prtg"]` keys that control where the plugin appears in the UI:

| Setting | Default | Description |
|---------|---------|-------------|
| `tab_weight` | `9006` | Position of this plugin's tab on object pages (lower = further left). Tabs with equal weight fall back to registration order. |
| `top_level_menu` | `True` | `True` = own top-level sidebar menu. `False` = items listed under the shared **Plugins** menu, to shorten the sidebar. |

2. Restart NetBox to load the plugin.

### Configuration Options

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `prtg_url` | string | `""` | PRTG server URL (e.g., `https://prtg.example.com`) |
| `prtg_api_token` | string | `""` | API token from PRTG account settings |
| `timeout` | int | `30` | API request timeout in seconds |
| `cache_timeout` | int | `60` | How long to cache API responses in seconds |
| `verify_ssl` | bool | `True` | Verify SSL certificates |
| `sync_strip_domains` | list | `[]` | Domain suffixes removed before comparing names (e.g. `[".example.com"]`) |
| `sync_ignore_groups` | list | `[]` | PRTG groups left out of the sync page entirely |
| `sync_ignore_tags` | list | `["netbox-ignore"]` | PRTG devices with any of these tags are left out entirely |
| `sync_cluster_node_names` | list | `[]` | Every PRTG cluster node name. PRTG's API only reports the current master, so list all members to match the cluster's self-device. |
| `sync_endpoint_roles` | list | `[]` | NetBox device roles PRTG never monitors; not reported as missing from PRTG |
| `sync_status_filter` | string | `"active"` | NetBox status that counts as "should be in PRTG" (`""` = any) |
| `sync_inactive_statuses` | list | `["offline", "decommissioning", "planned", "failed"]` | NetBox statuses set to `active` when the PRTG ping sensor is up |
| `sync_cache_timeout` | int | `300` | Seconds to cache the PRTG device and sensor tables for the sync page |

### Getting a PRTG API Token

1. Log into your PRTG web interface
2. Go to **Setup** > **Account Settings** > **My Account**
3. Under **API Keys**, click **Create API Key**
4. Copy the token and add it to your NetBox configuration

## Usage

### Device Matching

The plugin matches NetBox devices to PRTG devices by hostname. The device name in NetBox must match the device name in PRTG.

For explicit mapping, you can set the `prtg_device_id` custom field on a device with the PRTG object ID.

### Virtual Chassis Support

For devices that are members of a Virtual Chassis (VC), the plugin:
- Uses the **VC name** for PRTG device lookup/export (not individual member names)
- Uses the **VC master's IP address** as the host for monitoring
- Displays VC information in the PRTG tab

This allows you to monitor an entire switch stack as a single PRTG device.

### Viewing Monitoring Status

1. Navigate to any device or virtual machine detail page
2. Click the **PRTG** tab
3. View the sensor status summary

### Exporting Devices to PRTG

When a device is not found in PRTG, you can export it directly:

1. Click the **Export to PRTG** button
2. The device is created in the "NetBox Import" group
3. Auto-discovery runs to detect available sensors
4. Move the device to the appropriate group in PRTG as needed

### NetBox Sync

**PRTG > NetBox Sync** (`/plugins/prtg/sync/`) compares PRTG with NetBox. PRTG is treated as the source of truth and is never changed. NetBox only changes for rows you tick and apply; every applied row is re-checked against current data, change-logged, and gets a journal entry.

| Section | What it does |
|---------|--------------|
| Status | PRTG Ping v2 sensor up while NetBox is in `sync_inactive_statuses` &rarr; `active`. Every ping sensor down while NetBox is `active` &rarr; `offline`. Paused/unknown sensors are skipped. IP-only matches are shown but not changed. |
| prtg_device_id | Sets the custom field on devices/VMs matched to exactly one PRTG device. Records matching several PRTG devices are listed to fix by hand. |
| In PRTG, missing from NetBox | PRTG devices with no NetBox device, VM, IP address or VIP DNS name match (report only) |
| In NetBox, not in PRTG | NetBox devices/VMs with `sync_status_filter` status that PRTG does not monitor (report only) |

Matching uses the PRTG device name and host against NetBox device/VM names, IP addresses (resolved to their assigned device/VM) and VIP DNS names. PRTG's own probe/core self-devices are matched by probe name or `sync_cluster_node_names`. Viewing needs `dcim.view_device`; applying needs change permission on the device or VM.

### Status Indicators

| Status | Color | Description |
|--------|-------|-------------|
| Up | Green | Sensor is healthy |
| Warning | Orange | Sensor has warnings |
| Down | Red | Sensor is down/critical |
| Paused | Gray | Sensor is paused |
| Unusual | Amber | Sensor has unusual readings |

## Development

### Setup

```bash
cd ~/development
git clone https://github.com/sieteunoseis/netbox-prtg.git
cd netbox-prtg
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### Running Lint Checks

```bash
black netbox_prtg/
isort netbox_prtg/
flake8 netbox_prtg/
```

### Testing with NetBox Dev Instance

1. Add to `netbox-dev/configuration/plugins.py`
2. Mount in `netbox-dev/docker-compose.yml`
3. Restart: `docker-compose restart netbox`

## API Endpoints Used

The plugin uses the following PRTG API endpoints:

- `GET /api/status.json` - Test connection
- `GET /api/getstatus.htm` - Current cluster master node (NetBox Sync)
- `GET /api/table.json?content=devices` - Find devices by hostname
- `GET /api/table.json?content=sensors` - Get device sensors
- `GET /api/table.json?content=groups` - Find groups
- `GET /api/addgroup.htm` - Create groups
- `GET /api/adddevice2.htm` - Create devices with auto-discovery

## Future Enhancements

- [ ] Detailed sensor list view
- [ ] Sensor alerts history
- [ ] Bulk device status view
- [ ] Conditional tab visibility

## Support

If you find this plugin helpful, consider supporting development:

[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20A%20Coffee-support-yellow?style=flat&logo=buy-me-a-coffee)](https://buymeacoffee.com/automatebldrs)

## License

Apache License 2.0

## Author

- **sieteunoseis** - [GitHub](https://github.com/sieteunoseis)

## Links

- [GitHub Repository](https://github.com/sieteunoseis/netbox-prtg)
- [PyPI Package](https://pypi.org/project/netbox-prtg/)
- [Issue Tracker](https://github.com/sieteunoseis/netbox-prtg/issues)
- [Wiki](https://github.com/sieteunoseis/netbox-prtg/wiki)
- [Changelog](https://github.com/sieteunoseis/netbox-prtg/blob/main/CHANGELOG.md)
- [PRTG API Documentation](https://www.paessler.com/manuals/prtg/http_api)
