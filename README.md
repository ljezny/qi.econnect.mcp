# QI eConnect MCP

MCP konektor pro informační systém QI postavený nad knihovnou `EConnect.dll`. Cílem je „virtuální vývojář QI“: AI, která rozumí struktuře systému (třídy, atributy, datové řezy, formuláře, makra) a umí ji číst i měnit.

Stav, zjištění a další kroky jsou v [`docs/HANDOFF.md`](docs/HANDOFF.md).

- `probe/` – průzkumné nástroje, kterými byla zjištění ověřena (C pro Wine/Windows, Python).
- `server/` – MCP server pro Claude Desktop (Mac přes Wine, Windows nativně), viz `server/README.md`.
- `vendor/econnect/` – knihovny eConnectu přibalované do vydání pro Windows.
- `.github/workflows/release-windows.yml` – sestavení vydání pro Windows po pushnutí tagu `v*`: balíček `.mcpb` (instalace jedním klikem do Claude Desktop, manifest v `server/packaging/mcpb/`) a ZIP pro ruční instalaci.

`Client.exe`, dokumentace výrobce a přihlašovací údaje v repozitáři nejsou.
