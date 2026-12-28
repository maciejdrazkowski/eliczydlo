"""Podsumowanie miesiąca dla właściciela prostym językiem.

## Skąd liczby i czego tu NIE ma

Ten moduł nie liczy NICZEGO podatkowego od nowa. Każda kwota pochodzi
z funkcji, które program ma:

| wielkość | źródło |
|---|---|
| przychód, koszty miesiąca | `kpir.stan.stan_ksiegi` (te same sumy, które widzi Pulpit i `kpir status`) |
| dochód | różnica powyższych — dokładnie ta para kolumn, którą `kpir.kolumny.koszty_do_dochodu` nazywa kosztami do dochodu |
| kwoty narastająco | suma miesięcznych sum `stan_ksiegi` od stycznia do `okres` (ta sama metoda co wydruk księgi, `kpir.wydruk`) |
| podatki i składki z terminami i rachunkami | `uslugi.rozliczenie.platnosci_miesiaca` (krok 6 — ta sama pozycja co ekran Płatności) |
| wiersz sum „Do zapłaty” | `_sumy_zobowiazan`: należne, zapłacono i zostaje z tych samych pozycji po filtrze VAT, liczone raz |
| porównanie z poprzednim miesiącem | te same funkcje dla miesiąca poprzedniego |
| otwarte sprawy | `uslugi.skrzynka.skrzynka_pracy` |
| pozycja VAT (czy jest) | `podatki.profil.czynny_w_okresie`: czynny w którymkolwiek dniu okresu, a dla okresu trwającego do dziś; `None` (stanu nie umiał rozstrzygnąć) dostaje zdanie `TEKST_VAT_NIEUSTALONY`, zobowiązań nie dotyka |
| czy miesiąc jest zamknięty | `uslugi.zamkniecie_okresu.czy_miesiac_zamkniety` dla miesiąca i każdego wcześniejszego od początku roku (albo od rozpoczęcia działalności) — oznaczenie „wstępne" dostaje miesiąc, gdy którykolwiek z nich jest otwarty |

Tekst składa się z szablonów zdań (`tekst_podsumowania`) z liczb, które
dały powyższe funkcje. Żadnego modelu językowego tu nie ma i być nie
może: zdania muszą być identyczne przy każdym wywołaniu, bo porównuje je
złoty wzorzec w teście. Gdzie liczby nie ma, zdanie mówi dlaczego —
albo samą nazwą pozycji kroku 6 (odmowa wyliczenia jest częścią jej
nazwy), albo zdaniem w `DanePodsumowania.uwagi`.

## Jedno wejście

Jak `rozliczenie.stan_miesiaca`: funkcja `dane_podsumowania` odpowiada
jednemu podmiotowi i odmawia spółce bramą `uslugi.kpir.wymagaj_kpir`
(podsumowanie mówi o przychodzie, kosztach i dochodzie KPiR oraz
zaliczce PIT przedsiębiorcy — spółka nie ma żadnej z tych wielkości w
swoich księgach). Wersja dla ksiąg handlowych to osobna praca.

PDF idzie tym samym mechanizmem co inne wydruki programu (ReportLab,
te same czcionki co wydruk księgi, zapis atomowy i wpis w dzienniku
zdarzeń wzorem `uslugi.przelew_qr`). E-mail idzie maszyną SMTP z
`uslugi.mail` — przez kolejkę `uslugi.kolejka.zlec` ze strony, wprost z
okna i z wiersza poleceń, dokładnie jak `faktura_email`.
"""

from __future__ import annotations

import calendar
import hashlib
import io
import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape
from eliczydlo.bledy import KpirError, NieprawidloweDaneError, nazwa_bledu
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, formatuj_procent
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir.stan import StanKsiegi, stan_ksiegi
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import mail as uslugi_mail
from eliczydlo.uslugi import okres_dzialalnosci
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi.rozliczenie import ZobowiazanieDoZaplaty, liczebnik
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "DanePodsumowania",
    "KwotyKsiegi",
    "Porownanie",
    "SumyZobowiazan",
    "dane_podsumowania",
    "opis_wysylki",
    "sciezka_pdf",
    "tekst_podsumowania",
    "wyslij_email",
    "zapisz_pdf",
]

#: Okres to wyłącznie RRRR-MM — te same reguły co w `platnosci_miesiaca`.
_OKRES = re.compile(r"\d{4}-(0[1-9]|1[0-2])")

_MIESIACE = (
    "styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec",
    "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień",
)

#: Zdanie porównania jest gatunkowo neutralne („więcej/mniej/tyle
#: samo"), więc żadnej odmiany przymiotnika w szablonie nie ma.
_FORMY_ZMIANY = ("więcej", "mniej")

_CZCIONKI = Path(__file__).resolve().parent.parent / "faktury" / "czcionki"
_ZWYKLA = "IBMPlexSans-Regular"
_POGRUBIONA = "IBMPlexSans-SemiBold"


@dataclass(frozen=True)
class KwotyKsiegi:
    """Kwoty księgi miesiąca i narastająco od początku roku.

    `None` znaczy „wpisów nie ma”, nie zero: miesiąc bez wpisu w księdze
    nie ma przychodu, którego suma dałaby 0,00 zł twierdzeniem o
    obrocie — zdanie w tekście mówi, że wpisu nie ma.

    Ryczałt nie prowadzi KPiR: przychód to suma ewidencji ryczałtu, koszty i dochód są `None`,
    a `ryczalt` mówi tekstowi, żeby nie pisał o księdze."""

    przychod: Decimal | None
    koszty: Decimal | None
    dochod: Decimal | None
    przychod_narastajaco: Decimal | None
    koszty_narastajaco: Decimal | None
    dochod_narastajaco: Decimal | None
    ryczalt: bool = False


