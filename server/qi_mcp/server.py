"""MCP server (stdio) that lets a model work as a "virtual QI developer" through EConnect.

Tool descriptions and the server instructions are in Czech (the users are Czech QI
developers). Every application-server error is passed to the model verbatim.
"""
from __future__ import annotations

import atexit
import base64
import binascii
import json
import logging
import os
import sys
import threading
import traceback
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from . import credentials, dfm
from .bridge import Bridge, BridgeDied, QIError
from .qi import (QI, PASSWORD_FIELD, UsageError, WriteFailed, b64, dfm_from_binary, dfm_to_binary, element_problems,
                 key_filter, like, norm_id, params_text, sha256, side_filter)

log = logging.getLogger("qi_mcp")

INSTRUCTIONS = """\
Jsi „virtuální vývojář“ informačního systému QI (ERP od QI Group) a pracuješ s ním přes knihovnu EConnect
s oprávněními přihlášeného uživatele. Můžeš číst i měnit datový model, formuláře (vzhledy jako DFM text), makra
i data. Čtení je bezpečné; zápisy dělej jen tehdy, když o ně uživatel žádá, a vždy nejdřív ověř, co měníš.

## Více databází
Každá položka serveru v Claude Desktop (např. „qi“, „qi-11460“) je připojená k jedné databázi QI; nástroje mají
prefix podle názvu položky. Než začneš měnit, ověř přes qi_session_info, ke které databázi a v jakém režimu
(dev / readonly) nástroj pracuje. V režimu readonly zápisové nástroje odmítnou práci.

## Identifikátory
Každý objekt/záznam má klíč „ic,u“ (např. „3687,10“): u = číslo databáze (licence), ve které záznam vznikl,
ic = pořadové číslo přidělené serverem. Stejné ID mají systémové objekty ve všech instalacích QI.
Údaje (sloupce) se jmenují číselně, např. „611,0“; každý výsledek je vypisuje jako „Název [611,0]“.
Klíčové sloupce: ic,u (záznam hlavní třídy řezu); ic_a,u_a / ic_b,u_b (u vazebních tříd záznam strany A a B);
„<číslo údaje>.ic“ apod. jsou klíče připojených tabulek.

## Datové řezy
EConnect otevírá jen datové řezy (DSID = ic,u řezu), nikdy přímo třídy. Řez = sada propojených tříd tvořící
jeden pohled. Pro obchodní data si sám vyber vhodný řez (qi_search_slices, qi_describe_slice) – formuláře
NEJSOU cesta ke čtení dat, jsou to spravované objekty jako každá jiná tabulka.
Celý systém se popisuje sám těmito systémovými řezy (stejné DSID všude):
- 902,0 Třídy: 611,0 název, 652,0 popis, 615,0 násobnost vazeb, 2652,0 typ třídy, 613,0/614,0 název vazby
  ze strany A/B; vazební třídy mají ic_a/u_a a ic_b/u_b = třída A a B.
- 903,0 Atributy datové třídy: 623,0 název, 693,0 popis, 626,0 datový typ, 13378,0/13379,0 texty/hodnoty
  výčtu; ic_a,u_a = vlastnící třída.
- 904,0 Datové řezy: 625,0 název, 676,0 typ, 7987,0 poznámka.
- 905,0 Třídy datového řezu: ic_a,u_a = řez, ic_b,u_b = třída, 631,0 název třídy.
- 906,0 Atributy (údaje) datového řezu: klíč ic,u záznamu = číslo údaje v řezu; 634,0 název, 672,0 datový
  typ, 2649,0 popis, 11987771,10 zdrojová třída, 637,0/26161835,10 texty/hodnoty výčtu. Vyžaduje PARAMS
  2132692,9 a 2132694,9 (CubeDimIC/CubeDimU, hodnota libovolná) a filtr "11987765,10.ic" = <ic řezu>
  and "11987765,10.u" = <u řezu>.
- 281098,10 Datový řez – parametry: klíč ic,u = jméno parametru do PARAMS, ic_a,u_a = řez, 281108,10 název,
  281109,10 popis. Když řez nejde otevřít kvůli chybějícím parametrům, najdeš je tady (qi_describe_slice).
- 907,0 Programové funkce (formuláře, sestavy, makra, hlášení…): 636,0 název, 694,0 popis.
- 928,0 Formuláře: 2631,0 název, 2634,0 popis, 8057,0 technický popis, 8058,0 zkratka, 564959,10 modul.
- 910,0 Datové řezy programové funkce: ic_a,u_a = řez, ic_b,u_b = formulář/programová funkce.
- 915,0 Konfigurace formulářů (vzhledy): 684,0 název, 683,0 typ, 685,0 binární Delphi DFM. Hlavní třída 126,0,
  s formulářem je spojená vazbou 127,0. Jeden formulář má více vzhledů (variant).
- 916,0 Vzhledy formuláře pro účet: PARAMS 1315275,10 / 1315277,10 = ic / u přihlášeného účtu (909,0);
  ic_a,u_a = formulář, ic_b,u_b = vzhled (915,0), 687,0 název vzhledu.
- 909,0 Uživatelé IS – účty: 644,0 přihlašovací jméno. Údaj 645,0 (heslo) tento server nikdy nevrací ani
  nezapisuje; ani jiné údaje s názvem „Heslo…“ se nevracejí (zobrazí se <skryto>).
- 930,0 Všechna makra: 12678,0 název, 12679,0 zdrojový kód, 12680,0 popis, 12681,0 technický popis.
- 14286,10 Nápověda k makrojazyku (68466,10 název, 68468,10 popis).
- Další systémové řezy 900–954 (názvy v 904,0): např. 925/926/945/946/949 makra na událostech objektu/atributu/
  záznamu/údaje/formuláře, 932/934 nadtřídy/podtřídy, 937/938 přístupová práva, 950/951 hlavní menu.

## Formuláře a konstrukční prvky (DŮLEŽITÉ při návrhu formuláře)
Vzhled formuláře (915,0) nestačí uložit jako DFM – klient formulář sestavuje z KONSTRUKČNÍCH PRVKŮ. Každá
viditelná komponenta má v databázi záznam (třída 189233,10, řez 194882,10: ic_a = vzhled, ic_b = typ prvku podle
Delphi třídy) a komponenty jsou do sebe včleněné stejně jako v DFM. Bez nich se formulář v klientovi neotevře.
Pravidla (platí pro všechny formuláře TFDyna; tiskové sestavy TFPrinter prvky nemají):
- kořenový prvek typu TFDyna; jeho id je v DFM vlastnost RootElementID = '<ic,u>' (hned za OldCreateOrder),
- každá viditelná komponenta (TExDBGrid, TExDBEditWithComment, TExLabel, TExUnionButton, TExPanel,
  TExPageControl, TExTabSheet …) se jmenuje eiv_<ic>_<u> podle svého prvku a prvek je včleněn pod prvek
  nadřazené komponenty (u komponent přímo na formuláři pod kořen),
- datové komponenty TAppDataSet, TDataSource, TDSMemVars prvky nemají a jmenují se libovolně (DataSet1 …);
  TAppDataSet má DSID = řez a DSPF = id vazby formulář–řez v 910,0.
Nový formulář: vlož ho do 928,0 (název 2631,0, zkratka 8058,0, zodpovědná osoba 33606,10) – makra doplní
kořen 900,0, strom, profil a tisk; pak vazbu na datový řez přes 910,0 (ic_a = řez, ic_b = formulář) a vzhled.
Postup pro nový vzhled: qi_add_form_element(layout_id, "TFDyna") → RootElementID; pro každou viditelnou
komponentu qi_add_form_element(layout_id, třída, parent_element_id = prvek rodiče, order) → dfm_name; pak DFM
s těmito jmény ulož přes qi_save_layout. qi_save_layout vzhled bez správných prvků odmítne a vypíše, co chybí.
Stav prvků vzhledu ukáže qi_describe_form (layouts[].elements). Zakládej jen prvky, které DFM opravdu použije.

## Filtry (parametr filter)
SQL-like výraz nad názvy údajů v DVOJITÝCH uvozovkách: "611,0" like '%faktur%' (like nerozlišuje velikost
písmen), "625,0" = 'Osoby', "ic_a" = 3687 and "u_a" = 10, "11987765,10.ic" = 902, "569738,10" IN (2,3).
Holé ic bez uvozovek server odmítne. orderby např. "3754,10" ASC. params = mapa jméno→hodnota.

## Makra
Makrojazyk je Pascal-like: procedure(F: TForm); var … begin … end. Makra lze psát a upravovat (a volat z nich
jiná makra a vestavěné příkazy); nové vestavěné „makropříkazy“ vytvořit nelze. Před psaním kódu si ověř
třídy/metody v nápovědě (qi_search_macro_reference) a podívej se na podobná existující makra.
DSEvalExpr (qi_eval_expr) vyhodnocuje výrazy (1+1 → 2), ale globální konstanty makrojazyka Login, User,
UserLang přes něj vracejí prázdný řetězec – nespoléhej na to.

## Zápisy a vlastnictví
Nové třídy/atributy vznikají vložením záznamů do metadat (902,0/903,0 …); aplikační server pak sám vytvoří
DB struktury a změny jsou ihned vidět. u nových záznamů přidělí server.
Záznamy vzniklé v jiné databázi (jiné u, např. systémové objekty u=0 nebo objekty dodavatele) upravit NELZE –
server vrátí MessageID 12825,0 „Nemáte právo pracovat se záznamem, který vznikl v databázi s číslem licence …“.
To je očekávané chování, ne chyba: cizí objekty se přizpůsobují vytvořením kopie / vlastní varianty.
Každý zápis je jedna uzavřená jednotka; při chybě se provede DSCancel a RollbackTran, takže nic nezůstane
rozpracované.

## Makra datových řezů – konzistence (DŮLEŽITÉ)
Tento server otevírá řezy s NOMACROS=0, takže při zápisu běží makra navázaná na řez (před/po uložení,
před výmazem …) stejně jako v klientovi. Ta drží systém konzistentní: např. vložení formuláře do 928,0 samo
založí kořenovou vazbu na řez 900,0, zařazení do stromu programových funkcí, základní profil a spřaženou
tiskovou sestavu; vložení vazby formulář–řez do 910,0 ji synchronizuje pod kořen; smazání formuláře uklidí
vše navázané. Transakci si při tom řídí makra sama.
Proto:
- Zapisuj VŽDY přes datový řez, kterým to dělá klient (qi_insert_record / qi_update_record / qi_delete_record):
  formuláře 928,0, tiskové výstupy 929,0, vazby formulář–řez 910,0, makra 930,0, …
- NEOBCHÁZEJ logiku přímými serverovými voláními v pomocných makrech (AppServer.InsertDBRecord,
  SetDBAtrValue …) – ta žádná makra ani aplikační logiku nespustí a vzniknou nekonzistentní objekty
  (formulář bez kořene 900,0, bez stromu, s chybou SQLParse „Right side of "=" operator expected“ v klientovi).
  Přímá volání použij jen tam, kde to dělá i systém, a podle existujícího systémového makra (najdi ho přes
  qi_search_macros a řiď se jím).
- Povinné údaje a kontroly aplikační logiky hlásí server chybou (např. „Není vyplněn povinný údaj …“) –
  doplň údaj a zkus znovu, nehledej obchvat.
- Makra navázaná na řez najdeš v 945,0 (makra záznamu: ic_a = řez, ic_b = makro, 13591,0 typ události),
  946,0 (makra údaje), 925,0/926,0 (makra datového objektu/atributu).

## Chyby
Chyby aplikačního serveru dostáváš doslova a celé (včetně MessageID, Main message a Detail message) – nic
není zkracováno ani přeformulováno. Čti je pozorně, obvykle přesně říkají, co je špatně.

## Rozsah výsledků
Hodnoty se nikdy nezkracují. Výpisy dat jsou stránkované (limit/offset); když výsledek něco vynechá, řekne to
v poli notes a poradí, jak získat zbytek.
"""

