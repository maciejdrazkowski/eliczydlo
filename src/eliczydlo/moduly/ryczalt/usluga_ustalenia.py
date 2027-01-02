"""Usługa ustaleń podatnika ryczałtu: rozliczenie najmu, punkt 4 spoza firmy, sposób wpłat i cofnięcie wpisu.

Wiersze idą do `oswiadczenie` i `kwota_wpisana` rdzenia. Usługa zapisuje i czyta te wiersze, nic nie przelicza.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen import usluga_firma as rdzen_firma
from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_osoby
from eliczydlo.moduly.rdzen import usluga_profile as rdzen_profil
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen.dane_firma import TrybZaliczekPit
from eliczydlo.moduly.rdzen.dane_profile import ZmienPit
from eliczydlo.moduly.rdzen.dane_zapisy import CofnijWpis, KwotaWpisana, Oswiadczenie, PokazWpisy, TabelaWpisu
from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ustalenia import (
    CofnijUstalenie,
    ListaUstalen,
    PokazUstalenia,
    PotwierdzPunkt4Poza,
    RozliczenieNajmu,
    SposobWplat,
    TabelaUstalen,
    UstalenieNajmu,
    UstalenieWiersz,
    WynikUstalenia,
    ZapiszPunkt4Poza,
    ZapiszRozliczenieNajmu,
    ZapiszSposobWplat,
)
from eliczydlo.moduly.ryczalt.podstawy import SPOLKA_ZOO, U_WSPOLNIKA
from eliczydlo.silnik.firma import Forma, Opodatkowanie, OkresCech
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW_USTALEN: tuple[str, ...] = (
    "ryczalt.brak_danych_oswiadczenia",
    "ryczalt.ustalenie_jeden_rok",
    "ryczalt.ustalenie_nachodzi",
    "ryczalt.kwota_niedodatnia",
    "ryczalt.punkt4_sprzeczne",
    "ryczalt.zmiana_sposobu",
)

# Rozliczenie najmu i odpowiedzi o punkt 4 są oświadczeniami, a kwoty punktu 4 kwotami wpisanymi rdzenia.
RODZAJ_NAJMU = "ryczalt.najem_malzonkow"
KOD_NAJMU = "najem_prywatny"
RODZAJ_POTWIERDZENIA = "ryczalt.punkt4_poza_potwierdzone"
RODZAJ_KWOT_POZA_FIRMA = "ryczalt.punkt4_poza_firma"
RODZAJ_SPOSOBU = "ryczalt.sposob_wplat"
KOD_SPOSOBU = "wplaty"
RODZAJE_USTALEN: tuple[str, ...] = (RODZAJ_NAJMU, RODZAJ_POTWIERDZENIA, RODZAJ_KWOT_POZA_FIRMA, RODZAJ_SPOSOBU)

# Źródło wpisu ręczne, tak jak w odliczeniach ryczałtu.
ZRODLO_RECZNIE = "ręcznie"
_TAK = "tak"
_NIE = "nie"

_CALOSC: tuple[RozliczenieNajmu, ...] = (RozliczenieNajmu.CALOSC_PODATNIK, RozliczenieNajmu.CALOSC_MALZONEK)
_SPOSOB_Z_TRYBU: dict[TrybZaliczekPit, SposobWplat] = {
    TrybZaliczekPit.MIESIECZNE: SposobWplat.MIESIECZNE,
    TrybZaliczekPit.KWARTALNE: SposobWplat.KWARTALNE,
}
_TRYB_Z_SPOSOBU: dict[SposobWplat, TrybZaliczekPit] = {
    SposobWplat.MIESIECZNE: TrybZaliczekPit.MIESIECZNE,
    SposobWplat.KWARTALNE: TrybZaliczekPit.KWARTALNE,
}
_ETYKIETA_SPOSOBU: dict[SposobWplat, str] = {
    SposobWplat.MIESIECZNE: "miesięczne",
    SposobWplat.KWARTALNE: "kwartalne",
}
_TABELA_RDZENIA: dict[TabelaUstalen, TabelaWpisu] = {
    TabelaUstalen.OSWIADCZENIE: TabelaWpisu.OSWIADCZENIE,
    TabelaUstalen.KWOTA: TabelaWpisu.KWOTA_WPISANA,
}


def zapisz_rozliczenie_najmu(k: Kontekst, p: ZapiszRozliczenieNajmu) -> WynikUstalenia:
    do = p.do if p.do is not None else date(p.od.year, 12, 31)
    if do.year != p.od.year:
        raise Odmowa(
            "ryczalt.ustalenie_jeden_rok",
            "Rozliczenie najmu obejmuje jeden rok.",
            "Podaj koniec w roku, w którym zaczyna się rozliczenie.",
            pole="do",
        )
    if p.sposob is RozliczenieNajmu.WEDLUG_UDZIALU and (p.udzial_licznik is None or p.udzial_mianownik is None):
        raise _brak_danych("udzial_licznik")
    if p.sposob in _CALOSC and p.data_oswiadczenia is None:
        raise _brak_danych("data_oswiadczenia")
    okres = Okres(p.od, do)
    if rdzen_zapisy.oswiadczenia(k, RODZAJ_NAJMU, okres):
        raise Odmowa(
            "ryczalt.ustalenie_nachodzi",
            "Na te daty jest już rozliczenie najmu.",
            "Cofnij nakładające się rozliczenie albo wybierz inne daty.",
            pole="od",
        )
    wpis_id = rdzen_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_NAJMU, KOD_NAJMU, okres, _wartosc_najmu(p), p.data_oswiadczenia
    )
    return WynikUstalenia(wpis_id, f"Zapisano rozliczenie najmu od {p.od:%d.%m.%Y} do {do:%d.%m.%Y}.")


def rozliczenie_najmu(k: Kontekst, dzien: date) -> UstalenieNajmu | None:
    wiersze = rdzen_zapisy.oswiadczenia(k, RODZAJ_NAJMU, Okres(date.min, dzien))
    if not wiersze:
        return None
    # Nakładania nie ma, więc wiersz obejmujący dzień jest jeden. Bez niego bierzemy najpóźniejszy koniec sprzed dnia,
    # bo rozliczenie obowiązuje aż do rezygnacji w kolejnych latach.
    wybrany = max(wiersze, key=lambda wiersz: (_koniec(wiersz) >= dzien, _koniec(wiersz)))
    sposob, licznik, mianownik = _najem_z_wartosci(wybrany.wartosc)
    return UstalenieNajmu(
        Okres(wybrany.od, _koniec(wybrany)), sposob, licznik, mianownik, wybrany.data_oswiadczenia
    )


def zapisz_punkt4_poza(k: Kontekst, p: ZapiszPunkt4Poza) -> WynikUstalenia:
    if p.kwota <= 0:
        raise Odmowa(
            "ryczalt.kwota_niedodatnia",
            "Kwota musi być większa od zera.",
            "Wpisz kwotę udziału podatnika w złotych z groszami.",
            pole="kwota",
        )
    osoba_id = rdzen_osoby.osoba_wspolnika(k, p.wspolnik_id)
    if _potwierdzono_nie(k, p.zrodlo, osoba_id, p.dzien):
        raise _sprzeczne("kwota")
    kod = f"{p.zrodlo.value}/{p.kolejnosc.value}/{p.numer}"
    wpis_id = rdzen_zapisy.wpisz_kwote(
        k, RODZAJ_KWOT_POZA_FIRMA, kod, Okres(p.dzien, p.dzien), p.kwota, ZRODLO_RECZNIE, osoba_id
    )
    return WynikUstalenia(wpis_id, f"Zapisano kwotę punktu 4 spoza firmy: {kwota_tekst(p.kwota)} zł.")


def potwierdz_punkt4_poza(k: Kontekst, p: PotwierdzPunkt4Poza) -> WynikUstalenia:
    osoba_id = rdzen_osoby.osoba_wspolnika(k, p.wspolnik_id)
    okres = Okres(date(p.rok, 1, 1), p.do)
    if not p.ma_przychody and _kwoty_zrodla(k, p.zrodlo, osoba_id, okres):
        raise _sprzeczne("ma_przychody")
    odpowiedz = _TAK if p.ma_przychody else _NIE
    wpis_id = rdzen_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_POTWIERDZENIA, p.zrodlo.value, okres, odpowiedz, None, osoba_id
    )
    return WynikUstalenia(
        wpis_id, f"Zapisano odpowiedź o przychodach spoza firmy do {p.do:%d.%m.%Y}: {odpowiedz}."
    )


def zapisz_sposob_wplat(k: Kontekst, p: ZapiszSposobWplat) -> WynikUstalenia:
    okna = k.firma.podziel(Okres.rok(p.rok))
    if any(okno.cechy.forma is Forma.SPOLKA_ZOO for okno in okna):
        raise Odmowa(SPOLKA_ZOO.kod, SPOLKA_ZOO.komunikat, SPOLKA_ZOO.co_dalej)
    if p.wspolnik_id is None and any(okno.cechy.forma is Forma.SPOLKA_CYWILNA for okno in okna):
        raise Odmowa(U_WSPOLNIKA.kod, U_WSPOLNIKA.komunikat, U_WSPOLNIKA.co_dalej)
    ryczalt_jdg = _okna_ryczaltu_jdg(okna)
    if p.wspolnik_id is None and ryczalt_jdg:
        # Zaliczki są w profilu PIT, więc zapis idzie tam, a nie do oświadczenia. Od 1 stycznia albo od pierwszego dnia okna.
        with transakcja(k.conn):
            zmieniony = rdzen_profil.zmien_profil_pit(
                k,
                ZmienPit(min(okno.okno.od for okno in ryczalt_jdg), Opodatkowanie.RYCZALT, _TRYB_Z_SPOSOBU[p.sposob]),
            )
        return WynikUstalenia(
            zmieniony.id,
            f"Zapisano sposób wpłat od {zmieniony.od:%d.%m.%Y}: {_ETYKIETA_SPOSOBU[p.sposob]}.",
        )
    osoba_id = rdzen_osoby.osoba_wspolnika(k, p.wspolnik_id)
    zapisane = [
        wiersz
        for wiersz in rdzen_zapisy.oswiadczenia(k, RODZAJ_SPOSOBU, Okres.rok(p.rok))
        if wiersz.osoba_id == osoba_id and wiersz.kod == KOD_SPOSOBU
    ]
    if any(wiersz.wartosc != p.sposob.value for wiersz in zapisane):
        raise Odmowa(
            "ryczalt.zmiana_sposobu",
            "Za ten rok jest już zapisany inny sposób wpłat.",
            "Cofnij zapisany sposób i zapisz nowy.",
            pole="sposob",
        )
    wpis_id = rdzen_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_SPOSOBU, KOD_SPOSOBU, Okres.rok(p.rok), p.sposob.value, None, osoba_id
    )
    return WynikUstalenia(
        wpis_id, f"Zapisano sposób wpłat za {p.rok} rok: {_ETYKIETA_SPOSOBU[p.sposob]}."
    )


def sposob_wplat(k: Kontekst, rok: int, wspolnik_id: str | None) -> SposobWplat | None:
    okna = k.firma.podziel(Okres.rok(rok))
    if wspolnik_id is None and _okna_ryczaltu_jdg(okna):
        return _sposob_z_zaliczek(k, rok)
    osoba_id = rdzen_osoby.osoba_wspolnika(k, wspolnik_id)
    wpis = rdzen_zapisy.oswiadczenie(k, RODZAJ_SPOSOBU, KOD_SPOSOBU, Okres.rok(rok), osoba_id)
    return None if wpis is None else SposobWplat(wpis.wartosc)


def cofnij_ustalenie(k: Kontekst, p: CofnijUstalenie) -> WynikUstalenia:
    tabela = _TABELA_RDZENIA[p.tabela]
    wpisy = rdzen_zapisy.wpisy(k, PokazWpisy(tabela, Okres(date.min, date.max))).wiersze
    # Cofać wolno tylko wpisy ustaleń ryczałtu, nie oświadczenia i kwoty innych części programu.
    if not any(wpis.id == p.wiersz_id and wpis.rodzaj in RODZAJE_USTALEN for wpis in wpisy):
        raise Odmowa(
            "rdzen.wpisu_nie_ma", "Nie ma czynnego wpisu o tym numerze.", "Wybierz wpis z listy.", pole="wiersz_id"
        )
    rdzen_zapisy.cofnij_wpis(k, CofnijWpis(tabela, p.wiersz_id, p.powod))
    return WynikUstalenia(p.wiersz_id, "Wpis został cofnięty.")


def ustalenia(k: Kontekst, p: PokazUstalenia) -> ListaUstalen:
    okres = Okres.rok(p.rok)
    osoba_id = rdzen_osoby.osoba_wspolnika(k, p.wspolnik_id)
    wpisy_oswiadczen = (
        *rdzen_zapisy.oswiadczenia(k, RODZAJ_NAJMU, okres),
        *rdzen_zapisy.oswiadczenia(k, RODZAJ_POTWIERDZENIA, okres),
        *rdzen_zapisy.oswiadczenia(k, RODZAJ_SPOSOBU, okres),
    )
    wiersze = [
        UstalenieWiersz(
            wpis.id, TabelaUstalen.OSWIADCZENIE, wpis.rodzaj, wpis.od, wpis.do, f"{wpis.kod}: {wpis.wartosc}", None
        )
        for wpis in wpisy_oswiadczen
        if wpis.osoba_id == osoba_id
    ]
    wiersze.extend(
        UstalenieWiersz(
            kwota.id, TabelaUstalen.KWOTA, RODZAJ_KWOT_POZA_FIRMA, kwota.okres.od, kwota.okres.do, kwota.kod, kwota.kwota
        )
        for kwota in rdzen_zapisy.kwoty_wpisane(k, RODZAJ_KWOT_POZA_FIRMA, okres, osoba_id)
    )
    return ListaUstalen(wiersze=tuple(sorted(wiersze, key=lambda wiersz: (wiersz.od, wiersz.id))), uwagi=())


def _sposob_z_zaliczek(k: Kontekst, rok: int) -> SposobWplat | None:
    # Zaliczki liczą się z profilu PIT w ostatnim dniu każdego miesiąca z ryczałtem.
    # Brak odpowiedzi daje None, także gdy część miesięcy jest bez odpowiedzi.
    sposoby: set[SposobWplat | None] = set()
    for miesiac in Okres.rok(rok).miesiace():
        if not _ryczalt_w_dniu(k, miesiac.do):
            continue
        tryb = rdzen_firma.tryb_zaliczek(k, miesiac.do)
        sposoby.add(None if tryb is None else _SPOSOB_Z_TRYBU.get(tryb))
    if len(sposoby) > 1:
        raise Odmowa(
            "ryczalt.zmiana_sposobu",
            "W tym roku zaliczki są raz miesięczne, a raz kwartalne albo bez odpowiedzi.",
            "Ustaw jeden sposób wpłat na cały rok.",
            pole="sposob",
        )
    return sposoby.pop() if sposoby else None


def _ryczalt_w_dniu(k: Kontekst, dzien: date) -> bool:
    return any(
        okno.okno.zawiera(dzien) and okno.cechy.opodatkowanie is Opodatkowanie.RYCZALT for okno in k.firma.okresy
    )


def _okna_ryczaltu_jdg(okna: tuple[OkresCech, ...]) -> tuple[OkresCech, ...]:
    return tuple(
        okno for okno in okna if okno.cechy.forma is Forma.JDG and okno.cechy.opodatkowanie is Opodatkowanie.RYCZALT
    )


def _wartosc_najmu(p: ZapiszRozliczenieNajmu) -> str:
    if p.sposob is RozliczenieNajmu.WEDLUG_UDZIALU:
        return f"{p.sposob.value}:{p.udzial_licznik}/{p.udzial_mianownik}"
    return p.sposob.value


def _najem_z_wartosci(wartosc: str) -> tuple[RozliczenieNajmu, int | None, int | None]:
    sposob, _, udzial = wartosc.partition(":")
    if not udzial:
        return RozliczenieNajmu(sposob), None, None
    licznik, mianownik = udzial.split("/")
    return RozliczenieNajmu(sposob), int(licznik), int(mianownik)


def _koniec(wiersz: Oswiadczenie) -> date:
    # Wiersz bez końca trwa bez końca, więc obejmuje każdy dzień od swojego początku.
    return date.max if wiersz.do is None else wiersz.do


def _potwierdzono_nie(k: Kontekst, zrodlo: ZrodloPrzychodu, osoba_id: int | None, dzien: date) -> bool:
    return any(
        wiersz.kod == zrodlo.value and wiersz.osoba_id == osoba_id and wiersz.wartosc == _NIE
        for wiersz in rdzen_zapisy.oswiadczenia(k, RODZAJ_POTWIERDZENIA, Okres(dzien, dzien))
    )


def _kwoty_zrodla(
    k: Kontekst, zrodlo: ZrodloPrzychodu, osoba_id: int | None, okres: Okres
) -> tuple[KwotaWpisana, ...]:
    return tuple(
        kwota
        for kwota in rdzen_zapisy.kwoty_wpisane(k, RODZAJ_KWOT_POZA_FIRMA, okres, osoba_id)
        if kwota.kod.split("/", 1)[0] == zrodlo.value
    )


def _brak_danych(pole: str) -> Odmowa:
    return Odmowa(
        "ryczalt.brak_danych_oswiadczenia",
        "Brakuje danych oświadczenia o najmie.",
        "Uzupełnij pole formularza.",
        pole=pole,
    )


def _sprzeczne(pole: str) -> Odmowa:
    return Odmowa(
        "ryczalt.punkt4_sprzeczne",
        "Ta odpowiedź przeczy wpisom punktu 4 spoza firmy.",
        "Cofnij sprzeczny wpis albo popraw odpowiedź.",
        pole=pole,
    )
