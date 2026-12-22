"""Sposób wpłacania zaliczek PIT: miesięczne, kwartalne albo uproszczone.

Art. 44 ustawy o PIT daje podatnikowi trzy drogi wpłat. Wybór zapisuje profil w kolumnie
`zaliczki_sposob` (migracja 0137). NULL oznacza zaliczki miesięczne, jak przed tą zmianą,
więc istniejąca baza liczy tak samo.

- Kwartalne (ust. 3g–3h): tylko mały podatnik albo podatnik rozpoczynający działalność
  (art. 22k ust. 11). Zaliczka wpada na koniec kwartału i płatna jest do 20. dnia miesiąca
  następującego po kwartale (ust. 6).
- Uproszczone (ust. 6b–6j): zaliczki miesięczne w 1/12 podatku od dochodu z zeznania złożonego
  w roku poprzedzającym rok zaliczek (czyli za rok o dwa lata wcześniejszy). Gdy ten dochód nie
  przekracza progu, bierze się zeznanie złożone w roku poprzedzającym o dwa lata (za rok o trzy lata
  wcześniejszy). Nie dotyczy podatnika, który podjął działalność w roku podatkowym albo w roku
  poprzedzającym (ust. 6e). Dochód wpisuje podatnik, bo jest to dochód z zeznania, a nie z ewidencji.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul

SPOSOB_MIESIECZNE = "miesieczne"
SPOSOB_KWARTALNE = "kwartalne"
SPOSOB_UPROSZCZONE = "uproszczone"
SPOSOBY: tuple[str, ...] = (SPOSOB_MIESIECZNE, SPOSOB_KWARTALNE, SPOSOB_UPROSZCZONE)

OPERACJA_PODSTAWA_UPROSZCZONA = "zaliczka_uproszczona_podstawa"
ENCJA_ROK = "rok_podatkowy"

#: Pytanie o wcześniejszą działalność (art. 22k ust. 11 ustawy o PIT, przez art. 44 ust. 3h). Okno, strona, CLI
#: i komunikaty biorą je stąd, żeby brzmienie było jedno w każdym miejscu, gdzie człowiek na nie odpowiada.
PYTANIE_WCZESNIEJSZA_DZIALALNOSC = (
    "Czy w roku rozpoczęcia działalności albo w dwóch latach przed nim podatnik prowadził inną, wcześniejszą niż "
    "rozpoczynana, działalność gospodarczą samodzielnie albo jako wspólnik spółki niebędącej osobą prawną, także "
    "małżonek, jeżeli istniała wspólność majątkowa (art. 22k ust. 11 ustawy o PIT)"
)


@dataclass(frozen=True)
class PodstawaUproszczona:
    rok_podatkowy: int
    #: Dochód z zeznania złożonego w roku `rok - 1`, czyli za rok `rok - 2` (art. 44 ust. 6b pkt 1).
    #: `None` = brak wpisu.
    dochod_r1: Decimal | None
    #: Dochód z zeznania złożonego w roku `rok - 2`, czyli za rok `rok - 3` (art. 44 ust. 6b pkt 2).
    #: `None` = brak wpisu.
    dochod_r2: Decimal | None


def sposob_na_dzien(conn: sqlite3.Connection, dzien: date) -> str:
    """Sposób zaliczek z profilu obowiązującego `dzien`.

    Brak profilu i pole NULL to zaliczki miesięczne: taki stan istnieje w bazach sprzed
    profilu i sprzed wyboru sposobu, a przepis nie nakazuje wtedy żadnej innej drogi."""
    try:
        profil = podatki_profil.obowiazujacy(conn, dzien)
    except PodatkiError:
        return SPOSOB_MIESIECZNE
    return profil.zaliczki_sposob or SPOSOB_MIESIECZNE


def sposob_za_okres(conn: sqlite3.Connection, okres: str, od_dzialalnosci: date | None = None) -> str:
    """Sposób zaliczek PIT zapisany w profilu za miesiąc `okres` (RRRR-MM), bez bramki art. 22k ust. 11: tylko flaga
    dla prognozy. Kwoty i terminy bierz z `podatki.deklaracja.sposob_zaliczek_za_okres`. Sposób rozstrzyga ten sam dzień
    co forma opodatkowania (`dzien_profilu_w_okresie`), więc miesiąc startu w połowie miesiąca bierze profil z dnia
    startu."""
    od = podatki_profil.poczatek_dzialalnosci(conn, od_dzialalnosci)
    return sposob_na_dzien(conn, podatki_profil.dzien_profilu_w_okresie(okres, od))


def zaliczka_platna_za_okres(sposob: str, okres: str) -> bool:
    """Czy za miesiąc `okres` (RRRR-MM) płatna jest zaliczka PIT przy `sposob` już rozstrzygniętym przez
    `podatki.deklaracja.sposob_zaliczek_za_okres` (z bramką art. 22k ust. 11).

    Przy zaliczkach kwartalnych płatna jest tylko za ostatni miesiąc kwartału, a miesięczne i uproszczone
    płatne są co miesiąc."""
    return sposob != SPOSOB_KWARTALNE or koniec_kwartalu(okres)


def koniec_kwartalu(miesiac: str) -> bool:
    """Czy `miesiac` (RRRR-MM) jest ostatnim miesiącem kwartału: marzec, czerwiec, wrzesień, grudzień."""
    return int(miesiac[5:7]) % 3 == 0


def miesiac_3_kwartalu(dzien: date) -> str:
    """Ostatni miesiąc (RRRR-MM) kwartału, w którym leży `dzien`."""
    return f"{dzien.year:04d}-{(dzien.month - 1) // 3 * 3 + 3:02d}"


def wczesniejsza_dzialalnosc_na_dzien(conn: sqlite3.Connection, dzien: date) -> bool | None:
    """Odpowiedź z profilu obowiązującego `dzien`: `True`/`False`, a `None` to brak odpowiedzi albo brak profilu."""
    profil = podatki_profil.na_dzien_albo_brak(conn, dzien)
    return None if profil is None else profil.wczesniejsza_dzialalnosc


def _brak_odpowiedzi(rok: int, profil: podatki_profil.ProfilPodatkowy | None) -> PodatkiError:
    """Odpowiedź jest per profil, więc odmowa podaje numer i daty profilu, w którym jej brakuje. Bez profilu (brak
    zapisanego) zostaje symbol N, bo nie ma czego wskazać."""
    if profil is None:
        wpis = "`podatki profil popraw --id N --wczesniejsza-dzialalnosc tak|nie` (N podaje `podatki profil pokaz`)"
        gdzie = ""
    else:
        wpis = f"`podatki profil popraw --id {profil.id} --wczesniejsza-dzialalnosc tak|nie`"
        gdzie = f" Brakuje jej: {podatki_profil.opis_profilu(profil)}."
    return PodatkiError(
        f"Zaliczki kwartalne za {rok} rok w roku rozpoczęcia działalności wymagają odpowiedzi na pytanie: "
        f"{PYTANIE_WCZESNIEJSZA_DZIALALNOSC}?{gdzie} "
        f"Program nie zgaduje tego. Odpowiedź wpisz poleceniem {wpis}. "
        "Odpowiedź przechodzi także po złożeniu pliku, bo nie wchodzi do żadnego złożonego JPK ani PIT.",
        kod="podatki.zaliczki_kwartalne_brak_odpowiedzi",
    )


def _wskazowka_na_miesieczne(rok: int, rok_startu: int) -> str:
    """Polecenie ustawienia zaliczek miesięcznych. Zmiana od nowego roku idzie przez `zaplanuj-zmiane` od 1 stycznia,
    bo `popraw` zmienia cały profil, także za okresy już rozliczone. `popraw` zostaje dla błędnego wpisu.
    W roku rozpoczęcia działalności profil zaczyna się w tym roku, więc zmiany od 1 stycznia nie ma i zostaje `popraw`."""
    if rok_startu == rok:
        return (
            "Jeśli profil wpisano błędnie, ustaw zaliczki miesięczne poleceniem `podatki profil popraw --id N "
            "--zaliczki miesieczne`; N podaje `podatki profil pokaz`."
        )
    return (
        f"Zaliczki miesięczne od 1 stycznia {rok} ustawia `podatki profil zaplanuj-zmiane --od {rok}-01-01 "
        "--zaliczki miesieczne`. "
        "`popraw --id N` służy tylko do błędnego wpisu: zmienia cały profil, także za lata już rozliczone."
    )


def _przychod_do_odmowy(conn: sqlite3.Connection, rok: int, kwota: Decimal) -> str:
    """Przychód, który odmawia zaliczek: kwota, jej źródło i polecenie poprawy. Źródło czyta ta sama reguła co próg
    (`podatki_maly.przychod_roku`), więc odmowa nie podaje innej kwoty niż ta, która weszła do limitu."""
    odczyt = podatki_maly.przychod_roku(conn, rok)
    opis = f"Przychód za {rok} r. do limitu małego podatnika: {formatuj_kwote(kwota)} zł"
    if odczyt.zrodlo is None:
        return opis + ". "
    zdanie = f"{opis}, pochodzi z {podatki_maly.zrodlo_zdaniem(odczyt.zrodlo)}. "
    if odczyt.zrodlo == podatki_maly.ZRODLO_WPIS:
        dolna = (
            ""
            if odczyt.ewidencja is None
            else f", nie niżej niż ewidencja {formatuj_kwote(odczyt.ewidencja)} zł"
        )
        return zdanie + (
            f"Poprawa: `maly-podatnik przychod zapisz --rok {rok} --kwota KWOTA`, gdzie KWOTA to rzeczywisty "
            f"przychód wraz z VAT{dolna}. "
        )
    return zdanie + (
        "Potwierdzenie kwotą tego nie zmniejszy, bo ewidencja wchodzi do limitu. "
        f"Poprawa to wpisy za {rok} r. w KPiR albo w rejestrze VAT."
    )


def kwartalne_dopuszczone(
    conn: sqlite3.Connection,
    *,
    rok: int,
    rok_startu: int,
    przychod_roku_poprzedniego: Decimal | None,
    wczesniejsza_dzialalnosc: bool | None,
    profil: podatki_profil.ProfilPodatkowy | None = None,
) -> None:
    """Odmowa, gdy zaliczki kwartalne nie przysługują za rok `rok`. `profil` to profil, z którego wzięto odpowiedź,
    potrzebny tylko do wskazania, któremu profilowi brakuje odpowiedzi.

    Przysługują małemu podatnikowi (limit PIT z rejestru, przeliczony kursem potwierdzonym
    przez człowieka) oraz nowemu przedsiębiorcy z art. 22k ust. 11 w roku rozpoczęcia. Ten nowy
    przedsiębiorca to ktoś, kto na pytanie „Czy w roku rozpoczęcia działalności albo w dwóch latach przed nim
    podatnik prowadził inną, wcześniejszą niż rozpoczynana, działalność gospodarczą samodzielnie albo jako wspólnik
    spółki niebędącej osobą prawną, także małżonek, jeżeli istniała wspólność majątkowa (art. 22k ust. 11 ustawy
    o PIT)” odpowiedział „nie”. Tę odpowiedź daje tylko człowiek: `None` (brak odpowiedzi)
    nie przysługuje nowemu przedsiębiorcy, więc program nie zakłada „nie”.

    `przychod_roku_poprzedniego` to `None`, gdy baza nie zna przychodu za rok `rok - 1` ani nie ma jego
    potwierdzenia kwotą. Brak odpowiedzi w roku startu jest wtedy pierwszym błędem, zanim program
    poprosi o przychód. Kurs zatrzymuje liczenie, gdy go nie ma, zamiast zgadywać."""
    nowy_przedsiebiorca = rok_startu == rok and wczesniejsza_dzialalnosc is False
    if nowy_przedsiebiorca:
        return
    if przychod_roku_poprzedniego is None:
        if rok_startu == rok and wczesniejsza_dzialalnosc is None:
            raise _brak_odpowiedzi(rok, profil)
        raise PodatkiError(
            f"Zaliczki kwartalne za {rok} rok wymagają przychodu za {rok - 1} r. (limit małego podatnika), a "
            f"program go nie zna: brak KPiR, zamknięcia roku i rejestru VAT za {rok - 1} r. Program nie zgaduje "
            "limitu. CO ZROBIĆ: wpisz przychód za "
            f"{rok - 1} r. kwotą poleceniem `maly-podatnik przychod zapisz --rok {rok - 1} --kwota KWOTA` "
            "(wartość sprzedaży wraz z należnym VAT, a przy zwolnieniu z VAT bez VAT) albo wpisz księgę za "
            f"{rok - 1} r.",
            kod="podatki.przychod_roku_nieznany",
        )
    if podatki_maly.czy_maly_podatnik(
        conn,
        klucz=rejestr_regul.MALY_PODATNIK_PIT_EURO,
        rok=rok,
        obrot_roku_poprzedniego=przychod_roku_poprzedniego,
    ):
        return
    if rok_startu == rok and wczesniejsza_dzialalnosc is None:
        raise _brak_odpowiedzi(rok, profil)
    if rok_startu == rok:
        przyczyna = (
            "W roku rozpoczęcia działalności przysługują tylko małemu podatnikowi albo nowemu przedsiębiorcy, "
            "a podatnik prowadził wcześniej działalność (art. 22k ust. 11 ustawy o PIT, przez art. 44 ust. 3h)."
        )
    else:
        przyczyna = (
            "Przysługują tylko małemu podatnikowi (art. 44 ust. 3g ustawy o PIT), a przychód za "
            f"{rok - 1} przekracza limit małego podatnika."
        )
    raise PodatkiError(
        f"Zaliczki kwartalne za {rok} rok nie przysługują. {przyczyna} "
        + _przychod_do_odmowy(conn, rok - 1, przychod_roku_poprzedniego)
        + _wskazowka_na_miesieczne(rok, rok_startu),
        kod="podatki.zaliczki_kwartalne_niedozwolone",
    )


def prog_uproszczony(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Próg z art. 44 ust. 6b pkt 2: kwota zmniejszająca podatek podzielona przez najniższą stawkę.

    Liczony z rejestru na początek roku `rok - 1`, którego dotyczy zeznanie. Dla 3600 zł i 12 %
    to 30 000 zł. Bez tej liczby nie wiadomo, czy zeznanie „nie wykazało dochodu”, więc brak
    wartości w rejestrze jest odmową z wyjątku rejestru, a nie zerem."""
    poczatek = date(rok - 1, 1, 1)
    kwota = rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA, poczatek)
    stawka = rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_STAWKA_I, poczatek)
    return kwota / stawka


