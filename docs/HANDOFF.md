# QI eConnect MCP – handoff

Stav k 1. 12. 2026. Vše níže je ověřeno pokusem na vývojovém serveru, pokud není výslovně uvedeno „neověřeno“ nebo „nevíme“.

## 1. Cíl

Adaptica chce pro své zákazníky MCP konektor k IS QI. Zadání se během dne upřesnilo:

- Konektor má být **virtuální vývojář QI**: spravovat datový model, navrhovat a spravovat formuláře, psát a upravovat makra. Čtení obchodních dat je vedlejší.
- **Správný datový řez si vybírá model**, konektor nabízí vše (i řezy bez formuláře). Formuláře jsou objekt ke správě, „tabulka jako každá jiná“, ne cesta ke čtení dat.
- **Chyby aplikačního serveru musí k modelu dojít celé a beze změny** (kód, hlavní zpráva i detail). Je to bezpodmínečný požadavek.
- Datový model se nedodává zvenku, konektor si ho čte z metadat přímo v QI.

## 2. Co je eConnect

- `EConnect.dll` je nativní 64bit knihovna v Delphi (ne .NET). Nabízí ploché funkce ve stylu Windows API a COM rozhraní (`TEConnect`, `IEDataSet`); nemají se míchat.
- Připojuje se přímo na aplikační server přes TCP a chová se jako klient. `Client.exe` nemusí běžet.
- `EConnectProxy.dll` umí přes `ConnectTo(cesta k DLL, …)` použít DLL z konkrétní instalace. DLL se generuje ke každé verzi QI a musí odpovídat serveru.
- Referenční dokumentace: znalosti 10012-000232 / 11242-000701 (API), 10012-000355 / 11242-000702 (C#), 10012-000240 (VBA) ze znalostní báze QI. Export v PDF je lokálně v kořeni projektu, v repozitáři není.

### Omezení a chování

| Věc | Jak to je |
|---|---|
| Spojení | Jedno na proces, žádný handle spojení. Jeden proces = jeden přihlášený uživatel. |
| Vlákna | Jednovláknové (STA). Volání řadit za sebou. |
| Handle řezu | Na x64 64bitový. `CreateDS` vrací -1 nebo 0 při chybě. |
| Chyby | Návratová hodnota -1, potom `GetLastErr` a `GetLastErrText`. |
| Řetězce | Varianty bez přípony a `W` jsou UTF-16, `A` jsou bajty. Funkce vracejí délku a buffer **neukončují nulou**. `BufSize = 0` vrátí potřebnou velikost. |
| Binární údaje – čtení | Variantou `A` (`DSGetFieldANSIValueA`) jako bajty; ověřeno na 15 522 DFM. |
| Binární údaje – zápis | **`DSSetFieldANSIValueA` je nepoužitelná:** hodnotu usekne na prvním nulovém bajtu a zbytek délky doplní obsahem paměti. Funguje unicode varianta, když se každý bajt převede přes ANSI kódovou stránku procesu (`MultiByteToWideChar(CP_ACP)`); ověřeno bajtově přesně do 100 kB. Od zhruba 150 kB se zápis chová nespolehlivě (příčina neznámá), server proto větší hodnoty odmítá a před potvrzením transakce čte data zpět. Záložní cesta: makro se `SetDBAtrBinValue`. |
| Transakce | Neukončený `StartTran` zamyká data až do odpojení. Zápis vždy jako uzavřená jednotka s `DSCancel`/`RollbackTran` při chybě. |
| `DSEOF` | Vrací 1 už na posledním řádku. Iterovat podle počtu záznamů. |
| Nedokumentované exporty | `GetEconnectVersion(buf, size)` (vrací např. `117.29`), `CallMacroClient`. |

### Syntaxe

- **FILTER:** názvy údajů v dvojitých uvozovkách: `"611,0" like '%abc%'`, `"ic_a" = 3687 and "u_a" = 10`, klíče připojených tabulek `"11987765,10.ic" = 902`. Neuvozené `ic` server odmítne. `IN` se seznamem řetězců nefunguje, použít `or`.
- **ORDERBY:** `"3754,10" ASC`. Řazení není čistě abecední (neřešeno).
- **PARAMS:** řádky `název=hodnota` oddělené CRLF, název je číslo parametru.
- **`DSGotoRow(ds, "ic,u")`** nastaví záznam podle klíče.
- **`DSEvalExpr`** vyhodnocuje výrazovou syntaxi (`1+1` → `2`), ale globální konstanty makrojazyka `Login`, `User`, `UserLang` přes něj vyjdou prázdné.

## 3. Jak je QI poskládané

- eConnect otvírá jen **datové řezy** (DSID = `ic,u` řezu), nikdy třídy přímo. `CreateDS` s číslem třídy skončí „Unknown dataset type“.
- **Datový řez** je sada propojených tabulek tvořící jeden pohled; z každé tabulky jsou vybrané údaje.
- **`ic,u`** je klíč záznamu v hlavní třídě řezu. `ic` je pořadové číslo přidělené aplikačním serverem, `u` je číslo databáze, kde záznam vznikl. Údaje typu `1607490,10.ic` jsou klíče záznamů z připojených tabulek. U vazebních tříd jsou `ic_a`/`u_a` a `ic_b`/`u_b` záznamy na straně A a B.
- **Cizí záznamy nejdou měnit.** Záznam vzniklý v jiné databázi (jiné `u`) server při `DSPost` odmítne (MessageID `12825,0`). Cizí formulář se upravuje kopií / vlastní variantou.
- **Změny struktury:** nová třída či atribut se zakládá záznamem v metadatech, tabulku v databázi vytvoří aplikační server sám, změna je vidět hned. U třídy v objektové hierarchii se vybírá nadřízená třída. (Podle sdělení Adapticy, neověřeno zápisem.)
- **Programové funkce** jsou nadmnožina: formuláře, tisky, makra, hlášení, ovládací funkce, speciální editory.
- **Makra** jsou text v pascalovém makrojazyce. Lze psát a upravovat makra a volat v nich jiná makra a vestavěné makropříkazy; nové makropříkazy vytvářet nelze (jsou zkompilované v systému). `CallMacroAS(MacroID, Param)` bere `ic,u` makra.
- **Bezpečnost změn:** existují zálohy, aplikační server loguje smazané záznamy, každý záznam má časovou značku a login.

## 4. Metadatové řezy

Čísla jsou konstanty, stejné ve všech instalacích QI. Počty záznamů jsou z vývojového serveru.

| DSID | Název | Důležité údaje |
|---|---|---|
| `902,0` | Třídy (8 852; hlavní třída „Definice interních tříd“) | `611,0` název, `652,0` popis, `615,0` násobnost vazeb, `2652,0` typ třídy, `613,0`/`614,0` název vazby ze strany A/B; vazební třídy mají `ic_a`/`ic_b` = třída A/B (4 566 záznamů) |
| `903,0` | Atributy datové třídy (32 729) | `623,0` název, `693,0` popis, `626,0` datový typ, `13378,0`/`13379,0` texty/hodnoty výčtu, `839693,10` název třídy |
| `904,0` | Datové řezy (13 583) | `625,0` název, `676,0` typ, `7987,0` poznámka |
| `905,0` | Třídy datového řezu (117 633) | `ic_a` řez, `ic_b` třída, `631,0` název třídy, `26134724,10` název řezu |
| `906,0` | Údaje datového řezu (192 359) | klíč záznamu = číslo údaje v řezu; `634,0` název, `672,0` datový typ, `2649,0` popis, `11987771,10` zdrojová třída. Filtrovat přes `"11987765,10.ic"`/`.u` = řez. Vyžaduje parametry `2132692,9` a `2132694,9` (CubeDimIC/CubeDimU, hodnota libovolná). |
| `281098,10` | Datový řez – parametry (2 513) | klíč záznamu = číslo parametru; `ic_a` řez, `281108,10` název, `281109,10` popis |
| `907,0` | Programové funkce | `636,0` název, `694,0` popis |
| `909,0` | Uživatelé IS – účty | `644,0` přihlašovací jméno. **`645,0` jsou otisky hesel – nikdy nevracet ani nezapisovat.** |
| `910,0` | Datové řezy programové funkce (15 261) | `ic_a` řez, `ic_b` formulář; `658,0` název řezu, `3776310,10` název formuláře |
| `915,0` | Konfigurace formulářů = vzhledy (15 598; třída `126,0`) | `684,0` název, `683,0` typ, `685,0` binární DFM |
| `916,0` | Vzhledy formuláře (hlavní třída vazba `127,0`) | `ic_a` formulář, `ic_b` vzhled; `687,0` název, `692,0` DFM. Parametry `1315275,10` = `user_ic`, `1315277,10` = `user_u` (účet přihlášeného uživatele z `909,0`). |
| `928,0` | Formuláře (10 438) | `2631,0` název, `2634,0` popis, `8057,0` technický popis, `8058,0` zkrácený název, `564959,10` modul |
| `930,0` | Všechna makra (30 966) | `12678,0` název, `12679,0` zdrojový kód, `12680,0` popis, `12681,0` technický popis |
| `14286,10` | Nápověda k makrojazyku (2 540) | `68466,10` název hesla, `68468,10` popis |

Další systémové řezy leží v rozsahu `900,0`–`954,0` (jiné s `u` = 0 do čísla 2500 neexistují), názvy jsou v `904,0`. Zatím nečtené, ale relevantní: `925`/`926`/`945`/`946`/`949` spouštění maker (objekt, atribut, záznam, údaj, formulář), `932`/`934` nadřízené/podřízené třídy, `937`/`938` přístup uživatele na atributy/třídy, `950`/`951` hlavní nabídka, `953`/`954` filtry.

### Ověřený postup od názvu k datům

1. Najít řez podle názvu v `904,0`. Např. „Osoby“ = `3687,10` (odpovídá 36 řezů, výběr je na modelu), „Faktury vydané“ = `12616,10`.
2. Načíst názvy údajů řezu z `906,0` a parametry z `281098,10`.
3. Otevřít řez s filtrem a řazením, číst po záznamech.

Řezy otevření načítají celé; do zhruba 190 tisíc záznamů to trvá jednotky sekund.

## 5. Formuláře a DFM

- Rozložení formuláře je binární Delphi DFM (`TPF0`). Kořenový objekt formuláře je `F<ic>_<u>: TFDyna`, tiskové sestavy mají `TFPrinter` (QuickReport).
- Prvky odkazují na objekty QI přes `ic,u` (např. `ButtonSetting.StartedPF = '6282490,10'`, názvy prvků `eiv_262514_10`).
- Jeden formulář má víc vzhledů. Vazba formulář → vzhled je vazební třída `127,0`; existuje i „Odvození varianty“ (`37937575,10`) a „Redefinice konstrukčního prvku v odvozené variantě“ (`37937576,10`).
- V makrojazyce není funkce na převod DFM, proto vznikl `probe/dfm.py`: bezztrátový převod binární ↔ textová podoba. Zpětný převod vyšel **bajtově přesně u 15 521 z 15 522** rozložení z vývojového serveru (zbylý záznam obsahuje jen text `nil`). Kde binární podoba používá jiné kódování, než by zvolil zapisovač Delphi, nese textová hodnota značku `!x` (popis v hlavičce souboru).

### Konstrukční prvky (nutné, aby formulář fungoval)

Ověřeno 1. 12. 2026 na formulářích „Drůbež“, které model navrhl přes MCP a klient je neotevřel. Vzhled (`126,0`) potřebuje v databázi konstrukční prvky:

- **Prvek** = záznam vazební třídy `189233,10` (vzhled `126,0` → typ prvku `34478,10`), čte se řezem `194882,10`. Typy prvků jsou v řezu `14649,10` (údaj `36512,10` = Delphi třída: `TFDyna` = `36603,10`, `TExDBGrid` = `36647,10` …).
- **Kořen** je prvek typu `TFDyna`; v DFM je jeho id ve vlastnosti `RootElementID` (všech 2 769 formulářů na dev serveru ji má, tiskové sestavy `TFPrinter` ne).
- **Viditelné komponenty** se v DFM jmenují `eiv_<ic>_<u>` podle svého prvku. Datové komponenty (`TAppDataSet`, `TDataSource`, `TDSMemVars`) a tiskové (`TQR…`) prvky nemají.
- **Včlenění** prvku pod prvek nadřazené komponenty je vazba `189234,10`, v `194882,10` připojená jako `194893,10` s pořadím `210332,10`. Řez `210306,10` (hlavní třída `189234,10`) vkládání nedovolí („Insert is not allowed on main dataset class“); včlenění se zakládá nastavením `194893,10.ic_a`/`.u_a` a `210332,10` u záznamu podřízeného prvku v `194882,10`.
- Sloupce tabulky (`Columns` / `FieldName`) vlastní prvky nemají.
- Vazby formulář → vzhled bez ohledu na účet ukazuje řez `653648,10`; `916,0` ukazuje jen část (u Drůbeže 1 ze 7).

MCP to od verze 0.1.5 hlídá: `qi_add_form_element` zakládá prvky, `qi_save_layout` odmítne DFM formuláře, které prvkům neodpovídá, a `qi_describe_form` vypisuje prvky každého vzhledu. Kontrola prošla na 148 ze 150 náhodných skutečných formulářů; dva zbylé jsou cizí a v databázi nekonzistentní (starý editor maker bez `eiv_` jména, odkazy na neexistující prvky).

### Makra datových řezů (NOMACROS)

Ověřeno 1. 12. 2026: eConnect otevírá datové řezy s parametrem `NOMACROS = 1`, takže makra navázaná na řez (`945,0` makra záznamu, `946,0` makra údaje …) se při zápisu **nespouštějí**. Formulář vložený do `928,0` pak nedostane to, co mu v klientovi doplní systémové makro „(0) Napojení nové programové funkce“ (`16061,10`, po uložení): kořenovou vazbu `110,0` na řez `900,0`, zařazení do stromu programových funkcí (`112,0` pod `825855,10`), základní profil (`2126,0` → `2500,0`) a spřaženou tiskovou sestavu (`286039,10`). Klient pak hlásí `SQLParse: Right side of "=" operator expected` u řezu `6312997,10`.

- MCP od verze 0.1.6 nastavuje `NOMACROS = 0` (vypnutí `QI_RUN_MACROS=0`). Ověřeno testovacím formulářem: makra založila vše výše a při smazání vše uklidila.
- Při zapnutých makrech si transakci řídí makra (`734179,10` „Zahájení transakce podmíněné Insertem“ ji otevře, makro po uložení potvrdí); vlastní `StartTran` MCP proto neotevírá, jinak „Transaction is already started“.
- Pomocná makra s `AppServer.InsertDBRecord` aplikační logiku obcházejí. Formuláře „Drůbež“ takto vznikly nekonzistentní; opraveny makrem `3113198,11241` („MCP - doplnění napojení formuláře“) podle systémových maker a vložením spřažených tiskových sestav přes `286039,10`.

## 6. Prostředí

- Mac s Apple Silicon, Wine 11 (`wine-stable` z tapu `gcenx/wine`; oficiální cask je od 1. 9. 2026 zakázaný), prefix `~/.wine-qi`, překladač `x86_64-w64-mingw32-gcc` (`brew install mingw-w64`). U `/Applications/Wine Stable.app` bylo nutné odstranit karanténní příznak.
- Spouštět s `WINEPREFIX=$HOME/.wine-qi WINEARCH=win64 WINEDEBUG=-all MVK_CONFIG_LOG_LEVEL=0 WINEDLLOVERRIDES="mscoree,mshtml="` a pracovním adresářem `EConnect_pack/`. Cesty pro Wine jako `Z:/Users/…`.
- Knihovny eConnectu 117.2.9.0 + OpenSSL jsou ve `vendor/econnect/` (kvůli sestavení vydání). `Client.exe` a `Client.ini` (obsahuje přihlašovací údaje k FTP) v repozitáři nejsou; lokálně jsou v `EConnect_pack/`.
- Vývojový aplikační server je dostupný jen z firemní sítě Adapticy, port 42444 (verze 117.29). Na portu 33444 běží jiný server (117.2). Přihlašovací údaje se předávají proměnnými `QI_USER` a `QI_PASS`; v repozitáři nejsou.
- Pro zákazníky se počítá s během na Windows vedle aplikačního serveru.

## 7. Nástroje v `probe/`

Sestavení: `x86_64-w64-mingw32-gcc -O1 -municode -o X.exe X.c` (`dump.c` a `put.c` bez `-municode`).

| Soubor | K čemu |
|---|---|
| `probe.c` | první test: načtení DLL, verze, přihlášení, výpis řezu |
| `query.c` + `q.sh` | čtení řezu; proměnné `QI_FILTER`, `QI_ORDERBY`, `QI_PARAMS` (`a=b\|c=d`), `QI_FIELDS` (`a;b`), `QI_MAX`, `QI_WIDTH`, `QI_FIELDLIST` |
| `qi.py` | `show <DSID>` vypíše záznamy s názvy údajů, `fields <DSID>` seznam údajů |
| `scan.c` | zjistí, která DSID v rozsahu existují (`DSOpenEmpty` + seznam údajů) |
| `dump.c` | uloží jeden údaj všech záznamů jako bajty do souborů `<ic>_<u>.bin` |
| `put.c` | hlídaný zápis bajtů do jednoho údaje jednoho záznamu, vypíše úplnou chybu serveru |
| `eval.c` | `DSEvalExpr` nad otevřeným řezem |
| `dfm.py` | převod DFM `totext` / `tobin` / `roundtrip <adresář>` |

## 8. Co se nepovedlo a co není ověřené

- **Zápis:** vlastní záznamy uživatelé přes MCP úspěšně zakládali a měnili (1. 12. 2026); systematicky otestovaný je jen binární zápis v transakci, která se vždy vrací (`server/tests/test_binary_write.py`). Původní poznámka z průzkumu: zápis do cizího záznamu neprošel. Jediný pokus (změna titulku ve vzhledu `6565398,10` formuláře Osoby) server odmítl, protože záznam vznikl v databázi 10. Nalezení záznamu, `DSEdit` i nastavení hodnoty prošly, odmítl až `DSPost`. Vzhled zůstal beze změny (ověřeno porovnáním se zálohou).
- **Vlastní varianta cizího formuláře:** nevíme, jak se zakládá. V datech jsou stopy obou možností: nový vzhled (`126,0` + vazba `127,0`) u téhož formuláře i kopie celé programové funkce.
- **Výčtové hodnoty** v datech (např. „Stav dokladu = 1“) se zatím nepřekládají na text; chybí propojení údaje řezu na atribut třídy.
- **Globální konstanty makrojazyka** (`Login`, `User`) přes eConnect přímo nejdou; účet se dohledává v `909,0`. Makro přes `CallMacroAS` nebylo zkoušeno.
- **Navázání maker na události** a hlavní nabídka nebyly čteny.

## 9. Otevřené otázky pro Adapticu

1. Co přesně je „kopie“ cizího formuláře: nový vzhled téhož formuláře, nebo kopie celé programové funkce včetně vazeb na řezy?
2. Existuje funkce nebo makro klienta pro kopii formuláře / uložení varianty, které lze zavolat přes `CallMacroAS`?
3. Jeden typický vývojářský úkol od začátku do konce (např. nový atribut → do řezu → na formulář) jako test porozumění.
4. Co QI vyžaduje od nově navrženého DFM, aby ho klient otevřel (`RootElementID`, `DFMVer`, pojmenování prvků, vazby na řezy)?

## 10. MCP server (`server/`)

Hotový a otestovaný na Macu proti vývojovému serveru; podrobnosti a seznam nástrojů v `server/README.md`.

- Lokální MCP server pro Claude Desktop (stdio), Python + oficiální SDK. Jeden trvale běžící pracovní proces `qi-bridge.exe` (C) drží jediné spojení eConnectu; na Macu běží pod Wine, na Windows nativně.
- 21 nástrojů: hledání a popis tříd, řezů (včetně parametrů a výčtů) a formulářů, čtení dat z libovolného řezu, vzhledy formulářů jako text DFM (čtení i uložení), makra (hledání, čtení, uložení, spuštění), nápověda k makrojazyku, vložení / úprava / smazání záznamu.
- Chyby serveru jdou do výsledku nástroje celé, s výpisem provedených kroků a úklidu (`DSCancel`, `RollbackTran`).
- Údaje s hesly (`645,0` a všechny s názvem začínajícím „Heslo“) se nevracejí ani nezapisují.
- Konfigurace proměnnými prostředí (`QI_SERVER`, `QI_PORT`, `QI_USER`, `QI_PASS`); `--setup` je průvodce, který ověří přihlášení a zapíše záznam do konfigurace Claude Desktop.
- Testy: `server/tests/mcp_e2e.py` (29 kontrol přes skutečný MCP protokol), `test_setup.py`, `test_platform.py`.
- **Neověřeno:** úspěšná cesta všech zápisových nástrojů (na vývojovém serveru se nic nezakládalo ani neměnilo) a nativní běh na Windows proti aplikačnímu serveru.

### Vydání pro Windows

Workflow `.github/workflows/release-windows.yml` po pushnutí tagu `v*` sestaví na Windows `qi-mcp.exe`, přibalí knihovny z `vendor/econnect/` (EConnect 117.29), `setup.bat` a návod a zveřejní zip jako vydání. Součástí je kontrola bez QI serveru: načtení `EConnect.dll` na Windows a MCP handshake zabaleného exe. Pro jinou verzi QI je potřeba vyměnit obsah `vendor/econnect/`.

### Automatická aktualizace

Od verze 0.1.2 si zabalený `qi-mcp.exe` při startu na pozadí zkontroluje poslední vydání na GitHubu (`releases/latest`, bez přihlášení – repozitář proto musí být veřejný). Novější exe stáhne a vymění na místě (běžící exe přejmenuje na `.old`), změněné knihovny eConnectu připraví do `econnect.new` a nasadí je při dalším startu, než se načtou. Nová verze tedy platí po dalším spuštění Claude Desktop. Stav je vidět v `qi_session_info`; vypnutí `QI_AUTO_UPDATE=0`. Kód: `server/qi_mcp/updater.py`, test `server/tests/test_updater.py` a zkouška na Windows ve workflow.

## 11. Doporučené další kroky

1. Zkontrolovat a zapojit MCP server do Claude Desktop, vyzkoušet čtecí nástroje.
2. Vyjasnit otázky z kapitoly 9 a provést první skutečný zápis na záznamu vzniklém ve vlastní databázi.
3. Doplnit navázání maker na události, hierarchii tříd a překlad výčtů.
4. Pro zákazníky: běh na Windows u aplikačního serveru, vzdálený přístup (HTTP, přihlášení), volba DLL přes `EConnectProxy`.

Souvislost: starší MCP server přes SOAP a formuláře QI Mobile je v samostatném repozitáři `qimobile.mcp`. Tento projekt jde jinou cestou (eConnect, úroveň dat a metadat).
