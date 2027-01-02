"""Usługa podatku od niezrealizowanych zysków: zapis zdarzenia dnia, odczyt, cofnięcie, zobowiązania i przeniesienia roku.

Zdarzenie to jeden dzień: składniki idą do `cit_exit_skladnik`, a zdarzenie i kwoty zagraniczne do odpowiedzi dnia.
Przy zapisie i cofnięciu wszystko idzie w jednej transakcji, więc nie zostaje połowa zdarzenia.
Wpłaty czyta rdzeń, a raty decyzji ordynacja.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit import baza_exit as baza
from eliczydlo.moduly.cit.baza_exit import ZapisSkladnika
from eliczydlo.moduly.cit.dane import Temat, ostatni_dzien_miesiaca
from eliczydlo.moduly.cit.dane_exit import (
    CofnijExit,
    DaneExit,
    OdpowiedziExit,
    PokazExit,
    SkladnikExit,
    WynikExit,
)
from eliczydlo.moduly.cit.odpowiedzi import odpowiedzi, zapisz_odpowiedzi
from eliczydlo.moduly.cit.podstawy import OD_ROKU_PODATKOWEGO
from eliczydlo.moduly.cit.reguly_exit import (
    KLUCZ_CZAS,
    KLUCZ_TERMIN,
    KLUCZ_TERMIN_USTANIA,
    WYBOR_EXIT,
    RodzajSkladnika,
    grupy_do_liczenia,
    rodzaj_skladnika,
)
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy, sprawdz_podatnika
from eliczydlo.moduly.ordynacja.dane_decyzja import Zobowiazanie67a
from eliczydlo.moduly.ordynacja.usluga import objete_decyzja, zaplacono_ratami
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajWplaty, RodzajZapisu
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, na_grosze
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

TEMAT_EXIT: Temat[OdpowiedziExit] = Temat(
    kod="exit", typ=OdpowiedziExit, kwoty=("podatek_zagraniczny", "dochod_zagraniczny"),
)

_RODZAJ = "cit.exit"
_KLUCZ_ZOBOWIAZANIA = "cit.exit"
_NAZWA_ZOBOWIAZANIA = "Podatek od niezrealizowanych zysków i CIT-NZ"
_POWOD_NOWEGO_ZAPISU = "Nowy zapis zdarzenia dnia."
_ZDANIE_CIT_NZ = "Złóż deklarację CIT-NZ poza programem."


def zapisz_exit(k: Kontekst, d: DaneExit) -> WynikExit:
    """Zastępuje składniki i odpowiedzi dnia. Poprzednie wiersze zostają w dzienniku jako cofnięte."""
    _rok(k, d.dzien)
    # Sprawdzenie przed zapisem, żeby brak czasu przeniesienia nie trafił do bazy.
    grupy_do_liczenia(d, _limit(k, d.dzien))
    zapisy = tuple(_zapis(s, d.dzien) for s in d.skladniki)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        for wiersz_id, _, _ in baza.czynne(k.conn, d.dzien, d.dzien):
            baza.cofnij(k.conn, wiersz_id, _POWOD_NOWEGO_ZAPISU, teraz)
        for zapis in zapisy:
            baza.dodaj(k.conn, zapis, teraz)
        zapisz_odpowiedzi(
            k,
            TEMAT_EXIT,
            Okres(d.dzien, d.dzien),
            OdpowiedziExit(
                zdarzenie=d.zdarzenie,
                dzien_ustania_bytu=d.dzien_ustania_bytu,
                podatek_zagraniczny=d.podatek_zagraniczny,
                dochod_zagraniczny=d.dochod_zagraniczny,
            ),
        )
    return WynikExit(zdanie=f"Zapisano {len(zapisy)} składników z dnia {_data(d.dzien)}.")


def cofnij_exit(k: Kontekst, p: CofnijExit) -> WynikExit:
    """Cofa składniki i odpowiedzi dnia. Cofnięcie zostawia wpisy w dzienniku."""
    czynne = baza.czynne(k.conn, p.dzien, p.dzien)
    with transakcja(k.conn):
        for wiersz_id, _, _ in czynne:
            baza.cofnij(k.conn, wiersz_id, p.powod, k.zegar.teraz())
        _cofnij_odpowiedzi(k, Okres(p.dzien, p.dzien), p.powod)
    return WynikExit(zdanie=f"Cofnięto zdarzenie z dnia {_data(p.dzien)}, składników: {len(czynne)}.")


def pokaz_exit(k: Kontekst, p: PokazExit) -> WynikExit:
    """Kwota, termin i zdanie o CIT-NZ dla zdarzenia dnia. Program nie tworzy formularza CIT-NZ."""
    obliczenia = exit_zdarzenia(k, Okres(p.dzien, p.dzien))
    if not obliczenia:
        return WynikExit(zdanie=f"Na dzień {_data(p.dzien)} nie ma zdarzenia z podatkiem.")
    czesci = [
        f"Podatek {kwota_tekst(obl.kwota('podatek').wartosc)} zł, termin {_data(_termin(obl).dzien)}."
        for obl in obliczenia
    ]
    zaplacone_raty = zaplacono_ratami(k, Zobowiazanie67a.CIT_EXIT, _miesiac(p.dzien))
    if zaplacone_raty > 0:
        czesci.append(f"Z rat zapłacono {kwota_tekst(zaplacone_raty)} zł.")
    czesci.append(_ZDANIE_CIT_NZ)
    return WynikExit(zdanie=" ".join(czesci))


def exit_zdarzenia(k: Kontekst, okres: Okres) -> tuple[Obliczenie, ...]:
    """Obliczenia zdarzeń z dni okresu, po jednym na grupę terminową. Niczego nie zapisuje."""
    wynik: list[Obliczenie] = []
    for dzien in _dni(k, okres.od, okres.do):
        wynik.extend(_obliczenia(k, dzien))
    return tuple(wynik)


def przeniesienia_czasowe(k: Kontekst, rok: Okres) -> Decimal | None:
    """Suma wartości rynkowych składników przeniesionych czasowo w roku, art. 24g ust. 2, dla P_33 i P_34.

    `None`, gdy w roku nie było takiego składnika.
    """
    limit = _limit(k, rok.do)
    suma: Decimal | None = None
    for dzien in _dni(k, rok.od, rok.do):
        d = _dane_dnia(k, dzien)
        for numer, s in enumerate(d.skladniki):
            rodzaj = rodzaj_skladnika(d, numer, s, limit)
            if rodzaj in (RodzajSkladnika.TYMCZASOWY, RodzajSkladnika.USTANIE):
                suma = (Decimal(0) if suma is None else suma) + s.wartosc_rynkowa
    return suma


def zobowiazania_exit(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Pozycje podatku z terminem w okresie. Bez kwoty, gdy nie da się policzyć, z powodem."""
    pozycje: list[Zobowiazanie] = []
    for dzien in _dni(k, date.min, date.max):
        if not _podatnik(k, dzien):
            continue
        try:
            obliczenia = _obliczenia(k, dzien)
        except Odmowa as blad:
            # Bez wyniku termin liczy się od dnia zdarzenia, bo to on jest zwykłym terminem.
            termin = k.przepisy.termin(KLUCZ_TERMIN, dzien, wersja_na=dzien)
            if okres.od <= termin.dzien <= okres.do:
                pozycje.append(_pozycja(dzien, termin, None, None, None, blad))
            continue
        for obl in obliczenia:
            termin = _termin(obl)
            if not okres.od <= termin.dzien <= okres.do:
                continue
            kwota = obl.kwota("podatek").wartosc
            zostalo, zalatwiono = _zostalo(k, dzien, kwota)
            pozycje.append(_pozycja(dzien, termin, kwota, zostalo, zalatwiono, None))
    return tuple(pozycje)