@dataclass(frozen=True)
class Porownanie:
    """Jedna wielkość teraz i w poprzednim miesiącu — wejście zdania
    „co się zmieniło". Powstaje TYLKO gdy obie strony są znane; brak
    porównania opisuje zdanie w `uwagi`."""

    nazwa: str
    teraz: Decimal
    wczesniej: Decimal


@dataclass(frozen=True)
class SumyZobowiazan:
    """Wiersz sum „Do zapłaty” z pozycji kroku 6 po filtrze VAT. Te same
    definicje co ekran Płatności: `zaplacono` to surowa suma wpłat, a
    `zostaje` to suma po pozycjach z max(należne − zapłacono, 0), więc
    nadpłata jednej pozycji nie zmniejsza zostaje innej. `nadplata` idzie
    do zdania tylko wtedy, gdy jest większa od zera."""

    nalezne: Decimal
    zaplacono: Decimal
    zostaje: Decimal
    nadplata: Decimal


@dataclass(frozen=True)
class DanePodsumowania:
    """Komplet podsumowania jednego miesiąca + gotowy tekst."""

    okres: str
    #: Dzień wytworzenia podsumowania. Zdanie o zamkniętym miesiącu podaje go,
    #: bo podatki i wpłaty, które ono opisuje, zmieniają się w czasie.
    stan_na: date
    #: `True` = liczby są WSTĘPNE: miesiąc otwarty ALBO kwoty narastająco
    #: obejmują otwarty wcześniejszy miesiąc roku.
    wstepne: bool
    #: `True` = SAM miesiąc jest zamknięty. Rozdziela powód `wstepne`,
    #: żeby pierwsze zdanie tekstu mówiło o prawdziwej przyczynie.
    miesiac_zamkniety: bool
    #: Miesiące przed `okres` (od początku roku albo od rozpoczęcia działalności),
    #: które nie są zamknięte, rosnąco. Zdanie o wstępności je wymienia, żeby
    #: właściciel wiedział, który miesiąc zamknąć.
    otwarte_wczesniejsze: tuple[str, ...]
    ksiega: KwotyKsiegi
    #: Pozycje kroku 6 (Płatności) — kwoty, terminy, odbiorcy i rachunki
    #: są w nich gotowe; pozycja z niepoliczoną kwotą niesie powód w
    #: nazwie (`rozliczenie._zobowiazanie_cit`).
    zobowiazania: tuple[ZobowiazanieDoZaplaty, ...]
    #: Wiersz sum „Do zapłaty” z pozycji po filtrze VAT. `None` = któraś kwota
    #: jest nieznana (zdanie pokazuje „—”), a `zobowiazania` puste nie ma zdania.
    sumy: SumyZobowiazan | None
    porownania: tuple[Porownanie, ...]
    porownania_zobowiazan: tuple[Porownanie, ...]
    #: Otwarte sprawy skrzynki pracy w kolejności `skrzynka_pracy`.
    sprawy: tuple[uslugi_skrzynka.PozycjaSkrzynki, ...]
    #: (źródło, komunikat) — źródła skrzynki, które się nie policzyły.
    bledy_zrodel: tuple[tuple[str, str], ...]
    #: Zdania o tym, CZEGO w podsumowaniu nie ma i dlaczego (porównania
    #: bez poprzednika, wyliczenia miesiąca, które się nie powtórzyły).
    uwagi: tuple[str, ...]
    #: Gotowy tekst (`tekst_podsumowania`) — ten sam dla CLI, okna,
    #: strony, PDF i listu.
    tekst: str

    @property
    def baner(self) -> str:
        """Jedno zdanie stanu dla banera okna i strony. Wybiera je z flag
        (`wstepne`, `miesiac_zamkniety`), nie z liczb, i jest jedynym miejscem
        z tym napisem, żeby okno i strona nie rozjechały się w treści."""
        if not self.wstepne:
            return f"Podsumowanie za {self.okres} — miesiąc zamknięty."
        if self.miesiac_zamkniety:
            return (
                f"Podsumowanie za {self.okres} jest WSTĘPNE — miesiąc zamknięty, "
                "ale kwoty od początku roku obejmują otwarte wcześniejsze miesiące."
            )
        return (
            f"Podsumowanie za {self.okres} jest WSTĘPNE — miesiąc nie jest "
            "zamknięty, liczby mogą się jeszcze zmienić."
        )


def nazwa_miesiaca(okres: str) -> str:
    """`2026-09` -> `wrzesień 2026`. Własna tabela: warstwa domenowa nie
    importuje klientów (`web.okres_miesiaca` ma swoją kopię dla strony),
    a napis miesiąca wchodzi do TEKSTU podsumowania, więc należy do
    szablonu zdań."""
    return f"{_MIESIACE[int(okres[5:7]) - 1]} {okres[:4]}"


def _poprzedni(okres: str) -> str:
    rok = int(okres[:4])
    miesiac = int(okres[5:7])
    if miesiac == 1:
        return f"{rok - 1:04d}-12"
    return f"{rok:04d}-{miesiac - 1:02d}"


def _wpis_miesiaca(
    stan: StanKsiegi, okres: str
) -> tuple[Decimal, Decimal] | None:
    """`(przychód, koszty)` miesiąca z `stan_ksiegi` albo `None`, gdy
    miesiąc nie ma wpisu. Przychodzi z krotki `stan.miesiace` bez
    liczenia czegokolwiek."""
    for m in stan.miesiace:
        if m.miesiac == okres:
            return (m.przychod, m.koszty)
    return None


