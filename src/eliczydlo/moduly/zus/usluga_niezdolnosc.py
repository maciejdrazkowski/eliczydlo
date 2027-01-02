"""Niezdolność do pracy właściciela: zapis i cofnięcie wpisu oraz dni, które zmniejszają podstawę składek."""

from __future__ import annotations

from datetime import date, timedelta

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import Oswiadczenie
from eliczydlo.moduly.zus import usluga_tytul, usluga_zaplata
from eliczydlo.moduly.zus.dane_kartoteka import SkutekZapisu, WynikZapisu
from eliczydlo.moduly.zus.dane_przerwy import CofnijNiezdolnosc, ZapiszNiezdolnosc
from eliczydlo.moduly.zus.reguly_przerwy import KOD_NIEZDOLNOSC_DATY, KOD_NIEZDOLNOSC_NAKLADA_SIE
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres

RODZAJ_NIEZDOLNOSCI = "zus.niezdolnosc"
KOD_NIEZDOLNOSCI = "niezdolnosc"
WARTOSC_Z_ZASILKIEM = "z_zasilkiem"
WARTOSC_BEZ_ZASILKU = "bez_zasilku"
# Ten sam kod co w `rdzen.usluga_zapisy`, żeby cofnięcie nieistniejącego wpisu zgłaszało jedną odmowę.
KOD_WPISU_NIE_MA = "rdzen.wpisu_nie_ma"
_WSZYSTKIE_DNI = Okres(date.min, date.max)


def dni_niezdolnosci_zbior(k: Kontekst, osoba_id: int, miesiac: Okres) -> set[date]:
    """Dni miesiąca, w których osoba jest niezdolna z zasiłkiem, bez względu na podleganie.

    Zbiór dat, a nie liczba, bo dzień może być jednocześnie niezdolny i zawieszony i nie wolno go odjąć dwa razy.
    """
    niezdolnosc: set[date] = set()
    for wpis in usluga_zapisy.oswiadczenia(k, RODZAJ_NIEZDOLNOSCI, miesiac):
        if wpis.osoba_id == osoba_id and wpis.wartosc == WARTOSC_Z_ZASILKIEM:
            niezdolnosc |= _dni_w_miesiacu(miesiac, wpis.od, wpis.do)
    return niezdolnosc


def dni_niezdolnosci(k: Kontekst, osoba_id: int, miesiac: Okres) -> int:
    """Dni miesiąca, w których osoba jest niezdolna z zasiłkiem i podlega ubezpieczeniom.

    Dni bez prawa do zasiłku nie zmniejszają podstawy (art. 18 ust. 10 SUS).
    """
    niezdolnosc = dni_niezdolnosci_zbior(k, osoba_id, miesiac)
    podleganie: set[date] = set()
    for okno in usluga_tytul.podleganie(k, osoba_id, miesiac):
        podleganie |= _dni_w_miesiacu(miesiac, okno.okres.od, okno.okres.do)
    return len(niezdolnosc & podleganie)