def _obliczenia(k: Kontekst, dzien: date) -> tuple[Obliczenie, ...]:
    if not _podatnik(k, dzien):
        return ()
    _rok(k, dzien)
    d = _dane_dnia(k, dzien)
    return tuple(
        policz(WYBOR_EXIT, grupa, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)
        for grupa in grupy_do_liczenia(d, _limit(k, dzien))
    )


def _dane_dnia(k: Kontekst, dzien: date) -> DaneExit:
    odpowiedz = odpowiedzi(k, TEMAT_EXIT, Okres(dzien, dzien))
    skladniki: tuple[SkladnikExit, ...] = tuple(s for _, _, s in baza.czynne(k.conn, dzien, dzien))
    return DaneExit(
        zdarzenie=odpowiedz.zdarzenie,
        dzien=dzien,
        skladniki=skladniki,
        podatek_zagraniczny=odpowiedz.podatek_zagraniczny,
        dochod_zagraniczny=odpowiedz.dochod_zagraniczny,
        dzien_ustania_bytu=odpowiedz.dzien_ustania_bytu,
    )


def _zostalo(k: Kontekst, dzien: date, kwota: Decimal) -> tuple[Decimal | None, date | None]:
    miesiac = _miesiac(dzien)
    wplaty = _wplaty_miesiaca(k, miesiac)
    try:
        objete = objete_decyzja(k, Zobowiazanie67a.CIT_EXIT, miesiac)
    except Odmowa:
        # Nie wiadomo, jaka część podatku jest w decyzji, więc nie wiadomo, co zostało.
        return None, None
    zostalo = max(Decimal(0), kwota - sum((wartosc for _, wartosc in wplaty), Decimal(0)) - objete)
    zalatwiono = max((data for data, _ in wplaty), default=None) if kwota > 0 and zostalo == 0 else None
    return zostalo, zalatwiono