def _kwoty_do_okresu(
    conn: sqlite3.Connection, okres: str
) -> tuple[Decimal | None, Decimal | None]:
    """`(przychód, koszty)` narastająco od stycznia roku `okres` do jego
    końca; `None`, gdy roku nie ma ani jednego wpisu. Suma miesięcznych
    sum `stan_ksiegi`, ta sama metoda co wydruk księgi; koszty to 12+13+16."""
    rok = int(okres[:4])
    stan = stan_ksiegi(conn, rok)
    przychod = Decimal("0")
    koszty = Decimal("0")
    znaleziono = False
    for m in stan.miesiace:
        if m.miesiac <= okres:
            przychod += m.przychod
            koszty += m.koszty
            znaleziono = True
    return (przychod, koszty) if znaleziono else (None, None)


def _suma_ewidencji(
    wiersze: tuple[uslugi_ryczalt.PrzychodRyczaltu, ...], *, od: str, do: str
) -> Decimal:
    """Suma kwot ewidencji ryczałtu o dacie uzyskania od miesiąca `od` do miesiąca `do` włącznie (`RRRR-MM`).
    Korekty mają minus, więc już są w sumie."""
    return sum(
        (w.kwota for w in wiersze if od <= w.data_uzyskania.isoformat()[:7] <= do),
        Decimal("0"),
    )


def _przychod_ryczaltu(conn: sqlite3.Connection, okres: str) -> Decimal:
    """Przychód miesiąca `okres` z ewidencji ryczałtu. Miesiąc bez wpisu daje zero: ewidencja nie ma wtedy kwoty,
    więc suma jest zerem, a nie brakiem."""
    wiersze = uslugi_ryczalt.ewidencja(conn, int(okres[:4])).wiersze
    return _suma_ewidencji(wiersze, od=okres, do=okres)


def _przychod_ryczaltu_do(conn: sqlite3.Connection, okres: str) -> Decimal:
    """Przychód ewidencji ryczałtu od stycznia roku `okres` do jego miesiąca włącznie."""
    rok = okres[:4]
    wiersze = uslugi_ryczalt.ewidencja(conn, int(rok)).wiersze
    return _suma_ewidencji(wiersze, od=f"{rok}-01", do=okres)


def _wczesniejsze_otwarte(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[str, ...]:
    """Miesiące (`RRRR-MM`, rosnąco) od początku roku `okres` (albo od
    rozpoczęcia działalności, jeśli ta jest późniejsza) PRZED `okres`, które
    nie są zamknięte, także puste. Zamknięcie miesiąca nie wymaga zamknięcia
    wcześniejszych, a pusty otwarty miesiąc może dostać wpis po wytworzeniu
    podsumowania i zmienić kwoty narastająco oraz zaliczkę PIT."""
    poczatek = max(f"{okres[:4]}-01", cfg.data_rozpoczecia.strftime("%Y-%m"))
    otwarte: list[str] = []
    miesiac = _poprzedni(okres)
    while miesiac >= poczatek:
        if not zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, miesiac):
            otwarte.append(miesiac)
        miesiac = _poprzedni(miesiac)
    return tuple(reversed(otwarte))


def _ostatni_dzien_okresu(okres: str) -> date:
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])


def _pierwszy_dzien_okresu(okres: str) -> date:
    return date(int(okres[:4]), int(okres[5:7]), 1)


def _porownanie(
    nazwa: str, teraz: Decimal | None, wczesniej: Decimal | None
) -> Porownanie | None:
    if teraz is None or wczesniej is None:
        return None
    return Porownanie(nazwa=nazwa, teraz=teraz, wczesniej=wczesniej)


def _porownania_zobowiazan(
    teraz: tuple[ZobowiazanieDoZaplaty, ...],
    wczesniej: tuple[ZobowiazanieDoZaplaty, ...],
) -> tuple[Porownanie, ...]:
    """Kwoty „do zapłaty" tego samego rodzaju zobowiązania w dwóch
    miesiącach. Rodzaj bez pary albo z niepoliczoną kwotą którejkolwiek
    strony nie dostaje porównania — program nie zgaduje różnicy z połowy
    danych."""
    klucze_wczesniej = {p.rodzaj: p for p in wczesniej}
    wynik: list[Porownanie] = []
    for pozycja in teraz:
        poprzednia = klucze_wczesniej.get(pozycja.rodzaj)
        if poprzednia is None or pozycja.kwota is None or poprzednia.kwota is None:
            continue
        wynik.append(
            Porownanie(
                nazwa=pozycja.nazwa, teraz=pozycja.kwota, wczesniej=poprzednia.kwota
            )
        )
    return tuple(wynik)


def _sprawdz_okres(cfg: Konfiguracja, okres: str, dzisiaj: date) -> None:
    """Odmowy PRZED jakimkolwiek liczeniem: zły napis, miesiąc sprzed
    rozpoczęcia działalności, miesiąc przyszły."""
    if not _OKRES.fullmatch(okres):
        raise NieprawidloweDaneError(
            f"Okres „{okres}” nie ma formatu RRRR-MM.",
            kod="podsumowanie.okres_format",
        )
    # Odmowa sprzed działalności — ta sama co w torze ZUS i wyliczeń.
    okres_dzialalnosci.sprawdz_okres_w_zakresie_dzialalnosci(cfg, okres)
    if okres > dzisiaj.strftime("%Y-%m"):
        raise KpirError(
            f"Miesiąc {okres} jeszcze się nie zaczął — podsumowania przyszłego "
            "miesiąca nie ma z czego złożyć.",
            kod="podsumowanie.okres_przyszly",
        )


