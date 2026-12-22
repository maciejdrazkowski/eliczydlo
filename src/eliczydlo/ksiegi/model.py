"""Typy wspólne ksiąg, przeliczanie kwot na grosze i okres obrotowy.

## Dlaczego kwota zapisu jest liczbą groszy, a nie napisem

W całym pozostałym programie kwoty leżą w bazie jako `TEXT` i wracają
przez `Decimal(str)`. Tabela `zapis` jest jedynym wyjątkiem, bo jest
jedynym miejscem, w którym kwotę musi zsumować SAM SQLITE: równość
Wn = Ma pilnuje także wyzwalacz, żeby ręczny SQL i kod dopisany za rok
też się o nią odbiły. Na `TEXT` tej sumy nie da się policzyć dokładnie
(`SUM(CAST(... AS REAL))` liczy zmiennoprzecinkowo), więc kolumna jest
`INTEGER` w groszach — pełne uzasadnienie w nagłówku migracji 0033.

`na_grosze` ODMAWIA zamiast zaokrąglać. To jest różnica wobec
`core.kwoty.formatuj_kwote`, która zaokrągla `ROUND_HALF_UP`, i różnica
zamierzona: zaokrąglenie kwoty pojedynczego zapisu potrafi rozbić
równość Wn = Ma, gdy jedna strona dekretu ma trzy miejsca po przecinku,
a druga dwa — a wtedy program musiałby albo odmówić zatwierdzenia
dekretu, który człowiek uważa za poprawny, albo dopisać grosz z
niewiadomego źródła. Miejsce na zaokrąglenie jest tam, gdzie kwota
POWSTAJE (podział faktury na pozycje dekretu), i wołający ma je zrobić
świadomie — nie tutaj, po cichu, tuż przed zapisem do księgi.
"""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal, get_args

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import db, dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja

#: Strona zapisu. Nie ma trzeciej — konto o saldzie dwustronnym jest
#: własnością KONTA, nie zapisu.
Strona = Literal["Wn", "Ma"]

RodzajKonta = Literal["bilansowe", "wynikowe", "pozabilansowe"]
TypSalda = Literal["Wn", "Ma", "dwustronne"]
StatusDekretu = Literal["roboczy", "zatwierdzony", "stornowany"]
StatusOkresu = Literal["otwarty", "zamkniety"]

#: Rodzaj dekretu (migracja 0035). Nie jest to „typ dokumentu" ani
#: kategoria operacji — jedyne, co ta wartość rozstrzyga, to po której
#: stronie granicy okresu stoi kwota w zestawieniu obrotów i sald.
#:
#: `bilans_otwarcia` jest dekretem, który wnosi salda startowe do
#: PIERWSZEGO okresu spółki. Datowany jest pierwszym dniem okresu, więc
#: bez tego oznaczenia wpadłby do OBROTÓW — a kapitał zakładowy nie jest
#: obrotem konta 800, tylko jego bilansem otwarcia. Dla drugiego i
#: każdego następnego okresu takiego dekretu nie ma i nie ma być: bilans
#: otwarcia przenosi się wtedy sam, jako netto ruchów sprzed granicy.
RodzajDekretu = Literal["zwykly", "bilans_otwarcia"]

#: Typ dowodu, na którym stoi dekret (UoR art. 20 ust. 2 i 3). Zbiór zgodny
#: z CHECK-iem migracji 0183; nowa wartość to nowa migracja, nie wpis tylko tutaj.
TypDowodu = Literal[
    "zewnetrzny_obcy",
    "zewnetrzny_wlasny",
    "wewnetrzny",
    "zbiorczy",
    "zastepczy",
    "rozliczeniowy",
    "korygujacy",
]
TYPY_DOWODU: tuple[str, ...] = get_args(TypDowodu)

#: Statusy dekretu, którego zapisy SĄ w księgach. Jedna definicja dla
#: wszystkich odczytów (`ksiega_glowna`, `obroty_salda`), bo rozjazd
#: między nimi znaczyłby, że księga główna i zestawienie obrotów i sald
#: pokazują dwa różne stany tej samej księgi — a wtedy kontrola
#: Wn = Ma przestaje cokolwiek dowodzić.
#:
#: `roboczy` jest POZA księgami świadomie: dekret roboczy wolno mieć
#: niezbilansowany, więc doliczenie go rozbiłoby równość obrotów bez
#: żadnego błędu w księgach. `stornowany` jest W księgach, i to jest
# sedno storna czerwonego: zapisy dekretu pierwotnego
#: zostają, a storno dokłada do nich kwoty ujemne po tych samych
#: stronach — obroty SPADAJĄ do zera zamiast urosnąć dwukrotnie.
#: Pominięcie dekretów stornowanych dałoby ten sam wynik salda, ale
#: obroty zaniżone o kwotę storna i księgę główną bez śladu po korekcie.
STATUSY_W_KSIEGACH: tuple[str, ...] = ("zatwierdzony", "stornowany")

