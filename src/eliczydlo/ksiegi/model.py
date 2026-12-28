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

#: Potwierdzenie, że ręczny nkup bez numeru dekretu to inny koszt niż limit odpisu samochodu. Ten napis mówi to samo
#: w odmowach i radach CLI, okna i strony, bo każda z nich wskazuje tę samą drogę.
TEKST_POTWIERDZENIA_INNEGO_KOSZTU = (
    "potwierdź to flagą `--inny-koszt-niz-limit-samochodu` (w oknie i na stronie pole "
    "„To inny koszt niż limit odpisu samochodu”)"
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

#: Podstawy zamknięcia ksiąg w połowie miesiąca: art. 12 ust. 2 pkt 2–6 UoR. Zamknięta lista, ta sama w CLI, oknie
#: i na stronie, i ta sama, co CHECK w migracji 0338. Nowa podstawa to nowa migracja, nie wpis tylko tutaj.
#: Otwarcie likwidacji tu nie wchodzi: zamyka księgi przez `zamkniecie_znane` (`uslugi.likwidacja`).
PODSTAWY_ZAMKNIECIA: dict[str, str] = {
    "zakonczenie_dzialalnosci": (
        "zakończenie działalności, w tym sprzedaż, koniec likwidacji albo postępowania upadłościowego "
        "(art. 12 ust. 2 pkt 2 UoR)"
    ),
    "przeksztalcenie": (
        "zmiana formy prawnej: dzień przed zmianą (art. 12 ust. 2 pkt 3 UoR); przekształcenie w spółkę tego "
        "samego rodzaju nie zamyka ksiąg (art. 12 ust. 3 pkt 1 UoR)"
    ),
    "przejecie_jednostki": (
        "jednostka przejmowana w połączeniu: dzień wpisu połączenia do rejestru (art. 12 ust. 2 pkt 4 UoR)"
    ),
    "podzial_lub_polaczenie": (
        "podział albo połączenie, w wyniku których powstaje nowa jednostka: dzień przed wpisem "
        "(art. 12 ust. 2 pkt 5 UoR)"
    ),
    "ogloszenie_upadlosci": "dzień przed ogłoszeniem upadłości (art. 12 ust. 2 pkt 6 UoR)",
}

#: Te same kody w krótkiej postaci do etykiety okresu na listach: pełny opis z artykułem poszerzałby każdą listę.
PODSTAWY_ZAMKNIECIA_KROTKO: dict[str, str] = {
    "zakonczenie_dzialalnosci": "zakończenie działalności",
    "przeksztalcenie": "przekształcenie",
    "przejecie_jednostki": "przejęcie jednostki",
    "podzial_lub_polaczenie": "podział albo połączenie",
    "ogloszenie_upadlosci": "ogłoszenie upadłości",
}


def wymagaj_znanej_podstawy(podstawa: str | None) -> None:
    """Podstawa spoza listy `PODSTAWY_ZAMKNIECIA` odmawia. `None` (brak podstawy) przechodzi."""
    if podstawa is not None and podstawa not in PODSTAWY_ZAMKNIECIA:
        raise KsiegiError(
            f"Podstawa zamknięcia ksiąg „{podstawa}” nie jest na liście. Dopuszczalne: "
            f"{', '.join(PODSTAWY_ZAMKNIECIA)}.",
            kod="ksiegi.okres_podstawa_zamkniecia_nieznana",
        )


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
class RecznyNkup:
    """Ręczny nkup bez numeru dekretu w okresie obrotowym. Taki wiersz może być tą samą nadwyżką ponad limit samochodu,
    co nkup z limitu odpisu, więc program pokazuje go przy odpisie i przy naprawie limitu."""

    roznica_id: int
    okres_id: int
    data_ujecia: date
    kwota: Decimal
    opis: str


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
    #: Przyczyna zamknięcia ksiąg w połowie miesiąca (`PODSTAWY_ZAMKNIECIA`). None = brak; okres kończący się
    #: ostatniego dnia miesiąca może ją mieć, ale nie musi.
    podstawa_zamkniecia: str | None = None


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
        podstawa_zamkniecia=None if wiersz["podstawa_zamkniecia"] is None else str(wiersz["podstawa_zamkniecia"]),
    )


