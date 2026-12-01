# Zprovoznění QI MCP serveru v Claude Desktop na Windows

Zadání pro Claude Code spuštěný na počítači, kde se má QI MCP server zprovoznit. Jsi na Windows; nic z níže uvedeného zatím na tomto počítači nikdo neověřil.

## Cíl

V aplikaci Claude Desktop má běžet MCP server `qi` a odpovídat na dotazy do informačního systému QI. Hotovo je, až je v logu serveru řádek `connected (EConnect …)` a Claude Desktop v **Settings → Developer** ukazuje server `qi` jako běžící.

## Výchozí stav

- Uživatel rozbalil balíček `qi-mcp-windows-v0.1.0.zip`. Obsah složky:
  - `qi-mcp.exe` – MCP server (stdio), jeden soubor, Python nepotřebuje
  - `econnect\` – `EConnect.dll`, `EConnectProxy.dll`, `libcrypto-3-x64.dll`, `libssl-3-x64.dll` (verze 117.29, 64bit)
  - `setup.bat` – spustí `qi-mcp.exe --setup`
  - `README-windows.txt`
- Uživatel spustil `setup.bat`, zadal adresu serveru, port, jméno a heslo.
- Průvodce do verze 0.1.2 zapisoval položku `mcpServers.qi` vždy do `%APPDATA%\Claude\claude_desktop_config.json`; od 0.1.3 hledá nejdřív složku balíčkové instalace (viz níže).
- **Příznak:** po restartu Claude Desktop na dotaz do QI odpoví, že MCP není dostupný.

Kam uživatel balíček rozbalil, nevíš – najdi `qi-mcp.exe` (zeptej se, nebo hledej na disku).

## Hlavní podezření

Claude Desktop čte konfiguraci z jiného souboru, než kam průvodce zapsal. Instalace z Microsoft Store / nového instalátoru (balíček MSIX) má data jinde:

- klasická instalace: `%APPDATA%\Claude\claude_desktop_config.json`
- MSIX (ověřeno na prvním nasazení): `%LOCALAPPDATA%\Claude-Data\claude_<id>\claude_desktop_config.json`
- MSIX, starší uváděné umístění (na prvním nasazení tam soubor nebyl): `%LOCALAPPDATA%\Packages\Claude_<id>\LocalCache\Roaming\Claude\claude_desktop_config.json`

Ověř to, nepředpokládej. Jiné možné příčiny jsou v tabulce níže.

## Postup

1. **Zjisti typ instalace a skutečný konfigurační soubor.**
   - `Get-AppxPackage *Claude*` (MSIX), případně kde leží `Claude.exe`.
   - Vypiš, které z obou výše uvedených souborů existují a kdy byly změněny.
   - Zjisti, který z nich obsahuje `mcpServers.qi`.
   - Správný soubor je ten, který otevře Claude Desktop přes **Settings → Developer → Edit Config**; pokud si nejsi jistý, požádej uživatele, ať to tlačítko zmáčkne a řekne ti cestu.
2. **Přečti logy.** Složka `logs` vedle konfiguračního souboru (obě umístění). Zajímá tě `mcp-server-qi.log` a `mcp.log`.
   - Log `mcp-server-qi.log` neexistuje → Claude Desktop o serveru neví (špatný soubor s konfigurací, nebo nebyl úplně ukončen).
   - Existuje → konec logu řekne, kde to spadlo (viz tabulka).
3. **Ověř balíček samostatně, bez Claude Desktop.** Zeptej se uživatele na adresu serveru, port a jméno. Heslo ať nastaví sám do proměnné prostředí v tvém terminálu (např. `$env:QI_TEST_PASS = Read-Host -AsSecureString …` nebo prostě `$env:QI_TEST_PASS='…'` – nechtěj ho do chatu). Potom:
   ```powershell
   Test-NetConnection <server> -Port <port>
   & "<složka>\qi-mcp.exe" --setup --server <server> --port <port> --user <jméno> `
       --password-env QI_TEST_PASS --config-path "$env:TEMP\qi-test-config.json" --no-pause
   ```
   `--config-path` míří do dočasného souboru, takže se skutečná konfigurace nemění. Úspěch vypíše „Přihlášení v pořádku. Verze EConnect.dll: …“ a účet uživatele. Neúspěch vypíše chybu z EConnectu beze změny – tu předej uživateli celou.
