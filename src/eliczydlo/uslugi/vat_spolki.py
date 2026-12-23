"""Kartoteka statusu VAT spółki z o.o. — zapis i odczyt przez bramę formy.

Kartoteka `profil_vat_spolki` (migracja 0093) jest tylko dla podmiotu, który
prowadzi księgi handlowe (`cfg.rodzaj_ksiegi`). Brama `wymagaj_ksiegi_handlowe`
stoi W USŁUDZE, przed jakimkolwiek zapisem albo odczytem: JDG dostaje odmowę,
zanim program dotknie bazy (reguła 8, lista w `test_architektura.py`).

Odczyt statusu VAT na dzień dla obu form idzie przez
`podatki.status_vat.na_dzien`, bez tej bramy: tam nie ma rozgałęzienia.
"""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi.ksiegi_dokumenty import wymagaj_ksiegi_handlowe
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zlozenia import model as zlozenia_model


@dataclass(frozen=True)
class DaneKartoteki:
    """Odczyt kartoteki dla okna i strony: wiersze okresów i status na dziś z tej samej
    usługi, co CLI `vat-spolki lista`. `wiersze` to (od, do albo "nadal", status, częstotliwość
    JPK, metoda kasowa), wszystko jako napisy. Dla statusu innego niż czynny oba ostatnie to "—"
    (pola są puste z zasady), a "brak odpowiedzi" to wiersz sprzed migracji 0480."""

    wiersze: tuple[tuple[str, str, str, str, str], ...]
    status_na_dzien: str
    zrodlo: str


_ETYKIETA_CZESTOTLIWOSCI = {"miesieczna": "miesięczna", "kwartalna": "kwartalna"}


def _jpk_i_metoda_tekst(okres: podatki_status_vat.OkresVat) -> tuple[str, str]:
    """Napisy kolumn JPK i metody kasowej dla okna, strony i CLI. Brak odpowiedzi nie jest „nie”."""
    if okres.status_vat != "czynny":
        return "—", "—"
    if okres.czestotliwosc_jpk is None:
        czestotliwosc = "brak odpowiedzi"
    else:
        czestotliwosc = _ETYKIETA_CZESTOTLIWOSCI[okres.czestotliwosc_jpk]
    return czestotliwosc, podatki_profil.etykieta_metody_kasowej(okres.metoda_kasowa)


def _sprawdz_jpk(status_vat: str, czestotliwosc_jpk: str | None, metoda_kasowa: bool | None) -> None:
    """Częstotliwość JPK i odpowiedź o metodę kasową według statusu VAT.

    Przy statusie czynnym obie są wymagane. Kwartalna i metoda kasowa mają te same warunki co
    w profilu JDG (`sprawdz_metode_kasowa_profilu`, art. 21 ust. 1 i art. 99 ust. 2 ustawy o VAT).
    Przy innym statusie obie są puste: metoda nie dotyczy podmiotu, który nie jest czynnym podatnikiem."""
    if status_vat not in podatki_status_vat.STATUSY_VAT_SPOLKI:
        return  # nieznany status odrzuci kartoteka, z właściwym komunikatem
    if status_vat != "czynny":
        if czestotliwosc_jpk is not None or metoda_kasowa is not None:
            raise NieprawidloweDaneError(
                f"Status VAT „{status_vat}” nie ma częstotliwości JPK ani metody kasowej: "
                "te pola zostają puste.",
                kod="podatki.status_vat_spolki",
            )
        return
    if czestotliwosc_jpk is None:
        raise NieprawidloweDaneError(
            "Status czynny wymaga częstotliwości JPK: podaj --czestotliwosc-jpk miesieczna albo kwartalna.",
            kod="podatki.status_vat_spolki",
        )
    if czestotliwosc_jpk not in podatki_profil.CZESTOTLIWOSCI_JPK:
        raise NieprawidloweDaneError(
            f"Częstotliwość JPK „{czestotliwosc_jpk}” jest nieznana. Dopuszczalne: "
            + ", ".join(podatki_profil.CZESTOTLIWOSCI_JPK) + ".",
            kod="podatki.status_vat_spolki",
        )
    if metoda_kasowa is None:
        raise NieprawidloweDaneError(
            "Status czynny wymaga odpowiedzi o metodę kasową (art. 21 ust. 1 ustawy o VAT): "
            "podaj --metoda-kasowa tak albo nie.",
            kod="podatki.status_vat_spolki",
        )
    podatki_profil.sprawdz_metode_kasowa_profilu(
        status_vat=status_vat, czestotliwosc_jpk=czestotliwosc_jpk, metoda_kasowa=metoda_kasowa
    )