from ._version import __version__  # noqa: E402
from . import updater  # noqa: E402

mcp = MCPServer(name="qi", title="QI – virtuální vývojář", instructions=INSTRUCTIONS, version=__version__)

_qi: QI | None = None
_qi_lock = threading.Lock()

# Configuration of this server entry (one entry in claude_desktop_config.json = one QI database).
#   QI_PROFILE  name of the entry (informative, set by --setup, e.g. "qi-11460")
#   QI_MODE     "dev" (default, writes allowed) | "readonly" (all writing tools refuse)
MODE = os.environ.get("QI_MODE", "dev").strip().lower() or "dev"
if MODE not in ("dev", "readonly"):
    MODE = "readonly"  # unknown value: fail safe
PROFILE = {"název": os.environ.get("QI_PROFILE", "qi"), "režim": MODE, "heslo": "zatím nenačteno"}


def get_qi() -> QI:
    global _qi
    with _qi_lock:
        if _qi is None:
            missing = [k for k in ("QI_SERVER", "QI_PORT", "QI_USER") if not os.environ.get(k)]
            if missing:
                raise UsageError("Server MCP není nakonfigurován – chybí proměnné prostředí: " + ", ".join(missing))
            try:
                password, source = credentials.resolve()
            except credentials.CredentialError as e:
                raise UsageError(f"Server MCP není nakonfigurován – {e}")
            PROFILE["heslo"] = source
            try:
                bridge = Bridge(
                    os.environ["QI_SERVER"], os.environ["QI_PORT"], os.environ["QI_USER"], password,
                    econnect_dir=os.environ.get("QI_ECONNECT_DIR"), wineprefix=os.environ.get("QI_WINEPREFIX"),
                )
            except ValueError as e:
                raise UsageError(f"Server MCP není správně nakonfigurován: {e}")
            _qi = QI(bridge)
        return _qi