def podstawa(conn: sqlite3.Connection, rok: int) -> PodstawaUproszczona | None:
    """Wpisana podstawa zaliczek uproszczonych roku `rok` albo `None`. Czysty odczyt."""
    wiersz = conn.execute(
        "SELECT dochod_r1, dochod_r2 FROM zaliczka_uproszczona_podstawa WHERE rok_podatkowy = ?",
        (rok,),
    ).fetchone()
    if wiersz is None:
        return None
    return PodstawaUproszczona(
        rok_podatkowy=rok,
        dochod_r1=None if wiersz[0] is None else Decimal(wiersz[0]),
        dochod_r2=None if wiersz[1] is None else Decimal(wiersz[1]),
    )


def zapisz_podstawe(
    conn: sqlite3.Connection,
    *,
    rok: int,
    dochod_r1: Decimal | None,
    dochod_r2: Decimal | None,
) -> PodstawaUproszczona:
    """Zapisuje dochody z zeznań wpisane przez człowieka i wpis w dzienniku.

    Co najmniej jedna kwota musi być podana, a każda, jeśli jest, nie może być ujemna:
    ujemny dochód z zeznania oznaczałby stratę, której ta podstawa nie obsługuje.
    Kwota niepodana zostaje taka, jaka była."""
    if dochod_r1 is None and dochod_r2 is None:
        raise NieprawidloweDaneError(
            f"Podaj dochód z zeznania złożonego w {rok - 1} (za {rok - 2}, --dochod-r1) albo z zeznania "
            f"złożonego w {rok - 2} (za {rok - 3}, --dochod-r2). Bez żadnej kwoty nie ma podstawy zaliczek "
            "uproszczonych.",
            kod="podatki.zaliczka_uproszczona_brak_kwoty",
        )
    for nazwa, kwota in (
        (f"zeznanie złożone w {rok - 1} (za {rok - 2})", dochod_r1),
        (f"zeznanie złożone w {rok - 2} (za {rok - 3})", dochod_r2),
    ):
        if kwota is not None and kwota < 0:
            raise NieprawidloweDaneError(
                f"Kwota „{nazwa}” jest ujemna ({kwota}). Podstawa zaliczek uproszczonych "
                "przyjmuje dochód nieujemny, bo ujemny dochód z zeznania nie jest podstawą tej formy.",
                kod="podatki.zaliczka_uproszczona_ujemna",
            )
    with transakcja(conn):
        conn.execute(
            "INSERT INTO zaliczka_uproszczona_podstawa (rok_podatkowy, dochod_r1, dochod_r2) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT (rok_podatkowy) DO UPDATE SET "
            "dochod_r1 = COALESCE(excluded.dochod_r1, dochod_r1), "
            "dochod_r2 = COALESCE(excluded.dochod_r2, dochod_r2), wpisano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
            (
                rok,
                None if dochod_r1 is None else str(dochod_r1),
                None if dochod_r2 is None else str(dochod_r2),
            ),
        )
        core_dziennik.zapisz(
            conn,
            operacja=OPERACJA_PODSTAWA_UPROSZCZONA,
            encja=ENCJA_ROK,
            encja_id=rok,
            dane_po={
                "dochod_r1": None if dochod_r1 is None else str(dochod_r1),
                "dochod_r2": None if dochod_r2 is None else str(dochod_r2),
            },
        )
    zapisana = podstawa(conn, rok)
    assert zapisana is not None
    return zapisana