def podglad_zapisz_niezdolnosc(k: Kontekst, p: ZapiszNiezdolnosc) -> SkutekZapisu:
    _sprawdz_daty(p)
    usluga_osoby.osoba(k, p.osoba_id)
    _sprawdz_nakladanie(k, p)
    skutek = usluga_zaplata.skutek_zmiany(k, p.osoba_id, Okres(p.od, p.do))
    return SkutekZapisu(
        id=None,
        przed="Na te dni nie ma wpisanej niezdolności.",
        po=f"Niezdolność od {p.od:%d.%m.%Y} do {p.do:%d.%m.%Y}, {_zasilek_tekst(p.warunki_zasilku)}.",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def zapisz_niezdolnosc(k: Kontekst, p: ZapiszNiezdolnosc) -> WynikZapisu:
    podglad = podglad_zapisz_niezdolnosc(k, p)
    potwierdzenie.sprawdz(k, podglad)
    wpis = usluga_zapisy.zapisz_oswiadczenie(
        k,
        RODZAJ_NIEZDOLNOSCI,
        KOD_NIEZDOLNOSCI,
        Okres(p.od, p.do),
        WARTOSC_Z_ZASILKIEM if p.warunki_zasilku else WARTOSC_BEZ_ZASILKU,
        k.zegar.dzis(),
        p.osoba_id,
    )
    return WynikZapisu(id=wpis, do_korekty=podglad.do_korekty, uwagi=podglad.uwagi)


def podglad_cofnij_niezdolnosc(k: Kontekst, p: CofnijNiezdolnosc) -> SkutekZapisu:
    wpis = _wczytaj_wpis(k, p.oswiadczenie_id)
    # Niezdolność zawsze ma koniec i osobę, bo zapis wymaga obu, więc brak któregoś to błąd programu.
    if wpis.do is None or wpis.osoba_id is None:
        raise ValueError(f"Niezdolność {wpis.id} nie ma końca albo osoby to błąd programu.")
    skutek = usluga_zaplata.skutek_zmiany(k, wpis.osoba_id, Okres(wpis.od, wpis.do))
    return SkutekZapisu(
        id=wpis.id,
        przed=f"Niezdolność od {wpis.od:%d.%m.%Y} do {wpis.do:%d.%m.%Y}, {_zasilek_wpisu(wpis)}.",
        po="Wpis zostanie cofnięty.",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def cofnij_niezdolnosc(k: Kontekst, p: CofnijNiezdolnosc) -> WynikZapisu:
    podglad = podglad_cofnij_niezdolnosc(k, p)
    potwierdzenie.sprawdz(k, podglad)
    usluga_zapisy.cofnij_oswiadczenie(k, p.oswiadczenie_id, p.powod)
    return WynikZapisu(id=p.oswiadczenie_id, do_korekty=podglad.do_korekty, uwagi=podglad.uwagi)


def _sprawdz_daty(p: ZapiszNiezdolnosc) -> None:
    if p.do < p.od:
        raise Odmowa(
            KOD_NIEZDOLNOSC_DATY,
            "Koniec jest wcześniejszy niż początek.",
            "Popraw daty.",
            pole="do",
        )


def _sprawdz_nakladanie(k: Kontekst, p: ZapiszNiezdolnosc) -> None:
    for wpis in usluga_zapisy.oswiadczenia(k, RODZAJ_NIEZDOLNOSCI, Okres(p.od, p.do)):
        if wpis.osoba_id == p.osoba_id:
            raise Odmowa(
                KOD_NIEZDOLNOSC_NAKLADA_SIE,
                "Te dni są już wpisane.",
                "Popraw daty albo cofnij wcześniejszy wpis.",
                pole="od",
            )


def _wczytaj_wpis(k: Kontekst, oswiadczenie_id: int) -> Oswiadczenie:
    for wpis in usluga_zapisy.oswiadczenia(k, RODZAJ_NIEZDOLNOSCI, _WSZYSTKIE_DNI):
        if wpis.id == oswiadczenie_id:
            return wpis
    raise Odmowa(
        KOD_WPISU_NIE_MA,
        "Nie ma czynnego wpisu o tym numerze.",
        "Wybierz wpis z listy.",
        pole="oswiadczenie_id",
    )


def _dni_w_miesiacu(miesiac: Okres, od: date, do: date | None) -> set[date]:
    czesc = miesiac.przytnij(Okno(od, do))
    if czesc is None:
        return set()
    return {czesc.od + timedelta(days=i) for i in range((czesc.do - czesc.od).days + 1)}


def _zasilek_tekst(warunki_zasilku: bool) -> str:
    return "z zasiłkiem" if warunki_zasilku else "bez zasiłku"


def _zasilek_wpisu(wpis: Oswiadczenie) -> str:
    if wpis.wartosc == WARTOSC_Z_ZASILKIEM:
        return "z zasiłkiem"
    if wpis.wartosc == WARTOSC_BEZ_ZASILKU:
        return "bez zasiłku"
    raise ValueError(f"Wartość niezdolności {wpis.wartosc} nie jest w wykazie to błąd programu.")
