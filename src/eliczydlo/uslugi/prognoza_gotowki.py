"""Prognoza gotówki na 30 i 90 dni: saldo z wyciągów bankowych, wpływy
z nieopłaconych faktur sprzedaży, wydatki z faktur zakupu i z wpłat
podatków oraz ZUS z terminarza.

Funkcja `prognoza_gotowki` jest CZYSTYM ODCZYTEM i nie liczy podatków
sama. Kwoty wpłat bierze z `uslugi.rozliczenie.zobowiazania_miesiaca`
(ten sam silnik co krok 6 rozliczenia miesiąca i ekran „Płatności"),
terminy obowiązków z `uslugi.skrzynka.terminy_podmiotu` (jedno źródło
terminów Skrzynki i Pulpitu), zaległości z `uslugi.zaleglosci
.zaleglosci`, a nieopłacone faktury sprzedaży z `bank.rozrachunki
.zbuduj_raport`. Nic z tego nie otwiera połączenia sieciowego.

## Konwencje prognozy

- Okno 30 dni to przedział od `na_dzien` do `na_dzien + 30` włącznie,
  okno 90 dni — od dnia następnego po oknie 30 do `na_dzien + 90`.
  Sumy okna 90 są narastająco od dziś, czyli obejmują też okno 30.
- Saldo: najświeższa pozycja `wyciag_pozycja` z zapisanym `saldo_po`,
  osobno dla każdego rachunku własnego, w kolejności daty księgowania
  (a gdy bank jej nie poda — daty waluty), przy remisie po numerze
  wiersza. Źródłem liczby jest wyłącznie wyciąg; kartoteka
  `rachunek_bankowy` saldo nie przechowuje. Gdy późniejsza operacja rachunku
  nie niesie `saldo_po`, stan po niej nie widać: saldo jest wtedy nieznane z
  powodem, a nie starym saldem sprzed tej operacji.
- Zaległości z `uslugi.zaleglosci` są już po terminie, więc płatne
  natychmiast: ich brakujące kwoty wliczają się do wydatków okna 30
  dni, z jednym wyjątkiem. Zaległa składka zdrowotna stoi POZA sumami
  obu okien, z własną linią i kwotą, tak jak zaległe zakupy: jej brak w
  ewidencji wpłat może oznaczać wpłatę zrobioną poza programem. Pozycje
  „złożenie" kwoty nie mają i do sum nie wchodzą.
- Należności po terminie NIE wliczają się do wpływów okien: przyjście
  przeterminowanej faktury nie jest pewne. Stoją osobno, z sumą w
  uwadze pod prognozą.
- Nieopłacone faktury zakupu mają termin z dokumentu KSeF (FA(3)
  `Platnosc/TerminPlatnosci/Termin`, ten sam odczyt co dla sprzedaży).
  Termin w oknie wchodzi do wydatków okna; bez terminu w dokumencie,
  bez czytelnego pliku, w walucie obcej albo za 90 dni stoi poza sumą
  z powodem.
- Faktura zakupu z terminem PRZED dniem prognozy to „zaległe według
  ksiąg”: bez dopasowanej pozycji wyciągu, więc mogła być opłacona poza
  wyciągiem. Stoi poza sumami obu okien, z osobną linią i kwotą w każdym
  oknie, a jej podstawę linia wymienia wprost.
- Należności i zakupy w walucie obcej nie wchodzą do sum w zł: program
  nie przelicza kursem. Sumy należności po terminie i dalej są tylko w zł;
  pozostałe waluty stoją obok z własną kwotą.
- Wpłata bez kwoty (odmowa silnika, zaliczka CIT bez kartoteki) i
  terminy obowiązków bez kwoty stoją na listach, nie wliczają się do
  sum, a prognoza wymienia je wprost jako to, czego suma nie obejmuje.

## Miesiąc otwarty

Kwota miesiąca, którego program nie zamknął (`uslugi.rozliczenie
.stan_miesiaca`, krok 7: pieczęć miesiąca KPiR albo ślad miękkiego
domknięcia ksiąg), zawsze może jeszcze zmienić. Taka wpłata dostaje
kwotę z OSTATNIEGO ZAMKNIĘTEGO miesiąca wstecz (`okres_zrodla`) z flagą
`szacunek=True`; ekran, wydruk i strona piszą przy niej „szacunek z
ostatniego zamkniętego miesiąca (YYYY-MM)”. Miesiące otwarte między
źródłem a wpłatą nie mają własnej kwoty, więc łańcuch szacunku kończy się
na źródle i nie bierze kwoty z miesiąca otwartego.

Gdy takiego miesiąca w księdze nie ma, albo silnik kwot odmówił w
miesiącu źródłowym, pozycja zostaje bez kwoty z powodem. Program nie
cofa się wtedy do starszego miesiąca: to byłoby zgadywanie. Kwoty z
zamkniętych miesięcy są kwotami księgi, nie szacunkiem.

Miesiąc, który już minął, a nadal jest otwarty (przed bieżącym), zachowuje
kwotę wyliczoną z dokumentów, gdy jest ona większa od szacunku albo gdy
szacunku nie da się ustalić. Pozostałe pozycje takiego miesiąca dostają
większą z obu kwot. Prognoza wtedy wpisuje „miesiąc YYYY-MM niezamknięty”.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from eliczydlo.bank import rozrachunki as bank_rozrachunki
from eliczydlo.bledy import PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import lista as place_lista
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.podatki import zaliczki_sposob
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zamkniecie_okresu as uslugi_zamkniecie
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci

__all__ = [
    "NaleznoscPrognozy",
    "OknoPrognozy",
    "PozycjaBezKwoty",
    "PrognozaGotowki",
    "SaldoRachunku",
    "WplataPrognozy",
    "ZakupNieoplaccony",
    "prognoza_gotowki",
]

#: Po jakiej liczbie dni od `na_dzien` kończy się krótkie okno. Długie
#: okno liczy się od tego horyzontu (wyłącznie) do `HORYZONT_DNI`.
OKNO_KROTKIE_DNI = 30
#: Po jakiej liczbie dni od `na_dzien` kończy się cała prognoza.
HORYZONT_DNI = 90

OknoTerminu = Literal["30", "90", "po terminie", "dalej", "bez terminu"]


@dataclass(frozen=True)
class SaldoRachunku:
    """Saldo jednego rachunku własnego z wyciągów.

    `saldo` jest `None`, gdy rachunek ma pozycje, ale żadna nie niesie
    `saldo_po` (import CSV bez tej kolumny) — wtedy `powod` mówi, czego
    brak, a suma prognozy tego rachunku nie obejmuje."""

    rachunek: str
    saldo: Decimal | None
    #: `saldo` jako napis do pokazania, z walutą rachunku; pusty, gdy salda
    #: brak. Rachunek w walucie obcej ma tu kwotę w jego walucie, a `saldo`
    #: pozostaje `None`, więc nie wchodzi do sumy.
    saldo_tekst: str
    na_dzien: date | None
    powod: str
    #: Rachunek bez waluty w kartotece: saldo liczy się w zł, a prognoza
    #: mówi o tym w uwagach (użytkownik ustawia walutę w kartotece).
    waluta_nieustalona: bool = False


@dataclass(frozen=True)
class WplataPrognozy:
    """Jedna wpłata podatku albo składki z terminem w prognozie.

    `kwota` to należność miesiąca, `pozostalo` — kwota do wpłaty po
    odjęciu zarejestrowanych wpłat (`max(kwota - zaplacono, 0)`).
    `szacunek=True` oznacza kwotę z ostatniego zamkniętego miesiąca
    (`okres_zrodla`), bo miesiąc, którego dotyczy wpłata, jest w księdze
    jeszcze otwarty. `kwota`
    jest `None` wyłącznie razem z niepustym `powod` — wtedy pozycja
    stoi na liście bez kwoty i do sum nie wchodzi."""

    nazwa: str
    okres: str
    termin: date
    okno: OknoTerminu
    kwota: Decimal | None
    zaplacono: Decimal | None
    pozostalo: Decimal | None
    szacunek: bool
    status: str
    odbiorca: str
    rachunek: str
    tytul_przelewu: str
    #: Kwoty jako napisy do pokazania; puste, gdy kwoty brak.
    kwota_tekst: str = ""
    pozostalo_tekst: str = ""
    powod: str = ""
    #: Miesiąc, z którego pochodzi szacunek (ostatni zamknięty przed
    #: miesiącem wpłaty); pusty, gdy `szacunek` jest fałszem.
    okres_zrodla: str = ""
    #: Napis przy szacunku, ten sam dla ekranu, wydruku i strony.
    szacunek_tekst: str = ""
    #: Zaległa składka zdrowotna z `uslugi.zaleglosci`: stoi poza sumami obu
    #: okien, z własną linią w `uzupelnienia` (jak zaległe zakupy).
    poza_suma: bool = False
    #: Kwota z zatwierdzonej listy płac (zaliczka PIT-4, DRA), a nie szacunek: miesiąc
    #: otwarty jej nie podmienia kwotą z zamkniętego miesiąca.
    z_listy_plac: bool = False
    #: Zaliczka PIT albo CIT przy sposobie kwartalnym, VAT kwartalny: szacunek bierze koniec kwartału.
    kwartalna: bool = False


@dataclass(frozen=True)
class NaleznoscPrognozy:
    """Jedna nieopłacona faktura sprzedaży z terminem z dokumentu."""

    numer: str
    kontrahent: str
    brutto: Decimal
    #: `brutto` jako napis do pokazania, z walutą faktury.
    brutto_tekst: str
    #: Waluta faktury sprzedaży; do sumy w zł wchodzi tylko PLN.
    waluta: str
    termin: date | None
    okno: OknoTerminu
    powod_bez_terminu: str | None
    #: Ustawione, gdy `brutto` to pełna należność, bo część wpłat nie daje się przeliczyć na walutę faktury.
    #: Taka należność stoi poza sumą okna z tym powodem.
    uwaga_pokrycia: str | None = None


@dataclass(frozen=True)
class ZakupNieoplaccony:
    """Jedna nieopłacona faktura zakupu. Kwota jest znana; termin pochodzi
    z dokumentu KSeF, a gdy go tam nie ma, `powod_bez_terminu` mówi dlaczego."""

    numer: str
    sprzedawca: str
    brutto: Decimal
    #: `brutto` jako napis do pokazania.
    brutto_tekst: str
    waluta: str
    termin: date | None
    okno: OknoTerminu
    powod_bez_terminu: str | None


@dataclass(frozen=True)
class PozycjaBezKwoty:
    """Termin obowiązku albo zaległe złożenie — pozycja bez kwoty.

    Do sum prognozy nie wchodzi; stoi na liście, żeby dzień w oknie nie
    wyglądał na wolny, gdy faktycznie wpada w niego obowiązek."""

    rodzaj: str
    opis: str
    termin: date | None


@dataclass(frozen=True)
class OknoPrognozy:
    """Sumy jednego okna i prognoza salda na jego koniec.

    `prognoza` jest `None`, gdy saldo startowe jest nieznane. `uzupel
    nienia` wymienia, czego sumy okna NIE obejmują — prognoza bez tej
    listy twierdziłaby, że suma jest pełna."""

    etykieta: str
    do_dnia: date
    wplywy: Decimal
    wydatki: Decimal
    prognoza: Decimal | None
    #: Te same kwoty jako napisy do pokazania; `prognoza_tekst` jest
    #: myślnikiem, gdy saldo startowe jest nieznane.
    wplywy_tekst: str
    wydatki_tekst: str
    prognoza_tekst: str
    #: Faktury zakupu z terminem przed dniem prognozy, PLN, poza sumą
    #: obu okien: ta sama kwota w oknie 30 i 90, osobna linia.
    zaleglosci_ksiegi: Decimal
    zaleglosci_ksiegi_liczba: int
    zaleglosci_ksiegi_tekst: str
    #: Zaległa składka zdrowotna (`WplataPrognozy.poza_suma`): poza sumą obu
    #: okien, ta sama kwota w oknie 30 i 90, osobna linia.
    zaleglosci_skladek: Decimal
    zaleglosci_skladek_liczba: int
    zaleglosci_skladek_tekst: str
    uzupelnienia: tuple[str, ...]


@dataclass(frozen=True)
class PrognozaGotowki:
    """Komplet prognozy — wynik jednego wywołania `prognoza_gotowki`."""

    na_dzien: date
    horyzont: date
    salda: tuple[SaldoRachunku, ...]
    saldo_razem: Decimal | None
    #: `saldo_razem` jako napis do pokazania; myślnik, gdy salda brak.
    saldo_razem_tekst: str
    saldo_powod: str
    wplaty: tuple[WplataPrognozy, ...]
    naleznosci: tuple[NaleznoscPrognozy, ...]
    zakupy: tuple[ZakupNieoplaccony, ...]
    bez_kwoty: tuple[PozycjaBezKwoty, ...]
    okno_30: OknoPrognozy
    okno_90: OknoPrognozy
    nie_sprawdzono: tuple[str, ...]
    uwagi: tuple[str, ...]


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


def _kwota_w_walucie(kwota: Decimal, waluta: str) -> str:
    """Kwota z oznaczeniem waluty: „zł” dla PLN, kod ISO dla reszty.
    Kwota w walucie obcej nigdy nie dostaje „zł”, bo to podałoby ją jako
    złote."""
    return f"{formatuj_kwote(kwota)} {'zł' if waluta == 'PLN' else waluta}"


def _kwoty_wg_walut(pozycje: Iterable[tuple[str, Decimal]]) -> str:
    """Suma kwot per waluta, bez mieszania walut: PLN pierwszy, reszta
    osobno w swojej walucie („615,00 zł i 100,00 EUR”). Pusta lista to
    „0,00 zł”."""
    sumy: dict[str, Decimal] = {}
    for waluta, kwota in pozycje:
        sumy[waluta] = sumy.get(waluta, Decimal("0")) + kwota
    if not sumy:
        return "0,00 zł"
    kolejnosc = sorted(sumy, key=lambda w: (w != "PLN", w))
    return " i ".join(_kwota_w_walucie(sumy[w], w) for w in kolejnosc)


def _miesiac_daty(dzien: date) -> str:
    return f"{dzien.year:04d}-{dzien.month:02d}"


def _miesiac_poprzedni(okres: str) -> str:
    rok, mies = int(okres[:4]), int(okres[5:7])
    return f"{rok - 1:04d}-12" if mies == 1 else f"{rok:04d}-{mies - 1:02d}"


def _miesiace_okien(na_dzien: date) -> list[str]:
    """Miesiące, których wpłaty mogą mieć termin w prognozie: za każdy
    miesiąc wpłata przypada w miesiącu następnym (20. i 25. dnia), więc
    wystarczy zakres od miesiąca poprzedzającego `na_dzien` do miesiąca
    horyzontu. Rok 2026→2027 przechodzi przez arytmetykę dat, nie przez
    napisy."""
    pierwszy = date(na_dzien.year, na_dzien.month, 1) - timedelta(days=1)
    horyzont = na_dzien + timedelta(days=HORYZONT_DNI)
    wynik: list[str] = []
    biezacy = pierwszy
    while biezacy <= horyzont:
        wynik.append(_miesiac_daty(biezacy))
        biezacy = date(
            biezacy.year + (1 if biezacy.month == 12 else 0),
            1 if biezacy.month == 12 else biezacy.month + 1,
            1,
        )
    return wynik


def _klucz_rachunku(rachunek: str) -> str:
    """Numer rachunku bez ukośników, spacji, myślników, kropek i przedrostka PL. Bank pisze ukośnik przed
    numerem w polu :25: MT940, a stare wiersze wyciągów mają go w bazie, więc klucz go zdejmuje."""
    klucz = "".join(z for z in rachunek if z not in " -./").upper()
    return klucz[2:] if klucz.startswith("PL") else klucz


def _otwarcie(p: sqlite3.Row) -> Decimal:
    """Saldo przed operacją: saldo po niej pomniejszone o jej kwotę."""
    return _dec(p["saldo_po"]) - _dec(p["kwota"])


def _lancuch_od_salda(dnia: list[sqlite3.Row], saldo_przed: Decimal) -> sqlite3.Row | None:
    """Koniec dnia z łańcucha, który zaczyna się od salda zamknięcia poprzedniego dnia. `None`, gdy
    żadna operacja od tego salda nie zaczyna, gdy coś się rozgałęzia albo gdy łańcuch nie obejmuje całego dnia."""
    starty = [p for p in dnia if _otwarcie(p) == saldo_przed]
    if len(starty) != 1:
        return None
    biezacy = starty[0]
    nieuzyte = [p for p in dnia if p["id"] != biezacy["id"]]
    while True:
        nastepne = [p for p in nieuzyte if _otwarcie(p) == _dec(biezacy["saldo_po"])]
        if not nastepne:
            break
        if len(nastepne) > 1:
            return None
        biezacy = nastepne[0]
        nieuzyte = [p for p in nieuzyte if p["id"] != biezacy["id"]]
    return biezacy if not nieuzyte else None


def _koniec_wg_kierunku_pliku(dnia: list[sqlite3.Row]) -> sqlite3.Row | None:
    """Gdy każda operacja dnia ma zamknięcie równe otwarciu innej (zamknięta pętla), a łańcuch od salda nie daje
    punktu startu, kierunek pliku z sąsiednich wierszy tego dnia. W pliku rosnącym otwarcie wiersza o wyższym id równa się zamknięciu wiersza
    o niższym, w malejącym na odwrót. Oba kierunki naraz (dwa wiersze w pętli) albo żaden to nieznany kierunek."""
    po_id = sorted(dnia, key=lambda p: int(p["id"]))
    rosnaco = any(_otwarcie(b) == _dec(a["saldo_po"]) for a, b in zip(po_id, po_id[1:]))
    malejaco = any(_otwarcie(a) == _dec(b["saldo_po"]) for a, b in zip(po_id, po_id[1:]))
    if rosnaco and not malejaco:
        return po_id[-1]
    if malejaco and not rosnaco:
        return po_id[0]
    return None


def _koniec_dnia(dnia: list[sqlite3.Row], saldo_przed: Decimal | None) -> sqlite3.Row | None:
    """Ostatnia operacja dnia wyciągu jednego rachunku albo `None`, gdy z pliku i salda nie wiadomo, która.

    Kolejność rozstrzygania: najpierw jedyna operacja dnia, od której salda nie zaczyna się żadna inna operacja
    tego dnia. Gdy takich operacji nie ma dokładnie jedna, łańcuch od salda zamknięcia poprzedniego dnia
    (`saldo_przed`), o ile jest znany i da się go przejść. Dopiero przy zamkniętej pętli (każda operacja ma
    następną) kierunek pliku. Bank eksportuje CSV od najnowszej albo od najstarszej operacji, a id nie mówi
    o kolejności dnia, więc w pętli nie wybiera się największego id. Reszta to `None`."""
    koncowe = [p for p in dnia if all(_dec(p["saldo_po"]) != _otwarcie(q) for q in dnia if q["id"] != p["id"])]
    if len(koncowe) == 1:
        return koncowe[0]
    if saldo_przed is not None:
        wynik = _lancuch_od_salda(dnia, saldo_przed)
        if wynik is not None:
            return wynik
    if not koncowe:
        return _koniec_wg_kierunku_pliku(dnia)
    return None


def _ostatnia_operacja(pozycje: list[sqlite3.Row]) -> sqlite3.Row | None:
    """Ostatnia operacja ostatniego dnia wyciągu jednego rachunku, z łańcuchem przez kolejne dni: saldo
    zamknięcia każdego dnia startuje następny. `None`, gdy saldo zamknięcia dnia nie daje się ustalić."""
    dni: dict[str, list[sqlite3.Row]] = {}
    for p in pozycje:
        dni.setdefault(str(p["data_sort"]), []).append(p)
    wynik: sqlite3.Row | None = None
    saldo_przed: Decimal | None = None
    for dzien in sorted(dni):
        wynik = _koniec_dnia(dni[dzien], saldo_przed)
        saldo_przed = None if wynik is None else _dec(wynik["saldo_po"])
    return wynik


def _waluty_rachunkow_wlasnych(conn: sqlite3.Connection) -> dict[str, str | None]:
    """Waluta rachunków własnych z kartoteki po kluczu `_klucz_rachunku`, więc zapis wyciągu z ukośnikiem,
    spacjami albo bez PL trafia w ten sam rachunek. Brak waluty w kartotece to `None`."""
    return {
        _klucz_rachunku(str(r[0])): (None if r[1] is None else str(r[1]))
        for r in conn.execute(
            "SELECT iban, waluta FROM rachunek_bankowy WHERE wlasciciel_typ = 'wlasny'"
        ).fetchall()
    }


def _salda(conn: sqlite3.Connection) -> tuple[tuple[SaldoRachunku, ...], Decimal | None, str]:
    """Salda z wyciągów: najświeższe `saldo_po` per rachunek własny.

    Kolejność „najświeższe": data księgowania, a gdy bank jej nie poda —
    data waluty; remis rozstrzyga numer wiersza (kolejność z pliku
    importu). Walutę rachunku bierze z kartoteki (`rachunek_bankowy`):
    rachunek w walucie obcej wychodzi z sumy zł z powodem, a rachunek bez
    waluty w kartotece liczy się w zł i dostaje uwagę w prognozie."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT w.id, w.rachunek_wlasny, w.saldo_po, w.kwota,
               COALESCE(w.data_ksiegowania, w.data_waluty) AS data_sort
          FROM wyciag_pozycja AS w
         ORDER BY data_sort, w.id
        """
    ).fetchall()
    if not any(w["saldo_po"] is not None for w in wiersze):
        pozycje = conn.execute("SELECT COUNT(*) AS n FROM wyciag_pozycja").fetchone()
        if pozycje is not None and int(pozycje["n"]) > 0:
            return (
                (),
                None,
                "Wyciągi w bazie są, ale żadna pozycja nie ma zapisanego salda "
                "(import bez kolumny salda po operacji) — saldo prognozy nieznane.",
            )
        return (), None, "Brak wyciągów bankowych w bazie (`bank import-mt940`) — saldo prognozy nieznane."

    # Ten sam rachunek bywa zapisany ze spacjami albo z przedrostkiem PL, zależnie od źródła wyciągu.
    grupy: dict[str, list[sqlite3.Row]] = {}
    for wiersz in wiersze:
        grupy.setdefault(_klucz_rachunku(str(wiersz["rachunek_wlasny"])), []).append(wiersz)
    # Najnowsza operacja rachunku liczy się ze wszystkich jego wierszy, a saldo tylko z wierszy, które je niosą.
    najnowsze = {
        str(g[-1]["rachunek_wlasny"]): (g[-1], [p for p in g if p["saldo_po"] is not None])
        for g in grupy.values()
    }
    waluty = _waluty_rachunkow_wlasnych(conn)

    salda: list[SaldoRachunku] = []
    znane: list[Decimal] = []
    nieustalone: list[str] = []
    for rachunek, (ostatni, ze_saldem) in najnowsze.items():
        waluta = waluty.get(_klucz_rachunku(rachunek))
        na_dzien = date.fromisoformat(str(ostatni["data_sort"]))
        wiersz = _ostatnia_operacja(ze_saldem)
        # Saldo nie jest aktualne, gdy rachunek ma operacje bez salda po ostatniej operacji z saldem.
        if wiersz is None or na_dzien > date.fromisoformat(str(wiersz["data_sort"])):
            if wiersz is None and not ze_saldem:
                powod = f"brak salda po operacjach rachunku, ostatnia operacja z {na_dzien.isoformat()}"
            elif wiersz is None:
                powod = (
                    "ostatnia operacja ostatniego dnia nie daje się ustalić: z pliku i z salda zamknięcia dnia "
                    "poprzedniego nie widać, która była ostatnia"
                )
            else:
                powod = (
                    f"ostatnia operacja z {na_dzien.isoformat()} nie ma salda, a najnowsze saldo jest z "
                    f"{wiersz['data_sort']}: stanu po tej operacji nie widać"
                )
            if waluta is not None and waluta != "PLN":
                salda.append(
                    SaldoRachunku(
                        rachunek=rachunek,
                        saldo=None,
                        saldo_tekst="",
                        na_dzien=na_dzien,
                        powod=f"{powod}; rachunek w walucie {waluta} — nie wchodzi do sumy w zł",
                    )
                )
                continue
            nieustalone.append(rachunek)
            salda.append(
                SaldoRachunku(
                    rachunek=rachunek,
                    saldo=None,
                    saldo_tekst="",
                    na_dzien=na_dzien,
                    powod=powod,
                    waluta_nieustalona=waluta is None,
                )
            )
            continue
        if waluta is not None and waluta != "PLN":
            salda.append(
                SaldoRachunku(
                    rachunek=rachunek,
                    saldo=None,
                    saldo_tekst=_kwota_w_walucie(_dec(wiersz["saldo_po"]), waluta),
                    na_dzien=na_dzien,
                    powod=(
                        f"rachunek w walucie {waluta} — saldo nie wchodzi do "
                        "sumy w zł, program nie przelicza go kursem"
                    ),
                )
            )
            continue
        saldo = _dec(wiersz["saldo_po"])
        znane.append(saldo)
        salda.append(
            SaldoRachunku(
                rachunek=rachunek,
                saldo=saldo,
                saldo_tekst=f"{formatuj_kwote(saldo)} zł",
                na_dzien=na_dzien,
                powod="",
                waluta_nieustalona=waluta is None,
            )
        )
    if nieustalone:
        return (
            tuple(salda),
            None,
            f"Saldo rachunku {', '.join(nieustalone)} nie daje się ustalić z wyciągów, więc suma gotówki "
            "nie jest znana: prognoza nie sumuje salda bez tego rachunku.",
        )
    if not znane:
        return (
            tuple(salda),
            None,
            "Wszystkie rachunki z wyciągami są w walucie obcej — saldo w zł nieznane.",
        )
    return tuple(salda), sum(znane, Decimal("0")), ""


def _okresy_do_prognozy(cfg: Konfiguracja, na_dzien: date) -> list[str]:
    """Miesiące kandydujące, w granicach prowadzonej księgi.

    Wpłata za miesiąc `okres` przypada najwcześniej 20. dnia miesiąca
    następnego (przesunięcie na dzień roboczy ją tylko odpycha), więc
    gdy ten dwudziesty jest już za horyzontem, miesiąc nie może dać
    pozycji w oknach i silnik kwot nie jest dla niego wołany."""
    start = cfg.data_rozpoczecia.strftime("%Y-%m")
    koniec_90 = na_dzien + timedelta(days=HORYZONT_DNI)
    wynik: list[str] = []
    for okres in _miesiace_okien(na_dzien):
        if okres < start:
            continue
        rok, mies = int(okres[:4]), int(okres[5:7])
        nastepny = date(rok + 1, 1, 20) if mies == 12 else date(rok, mies + 1, 20)
        if nastepny > koniec_90:
            continue
        wynik.append(okres)
    return wynik


def _zamknietosc_okresu(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> bool:
    """Czy miesiąc `okres` jest w księdze zamknięty, bez pełnego stanu miesiąca.

    Kolejno: pieczęć miesiąca (`uslugi.zamkniecie_okresu`) daje True. JDG na KPiR bez pieczęci to False.
    Spółka bez śladu miękkiego domknięcia to False. Spółka ze śladem bierze status kroku 7 z
    `uslugi.rozliczenie.bramka_miesiaca`, tego samego, co `stan_miesiaca`, bez kwot i bez kroków 4 i 6.
    """
    if uslugi_zamkniecie.czy_miesiac_zamkniety(cfg, conn, okres):
        return True
    if not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return False
    if not uslugi_rozliczenie._domkniecie_miekkie_ts(conn, okres):
        return False
    return uslugi_rozliczenie.bramka_miesiaca(cfg, conn, okres).krok7.status == "Zakończone"


def _zrodlo_szacunku(
    cfg: Konfiguracja, okres: str, zamkniety: Callable[[str], bool]
) -> str | None:
    """Ostatni zamknięty miesiąc przed `okres`, nie wcześniej niż miesiąc
    rozpoczęcia księgi, albo `None`.

    Szacunek każdego miesiąca otwartego kończy się na tym miesiącu: bierze
    jego kwoty, a nie kwoty poprzedniego szacunku. Miesiąc otwarty między
    źródłem a wpłatą nie jest więc ogniwem łańcucha; jego kwoty są dopiero
    szacunkiem i nie mogą być źródłem dla innego szacunku."""
    start = cfg.data_rozpoczecia.strftime("%Y-%m")
    kandydat = _miesiac_poprzedni(okres)
    while kandydat >= start:
        if zamkniety(kandydat):
            return kandydat
        kandydat = _miesiac_poprzedni(kandydat)
    return None


def _zrodlo_szacunku_kwartalnego(
    cfg: Konfiguracja, okres: str, zamkniety: Callable[[str], bool]
) -> str | None:
    """Ostatni zamknięty koniec kwartału (marzec, czerwiec, wrzesień, grudzień) przed `okres`, nie wcześniej niż
    miesiąc rozpoczęcia księgi, albo `None`. Zaliczka kwartalna i VAT kwartalny płacone są tylko po końcu kwartału,
    więc kwota z miesiąca środkowego to zero albo brak pozycji, a nie wzorzec."""
    start = cfg.data_rozpoczecia.strftime("%Y-%m")
    kandydat = _miesiac_poprzedni(okres)
    while kandydat >= start:
        if zaliczki_sposob.koniec_kwartalu(kandydat) and zamkniety(kandydat):
            return kandydat
        kandydat = _miesiac_poprzedni(kandydat)
    return None


def _wplaty_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    na_dzien: date,
    *,
    tryb: Literal["okno", "szacunek"],
) -> tuple[tuple[WplataPrognozy, ...], tuple[PozycjaBezKwoty, ...], str]:
    """Wpłaty miesiąca `okres` z `zobowiazania_miesiaca` w jednym z dwóch
    trybów.

    `okno` bierze wpłaty z terminem w prognozie, pomija już opłacone i
    wpłatę bez terminu (zaliczka CIT bez kartoteki — `uslugi.rozliczenie
    ._zobowiazanie_cit` nie daje jej ani terminu) kieruje na listę „bez
    kwoty". `szacunek` bierze kwoty miesiąca jako wzorzec szacunku:
    bez filtra okien i z pozycjami opłaconymi, bo kwota należna jest
    źródłem szacunku niezależnie od tego, czy ją już wpłacono.

    Odmowa całego wyliczenia `zobowiazania_miesiaca` (`bledy.PodatkiError`) zwraca
    pusty wynik i `powod`: pozycje tego miesiąca nie idą ani do wpłat, ani do
    „bez kwoty”, a powód trafia do `powody` wołającego. Pozycja z kwotą nieznaną
    (odmowa PIT, składki albo DRA, VAT bez profilu) to nie odmowa miesiąca: idzie dalej,
    z terminem albo bez terminu do „bez kwoty”, z własnym powodem. Inne wyjątki nie są
    łapane, więc błąd programu leci w górę."""
    try:
        platnosci = uslugi_rozliczenie.zobowiazania_miesiaca(
            cfg, conn, okres, dzisiaj=na_dzien
        )
    except PodatkiError as blad:
        return (), (), str(blad)

    wplaty: list[WplataPrognozy] = []
    bez_kwoty: list[PozycjaBezKwoty] = []
    for pozycja in platnosci.pozycje:
        # Zaliczka kwartalna płatna jest tylko po końcu kwartału: w pozostałych miesiącach nie ma wpłaty,
        # więc pozycji z kwotą 0 zł nie ma w oknie ani w szacunku. CIT jest wyjątkiem: jego pozycja istnieje
        # tylko w miesiącach kalendarza zaliczek, a ostatni, niepełny kwartał roku obrotowego (np. kwiecień przy
        # roku do 30.04) jest płatny poza końcem kwartału kalendarzowego.
        # Pozycja bez kwoty (odmowa silnika, np. bramka art. 22k przy zaliczce PIT) nie jest zerem: w miesiącu 1 albo 2
        # kwartału zostaje na liście „bez kwoty” z powodem, a nie znika razem z pozycją bez wpłaty.
        if (
            pozycja.kwartalna
            and pozycja.rodzaj != podatki_wplaty.RODZAJ_ZALICZKA_CIT
            and pozycja.kwota is not None
            and not zaliczki_sposob.koniec_kwartalu(okres)
        ):
            continue
        if tryb == "szacunek":
            # Wzór szacunku to kwota należna za miesiąc. Tam, gdzie `kwota` może nieść też zaległość z
            # wcześniejszych miesięcy (CIT, liczony narastająco), bierze się `kwota_za_miesiac`.
            kwota_wzorca = pozycja.kwota_za_miesiac if pozycja.kwota_za_miesiac is not None else pozycja.kwota
            if pozycja.termin == "" or kwota_wzorca is None:
                continue
            wplaty.append(
                WplataPrognozy(
                    nazwa=pozycja.nazwa.split(" — ")[0],
                    okres=okres,
                    termin=date.fromisoformat(pozycja.termin),
                    okno="90",
                    kwota=kwota_wzorca,
                    zaplacono=pozycja.zaplacono,
                    pozostalo=kwota_wzorca,
                    szacunek=False,
                    status=pozycja.status,
                    odbiorca=pozycja.odbiorca,
                    rachunek=pozycja.rachunek,
                    tytul_przelewu=pozycja.tytul_przelewu,
                    kwota_tekst=f"{formatuj_kwote(kwota_wzorca)} zł",
                    pozostalo_tekst=f"{formatuj_kwote(kwota_wzorca)} zł",
                    z_listy_plac=pozycja.rodzaj in uslugi_rozliczenie.RODZAJE_PLATNIKA,
                )
            )
            continue
        if pozycja.termin == "":
            # `nazwa` niesie powód odmowy za „ — ” (`rozliczenie._zobowiazanie_bez_kwoty`), a ten sam powód idzie za
            # dwukropkiem. Bez zdjęcia sufiksu powód stałby w opisie dwa razy, a nazwa podatku nie byłaby na początku.
            nazwa_podatku = pozycja.nazwa
            sufiks = f" — {pozycja.powod_braku_kwoty}"
            if pozycja.powod_braku_kwoty and nazwa_podatku.endswith(sufiks):
                nazwa_podatku = nazwa_podatku[: -len(sufiks)]
            opis = f"{nazwa_podatku} za {okres}"
            if pozycja.powod_braku_kwoty:
                opis += f": {pozycja.powod_braku_kwoty}"
            bez_kwoty.append(PozycjaBezKwoty(rodzaj="wpłata", opis=opis, termin=None))
            continue
        termin = date.fromisoformat(pozycja.termin)
        okno_terminu = _okno_terminu(termin, na_dzien)
        if okno_terminu in ("po terminie", "dalej"):
            continue
        kwota_nalezna = pozycja.kwota
        # Zobowiązanie 0,00 zł dostaje status „oplacone” (`_status_zobowiazania`), ale nie ma czego
        # wpłacić: zostaje na liście z kwotą 0,00 zł. Pomijane są tylko opłacone zobowiązania dodatnie.
        if pozycja.status == "oplacone" and (kwota_nalezna or Decimal("0")) > 0:
            continue
        if (
            pozycja.rodzaj == podatki_wplaty.RODZAJ_ZALICZKA_CIT
            and kwota_nalezna is not None
            and pozycja.kwota_za_miesiac is not None
        ):
            # Zaliczka CIT zamkniętego miesiąca niesie kwotę narastająco, czyli z zaległymi zaliczkami poprzednich miesięcy.
            # Te zaległości są już w `zaleglosci` jako „po terminie”, więc do okna wchodzi tylko rata tego miesiąca,
            # a nie więcej niż kwota narastająco (nadpłata wcześniejszych miesięcy nadal ją zmniejsza). Zapłacona rata nie
            # wchodzi do okna, tak jak zobowiązanie „oplacone”.
            rata = min(kwota_nalezna, pozycja.kwota_za_miesiac)
            if rata > 0 and rata <= (pozycja.zaplacono or Decimal("0")):
                continue
            kwota_nalezna = rata
        pozostalo = (
            max(kwota_nalezna - (pozycja.zaplacono or Decimal("0")), Decimal("0"))
            if kwota_nalezna is not None
            else None
        )
        wplaty.append(
            WplataPrognozy(
                nazwa=pozycja.nazwa,
                okres=okres,
                termin=termin,
                okno=okno_terminu,
                kwota=kwota_nalezna,
                zaplacono=pozycja.zaplacono,
                pozostalo=pozostalo,
                szacunek=False,
                status=pozycja.status,
                odbiorca=pozycja.odbiorca,
                rachunek=pozycja.rachunek,
                tytul_przelewu=pozycja.tytul_przelewu,
                kwota_tekst=(
                    f"{formatuj_kwote(kwota_nalezna)} zł"
                    if kwota_nalezna is not None
                    else ""
                ),
                pozostalo_tekst=(
                    f"{formatuj_kwote(pozostalo)} zł" if pozostalo is not None else ""
                ),
                z_listy_plac=pozycja.rodzaj in uslugi_rozliczenie.RODZAJE_PLATNIKA,
                kwartalna=pozycja.kwartalna,
            )
        )
    return tuple(wplaty), tuple(bez_kwoty), ""


def _wplaty_prognozy(
    cfg: Konfiguracja, conn: sqlite3.Connection, na_dzien: date
) -> tuple[tuple[WplataPrognozy, ...], tuple[PozycjaBezKwoty, ...], tuple[str, ...]]:
    """Wpłaty podatków i ZUS z terminami w obu oknach.

    Każdy miesiąc, którego wpłata może wpaść w prognozę, dostaje odczyt
    stanu zamknięcia (`_zamknietosc_okresu`, pamiętany w przebiegu) i
    wpłat (`zobowiazania_miesiaca`). Dla miesiąca otwartego kwoty są szacunkiem
    z ostatniego ZAMKNIĘTEGO miesiąca (`_zrodlo_szacunku`), a brak takiego
    miesiąca albo odmowa silnika w źródle zdejmuje pozycję do „bez kwoty”
    z powodem. Podstawienie kwoty innego miesiąca przy odmowie silnika byłoby
    zgadywaniem, którego szacunek nie pokrywa. Miesiąc, który już minął, a nadal
    jest otwarty, zachowuje wyliczoną kwotę, gdy jest dodatnia i większa od szacunku
    albo gdy szacunku nie ma. Wyliczone 0,00 zł bez szacunku nie jest kwotą i idzie
    do „bez kwoty” z powodem."""
    zamkniete: dict[str, bool] = {}

    def zamkniety(okres: str) -> bool:
        if okres not in zamkniete:
            zamkniete[okres] = _zamknietosc_okresu(cfg, conn, okres)
        return zamkniete[okres]

    wplaty: list[WplataPrognozy] = []
    bez_kwoty: list[PozycjaBezKwoty] = []
    powody: list[str] = []
    # Wzorzec szacunku liczony raz na miesiąc źródłowy: dwa miesiące
    # otwarte dzielą to samo źródło, więc nie liczą go dwa razy.
    wzorce: dict[
        str, tuple[tuple[WplataPrognozy, ...], tuple[PozycjaBezKwoty, ...], str]
    ] = {}
    for okres in _okresy_do_prognozy(cfg, na_dzien):
        otwarty = not zamkniety(okres)
        wplaty_miesiaca, bez_kwoty_miesiaca, powod = _wplaty_miesiaca(
            cfg, conn, okres, na_dzien, tryb="okno"
        )
        bez_kwoty.extend(bez_kwoty_miesiaca)
        if powod:
            powody.append(f"Wpłaty za {okres}: {powod}")
            continue
        if not otwarty or not wplaty_miesiaca:
            wplaty.extend(wplaty_miesiaca)
            continue
        # Zobowiązania płatnika mają kwotę z zatwierdzonej listy, więc nie idą do szacunku:
        # miesiąc otwarty nie podmienia ich kwotą z zamkniętego miesiąca.
        wplaty.extend(p for p in wplaty_miesiaca if p.z_listy_plac)
        wplaty_miesiaca = tuple(p for p in wplaty_miesiaca if not p.z_listy_plac)
        # Miesiąc, który już minął, a nadal jest otwarty: wyliczona kwota z dokumentów idzie przed szacunkiem,
        # gdy jest od niego większa; bez szacunku zostaje sama wyliczona, jeśli jest dodatnia. Zero nie jest kwotą:
        # bez szacunku idzie na listę „bez kwoty” z powodem. Powód mówi, że miesiąc nie jest zamknięty.
        miniony = okres < _miesiac_daty(na_dzien)
        if miniony and wplaty_miesiaca:
            powody.append(f"Wpłaty za {okres}: miesiąc {okres} niezamknięty")
        for pozycja in wplaty_miesiaca:
            wyliczona = pozycja.kwota if miniony else None
            # Zaliczka kwartalna i VAT kwartalny szacuje się z ostatniego zamkniętego końca kwartału, nie z
            # miesiąca środkowego (tam kwoty nie ma). Pozostałe pozycje z ostatniego zamkniętego miesiąca.
            if pozycja.kwartalna:
                zrodlo = _zrodlo_szacunku_kwartalnego(cfg, okres, zamkniety)
                opis_zrodla = "zamkniętego końca kwartału"
            else:
                zrodlo = _zrodlo_szacunku(cfg, okres, zamkniety)
                opis_zrodla = "zamkniętego miesiąca"
            if zrodlo is None:
                # Brak zamkniętego miesiąca w księdze: nie ma z czego oszacować
                # kwoty, a stała z miesiąca otwartego byłaby zgadywaniem.
                if wyliczona is not None and wyliczona > 0:
                    wplaty.append(pozycja)
                    continue
                bez_kwoty.append(
                    PozycjaBezKwoty(
                        rodzaj="wpłata",
                        opis=(
                            f"{pozycja.nazwa} za {okres} — miesiąc otwarty, a w "
                            f"księdze nie ma {opis_zrodla}, z którego dałoby "
                            "się ją oszacować; zamknij miesiąc w kroku 7"
                        ),
                        termin=pozycja.termin,
                    )
                )
                continue

            if zrodlo not in wzorce:
                wzorce[zrodlo] = _wplaty_miesiaca(cfg, conn, zrodlo, na_dzien, tryb="szacunek")
            wplaty_zrodla, _, powod_zrodla = wzorce[zrodlo]
            if powod_zrodla:
                # Odmowa silnika w miesiącu źródłowym: pozycja zostaje bez kwoty
                # z tym powodem, bez cofania się do starszego miesiąca.
                if wyliczona is not None and wyliczona > 0:
                    wplaty.append(pozycja)
                    continue
                bez_kwoty.append(
                    PozycjaBezKwoty(
                        rodzaj="wpłata",
                        opis=(
                            f"{pozycja.nazwa} za {okres} — miesiąc otwarty, a "
                            f"kwoty miesiąca {zrodlo} nieznane: {powod_zrodla}"
                        ),
                        termin=pozycja.termin,
                    )
                )
                continue
            wzor = next(
                (w for w in wplaty_zrodla if w.nazwa == pozycja.nazwa.split(" — ")[0]), None
            )
            if wzor is None or wzor.kwota is None:
                if wyliczona is not None and wyliczona > 0:
                    wplaty.append(pozycja)
                    continue
                bez_kwoty.append(
                    PozycjaBezKwoty(
                        rodzaj="wpłata",
                        opis=(
                            f"{pozycja.nazwa} za {okres} — miesiąc otwarty, a "
                            f"{zrodlo} nie ma kwoty tej wpłaty (szacunek niemożliwy)"
                        ),
                        termin=pozycja.termin,
                    )
                )
                continue
            if wyliczona is not None and wyliczona > wzor.kwota:
                wplaty.append(pozycja)
                continue
            zaplacono = pozycja.zaplacono or Decimal("0")
            pozostalo = max(wzor.kwota - zaplacono, Decimal("0"))
            wplaty.append(
                WplataPrognozy(
                    nazwa=pozycja.nazwa,
                    okres=pozycja.okres,
                    termin=pozycja.termin,
                    okno=pozycja.okno,
                    kwota=wzor.kwota,
                    zaplacono=zaplacono if zaplacono > 0 else None,
                    pozostalo=pozostalo,
                    szacunek=True,
                    status=pozycja.status,
                    odbiorca=pozycja.odbiorca,
                    rachunek=pozycja.rachunek,
                    tytul_przelewu=pozycja.tytul_przelewu,
                    kwota_tekst=f"{formatuj_kwote(wzor.kwota)} zł",
                    pozostalo_tekst=f"{formatuj_kwote(pozostalo)} zł",
                    okres_zrodla=zrodlo,
                    szacunek_tekst=(
                        f"szacunek z ostatniego zamkniętego miesiąca ({zrodlo})"
                    ),
                    z_listy_plac=pozycja.z_listy_plac,
                )
            )
    wplaty.sort(key=lambda w: (w.termin, w.nazwa, w.okres))
    return tuple(wplaty), tuple(bez_kwoty), tuple(powody)


def _zaleglosci_prognozy(
    cfg: Konfiguracja, conn: sqlite3.Connection, na_dzien: date
) -> tuple[tuple[WplataPrognozy, ...], tuple[PozycjaBezKwoty, ...], tuple[str, ...]]:
    """Zaległości jako wpłaty „po terminie" (kwotowe) i pozycje bez
    kwoty (złożenia). Zaległość kwotowa jest płatna natychmiast, więc
    do prognozy wchodzi jak wydatek okna 30 dni."""
    raport = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=na_dzien)
    wplaty: list[WplataPrognozy] = []
    bez_kwoty: list[PozycjaBezKwoty] = []
    for z in raport.pozycje:
        # Pozycja samych odsetek (zaliczki do dnia złożenia zeznania) ma `brakuje` 0, więc płatna jest odsetkami.
        # Bez kwoty (odmowa wyliczenia odsetek) zostaje z powodem w `bez_kwoty`, nie jako 0 zł.
        kwota = z.odsetki if z.czego_brak == "odsetki" else z.brakuje
        if not kwota:
            bez_kwoty.append(
                PozycjaBezKwoty(rodzaj="zaległość", opis=z.zdanie, termin=z.termin)
            )
            continue
        wplaty.append(
            WplataPrognozy(
                nazwa=(
                    f"{z.obowiazek}: odsetki (po terminie)"
                    if z.czego_brak == "odsetki"
                    else f"{z.obowiazek} (po terminie)"
                ),
                okres=z.okres,
                termin=z.termin,
                okno="po terminie",
                kwota=kwota,
                zaplacono=None,
                pozostalo=kwota,
                szacunek=False,
                status="po terminie",
                odbiorca="",
                rachunek="",
                tytul_przelewu="",
                kwota_tekst=f"{formatuj_kwote(kwota)} zł",
                pozostalo_tekst=f"{formatuj_kwote(kwota)} zł",
                poza_suma=z.obowiazek == uslugi_zaleglosci.OBOWIAZEK_SKLADKA_ZDROWOTNA,
            )
        )
    return (
        tuple(wplaty),
        tuple(bez_kwoty),
        tuple(f"{n.obowiazek}: {n.powod}" for n in raport.nie_sprawdzono),
    )


def _naleznosci_prognozy(
    conn: sqlite3.Connection, na_dzien: date
) -> tuple[NaleznoscPrognozy, ...]:
    """Nieopłacone faktury sprzedaży z terminem z dokumentu, ułożone do
    okien. Źródło jedno: raport rozrachunków, ten sam co `bank
    rozrachunki` — prognoza nie pisze tego zapytania drugi raz."""
    raport = bank_rozrachunki.zbuduj_raport(conn, na_dzien)
    wynik: list[NaleznoscPrognozy] = []
    for f in raport.nieoplacone_faktury:
        wynik.append(
            NaleznoscPrognozy(
                numer=f.numer,
                kontrahent=f.nabywca_nazwa,
                brutto=f.do_zaplaty,
                brutto_tekst=_kwota_w_walucie(f.do_zaplaty, f.waluta),
                waluta=f.waluta,
                termin=f.termin_platnosci,
                okno=_okno_terminu(f.termin_platnosci, na_dzien),
                powod_bez_terminu=f.powod_bez_terminu,
                uwaga_pokrycia=f.uwaga_pokrycia,
            )
        )
    wynik.sort(key=lambda n: (n.termin or date.max, n.numer))
    return tuple(wynik)


def _okno_terminu(termin: date | None, na_dzien: date) -> OknoTerminu:
    """Okno prognozy, w którym wpada płatność z terminem `termin`."""
    if termin is None:
        return "bez terminu"
    if termin < na_dzien:
        return "po terminie"
    if termin <= na_dzien + timedelta(days=OKNO_KROTKIE_DNI):
        return "30"
    if termin <= na_dzien + timedelta(days=HORYZONT_DNI):
        return "90"
    return "dalej"


def _termin_zakupu(
    conn: sqlite3.Connection, faktura_zakupu_id: int
) -> tuple[date | None, str | None]:
    """Termin płatności faktury zakupu z dokumentu KSeF albo powód jego
    braku. Odmowa odczytu (brak pliku, zły XML, brak elementu) zostaje
    powodem na liście, nie wyjątkiem i nie podstawioną datą."""
    try:
        termin = faktury_odtworz.termin_platnosci_zakupu_z_xml(conn, faktura_zakupu_id)
    except (ValueError, OSError) as blad:
        return None, str(blad)
    if termin is None:
        return None, "faktura nie ma elementu TerminPlatnosci w XML"
    return termin, None


def _zakupy_prognozy(
    conn: sqlite3.Connection, na_dzien: date
) -> tuple[ZakupNieoplaccony, ...]:
    """Nieopłacone faktury zakupu: bez pominięcia i z resztą do zapłaty po wpłatach z wyciągu, przydziałach
    rozdziału, gotówce i ręcznych zapłatach kasowych (`bank.rozrachunki.reszta_zakupu_do_zaplaty`). Częściowo
    zapłacona faktura w złotych zostaje z resztą, a znika dopiero przy zerze. Faktura wycofana (art. 17) nie jest
    zobowiązaniem i nie wchodzi do prognozy. Termin czyta z dokumentu KSeF (`_termin_zakupu`), tak jak raport
    rozrachunków czyta termin sprzedaży; bez terminu nie ma daty.
    Korekta bez własnej płatności wchodzi w należność faktury, którą koryguje, tak jak w sprzedaży
    (`bank.rozrachunki`): jedna pozycja z kwotą obu dokumentów (po zapłatach pierwotnej) i terminem pierwotnej.
    Korekta zerująca należność niezapłaconej faktury znika z prognozy; korekta większa od faktury zostaje osobno,
    jak nadpłata. Zapłata równa należności po korekcie znika z prognozy, a zapłata większa daje jedną pozycję z
    ujemną różnicą."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT id, nr_ksef, numer_faktury, sprzedawca_nazwa, waluta
          FROM faktura_zakupu AS f
         WHERE f.anulowany_powod IS NULL
           AND NOT EXISTS (
                   SELECT 1 FROM pominiecie_faktury_zakupu AS p
                    WHERE p.faktura_zakupu_id = f.id
               )
         ORDER BY f.data_wystawienia, f.id
        """
    ).fetchall()
    # Kwota wiersza (`kwota_wiersza_zakupu`): wiersz RR z kwotą z chwili zapłaty. Rozliczona korekta wchodzi
    # osobnym wierszem VATRRK, więc kwota nie zawiera jej drugi raz.
    brutto_po_id = {int(w["id"]): rv_model.kwota_wiersza_zakupu(conn, int(w["id"])) for w in wiersze}
    waluty = {int(w["id"]): str(w["waluta"]) for w in wiersze}
    wlaczone: dict[int, Decimal] = {}
    pominiete: set[int] = set()
    kandydaci = [bank_rozrachunki.KandydatZakupu(int(w["id"]), w["nr_ksef"], str(w["waluta"])) for w in wiersze]
    for pierwotna_id, wszystkie in bank_rozrachunki.korekty_zakupu(conn, kandydaci).items():
        # Korekta z własną zapłatą liczy się osobno.
        korekty = [k for k in wszystkie if not bank_rozrachunki.ma_zaplate_zakupu(conn, k)]
        if not korekty:
            continue
        naleznosc = brutto_po_id[pierwotna_id] + sum((brutto_po_id[k] for k in korekty), Decimal("0"))
        # Saldo liczy się z należności po korekcie, więc zapłata równa należności zeruje całą grupę. Bez zapłat
        # saldo to sama należność, także ujemna, gdy korekta jest większa od faktury.
        saldo = bank_rozrachunki.saldo_zakupu_do_zaplaty(conn, pierwotna_id, naleznosc, waluty[pierwotna_id])
        kwota = saldo.saldo
        if kwota is None:
            # Saldo nieznane („nie wiadomo, ile zostało”): zapłaty w walucie obcej nie odejmują się w prognozie,
            # więc faktura i korekty zostają osobno, a wiersz pokazuje brutto z uwagą.
            continue
        if kwota == 0:
            pominiete.add(pierwotna_id)
            # Zero z rozliczenia w księgach faktury walutowej zostawia korekty osobnymi pozycjami, jak przy sprzedaży.
            if not saldo.zamkniete_w_ksiegach:
                pominiete.update(korekty)
        elif kwota > 0 and brutto_po_id[pierwotna_id] > 0:
            wlaczone[pierwotna_id] = kwota
            pominiete.update(korekty)
        elif kwota < 0 and bank_rozrachunki.ma_zaplate_zakupu(conn, pierwotna_id):
            # Nadpłata: zapłaty przekraczają należność po korekcie. Jedna pozycja z ujemną różnicą; sama faktura
            # bez odjęcia zapłat pokazałaby kwotę do zapłaty, której nie ma.
            wlaczone[pierwotna_id] = kwota
            pominiete.update(korekty)
    wynik: list[ZakupNieoplaccony] = []
    for w in wiersze:
        if int(w["id"]) in pominiete:
            continue
        brutto = wlaczone.get(int(w["id"]))
        niepewne = False
        if brutto is None:
            brutto = bank_rozrachunki.reszta_zakupu_do_zaplaty(
                conn, int(w["id"]), brutto_po_id[int(w["id"])], str(w["waluta"])
            )
            if brutto is not None and str(w["waluta"]).strip().upper() != "PLN":
                niepewne = bank_rozrachunki.saldo_zakupu_do_zaplaty(
                    conn, int(w["id"]), brutto_po_id[int(w["id"])], str(w["waluta"])
                ).uwaga is not None
        if brutto is None:
            continue
        termin, powod = _termin_zakupu(conn, int(w["id"]))
        wynik.append(
            ZakupNieoplaccony(
                numer=str(w["numer_faktury"]),
                sprzedawca=str(w["sprzedawca_nazwa"] or ""),
                brutto=brutto,
                brutto_tekst=_kwota_w_walucie(brutto, str(w["waluta"]))
                + (", zapłata nieprzeliczona na walutę faktury" if niepewne else ""),
                waluta=str(w["waluta"]),
                termin=termin,
                okno=_okno_terminu(termin, na_dzien),
                powod_bez_terminu=powod,
            )
        )
    return tuple(wynik)


def _terminy_bez_kwoty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    na_dzien: date,
    wplaty: tuple[WplataPrognozy, ...],
    bez_kwoty_wplat: tuple[PozycjaBezKwoty, ...],
) -> tuple[PozycjaBezKwoty, ...]:
    """Terminy obowiązków podmiotu w prognozie, których wpłata już nie
    nazywa: złożenia deklaracji, CIT-8, sprawozdanie finansowe i inne
    terminy z `uslugi.skrzynka.terminy_podmiotu`. Termin z pozycją
    wpłaty tego samego dnia odpada — deadline jest wtedy widoczny przy
    kwocie, a drugi wiersz o tym samym dniu uczyłby przewijania bez
    czytania."""
    koniec_90 = na_dzien + timedelta(days=HORYZONT_DNI)
    # Dzień wpłaty bez kwoty też jest zajęty: inaczej ten sam termin wróci
    # jako osobny wiersz „termin” i zawyży licznik pozycji bez kwoty.
    zajete_dni = {w.termin for w in wplaty} | {
        p.termin for p in bez_kwoty_wplat if p.termin is not None
    }
    wynik: list[PozycjaBezKwoty] = []
    for termin in uslugi_skrzynka.terminy_podmiotu(cfg, conn, na_dzien, po_terminie=False):
        if termin.data > koniec_90 or termin.data in zajete_dni:
            continue
        przesuniecie = (
            f" (przesunięty z {termin.data_ustawowa.strftime('%d.%m.%Y')}, "
            "bo termin ustawowy przypadał w dzień wolny)"
            if termin.data != termin.data_ustawowa
            else ""
        )
        wynik.append(
            PozycjaBezKwoty(
                rodzaj="termin",
                opis=f"{termin.opis}{przesuniecie}",
                termin=termin.data,
            )
        )
    wynik.sort(key=lambda p: (p.termin or date.max, p.opis))
    return tuple(wynik)


def _platnik_ze_skladkami(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy płatnik ma kogo zgłosić w DRA za `okres`: ta sama reguła co w `uslugi.zus.dra_za_okres`."""
    return place_kartoteka.czy_platnik_skladek(conn, okres)