# ------------------------------------------------------------ result helpers
def ok(data, *extra_text: str) -> CallToolResult:
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=1)
    content = [TextContent(type="text", text=text)]
    content += [TextContent(type="text", text=t) for t in extra_text]
    return CallToolResult(content=content)


def err(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


def qi_error_text(e: QIError) -> str:
    # The server text is appended exactly as received; nothing is cut or rephrased.
    return (f"Chyba aplikačního serveru QI (předáno beze změny).\n"
            f"Volání EConnect: {e.context}\nKód (GetLastErr): {e.code}\nText chyby:\n{e.text}")


def call(fn, retry: bool = True) -> CallToolResult:
    """Run a tool body and turn every failure into a complete, readable error result."""
    try:
        qi = get_qi()
        return qi.run(lambda: fn(qi), retry=retry)
    except UsageError as e:
        return err(str(e))
    except WriteFailed as e:
        return err(qi_error_text(e.err) +
                   "\n\nProvedené kroky před chybou: " + (", ".join(e.steps) or "žádné") +
                   "\nÚklid po chybě: " + (", ".join(e.cleanup) or "nebyl potřeba") +
                   "\nVýsledek: změna NEBYLA uložena.")
    except QIError as e:
        return err(qi_error_text(e))
    except BridgeDied as e:
        return err(f"Spojení s pracovním procesem EConnect (Wine) se přerušilo: {e}. "
                   "Proces bude při dalším volání znovu spuštěn a přihlášen. "
                   "Pokud šlo o zápis, ověř čtením, zda se provedl (při odpojení se otevřená transakce ruší).")
    except dfm.DfmError as e:
        return err(f"DFM text nelze převést na binární formát: {e}. Nic nebylo zapsáno.")
    except Exception as e:  # report unexpected failures in full instead of a generic message
        log.exception("tool failed")
        return err(f"Neočekávaná chyba MCP serveru: {type(e).__name__}: {e}\n{traceback.format_exc()}")


def call_write(fn) -> CallToolResult:
    """Run a writing tool body; refused without contacting QI when the entry is read-only."""
    if MODE == "readonly":
        return err(f"Server MCP „{PROFILE['název']}“ je nastaven jen pro čtení (QI_MODE=readonly) – "
                   "zápis nebyl proveden. Pro zápis použijte položku nastavenou pro vývojovou databázi.")
    return call(fn, retry=False)


RO = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
WRITE_IDEMPOTENT = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False)

IdArg = Annotated[str, Field(description="Klíč ve tvaru \"ic,u\", např. \"3687,10\".")]
Params = Annotated[dict[str, str] | None, Field(description="Parametry řezu (PARAMS) jméno→hodnota; jména viz qi_describe_slice.")]
Limit = Annotated[int, Field(ge=1, le=1000, description="Max. počet vrácených položek.")]


# ------------------------------------------------------------ session
@mcp.tool(annotations=RO, description=(
    "Informace o spojení: server, verze EConnect, přihlášený uživatel a ic,u jeho přihlašovacího účtu (909,0). "
    "Zároveň ověří, že spojení s QI funguje."))
def qi_session_info() -> CallToolResult:
    def body(qi: QI):
        return ok({
            "server": f"{qi.b.server}:{qi.b.port}",
            "profil": PROFILE["název"],
            "režim": PROFILE["režim"],
            "heslo_z": PROFILE["heslo"],
            "qi_mcp_version": __version__,
            "aktualizace": updater.status["state"],
            "econnect_version": qi.b.version,
            "user": qi.b.user,
            "login_account_id_909": qi.login_account(),
        })
    return call(body)


# ------------------------------------------------------------ classes
@mcp.tool(annotations=RO, description=(
    "Hledá třídy (tabulky) datového modelu v řezu 902,0 podle názvu (611,0), volitelně i popisu (652,0). "
    "Vrací ic,u třídy, název, popis, typ a násobnost vazby; vazební třídy mají i třídy stran A a B."))
def qi_search_classes(text: Annotated[str, Field(description="Hledaný text (část názvu), nerozlišuje velikost písmen.")],
                      search_description: bool = False, limit: Limit = 50, offset: int = 0) -> CallToolResult:
    def body(qi: QI):
        flt = like("611,0", text) + (" or " + like("652,0", text) if search_description else "")
        _, rows, total = qi.query("902,0", flt=flt, orderby='"611,0" ASC', start=offset, count=limit,
                                  fields=["ic", "u", "611,0", "652,0", "2652,0", "615,0", "ic_a", "u_a", "ic_b", "u_b"])
        out = []
        for r in rows:
            item = {"class_id": f"{r['ic']},{r['u']}", "name": r["611,0"], "description": r["652,0"],
                    "class_type [2652,0]": r["2652,0"], "multiplicity [615,0]": r["615,0"]}
            own = f"{r['ic']},{r['u']}"
            # Ordinary classes carry their own id (or 0) in ic_a/ic_b; relation classes point to A and B.
            if any(x not in (own, "0,0", ",") for x in (f"{r['ic_a']},{r['u_a']}", f"{r['ic_b']},{r['u_b']}")):
                item["class_a"] = f"{r['ic_a']},{r['u_a']}"
                item["class_b"] = f"{r['ic_b']},{r['u_b']}"
            out.append(item)
        res = {"total": total, "offset": offset, "classes": out}
        if offset + len(out) < total:
            res["next_offset"] = offset + len(out)
        return ok(res)
    return call(body)