def _uzupelnia_puste_pola(
    conn: sqlite3.Connection,
    okres: podatki_status_vat.OkresVat,
    *,
    podstawa: str,
    status_vat: str,
    czestotliwosc_jpk: str | None,
    metoda_kasowa: bool | None,
    nowy_od: date | None,
) -> bool:
    """Czy poprawka tylko wypełnia puste (NULL) częstotliwość JPK albo metodę kasową wpisu, za który złożono JPK.
    Wpisy sprzed migracji 0480 mają te pola puste, a sama odpowiedź nie zmienia złożonego pliku, o ile status,
    podstawa i daty zostają. Wypełnionej odpowiedzi nie wolno zmienić: wtedy odmowa, jak przy każdej zmianie okresu
    rozliczonego."""
    if nowy_od is not None and nowy_od != okres.obowiazuje_od:
        return False
    if status_vat != okres.status_vat or podstawa.strip() != podatki_status_vat.podstawa_okresu_spolki(
        conn, okres.obowiazuje_od
    ):
        return False
    wypelnia_czestotliwosc = okres.czestotliwosc_jpk is None and czestotliwosc_jpk is not None
    wypelnia_metode = okres.metoda_kasowa is None and metoda_kasowa is not None
    if not (wypelnia_czestotliwosc or wypelnia_metode):
        return False
    if okres.czestotliwosc_jpk is not None and czestotliwosc_jpk != okres.czestotliwosc_jpk:
        return False
    return okres.metoda_kasowa is None or metoda_kasowa == okres.metoda_kasowa


def _sprawdz_zgodnosc_z_zlozonym(
    conn: sqlite3.Connection, okres: podatki_status_vat.OkresVat, czestotliwosc_jpk: str
) -> None:
    """Uzupełniana częstotliwość nie może przeczyć plikowi, który już poszedł za miesiące wpisu: kwartalna przy złożonym
    JPK_V7M, miesięczna przy złożonym JPK_V7K. Rodzaj pliku czyta się z `zlozenie` (predykaty `zlozenia.model`).
    Miesiące bez złożenia nie mają czego przeczyć, więc przechodzą."""
    od = f"{okres.obowiazuje_od:%Y-%m}"
    do = None if okres.obowiazuje_do is None else f"{okres.obowiazuje_do:%Y-%m}"
    if czestotliwosc_jpk == "kwartalna":
        rodzaj = "JPK_V7M"
        warunek = zlozenia_model.WARUNEK_JPK
    else:
        rodzaj = "JPK_V7K"
        warunek = zlozenia_model.WARUNEK_JPK_V7K
    przeczace = zlozenia_model.okresy_zlozone_warunkiem(conn, warunek, od=od, do=do)
    if przeczace:
        raise PodatkiError(
            f"Częstotliwość JPK „{czestotliwosc_jpk}” przeczy złożonemu {rodzaj} za {min(przeczace)}: plik ten okres już "
            "niesie. Program nie zmienia złożonego pliku, a korektę składa się poza programem.",
            kod="podatki.status_vat_spolki_rozliczony",
        )


def ustal(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od: date,
    status_vat: str,
    podstawa: str,
    czestotliwosc_jpk: str | None = None,
    metoda_kasowa: bool | None = None,
) -> int:
    """Zapisuje kartotekę statusu VAT spółki obowiązującą od `obowiazuje_od`.
    Odmawia JDG przed zapisem, a brakującej odpowiedzi przed zapisem. Odmawia też wpisu, który zaczyna się w miesiącu
    ze złożonym JPK (albo w późniejszym), jak `popraw`: zmiana okresu rozliczonego idzie poza programem."""
    wymagaj_ksiegi_handlowe(cfg)
    _sprawdz_jpk(status_vat, czestotliwosc_jpk, metoda_kasowa)
    with operacja(conn, kontekst):
        miesiac = f"{obowiazuje_od.year:04d}-{obowiazuje_od.month:02d}"
        if rv.jpk_zlozony_od(conn, miesiac):
            raise PodatkiError(
                f"Okres statusu VAT spółki od {obowiazuje_od.isoformat()} zaczyna się w rozliczonym miesiącu: "
                f"za {miesiac} albo za późniejszy miesiąc złożono JPK, który go niesie. "
                "Program nie zmienia okresu w złożonym pliku. Korektę składa się poza programem.",
                kod="podatki.status_vat_spolki_rozliczony",
            )
        return podatki_status_vat.ustal_spolki(
            conn,
            obowiazuje_od=obowiazuje_od,
            status_vat=status_vat,
            podstawa=podstawa,
            czestotliwosc_jpk=czestotliwosc_jpk,
            metoda_kasowa=metoda_kasowa,
        )