def _okresy_bez_listy_platnika(
    cfg: Konfiguracja, conn: sqlite3.Connection, na_dzien: date
) -> tuple[str, ...]:
    """Miesiące w horyzoncie, za które płatnik ma kogo zgłosić w DRA, a nie ma zatwierdzonej listy płac z wypłatą.
    Zaliczka PIT-4 i składki pracowników idą tylko z takiej listy (`uslugi.rozliczenie._zobowiazania_platnika`),
    więc te miesiące nie są w sumach. Prognoza mówi o tym wprost, zamiast milczeć."""
    zatwierdzone = {
        lista.data_wyplaty.strftime("%Y-%m")
        for lista in place_lista.lista_list(conn)
        if lista.status == place_lista.STATUS_ZATWIERDZONA
    }
    return tuple(
        okres
        for okres in _okresy_do_prognozy(cfg, na_dzien)
        if okres not in zatwierdzone and _platnik_ze_skladkami(conn, okres)
    )


def _najwczesniejsza_wplata_platnika(okres: str) -> date:
    """Najwcześniejszy termin wpłaty z zobowiązań płatnika za `okres`: DRA płatna do 15. dnia następnego miesiąca."""
    rok, mies = int(okres[:4]), int(okres[5:7])
    return date(rok + 1, 1, 15) if mies == 12 else date(rok, mies + 1, 15)