@mcp.tool(annotations=RO, description=(
    "Popis třídy: její záznam v 902,0, všechny atributy (903,0: název, popis, datový typ, výčtové hodnoty), "
    "vazby na jiné třídy (vazební třídy, kde je stranou A nebo B) a datové řezy, které ji obsahují (905,0)."))
def qi_describe_class(class_id: IdArg, max_slices: Limit = 200) -> CallToolResult:
    def body(qi: QI):
        cid = norm_id(class_id, "class_id")
        meta902 = qi.slice_fields("902,0")
        _, rows, _ = qi.query("902,0", flt=key_filter(cid))
        if not rows:
            raise UsageError(f"Třída {cid} v 902,0 neexistuje.")
        cls = qi.format_row(rows[0], meta902, include_keys=True, include_rich=False, include_empty=False, decode_enums=True)
        # attributes
        _, attrs, _ = qi.query("903,0", flt=side_filter(cid, "a"), orderby='"623,0" ASC',
                               fields=["ic", "u", "623,0", "693,0", "626,0", "13378,0", "13379,0"])
        attributes = []
        for a in attrs:
            item = {"attribute_id": f"{a['ic']},{a['u']}", "name": a["623,0"], "data_type": qi.type_name(a["626,0"])}
            if a["693,0"]:
                item["description"] = a["693,0"]
            if a["13378,0"] or a["13379,0"]:
                item["enum_texts"], item["enum_values"] = a["13378,0"], a["13379,0"]
            attributes.append(item)
        # relations: relation classes having this class as side A or B
        flt = f"({side_filter(cid, 'a')}) or ({side_filter(cid, 'b')})"
        _, rels, _ = qi.query("902,0", flt=flt, fields=["ic", "u", "611,0", "613,0", "614,0", "615,0",
                                                       "ic_a", "u_a", "ic_b", "u_b"])
        other_ids = [f"{r['ic_a']},{r['u_a']}" for r in rels] + [f"{r['ic_b']},{r['u_b']}" for r in rels]
        r0 = rows[0]
        sides = (f"{r0.get('ic_a')},{r0.get('u_a')}", f"{r0.get('ic_b')},{r0.get('u_b')}")
        is_relation = any(x not in (cid, "0,0", ",", "None,None") for x in sides)
        if is_relation:
            other_ids += [f"{rows[0]['ic_a']},{rows[0]['u_a']}", f"{rows[0]['ic_b']},{rows[0]['u_b']}"]
        names = qi.single_value_names("902,0", other_ids, "611,0")
        relations = []
        for r in rels:
            a, b_ = f"{r['ic_a']},{r['u_a']}", f"{r['ic_b']},{r['u_b']}"
            relations.append({
                "relation_class_id": f"{r['ic']},{r['u']}", "relation_name": r["611,0"],
                "this_class_is_side": "A" if a == cid else "B",
                "class_a": f"{a} {names.get(a, '')}".strip(), "class_b": f"{b_} {names.get(b_, '')}".strip(),
                "name_from_a [613,0]": r["613,0"], "name_from_b [614,0]": r["614,0"], "multiplicity [615,0]": r["615,0"],
            })
        res = {"class": cls, "attributes": attributes, "relations": relations}
        if is_relation:
            a, b_ = f"{rows[0]['ic_a']},{rows[0]['u_a']}", f"{rows[0]['ic_b']},{rows[0]['u_b']}"
            res["this_is_relation_class"] = {"class_a": f"{a} {names.get(a, '')}".strip(),
                                             "class_b": f"{b_} {names.get(b_, '')}".strip()}
        _, sl, total = qi.query("905,0", flt=side_filter(cid, "b"), orderby='"26134724,10" ASC', count=max_slices,
                                fields=["ic_a", "u_a", "26134724,10", "653,0"])
        res["slices_using_class"] = {"total": total, "returned": len(sl), "slices": [
            {"slice_id": f"{s['ic_a']},{s['u_a']}", "name": s["26134724,10"], "role [653,0]": s["653,0"]} for s in sl]}
        if total > len(sl):
            res["slices_using_class"]["note"] = (f"Zobrazeno {len(sl)} z {total}; zvyš max_slices nebo použij qi_read_data "
                                                 f"na 905,0 s filtrem \"ic_b\" = {cid.split(',')[0]} and \"u_b\" = {cid.split(',')[1]}.")
        return ok(res)
    return call(body)


# ------------------------------------------------------------ slices
@mcp.tool(annotations=RO, description=(
    "Hledá datové řezy (904,0) podle názvu (625,0), volitelně i poznámky (7987,0). Datový řez je pohled "
    "(sada propojených tříd), přes který se čtou a zapisují data; DSID = ic,u řezu."))
def qi_search_slices(text: Annotated[str, Field(description="Hledaný text (část názvu).")],
                     search_note: bool = False, limit: Limit = 50, offset: int = 0) -> CallToolResult:
    def body(qi: QI):
        flt = like("625,0", text) + (" or " + like("7987,0", text) if search_note else "")
        _, rows, total = qi.query("904,0", flt=flt, orderby='"625,0" ASC', start=offset, count=limit,
                                  fields=["ic", "u", "625,0", "676,0", "7987,0"])
        type_map = (qi.slice_fields("904,0").get("676,0") or None)
        tm = type_map.enum_map() if type_map else None
        out = [{"slice_id": f"{r['ic']},{r['u']}", "name": r["625,0"],
                "type [676,0]": r["676,0"] + (f" ({tm[r['676,0']]})" if tm and r["676,0"] in tm else ""),
                **({"note": r["7987,0"]} if r["7987,0"] else {})} for r in rows]
        res = {"total": total, "offset": offset, "slices": out}
        if offset + len(out) < total:
            res["next_offset"] = offset + len(out)
        return ok(res)
    return call(body)


@mcp.tool(annotations=RO, description=(
    "Popis datového řezu: záznam v 904,0, třídy v řezu (905,0), všechny údaje s čísly, názvy, datovým typem, "
    "zdrojovou třídou a výčty (906,0), parametry řezu (281098,10) a formuláře, které řez používají (910,0). "
    "Použij před čtením/zápisem dat, abys znal čísla údajů."))