def dane_podsumowania(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    dzisiaj: date | None = None,
) -> DanePodsumowania:
    """Komplet podsumowania miesiąca `okres` ('RRRR-MM') — czysty ODCZYT
    składający istniejące funkcje. `wstepne=True` dostaje miesiąc otwarty
    oraz miesiąc zamknięty, którego kwoty narastająco obejmują otwarty
    wcześniejszy miesiąc roku (`miesiac_zamkniety` rozstrzyga powód);
    spółka dostaje odmowę od bramy `wymagaj_kpir`, nie pół podsumowania.

    `dzisiaj` jest datą wytworzenia (testy podają własną; domyślnie
    zegar komputera). Awaria JEDNEGO źródła nie gasi podsumowania:
    wyliczenia kroku 6 i porównania z poprzednim miesiącem lecą do
    `uwagi` ze zdaniem dlaczego, jak awarie źródeł w `skrzynka_pracy`."""
    uslugi_kpir.wymagaj_kpir(cfg)
    dzisiaj = dzisiaj or date.today()
    _sprawdz_okres(cfg, okres, dzisiaj)

    zamkniety = zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, okres)
    rok = int(okres[:4])
    ryczalt = uslugi_rozliczenie.forma_ryczalt_okresu(cfg, conn, okres)
    otwarte_wczesniejsze = _wczesniejsze_otwarte(cfg, conn, okres)
    przychod_teraz: Decimal | None
    koszty_teraz: Decimal | None
    przychod_narastajaco: Decimal | None
    koszty_narastajaco: Decimal | None
    if ryczalt:
        # Ryczałt nie prowadzi KPiR: przychód to suma ewidencji, kosztów i dochodu ryczałt nie ma.
        przychod_teraz = _przychod_ryczaltu(conn, okres)
        koszty_teraz = None
        przychod_narastajaco = _przychod_ryczaltu_do(conn, okres)
        koszty_narastajaco = None
    else:
        wpis = _wpis_miesiaca(stan_ksiegi(conn, rok), okres)
        przychod_teraz, koszty_teraz = wpis if wpis is not None else (None, None)
        przychod_narastajaco, koszty_narastajaco = _kwoty_do_okresu(conn, okres)

    uwagi: list[str] = []
    if przychod_teraz is None:
        uwagi.append(
            "Księga nie ma żadnego wpisu w tym miesiącu — przychodu, kosztów "
            "i dochodu tego miesiąca nie ma czego podać."
        )
    dochod = (
        przychod_teraz - koszty_teraz
        if przychod_teraz is not None and koszty_teraz is not None
        else None
    )
    dochod_narastajaco = (
        przychod_narastajaco - koszty_narastajaco
        if przychod_narastajaco is not None and koszty_narastajaco is not None
        else None
    )

    # Krok 6 (podatki i składki z terminami i rachunkami). Awaria wyliczeń
    # NIE gasi podsumowania — kwoty księgi są niezależne od stawek.
    try:
        platnosci = uslugi_rozliczenie.zobowiazania_miesiaca(
            cfg, conn, okres, dzisiaj=dzisiaj
        )
        zobowiazania = platnosci.pozycje
    except Exception as blad:  # noqa: BLE001 — izolacja awarii jak w Skrzynce
        zobowiazania = ()
        uwagi.append(
            f"Podatków i składek do zapłaty nie wypisano, bo wyliczenia miesiąca "
            f"się nie powiodły: {nazwa_bledu(blad)}: {blad}"
        )

    # VAT tylko dla podatnika czynnego w KTÓRYMKOLWIEK dniu okresu (dla okresu,
    # który trwa, do dziś). Tri-stan `czynny_w_okresie`: False — pozycji VAT
    # nie ma i zdanie o tym niesie status z końca okresu; None — program nie
    # umiał rozstrzygnąć stanu VAT (okres częściowo bez profilu), więc
    # podsumowanie podaje tylko zdanie o tym, a zobowiązań nie dotyka: nie
    # zdejmuje pozycji VAT, której nie umie wykluczyć, i nie wymyśla jej.
    koniec = min(dzisiaj, _ostatni_dzien_okresu(okres))
    status_konca = uslugi_zwolnienie_vat.status_vat_na_dzien(cfg, conn, koniec)
    # Utrata zwolnienia (art. 113 ust. 5) i brak profilu nie wykluczają VAT w okresie:
    # od dnia utraty sprzedaż podlega VAT, a przy braku profilu nie wiadomo. Pozycję
    # VAT zdejmujemy tylko, gdy status końca okresu i brak czynności mówią o braku VAT.
    stan_vat = podatki_profil.czynny_w_okresie(
        cfg,
        conn,
        pierwszy_dzien=_pierwszy_dzien_okresu(okres),
        ostatni_dzien=koniec,
        od_dzialalnosci=cfg.data_rozpoczecia,
    )
    if status_konca == "utrata":
        stan_vat = True
    if status_konca == "nieustalony":
        uwagi.append(_zdanie_bez_vat(status_konca))
    elif stan_vat is False:
        uwagi.append(_zdanie_bez_vat(status_konca))
        if zobowiazania:
            zobowiazania = tuple(p for p in zobowiazania if p.rodzaj != wplaty.RODZAJ_VAT)
    elif stan_vat is None:
        uwagi.append(podatki_profil.TEKST_VAT_NIEUSTALONY)

    # Porównanie z poprzednim miesiącem — te same funkcje dla miesiąca
    # poprzedniego, więc porównanie pokazuje DOKŁADNIE te kwoty, które
    # podsumowanie tamtego miesiąca by pokazało.
    poprzedni = _poprzedni(okres)
    # Pierwszy miesiąc działalności nie ma poprzednika: wyliczenia za miesiąc
    # sprzed działalności odmawiają z przyczyny, która nie jest awarią.
    pierwszy_miesiac = cfg.data_rozpoczecia.strftime("%Y-%m") == okres
    stan_poprzedni = stan_ksiegi(conn, int(poprzedni[:4]))
    wpisy_poprzednie = _wpis_miesiaca(stan_poprzedni, poprzedni)
    porownania_ksiegi: list[Porownanie | None] = []
    if ryczalt:
        if pierwszy_miesiac:
            uwagi.append(
                "Porównania z poprzednim miesiącem nie ma — to pierwszy miesiąc "
                "działalności."
            )
        # Poprzedni miesiąc bierze przychód z tej formy, która w nim obowiązywała: z ewidencji ryczałtu, a gdy
        # była skala albo liniowy, z KPiR.
        elif uslugi_rozliczenie.forma_ryczalt_okresu(cfg, conn, poprzedni):
            porownania_ksiegi.append(_porownanie("Przychód", przychod_teraz, _przychod_ryczaltu(conn, poprzedni)))
        elif wpisy_poprzednie is not None:
            porownania_ksiegi.append(_porownanie("Przychód", przychod_teraz, wpisy_poprzednie[0]))
        else:
            uwagi.append(
                f"Porównania z poprzednim miesiącem nie ma, bo księga nie ma wpisów w {poprzedni}."
            )
    elif przychod_teraz is None or wpisy_poprzednie is None:
        if pierwszy_miesiac:
            uwagi.append(
                "Porównania z poprzednim miesiącem nie ma — to pierwszy miesiąc "
                "działalności."
            )
        elif wpisy_poprzednie is None:
            uwagi.append(
                f"Porównania z poprzednim miesiącem nie ma, bo księga nie ma "
                f"wpisów w {poprzedni}."
            )
        else:
            uwagi.append(
                f"Porównania z poprzednim miesiącem nie ma, bo księga nie ma "
                f"wpisów w {okres}."
            )
    else:
        porownania_ksiegi.append(_porownanie("Przychód", przychod_teraz, wpisy_poprzednie[0]))
        porownania_ksiegi.append(_porownanie("Koszty", koszty_teraz, wpisy_poprzednie[1]))
        porownania_ksiegi.append(
            _porownanie("Dochód z księgi", dochod, wpisy_poprzednie[0] - wpisy_poprzednie[1])
        )
    porownania = tuple(p for p in porownania_ksiegi if p is not None)

    porownania_zobowiazan: tuple[Porownanie, ...] = ()
    if not pierwszy_miesiac:
        try:
            platnosci_poprzednie = uslugi_rozliczenie.zobowiazania_miesiaca(
                cfg, conn, poprzedni, dzisiaj=dzisiaj
            )
            porownania_zobowiazan = _porownania_zobowiazan(
                zobowiazania, platnosci_poprzednie.pozycje
            )
        except Exception as blad:  # noqa: BLE001 — izolacja awarii jak wyżej
            uwagi.append(
                f"Porównania zobowiązań z poprzednim miesiącem nie ma, bo wyliczenia "
                f"za {poprzedni} się nie powiodły: {nazwa_bledu(blad)}: {blad}"
            )

    skrzynka = uslugi_skrzynka.skrzynka_pracy(
        cfg, conn, okres=okres, rok=rok, dzisiaj=dzisiaj
    )

    sumy = _sumy_zobowiazan(zobowiazania) if zobowiazania else None
    szkielet = DanePodsumowania(
        okres=okres,
        stan_na=dzisiaj,
        wstepne=not zamkniety or bool(otwarte_wczesniejsze),
        miesiac_zamkniety=zamkniety,
        otwarte_wczesniejsze=otwarte_wczesniejsze,
        ksiega=KwotyKsiegi(
            przychod=przychod_teraz,
            koszty=koszty_teraz,
            dochod=dochod,
            przychod_narastajaco=przychod_narastajaco,
            koszty_narastajaco=koszty_narastajaco,
            dochod_narastajaco=dochod_narastajaco,
            ryczalt=ryczalt,
        ),
        zobowiazania=zobowiazania,
        sumy=sumy,
        porownania=porownania,
        porownania_zobowiazan=porownania_zobowiazan,
        sprawy=skrzynka.pozycje,
        bledy_zrodel=skrzynka.bledy_zrodel,
        uwagi=tuple(uwagi),
        tekst="",
    )
    return replace(szkielet, tekst=tekst_podsumowania(szkielet))