def _okno(
    etykieta: str,
    na_dzien: date,
    do_dnia: date,
    saldo_razem: Decimal | None,
    wplaty: tuple[WplataPrognozy, ...],
    naleznosci: tuple[NaleznoscPrognozy, ...],
    zakupy: tuple[ZakupNieoplaccony, ...],
    bez_kwoty: tuple[PozycjaBezKwoty, ...],
    bez_listy: tuple[str, ...],
) -> OknoPrognozy:
    """Sumy jednego okna: wpływy z należności z kwotą i terminem w
    oknie, wydatki z wpłat (`pozostalo`, także szacunków i zaległości
    „po terminie"). Wszystko poza sumami wymienia się w `uzupelnienia`."""
    if etykieta == "30 dni":
        wplaty_okna = [
            w for w in wplaty if w.okno in ("30", "po terminie") and not w.poza_suma
        ]
        naleznosci_okna = [n for n in naleznosci if n.okno == "30"]
        zakupy_sumy: tuple[OknoTerminu, ...] = ("30",)
        zakupy_obce: tuple[OknoTerminu, ...] = ("30", "po terminie")
    else:
        wplaty_okna = [
            w for w in wplaty if w.okno in ("30", "90", "po terminie") and not w.poza_suma
        ]
        naleznosci_okna = [n for n in naleznosci if n.okno in ("30", "90")]
        zakupy_sumy = ("30", "90")
        zakupy_obce = ("30", "90", "po terminie")
    # Należność z uwagą o pokryciu nie wchodzi do sumy: program nie wie, ile wpłata pokryła.
    z_uwaga = [n for n in naleznosci_okna if n.uwaga_pokrycia is not None]
    naleznosci_okna = [n for n in naleznosci_okna if n.uwaga_pokrycia is None]
    # Zaległe według ksiąg stoją poza sumami obu okien: okno 90 jest
    # narastające i obejmuje 30, więc wyjątek nie może wypaść tylko z 30.
    zakupy_okna = [z for z in zakupy if z.waluta == "PLN" and z.okno in zakupy_sumy]
    zaleglosci = [z for z in zakupy if z.waluta == "PLN" and z.okno == "po terminie"]
    zaleglosci_ksiegi = sum((z.brutto for z in zaleglosci), Decimal("0"))
    # Zaległa składka zdrowotna: poza sumami obu okien, ta sama kwota w obu.
    zaleglosci_skladek_lista = [w for w in wplaty if w.poza_suma]
    zaleglosci_skladek = sum(
        (w.pozostalo for w in zaleglosci_skladek_lista if w.pozostalo is not None),
        Decimal("0"),
    )
    wplywy = sum(
        (n.brutto for n in naleznosci_okna if n.waluta == "PLN"), Decimal("0")
    )
    wydatki = sum(
        (w.pozostalo for w in wplaty_okna if w.pozostalo is not None), Decimal("0")
    ) + sum((z.brutto for z in zakupy_okna), Decimal("0"))
    prognoza = (
        saldo_razem + wplywy - wydatki if saldo_razem is not None else None
    )

    uzupelnienia: list[str] = []
    if saldo_razem is None:
        uzupelnienia.append("saldo startowe nieznane — prognoza niepoliczalna")
    bez_kwoty_wplat = [w for w in wplaty_okna if w.kwota is None]
    if bez_kwoty_wplat:
        uzupelnienia.append(
            "wpłaty bez kwoty ("
            + ", ".join(f"{w.nazwa} za {w.okres}" for w in bez_kwoty_wplat)
            + ") poza sumą"
        )
    pozycje_bez_kwoty = [
        p
        for p in bez_kwoty
        if p.termin is not None and na_dzien <= p.termin <= do_dnia
    ]
    if pozycje_bez_kwoty:
        uzupelnienia.append(
            f"Pozycje bez kwoty (złożenia i terminy obowiązków) w oknie: "
            f"{len(pozycje_bez_kwoty)} — poza sumą"
        )
    uzupelnienia.append(
        f"zaległe według ksiąg: {formatuj_kwote(zaleglosci_ksiegi)} zł "
        f"(liczba faktur: {len(zaleglosci)}) poza sumą — faktury zakupu z terminem przed "
        "dniem prognozy bez dopasowanej pozycji wyciągu; mogły być opłacone "
        "poza wyciągiem"
    )
    uzupelnienia.append(
        f"zaległa składka zdrowotna: {formatuj_kwote(zaleglosci_skladek)} zł "
        f"(liczba okresów: {len(zaleglosci_skladek_lista)}) poza sumą: składka "
        "po terminie bez wpłaty w ewidencji; mogła być opłacona poza programem"
    )
    bez_listy_okna = [o for o in bez_listy if _najwczesniejsza_wplata_platnika(o) <= do_dnia]
    if bez_listy_okna:
        uzupelnienia.append(
            "zaliczka PIT-4 i składki pracowników w DRA nieujęte w sumach, brak zatwierdzonej listy płac "
            "z wypłatą w miesiącu: " + ", ".join(bez_listy_okna)
        )
    obce_nalezn = [n for n in naleznosci_okna if n.waluta != "PLN"]
    if obce_nalezn:
        uzupelnienia.append(
            f"należności w walucie obcej w oknie ({len(obce_nalezn)}, "
            f"{_kwoty_wg_walut((n.waluta, n.brutto) for n in obce_nalezn)}) "
            "poza sumą: program nie przelicza ich kursem"
        )
    if z_uwaga:
        uzupelnienia.append(
            f"należności z uwagą o pokryciu w oknie ({len(z_uwaga)}, "
            f"{_kwoty_wg_walut((n.waluta, n.brutto) for n in z_uwaga)}) poza sumą: "
            + "; ".join(f"{n.numer}: {n.uwaga_pokrycia}" for n in z_uwaga)
        )
    bez_terminu = [z for z in zakupy if z.okno == "bez terminu"]
    if bez_terminu:
        uzupelnienia.append(
            f"faktury zakupu bez terminu w dokumencie ({len(bez_terminu)}, "
            f"{_kwoty_wg_walut((z.waluta, z.brutto) for z in bez_terminu)}) poza sumą"
        )
    bez_terminu_naleznosci = [n for n in naleznosci if n.okno == "bez terminu"]
    if bez_terminu_naleznosci:
        uzupelnienia.append(
            f"należności bez terminu płatności ({len(bez_terminu_naleznosci)}, "
            f"{_kwoty_wg_walut((n.waluta, n.brutto) for n in bez_terminu_naleznosci)}) poza sumą"
        )
    obce_zakupy = [z for z in zakupy if z.waluta != "PLN" and z.okno in zakupy_obce]
    if obce_zakupy:
        uzupelnienia.append(
            f"faktury zakupu w walucie obcej ({len(obce_zakupy)}, "
            f"{_kwoty_wg_walut((z.waluta, z.brutto) for z in obce_zakupy)}) "
            "poza sumą: program nie przelicza ich kursem"
        )
    if etykieta == "90 dni":
        po_terminie = [n for n in naleznosci if n.okno == "po terminie"]
        if po_terminie:
            uzupelnienia.append(
                f"należności po terminie ({len(po_terminie)}, "
                f"{_kwoty_wg_walut((n.waluta, n.brutto) for n in po_terminie)}) "
                "NIE wliczone — przyjście niepewne"
            )
        dalej_zakupy = [z for z in zakupy if z.okno == "dalej"]
        if dalej_zakupy:
            uzupelnienia.append(
                f"faktury zakupu dalej niż {do_dnia.strftime('%d.%m.%Y')} "
                f"({len(dalej_zakupy)}, "
                f"{_kwoty_wg_walut((z.waluta, z.brutto) for z in dalej_zakupy)}) "
                "poza prognozą"
            )
        dalej = [n for n in naleznosci if n.okno == "dalej"]
        if dalej:
            uzupelnienia.append(
                f"należności dalej niż {do_dnia.strftime('%d.%m.%Y')} "
                f"({len(dalej)}, "
                f"{_kwoty_wg_walut((n.waluta, n.brutto) for n in dalej)}) "
                "poza prognozą"
            )
    return OknoPrognozy(
        etykieta=etykieta,
        do_dnia=do_dnia,
        wplywy=wplywy,
        wydatki=wydatki,
        prognoza=prognoza,
        wplywy_tekst=f"{formatuj_kwote(wplywy)} zł",
        wydatki_tekst=f"{formatuj_kwote(wydatki)} zł",
        prognoza_tekst=(
            f"{formatuj_kwote(prognoza)} zł" if prognoza is not None else "—"
        ),
        zaleglosci_ksiegi=zaleglosci_ksiegi,
        zaleglosci_ksiegi_liczba=len(zaleglosci),
        zaleglosci_ksiegi_tekst=f"{formatuj_kwote(zaleglosci_ksiegi)} zł",
        zaleglosci_skladek=zaleglosci_skladek,
        zaleglosci_skladek_liczba=len(zaleglosci_skladek_lista),
        zaleglosci_skladek_tekst=f"{formatuj_kwote(zaleglosci_skladek)} zł",
        uzupelnienia=tuple(uzupelnienia),
    )