def qi_describe_slice(slice_id: IdArg,
                      include_field_descriptions: Annotated[bool, Field(description="Přidat i popisy údajů (2649,0) – delší výstup.")] = False
                      ) -> CallToolResult:
    def body(qi: QI):
        sid = norm_id(slice_id, "slice_id")
        _, rows, _ = qi.query("904,0", flt=key_filter(sid))
        if not rows:
            raise UsageError(f"Datový řez {sid} v 904,0 neexistuje.")
        sl = qi.format_row(rows[0], qi.slice_fields("904,0"), False, False, False, True)
        _, cls, _ = qi.query("905,0", flt=side_filter(sid, "a"), fields=["ic_b", "u_b", "631,0", "653,0"])
        fields = []
        for m in qi.slice_fields(sid).values():
            item = {"field": m.number, "name": m.name, "type": qi.type_name(m.type_code), "source_class": m.source_class}
            em = m.enum_map()
            if em:
                item["enum"] = ", ".join(f"{k}={v}" for k, v in em.items())
            elif m.enum_texts:
                item["enum_texts"], item["enum_values"] = ",".join(m.enum_texts), ",".join(m.enum_values)
            if include_field_descriptions and m.description:
                item["description"] = m.description
            fields.append(item)
        _, prm, _ = qi.query("281098,10", flt=side_filter(sid, "a"), fields=["ic", "u", "281108,10", "281109,10", "37922673,10"])
        _, forms, _ = qi.query("910,0", flt=side_filter(sid, "a"), fields=["ic_b", "u_b", "3776310,10"])
        res = {
            "slice": sl,
            "classes": [{"class_id": f"{c['ic_b']},{c['u_b']}", "name": c["631,0"], "role [653,0]": c["653,0"]} for c in cls],
            "fields": fields,
            "parameters": [{"param": f"{p['ic']},{p['u']}", "name": p["281108,10"], "description": p["281109,10"],
                            "type [37922673,10]": p["37922673,10"]} for p in prm],
            "used_by_forms": [{"form_id": f"{f['ic_b']},{f['u_b']}", "name": f["3776310,10"]} for f in forms],
            "notes": ["Kromě uvedených údajů má řez klíčové sloupce ic,u (ic_a.. u vazeb) a klíče připojených tabulek "
                      "„<údaj>.ic“ apod.; ty vrací qi_read_data s include_keys=true."]
                     + ([] if include_field_descriptions else ["Popisy údajů vynechány (include_field_descriptions=true)."]),
        }
        return ok(res)
    return call(body)


# ------------------------------------------------------------ data
@mcp.tool(annotations=RO, description=(
    "Čte data z libovolného datového řezu (i systémových metadat). Podporuje filter (SQL-like, názvy údajů v "
    "dvojitých uvozovkách), orderby, params, výběr údajů a stránkování. Výstup má u každé hodnoty název i číslo "
    "údaje; _id je klíč záznamu ic,u. Hodnoty se nezkracují; co je vynecháno, je uvedeno v notes."))
def qi_read_data(
    slice_id: IdArg,
    filter: Annotated[str | None, Field(description="FILTER, např. \"611,0\" like '%faktur%' and \"u\" = 10")] = None,
    orderby: Annotated[str | None, Field(description="ORDERBY, např. \"625,0\" ASC")] = None,
    params: Params = None,
    fields: Annotated[list[str] | None, Field(description="Jen tyto údaje (čísla, např. [\"611,0\",\"652,0\"]); pak se vrací i prázdné.")] = None,
    limit: Annotated[int, Field(ge=1, le=1000)] = 50,
    offset: Annotated[int, Field(ge=0)] = 0,
    include_keys: bool = False,
    include_rich_text: bool = False,
    include_empty: bool = False,
    decode_enums: Annotated[bool, Field(description="U výčtových údajů přidat klíč „… (význam)“ s textem hodnoty.")] = True,
) -> CallToolResult:
    def body(qi: QI):
        return ok(qi.read(slice_id, filter, orderby, params_text(params), fields, limit, offset,
                          include_keys, include_rich_text, include_empty, decode_enums))
    return call(body)


@mcp.tool(annotations=RO, description=(
    "Načte jeden záznam datového řezu podle klíče ic,u se všemi údaji (pojmenovanými) včetně klíčových sloupců."))
def qi_get_record(slice_id: IdArg, record_id: IdArg, params: Params = None,
                  include_rich_text: bool = False, include_empty: bool = False) -> CallToolResult:
    def body(qi: QI):
        rec = qi.get_record(slice_id, record_id, params_text(params), True, include_rich_text, include_empty, True)
        if rec is None:
            raise UsageError(f"Záznam {record_id} v datovém řezu {slice_id} neexistuje (nebo ho filtr/parametry vylučují).")
        return ok({"slice_id": norm_id(slice_id), "record": rec,
                   "notes": [] if include_empty else ["Prázdné hodnoty vynechány (include_empty=true)."]})
    return call(body)


@mcp.tool(annotations=RO, description=(
    "Načte binární údaj (datový typ 6, např. 685,0 vzhledu formuláře) jako base64 s velikostí a sha256. "
    "Pro vzhledy formulářů použij raději qi_get_layout (vrací čitelný DFM text)."))
def qi_get_binary_field(slice_id: IdArg, record_id: IdArg,
                        field: Annotated[str, Field(description="Číslo údaje, např. \"685,0\".")],
                        params: Params = None) -> CallToolResult:
    def body(qi: QI):
        data = qi.get_binary(slice_id, record_id, field, params_text(params))
        if data is None:
            raise UsageError(f"Záznam {record_id} v datovém řezu {slice_id} neexistuje.")
        return ok({"size_bytes": len(data), "sha256": sha256(data),
                   "is_delphi_dfm": data[:4] == b"TPF0", "base64": b64(data)})
    return call(body)


@mcp.tool(annotations=RO, description=(
    "Vyhodnotí výraz (DSEvalExpr) nad datovým řezem, volitelně na konkrétním záznamu. Pozn.: konstanty "
    "makrojazyka Login/User/UserLang tudy vracejí prázdno."))
def qi_eval_expr(slice_id: IdArg, expression: str, record_id: Annotated[str | None, Field(description="Volitelně ic,u záznamu.")] = None,
                 params: Params = None) -> CallToolResult:
    return call(lambda qi: ok({"result": qi.eval_expr(slice_id, expression, record_id, params_text(params))}))