#: Podstawa nkup z limitu odpisu. Literał, bo to przepis, a nie wartość: sama kwota limitu
#: siedzi w rejestrze reguł, a ten napis tylko wskazuje, skąd bierze się korekta. Storno
#: dekretu odpisu zdejmuje po tej podstawie wyłącznie nkup z limitu, nie ręczne wpisy.
PODSTAWA_NKUP_LIMIT_ODPISU = (
    "art. 16 ust. 1 pkt 4 ustawy o CIT: odpis od samochodu osobowego w części przewyższającej "
    "limit z lit. a–c nie jest kosztem uzyskania przychodów"
)

#: Wynagrodzenie pracownika jest kosztem miesiąca należności tylko przy wypłacie w terminie (art. 15 ust. 4g), a
#: niewypłacone nie jest kosztem (art. 16 ust. 1 pkt 57, także zlecenie, dzieło i zarząd z art. 13 ustawy o PIT).
#: Literał przepisu, a nie wartość. Stoi w `ksiegi`, bo storno dekretu listy czyta ją z dziennika, a moduł
#: ksiąg nie importuje usług (księguje ją `uslugi.place`).
PODSTAWA_POZNEJ_WYPLATY = "art. 15 ust. 4g i art. 16 ust. 1 pkt 57 ustawy o CIT"

_STO = Decimal("100")


def na_grosze(kwota: Decimal) -> int:
    """Zamienia kwotę na liczbę groszy ze znakiem.

    ODMAWIA, gdy kwota ma dokładność drobniejszą niż grosz — nie
    zaokrągla. Znak zostaje: kwota ujemna to storno czerwone
    a nie błąd.
    """
    if not isinstance(kwota, Decimal):
        raise NieprawidloweDaneError(
            f"Kwota zapisu musi być typu Decimal, otrzymano {type(kwota).__name__}.", kod="kwota_poza_groszem"
        )
    pomnozona = kwota * _STO
    if pomnozona != pomnozona.to_integral_value():
        raise NieprawidloweDaneError(
            f"Kwota {kwota} jest drobniejsza niż grosz. Księga rachunkowa "
            "nie zna ułamka grosza, a zaokrąglenie w tym miejscu potrafi "
            "rozbić równość Wn = Ma. Zaokrąglij kwotę tam, gdzie powstaje "
            "(przy podziale dokumentu na pozycje dekretu), i podaj tu "
            "wartość z dokładnością do grosza.", kod="kwota_poza_groszem"
        )
    return int(pomnozona)


def z_groszy(grosze: int) -> Decimal:
    """Odwrotność `na_grosze`. Dokładna w obie strony — dzielenie
    `Decimal` przez 100 nie traci cyfr."""
    return Decimal(grosze) / _STO


def konto_syntetyczne(numer: str) -> str:
    """Numer konta syntetycznego, do którego należy ten numer.

    Cięcie na PIERWSZEJ kropce, nie na ostatniej: analityka bywa
    wielopoziomowa (`200.1122003017.2`), a należy do `200`, nie do
    `200.1122003017`.

    Funkcja stoi tutaj, a nie w module, który jej pierwszy potrzebował,
    bo potrzebują jej DWA odczyty — zestawienie obrotów i sald
    (zwijanie analityki) oraz sprawozdanie (mapowanie konta na pozycję)
    — a dwie kopie tej samej reguły cięcia rozjechałyby zestawienie ze
    sprawozdaniem po pierwszej analityce dwupoziomowej."""
    return numer.split(".", 1)[0]


#: Najdłuższy pierwszy okres po zmianie roku obrotowego: art. 8 ust. 3 CIT (dwadzieścia trzy miesiące).
MAKS_MIESIECY_PO_ZMIANIE_ROKU = 23