def prognoza_gotowki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, dzisiaj: date | None = None
) -> PrognozaGotowki:
    """Prognoza gotówki na 30 i 90 dni — czysty odczyt, patrz docstring
    modułu. `dzisiaj` jest jawnym dniem prognozy (domyślnie z zegara);
    testy podają dzień jawny, żeby wynik był powtarzalny."""
    na_dzien = dzisiaj if dzisiaj is not None else date.today()
    koniec_30 = na_dzien + timedelta(days=OKNO_KROTKIE_DNI)
    koniec_90 = na_dzien + timedelta(days=HORYZONT_DNI)

    salda, saldo_razem, saldo_powod = _salda(conn)
    wplaty, bez_kwoty_wplat, powody_wplat = _wplaty_prognozy(cfg, conn, na_dzien)
    zaleglosci_wplaty, bez_kwoty_zaleglosci, nie_sprawdzono = _zaleglosci_prognozy(
        cfg, conn, na_dzien
    )
    wplaty = tuple(
        sorted((*wplaty, *zaleglosci_wplaty), key=lambda w: (w.termin, w.nazwa, w.okres))
    )
    bez_kwoty = (*bez_kwoty_wplat, *bez_kwoty_zaleglosci)
    bez_kwoty_terminy = _terminy_bez_kwoty(
        cfg, conn, na_dzien, wplaty, bez_kwoty_wplat
    )
    bez_kwoty = (*bez_kwoty, *bez_kwoty_terminy)

    naleznosci = _naleznosci_prognozy(conn, na_dzien)
    zakupy = _zakupy_prognozy(conn, na_dzien)
    bez_listy = _okresy_bez_listy_platnika(cfg, conn, na_dzien)

    okno_30 = _okno(
        "30 dni",
        na_dzien,
        koniec_30,
        saldo_razem,
        wplaty,
        naleznosci,
        zakupy,
        bez_kwoty,
        bez_listy,
    )
    okno_90 = _okno(
        "90 dni",
        na_dzien,
        koniec_90,
        saldo_razem,
        wplaty,
        naleznosci,
        zakupy,
        bez_kwoty,
        bez_listy,
    )

    uwagi: list[str] = [
        "Kwoty wpłat pochodzą z rozliczenia miesiąca (`uslugi.rozliczenie"
        ".zobowiazania_miesiaca`), terminy obowiązków z tego samego źródła "
        "co Skrzynka i Pulpit; prognoza nie liczy podatku sama.",
    ]
    if saldo_powod:
        uwagi.append(saldo_powod)
    for saldo in salda:
        if saldo.waluta_nieustalona:
            uwagi.append(
                f"Rachunek {saldo.rachunek}: waluta rachunku nieustalona w "
                "kartotece, przyjęto zł; ustaw walutę w Rachunkach bankowych."
            )
    uwagi.extend(powody_wplat)
    uwagi.extend(nie_sprawdzono)

    return PrognozaGotowki(
        na_dzien=na_dzien,
        horyzont=koniec_90,
        salda=salda,
        saldo_razem=saldo_razem,
        saldo_razem_tekst=(
            f"{formatuj_kwote(saldo_razem)} zł" if saldo_razem is not None else "—"
        ),
        saldo_powod=saldo_powod,
        wplaty=wplaty,
        naleznosci=naleznosci,
        zakupy=zakupy,
        bez_kwoty=bez_kwoty,
        okno_30=okno_30,
        okno_90=okno_90,
        nie_sprawdzono=nie_sprawdzono,
        uwagi=tuple(uwagi),
    )
