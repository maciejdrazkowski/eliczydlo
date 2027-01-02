"""Usługa wakacji składkowych: zapis wniosku, rozstrzygnięcia ZUS i cofnięcie wpisów.

Wniosek i rozstrzygnięcie zapisują się jako oświadczenia rdzenia, a rachunek wniosku trafia do śladu.
Rozstrzygnięcie ZUS zapisuje się także bez wniosku i mimo odmowy reguły, bo o zwolnieniu rozstrzyga ZUS.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import assert_never

from eliczydlo.moduly.place import usluga_umowy
from eliczydlo.moduly.rdzen import usluga_kurs, usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.rdzen.dane_zapisy import Oswiadczenie
from eliczydlo.moduly.zus import usluga_kartoteka, usluga_spoleczne, usluga_tytul, usluga_zaplata
from eliczydlo.moduly.zus.dane_kartoteka import SkutekZapisu
from eliczydlo.moduly.zus.dane_wakacje import (
    CofnijWakacje,
    DaneWakacji,
    RozstrzygnijWakacje,
    WniosekWakacji,
    WynikWniosku,
    ZapisaneRozstrzygniecie,
    ZapisanyWniosek,
)
from eliczydlo.moduly.zus.reguly_wakacje import WYBOR_WAKACJE
from eliczydlo.moduly.zus.usluga_zwolnienie import (
    KOD_WAKACJI,
    PRZYZNANE_BEZ_CHOROBOWEGO,
    PRZYZNANE_Z_CHOROBOWYM,
    RODZAJ_ROZSTRZYGNIECIA,
)
from eliczydlo.silnik import dziennik, potwierdzenie
from eliczydlo.silnik.baza.obliczenie import zapisz_obliczenie
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

RODZAJ_WNIOSKU = "zus.wakacje_wniosek"
WARTOSC_ZLOZONY = "zlozony"
WARTOSC_ODMOWA = "odmowa"
PRZYZNANE = (PRZYZNANE_Z_CHOROBOWYM, PRZYZNANE_BEZ_CHOROBOWEGO)

KODY_ODMOW: tuple[str, ...] = ("zus.wakacje_brak_wpisu", "zus.wakacje_brak_wniosku")


def zapisz_wniosek_wakacji(k: Kontekst, p: WniosekWakacji) -> ZapisanyWniosek:
    dane, obliczenie = _wylicz_wniosek(k, p)
    potwierdzenie.sprawdz(k, _podglad_wniosku(k, p, obliczenie))
    with transakcja(k.conn):
        oswiadczenie_id = usluga_zapisy.zapisz_oswiadczenie(
            k, RODZAJ_WNIOSKU, KOD_WAKACJI, p.miesiac, WARTOSC_ZLOZONY, p.zlozono, p.osoba_id,
        )
        obliczenie_id = zapisz_obliczenie(
            k.conn, obliczenie, rodzaj=WYBOR_WAKACJE.klucz, okres=p.miesiac, teraz=k.zegar.teraz(),
            osoba_id=p.osoba_id,
        )
        dziennik.zapisz(k, "zus.wakacje_wniosek", "obliczenie", obliczenie_id, None, dane)
    return ZapisanyWniosek(oswiadczenie_id=oswiadczenie_id, miesiac=p.miesiac, obliczenie=obliczenie)


def podglad_zapisz_wniosek(k: Kontekst, p: WniosekWakacji) -> SkutekZapisu:
    _, obliczenie = _wylicz_wniosek(k, p)
    return _podglad_wniosku(k, p, obliczenie)


def rozstrzygnij_wakacje(k: Kontekst, p: RozstrzygnijWakacje) -> ZapisaneRozstrzygniecie:
    wartosc = _wartosc_rozstrzygniecia(p)
    potwierdzenie.sprawdz(k, podglad_rozstrzygnij_wakacje(k, p))
    oswiadczenie_id = usluga_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_ROZSTRZYGNIECIA, KOD_WAKACJI, p.miesiac, wartosc, p.data, p.osoba_id,
    )
    return ZapisaneRozstrzygniecie(oswiadczenie_id=oswiadczenie_id, miesiac=p.miesiac, wynik=p.wynik)


def podglad_rozstrzygnij_wakacje(k: Kontekst, p: RozstrzygnijWakacje) -> SkutekZapisu:
    _wartosc_rozstrzygniecia(p)
    if p.wynik is WynikWniosku.PRZYZNANE:
        # Przyznanie dotyczy wniosku, który przeszedł regułę, więc bez zapisanego wniosku go nie ma.
        if _wpis_wakacji(k, RODZAJ_WNIOSKU, p.osoba_id, p.miesiac) is None:
            raise Odmowa(
                "zus.wakacje_brak_wniosku",
                "Nie ma zapisanego wniosku o wakacje za ten miesiąc.",
                "Zapisz wniosek, który przeszedł kontrolę, albo wpisz odmowę ZUS.",
                pole="miesiac",
            )
        _sprawdz_wykorzystanie(k, p.osoba_id, p.miesiac)
    skutek = usluga_zaplata.skutek_zmiany(k, p.osoba_id, p.miesiac)
    return SkutekZapisu(
        id=None,
        przed=_opis_stanu(k, p.osoba_id, p.miesiac),
        po=_opis_rozstrzygniecia(p),
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def cofnij_wakacje(k: Kontekst, p: CofnijWakacje) -> None:
    potwierdzenie.sprawdz(k, podglad_cofnij_wakacje(k, p))
    rozstrzygniecie = _wpis_wakacji(k, RODZAJ_ROZSTRZYGNIECIA, p.osoba_id, p.miesiac)
    wniosek = _wpis_wakacji(k, RODZAJ_WNIOSKU, p.osoba_id, p.miesiac)
    if rozstrzygniecie is None and wniosek is None:
        raise Odmowa(
            "zus.wakacje_brak_wpisu",
            "Za ten miesiąc nie ma wpisu o wakacjach.",
            "Wybierz inny miesiąc.",
            pole="miesiac",
        )
    with transakcja(k.conn):
        for wpis in (rozstrzygniecie, wniosek):
            if wpis is not None:
                usluga_zapisy.cofnij_oswiadczenie(k, wpis.id, p.powod)


def podglad_cofnij_wakacje(k: Kontekst, p: CofnijWakacje) -> SkutekZapisu:
    skutek = usluga_zaplata.skutek_zmiany(k, p.osoba_id, p.miesiac)
    return SkutekZapisu(
        id=None,
        przed=_opis_stanu(k, p.osoba_id, p.miesiac),
        po=(
            "Wpis o wakacjach składkowych zostanie cofnięty. "
            "Rozstrzygniętego wniosku nie cofnie się w ZUS, tylko wpis w programie."
        ),
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def _wylicz_wniosek(k: Kontekst, p: WniosekWakacji) -> tuple[DaneWakacji, Obliczenie]:
    dane = _dane_wniosku(k, p)
    obliczenie = policz(
        WYBOR_WAKACJE, dane, cechy=k.firma.na_dzien(p.zlozono), na_dzien=p.zlozono, przepisy=k.przepisy,
    )
    return dane, obliczenie


def _dane_wniosku(k: Kontekst, p: WniosekWakacji) -> DaneWakacji:
    usluga_osoby.osoba(k, p.osoba_id)
    # Kurs bierze się przed odczytami podleganie, bo brak kursu to odmowa zanim cokolwiek zapisze.
    kurs = usluga_kurs.kurs_nbp(k, "EUR", date(p.zlozono.year - 1, 12, 31)).kurs
    zlozono_miesiac = Okres.miesiac(p.zlozono.year, p.zlozono.month)
    przed_zlozeniem = _miesiac_przed(zlozono_miesiac)
    okna_przed = usluga_tytul.podleganie(k, p.osoba_id, przed_zlozeniem)
    okna_zlozenia = usluga_tytul.podleganie(k, p.osoba_id, zlozono_miesiac)
    okna_miesiaca = usluga_tytul.podleganie(k, p.osoba_id, p.miesiac)
    chorobowe_przed = any(okno.chorobowe for okno in okna_przed)
    chorobowe_zlozenia = any(okno.chorobowe for okno in okna_zlozenia)
    chorobowe_zwolnione = chorobowe_przed and chorobowe_zlozenia
    skladki_rachunek = usluga_spoleczne.skladki_spoleczne(k, p.osoba_id, p.miesiac)
    # Składki do zwolnienia to E, R i W, a przy chorobowym zwolnionym także C.
    skladki = (
        skladki_rachunek.kwota("emerytalna").wartosc
        + skladki_rachunek.kwota("rentowa").wartosc
        + skladki_rachunek.kwota("wypadkowa").wartosc
    )
    if chorobowe_zwolnione:
        skladki += skladki_rachunek.kwota("chorobowa").wartosc
    return DaneWakacji(
        zlozono=p.zlozono,
        miesiac=p.miesiac,
        ubezpieczeni=_ubezpieczeni(k, p.osoba_id, przed_zlozeniem, p.zlozono),
        przychod_rok_1=p.przychod_rok_1,
        przychod_rok_2=p.przychod_rok_2,
        kurs_euro=kurs,
        dla_bylego_pracodawcy=p.dla_bylego_pracodawcy,
        podlegal_w_poprzednim=any(
            okno.er_obowiazkowe and okno.wypadkowe and not okno.zawieszone for okno in okna_przed
        ),
        skladki_nalezne_w_miesiacu=any(
            okno.er_obowiazkowe and not okno.zawieszone for okno in okna_miesiaca
        ),
        chorobowe_w_poprzednim=chorobowe_przed,
        chorobowe_w_miesiacu_wniosku=chorobowe_zlozenia,
        wykorzystane_w_roku=_wykorzystane(k, p.osoba_id, p.miesiac),
        skladki=skladki,
        de_minimis_wolne=p.de_minimis_wolne,
    )


def _ubezpieczeni(k: Kontekst, platnik_id: int, miesiac: Okres, zlozono: date) -> int:
    # Płatnik liczy siebie i tych, którzy współpracują z nim w miesiącu przed złożeniem.
    # Pracowników JDG dokłada zgłoszenia z umów, a pracowników spółki cywilnej zgłasza spółka.
    liczba = 1 + len(usluga_kartoteka.wspolpracujacy(k, platnik_id, miesiac))
    if k.firma.na_dzien(zlozono).forma is Forma.JDG:
        liczba += usluga_umowy.zgloszeni_miesiaca(k, miesiac).ubezpieczeni
    return liczba


def _miesiac_przed(miesiac: Okres) -> Okres:
    poprzedni = miesiac.od - timedelta(days=1)
    return Okres.miesiac(poprzedni.year, poprzedni.month)


def _wykorzystane(k: Kontekst, osoba_id: int, miesiac: Okres) -> bool:
    return any(
        wpis.osoba_id == osoba_id and wpis.kod == KOD_WAKACJI and wpis.wartosc in PRZYZNANE
        for wpis in usluga_zapisy.oswiadczenia(k, RODZAJ_ROZSTRZYGNIECIA, Okres.rok(miesiac.od.year))
    )


def _sprawdz_wykorzystanie(k: Kontekst, osoba_id: int, miesiac: Okres) -> None:
    if _wykorzystane(k, osoba_id, miesiac):
        raise Odmowa(
            "zus.wakacje_wykorzystane",
            "Zwolnienie na ten rok jest już wykorzystane.",
            "Wybierz miesiąc w innym roku.",
            pole="miesiac",
        )


def _wartosc_rozstrzygniecia(p: RozstrzygnijWakacje) -> str:
    match p.wynik:
        case WynikWniosku.PRZYZNANE:
            return PRZYZNANE_Z_CHOROBOWYM if p.chorobowe_zwolnione else PRZYZNANE_BEZ_CHOROBOWEGO
        case WynikWniosku.ODMOWA:
            if p.chorobowe_zwolnione:
                raise ValueError("Odmowa nie może mieć zwolnionego chorobowego.")
            return WARTOSC_ODMOWA
        case _:
            assert_never(p.wynik)


def _wpis_wakacji(k: Kontekst, rodzaj: str, osoba_id: int, miesiac: Okres) -> Oswiadczenie | None:
    return usluga_zapisy.oswiadczenie(k, rodzaj, KOD_WAKACJI, miesiac, osoba_id)


def _opis_stanu(k: Kontekst, osoba_id: int, miesiac: Okres) -> str:
    if _wpis_wakacji(k, RODZAJ_ROZSTRZYGNIECIA, osoba_id, miesiac) is None:
        return "Brak rozstrzygnięcia o wakacjach."
    return "Rozstrzygnięcie o wakacjach jest zapisane."


def _opis_rozstrzygniecia(p: RozstrzygnijWakacje) -> str:
    if p.wynik is WynikWniosku.ODMOWA:
        return f"ZUS odmawia zwolnienia za {p.miesiac.od:%m.%Y}."
    if p.chorobowe_zwolnione:
        return f"ZUS przyznaje zwolnienie za {p.miesiac.od:%m.%Y}, także z chorobowego."
    return f"ZUS przyznaje zwolnienie za {p.miesiac.od:%m.%Y}, bez chorobowego."


def _podglad_wniosku(k: Kontekst, p: WniosekWakacji, obliczenie: Obliczenie) -> SkutekZapisu:
    skutek = usluga_zaplata.skutek_zmiany(k, p.osoba_id, p.miesiac)
    zwolnione = obliczenie.kwota("zwolnione_skladki").wartosc
    limit = obliczenie.kwota("limit_przychodu_zl").wartosc
    return SkutekZapisu(
        id=None,
        przed=_opis_stanu(k, p.osoba_id, p.miesiac),
        po=(
            f"Wniosek za {p.miesiac.od:%m.%Y}: zwolnienie z {kwota_tekst(zwolnione)} zł, "
            f"limit przychodu {kwota_tekst(limit)} zł."
        ),
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )

