"""Usługa utraty zwolnienia na bazie SQLite: zapis i cofnięcie, wpłaty, podatek po utracie, zobowiązania i dostępność.

Przykłady O34 do O38 z opisu kroku, odmowy usługi i dostępność listy dla formy firmy.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import baza_utrata, usluga_inwestycje, usluga_inwestycje_utrata as usluga
from eliczydlo.moduly.pit.dane_inwestycje import DochodZwolniony, KwotyMiesiaca, PodstawaZwolnienia, RodzajPomocy
from eliczydlo.moduly.pit.dane_inwestycje_utrata import (
    CofnijUtrate,
    PodatekPoUtracie,
    WpiszWplateUtraty,
    ZapiszUtrate,
)
from eliczydlo.moduly.pit.operacje_inwestycje_utrata import OPERACJE_INWESTYCJI_UTRATY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "pit_utrata.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy)
    conn.close()


def _firma(k: Kontekst, forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie) -> Kontekst:
    cechy = Cechy(forma=forma, ksiega=ksiega, opodatkowanie=opodatkowanie, vat=StatusVat.ZWOLNIONY)
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _o_dniu(k: Kontekst, dzien: datetime) -> Kontekst:
    return replace(k, zegar=Zegar(dzien.replace(tzinfo=UTC)))


def _psi_2026(k: Kontekst) -> int:
    # Decyzja wydana 1.02.2026 z najwyższą pomocą 80 000 zł, dla jednoosobowej firmy.
    return usluga_inwestycje.dodaj_inwestycje(
        k,
        podstawa=PodstawaZwolnienia.PSI,
        numer="PSI-1/2026",
        dzien_wszczecia=date(2026, 1, 10),
        dzien_wydania=date(2026, 2, 1),
        # Od wszczęcia 10.01.2026 czas decyzji PSI to od 10 do 15 lat, więc koniec musi wypaść najwcześniej w 2036 r.
        dzien_konca=date(2036, 12, 31),
        rodzaj_pomocy=RodzajPomocy.INWESTYCJA,
        dzien_startu_pomocy=None,
        max_pomoc=Decimal("80000"),
    )


def _zapisz(k: Kontekst, inwestycja_id: int, dzien: date, *, kwartalne: bool = False) -> int:
    return usluga.zapisz_utrate(
        k,
        ZapiszUtrate(
            inwestycja_id=inwestycja_id,
            wspolnik_id=None,
            dzien_utraty=dzien,
            wplaty_kwartalne=kwartalne,
            jedna_decyzja_albo_osobne_ksiegi=True,
            podatek_niezaplacony=Decimal("30000"),
        ),
    ).id


def test_zapis_zwraca_podatek_i_termin_u1(k: Kontekst) -> None:
    inwestycja_id = _psi_2026(k)
    wynik = usluga.zapisz_utrate(
        k,
        ZapiszUtrate(
            inwestycja_id=inwestycja_id,
            wspolnik_id=None,
            dzien_utraty=date(2027, 5, 10),
            wplaty_kwartalne=False,
            jedna_decyzja_albo_osobne_ksiegi=True,
            podatek_niezaplacony=Decimal("30000"),
        ),
    )
    assert wynik.id > 0
    assert wynik.do_zaplaty == Decimal("30000")
    assert wynik.termin == date(2027, 7, 20)
    assert "20.07.2027" in wynik.zdanie
    assert "policz ponownie" in wynik.zdanie


def test_podglad_nie_zapisuje_utraty(k: Kontekst) -> None:
    inwestycja_id = _psi_2026(k)
    podglad = usluga.podglad_utraty(
        k,
        ZapiszUtrate(
            inwestycja_id=inwestycja_id,
            wspolnik_id=None,
            dzien_utraty=date(2027, 5, 10),
            wplaty_kwartalne=False,
            jedna_decyzja_albo_osobne_ksiegi=True,
            podatek_niezaplacony=Decimal("30000"),
        ),
    )
    assert podglad.do_zaplaty == Decimal("30000")
    assert podglad.termin == date(2027, 7, 20)
    assert baza_utrata.utraty_czynne(k.conn) == ()


def test_utrata_przed_wydaniem_decyzji_odmawia(k: Kontekst) -> None:
    inwestycja_id = _psi_2026(k)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, inwestycja_id, date(2026, 1, 31))
    assert blad.value.kod == "pit.inwestycja_utrata_przed_wydaniem"
    assert blad.value.pole == "dzien_utraty"


def test_ujemny_podatek_odmawia(k: Kontekst) -> None:
    inwestycja_id = _psi_2026(k)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_utrate(
            k,
            ZapiszUtrate(
                inwestycja_id=inwestycja_id,
                wspolnik_id=None,
                dzien_utraty=date(2027, 5, 10),
                wplaty_kwartalne=False,
                jedna_decyzja_albo_osobne_ksiegi=True,
                podatek_niezaplacony=Decimal("-1"),
            ),
        )
    assert blad.value.kod == "pit.ulga_kwota_ujemna"


def test_ryczalt_odmawia_przy_zapisie(k: Kontekst) -> None:
    inwestycja_id = _psi_2026(k)
    ryczalt = _firma(k, Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT)
    with pytest.raises(Odmowa) as blad:
        _zapisz(ryczalt, inwestycja_id, date(2027, 5, 10))
    assert blad.value.kod == "pit.inwestycja_utrata_ryczalt"


def test_cofniecie_zdejmuje_utrate_z_zobowiazan(k: Kontekst) -> None:
    inwestycja_id = _psi_2026(k)
    utrata_id = _zapisz(k, inwestycja_id, date(2027, 5, 10))
    assert len(usluga.zobowiazania_inwestycji(k, Okres.rok(2027))) == 1
    cofniecie_id = usluga.cofnij_utrate(k, CofnijUtrate(id=utrata_id, powod="Zły dzień."))
    assert cofniecie_id > 0
    assert usluga.zobowiazania_inwestycji(k, Okres.rok(2027)) == ()
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_utrate(k, CofnijUtrate(id=utrata_id, powod="Drugi raz."))
    assert blad.value.kod == "pit.inwestycja_utrata_brak"


def test_zobowiazanie_bez_wplat_ma_pelna_kwote_i_termin(k: Kontekst) -> None:
    inwestycja_id = _psi_2026(k)
    utrata_id = _zapisz(k, inwestycja_id, date(2027, 5, 10))
    zobowiazania = usluga.zobowiazania_inwestycji(k, Okres.rok(2027))
    assert len(zobowiazania) == 1
    zobowiazanie = zobowiazania[0]
    assert zobowiazanie.klucz == "pit.inwestycja_utrata"
    assert zobowiazanie.kwota == Decimal("30000")
    assert zobowiazanie.termin.dzien == date(2027, 7, 20)
    assert zobowiazanie.encja == "inwestycja_utrata"
    assert zobowiazanie.encja_id == str(utrata_id)
    assert zobowiazanie.zostalo == Decimal("30000")
    assert zobowiazanie.zalatwiono is None


def test_wplata_do_utraty_grudniowej_odmawia(k: Kontekst) -> None:
    inwestycja_id = _psi_2026(k)
    utrata_id = _zapisz(k, inwestycja_id, date(2027, 12, 10))
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_wplate_utraty(k, WpiszWplateUtraty(utrata_id=utrata_id, data=date(2027, 12, 20), kwota=Decimal("1")))
    assert blad.value.kod == "pit.utrata_w_zeznaniu"
    assert blad.value.pole == "utrata_id"


def test_grudniowa_utrata_stoi_w_podatku_za_rok_bez_pozycji_zobowiazania(k: Kontekst) -> None:
    # O36: utrata 10.12.2027 płaci się w zeznaniu, więc zobowiązanie jej nie pokazuje.
    inwestycja_id = _psi_2026(k)
    _zapisz(k, inwestycja_id, date(2027, 12, 10))
    assert usluga.podatek_po_utracie(k, 2027, None) == PodatekPoUtracie(
        grudzien=Decimal("30000"), z_wlasnym_terminem=Decimal("0")
    )
    assert usluga.zobowiazania_inwestycji(k, Okres.rok(2027)) == ()


def test_wplata_20000_zostawia_10000_do_zaplaty(k: Kontekst) -> None:
    # O34: utrata U1, wpłata 20 000 zł dnia 20.07.2027, pozostaje 10 000 zł.
    inwestycja_id = _psi_2026(k)
    utrata_id = _zapisz(k, inwestycja_id, date(2027, 5, 10))
    dzis = _o_dniu(k, datetime(2027, 7, 20, 12, 0))
    usluga.zapisz_wplate_utraty(
        dzis, WpiszWplateUtraty(utrata_id=utrata_id, data=date(2027, 7, 20), kwota=Decimal("20000"))
    )
    assert usluga.podatek_po_utracie(dzis, 2027, None) == PodatekPoUtracie(
        grudzien=Decimal("0"), z_wlasnym_terminem=Decimal("10000")
    )
    zobowiazanie = usluga.zobowiazania_inwestycji(dzis, Okres.rok(2027))[0]
    assert zobowiazanie.zostalo == Decimal("10000")
    assert zobowiazanie.zalatwiono is None


def test_druga_wplata_zamyka_podatek_i_podaje_dzien_zalatwienia(k: Kontekst) -> None:
    # O35: druga wpłata 10 000 zł dnia 2.08.2027 kończy należność.
    inwestycja_id = _psi_2026(k)
    utrata_id = _zapisz(k, inwestycja_id, date(2027, 5, 10))
    dzis = _o_dniu(k, datetime(2027, 8, 2, 12, 0))
    usluga.zapisz_wplate_utraty(
        dzis, WpiszWplateUtraty(utrata_id=utrata_id, data=date(2027, 7, 20), kwota=Decimal("20000"))
    )
    usluga.zapisz_wplate_utraty(
        dzis, WpiszWplateUtraty(utrata_id=utrata_id, data=date(2027, 8, 2), kwota=Decimal("10000"))
    )
    assert usluga.podatek_po_utracie(dzis, 2027, None) == PodatekPoUtracie(
        grudzien=Decimal("0"), z_wlasnym_terminem=Decimal("0")
    )
    zobowiazanie = usluga.zobowiazania_inwestycji(dzis, Okres.rok(2027))[0]
    assert zobowiazanie.zostalo == Decimal("0")
    assert zobowiazanie.zalatwiono == date(2027, 8, 2)


# O28: utrata PSI 10.05.2027 zapisana. Lista za 2027 pokazuje 30 000 zł z terminem 20.07.2027,
# a zwolnienie za czerwiec 2027 to wiersz z zerami, bo miesiąc utraty i następne nie są zwolnione.
def test_o28_lista_pokazuje_utrate_a_czerwiec_daje_zera(k: Kontekst) -> None:
    inwestycja_id = _psi_2026(k)
    for miesiac in ("2027-01", "2027-02", "2027-03", "2027-04"):
        usluga_inwestycje.zapisz_kwoty_inwestycji(
            k,
            inwestycja_id,
            miesiac,
            KwotyMiesiaca(
                przychod=Decimal("10000"),
                koszty=Decimal("4000"),
                podatek_zwolniony=Decimal("0"),
                na_terenie_z_decyzji=True,
                obejscie_prawa=False,
            ),
        )
    usluga_inwestycje.zapisz_pomoc(k, inwestycja_id, 2027, Decimal("80000"))
    _zapisz(k, inwestycja_id, date(2027, 5, 10))

    lista = usluga_inwestycje.lista_inwestycji(k, 2027)
    assert len(lista.wiersze) == 1
    assert lista.wiersze[0].utrata == "30 000,00 zł do 20.07.2027"

    zwolnienie = usluga_inwestycje.dochod_zwolniony_inwestycje(k, Okres(date(2027, 6, 1), date(2027, 6, 30)), None)
    assert zwolnienie == (
        DochodZwolniony(
            podstawa=PodstawaZwolnienia.PSI,
            przychod=Decimal("0"),
            koszty=Decimal("0"),
            dochod=Decimal("0"),
        ),
    )


def test_rok_bez_utraty_daje_zera(k: Kontekst) -> None:
    # O38: bez utraty w roku podatek po utracie to dwa zera.
    assert usluga.podatek_po_utracie(k, 2027, None) == PodatekPoUtracie(
        grudzien=Decimal("0"), z_wlasnym_terminem=Decimal("0")
    )


def test_dostepnosc_listy_dla_formy(k: Kontekst) -> None:
    # O39: CIT nie ma inwestycji, ryczałt tak samo, a skala liczy.
    dzien = date(2027, 12, 31)
    cit = _firma(k, Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT)
    ryczalt = _firma(k, Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT)
    skala = _firma(k, Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA)
    assert usluga.dostepnosc_inwestycji(cit, dzien).stan is Stan.NIE_DOTYCZY
    assert usluga.dostepnosc_inwestycji(ryczalt, dzien).stan is Stan.NIE_DOTYCZY
    assert usluga.dostepnosc_inwestycji(skala, dzien).stan is Stan.LICZY


def test_operacje_maja_wlasne_cofniecia() -> None:
    operacje = {operacja.klucz: operacja for operacja in OPERACJE_INWESTYCJI_UTRATY}
    assert set(operacje) == {
        "pit.inwestycja_utrata_zapisz",
        "pit.inwestycja_utrata_cofnij",
        "pit.inwestycja_utrata_wplata",
    }
    zapis = operacje["pit.inwestycja_utrata_zapisz"]
    assert zapis.cofa_operacja is not None
    assert zapis.cofa_operacja.operacja == "pit.inwestycja_utrata_cofnij"
    wplata = operacje["pit.inwestycja_utrata_wplata"]
    assert wplata.cofa_operacja is not None
    assert wplata.cofa_operacja.operacja == "rdzen.wpis_cofnij"