def _dane_otwarcia_okresu(
    nazwa: str,
    data_od: date,
    data_do: date,
    podstawa: str | None,
    pierwszy_po_zmianie_roku: bool,
    poczatek_roku_obrotowego: date | None,
    podstawa_zamkniecia: str | None,
) -> dict[str, object]:
    """Dziennik otwarcia okresu. Podstawa okresu dłuższego niż 12 miesięcy zostaje w nim jako deklaracja człowieka,
    a podstawa zamknięcia ksiąg jako przyczyna końca w połowie miesiąca."""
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
    if podstawa_zamkniecia is not None:
        dane["podstawa_zamkniecia"] = podstawa_zamkniecia
    return dane


def _ostatni_dzien_miesiaca(dzien: date) -> date:
    return date(dzien.year, dzien.month, calendar.monthrange(dzien.year, dzien.month)[1])


def _wymagaj_granice_okresu(
    nazwa: str,
    data_od: date,
    data_do: date,
    pierwszy_po_zmianie_roku: bool,
    poczatek_roku_obrotowego: date | None,
    zamkniecie_znane: bool,
    podstawa_zamkniecia: str | None,
) -> None:
    """Granice, które model sprawdza przy zakładaniu i przy poprawie okresu: koniec, podstawa zamknięcia ksiąg,
    długość pierwszego okresu po zmianie roku obrotowego oraz początek przyjętego roku obrotowego.

    Rok obrotowy to pełne miesiące kalendarzowe (art. 3 ust. 1 pkt 9 UoR). Koniec w połowie miesiąca przechodzi tylko
    z przyczyną z `PODSTAWY_ZAMKNIECIA` (art. 12 ust. 2 pkt 2–6 UoR, art. 8 ust. 6 CIT) albo przy `zamkniecie_znane`:
    otwarcie likwidacji zna dzień zamknięcia ksiąg, od którego liczy się rok."""
    wymagaj_znanej_podstawy(podstawa_zamkniecia)
    if not zamkniecie_znane and podstawa_zamkniecia is None and data_do != _ostatni_dzien_miesiaca(data_do):
        raise KsiegiError(
            f"Okres „{nazwa}” kończy się {data_do.isoformat()}, a nie ostatniego dnia miesiąca. Rok obrotowy to pełne "
            "miesiące kalendarzowe (art. 3 ust. 1 pkt 9 UoR), więc koniec w połowie miesiąca wymaga przyczyny zamknięcia "
            "ksiąg: zdarzenia z art. 12 ust. 2 pkt 2–6 UoR, z którego wynika dzień zamknięcia (art. 8 ust. 6 CIT). "
            "Podaj tę przyczynę jako podstawę zamknięcia ksiąg (CLI: --podstawa-zamkniecia, w oknie i na stronie "
            "pole „Podstawa zamknięcia ksiąg”). Dopuszczalne: "
            f"{', '.join(PODSTAWY_ZAMKNIECIA)}. Bez takiej przyczyny koniec ma wypaść na "
            f"{_ostatni_dzien_miesiaca(data_do).isoformat()}. Otwarcie likwidacji zamyka księgi osobną drogą.",
            kod="ksiegi.okres_koniec_nie_na_koncu_miesiaca",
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


def otworz_okres(
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    data_od: date,
    data_do: date,
    podstawa: str | None = None,
    pierwszy_po_zmianie_roku: bool = False,
    poczatek_roku_obrotowego: date | None = None,
    zamkniecie_znane: bool = False,
    podstawa_zamkniecia: str | None = None,
) -> int:
    """Zakłada okres obrotowy jako PARĘ DAT.

    Nic tu nie zakłada dwunastu miesięcy — pierwszy okres spółki
    rozpoczętej w drugiej połowie roku kalendarzowego wolno połączyć z
    rokiem następnym i taki okres ma przejść bez oporu. Nachodzenie na
    istniejący okres odrzuca wyzwalacz `trg_okres_obrotowy_nakladanie_
    insert` (migracja 0033).

    `zamkniecie_znane` ustawia tylko `uslugi.likwidacja`: okres kończy się wtedy w połowie miesiąca, bo
    dzień zamknięcia ksiąg jest znany. Bez niego koniec w połowie miesiąca wymaga `podstawa_zamkniecia`
    z `PODSTAWY_ZAMKNIECIA`; bez obu koniec ma wypaść na ostatni dzień miesiąca.
    """
    if data_do < data_od:
        raise ValueError(
            f"Okres obrotowy „{nazwa}” kończy się ({data_do}) przed swoim "
            f"początkiem ({data_od})."
        )
    _wymagaj_granice_okresu(
        nazwa,
        data_od,
        data_do,
        pierwszy_po_zmianie_roku,
        poczatek_roku_obrotowego,
        zamkniecie_znane,
        podstawa_zamkniecia,
    )
    with transakcja(conn):
        _wymagaj_bez_nakladania_i_wolnej_nazwy(conn, nazwa=nazwa, data_od=data_od, data_do=data_do)
        _wymagaj_przed_okresami_zamknietymi_i_bo(conn, nazwa=nazwa, data_od=data_od)
        cur = conn.execute(
            """
            INSERT INTO okres_obrotowy (
                nazwa, data_od, data_do, status, pierwszy_po_zmianie_roku, poczatek_roku_obrotowego,
                podstawa_zamkniecia
            ) VALUES (?, ?, ?, 'otwarty', ?, ?, ?)
            """,
            (
                nazwa,
                data_od.isoformat(),
                data_do.isoformat(),
                1 if pierwszy_po_zmianie_roku else 0,
                None if poczatek_roku_obrotowego is None else poczatek_roku_obrotowego.isoformat(),
                podstawa_zamkniecia,
            ),
        )
        okres_id = db.wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="otwarcie_okresu_obrotowego",
            encja="okres_obrotowy",
            encja_id=okres_id,
            dane_po=_dane_otwarcia_okresu(
                nazwa,
                data_od,
                data_do,
                podstawa,
                pierwszy_po_zmianie_roku,
                poczatek_roku_obrotowego,
                podstawa_zamkniecia,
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


def _dane_okresu(
    nazwa: str,
    data_od: date,
    data_do: date,
    pierwszy_po_zmianie_roku: bool,
    poczatek_roku_obrotowego: date | None,
    podstawa_zamkniecia: str | None,
) -> dict[str, object]:
    """Stan okresu w dzienniku poprawy lub usunięcia: przed i po zmianie. Pola roku obrotowego i podstawa zamknięcia
    są w nim zawsze, bo poprawa może je zmienić, a sam dziennik ma pokazać, co było przed i co po."""
    return {
        "nazwa": nazwa,
        "data_od": data_od.isoformat(),
        "data_do": data_do.isoformat(),
        "dni": (data_do - data_od).days + 1,
        "pierwszy_po_zmianie_roku": pierwszy_po_zmianie_roku,
        "poczatek_roku_obrotowego": None if poczatek_roku_obrotowego is None else poczatek_roku_obrotowego.isoformat(),
        "podstawa_zamkniecia": podstawa_zamkniecia,
    }


def powiazane_wiersze(conn: sqlite3.Connection, okres_id: int) -> dict[str, int]:
    """Tabele z wierszami okresu, z liczbą takich wierszy (bez zerowych).

    Tabele wskazujące okres kluczem obcym czyta ze schematu (`PRAGMA foreign_key_list`), więc tabela dodana później
    z kluczem do okresu jest liczona bez zmiany tej funkcji. Wycena zobowiązań walutowych klucza nie ma: należy do
    okresu przez dzień bilansowy, a wycena bez różnicy nie ma też dekretów, więc jest liczona osobno. Okres z
    czymkolwiek z tej listy (dekrety, zamknięcie, sprawozdanie, likwidacja, wycena) nie zmienia się i nie znika;
    wyjątkiem jest status roku poprzedniego (`_wymagaj_okres_bez_powiazan`)."""
    wynik: dict[str, int] = {}
    tabele = [
        str(wiersz[0])
        for wiersz in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name <> 'okres_obrotowy'"
        ).fetchall()
    ]
    for tabela in tabele:
        for klucz in conn.execute(f"PRAGMA foreign_key_list({tabela})").fetchall():
            if klucz[2] != "okres_obrotowy":
                continue
            (ile,) = conn.execute(
                f'SELECT COUNT(*) FROM "{tabela}" WHERE "{klucz[3]}" = ?', (okres_id,)
            ).fetchone()
            if ile:
                wynik[tabela] = wynik.get(tabela, 0) + int(ile)
    (wyceny,) = conn.execute(
        "SELECT COUNT(*) FROM wycena_zobowiazania AS w JOIN okres_obrotowy AS o "
        "ON w.dzien BETWEEN o.data_od AND o.data_do WHERE o.id = ?",
        (okres_id,),
    ).fetchone()
    if wyceny:
        wynik["wycena_zobowiazania"] = int(wyceny)
    return wynik


def _wymagaj_okres_bez_powiazan(conn: sqlite3.Connection, okres: OkresObrotowy, czynnosc: str) -> None:
    """Okres zamknięty albo z powiązanymi wierszami nie zmienia się i nie znika (`czynnosc`: „poprawić”, „usunąć”)."""
    if okres.status == "zamkniety":
        raise KsiegiError(
            f"Okres „{okres.nazwa}” jest zamknięty: pieczęć i wynik są zapisane, więc nie da się go {czynnosc}.",
            kod="ksiegi.okres_zamkniety_nie_do_zmiany",
        )
    powiazania = powiazane_wiersze(conn, okres.id)
    # Status roku poprzedniego opisuje rok przed okresem, a nie jego daty, i nie ma polecenia, które go usuwa. Przy
    # poprawie zostaje, a przy usunięciu okresu znika razem z nim ze śladem w dzienniku (`usun_okres`).
    powiazania.pop("status_poprzedniego_roku", None)
    if powiazania:
        opis = ", ".join(f"{tabela} ({ile})" for tabela, ile in sorted(powiazania.items()))
        cofniecie = " Wycenę cofa `ksiegi wycena cofnij`." if "wycena_zobowiazania" in powiazania else ""
        raise KsiegiError(
            f"Okres „{okres.nazwa}” ma powiązane wiersze: {opis}. Okres z dekretami, sprawozdaniem, zamknięciem, "
            "likwidacją albo wyceną zobowiązań nie da się "
            f"{czynnosc}. Bez takich wierszy okres można poprawić albo usunąć.{cofniecie}",
            kod="ksiegi.okres_ma_powiazania",
        )


def _okres_przed(conn: sqlite3.Connection, okres_id: int, dzien: date) -> OkresObrotowy | None:
    """Najbliższy inny okres kończący się przed `dzien` (dowolnie daleko)."""
    _ustaw_row_factory(conn)
    wiersz = conn.execute(
        "SELECT * FROM okres_obrotowy WHERE id <> ? AND data_do < ? ORDER BY data_do DESC LIMIT 1",
        (okres_id, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else _z_wiersza(wiersz)


def _okres_po(conn: sqlite3.Connection, okres_id: int, dzien: date) -> OkresObrotowy | None:
    """Najbliższy inny okres zaczynający się po `dzien` (dowolnie daleko)."""
    _ustaw_row_factory(conn)
    wiersz = conn.execute(
        "SELECT * FROM okres_obrotowy WHERE id <> ? AND data_od > ? ORDER BY data_od LIMIT 1",
        (okres_id, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else _z_wiersza(wiersz)


def _wymagaj_przylegania_okresu(
    conn: sqlite3.Connection, okres_id: int, nazwa: str, okres: OkresObrotowy, data_od: date, data_do: date
) -> None:
    """Przeniesienie okresu sprawdza najpierw jego DOTYCHCZASOWYCH sąsiadów. Gdy okres ma przed sobą i za sobą okres,
    nowe granice muszą leżeć między nimi: dni między sąsiadami, które zostawia okres po zdjęciu z dotychczasowego
    miejsca, nie mogą zostać bez okresu. Potem zmieniona granica przylega do najbliższego okresu przed albo po w NOWYM
    położeniu, jeśli taki istnieje. Okres skrajny (bez sąsiada z jednej strony) nie zostawia dziury w środku, więc
    tu wystarcza przyleganie do nowych sąsiadów.

    Granica, która zostaje, nie jest sprawdzana: istniejąca wcześniej dziura nie blokuje poprawy samej nazwy,
    podstawy ani zmiany drugiego końca, bo tej poprawy nie powiększa. Poprawa bez zmiany dat nie rusza sąsiadów,
    więc ich sprawdzenie idzie tylko przy zmianie dat."""
    if (data_od, data_do) != (okres.data_od, okres.data_do):
        przed_stary = _okres_przed(conn, okres_id, okres.data_od)
        po_stary = _okres_po(conn, okres_id, okres.data_do)
        if przed_stary is not None and po_stary is not None and not (
            przed_stary.data_do < data_od and data_do < po_stary.data_od
        ):
            raise KsiegiError(
                f"Okres „{nazwa}” stoi między „{przed_stary.nazwa}” ({przed_stary.data_od.isoformat()}–"
                f"{przed_stary.data_do.isoformat()}) a „{po_stary.nazwa}” ({po_stary.data_od.isoformat()}–"
                f"{po_stary.data_do.isoformat()}). Po zdjęciu go z tego miejsca dni między nimi zostałyby bez "
                f"okresu, więc nowe daty muszą leżeć między nimi: od "
                f"{(przed_stary.data_do + timedelta(days=1)).isoformat()} do "
                f"{(po_stary.data_od - timedelta(days=1)).isoformat()}.",
                kod="ksiegi.okres_dziura",
            )
    if data_od != okres.data_od:
        przed = _okres_przed(conn, okres_id, data_od)
        if przed is not None and przed.data_do != data_od - timedelta(days=1):
            raise KsiegiError(
                f"Nowy początek {data_od.isoformat()} nie przylega do okresu „{przed.nazwa}” "
                f"({przed.data_od.isoformat()}–{przed.data_do.isoformat()}). Dni "
                f"{(przed.data_do + timedelta(days=1)).isoformat()}–{(data_od - timedelta(days=1)).isoformat()} "
                f"zostałyby bez okresu. Początek ma być {(przed.data_do + timedelta(days=1)).isoformat()}.",
                kod="ksiegi.okres_dziura",
            )
    if data_do != okres.data_do:
        po = _okres_po(conn, okres_id, data_do)
        if po is not None and po.data_od != data_do + timedelta(days=1):
            raise KsiegiError(
                f"Nowy koniec {data_do.isoformat()} nie przylega do okresu „{po.nazwa}” "
                f"({po.data_od.isoformat()}–{po.data_do.isoformat()}). Dni "
                f"{(data_do + timedelta(days=1)).isoformat()}–{(po.data_od - timedelta(days=1)).isoformat()} "
                f"zostałyby bez okresu. Koniec ma być {(po.data_od - timedelta(days=1)).isoformat()}.",
                kod="ksiegi.okres_dziura",
            )


def popraw_okres(
    conn: sqlite3.Connection,
    okres_id: int,
    *,
    nazwa: str,
    data_od: date,
    data_do: date,
    podstawa: str | None = None,
    pierwszy_po_zmianie_roku: bool,
    poczatek_roku_obrotowego: date | None,
    podstawa_zamkniecia: str | None,
) -> None:
    """Poprawia nazwę i daty okresu bez dekretów i powiązań. Dziennik dostaje stan przed i po.

    `pierwszy_po_zmianie_roku`, `poczatek_roku_obrotowego` i `podstawa_zamkniecia` to wartości po poprawie
    (uslugi wybiera zapisane, gdy nie podano innych). Odmawia (przed zapisem), gdy okres jest zamknięty albo ma
    powiązane wiersze, gdy nowe daty nachodzą na inny okres, gdy któraś z nowych granic nie przylega do sąsiada,
    albo gdy długość i początek roku przechodzą tę samą walidację co przy zakładaniu. Okres przeniesiony z miejsca
    między dwoma sąsiadami musi zmieścić się między nimi (sprawdzenie idzie przed przyleganiem do nowych sąsiadów).

    Koniec w połowie miesiąca przechodzi tylko z przyczyną zamknięcia ksiąg po poprawie, albo gdy okres z
    likwidacji zachowuje swój koniec (`zamkniecie_znane`)."""
    if data_do < data_od:
        raise KsiegiError(
            f"Okres „{nazwa}” kończy się ({data_do}) przed swoim początkiem ({data_od}).",
            kod="ksiegi.okres_odwrocony",
        )
    with transakcja(conn):
        okres = okres_po_id(conn, okres_id)
        _wymagaj_okres_bez_powiazan(conn, okres, "poprawić")
        # Okres z likwidacji nie ma przyczyny zamknięcia, ale zachowuje koniec w połowie miesiąca. Okres, któremu
        # przyczynę właśnie zdjęto, takiej ulgi nie dostaje.
        _wymagaj_granice_okresu(
            nazwa,
            data_od,
            data_do,
            pierwszy_po_zmianie_roku,
            poczatek_roku_obrotowego,
            zamkniecie_znane=data_do == okres.data_do and okres.podstawa_zamkniecia is None,
            podstawa_zamkniecia=podstawa_zamkniecia,
        )
        if conn.execute(
            "SELECT 1 FROM okres_obrotowy WHERE nazwa = ? AND id <> ?", (nazwa, okres_id)
        ).fetchone() is not None:
            raise KsiegiError(
                f"Jest już okres o nazwie „{nazwa}”. Podaj inną nazwę.", kod="ksiegi.okres_nazwa_zajeta"
            )
        nachodzace = [o for o in okresy_nachodzace(conn, data_od, data_do) if o.id != okres_id]
        if nachodzace:
            raise KsiegiError(
                f"Okres „{nazwa}” ({data_od.isoformat()}–{data_do.isoformat()}) nachodziłby na "
                f"„{nachodzace[0].nazwa}” ({nachodzace[0].data_od.isoformat()}–{nachodzace[0].data_do.isoformat()}). "
                "Dwa okresy obowiązujące tego samego dnia znaczą dwa różne bilanse. Zmień daty tak, żeby nie nachodziły.",
                kod="ksiegi.okres_nachodzi",
            )
        _wymagaj_przylegania_okresu(conn, okres_id, nazwa, okres, data_od, data_do)
        _wymagaj_przed_okresami_zamknietymi_i_bo(conn, nazwa=nazwa, data_od=data_od)
        conn.execute(
            "UPDATE okres_obrotowy SET nazwa = ?, data_od = ?, data_do = ?, pierwszy_po_zmianie_roku = ?, "
            "poczatek_roku_obrotowego = ?, podstawa_zamkniecia = ? WHERE id = ?",
            (
                nazwa,
                data_od.isoformat(),
                data_do.isoformat(),
                1 if pierwszy_po_zmianie_roku else 0,
                None if poczatek_roku_obrotowego is None else poczatek_roku_obrotowego.isoformat(),
                podstawa_zamkniecia,
                okres_id,
            ),
        )
        dane_po = _dane_okresu(
            nazwa, data_od, data_do, pierwszy_po_zmianie_roku, poczatek_roku_obrotowego, podstawa_zamkniecia
        )
        if podstawa is not None:
            dane_po["podstawa_dluzszego_okresu"] = podstawa
        core_dziennik.zapisz(
            conn,
            operacja="poprawa_okresu_obrotowego",
            encja="okres_obrotowy",
            encja_id=okres_id,
            dane_przed=_dane_okresu(
                okres.nazwa,
                okres.data_od,
                okres.data_do,
                okres.pierwszy_po_zmianie_roku,
                okres.poczatek_roku_obrotowego,
                okres.podstawa_zamkniecia,
            ),
            dane_po=dane_po,
        )


def usun_okres(conn: sqlite3.Connection, okres_id: int) -> None:
    """Usuwa okres bez dekretów i powiązań. Dziennik dostaje stan przed usunięciem.

    Odmawia, gdy okres jest zamknięty albo ma powiązane wiersze, oraz gdy leży między dwoma okresami: usunięcie
    zostawiłoby dni bez okresu między nimi. Podany status roku poprzedniego znika razem z okresem i jest w dzienniku."""
    with transakcja(conn):
        okres = okres_po_id(conn, okres_id)
        _wymagaj_okres_bez_powiazan(conn, okres, "usunąć")
        przed = _okres_przed(conn, okres_id, okres.data_od)
        po = _okres_po(conn, okres_id, okres.data_do)
        if przed is not None and po is not None:
            raise KsiegiError(
                f"Okres „{okres.nazwa}” leży między „{przed.nazwa}” a „{po.nazwa}”. Usunięcie zostawiłoby dni bez "
                "okresu między nimi. Popraw jego daty zamiast go usuwać.",
                kod="ksiegi.okres_dziura",
            )
        dane_przed = _dane_okresu(
            okres.nazwa,
            okres.data_od,
            okres.data_do,
            okres.pierwszy_po_zmianie_roku,
            okres.poczatek_roku_obrotowego,
            okres.podstawa_zamkniecia,
        )
        status = conn.execute(
            "SELECT kategoria, osoba, dzien FROM status_poprzedniego_roku WHERE okres_id = ?", (okres_id,)
        ).fetchone()
        if status is not None:
            dane_przed["status_poprzedniego_roku"] = {
                "kategoria": status[0], "osoba": status[1], "dzien": status[2]
            }
            conn.execute("DELETE FROM status_poprzedniego_roku WHERE okres_id = ?", (okres_id,))
        core_dziennik.zapisz(
            conn,
            operacja="usuniecie_okresu_obrotowego",
            encja="okres_obrotowy",
            encja_id=okres_id,
            dane_przed=dane_przed,
        )
        conn.execute("DELETE FROM okres_obrotowy WHERE id = ?", (okres_id,))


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


def ostatni_okres_zakonczony(conn: sqlite3.Connection, dzien: date) -> OkresObrotowy | None:
    """Ostatni okres obrotowy, który kończy się nie później niż `dzien`, albo `None`, gdy żaden jeszcze się nie zakończył.

    Nie wymaga, by jakiś okres obejmował `dzien`: po zamknięciu ostatniego okresu albo przed otwarciem
    kolejnego ostatnim zakończonym jest właśnie ten najnowszy."""
    _ustaw_row_factory(conn)
    wiersz = conn.execute(
        "SELECT * FROM okres_obrotowy WHERE data_do <= ? ORDER BY data_do DESC LIMIT 1",
        (dzien.isoformat(),),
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