4. **Oprav konfiguraci.** Do správného souboru (krok 1) doplň položku `qi`. Před zápisem udělej záložní kopii, zachovej veškerý ostatní obsah včetně jiných serverů v `mcpServers`, výsledek musí být platný JSON.
   ```json
   {
     "mcpServers": {
       "qi": {
         "command": "C:\\cesta\\ke\\slozce\\qi-mcp.exe",
         "env": {
           "QI_SERVER": "<adresa serveru>",
           "QI_PORT": "<port>",
           "QI_USER": "<jméno>",
           "QI_PASS": "<heslo>"
         }
       }
     }
   }
   ```
   Hodnoty vezmi z položky, kterou průvodce zapsal do `%APPDATA%\Claude\claude_desktop_config.json` (stačí ji přenést), nebo spusť průvodce znovu s `--config-path "<správný soubor>"` – zálohu a sloučení pak udělá sám.
5. **Restart.** Claude Desktop se musí ukončit úplně: pravým tlačítkem na ikonu v systémové liště → Quit (ověř, že neběží žádný proces `Claude.exe`). Pak ho spusť znovu.
6. **Ověř výsledek.** V `mcp-server-qi.log` mají být řádky:
   ```
   starting bridge … (server <adresa>:<port>, user <jméno>, …)
   bridge: qi-bridge: EConnect.dll loaded
   connected (EConnect 117.29) in …s
   ```
   Spojení se navazuje až při prvním volání nástroje, takže požádej uživatele, ať v novém chatu zadá např. „Najdi v QI datové řezy s názvem Osoby“.

## Známé příčiny a co s nimi

| Co vidíš | Příčina | Řešení |
|---|---|---|
| `qi` není v Settings → Developer, log `mcp-server-qi.log` neexistuje | konfigurace je v souboru, který Claude Desktop nečte, nebo aplikace nebyla úplně ukončena | kroky 1, 4, 5 |
| server v seznamu, stav failed; v logu nic nebo „spawn … ENOENT“ | cesta v `command` neplatí (složka přesunuta, překlep) | opravit cestu, zpětná lomítka v JSON zdvojit |
| exe se nespustí, hláška SmartScreen / antivirus, soubor zmizel | exe není digitálně podepsaný | odblokovat (Vlastnosti souboru → Odblokovat), výjimka v antiviru |
| česká hláška, že `EConnect.dll` nebyla nalezena, s cestou | chybí složka `econnect\` vedle exe | vrátit složku k exe, nebo nastavit `QI_ECONNECT_DIR` na složku s DLL |
| `LoadLibrary … failed, Windows error 126` nebo `193` | chybí závislá knihovna, nebo je DLL 32bit | použít 64bit DLL z balíčku, všechny čtyři soubory pohromadě |
| chyba připojení / timeout | počítač nevidí na aplikační server (VPN, firewall, port) | `Test-NetConnection`; řešit síť |
| `Incorrect password` nebo návrat 0 z přihlášení | špatné jméno nebo heslo | zadat znovu |
| přihlášení selže s chybou o verzi / protokolu | `EConnect.dll` neodpovídá verzi aplikačního serveru | nahradit obsah `econnect\` soubory z instalace klienta QI stejné verze jako server (64bit; leží vedle `Client.exe`) |

## Další volby serveru

- `QI_ECONNECT_DIR` – složka s `EConnect.dll`; výchozí je `econnect` vedle `qi-mcp.exe`.
- `qi-mcp.exe --setup` bez dalších parametrů je interaktivní průvodce; parametry `--server --port --user --password-env PROMĚNNÁ --config-path SOUBOR --no-pause` ho spustí bez dotazů.
- Bez parametrů je `qi-mcp.exe` MCP server na standardním vstupu a výstupu; nespouštěj ho ručně naprázdno, čeká na MCP zprávy.

## Pravidla

- Heslo nikdy nevypisuj do chatu ani do souborů mimo konfiguraci Claude Desktop. Při výpisu konfigurace hodnotu `QI_PASS` zakryj.
- Před každou úpravou konfiguračního souboru udělej zálohu. Ostatní položky neměň.
- Nic v systému QI neměň – při ověřování jen čti.
- Chyby z QI / EConnectu předávej uživateli celé a beze změny.

## Co nahlásit zpět

Na konci sepiš krátce, co bylo příčinou: typ instalace Claude Desktop, cestu ke konfiguračnímu souboru, který aplikace skutečně používá, a případné chyby z logu. Podle toho se opraví průvodce `setup.bat` v další verzi.