def _wynik_ksiegi(kwota: Decimal) -> str:
    """„dochód z księgi”, a gdy koszty przerosły przychód — „strata z księgi”.
    Kwota idzie bez znaku, żeby minus nie wyglądał jak usterka programu."""
    if kwota < 0:
        return f"strata z księgi (przychód minus koszty): {formatuj_kwote(-kwota)} zł"
    return f"dochód z księgi (przychód minus koszty): {formatuj_kwote(kwota)} zł"


def _sumy_zobowiazan(pozycje: tuple[ZobowiazanieDoZaplaty, ...]) -> SumyZobowiazan | None:
    """Sumy z pozycji PO filtrze VAT, liczone raz tutaj. `None`, gdy którakolwiek
    kwota albo wpłata jest nieznana (`ZobowiazanieDoZaplaty.kwota` bywa None, np. w
    torze CIT): suma z nieznanym składnikiem nie jest sumą, więc zero by kłamało."""
    nalezne = zaplacono = zostaje = nadplata = Decimal("0")
    for pozycja in pozycje:
        if pozycja.kwota is None or pozycja.zaplacono is None:
            return None
        nalezne += pozycja.kwota
        zaplacono += pozycja.zaplacono
        zostaje += max(pozycja.kwota - pozycja.zaplacono, Decimal("0"))
        nadplata += max(pozycja.zaplacono - pozycja.kwota, Decimal("0"))
    return SumyZobowiazan(
        nalezne=nalezne, zaplacono=zaplacono, zostaje=zostaje, nadplata=nadplata
    )


