"""Usługa ewidencji przebiegu pojazdu w KPiR: okna, stany licznika, przejazdy, potwierdzenia i odczyty.

Pojazd sprawdza `vat.usluga_pojazd`, bo kartoteka pojazdów należy do VAT. Moduł VAT nie woła KPiR. Każdy zapis
idzie w transakcji i ma wpis w dzienniku. Odczyty niczego nie zapisują.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.kpir import baza_pojazd as baza
from eliczydlo.moduly.kpir.dane_pojazd import (
    CofnijPrzejazd,
    DaneKilometrowki,
    DanePrzebiegu,
    DodajPrzejazd,
    PojazdSpecjalny,
    PotwierdzOkres,
    RozpocznijEwidencje,
    WynikPrzebiegu,
    ZakonczEwidencje,
    ZapiszLicznik,
)
from eliczydlo.moduly.kpir.reguly_pojazd import (
    WYBOR_EWIDENCJA_KILOMETROWKI,
    WYBOR_EWIDENCJA_PRZEBIEGU,
    WYBOR_POJAZD_SPECJALNY,
)
from eliczydlo.moduly.rdzen.usluga import dzien_zaprzestania
from eliczydlo.moduly.vat import usluga_pojazd as vat_pojazd
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Ustalenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Dostepnosc

# Kody odmów zgłaszane w tym pliku; test granic wymaga, żeby każdy kod z `Odmowa` stał tu wprost.
KODY_ODMOW: tuple[str, ...] = (
    "kpir.ewidencja_nie_trwa",
    "kpir.przejazd_poza_ewidencja",
    "kpir.przejazd_nie_czynny",
    "kpir.potwierdzenie_miesiac",
)


def _cechy(k: Kontekst, dzien: date) -> Cechy:
    # Po końcu działalności liczą się cechy z ostatniego dnia działalności, tak jak przy zbyciu.
    koniec = dzien_zaprzestania(k)
    return k.firma.na_dzien(dzien if koniec is None else min(dzien, koniec))


def _wartosc_prawda(ustalenie: Ustalenie) -> bool:
    if not isinstance(ustalenie.wartosc, bool):
        raise ValueError(f"Ustalenie {ustalenie.klucz} nie jest prawdą ani fałszem.")
    return ustalenie.wartosc


def _przejazd_poza_ewidencja(pole: str) -> Odmowa:
    return Odmowa(
        "kpir.przejazd_poza_ewidencja",
        "W tym dniu ewidencja pojazdu nie była prowadzona.",
        "Popraw dzień albo rozpocznij ewidencję.",
        pole=pole,
    )


def okno_ewidencji(k: Kontekst, pojazd_id: int, dzien: date) -> Okno | None:
    """Okno ewidencji pojazdu obejmujące dzień albo None, gdy ewidencji tego dnia nie było."""
    znalezione = baza.ewidencja_na_dzien(k.conn, pojazd_id, dzien)
    return None if znalezione is None else znalezione[1]


def dostepnosc_przebiegu(k: Kontekst, dzien: date) -> Dostepnosc:
    """Ewidencja przebiegu dla firmy zwolnionej z VAT nie jest potrzebna, więc operacja jest niedotyczy."""
    return WYBOR_EWIDENCJA_PRZEBIEGU.dostepnosc(_cechy(k, dzien), dzien)


def rozpocznij_ewidencje(k: Kontekst, p: RozpocznijEwidencje) -> int:
    vat_pojazd.pojazd(k, p.pojazd_id)
    with transakcja(k.conn):
        ewidencja_id = baza.wstaw_ewidencje(k.conn, p.pojazd_id, p.od, teraz=k.zegar.teraz())
        baza.wstaw_licznik(k.conn, ewidencja_id, p.od, p.stan_km, "poczatek", teraz=k.zegar.teraz())
        dziennik.zapisz(k, "kpir.pojazd_rozpocznij", "pojazd_ewidencja", ewidencja_id, None, p)
    return ewidencja_id


def zakoncz_ewidencje(k: Kontekst, p: ZakonczEwidencje) -> int:
    with transakcja(k.conn):
        ewidencja_id = baza.ewidencja_otwarta_na(k.conn, p.pojazd_id, p.dzien)
        if ewidencja_id is None:
            raise Odmowa(
                "kpir.ewidencja_nie_trwa",
                "Ewidencja tego pojazdu nie jest otwarta w tym dniu.",
                "Rozpocznij ewidencję albo popraw dzień.",
                pole="dzien",
            )
        licznik_id = baza.wstaw_licznik(k.conn, ewidencja_id, p.dzien, p.stan_km, "koniec", teraz=k.zegar.teraz())
        baza.zamknij_ewidencje(k.conn, ewidencja_id, p.dzien)
        dziennik.zapisz(k, "kpir.pojazd_zakoncz", "pojazd_licznik", licznik_id, None, p)
    return licznik_id


def zapisz_licznik(k: Kontekst, p: ZapiszLicznik) -> int:
    with transakcja(k.conn):
        znalezione = baza.ewidencja_na_dzien(k.conn, p.pojazd_id, p.dzien)
        if znalezione is None:
            raise _przejazd_poza_ewidencja("dzien")
        licznik_id = baza.wstaw_licznik(
            k.conn, znalezione[0], p.dzien, p.stan_km, "koniec_okresu", teraz=k.zegar.teraz(),
        )
        dziennik.zapisz(k, "kpir.pojazd_licznik", "pojazd_licznik", licznik_id, None, p)
    return licznik_id


def dodaj_przejazd(k: Kontekst, p: DodajPrzejazd) -> int:
    with transakcja(k.conn):
        znalezione = baza.ewidencja_na_dzien(k.conn, p.pojazd_id, p.dzien)
        if znalezione is None:
            raise _przejazd_poza_ewidencja("dzien")
        ewidencja_id = znalezione[0]
        nr = baza.najwyzszy_nr(k.conn, ewidencja_id) + 1
        przejazd_id = baza.wstaw_przejazd(k.conn, ewidencja_id, nr, p, teraz=k.zegar.teraz())
        dziennik.zapisz(k, "kpir.pojazd_przejazd", "pojazd_przejazd", przejazd_id, None, p)
    return przejazd_id


def cofnij_przejazd(k: Kontekst, p: CofnijPrzejazd) -> int:
    with transakcja(k.conn):
        if not baza.przejazd_czynny(k.conn, p.przejazd_id):
            raise Odmowa(
                "kpir.przejazd_nie_czynny",
                "Tego przejazdu nie ma albo już go cofnięto.",
                "Wybierz przejazd z ewidencji.",
                pole="przejazd_id",
            )
        cofniecie_id = baza.cofnij_przejazd(k.conn, p.przejazd_id, p.powod, teraz=k.zegar.teraz())
        dziennik.zapisz(k, "kpir.pojazd_przejazd_cofnij", "pojazd_przejazd", cofniecie_id, None, p)
    return cofniecie_id


def potwierdz_okres(k: Kontekst, p: PotwierdzOkres) -> int:
    # Potwierdzenie zapisuje się za jeden miesiąc, bo tabela przyjmuje miesiąc RRRR-MM.
    if p.okres.od.year != p.okres.do.year or p.okres.od.month != p.okres.do.month:
        raise Odmowa(
            "kpir.potwierdzenie_miesiac",
            "Potwierdzenie dotyczy jednego miesiąca.",
            "Wybierz jeden miesiąc.",
            pole="okres",
        )
    with transakcja(k.conn):
        # Okno sprawdza się dla końca okresu, bo potwierdza się miesiąc, który już się skończył.
        znalezione = baza.ewidencja_na_dzien(k.conn, p.pojazd_id, p.okres.do)
        if znalezione is None:
            raise _przejazd_poza_ewidencja("okres")
        potwierdzenie_id = baza.wstaw_potwierdzenie(
            k.conn, znalezione[0], f"{p.okres.od:%Y-%m}", p.dzien, teraz=k.zegar.teraz(),
        )
        dziennik.zapisz(k, "kpir.pojazd_potwierdz", "pojazd_potwierdzenie", potwierdzenie_id, None, p)
    return potwierdzenie_id


def pokaz_przebieg(k: Kontekst, pojazd_id: int, okres: Okres) -> WynikPrzebiegu:
    pojazd = vat_pojazd.pojazd(k, pojazd_id)
    przejazdy = baza.przejazdy_okresu(k.conn, pojazd_id, okres)
    dane = DanePrzebiegu(
        nr_rejestracyjny=pojazd.nr_rejestracyjny,
        okres=okres,
        licznik_poczatek=baza.stan_licznika_przed(k.conn, pojazd_id, okres.od),
        licznik_koniec=baza.stan_licznika_do(k.conn, pojazd_id, okres.do),
        przejazdy=przejazdy,
        potwierdzono=baza.potwierdzenie_w_okresie(k.conn, pojazd_id, okres),
    )
    obliczenie = policz(
        WYBOR_EWIDENCJA_PRZEBIEGU, dane, cechy=k.firma.na_dzien(okres.do), na_dzien=okres.do, przepisy=k.przepisy,
    )
    return WynikPrzebiegu(wiersze=przejazdy, obliczenie=obliczenie)


def bez_ewidencji_709(k: Kontekst, pojazd: PojazdSpecjalny, dzien: date) -> bool:
    """Czy pojazd specjalny z § 2 rozporządzenia nie wymaga ewidencji przebiegu w tym dniu."""
    obliczenie = policz(
        WYBOR_POJAZD_SPECJALNY, pojazd, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy,
    )
    return _wartosc_prawda(obliczenie.ustalenie("bez_ewidencji"))


def koszt_kilometrowki_dozwolony(k: Kontekst, d: DaneKilometrowki) -> bool:
    """Czy wydatki na przejazdy za miesiąc są kosztem przy tej ewidencji i tym potwierdzeniu."""
    koniec = d.miesiac.do
    obliczenie = policz(
        WYBOR_EWIDENCJA_KILOMETROWKI, d, cechy=k.firma.na_dzien(koniec), na_dzien=koniec, przepisy=k.przepisy,
    )
    return _wartosc_prawda(obliczenie.ustalenie("koszt_dozwolony"))