def dodaj_miesiace(dzien: date, miesiace: int) -> date:
    """Ta sama data `miesiace` miesięcy dalej; dzień obcinany do długości miesiąca (31.01 + 1 = 28.02)."""
    razem = dzien.month - 1 + miesiace
    rok, miesiac = dzien.year + razem // 12, razem % 12 + 1
    return date(rok, miesiac, min(dzien.day, calendar.monthrange(rok, miesiac)[1]))


def koniec_okresu_miesiecy(od: date, miesiace: int) -> date:
    """Ostatni dzień okresu trwającego `miesiace` miesięcy od `od` (włącznie)."""
    return dodaj_miesiace(od, miesiace) - timedelta(days=1)


def _rocznica(wzor: date, rok: int) -> date:
    """Dzień i miesiąc `wzor` w roku `rok`; 29.02 w roku bez takiego dnia daje 28.02."""
    return date(rok, wzor.month, min(wzor.day, calendar.monthrange(rok, wzor.month)[1]))


def poczatek_przyjetego_roku(od: date, poczatek_roku: date | None) -> date:
    """Początek przyjętego roku obrotowego, w którym leży `od`. `poczatek_roku` to dzień, od którego rok się
    zaczyna (`poczatek_roku_obrotowego` okresu); bez niego rok zaczyna się 1 stycznia."""
    wzor = poczatek_roku or date(od.year, 1, 1)
    poczatek = _rocznica(wzor, od.year)
    return poczatek if poczatek <= od else _rocznica(wzor, od.year - 1)


def nr_w_dzienniku_sql(alias: str) -> str:
    """Wyrażenie SQL: ciągła liczba porządkowa dekretu w dzienniku jego okresu, 1, 2, ...

    Liczy się po kolejności chronologicznej dziennika: data zaksięgowania, potem numer dekretu. Ten sam porządek
    ma eksport JPK_KR_PD (D_1), więc dziennik, eksport księgi i plik JPK nie rozjadą się. Liczy tylko dekrety
    w księgach, bez bilansu otwarcia (JPK też go pomija). Po podziale okresu przez likwidację zapisany `numer`
    dekretu zostaje, a każdy okres ma numery od 1 bez luk (UoR art. 14 ust. 2). Dekret, który nie wchodzi do
    dziennika (roboczy, bilans otwarcia), daje NULL."""
    statusy = ", ".join(f"'{status}'" for status in STATUSY_W_KSIEGACH)
    return (
        f"CASE WHEN {alias}.status IN ({statusy}) AND {alias}.rodzaj <> 'bilans_otwarcia' THEN ("
        f"SELECT COUNT(*) FROM dekret AS nr_k "
        f"WHERE nr_k.okres_id = {alias}.okres_id "
        f"AND nr_k.status IN ({statusy}) AND nr_k.rodzaj <> 'bilans_otwarcia' "
        f"AND (nr_k.data_zaksiegowania < {alias}.data_zaksiegowania "
        f"OR (nr_k.data_zaksiegowania = {alias}.data_zaksiegowania AND nr_k.numer <= {alias}.numer))) END"
    )


@dataclass(frozen=True)
class OkresObrotowy:
    id: int
    nazwa: str
    data_od: date
    data_do: date
    status: StatusOkresu
    #: Pierwszy okres po zmianie roku obrotowego: wolno dłuższy niż 12 miesięcy, najwyżej
    #: `MAKS_MIESIECY_PO_ZMIANIE_ROKU`. Stare wiersze: False.
    pierwszy_po_zmianie_roku: bool = False
    #: Początek przyjętego roku obrotowego. Od niego liczy się „drugą połowę roku” pierwszego okresu.
    #: None = 1 stycznia.
    poczatek_roku_obrotowego: date | None = None


