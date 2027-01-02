"""Zgłoszenie VAT-R, zmiana danych i usługi zgłoszeń: przykłady z opisu kroku N04-1-3.

Oczekiwane dni, rodzaje zgłoszeń i kody odmów są zapisane w teście ręcznie z tekstu art. 96 ust. 3, 3c, 5 i 12
ustawy o VAT oraz art. 113 ust. 4. Żadnej wartości nie liczy funkcja testowana.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from sqlite3 import Connection

import pytest

from eliczydlo.moduly.rdzen.dane_firma import Czestotliwosc, StatusRejestracji
from eliczydlo.moduly.vat.dane import (
    DaneVatR,
    DaneZmiany,
    OdnotujZgloszenie,
    RodzajZgloszenia,
    SprawdzVatR,
    ZapiszZdarzenie,
    ZdarzenieVatR,
    ZmianaStatusu,
)
from eliczydlo.moduly.vat.reguly_rejestracja import WYBOR_VAT_R, WYBOR_ZMIANA_DANYCH
from eliczydlo.moduly.vat.usluga_rejestracja import (
    odnotuj_zgloszenie,
    sprawdz_vat_r,
    zapisz_zdarzenie,
    zmien_status_vat,
    zobowiazania_vat_r,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
ZWOLNIONY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
CZYNNY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
KLUCZE_TERMINOW_VAT_R = (
    "vat.vat_r_pierwsza_sprzedaz",
    "vat.vat_r_utrata_zwolnienia",
    "vat.rezygnacja_ze_zwolnienia",
    "vat.rezygnacja_od_pierwszej_czynnosci",
)


def _vat_r(zdarzenie: ZdarzenieVatR, zarejestrowany: bool, dzien: date, cechy: Cechy = ZWOLNIONY) -> Obliczenie:
    return policz(
        WYBOR_VAT_R,
        DaneVatR(zdarzenie=zdarzenie, zarejestrowany=zarejestrowany),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=PRZEPISY,
    )


def _termin_vat_r(o: Obliczenie) -> date | None:
    for klucz in KLUCZE_TERMINOW_VAT_R:
        termin = o.termin(klucz)
        if termin is not None:
            return termin.dzien
    return None


@pytest.mark.parametrize(
    ("zdarzenie", "zarejestrowany", "dzien", "obowiazek", "rodzaj", "termin"),
    [
        # Utrata zwolnienia w poniedziałek 14.06.2027 przy zarejestrowanym podmiocie: aktualizacja do 13.06.2027, niedziela.
        (ZdarzenieVatR.UTRATA_ZWOLNIENIA, True, date(2027, 6, 14), True, "aktualizacja VAT-R", date(2027, 6, 13)),
        # Rezygnacja 17.06.2027 przed początkiem czerwca: zgłoszenie do 31.05.2027.
        (ZdarzenieVatR.REZYGNACJA, False, date(2027, 6, 17), True, "zgłoszenie VAT-R", date(2027, 5, 31)),
        # Pierwsza sprzedaż opodatkowana 1.03.2027: zgłoszenie do 28.02.2027.
        (ZdarzenieVatR.PIERWSZA_SPRZEDAZ_OPODATKOWANA, False, date(2027, 3, 1), True, "zgłoszenie VAT-R",
         date(2027, 2, 28)),
        # Rezygnacja od pierwszej czynności 20.10.2027: zgłoszenie do 19.10.2027.
        (ZdarzenieVatR.REZYGNACJA_OD_PIERWSZEJ, False, date(2027, 10, 20), True, "zgłoszenie VAT-R",
         date(2027, 10, 19)),
        # Dobrowolnie zwolniony 1.03.2027: przepis mówi „mogą złożyć”, więc obowiązku nie ma.
        (ZdarzenieVatR.DOBROWOLNIE_ZWOLNIONY, False, date(2027, 3, 1), False, None, None),
        # Zamiar SME niezarejestrowanego 1.03.2027: zgłoszenie przed powiadomieniem, bez terminu.
        (ZdarzenieVatR.ZAMIAR_SME, False, date(2027, 3, 1), True, "zgłoszenie VAT-R przed powiadomieniem SME", None),
        # Zamiar SME zarejestrowanego jako zwolniony: obowiązku nie ma.
        (ZdarzenieVatR.ZAMIAR_SME, True, date(2027, 3, 1), False, None, None),
        # Utrata zwolnienia 10.01.2026 przy zarejestrowanym podmiocie: aktualizacja do 9.01.2026.
        (ZdarzenieVatR.UTRATA_ZWOLNIENIA, True, date(2026, 1, 10), True, "aktualizacja VAT-R", date(2026, 1, 9)),
    ],
)
def test_vat_r_przyklady_z_opisu(
    zdarzenie: ZdarzenieVatR,
    zarejestrowany: bool,
    dzien: date,
    obowiazek: bool,
    rodzaj: str | None,
    termin: date | None,
) -> None:
    o = _vat_r(zdarzenie, zarejestrowany, dzien)
    assert o.ustalenie("obowiazek").wartosc is obowiazek
    if rodzaj is not None:
        assert o.ustalenie("rodzaj_zgloszenia").wartosc == rodzaj
    assert _termin_vat_r(o) == termin


def test_vat_r_czynny_odmawia_zgloszenia_juz_czynnego() -> None:
    with pytest.raises(Odmowa) as blad:
        _vat_r(ZdarzenieVatR.UTRATA_ZWOLNIENIA, True, date(2027, 6, 14), cechy=CZYNNY)
    assert blad.value.kod == "vat.juz_czynny"


def test_zmiana_danych_termin_i_obowiazek() -> None:
    # Dane spoza NIP 1.03.2027: 7 dni to 8.03.2027, poniedziałek.
    o = policz(
        WYBOR_ZMIANA_DANYCH,
        DaneZmiany(zarejestrowany=True, tylko_dane_z_nip=False, zmiana_urzedu=None),
        cechy=ZWOLNIONY,
        na_dzien=date(2027, 3, 1),
        przepisy=PRZEPISY,
    )
    assert o.ustalenie("obowiazek").wartosc is True
    assert o.termin("vat.vat_r_zmiana_danych").dzien == date(2027, 3, 8)


def test_zmiana_danych_przesuwa_termin_na_nastepny_dzien_roboczy() -> None:
    # 24.04.2027 + 7 dni to 1.05.2027, sobota. Kolejny dzień roboczy to 4.05.2027, bo 3.05 to święto.
    o = policz(
        WYBOR_ZMIANA_DANYCH,
        DaneZmiany(zarejestrowany=True, tylko_dane_z_nip=False, zmiana_urzedu=None),
        cechy=ZWOLNIONY,
        na_dzien=date(2027, 4, 24),
        przepisy=PRZEPISY,
    )
    termin = o.termin("vat.vat_r_zmiana_danych")
    assert termin.dzien_ustawowy == date(2027, 5, 1)
    assert termin.dzien == date(2027, 5, 4)


@pytest.mark.parametrize(
    ("dzien", "tylko_dane_z_nip", "zmiana_urzedu", "obowiazek", "termin"),
    [
        # 31.12.2026, tylko dane z NIP, ale zmiana urzędu: obowiązuje zdanie trzecie, 31.12 + 7 to 7.01.2027.
        (date(2026, 12, 31), True, True, True, date(2027, 1, 7)),
        # Ta sama sytuacja 1.01.2027: zdanie trzecie skreślone, obowiązku nie ma.
        (date(2027, 1, 1), True, True, False, None),
        # 31.12.2026, tylko dane z NIP, bez zmiany urzędu: obowiązku nie ma.
        (date(2026, 12, 31), True, False, False, None),
    ],
)
def test_zmiana_danych_zmiana_urzedu(
    dzien: date,
    tylko_dane_z_nip: bool,
    zmiana_urzedu: bool,
    obowiazek: bool,
    termin: date | None,
) -> None:
    o = policz(
        WYBOR_ZMIANA_DANYCH,
        DaneZmiany(zarejestrowany=True, tylko_dane_z_nip=tylko_dane_z_nip, zmiana_urzedu=zmiana_urzedu),
        cechy=ZWOLNIONY,
        na_dzien=dzien,
        przepisy=PRZEPISY,
    )
    assert o.ustalenie("obowiazek").wartosc is obowiazek
    wynik = o.termin("vat.vat_r_zmiana_danych")
    assert (None if wynik is None else wynik.dzien) == termin


def test_zmiana_danych_niezarejestrowany_nie_ma_zgloszenia() -> None:
    o = policz(
        WYBOR_ZMIANA_DANYCH,
        DaneZmiany(zarejestrowany=False, tylko_dane_z_nip=False, zmiana_urzedu=None),
        cechy=ZWOLNIONY,
        na_dzien=date(2027, 3, 1),
        przepisy=PRZEPISY,
    )
    assert o.ustalenie("obowiazek").wartosc is False


def test_zmiana_danych_bez_odpowiedzi_o_zmianie_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            WYBOR_ZMIANA_DANYCH,
            DaneZmiany(zarejestrowany=True, tylko_dane_z_nip=None, zmiana_urzedu=None),
            cechy=ZWOLNIONY,
            na_dzien=date(2027, 3, 1),
            przepisy=PRZEPISY,
        )
    assert blad.value.kod == "vat.brak_odpowiedzi_o_zmianie"
    assert blad.value.pole == "tylko_dane_z_nip"


def test_zmiana_danych_bez_odpowiedzi_o_urzedzie_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            WYBOR_ZMIANA_DANYCH,
            DaneZmiany(zarejestrowany=True, tylko_dane_z_nip=True, zmiana_urzedu=None),
            cechy=ZWOLNIONY,
            na_dzien=date(2026, 12, 31),
            przepisy=PRZEPISY,
        )
    assert blad.value.kod == "vat.brak_odpowiedzi_o_urzedzie"
    assert blad.value.pole == "zmiana_urzedu"


@pytest.fixture
def kontekst(tmp_path: Path) -> Iterator[Kontekst]:
    conn: Connection = baza_testowa(tmp_path / "firma.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=PRZEPISY)
    conn.close()


def test_status_czynny_od_dnia_utraty_nie_zmienia_terminu(kontekst: Kontekst) -> None:
    # Firma jest zwolniona do 13.06.2027, a czynna od 14.06.2027: termin VAT-R bierze cechy z dnia przed utratą.
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(
            OkresCech(okno=Okno(date(2026, 1, 1), date(2027, 6, 13)), cechy=ZWOLNIONY),
            OkresCech(okno=Okno(date(2027, 6, 14), None), cechy=CZYNNY),
        ),
    )
    k = replace(kontekst, firma=firma)
    o = sprawdz_vat_r(k, SprawdzVatR(zdarzenie=ZdarzenieVatR.UTRATA_ZWOLNIENIA, dzien=date(2027, 6, 14)))
    assert _termin_vat_r(o) == date(2027, 6, 13)


def test_zobowiazanie_z_zdarzeniem_i_odnotowanym_zgloszeniem(kontekst: Kontekst) -> None:
    zdarzenie = zapisz_zdarzenie(kontekst, ZapiszZdarzenie(ZdarzenieVatR.UTRATA_ZWOLNIENIA, date(2027, 6, 14)))
    okres = Okres(date(2027, 6, 1), date(2027, 6, 30))
    przed_zlozeniem = zobowiazania_vat_r(kontekst, okres)
    assert len(przed_zlozeniem) == 1
    assert przed_zlozeniem[0].termin.dzien == date(2027, 6, 13)
    assert przed_zlozeniem[0].zalatwiono is None
    odnotuj_zgloszenie(
        kontekst,
        OdnotujZgloszenie(
            rodzaj=RodzajZgloszenia.VAT_R,
            dzien=date(2027, 6, 11),
            zdarzenie_id=zdarzenie.id,
            sposob="Portal podatkowy",
        ),
    )
    po_zlozeniu = zobowiazania_vat_r(kontekst, okres)
    assert len(po_zlozeniu) == 1
    assert po_zlozeniu[0].zalatwiono == date(2027, 6, 11)


def test_status_czynny_kwartalnie_po_rejestracji_odmawia(kontekst: Kontekst) -> None:
    # Nowy czynny podatnik rozlicza VAT miesięcznie przez pierwszych 12 miesięcy, więc kwartał odmawia.
    with pytest.raises(Odmowa) as blad:
        zmien_status_vat(
            kontekst,
            ZmianaStatusu(
                status=StatusRejestracji.CZYNNY,
                od=date(2027, 6, 14),
                czestotliwosc=Czestotliwosc.KWARTALNA,
                podstawa="Zgłoszenie w urzędzie",
            ),
        )
    assert blad.value.kod == "vat.kwartal_po_rejestracji"
    assert blad.value.pole == "czestotliwosc"


def _czynna_od(kontekst: Kontekst, rejestracja: date, koniec_zwolnienia: date | None) -> Kontekst:
    # Status VAT zapisuje się przez `zmien_status_vat`, bo to z profilu VAT czyta `_metoda_kasowa`.
    # Gdy `koniec_zwolnienia` to None, firma nie ma historii przed rejestracją (czynna od sprzed programu).
    if koniec_zwolnienia is not None:
        zmien_status_vat(
            kontekst,
            ZmianaStatusu(status=StatusRejestracji.ZWOLNIONY, od=date(2025, 1, 1), czestotliwosc=None, podstawa="Zgłoszenie"),
        )
    zmien_status_vat(
        kontekst,
        ZmianaStatusu(
            status=StatusRejestracji.CZYNNY,
            od=rejestracja,
            czestotliwosc=Czestotliwosc.MIESIECZNA,
            podstawa="Zgłoszenie",
        ),
    )
    return kontekst


def test_kwartal_przed_uplywem_12_miesiecy_od_rejestracji_odmawia(kontekst: Kontekst) -> None:
    # Rejestracja 14.06.2027 r.: kwartał od 1.07.2027 r. wypada przed 1.06.2028 r., czyli przed upływem 12 miesięcy (art. 99 ust. 3a pkt 1).
    k = _czynna_od(kontekst, date(2027, 6, 14), date(2027, 6, 13))
    with pytest.raises(Odmowa) as blad:
        zmien_status_vat(
            k,
            ZmianaStatusu(
                status=StatusRejestracji.CZYNNY,
                od=date(2027, 7, 1),
                czestotliwosc=Czestotliwosc.KWARTALNA,
                podstawa="Zgłoszenie",
            ),
        )
    assert blad.value.kod == "vat.kwartal_po_rejestracji"


def test_kwartal_po_uplywie_12_miesiecy_od_rejestracji_przechodzi(kontekst: Kontekst) -> None:
    # Rejestracja 14.06.2026 r.: od 1.06.2027 r. przepisy o kwartałach już nie obowiązują, więc zmiana od 1.07.2027 r. przechodzi.
    k = _czynna_od(kontekst, date(2026, 6, 14), date(2026, 6, 13))
    wynik = zmien_status_vat(
        k,
        ZmianaStatusu(
            status=StatusRejestracji.CZYNNY,
            od=date(2027, 7, 1),
            czestotliwosc=Czestotliwosc.KWARTALNA,
            podstawa="Zgłoszenie",
        ),
    )
    assert wynik.od == date(2027, 7, 1)


def test_kwartal_bez_znanego_dnia_rejestracji_nie_blokuje(kontekst: Kontekst) -> None:
    # Historia zaczyna się od okna czynnego, więc dnia rejestracji nie znamy i program nie odmawia.
    k = _czynna_od(kontekst, date(2027, 6, 14), None)
    wynik = zmien_status_vat(
        k,
        ZmianaStatusu(
            status=StatusRejestracji.CZYNNY,
            od=date(2027, 7, 1),
            czestotliwosc=Czestotliwosc.KWARTALNA,
            podstawa="Zgłoszenie",
        ),
    )
    assert wynik.od == date(2027, 7, 1)


def test_status_czynny_bez_czestotliwosci_odmawia(kontekst: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        zmien_status_vat(
            kontekst,
            ZmianaStatusu(
                status=StatusRejestracji.CZYNNY,
                od=date(2027, 6, 14),
                czestotliwosc=None,
                podstawa="Zgłoszenie w urzędzie",
            ),
        )
    assert blad.value.kod == "vat.brak_czestotliwosci"


def test_odnotuj_vat_r_bez_zdarzenia_odmawia(kontekst: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        odnotuj_zgloszenie(
            kontekst,
            OdnotujZgloszenie(rodzaj=RodzajZgloszenia.VAT_R, dzien=date(2027, 6, 11), zdarzenie_id=None, sposob=""),
        )
    assert blad.value.kod == "vat.brak_zdarzenia"