def _zdanie_sumy(sumy: SumyZobowiazan | None) -> str:
    """Zdanie wiersza sum: należne razem, zapłacono, zostaje do zapłaty. Dopisek
    o nadpłacie tylko wtedy, gdy jakaś pozycja jest nadpłacona, bo inaczej
    należne minus zapłacono nie równa się zostaje i czytelnik szuka błędu."""
    if sumy is None:
        return "Do zapłaty: należne razem —, zapłacono —, zostaje do zapłaty —."
    zdanie = (
        f"Do zapłaty: należne razem {formatuj_kwote(sumy.nalezne)} zł, "
        f"zapłacono {formatuj_kwote(sumy.zaplacono)} zł, "
        f"zostaje do zapłaty {formatuj_kwote(sumy.zostaje)} zł."
    )
    if sumy.nadplata > 0:
        zdanie += (
            f" Nadpłata {formatuj_kwote(sumy.nadplata)} zł nie zmniejsza „zostaje” "
            "innych pozycji."
        )
    return zdanie


def _kwota_zmiany(kwota: Decimal) -> str:
    """Kwota w zdaniu porównania bez minusa: ujemny wynik to „strata”, tak jak
    w `_wynik_ksiegi`, żeby minus nie wyglądał jak usterka programu."""
    if kwota < 0:
        return f"strata {formatuj_kwote(-kwota)} zł"
    return f"{formatuj_kwote(kwota)} zł"


def _zdanie_zmiany(porownanie: Porownanie) -> str:
    """Jedno zdanie porównania: kwotowo, a przy niezerowej podstawie też
    procentowo (format z `core.kwoty.formatuj_procent`)."""
    roznica = porownanie.teraz - porownanie.wczesniej
    if roznica == 0:
        return (
            f"{porownanie.nazwa}: tyle samo co w poprzednim miesiącu "
            f"({_kwota_zmiany(porownanie.teraz)})."
        )
    kierunek = _FORMY_ZMIANY[0 if roznica > 0 else 1]
    procent = (
        f" (o {formatuj_procent(abs(roznica / porownanie.wczesniej))})"
        if porownanie.wczesniej > 0
        else ""
    )
    return (
        f"{porownanie.nazwa}: o {formatuj_kwote(abs(roznica))} zł {kierunek} niż "
        f"w poprzednim miesiącu ({_kwota_zmiany(porownanie.wczesniej)} -> "
        f"{_kwota_zmiany(porownanie.teraz)}){procent}."
    )


def _zdanie_zobowiazania(pozycja: ZobowiazanieDoZaplaty) -> str:
    """Jedno zdanie pozycji kroku 6: kwota, termin, rachunek, tytuł
    przelewu i stan wpłat. Pozycja z niepoliczoną kwotą nie dostaje ani
    terminu, ani rachunku (`rozliczenie._zobowiazanie_cit` nie podaje ich
    przy nieznanej kwocie), więc zdanie kończy się na nazwie z powodem."""
    if pozycja.kwota is None:
        return f"{pozycja.nazwa}: kwoty nie policzono, więc nie ma ani terminu, ani przelewu."
    czesci = [f"{pozycja.nazwa}: {pozycja.kwota_tekst}"]
    czesci.append(
        f"termin {pozycja.termin}" if pozycja.termin else "termin nieustalony"
    )
    zdanie = ", ".join(czesci) + "."
    if pozycja.rachunek:
        odbiorca = f" ({pozycja.odbiorca})" if pozycja.odbiorca else ""
        zdanie += f" Przelew na {pozycja.rachunek}{odbiorca}"
        if pozycja.tytul_przelewu:
            zdanie += f", tytuł: „{pozycja.tytul_przelewu}”"
        zdanie += "."
    if pozycja.status == "oplacone":
        zdanie += f" Zapłacono: {pozycja.zaplacono_tekst} — wpłaty pokrywają całość."
    elif pozycja.status == "czesciowo":
        zdanie += f" Zapłacono: {pozycja.zaplacono_tekst} — wpłaty pokrywają część."
    else:
        zdanie += f" Zapłacono: {pozycja.zaplacono_tekst}."
    if pozycja.uwaga:
        zdanie += f" {pozycja.uwaga}"
    if not pozycja.rachunek and pozycja.rodzaj == wplaty.RODZAJ_SKLADKA_ZDROWOTNA:
        zdanie += (
            " Rachunek składkowy przydziela ZUS indywidualnie, więc program nie "
            "podaje numeru rachunku ani tytułu przelewu."
        )
    if not pozycja.rachunek and pozycja.rodzaj == wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA:
        zdanie += " Numer rachunku składkowego bierze kod QR z config.toml [zus]."
    return zdanie