def _ustaw_row_factory(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row


def _z_wiersza(wiersz: sqlite3.Row) -> OkresObrotowy:
    status: StatusOkresu = "zamkniety" if wiersz["status"] == "zamkniety" else "otwarty"
    return OkresObrotowy(
        id=int(wiersz["id"]),
        nazwa=str(wiersz["nazwa"]),
        data_od=date.fromisoformat(str(wiersz["data_od"])),
        data_do=date.fromisoformat(str(wiersz["data_do"])),
        status=status,
        pierwszy_po_zmianie_roku=wiersz["pierwszy_po_zmianie_roku"] == 1,
        poczatek_roku_obrotowego=(
            None
            if wiersz["poczatek_roku_obrotowego"] is None
            else date.fromisoformat(str(wiersz["poczatek_roku_obrotowego"]))
        ),
    )


def _dane_otwarcia_okresu(
    nazwa: str,
    data_od: date,
    data_do: date,
    podstawa: str | None,
    pierwszy_po_zmianie_roku: bool,
    poczatek_roku_obrotowego: date | None,
) -> dict[str, object]:
    """Dziennik otwarcia okresu. Podstawa okresu dłuższego niż 12 miesięcy zostaje w nim jako deklaracja człowieka."""
    dane: dict[str, object] = {
        "nazwa": nazwa,
        "data_od": data_od.isoformat(),
        "data_do": data_do.isoformat(),
        "dni": (data_do - data_od).days + 1,
    }
    if podstawa is not None:
        dane["podstawa_dluzszego_okresu"] = podstawa
    if pierwszy_po_zmianie_roku:
        dane["pierwszy_po_zmianie_roku"] = True
    if poczatek_roku_obrotowego is not None:
        dane["poczatek_roku_obrotowego"] = poczatek_roku_obrotowego.isoformat()
    return dane


def otworz_okres(
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    data_od: date,
    data_do: date,
    podstawa: str | None = None,
    pierwszy_po_zmianie_roku: bool = False,
    poczatek_roku_obrotowego: date | None = None,
) -> int:
    """Zakłada okres obrotowy jako PARĘ DAT.

    Nic tu nie zakłada dwunastu miesięcy — pierwszy okres spółki
    rozpoczętej w drugiej połowie roku kalendarzowego wolno połączyć z
    rokiem następnym i taki okres ma przejść bez oporu. Nachodzenie na
    istniejący okres odrzuca wyzwalacz `trg_okres_obrotowy_nakladanie_
    insert` (migracja 0033).
    """
    if data_do < data_od:
        raise ValueError(
            f"Okres obrotowy „{nazwa}” kończy się ({data_do}) przed swoim "
            f"początkiem ({data_od})."
        )
    if pierwszy_po_zmianie_roku:
        najkrocej = koniec_okresu_miesiecy(data_od, 12)
        najdluzej = koniec_okresu_miesiecy(data_od, MAKS_MIESIECY_PO_ZMIANIE_ROKU)
        if not najkrocej < data_do <= najdluzej:
            raise KsiegiError(
                f"Pierwszy okres po zmianie roku obrotowego ma być dłuższy niż dwanaście miesięcy "
                f"i trwać najwyżej {MAKS_MIESIECY_PO_ZMIANIE_ROKU} miesięcy (art. 3 ust. 1 pkt 9 UoR, "
                f"art. 8 ust. 3 CIT). Okres „{nazwa}” kończy się {data_do}, a najpóźniej może {najdluzej}.",
                kod="ksiegi.okres_po_zmianie_dlugosc",
            )
    if poczatek_roku_obrotowego is not None and poczatek_roku_obrotowego > data_od:
        raise KsiegiError(
            f"Przyjęty rok obrotowy nie może zaczynać się ({poczatek_roku_obrotowego}) po początku "
            f"okresu „{nazwa}” ({data_od}).",
            kod="ksiegi.okres_poczatek_roku_po_okresie",
        )
    with transakcja(conn):
        _wymagaj_bez_nakladania_i_wolnej_nazwy(conn, nazwa=nazwa, data_od=data_od, data_do=data_do)
        _wymagaj_przed_okresami_zamknietymi_i_bo(conn, nazwa=nazwa, data_od=data_od)
        cur = conn.execute(
            """
            INSERT INTO okres_obrotowy (
                nazwa, data_od, data_do, status, pierwszy_po_zmianie_roku, poczatek_roku_obrotowego
            ) VALUES (?, ?, ?, 'otwarty', ?, ?)
            """,
            (
                nazwa,
                data_od.isoformat(),
                data_do.isoformat(),
                1 if pierwszy_po_zmianie_roku else 0,
                None if poczatek_roku_obrotowego is None else poczatek_roku_obrotowego.isoformat(),
            ),
        )
        okres_id = db.wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="otwarcie_okresu_obrotowego",
            encja="okres_obrotowy",
            encja_id=okres_id,
            dane_po=_dane_otwarcia_okresu(
                nazwa, data_od, data_do, podstawa, pierwszy_po_zmianie_roku, poczatek_roku_obrotowego
            ),
        )
    return okres_id


