# Home Energy OS Gateway add-on

This is an **experimental, read-only** Home Assistant add-on for the Home Energy OS QA pilot.

## Setup

1. In Home Energy OS, sign in and pair a gateway for the correct household.
2. Copy the gateway ID and one-time gateway token. The token is shown only once; store it securely.
3. In Home Assistant, add this repository URL to Settings → Add-ons → Add-on Store → Repositories:
   `https://github.com/donaghleahy/home-energy-os-ha-gateway`
4. Install **Home Energy OS Gateway**.
5. Paste the gateway ID and token into the add-on configuration. For this QA build, the default ingest URL points to the isolated Gateway QA service. Keep it unchanged unless instructed otherwise.
6. Start the add-on and inspect its log for a successful connection.

The add-on uses the Home Assistant Supervisor API from inside the HA host. It does not require port forwarding, an externally exposed Home Assistant URL, or a separately created long-lived access token.

## Safety and limitations

- Read-only telemetry only. It reads the Home Assistant device and entity registries plus state snapshots/events; it does not call Home Assistant services or write to devices.
- When registry metadata is available, the gateway associates entities with physical device names, manufacturer and model. Otherwise the dashboard retains an entity-level label.
- The Supervisor token is used locally and is never sent to Home Energy OS. The gateway token authenticates outbound telemetry.
- Do not share screenshots containing the gateway token.
- This is an experimental QA add-on, not yet a production-supported release. Hardware-specific validation and customer pairing UI are still in progress.
- Revoking the gateway in Home Energy OS stops future telemetry ingestion.