def dochod_podstawy_uproszczonej(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Dochód, od którego liczą się zaliczki uproszczone roku `rok` (art. 44 ust. 6b).

    Pkt 1: dochód z zeznania złożonego w roku `rok - 1`, gdy przekracza próg. Pkt 2: gdy nie przekracza,
    dochód z zeznania złożonego w roku `rok - 2`, ale tylko jeśli ten przekracza próg. W pozostałym przypadku przepis
    nie pozwala na zaliczki uproszczone i program odmawia."""
    wpis = podstawa(conn, rok)
    if wpis is None or wpis.dochod_r1 is None:
        raise PodatkiError(
            f"Zaliczki uproszczone za {rok} wymagają dochodu z zeznania złożonego w {rok - 1} "
            f"(za {rok - 2}). Wpisz go "
            f"poleceniem `podatki zaliczka-uproszczona zapisz --rok {rok} --dochod-r1 KWOTA`.",
            kod="podatki.zaliczka_uproszczona_brak_podstawy",
        )
    prog = prog_uproszczony(conn, rok)
    if wpis.dochod_r1 > prog:
        return wpis.dochod_r1
    if wpis.dochod_r2 is None:
        raise PodatkiError(
            f"Dochód z zeznania złożonego w {rok - 1} (za {rok - 2}) nie przekracza progu {prog:.2f} zł, "
            f"więc podstawą jest dochód z zeznania złożonego w {rok - 2} (za {rok - 3}). Wpisz go poleceniem "
            f"`podatki zaliczka-uproszczona zapisz --rok {rok} "
            "--dochod-r2 KWOTA`.",
            kod="podatki.zaliczka_uproszczona_brak_podstawy",
        )
    if wpis.dochod_r2 > prog:
        return wpis.dochod_r2
    raise PodatkiError(
        f"Ani zeznanie złożone w {rok - 1} (za {rok - 2}), ani złożone w {rok - 2} (za {rok - 3}) nie "
        f"przekracza progu {prog:.2f} zł, więc "
        f"zaliczki uproszczone za {rok} są niemożliwe (art. 44 ust. 6b pkt 2 ustawy o PIT).",
        kod="podatki.zaliczka_uproszczona_niemozliwa",
    )