def _wymagaj_bez_nakladania_i_wolnej_nazwy(
    conn: sqlite3.Connection, *, nazwa: str, data_od: date, data_do: date
) -> None:
    """Okres nie nachodzi na istniejący (dwa bilanse za ten sam dzień) i nazwa jest wolna.
    Sprawdzane przed INSERT: wyzwalacz i UNIQUE zwróciłyby surowy `sqlite3.IntegrityError`,
    a strona nie pokazuje go jako odmowy (web/formaty.py, ODMOWY_DOMENOWE)."""
    nachodzace = okresy_nachodzace(conn, data_od, data_do)
    if nachodzace:
        n = nachodzace[0]
        raise KsiegiError(
            f"Okres „{nazwa}” ({data_od.isoformat()}–{data_do.isoformat()}) nachodzi na okres „{n.nazwa}” "
            f"({n.data_od.isoformat()}–{n.data_do.isoformat()}). Dwa okresy obowiązujące tego samego dnia "
            "dają dwa bilanse za ten sam dzień; popraw daty.",
            kod="ksiegi.okres_nachodzi",
        )
    if conn.execute("SELECT 1 FROM okres_obrotowy WHERE nazwa = ?", (nazwa,)).fetchone() is not None:
        raise KsiegiError(
            f"Okres o nazwie „{nazwa}” już istnieje. Nazwy okresów są unikalne; podaj inną.",
            kod="ksiegi.okres_nazwa_zajeta",
        )


def _wymagaj_przed_okresami_zamknietymi_i_bo(
    conn: sqlite3.Connection, *, nazwa: str, data_od: date
) -> None:
    """Nowy okres nie leży przed okresem zamkniętym (jego saldo jest już zapieczętowane)
    ani przed okresem z czynnym bilansem otwarcia (jego BO już niesie salda startu).
    Okres wcześniejszy zaczyna się przed tymi granicami, więc `data_od` wypada przed nimi."""
    zamkniety = conn.execute(
        "SELECT nazwa FROM okres_obrotowy WHERE status = 'zamkniety' AND data_od > ? "
        "ORDER BY data_od LIMIT 1",
        (data_od.isoformat(),),
    ).fetchone()
    if zamkniety is not None:
        raise KsiegiError(
            f"Okres „{nazwa}” zaczynałby się przed zamkniętym okresem „{zamkniety[0]}”. "
            "Dekret wpisany w okresie wcześniejszym zmieniłby salda, które zamknięcie "
            "już zapieczętowało.", kod="ksiegi.okres_przed_zamknietym"
        )
    # Ten sam warunek „czynnego” dekretu co `bilans_otwarcia.dekret_otwarcia` (nie importuję go:
    # ten moduł importuje ten).
    z_bilansem = conn.execute(
        """
        SELECT o.nazwa FROM okres_obrotowy AS o
         WHERE o.data_od > ?
           AND EXISTS (
                SELECT 1 FROM dekret AS d
                 WHERE d.okres_id = o.id
                   AND d.rodzaj = 'bilans_otwarcia'
                   AND d.storno_do_dekretu_id IS NULL
                   AND d.status IN ('roboczy', 'zatwierdzony'))
         ORDER BY o.data_od LIMIT 1
        """,
        (data_od.isoformat(),),
    ).fetchone()
    if z_bilansem is not None:
        raise KsiegiError(
            f"Okres „{nazwa}” zaczynałby się przed okresem „{z_bilansem[0]}”, który ma już "
            "bilans otwarcia. Bilans otwarcia niesie salda początku swojego okresu, więc okres "
            "wcześniejszy dałby je podwójnie. Najpierw cofnij bilans otwarcia tamtego okresu "
            "(storno), albo załóż ten okres wcześniej.", kod="ksiegi.okres_przed_bilansem_otwarcia"
        )


def okresy(conn: sqlite3.Connection) -> list[OkresObrotowy]:
    _ustaw_row_factory(conn)
    return [
        _z_wiersza(w)
        for w in conn.execute(
            "SELECT * FROM okres_obrotowy ORDER BY data_od"
        ).fetchall()
    ]


