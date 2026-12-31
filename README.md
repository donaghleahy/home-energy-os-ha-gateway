# Home Energy OS Gateway

Experimental **read-only** Home Assistant add-on for the Home Energy OS QA pilot.

## Install

1. In Home Assistant, open **Settings → Apps → App Store**.
2. Open the three-dot menu → **Repositories**.
3. Add: `https://github.com/donaghleahy/home-energy-os-ha-gateway`
4. Find **Home Energy OS Gateway**, install it, then configure the Gateway ID and one-time Gateway Token issued by the Home Energy OS QA customer app.
5. Keep the ingest URL at its default QA endpoint unless the Home Energy OS team instructs otherwise.
6. Start the add-on and inspect its log.

## Security and scope

- Telemetry is read-only. The add-on does not call Home Assistant services or control devices.
- It uses the local Home Assistant Supervisor token; that token is not sent to Home Energy OS.
- It initiates outbound HTTPS telemetry requests; no inbound port forwarding is required.
- Do not share the gateway token. Revoking the gateway in Home Energy OS stops future ingestion.
- This is an experimental QA build, not a production-supported release.

See [DOCS.md](DOCS.md) for additional details.
