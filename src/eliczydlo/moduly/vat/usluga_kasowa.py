"""Usługi małego podatnika i metody kasowej VAT: limit, obowiązek z wpłat i zapis sprzedaży brutto.

Odczyty niczego nie zapisują. Zapis idzie przez rdzeń kwot wpisanych, który sam otwiera transakcję i pisze dziennik.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.bank import usluga_odczyt as bank_odczyt
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.vat.dane import (
    DaneKasowe,
    DaneMalego,
    RodzajMalego,
    SprawdzKasowa,
    SprawdzMalego,
    ZapiszSprzedazBrutto,
    Zapisane,
)
from eliczydlo.moduly.vat.reguly_kasowa import WYBOR_KASOWA_OBOWIAZEK, WYBOR_MALY_PODATNIK
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = (
    "vat.brak_sprzedazy_brutto",
    "vat.wplata_z_przyszlosci",
)

# Sprzedaż brutto za rok to kwota wpisana rdzenia: rodzaj, kod z nazwy `RodzajMalego` i okres roku sprzedaży.
RODZAJ_PRZYCHODU = "maly_podatnik_przychod"
_UZYTKOWNIK = "uzytkownik"


def _sprzedaz_brutto(k: Kontekst, rok: int, rodzaj: RodzajMalego) -> Decimal:
    # Limit badanego roku liczy się z sprzedaży roku poprzedniego. Zero jest poprawnym wpisem, brak wpisu nie jest zerem.
    kwota = usluga_zapisy.kwota_wpisana(k, RODZAJ_PRZYCHODU, rodzaj.name, Okres.rok(rok - 1))
    if kwota is None:
        raise Odmowa(
            kod="vat.brak_sprzedazy_brutto",
            komunikat=f"Brakuje sprzedaży z VAT za {rok - 1} r.",
            co_dalej="Wpisz ją, także zero, i wróć do sprawdzenia.",
            pole="rok",
        )
    return kwota


def _kurs_euro(k: Kontekst, rok: int) -> Decimal:
    # Kurs bierze się z dnia z przepisu na 1 stycznia roku. Brak kursu zgłasza rdzeń, a ta usługa go nie zgaduje.
    poczatek = date(rok, 1, 1)
    dzien = k.przepisy.termin("vat.maly_podatnik_dzien_kursu", poczatek, wersja_na=poczatek).dzien
    return rdzen_usluga.kurs_nbp_dnia(k, "EUR", dzien).kurs


def _dzien_czynny(k: Kontekst, rok: int) -> date:
    # Limit liczy się z 1 stycznia. Gdy firma wtedy nie była czynna, bierze się pierwszy dzień roku, w którym była.
    poczatek = date(rok, 1, 1)
    koniec = date(rok, 12, 31)
    dni = [
        max(okres.okno.od, poczatek)
        for okres in k.firma.okresy
        if okres.cechy.vat is StatusVat.CZYNNY
        and okres.okno.od <= koniec
        and (okres.okno.do is None or okres.okno.do >= poczatek)
    ]
    return min(dni, default=poczatek)


def _nabywca_czynny(k: Kontekst, polecenie: SprawdzKasowa) -> bool | None:
    # Nabywca bez NIP nie jest czynnym podatnikiem VAT. Status sprawdzony na inny dzień się nie bierze.
    if polecenie.nabywca_nip is None:
        return False
    return bank_odczyt.status_vat_na_dzien(k, polecenie.nabywca_nip, polecenie.wydanie)


def maly_podatnik(k: Kontekst, polecenie: SprawdzMalego) -> Obliczenie:
    dane = DaneMalego(
        rodzaj=polecenie.rodzaj,
        wartosc_z_podatkiem=_sprzedaz_brutto(k, polecenie.rok, polecenie.rodzaj),
        kurs=_kurs_euro(k, polecenie.rok),
    )
    dzien = _dzien_czynny(k, polecenie.rok)
    return policz(
        WYBOR_MALY_PODATNIK,
        dane,
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def kasowa_obowiazek(k: Kontekst, polecenie: SprawdzKasowa) -> Obliczenie:
    dzis = k.zegar.dzis()
    for numer, wplata in enumerate(polecenie.wplaty):
        if wplata.dzien > dzis:
            raise Odmowa(
                kod="vat.wplata_z_przyszlosci",
                komunikat="Wpłata ma datę późniejszą niż dzisiaj.",
                co_dalej="Popraw datę wpłaty.",
                pole=f"wplaty.{numer}.dzien",
            )
    dane = DaneKasowe(
        wydanie=polecenie.wydanie,
        nabywca_czynny=_nabywca_czynny(k, polecenie),
        brutto=polecenie.brutto,
        wplaty=polecenie.wplaty,
    )
    return policz(
        WYBOR_KASOWA_OBOWIAZEK,
        dane,
        cechy=k.firma.na_dzien(polecenie.dzien),
        na_dzien=polecenie.dzien,
        przepisy=k.przepisy,
    )


def zapisz_sprzedaz_brutto(k: Kontekst, polecenie: ZapiszSprzedazBrutto) -> Zapisane:
    # Zapis nie sprawdza formy ani statusu VAT, bo limit potrzebuje sprzedaży także firmy zwolnionej.
    kwota_id = usluga_zapisy.wpisz_kwote(
        k,
        RODZAJ_PRZYCHODU,
        polecenie.rodzaj.name,
        Okres.rok(polecenie.rok),
        polecenie.kwota,
        _UZYTKOWNIK,
    )
    return Zapisane(id=kwota_id)