# ------------------------------------------------------------ generic writes
def _decode_b64_map(m: dict[str, str] | None) -> dict[str, bytes]:
    out = {}
    for k, v in (m or {}).items():
        try:
            out[k] = base64.b64decode(v, validate=True)
        except binascii.Error as e:
            raise UsageError(f"binary_values[{k}] není platné base64: {e}")
    return out


Values = Annotated[dict[str, str] | None, Field(description="Mapa číslo údaje → textová hodnota, např. {\"611,0\": \"Nová třída\"}.")]
BinValues = Annotated[dict[str, str] | None, Field(description="Mapa číslo údaje → binární hodnota v base64 (datový typ 6).")]


@mcp.tool(annotations=WRITE, description=(
    "Vloží nový záznam do datového řezu (DSOpenEmpty → DSAppend → hodnoty → DSPost) jako jednu transakci; při "
    "chybě DSCancel + RollbackTran a chyba serveru se vrátí doslova. ic,u nového záznamu přidělí server a vrátí se. "
    "Tak se zakládají i třídy/atributy (záznam do 902,0/903,0) – server pak vytvoří DB struktury sám."))
def qi_insert_record(slice_id: IdArg, values: Values = None, binary_values: BinValues = None,
                     params: Params = None) -> CallToolResult:
    def body(qi: QI):
        if not values and not binary_values:
            raise UsageError("Zadej alespoň jednu hodnotu (values nebo binary_values).")
        return ok({"result": "Záznam vložen a transakce potvrzena.",
                   **qi.write(slice_id, "insert", None, values, _decode_b64_map(binary_values), params_text(params))})
    return call_write(body)


@mcp.tool(annotations=WRITE_IDEMPOTENT, description=(
    "Změní údaje existujícího záznamu (DSGotoRow → DSEdit → hodnoty → DSPost) jako jednu transakci; při chybě "
    "DSCancel + RollbackTran a doslovná chyba serveru. expected_values = volitelná pojistka: zápis proběhne jen když "
    "aktuální hodnoty souhlasí. Záznamy s cizím u (vzniklé v jiné databázi) server měnit nedovolí (MessageID 12825,0)."))
def qi_update_record(slice_id: IdArg, record_id: IdArg, values: Values = None, binary_values: BinValues = None,
                     expected_values: Annotated[dict[str, str] | None, Field(description="Očekávané současné hodnoty (pojistka).")] = None,
                     params: Params = None) -> CallToolResult:
    def body(qi: QI):
        if not values and not binary_values:
            raise UsageError("Zadej alespoň jednu hodnotu (values nebo binary_values).")
        return ok({"result": "Záznam uložen a transakce potvrzena.",
                   **qi.write(slice_id, "update", record_id, values, _decode_b64_map(binary_values),
                              params_text(params), expected=expected_values)})
    return call_write(body)


@mcp.tool(annotations=DESTRUCTIVE, description=(
    "Smaže záznam z datového řezu (DSGotoRow → DSDelete) jako jednu transakci; při chybě RollbackTran a doslovná "
    "chyba serveru. Nevratné – před smazáním si záznam přečti a ověř, že je to ten správný."))
def qi_delete_record(slice_id: IdArg, record_id: IdArg,
                     expected_values: Annotated[dict[str, str] | None, Field(description="Pojistka: smaže se jen když hodnoty souhlasí.")] = None,
                     params: Params = None) -> CallToolResult:
    def body(qi: QI):
        return ok({"result": "Záznam smazán a transakce potvrzena.",
                   **qi.write(slice_id, "delete", record_id, params=params_text(params), expected=expected_values)})
    return call_write(body)


# ------------------------------------------------------------ forms and layouts
@mcp.tool(annotations=RO, description=(
    "Hledá formuláře (928,0) podle názvu (2631,0) nebo zkratky (8058,0), volitelně i popisu. Formuláře jsou "
    "spravované objekty (vzhledy, makra, řezy) – ne cesta ke čtení obchodních dat."))
def qi_search_forms(text: str, search_description: bool = False, limit: Limit = 50, offset: int = 0) -> CallToolResult:
    def body(qi: QI):
        flt = f"{like('2631,0', text)} or {like('8058,0', text)}"
        if search_description:
            flt += f" or {like('2634,0', text)} or {like('8057,0', text)}"
        _, rows, total = qi.query("928,0", flt=flt, orderby='"2631,0" ASC', start=offset, count=limit,
                                  fields=["ic", "u", "2631,0", "8058,0", "2634,0", "564959,10"])
        out = [{"form_id": f"{r['ic']},{r['u']}", "name": r["2631,0"], "short_name": r["8058,0"],
                "module": r["564959,10"], **({"description": r["2634,0"]} if r["2634,0"] else {})} for r in rows]
        res = {"total": total, "offset": offset, "forms": out}
        if offset + len(out) < total:
            res["next_offset"] = offset + len(out)
        return ok(res)
    return call(body)


@mcp.tool(annotations=RO, description=(
    "Popis formuláře: záznam v 928,0, jeho datové řezy (910,0) a všechny vzhledy/varianty (vazba 127,0) s ID pro "
    "qi_get_layout a s jejich konstrukčními prvky (elements: id, typ, Delphi třída, jméno eiv_… v DFM, nadřazený prvek)."))
def qi_describe_form(form_id: IdArg) -> CallToolResult:
    def body(qi: QI):
        fid = norm_id(form_id, "form_id")
        _, rows, _ = qi.query("928,0", flt=key_filter(fid))
        if not rows:
            raise UsageError(f"Formulář {fid} v 928,0 neexistuje.")
        form = qi.format_row(rows[0], qi.slice_fields("928,0"), False, False, False, True)
        _, sl, _ = qi.query("910,0", flt=side_filter(fid, "b"), fields=["ic_a", "u_a", "658,0"])
        res = {"form": form,
               "slices": [{"slice_id": f"{s['ic_a']},{s['u_a']}", "name": s["658,0"]} for s in sl]}
        # 653648,10 lists every form -> layout link (class 127,0) regardless of the logged-in account
        # (916,0 shows only the links offered to that account).
        _, lay, _ = qi.query("653648,10", flt=side_filter(fid, "a"), fields=["ic", "u", "ic_b", "u_b", "653653,10", "653654,10"])
        res["layouts"] = []
        for l in lay:
            lid = f"{l['ic_b']},{l['u_b']}"
            els, _ = qi.layout_elements(lid)
            res["layouts"].append({"layout_id": lid, "name": l["653654,10"], "type": l["653653,10"],
                                   "link_record_127_0": f"{l['ic']},{l['u']}", "elements": els})
        return ok(res)
    return call(body)