def _wplaty_miesiaca(k: Kontekst, miesiac: Okres) -> tuple[tuple[date, Decimal], ...]:
    wiersze = rdzen_zapisy.wplaty(k, RodzajWplaty.CIT_EXIT, miesiac.od.year)
    stornujace = {wiersz.koryguje_id for wiersz in wiersze if wiersz.rodzaj_zapisu is RodzajZapisu.STORNO}
    okres = f"{miesiac.od.year:04d}-{miesiac.od.month:02d}"
    return tuple(
        (wiersz.data, wiersz.kwota)
        for wiersz in wiersze
        if wiersz.rodzaj_zapisu is not RodzajZapisu.STORNO
        and wiersz.id not in stornujace
        and wiersz.okres == okres
    )


def _cofnij_odpowiedzi(k: Kontekst, okres: Okres, powod: str) -> None:
    for kod in ("zdarzenie", "dzien_ustania_bytu"):
        wpis = rdzen_zapisy.oswiadczenie(k, _RODZAJ, kod, okres)
        if wpis is not None:
            rdzen_zapisy.cofnij_oswiadczenie(k, wpis.id, powod)
    for kod in ("podatek_zagraniczny", "dochod_zagraniczny"):
        for kwota in rdzen_zapisy.kwoty_wpisane(k, _RODZAJ, okres):
            if kwota.kod == kod and kwota.okres == okres:
                rdzen_zapisy.cofnij_kwote(k, kwota.id, powod)


def _zapis(s: SkladnikExit, dzien: date) -> ZapisSkladnika:
    return ZapisSkladnika(
        dzien=dzien,
        nazwa=s.nazwa,
        wartosc_rynkowa_gr=na_grosze(s.wartosc_rynkowa),
        wartosc_podatkowa_gr=na_grosze(s.wartosc_podatkowa),
        zostaje=s.zostaje_w_polskim_zakladzie,
        cel=s.cel_czasowy,
        miesiace=s.miesiace_przeniesienia,
        zwolniony=s.zwolniony_art_24h,
    )


def _pozycja(
    dzien: date, termin: Termin, kwota: Decimal | None, zostalo: Decimal | None,
    zalatwiono: date | None, blad: Odmowa | None,
) -> Zobowiazanie:
    return Zobowiazanie(
        klucz=_KLUCZ_ZOBOWIAZANIA,
        nazwa=_NAZWA_ZOBOWIAZANIA,
        kwota=kwota,
        termin=termin,
        encja="exit_cit",
        encja_id=dzien.isoformat(),
        zostalo=zostalo,
        zalatwiono=zalatwiono,
        powod_braku_kwoty=None if blad is None else blad.opis(),
    )


def _termin(obl: Obliczenie) -> Termin:
    termin = obl.termin(KLUCZ_TERMIN)
    if termin is None:
        termin = obl.termin(KLUCZ_TERMIN_USTANIA)
    if termin is None:
        raise ValueError("Obliczenie zdarzenia bez terminu. To błąd programu.")
    return termin


def _dni(k: Kontekst, od: date, do: date) -> tuple[date, ...]:
    return tuple(sorted({dzien for _, dzien, _ in baza.czynne(k.conn, od, do)}))


def _limit(k: Kontekst, dzien: date) -> Decimal:
    return k.przepisy.wartosc(KLUCZ_CZAS, dzien).wartosc


def _podatnik(k: Kontekst, dzien: date) -> bool:
    # Dzień sprzed początku przepisów zostaje w starym programie, więc nie ma dla niego zdarzenia.
    if dzien < OD_ROKU_PODATKOWEGO:
        return False
    try:
        cechy = k.firma.na_dzien(dzien)
    except Odmowa as blad:
        # Firma bez cech tego dnia jeszcze nie istniała, więc nie ma podatku od niezrealizowanych zysków.
        if blad.kod != "firma.brak_cech":
            raise
        return False
    return WYBOR_EXIT.dostepnosc(cechy, dzien).stan is Stan.LICZY


def _rok(k: Kontekst, dzien: date) -> Okres:
    rok = rok_podatkowy(k, dzien)
    sprawdz_podatnika(k, rok)
    return rok


def _miesiac(dzien: date) -> Okres:
    return Okres(date(dzien.year, dzien.month, 1), ostatni_dzien_miesiaca(dzien))


def _data(dzien: date) -> str:
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"
