# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.6.4] - 2026-12-24

### Security
- The PRTG API token no longer appears in NetBox logs or on plugin pages. `requests` includes the full request URL, `apitoken` included, in its error messages, and the plugin logged and displayed those messages as-is. Credentials in URLs (`apitoken`, `passhash`, `password`) are now replaced with `***` in error text and in log messages and tracebacks from the plugin

## [0.6.3] - 2026-12-24

### Fixed
- Device and VM PRTG tabs trusted the `prtg_device_id` custom field without checking it, so a device removed from PRTG still showed as monitored. The pinned ID is now checked against PRTG; if PRTG has no such device, the tab falls back to the name search and warns that the ID is stale. If PRTG cannot be reached, the pinned ID is still used

## [0.6.2] - 2026-12-17

### Changed
- Menu item PRTG > NetBox Sync renamed to PRTG > Sync.

## [0.6.1] - 2026-12-04

### Fixed
- NetBox Sync `prtg_device_id`: a device/VM matched by name and also by IP/VIP (e.g. a NetScaler plus the monitors of VIPs assigned to it) now takes the name match instead of being listed as ambiguous. Ties between name matches are still ambiguous.

## [0.6.0] - 2026-12-02

### Added
- **NetBox Sync** page (`/plugins/prtg/sync/`, menu: PRTG > NetBox Sync), ported from the Windmill PRTG/NetBox diff and status-check scripts. PRTG is never written to.
  - Status: PRTG Ping v2 up while NetBox is offline/decommissioning/planned/failed -> active; every ping sensor down while NetBox is active -> offline. Review, tick rows, apply.
  - `prtg_device_id`: fill or correct the custom field on devices/VMs matched to exactly one PRTG device; ambiguous matches listed for manual fixing.
  - Report: PRTG devices missing from NetBox (matched against devices, VMs, IP addresses and VIP DNS names) and active NetBox devices/VMs not in PRTG.
  - Applied rows are re-checked against current data first, are change-logged, and get a journal entry.
- `sync_*` settings: `sync_strip_domains`, `sync_ignore_groups`, `sync_ignore_tags`, `sync_cluster_node_names`, `sync_endpoint_roles`, `sync_status_filter`, `sync_inactive_statuses`, `sync_cache_timeout`

## [0.5.0] - 2026-11-17

### Added
- `tab_weight` setting (default `9006`) to control where this plugin's tab sits on object pages, so tab order can be set in config instead of code
- `top_level_menu` setting (default `True`); set `False` to list this plugin's menu items under the shared "Plugins" menu instead of its own top-level sidebar menu

### Changed
- Plugin display name shortened to "PRTG" (was "NetBox PRTG") so it matches the sidebar menu label

## [0.4.3] - 2026-05-05

### Fixed

- Fix `ProgrammingError: relation "netbox_prtg_prtg" does not exist` on NetBox 4.5+ when navigating to `/core/system/`. The unmanaged permission-anchor model is now flagged with `_netbox_private = True`, and a data migration sets `ObjectType.public = False` so NetBox's object-count loop excludes it.

## [0.1.0] - 2026-01-26

### Added
- Initial release
- PRTG monitoring tab on Device and VirtualMachine detail pages
- Sensor status summary showing counts by status (up/warning/down/paused)
- Export devices from NetBox to PRTG with auto-discovery
- Automatic "NetBox Import" group creation in PRTG for exported devices
- Virtual chassis support (uses VC name and master IP for monitoring)
- Caching for PRTG API responses with configurable timeout
- Settings page with connection test functionality
- Support for custom `prtg_device_id` field for direct device mapping
- Link to view device directly in PRTG web interface