@mcp.tool(annotations=RO, description=(
    "Vrátí vzhled formuláře (záznam 915,0, údaj 685,0) jako čitelný Delphi DFM text (object … end). Převod je "
    "bezeztrátový; značky !s/!u/!w/!a/!i… zachovávají přesné binární kódování – ponech je při úpravách. "
    "Vrací i sha256 binární podoby pro pojistku při ukládání."))
def qi_get_layout(layout_id: IdArg) -> CallToolResult:
    def body(qi: QI):
        got = qi.get_layout(layout_id)
        if got is None:
            raise UsageError(f"Vzhled {layout_id} v 915,0 neexistuje.")
        name, typ, data = got
        meta = {"layout_id": norm_id(layout_id), "name [684,0]": name, "type [683,0]": typ,
                "size_bytes": len(data), "sha256": sha256(data)}
        if data[:4] != b"TPF0":
            meta["note"] = "Údaj 685,0 neobsahuje binární DFM (TPF0); vracím base64."
            meta["base64"] = b64(data)
            return ok(meta)
        return ok(meta, dfm_from_binary(data))
    return call(body)


@mcp.tool(annotations=WRITE_IDEMPOTENT, description=(
    "Uloží vzhled formuláře z DFM textu: převede text na binární DFM a zapíše do 915,0/685,0 jako jednu "
    "transakci (při chybě DSCancel + RollbackTran, chyba serveru doslova). expected_sha256 (z qi_get_layout) "
    "zajistí, že nepřepíšeš mezitím změněný vzhled. Vzhledy s cizím u server měnit nedovolí (MessageID 12825,0). "
    "U formulářů (TFDyna) nejdřív ověří, že DFM odpovídá konstrukčním prvkům vzhledu (RootElementID, jména "
    "eiv_<ic>_<u>, včlenění) – jinak nic nezapíše a vypíše, co chybí (prvky zakládá qi_add_form_element)."))
def qi_save_layout(layout_id: IdArg, dfm_text: Annotated[str, Field(description="Kompletní DFM text vzhledu.")],
                   expected_sha256: Annotated[str | None, Field(description="sha256 aktuální binární podoby z qi_get_layout.")] = None,
                   skip_element_check: Annotated[bool, Field(description="Vypne kontrolu konstrukčních prvků. Nepoužívej, "
                                                             "pokud uživatel výslovně nechce uložit rozpracovaný vzhled.")] = False
                   ) -> CallToolResult:
    def body(qi: QI):
        lid = norm_id(layout_id, "layout_id")
        new = dfm_to_binary(dfm_text)  # DfmError -> reported, nothing written
        root, _ = dfm.parse_text(dfm_text)
        if root.cls == "TFDyna" and not skip_element_check:
            els, embeds = qi.layout_elements(lid)
            probs = element_problems(root, els, embeds, set(qi.element_types()), qi.element_exists)
            if probs:
                raise UsageError(
                    "Vzhled NEBYL uložen: DFM neodpovídá konstrukčním prvkům vzhledu, klient by formulář "
                    "neotevřel.\n- " + "\n- ".join(probs) + "\nChybějící prvky založ nástrojem qi_add_form_element "
                    "(kořen TFDyna → RootElementID, viditelné komponenty → jméno eiv_<ic>_<u>) a ulož znovu. Jde-li o starší "
                    "formulář, který takto fungoval už dřív, lze kontrolu vypnout parametrem skip_element_check. "
                    f"Stávající prvky vzhledu: {json.dumps(els, ensure_ascii=False)}")
        if expected_sha256:
            got = qi.get_layout(lid)
            if got is None:
                raise UsageError(f"Vzhled {lid} v 915,0 neexistuje.")
            if sha256(got[2]) != expected_sha256.lower():
                raise UsageError(f"Vzhled {lid} se od načtení změnil (sha256 {sha256(got[2])}) – nic nebylo zapsáno.")
        r = qi.write("915,0", "update", lid, binary_values={"685,0": new})
        return ok({"result": "Vzhled uložen a transakce potvrzena.", "size_bytes": len(new), "sha256": sha256(new), **r})
    return call_write(body)


@mcp.tool(annotations=WRITE, description=(
    "Založí konstrukční prvek vzhledu formuláře (194882,10) a včlení ho pod nadřazený prvek. Bez prvků se "
    "formulář v klientovi neotevře. component_class = Delphi třída komponenty z DFM (TFDyna pro kořen formuláře, "
    "TExDBGrid, TExDBEditWithComment, TExLabel, TExUnionButton, TExPanel, TExPageControl, TExTabSheet …). "
    "Kořen (TFDyna) se zakládá bez parent_element_id a jeho element_id patří do DFM jako RootElementID; ostatní "
    "prvky potřebují parent_element_id (prvek nadřazené komponenty, u komponent přímo na formuláři kořen) a do DFM "
    "se pojmenují podle vráceného dfm_name (eiv_<ic>_<u>). Datové komponenty (TAppDataSet, TDataSource, "
    "TDSMemVars) prvky nemají. Každý zápis je samostatná transakce."))
def qi_add_form_element(layout_id: IdArg,
                        component_class: Annotated[str, Field(description="Delphi třída komponenty, např. TFDyna nebo TExDBGrid.")],
                        parent_element_id: Annotated[str | None, Field(description="ic,u nadřazeného konstrukčního prvku (u kořene vynech).")] = None,
                        order: Annotated[int, Field(description="Pořadí mezi sourozenci (0, 1, …).")] = 0) -> CallToolResult:
    def body(qi: QI):
        return ok(qi.add_form_element(layout_id, component_class, parent_element_id, order))
    return call_write(body)


# ------------------------------------------------------------ macros
@mcp.tool(annotations=RO, description=(
    "Hledá makra (930,0) podle názvu (12678,0) a volitelně ve zdrojovém kódu (12679,0). U shod ve zdrojáku vrací "
    "čísla a celé řádky, kde se text vyskytuje; celý kód vrací qi_get_macro. Hledání ve zdrojácích prochází "
    "~31 000 maker a trvá kolem 15 s."))
