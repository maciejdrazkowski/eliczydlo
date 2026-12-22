"""Okres VAT dla usług z art. 19a ust. 5 pkt 4 ustawy o VAT (najem, dzierżawa, leasing, media, telekomunikacja,
ochrona, stała obsługa prawna i biurowa, energia, gaz).

Obowiązek powstaje z wystawieniem faktury, najpóźniej z upływem terminu płatności (ust. 5 pkt 4 i ust. 7).
Faktura niesie okres rozliczeniowy (art. 106i ust. 8), więc nie podlega odmowie z art. 106i ust. 7 (60 dni).
Kwoty liczone ręcznie: netto 1000,00 zł x 23% = 230,00 zł VAT, zawsze w jednym okresie.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.podatki.momenty import data_obowiazku_vat, okres_miesieczny

_NS = {"f": "http://crd.gov.pl/wzor/2025/06/25/13775/"}
_SPRZEDAWCA = Podmiot(nip="1122003017", nazwa="Jan Kowalski", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa")
_NABYWCA = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")


def _dane(
    data_wystawienia: date,
    data_sprzedazy: date,
    *,
    termin_platnosci: date | None,
    okresowa: bool = True,
    usluga_budowlana: bool = False,
) -> DaneFaktury:
    return DaneFaktury(
        numer="FV/2026/7",
        data_wystawienia=data_wystawienia,
        data_sprzedazy=data_sprzedazy,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Czynsz najmu",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="23",
            ),
        ),
        termin_platnosci=termin_platnosci,
        usluga_art19a_5pkt4=okresowa,
        usluga_budowlana=usluga_budowlana,
    )


def test_czynsz_wystawiony_przed_grudniem_idzie_do_listopada():
    # Czynsz za grudzień: faktura wystawiona 28.11.2026, data sprzedaży 31.12.2026, termin płatności 10.12.2026.
    # Obowiązek z wystawienia (28.11) wcześniejszy niż termin płatności, więc okres 2026-11, nie 2026-12.
    obowiazek = data_obowiazku_vat(
        date(2026, 12, 31),
        date(2026, 11, 28),
        usluga_budowlana=False,
        nabywca_rodzaj_id="nip",
        usluga_art19a_5pkt4=True,
        termin_platnosci=date(2026, 12, 10),
    )
    assert obowiazek == date(2026, 11, 28)
    assert okres_miesieczny(obowiazek) == "2026-11"


def test_faktura_wystawiona_po_terminie_platnosci_idzie_z_terminem():
    # Ust. 7: przy opóźnieniu obowiązek z upływem terminu płatności (10.12.2026), nie z wystawieniem 15.12.2026.
    obowiazek = data_obowiazku_vat(
        date(2026, 12, 31),
        date(2026, 12, 15),
        usluga_budowlana=False,
        nabywca_rodzaj_id="nip",
        usluga_art19a_5pkt4=True,
        termin_platnosci=date(2026, 12, 10),
    )
    assert obowiazek == date(2026, 12, 10)
    assert okres_miesieczny(obowiazek) == "2026-12"


def test_okres_bez_terminu_platnosci_to_odmowa():
    with pytest.raises(ValueError, match="terminu płatności"):
        _dane(date(2026, 11, 28), date(2026, 12, 31), termin_platnosci=None)


def test_okres_nie_laczy_sie_z_usluga_budowlana():
    with pytest.raises(ValueError, match="budowlana"):
        _dane(
            date(2026, 11, 28),
            date(2026, 12, 31),
            termin_platnosci=date(2026, 12, 10),
            usluga_budowlana=True,
        )


def test_okresowa_faktura_ponad_60_dni_przed_sprzedaza_przechodzi():
    # Wystawiona 2026-08-05, sprzedaż 2026-12-01 (118 dni później). Wyjątek z art. 106i ust. 8 dla okresu
    # rozliczeniowego, więc odmowy z ust. 7 nie ma.
    dane = _dane(date(2026, 8, 5), date(2026, 12, 1), termin_platnosci=date(2026, 8, 20))
    assert dane.data_sprzedazy == date(2026, 12, 1)


def test_zwykla_faktura_ponad_60_dni_nadal_odmowa():
    with pytest.raises(ValueError, match="60. dnia"):
        _dane(date(2026, 8, 5), date(2026, 12, 1), termin_platnosci=None, okresowa=False)


def test_okresowa_faktura_niesie_okres_zamiast_p_6():
    dane = _dane(date(2026, 11, 28), date(2026, 12, 31), termin_platnosci=date(2026, 12, 10))
    xml = etree.fromstring(buduj_fa3(dane, data_wytworzenia=None))
    assert xml.xpath("//f:Fa/f:P_6", namespaces=_NS) == []
    assert xml.xpath("//f:Fa/f:OkresFa/f:P_6_Od/text()", namespaces=_NS) == ["2026-12-01"]
    assert xml.xpath("//f:Fa/f:OkresFa/f:P_6_Do/text()", namespaces=_NS) == ["2026-12-31"]