def _zdanie_bez_vat(status: str) -> str:
    """Zdanie o braku pozycji VAT. Status zwolniony to nie brak VAT w ogóle:
    art. 99 ust. 7 ustawy o VAT zna wyjątki od zwolnienia z deklaracji, a
    program ich nie sprawdza, więc zdanie mówi, że pozycji nie podano."""
    if status == "zwolniony":
        return (
            "Pozycji VAT nie podano z powodu statusu zwolnionego z VAT: art. 99 "
            "ust. 7 ustawy o VAT zna wyjątki, których program nie sprawdza."
        )
    if status == "utrata":
        return (
            "Zwolnienie z VAT straciło moc, a VAT-R nie była zgłoszona przed tym dniem "
            "(art. 96 ust. 5 pkt 2): sprzedaż tego okresu podlega VAT, pozycji VAT nie podano."
        )
    if status == "nieustalony":
        return (
            "Nie wiadomo, czy firma była czynnym podatnikiem VAT: profil podatkowy nie obejmuje "
            "dnia końca okresu. Pozycja VAT zostaje, a status trzeba ustalić w profilu."
        )
    return (
        "VAT nie dotyczy: firma nie jest czynnym podatnikiem VAT "
        f"(status VAT: {status})."
    )


def tekst_podsumowania(dane: DanePodsumowania) -> str:
    """Tekst z szablonów zdań — CZYSTA funkcja danych, bez zegara, bazy
    i sieci. Każda liczba w nim pochodzi z `DanePodsumowania`, czyli z
    funkcji domenowych wymienionych w nagłówku modułu; złoty wzorzec w
    teście porównuje wynik bajt w bajt."""
    nazwa = nazwa_miesiaca(dane.okres)
    akapity: list[str] = []
    if not dane.wstepne:
        stan = (
            "Przychód, koszty i dochód miesiąca są ostateczne, bo miesiąc jest "
            "zamknięty; kwoty podatków, terminy i wpłaty to stan na dzień "
            f"{dane.stan_na.isoformat()}."
        )
    elif dane.miesiac_zamkniety:
        stan = (
            "Miesiąc jest zamknięty, ale kwoty od początku roku obejmują "
            f"jeszcze otwarte wcześniejsze miesiące ({', '.join(dane.otwarte_wczesniejsze)}). "
            "Sumy narastające i policzone z nich podatki są wstępne."
        )
    else:
        stan = (
            "Liczby są wstępne — miesiąc nie jest zamknięty i może się "
            "jeszcze zmienić."
        )
    akapity.append(f"Podsumowanie miesiąca {nazwa}. {stan}")

    ksiega = dane.ksiega
    if ksiega.ryczalt and ksiega.przychod is not None and ksiega.przychod_narastajaco is not None:
        akapity.append(f"Przychód z ewidencji ryczałtu: {formatuj_kwote(ksiega.przychod)} zł.")
        akapity.append(
            f"Od początku roku do końca miesiąca: przychód "
            f"{formatuj_kwote(ksiega.przychod_narastajaco)} zł."
        )
    else:
        if ksiega.przychod is None or ksiega.koszty is None or ksiega.dochod is None:
            akapity.append(
                "Przychodu, kosztów i dochodu tego miesiąca nie podano, bo księga "
                "nie ma żadnego wpisu w tym miesiącu."
            )
        else:
            akapity.append(
                f"Przychód: {formatuj_kwote(ksiega.przychod)} zł, koszty: "
                f"{formatuj_kwote(ksiega.koszty)} zł, {_wynik_ksiegi(ksiega.dochod)}."
            )
        if (
            ksiega.przychod_narastajaco is None
            or ksiega.koszty_narastajaco is None
            or ksiega.dochod_narastajaco is None
        ):
            akapity.append("Od początku roku księga nie ma żadnych kwot.")
        else:
            akapity.append(
                f"Od początku roku do końca miesiąca: przychód "
                f"{formatuj_kwote(ksiega.przychod_narastajaco)} zł, koszty "
                f"{formatuj_kwote(ksiega.koszty_narastajaco)} zł, "
                f"{_wynik_ksiegi(ksiega.dochod_narastajaco)}."
            )

    for porownanie in dane.porownania:
        akapity.append(_zdanie_zmiany(porownanie))
    for porownanie in dane.porownania_zobowiazan:
        akapity.append(_zdanie_zmiany(porownanie))

    if dane.zobowiazania:
        akapity.append(_zdanie_sumy(dane.sumy))
        for pozycja in dane.zobowiazania:
            akapity.append(_zdanie_zobowiazania(pozycja))

    if dane.sprawy:
        akapity.append(
            f"Skrzynka pracy ma {liczebnik(len(dane.sprawy), 'otwartą sprawę', 'otwarte sprawy', 'otwartych spraw')}:"
        )
        for sprawa in dane.sprawy:
            termin = f" Termin: {sprawa.termin_tekst}." if sprawa.termin_tekst else ""
            akapity.append(f"- {sprawa.tytul}: {sprawa.zdanie}{termin}")
    else:
        akapity.append("Skrzynka pracy: nic nie czeka.")
    for zrodlo, komunikat in dane.bledy_zrodel:
        akapity.append(
            f"Skrzynki nie sprawdzono do końca — źródło „{zrodlo}” zgłosiło "
            f"błąd: {komunikat}"
        )

    akapity.extend(dane.uwagi)
    return "\n\n".join(akapity)


def _temat(dane: DanePodsumowania) -> str:
    """Temat listu: nazwa miesiąca, a przy liczbach wstępnych ten sam dopisek co w tekście."""
    dopisek = " (wstępne)" if dane.wstepne else ""
    return f"Podsumowanie miesiąca {nazwa_miesiaca(dane.okres)}{dopisek}"


def sciezka_pdf(cfg: Konfiguracja, okres: str) -> Path:
    """Miejsce pliku: `20_BIEZACE/<rok>/podsumowania/<okres>-podsumowanie.pdf`
    — jeden wzorzec nazwy co `uslugi.przelew_qr.sciezka_pliku` i wydruki
    `uslugi.podatki` (katalog dokumentów bieżącego roku)."""
    return cfg.sciezka("biezace") / okres[:4] / "podsumowania" / f"{okres}-podsumowanie.pdf"