def qi_search_macros(text: str, search_source: bool = True, limit: Limit = 30, offset: int = 0) -> CallToolResult:
    def body(qi: QI):
        flt = like("12678,0", text) + (" or " + like("12679,0", text) if search_source else "")
        _, rows, total = qi.query("930,0", flt=flt, orderby='"12678,0" ASC', start=offset, count=limit,
                                  fields=["ic", "u", "12678,0", "12680,0", "12679,0"])
        out, low = [], text.lower()
        for r in rows:
            item = {"macro_id": f"{r['ic']},{r['u']}", "name": r["12678,0"]}
            if r["12680,0"]:
                item["description"] = r["12680,0"]
            if search_source:
                hits = [f"{i}: {ln}" for i, ln in enumerate(r["12679,0"].replace("\r\n", "\n").split("\n"), 1)
                        if low in ln.lower()]
                if hits:
                    item["matching_source_lines"] = hits
            out.append(item)
        res = {"total": total, "offset": offset, "macros": out}
        if offset + len(out) < total:
            res["next_offset"] = offset + len(out)
        return ok(res)
    return call(body)


@mcp.tool(annotations=RO, description="Vrátí makro (930,0): název, popis, technický popis a celý zdrojový kód (bez zkracování).")
def qi_get_macro(macro_id: IdArg) -> CallToolResult:
    def body(qi: QI):
        mid = norm_id(macro_id, "macro_id")
        _, rows, _ = qi.query("930,0", flt=key_filter(mid))
        if not rows:
            raise UsageError(f"Makro {mid} v 930,0 neexistuje.")
        r = rows[0]
        meta = qi.format_row(r, qi.slice_fields("930,0"), False, False, False, True)
        meta = {k: v for k, v in meta.items() if "[12679,0]" not in k}
        return ok({"macro_id": mid, "name": r["12678,0"], "record": meta}, r["12679,0"])
    return call(body)


@mcp.tool(annotations=WRITE, description=(
    "Uloží makro do 930,0: s macro_id změní existující (zdroj 12679,0 a volitelně název/popisy), bez macro_id "
    "založí nové (DSAppend). Jedna transakce, při chybě DSCancel + RollbackTran a doslovná chyba serveru. "
    "Makra s cizím u měnit nelze – vytvoř vlastní kopii."))
def qi_save_macro(source: Annotated[str, Field(description="Kompletní zdrojový kód makra.")],
                  macro_id: Annotated[str | None, Field(description="ic,u existujícího makra; vynech pro nové.")] = None,
                  name: str | None = None, description: str | None = None,
                  technical_description: str | None = None,
                  expected_source: Annotated[str | None, Field(description="Pojistka: současný zdroj musí souhlasit.")] = None
                  ) -> CallToolResult:
    def body(qi: QI):
        vals = {"12679,0": source.replace("\r\n", "\n").replace("\n", "\r\n")}
        for f, v in (("12678,0", name), ("12680,0", description), ("12681,0", technical_description)):
            if v is not None:
                vals[f] = v
        if macro_id:
            exp = {"12679,0": expected_source.replace("\r\n", "\n").replace("\n", "\r\n")} if expected_source is not None else None
            r = qi.write("930,0", "update", macro_id, vals, expected=exp)
        else:
            if not name:
                raise UsageError("Nové makro potřebuje name.")
            r = qi.write("930,0", "insert", None, vals)
        return ok({"result": "Makro uloženo a transakce potvrzena.", **r})
    return call_write(body)


@mcp.tool(annotations=DESTRUCTIVE, description=(
    "Spustí makro na aplikačním serveru (CallMacroAS) s textovým parametrem a vrátí jeho návratovou hodnotu. "
    "Makro může měnit data – spouštěj jen když víš, co dělá."))
def qi_run_macro(macro_id: IdArg, param: str = "") -> CallToolResult:
    def body(qi: QI):
        result, truncated = qi.b.macro(norm_id(macro_id, "macro_id"), param)
        res = {"result": result}
        if truncated:
            res["note"] = "Návratová hodnota vyplnila celý buffer (8M znaků) a může být useknutá; makro se znovu nespouští."
        return ok(res)
    return call_write(body)


@mcp.tool(annotations=RO, description=(
    "Hledá v nápovědě k makrojazyku (14286,10, ~2 500 hesel: třídy, metody, funkce, např. "
    "„TExcelWorkBook.Close procedure“) podle názvu a volitelně popisu. Vrací celé popisy."))
def qi_search_macro_reference(text: str, search_description: bool = False, limit: Limit = 50, offset: int = 0) -> CallToolResult:
    def body(qi: QI):
        flt = like("68466,10", text) + (" or " + like("68468,10", text) if search_description else "")
        _, rows, total = qi.query("14286,10", flt=flt, orderby='"68466,10" ASC', start=offset, count=limit)
        meta = qi.slice_fields("14286,10")
        out = []
        for r in rows:
            item = {"id": f"{r['ic']},{r['u']}", "name": r["68466,10"], "description": r["68468,10"]}
            rest = qi.format_row(r, meta, False, False, False, True)
            item.update({k: v for k, v in rest.items() if k != "_id" and "[68466,10]" not in k and "[68468,10]" not in k})
            out.append(item)
        res = {"total": total, "offset": offset, "entries": out}
        if offset + len(out) < total:
            res["next_offset"] = offset + len(out)
        return ok(res)
    return call(body)


# ------------------------------------------------------------ entry point
def main():
    if "--setup" in sys.argv[1:]:
        from .setup import main as setup_main
        sys.exit(setup_main(sys.argv[1:]))
    # Log text is Czech; never let a console code page (e.g. cp852/cp1250 on Windows) break
    # logging. The MCP channel on stdin/stdout is wrapped as UTF-8 by the SDK itself.
    for stream in (sys.stderr, sys.stdout):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=os.environ.get("QI_LOG_LEVEL", "INFO"), stream=sys.stderr,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    from .bridge import app_dir
    # Staged EConnect update must be applied before the worker loads the DLLs.
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        try:
            updater.apply_staged(app_dir())
        except Exception as e:
            log.warning("applying the staged update failed: %s", e)
    log.info("qi-mcp %s", __version__)
    threading.Thread(target=updater.run_at_startup, args=(app_dir(),), daemon=True).start()
    # Start Wine and log in in the background so the first tool call is fast.
    def warm():
        try:
            qi = get_qi()
            qi.run(lambda: qi.login_account(), retry=True)
        except Exception as e:
            log.warning("initial connection failed (will retry on the first tool call): %s", e)
    threading.Thread(target=warm, daemon=True).start()
    atexit.register(lambda: _qi and _qi.b.close())
    mcp.run("stdio")


if __name__ == "__main__":
    main()
