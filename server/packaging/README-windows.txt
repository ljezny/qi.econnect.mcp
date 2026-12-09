QI MCP server pro Claude Desktop (Windows)
==========================================

Co to je
--------
Server, přes který Claude Desktop pracuje s informačním systémem QI jako „virtuální vývojář“
(datový model, datové řezy, formuláře a jejich vzhledy, makra, data). Pracuje s právy
uživatele QI, kterého zadáte při nastavení.

Požadavky
---------
- 64bitový Windows 10/11.
- Nainstalovaný Claude Desktop.
- Síťový přístup k aplikačnímu serveru QI (adresa a port, výchozí port 42444).
- Uživatelský účet v QI.
- Knihovna EConnect.dll ve složce econnect musí být 64bitová a STEJNÉ VERZE jako aplikační
  server QI. Verzi přibalené knihovny vypíše nastavení (setup.bat) po úspěšném přihlášení
  („Verze EConnect.dll: …“). Pokud verze nesedí, nahraďte obsah složky econnect soubory
  EConnect.dll, libcrypto-3-x64.dll a libssl-3-x64.dll ze složky nainstalovaného klienta QI
  správné verze.

Instalace jedním klikem (doporučeno, od verze 0.1.7)
---------------------------------------------------
1. Stáhněte z vydání soubor qi-mcp-vX.Y.Z.mcpb.
2. Otevřete ho dvojklikem (nebo přetáhněte do okna Claude Desktop, případně
   Settings → Extensions → Install Extension) a potvrďte instalaci.
3. Vyplňte adresu serveru, port, uživatele a heslo. Heslo uloží Claude Desktop
   do úložiště hesel Windows, ne do konfiguračního souboru.
4. Údaje se později mění v Settings → Extensions → QI → Configure.
Spojení se ověří při prvním dotazu do QI; případná chyba serveru se zobrazí celá.

Ruční instalace ze ZIPu
-----------------------
1. Rozbalte ZIP kamkoli (např. C:\QI-MCP). Vedle sebe musí zůstat qi-mcp.exe, setup.bat
   a složka econnect.
2. Spusťte setup.bat a zadejte adresu serveru, port, uživatelské jméno a heslo.
   Nastavení ověří přihlášení. Při chybě vypíše přesnou zprávu serveru a nabídne nové zadání.
3. Po úspěšném ověření se server zapíše do konfigurace Claude Desktop
   (claude_desktop_config.json). Ostatní nastavení zůstanou zachována
   a původní soubor se zálohuje (…json.backup-DATUM-ČAS).
4. Claude Desktop úplně ukončete (i z ikony v systémové liště) a spusťte znovu.
   V nástrojích by se měl objevit server „qi“.

Bezpečnost
----------
Od verze 0.1.8 setup ve výchozím stavu ukládá heslo do Správce pověření Windows
(Ovládací panely → Správce pověření → Pověření systému Windows → Obecná pověření,
položka „QI-MCP/<název>“). V claude_desktop_config.json je pak jen odkaz QI_PASS_REF.
Starý způsob (heslo jako prostý text v QI_PASS) zůstává funkční; vynutí ho parametr
--store-password config. Starší zálohy konfigurace (…json.backup-*) mohou heslo v prostém
textu obsahovat – pokud je nepotřebujete, smažte je.
Server nikdy nevrací hesla uživatelů QI (údaje „Heslo“ se zobrazují jako <skryto>).

Více databází najednou
----------------------
Každá databáze QI = jedna položka serveru v Claude Desktop. Další databázi přidáte tak,
že setup spustíte s jiným názvem, např. pro vývojovou DB nástrojů (uzel 11460):

   qi-mcp.exe --setup --name qi-11460

Ostatní položky (např. „qi“) zůstanou beze změny. Nástroje nové položky mají v Claude
vlastní prefix. Další položky mají vypnuté automatické aktualizace (QI_AUTO_UPDATE=0),
aktualizuje je položka „qi“, protože všechny používají stejný qi-mcp.exe.
Heslo lze do Správce pověření uložit i ručně:
   cmdkey /generic:QI-MCP/qi-11460 /user:<jméno> /pass
a v konfiguraci místo QI_PASS uvést "QI_PASS_REF": "wincred:QI-MCP/qi-11460".

Režim jen pro čtení
-------------------
Položka s "QI_MODE": "readonly" (setup: --mode readonly) odmítne všechny zápisové nástroje.
Doporučeno pro každé připojení k jiné než vývojové databázi. Stav ukazuje qi_session_info
(položky profil, režim, heslo_z).

Přesunutí nebo změna údajů
--------------------------
Po přesunutí složky nebo změně hesla spusťte setup.bat znovu.

Řešení potíží
-------------
- „Knihovna EConnect.dll nebyla nalezena…“: složka econnect chybí nebo neleží vedle qi-mcp.exe.
- Chyby serveru se vždy zobrazují celé a beze změny (MessageID, Main message, Detail message).

AKTUALIZACE
-----------
Od verze 0.1.2 se aplikace aktualizuje sama. Pri kazdem spusteni (start Claude Desktop)
zkontroluje posledni vydani na GitHubu; pokud je novejsi, stahne ho a pouzije pri dalsim
spusteni Claude Desktop. Stav ukaze nastroj qi_session_info (polozky qi_mcp_version
a aktualizace). Vypnuti: promenna prostredi QI_AUTO_UPDATE=0 v konfiguraci Claude Desktop.
Starsi verze (0.1.0, 0.1.1) je potreba jednou nahradit rucne: stahnout zip a rozbalit
pres puvodni slozku.

KDE JE KONFIGURACE CLAUDE DESKTOP
---------------------------------
Pruvodce si misto najde sam a vypise ho:
 - Claude z Microsoft Store / noveho instalatoru: %LOCALAPPDATA%\Claude-Data\claude_<id>\
 - klasicka instalace: %APPDATA%\Claude\
Pruvodce spoustejte pri ZAVRENEM Claude Desktop (ukoncit i z ikony u hodin) - bezici
aplikace si konfiguraci prubezne prepisuje. Kdyby se server qi presto neobjevil, otevrete
v Claude Desktop Settings > Developer > Edit Config a spustte:
   qi-mcp.exe --setup --config-path "<cesta k otevrenemu souboru>"
