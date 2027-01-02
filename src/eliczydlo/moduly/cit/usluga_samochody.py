"""Usługa kosztów samochodów CIT: odpis dla kpir, koszt składki, opłat i używania oraz dowód emisji.

Odpis niczego nie zapisuje, bo jego nadwyżkę zapisuje `ujmij_odpis` w transakcji odpisu. Koszt z formularza zapisuje
nadwyżkę jako różnicę przez `dodaj_roznica`. Dowód to oświadczenia rdzenia, więc każda zmiana idzie do dziennika.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.cit.dane_roznice import CharakterRoznicy, DodajRoznice, KategoriaNkup, RodzajRoznicy, ZrodloPrzychodow
from eliczydlo.moduly.cit.dane_samochody import (
    DaneOplatySamochodu,
    DaneSamochodOdpis,
    DaneUbezpieczeniaSamochodu,
    DaneUzywaniaSamochodu,
    DodajKosztSamochodu,
    DowodEmisji,
    RodzajKosztuSamochodu,
    ZapiszDowodSamochodu,
    ZapisanyDowodSamochodu,
    WynikKosztuSamochodu,
)
from eliczydlo.moduly.cit.reguly_samochody import (
    WYBOR_SAMOCHOD_ODPIS,
    WYBOR_SAMOCHOD_OPLATY,
    WYBOR_SAMOCHOD_UBEZPIECZENIE,
    WYBOR_SAMOCHOD_UZYWANIE,
)
from eliczydlo.moduly.cit.usluga_roznice import dodaj_roznice
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy, sprawdz_podatnika
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = ("cit.samochod_brak_danych",)

_RODZAJ_DOWODU = "cit.samochod_dowod"
_POWOD_NOWEJ_ODPOWIEDZI = "Nowa odpowiedź"
_OPIS_BRAK_DANYCH = "Brakuje danych dla wybranego rodzaju kosztu."


def _rok(k: Kontekst, dzien: date) -> Okres:
    # Każda usługa licząca rok najpierw sprawdza, czy firma jest zwykłym podatnikiem CIT.
    rok = rok_podatkowy(k, dzien)
    sprawdz_podatnika(k, rok)
    return rok


def _kod(srodek_id: int, czesc: str) -> str:
    return f"{srodek_id}:{czesc}"


def _tak_nie(tekst: str) -> bool:
    if tekst == "tak":
        return True
    if tekst == "nie":
        return False
    raise ValueError(f"Oświadczenie tak/nie ma wartość {tekst!r}. To błąd danych.")


def _z_dowodem(k: Kontekst, srodek_id: int, dane: DaneSamochodOdpis) -> DaneSamochodOdpis:
    # Puste pola dowodu uzupełnia oświadczenie zapisane pod dniem wprowadzenia, a podane pola zostają.
    okres = Okres(dane.data_wprowadzenia, dane.data_wprowadzenia)
    dowod = dane.dowod_emisji
    zgoda = dane.elektryczny_po_zgodzie_ke
    if dowod is None:
        emisja = rdzen_zapisy.oswiadczenie(k, _RODZAJ_DOWODU, _kod(srodek_id, "emisja"), okres)
        if emisja is not None:
            dowod = DowodEmisji[emisja.wartosc.upper()]
    if zgoda is None:
        zgoda_wpis = rdzen_zapisy.oswiadczenie(k, _RODZAJ_DOWODU, _kod(srodek_id, "zgoda_ke"), okres)
        if zgoda_wpis is not None:
            zgoda = _tak_nie(zgoda_wpis.wartosc)
    return replace(dane, dowod_emisji=dowod, elektryczny_po_zgodzie_ke=zgoda)


def odpis_samochodu(k: Kontekst, srodek_id: int, dane: DaneSamochodOdpis, dzien: date) -> Obliczenie:
    """Odpis samochodu liczony na dzień raty. Uzupełnia dowód z oświadczeń i niczego nie zapisuje."""
    _rok(k, dzien)
    return policz(
        WYBOR_SAMOCHOD_ODPIS,
        _z_dowodem(k, srodek_id, dane),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def _brak_danych() -> Odmowa:
    return Odmowa(
        kod="cit.samochod_brak_danych",
        komunikat=_OPIS_BRAK_DANYCH,
        co_dalej="Wypełnij część formularza dla tego rodzaju.",
        pole="rodzaj",
    )


def _ubezpieczenie(p: DodajKosztSamochodu) -> DaneUbezpieczeniaSamochodu:
    if p.skladka is None or p.wartosc_ubezpieczenia is None:
        raise _brak_danych()
    return DaneUbezpieczeniaSamochodu(p.skladka, p.wartosc_ubezpieczenia)


def _oplata(p: DodajKosztSamochodu) -> DaneOplatySamochodu:
    if (
        p.umowa is None
        or p.krocej_niz_6_miesiecy is None
        or p.kategoria_samochodu is None
        or p.splata_wartosci is None
        or p.pozostala_oplata is None
        or p.eksploatacja is None
        or p.wartosc_samochodu is None
        or p.uzytek_mieszany is None
    ):
        raise _brak_danych()
    return DaneOplatySamochodu(
        umowa=p.umowa,
        krocej_niz_6_miesiecy=p.krocej_niz_6_miesiecy,
        kategoria=p.kategoria_samochodu,
        dowod_emisji=p.dowod_emisji,
        splata_wartosci=p.splata_wartosci,
        pozostala_oplata=p.pozostala_oplata,
        eksploatacja=p.eksploatacja,
        wartosc_samochodu=p.wartosc_samochodu,
        wartosc_ubezpieczenia=p.wartosc_ubezpieczenia,
        uzytek_mieszany=p.uzytek_mieszany,
    )


def _uzywanie(p: DodajKosztSamochodu) -> DaneUzywaniaSamochodu:
    if p.wydatki is None or p.tylko_firmowo is None or p.ewidencja_vat is None or p.zwolniony_z_ewidencji is None:
        raise _brak_danych()
    return DaneUzywaniaSamochodu(p.wydatki, p.tylko_firmowo, p.ewidencja_vat, p.zwolniony_z_ewidencji)


def dodaj_koszt_samochodu(k: Kontekst, p: DodajKosztSamochodu) -> WynikKosztuSamochodu:
    """Liczy koszt wybranego rodzaju i zapisuje część niepodatkową jako różnicę. Zero nie zapisuje niczego."""
    na_dzien = _rok(k, p.data_ujecia).do
    cechy = k.firma.na_dzien(na_dzien)
    match p.rodzaj:
        case RodzajKosztuSamochodu.UBEZPIECZENIE:
            wynik = policz(WYBOR_SAMOCHOD_UBEZPIECZENIE, _ubezpieczenie(p), cechy=cechy, na_dzien=na_dzien, przepisy=k.przepisy)
            nkup = wynik.kwota("skladka_nkup").wartosc
            kategoria = KategoriaNkup.SAMOCHOD_UBEZPIECZENIE
        case RodzajKosztuSamochodu.OPLATA:
            wynik = policz(WYBOR_SAMOCHOD_OPLATY, _oplata(p), cechy=cechy, na_dzien=na_dzien, przepisy=k.przepisy)
            nkup = wynik.kwota("oplata_nkup").wartosc
            kategoria = KategoriaNkup.SAMOCHOD_OPLATY
        case RodzajKosztuSamochodu.UZYWANIE:
            wynik = policz(WYBOR_SAMOCHOD_UZYWANIE, _uzywanie(p), cechy=cechy, na_dzien=na_dzien, przepisy=k.przepisy)
            nkup = wynik.kwota("wydatki_nkup").wartosc
            kategoria = KategoriaNkup.SAMOCHOD_UZYWANIE
        case _:
            assert_never(p.rodzaj)
    if nkup == 0:
        return WynikKosztuSamochodu(None, Decimal(0), ("Cały wydatek jest kosztem podatkowym.",))
    zapisana = dodaj_roznice(
        k,
        DodajRoznice(
            rodzaj=RodzajRoznicy.NKUP,
            zrodlo=ZrodloPrzychodow.INNE,
            kategoria=kategoria,
            data_ujecia=p.data_ujecia,
            kwota=nkup,
            opis=p.opis,
            charakter=CharakterRoznicy.TRWALY,
            dekret_id=p.dekret_id,
        ),
    )
    return WynikKosztuSamochodu(zapisana, nkup, zapisana.uwagi)


def _zapisz_wartosc(k: Kontekst, srodek_id: int, czesc: str, okres: Okres, wartosc: str | None) -> None:
    # Nowa odpowiedź zastępuje czynną, a `None` tylko ją cofa. Wpis zawsze idzie przez rdzeń.
    kod = _kod(srodek_id, czesc)
    czynna = rdzen_zapisy.oswiadczenie(k, _RODZAJ_DOWODU, kod, okres)
    if czynna is not None:
        rdzen_zapisy.cofnij_oswiadczenie(k, czynna.id, _POWOD_NOWEJ_ODPOWIEDZI)
    if wartosc is not None:
        rdzen_zapisy.zapisz_oswiadczenie(k, _RODZAJ_DOWODU, kod, okres, wartosc, k.zegar.dzis())


def zapisz_dowod_samochodu(k: Kontekst, p: ZapiszDowodSamochodu) -> ZapisanyDowodSamochodu:
    okres = Okres(p.dzien, p.dzien)
    emisja = None if p.dowod_emisji is None else p.dowod_emisji.name.lower()
    zgoda = None if p.elektryczny_po_zgodzie_ke is None else ("tak" if p.elektryczny_po_zgodzie_ke else "nie")
    with transakcja(k.conn):
        _zapisz_wartosc(k, p.srodek_id, "emisja", okres, emisja)
        _zapisz_wartosc(k, p.srodek_id, "zgoda_ke", okres, zgoda)
    return ZapisanyDowodSamochodu(p.srodek_id, p.dzien)