def _buduj_pdf(dane: DanePodsumowania) -> bytes:
    """PDF A4 pionowo — ten sam mechanizm co wydruk księgi (`kpir.wydruk`):
    ReportLab, te same pliki czcionek IBM Plex z `faktury/czcionki`,
    akapity zamiast tabel, bo treścią jest tekst zdań."""
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    for nazwa in (_ZWYKLA, _POGRUBIONA):
        if nazwa not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(nazwa, str(_CZCIONKI / f"{nazwa}.ttf")))
    tytul = ParagraphStyle(
        "podsumowanie-tytul", fontName=_POGRUBIONA, fontSize=14, leading=18, alignment=TA_CENTER, spaceAfter=8
    )
    tresc = ParagraphStyle(
        "podsumowanie-tresc", fontName=_ZWYKLA, fontSize=10, leading=15, alignment=TA_LEFT, spaceAfter=4
    )

    bufor = io.BytesIO()
    dokument = SimpleDocTemplate(
        bufor,
        pagesize=A4,
        title=f"Podsumowanie miesiąca {dane.okres}",
        author="eliczydlo",
    )
    elementy: list[object] = [
        Paragraph(escape(nazwa_miesiaca(dane.okres)), tytul),
        Spacer(1, 4),
    ]
    for akapit in dane.tekst.split("\n\n"):
        elementy.append(Paragraph(escape(akapit).replace("\n", "<br/>"), tresc))
    dokument.build(elementy)
    return bufor.getvalue()


def zapisz_pdf(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> Path:
    """Zapisuje PDF podsumowania pod `sciezka_pdf` i zostawia wpis
    `podsumowanie_pdf_zapisane` w dzienniku zdarzeń — plik jest dowodem,
    wpis mówi kiedy i po co go zapisano (wzór `uslugi.przelew_qr.generuj`).
    Zapis idzie po zatwierdzeniu transakcji, więc plik powstaje tylko przy
    wpisie."""
    dane = dane_podsumowania(cfg, conn, okres, dzisiaj=dzisiaj)
    zawartosc = _buduj_pdf(dane)
    sciezka = sciezka_pdf(cfg, okres)
    with operacja(conn, kontekst):
        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn,
                operacja="podsumowanie_pdf_zapisane",
                encja="podsumowanie",
                sciezka=sciezka,
                bajty=zawartosc,
                dane_po={
                    "okres": okres,
                    "wstepne": dane.wstepne,
                    "sciezka": str(sciezka),
                    "sha256": hashlib.sha256(zawartosc).hexdigest(),
                },
            )
    return sciezka


def wyslij_email(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    odbiorcy: tuple[str, ...],
    kontekst: Kontekst,
    tresc: str | None = None,
    klient: uslugi_mail.KlientSMTP | None = None,
    dzisiaj: date | None = None,
) -> uslugi_mail.WynikWysylkiWiadomosci:
    """Podsumowanie mailem: PDF (ten sam co `zapisz_pdf`) jako załącznik,
    tekst podsumowania w treści listu. Maszyna SMTP jest wspólna z toru
    faktur e-mailem (`uslugi.mail.wyslij_wiadomosc`), połączenie powstaje
    wyłącznie na polecenie właściciela — okno i CLI wołają tę funkcję
    wprost, strona zleca ją rodzajem `podsumowanie_email` przez kolejkę.

    Adresy, `[mail]` i hasło sprawdza się PRZED zapisem PDF-u i wpisem
    dziennika, więc odmowa nie zostawia pliku ani wpisu o załączniku."""
    uslugi_mail.sprawdz_wysylke(cfg, odbiorcy)
    dane = dane_podsumowania(cfg, conn, okres, dzisiaj=dzisiaj)
    zawartosc = _buduj_pdf(dane)
    sciezka = sciezka_pdf(cfg, okres)
    with operacja(conn, kontekst):
        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn,
                operacja="podsumowanie_pdf_zapisane",
                encja="podsumowanie",
                sciezka=sciezka,
                bajty=zawartosc,
                dane_po={
                    "okres": okres,
                    "wstepne": dane.wstepne,
                    "sciezka": str(sciezka),
                    "sha256": hashlib.sha256(zawartosc).hexdigest(),
                    "powod": "załącznik wysyłki e-mail",
                },
            )
    tresc_listu = dane.tekst
    if tresc:
        tresc_listu = tresc.rstrip() + "\n\n" + tresc_listu
    return uslugi_mail.wyslij_wiadomosc(
        cfg,
        conn,
        temat=_temat(dane),
        tresc=tresc_listu,
        zalacznik_nazwa=f"{okres}-podsumowanie.pdf",
        zalacznik_bajty=zawartosc,
        zalacznik_typ=("application", "pdf"),
        odbiorcy=odbiorcy,
        kontekst=kontekst,
        rodzaj_wpisu="podsumowanie_email_wyslane",
        klient=klient,
    )


def opis_wysylki(wynik: uslugi_mail.WynikWysylkiWiadomosci) -> str:
    """Tekst po wysyłce — ten sam dla konsoli, okna i strony."""
    linie = [
        f"Wysłano: {wynik.temat}",
        f"Odbiorcy: {', '.join(wynik.odbiorcy)}",
        f"Załącznik: {wynik.zalaczniki[0]}",
        "Dowód: wpis podsumowanie_email_wyslane w dziennik_zdarzen.",
    ]
    return "\n".join(linie)
