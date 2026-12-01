# Makra datových řezů závislá na formuláři – analýza

Stav k 1. 12. 2026, vývojová databáze (QI 117.29). Úplný seznam maker je v [`data/makra-zavislost-na-formulari.csv`](data/makra-zavislost-na-formulari.csv) (oddělovač `;`, UTF-8).

## Proč na tom záleží

MCP od verze 0.1.6 otevírá datové řezy s `NOMACROS = 0`, takže při zápisu běží makra navázaná na řez jako v klientovi (viz `HANDOFF.md`, kapitola Makra datových řezů). eConnect ale **nemá formuláře**: `CurrentForm` a `F.FormByIndex(n)` vracejí `nil`. Makra, která z formuláře čtou data, proto:

- **spadnou**, když výsledek nekontrolují (chyba typu „Access violation“ / „Error in macro … on line …“), nebo
- **tiše přeskočí část logiky**, když mají ošetření `if … <> nil then` – data pak vzniknou jinak než v klientovi a nikdo se to nedozví.

## Jak analýza vznikla

- Vazby maker na řezy: `945,0` (makra záznamu, údaj `13591,0` = typ události) a `946,0` (makra údaje).
- Zdrojové kódy: `930,0`, údaj `12679,0`.
- Makro se počítá jako závislé na formuláři, když jeho kód obsahuje `CurrentForm`, `FormByIndex`, `OpenByForm`, `GetDataset`, `MainDataSet` nebo `ActiveForm`. Za „ošetřené“ se bere, když kód obsahuje porovnání `… <> nil`.
- Je to rozbor textu, ne spouštění. Ošetření může chránit jen část kódu a formulář se může předávat pod jiným jménem, takže zařazení do kategorie je odhad. Pro konkrétní makro je vždy potřeba přečíst kód.

## Výsledky

| | Počet maker |
|---|---|
| Navázaných maker záznamu (`945,0`) | 3 892 |
| Navázaných maker údaje (`946,0`) | 1 148 |
| **Závislých na formuláři nebo dialogu (v CSV)** | **1 970** |
| – spadne (bez ošetření) | 554, z toho 161 s `FormByIndex` |
| – přeskočí část logiky (s ošetřením) | 1 408, z toho 608 s `FormByIndex` |
| – dialog s uživatelem (`MsgBox`, `InputBox` …) | 8 |

### Jak makra používají `FormByIndex`

- **Index:** téměř vždy `FormByIndex(-1)`, tedy formulář, ze kterého byl aktuální otevřen (2 587 výskytů). `-2` 285×, `-3` 37×, ostatní ojediněle.
- **Co z formuláře čtou** (počet maker):

| Člen | Maker | Význam | Náhrada při práci přes MCP |
|---|---|---|---|
| `.MainDataSet` | ~430 | údaje aktuálního záznamu nadřízeného formuláře (typicky hlavička dokladu) | MCP ten záznam zná – je to nadřízený záznam, ke kterému zapisuje |
| `.PFID` | 229 | ze kterého formuláře se přišlo; makro podle toho větví | model zvolí, jakou cestu by šel uživatel v klientovi, a podle toho větev provede či vynechá |
| `.MemDataSet`, `.GetDataSet('…')` | ~95 | paměťové proměnné nebo jiný řez nadřízeného formuláře | nejtěžší; hodnoty je potřeba dohledat podle kódu |
| uloženo do proměnné | 607 | formulář se uloží a použije dál, často s `<> nil` | podle kódu |

Sloupec „porovnávaná PFID“ v CSV ukazuje, pro které formuláře makro větev provádí (např. `7195,0` = Formuláře).

## Návrh řešení v MCP

1. **`qi_slice_macros(slice_id)`** – před zápisem vypíše makra, která se u řezu spustí (událost, pořadí), a u každého tuto analýzu: spadne / přeskočí část, co čte z formuláře, porovnávaná PFID, příslušné řádky kódu.
2. **Pád makra** – chyba dojde k modelu celá (název makra, řádek). Model makro přečte (`qi_get_macro`) a rozhodne o dalším postupu.
3. **Ruční provedení logiky** – model vezme kód makra, odkazy na formulář nahradí konkrétními hodnotami (nadřízený záznam, PFID) a spustí ho jako jednorázové makro přes `CallMacroAS` (jedna transakce na serveru). Takto byla opravena napojení formulářů „Drůbež“ (makro `3113198,11241`).
4. **Přeskočené větve** – u ošetřených maker model posoudí, zda by se větev v klientovi provedla (podle PFID a toho, odkud uživatel pracuje), a pokud ano, provede ji ručně stejným způsobem.
5. **`run_macros` u zápisových nástrojů** – možnost vypnout makra pro jeden zápis, když se celá logika dělá ručně.

## Jak analýzu zopakovat

Data se čtou z řezů `945,0`, `946,0` a `930,0`; postup je popsaný výše. Skript vznikl ad hoc v konverzaci, do MCP se zabuduje jako součást `qi_slice_macros`.