def popraw(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od: date,
    status_vat: str,
    podstawa: str,
    powod: str,
    czestotliwosc_jpk: str | None = None,
    metoda_kasowa: bool | None = None,
    nowy_od: date | None = None,
) -> int:
    """Poprawia status i podstawę wpisu kartoteki, którego okres zaczyna się `obowiazuje_od`.
    `nowy_od` przesuwa początek (błędną datę) ostatniego okresu. Przesunięcie zmienia dni poprzedniego
    okresu, więc granicą odmowy jest wcześniejsza z obu dat.
    Odmawia okresu rozliczonego: tak samo jak wiersz rejestru VAT, okres, który niesie złożony
    JPK za swój miesiąc albo późniejszy, zmienia się tylko poza programem. Wyjątkiem jest uzupełnienie
    pustych pól przy tym samym statusie, podstawie i datach (`_uzupelnia_puste_pola`), sprawdzone z rodzajem złożonego
    pliku. Odmowa jest przed zapisem."""
    wymagaj_ksiegi_handlowe(cfg)
    _sprawdz_jpk(status_vat, czestotliwosc_jpk, metoda_kasowa)
    with operacja(conn, kontekst):
        poczatek = obowiazuje_od if nowy_od is None else min(obowiazuje_od, nowy_od)
        for okres in podatki_status_vat.kartoteka_spolki(conn):
            if okres.obowiazuje_od != obowiazuje_od:
                continue
            miesiac = f"{poczatek.year:04d}-{poczatek.month:02d}"
            if rv.jpk_zlozony_od(conn, miesiac):
                if not _uzupelnia_puste_pola(
                    conn,
                    okres,
                    podstawa=podstawa,
                    status_vat=status_vat,
                    czestotliwosc_jpk=czestotliwosc_jpk,
                    metoda_kasowa=metoda_kasowa,
                    nowy_od=nowy_od,
                ):
                    raise PodatkiError(
                        f"Okres statusu VAT spółki od {obowiazuje_od.isoformat()} jest już rozliczony: "
                        f"za {miesiac} albo za późniejszy miesiąc złożono JPK, który go niesie. "
                        "Program nie zmienia okresu w złożonym pliku. Korektę składa się poza programem.",
                        kod="podatki.status_vat_spolki_rozliczony",
                    )
                if okres.czestotliwosc_jpk is None and czestotliwosc_jpk is not None:
                    _sprawdz_zgodnosc_z_zlozonym(conn, okres, czestotliwosc_jpk)
        return podatki_status_vat.popraw_spolki(
            conn,
            obowiazuje_od=obowiazuje_od,
            status_vat=status_vat,
            podstawa=podstawa,
            czestotliwosc_jpk=czestotliwosc_jpk,
            metoda_kasowa=metoda_kasowa,
            powod=powod,
            nowy_od=nowy_od,
        )


def dane(cfg: Konfiguracja, conn: sqlite3.Connection, *, dzisiaj: date) -> DaneKartoteki:
    """Kartoteka i status na `dzisiaj` dla ekranu. Gdy kartoteka nie obejmuje dnia,
    `zrodlo` mówi wprost, że status idzie z `config.toml`, a nie z kartoteki.
    Odmawia JDG przed odczytem."""
    wymagaj_ksiegi_handlowe(cfg)
    okresy = podatki_status_vat.kartoteka_spolki(conn)
    status = uslugi_zwolnienie_vat.status_vat_na_dzien(cfg, conn, dzisiaj)
    if any(okres.obowiazuje(dzisiaj) for okres in okresy):
        zrodlo = f"Status VAT na dziś: {status}. Źródło: kartoteka statusu VAT spółki."
    elif status == podatki_profil.status_vat_z_configu(cfg):
        zrodlo = (
            f"Status VAT na dziś: {status}. Kartoteki statusu VAT spółki na dziś nie ma, "
            "więc obowiązuje status z config.toml ([dzialalnosc] status_vat)."
        )
    else:
        zrodlo = (
            f"Status VAT na dziś: {status}. Kartoteki statusu VAT spółki na dziś nie ma, "
            "a status nie pochodzi z config.toml: zapisz kartotekę od dnia, który go wyjaśnia."
        )
    return DaneKartoteki(
        wiersze=tuple(
            (
                okres.obowiazuje_od.isoformat(),
                "nadal" if okres.obowiazuje_do is None else okres.obowiazuje_do.isoformat(),
                okres.status_vat,
                *_jpk_i_metoda_tekst(okres),
            )
            for okres in okresy
        ),
        status_na_dzien=status,
        zrodlo=zrodlo,
    )