def okres_po_id(conn: sqlite3.Connection, okres_id: int) -> OkresObrotowy:
    """Okres wskazany identyfikatorem — albo odmowa.

    Odmowa, a nie `None`: odczyty ksiąg (księga główna, zestawienie
    obrotów i sald) potrzebują GRANIC okresu, żeby oddzielić bilans
    otwarcia od obrotów. Bez okresu nie ma czego policzyć, więc każdy
    wołający i tak musiałby odmówić — a wtedy `None` jest tylko
    odroczeniem tej samej odmowy do miejsca, w którym gorzej widać, o
    który okres chodziło."""
    _ustaw_row_factory(conn)
    wiersz = conn.execute(
        "SELECT * FROM okres_obrotowy WHERE id = ?", (okres_id,)
    ).fetchone()
    if wiersz is None:
        raise KsiegiError(
            f"Nie ma okresu obrotowego o identyfikatorze {okres_id}. Otwarte "
            "okresy pokazuje `ksiegi okres lista`.", kod="ksiegi.okres_nieistnieje"
        )
    return _z_wiersza(wiersz)


def okres_dla_daty(conn: sqlite3.Connection, dzien: date) -> OkresObrotowy | None:
    """Okres, do którego należy dzień — albo `None`.

    `None` jest odpowiedzią PRAWDZIWĄ (nie ma takiego okresu), więc
    zwracana jest wprost. Odmowa należy do `wymagaj_okres_otwarty`, bo
    tylko wołający wie, czy brak okresu jest w jego sytuacji błędem."""
    _ustaw_row_factory(conn)
    wiersz = conn.execute(
        "SELECT * FROM okres_obrotowy WHERE data_od <= ? AND data_do >= ?",
        (dzien.isoformat(), dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else _z_wiersza(wiersz)


def okresy_miesiaca(conn: sqlite3.Connection, miesiac: str) -> list[OkresObrotowy]:
    """Okresy, które mają choć jeden dzień w miesiącu `miesiac` (RRRR-MM), od najstarszego.

    Dwa okresy w jednym miesiącu znaczą, że granica okresów wypada w jego środku, a wpłata
    za ten miesiąc nie mówi, do którego z nich należy. Pusta lista znaczy miesiąc poza
    okresami. Nachodzenie okresów odrzuca wyzwalacz `trg_okres_obrotowy_nakladanie_insert`."""
    rok, numer = int(miesiac[:4]), int(miesiac[5:7])
    pierwszy = date(rok, numer, 1)
    ostatni = date(rok, numer, calendar.monthrange(rok, numer)[1])
    _ustaw_row_factory(conn)
    return [
        _z_wiersza(w)
        for w in conn.execute(
            "SELECT * FROM okres_obrotowy WHERE data_od <= ? AND data_do >= ? ORDER BY data_od",
            (ostatni.isoformat(), pierwszy.isoformat()),
        ).fetchall()
    ]


def okresy_nachodzace(conn: sqlite3.Connection, od: date, do: date) -> list[OkresObrotowy]:
    """Okresy, które mają choć jeden dzień w przedziale od–do (włącznie), od najstarszego."""
    _ustaw_row_factory(conn)
    return [
        _z_wiersza(w)
        for w in conn.execute(
            "SELECT * FROM okres_obrotowy WHERE data_od <= ? AND data_do >= ? ORDER BY data_od",
            (do.isoformat(), od.isoformat()),
        ).fetchall()
    ]


def wymagaj_okres_otwarty(conn: sqlite3.Connection, dzien: date) -> OkresObrotowy:
    """Okres obejmujący dzień, pod warunkiem że jest otwarty. Inaczej
    odmowa — bez wartości zastępczej i bez zakładania okresu w locie."""
    okres = okres_dla_daty(conn, dzien)
    if okres is None:
        raise KsiegiError(
            f"Dzień {dzien.isoformat()} nie należy do żadnego okresu "
            "obrotowego. Program nie zakłada okresu za właściciela — "
            "granice pierwszego roku obrotowego (który wolno połączyć z "
            "następnym) są jego decyzją. Otwórz okres obejmujący tę datę.", kod="ksiegi.okres_nieznany"
        )
    if okres.status == "zamkniety":
        raise KsiegiError(
            f"Okres obrotowy „{okres.nazwa}” "
            f"({okres.data_od.isoformat()}–{okres.data_do.isoformat()}) jest "
            "zamknięty — nie da się w nim zaksięgować nowego dekretu. "
            "Dokument dotyczący zamkniętego okresu księguje się w okresie "
            "bieżącym.", kod="ksiegi.okres_zamkniety"
        )
    return okres