#: Części poleceń rady. Flagi i wartości są z parsera `vat-spolki` w `__main__.py`. Wartości, których program
#: nie zgaduje (podstawa, powód, odpowiedzi o częstotliwość i metodę), właściciel wpisuje sam.
_METODA_RADY = "--czestotliwosc-jpk miesieczna|kwartalna --metoda-kasowa tak|nie"
_PODSTAWA_RADY = "--podstawa '<skąd wiadomo>'"
_POWOD_RADY = "--powod '<co było wpisane źle i dlaczego>'"


def zakres_jpk(okres: str, *, kwartalna: bool, od_dzialalnosci: date) -> tuple[date, date]:
    """Pierwszy i ostatni dzień okresu JPK za `okres` (RRRR-MM), przycięte do początku działalności.
    Kwartalny plik obejmuje trzy miesiące kwartału, w którym leży `okres` (art. 99 ust. 2 i 3 ustawy o VAT)."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    poczatek = (miesiac - 1) // 3 * 3 + 1 if kwartalna else miesiac
    koniec = poczatek + 2 if kwartalna else poczatek
    pierwszy = date(rok, poczatek, 1)
    ostatni = date(rok, koniec, calendar.monthrange(rok, koniec)[1])
    return max(pierwszy, od_dzialalnosci), ostatni


def _pierwszy_dzien_bez_wpisu(
    okresy: tuple[podatki_status_vat.OkresVat, ...], pierwszy: date, ostatni: date
) -> date | None:
    """Pierwszy dzień z zakresu, który żaden wpis kartoteki nie obejmuje, albo `None`, gdy zakres jest objęty cały."""
    dzien = pierwszy
    while dzien <= ostatni:
        if not any(okres.obowiazuje(dzien) for okres in okresy):
            return dzien
        dzien += timedelta(days=1)
    return None


_LISTA_STATUSOW = "|".join(podatki_status_vat.STATUSY_VAT_SPOLKI)


def _polecenie_ustal(od: date, status: str | None) -> tuple[str, str]:
    """Nowy wpis od `od` i dopisek do zdania. `status` to wartość z configu albo z sąsiedniego wpisu. Gdy jej nie ma,
    rada podaje wartości z parsera i nie zgaduje: właściciel wybiera status. Flagi odpowiedzi JPK i metody są
    potrzebne tylko przy statusie czynnym, bo CLI odrzuca je przy innym."""
    if status is None:
        polecenie = f"vat-spolki ustal --od {od.isoformat()} --status-vat <{_LISTA_STATUSOW}> {_PODSTAWA_RADY}"
        dopisek = (
            f" Status wybiera właściciel: program nie wie, jaki był, a od wyboru zależy, czy JPK się należy. "
            f"Flagi `{_METODA_RADY}` podaje się tylko przy statusie czynnym."
        )
        return polecenie, dopisek
    if status == "czynny":
        return f"vat-spolki ustal --od {od.isoformat()} --status-vat czynny {_PODSTAWA_RADY} {_METODA_RADY}", ""
    return f"vat-spolki ustal --od {od.isoformat()} --status-vat {status} {_PODSTAWA_RADY}", ""


def _polecenie_popraw(wpis: podatki_status_vat.OkresVat, *, nowy_od: date | None = None) -> str:
    """Poprawka istniejącego wpisu. Status zostaje jak w kartotece, a odpowiedzi JPK i metodę podaje się tylko przy
    statusie czynnym, bo CLI odrzuca je przy innym statusie."""
    metoda = f" {_METODA_RADY}" if wpis.status_vat == "czynny" else ""
    nowy = f" --nowy-od {nowy_od.isoformat()}" if nowy_od is not None else ""
    return (
        f"vat-spolki popraw --od {wpis.obowiazuje_od.isoformat()} --status-vat {wpis.status_vat} "
        f"{_PODSTAWA_RADY}{metoda} {_POWOD_RADY}{nowy}"
    )


def _zdanie_rady(polecenie: str, nazwa: str | None, dopisek: str = "") -> str:
    wskazowka = f"Uzupełnij kartotekę statusu VAT spółki (ekran „VAT i JPK”): `{polecenie}`"
    return wskazowka + (f", po czym wygeneruj {nazwa} ponownie." if nazwa is not None else ".") + dopisek


def _rada_luki(
    cfg: Konfiguracja,
    okresy: tuple[podatki_status_vat.OkresVat, ...],
    luka: date,
    *,
    nazwa: str | None,
) -> str:
    """Rada dla dnia `luka` bez wpisu. Po ostatnim wpisie (albo bez żadnego) zakłada się nowy wpis. Status tego
    wpisu bierze się z sąsiada (ostatniego wpisu), a gdy go nie ma, z configu. Przed ostatnim wpisem przesuwa się
    jego początek, ale tylko wtedy, gdy poprzedni wpis zaczyna się przed `luka`. W pozostałych przypadkach żaden
    wpis nie da się przesunąć tak, by przerwa została zamknięta, więc rada mówi to wprost."""
    if not okresy or (okresy[-1].obowiazuje_do is not None and luka > okresy[-1].obowiazuje_do):
        status = okresy[-1].status_vat if okresy else podatki_profil.status_vat_z_configu(cfg)
        polecenie, dopisek = _polecenie_ustal(luka, status)
        return _zdanie_rady(polecenie, nazwa, dopisek)
    ostatni = okresy[-1]
    poprzedni_od = okresy[-2].obowiazuje_od if len(okresy) > 1 else None
    if poprzedni_od is None or luka > poprzedni_od:
        return _zdanie_rady(_polecenie_popraw(ostatni, nowy_od=luka), nazwa)
    return (
        f"Kartoteka statusu VAT spółki nie ma wpisu od {luka.isoformat()}, a przerwa nie leży przy ostatnim wpisie. "
        "Program tej przerwy nie zamyka: nie ma polecenia, które wstawia okres między wpisami ani wycofuje wpis "
        "(`vat-spolki` ma tylko `ustal`, `popraw` i `lista`), a `popraw --nowy-od` przesuwa wyłącznie początek "
        "ostatniego okresu. JPK za ten okres trzeba przygotować poza programem."
    )


def rada_metody_jpk(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, pierwszy: date, ostatni: date, nazwa: str | None = None
) -> str:
    """Zdanie „CO UZUPEŁNIĆ” dla spółki, gdy kartoteka nie rozstrzyga metody JPK za dni od `pierwszy` do `ostatni`
    (`pierwszy <= ostatni`). Jedno miejsce dla wszystkich rad spółki: JPK, wysyłka, rozliczenie i skrzynka.

    Polecenie zależy od stanu kartoteki. Dzień bez wpisu dostaje `ustal` albo `popraw --nowy-od` (`_rada_luki`).
    Gdy każdy dzień ma wpis, pierwszy obejmujący go wpis dostaje `popraw` z powodem, bo wpis bez odpowiedzi albo
    sprzeczny z resztą okresu wymaga korekty. `nazwa` (np. JPK_V7M) dopisuje koniec „po czym wygeneruj … ponownie”."""
    if pierwszy > ostatni:
        # Okres przed rozpoczęciem działalności nie ma dni z VAT, więc nie ma czego rozstrzygać i nie ma rady.
        return "Za ten okres nie ma dni, które obejmuje VAT: kartoteka statusu VAT spółki nie rozstrzyga metody JPK."
    okresy = podatki_status_vat.kartoteka_spolki(conn)
    luka = _pierwszy_dzien_bez_wpisu(okresy, pierwszy, ostatni)
    if luka is not None:
        return _rada_luki(cfg, okresy, luka, nazwa=nazwa)
    wpis = next(
        okres
        for okres in okresy
        if okres.obowiazuje_od <= ostatni and (okres.obowiazuje_do is None or okres.obowiazuje_do >= pierwszy)
    )
    return _zdanie_rady(_polecenie_popraw(wpis), nazwa)
