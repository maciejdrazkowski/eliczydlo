"""Daty faktury: data wystawienia i otrzymania, z wartościami przepisanymi z tabeli przykładów paczki."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.faktury.dane import SposobWystawienia
from eliczydlo.moduly.faktury.dane_daty import DaneDatFaktury
from eliczydlo.moduly.faktury.reguly import DATY
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from tests.silnik.przepisy_testowe import PrzepisyTestowe

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
P1_MARZEC = date(2026, 3, 10)
P1_LUTY = date(2026, 2, 6)
P1_STYCZEN = date(2027, 1, 4)


def _dane(
    sposob: SposobWystawienia,
    *,
    przeslano: date | None = None,
    numer: date | None = None,
    odbior: date | None = None,
    ust4: bool = False,
    awaria_po: bool = False,
) -> DaneDatFaktury:
    return DaneDatFaktury(sposob, przeslano, numer, odbior, ust4, awaria_po)


def _licz(dane: DaneDatFaktury, p1: date) -> Obliczenie:
    return policz(DATY, dane, cechy=JDG, na_dzien=p1, przepisy=PrzepisyTestowe())


# Wiersze tabeli „faktury/daty_faktury” z przykładów paczki: dane, dzień na fakturze, wystawiona i otrzymana albo None.
PRZYKLADY = (
    pytest.param(
        _dane(SposobWystawienia.KSEF, przeslano=date(2026, 3, 10), numer=date(2026, 3, 11)),
        P1_MARZEC, date(2026, 3, 10), date(2026, 3, 11), id="001",
    ),
    pytest.param(
        _dane(SposobWystawienia.KSEF, przeslano=date(2026, 3, 11), numer=date(2026, 3, 11)),
        P1_MARZEC, date(2026, 3, 10), date(2026, 3, 11), id="002",
    ),
    pytest.param(
        _dane(SposobWystawienia.KSEF, przeslano=date(2026, 3, 9), numer=date(2026, 3, 9)),
        P1_MARZEC, date(2026, 3, 9), date(2026, 3, 9), id="003",
    ),
    pytest.param(
        _dane(SposobWystawienia.KSEF, przeslano=date(2026, 3, 10), numer=date(2026, 3, 10),
              odbior=date(2026, 3, 12), ust4=True),
        P1_MARZEC, date(2026, 3, 10), date(2026, 3, 12), id="004",
    ),
    pytest.param(
        _dane(SposobWystawienia.OFFLINE24, numer=date(2026, 2, 9)),
        P1_LUTY, date(2026, 2, 6), date(2026, 2, 9), id="005",
    ),
    pytest.param(
        _dane(SposobWystawienia.OFFLINE24, numer=date(2026, 2, 9), odbior=date(2026, 2, 6), ust4=True),
        P1_LUTY, date(2026, 2, 6), date(2026, 2, 6), id="006",
    ),
    pytest.param(
        _dane(SposobWystawienia.NIEDOSTEPNOSC, numer=date(2027, 1, 7)),
        P1_STYCZEN, date(2027, 1, 4), date(2027, 1, 7), id="007",
    ),
    pytest.param(
        _dane(SposobWystawienia.AWARIA, numer=date(2027, 1, 6), odbior=date(2027, 1, 5)),
        P1_STYCZEN, date(2027, 1, 4), date(2027, 1, 5), id="008",
    ),
    pytest.param(
        _dane(SposobWystawienia.AWARIA, numer=date(2027, 1, 6), odbior=date(2027, 1, 6)),
        P1_STYCZEN, date(2027, 1, 4), date(2027, 1, 6), id="009",
    ),
    pytest.param(
        _dane(SposobWystawienia.AWARIA, numer=date(2027, 1, 6), odbior=date(2027, 1, 7)),
        P1_STYCZEN, date(2027, 1, 4), date(2027, 1, 6), id="010",
    ),
    pytest.param(
        _dane(SposobWystawienia.AWARIA, numer=date(2027, 1, 6), odbior=date(2027, 1, 7), ust4=True),
        P1_STYCZEN, date(2027, 1, 4), date(2027, 1, 7), id="011",
    ),
    pytest.param(
        _dane(SposobWystawienia.AWARIA_CALKOWITA, odbior=date(2027, 1, 5)),
        P1_STYCZEN, date(2027, 1, 4), date(2027, 1, 5), id="012",
    ),
    pytest.param(
        _dane(SposobWystawienia.POZA_KSEF), P1_STYCZEN, date(2027, 1, 4), None, id="013",
    ),
    pytest.param(
        _dane(SposobWystawienia.OFFLINE24, numer=date(2026, 2, 19), odbior=date(2026, 2, 10), awaria_po=True),
        P1_LUTY, date(2026, 2, 6), date(2026, 2, 10), id="015",
    ),
    pytest.param(
        _dane(SposobWystawienia.OFFLINE24, numer=date(2026, 2, 19), awaria_po=True),
        P1_LUTY, date(2026, 2, 6), date(2026, 2, 19), id="016",
    ),
    pytest.param(
        _dane(SposobWystawienia.KSEF, przeslano=date(2026, 3, 10), numer=date(2026, 3, 10), ust4=True),
        P1_MARZEC, date(2026, 3, 10), None, id="017",
    ),
    pytest.param(_dane(SposobWystawienia.AWARIA), P1_STYCZEN, date(2027, 1, 4), None, id="018"),
)


@pytest.mark.parametrize(("dane", "p1", "wystawiona", "otrzymana"), PRZYKLADY)
def test_przyklad_dat_faktury(dane: DaneDatFaktury, p1: date, wystawiona: date, otrzymana: date | None) -> None:
    obl = _licz(dane, p1)
    assert obl.ustalenie("data_wystawienia").wartosc == wystawiona
    if otrzymana is None:
        assert obl.ustalenie("otrzymana").wartosc is False
        with pytest.raises(KeyError):
            obl.ustalenie("data_otrzymania")
    else:
        assert obl.ustalenie("otrzymana").wartosc is True
        assert obl.ustalenie("data_otrzymania").wartosc == otrzymana


def test_wynik_nie_ma_kwot() -> None:
    obl = _licz(_dane(SposobWystawienia.OFFLINE24, numer=date(2026, 2, 9)), P1_LUTY)
    assert obl.kwoty == ()


def test_ksef_przeslano_po_dacie_daje_dzien_na_fakturze() -> None:
    # Przesłano 11.03 przy dacie na fakturze 10.03: art. 106nda ust. 16 liczy fakturę jak offline, z datą z faktury.
    obl = _licz(_dane(SposobWystawienia.KSEF, przeslano=date(2026, 3, 11), numer=date(2026, 3, 11)), P1_MARZEC)
    assert obl.ustalenie("przeslano_po_dacie").wartosc is True
    assert obl.ustalenie("data_wystawienia").wartosc == P1_MARZEC
    assert obl.ustalenie("data_wystawienia").przepisy[0].jednostka == "art. 106nda ust. 16"


def test_ksef_przeslano_w_dniu_lub_przed_dacie_daje_dzien_przeslania() -> None:
    # Przesłano 9.03 przed datą na fakturze 10.03: data wystawienia to dzień przesłania (art. 106na ust. 1).
    obl = _licz(_dane(SposobWystawienia.KSEF, przeslano=date(2026, 3, 9), numer=date(2026, 3, 9)), P1_MARZEC)
    assert obl.ustalenie("przeslano_po_dacie").wartosc is False
    assert obl.ustalenie("data_wystawienia").wartosc == date(2026, 3, 9)
    assert obl.ustalenie("data_wystawienia").przepisy[0].jednostka == "art. 106na ust. 1"


def test_ksef_bez_przeslania_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(SposobWystawienia.KSEF), P1_MARZEC)
    assert blad.value.kod == "faktury.nie_przeslano"
    assert blad.value.pole == "przeslano"
    assert blad.value.co_dalej == "Wyślij fakturę do KSeF."


@pytest.mark.parametrize(
    "sposob",
    [
        SposobWystawienia.OFFLINE24,
        SposobWystawienia.NIEDOSTEPNOSC,
        SposobWystawienia.AWARIA,
        SposobWystawienia.AWARIA_CALKOWITA,
        SposobWystawienia.POZA_KSEF,
    ],
)
def test_inne_sposoby_wystawienia_daja_dzien_na_fakturze(sposob: SposobWystawienia) -> None:
    # Przesłanie nie wpływa na datę wystawienia tych sposobów, nawet gdy dzień przesłania jest podany.
    obl = _licz(_dane(sposob, przeslano=date(2026, 3, 20)), P1_MARZEC)
    assert obl.ustalenie("data_wystawienia").wartosc == P1_MARZEC


def test_nabywca_ust4_liczy_faktyczne_otrzymanie_a_nie_numer() -> None:
    # Nabywca z art. 106gb ust. 4 odebrał 12.03, a numer jest 10.03: liczy się odbiór, nie numer.
    obl = _licz(
        _dane(SposobWystawienia.KSEF, przeslano=date(2026, 3, 10), numer=date(2026, 3, 10),
              odbior=date(2026, 3, 12), ust4=True),
        P1_MARZEC,
    )
    assert obl.ustalenie("data_otrzymania").wartosc == date(2026, 3, 12)
    with pytest.raises(KeyError):
        obl.ustalenie("otrzymano_po_numerze")


def test_nabywca_ust4_bez_odbioru_nie_bierze_numeru() -> None:
    # Bez faktycznego otrzymania program nie przyjmuje numeru KSeF jako daty otrzymania.
    dane = _dane(SposobWystawienia.KSEF, przeslano=date(2026, 3, 10), numer=date(2026, 3, 10), ust4=True)
    obl = _licz(dane, P1_MARZEC)
    assert obl.ustalenie("otrzymana").wartosc is False


def test_awaria_odbior_po_numerze_daje_numer() -> None:
    # Odbiór 7.01 po numerze 6.01: faktura z numerem KSeF jest otrzymana najpóźniej w dniu numeru.
    obl = _licz(_dane(SposobWystawienia.AWARIA, numer=date(2027, 1, 6), odbior=date(2027, 1, 7)), P1_STYCZEN)
    assert obl.ustalenie("otrzymano_po_numerze").wartosc is True
    assert obl.ustalenie("data_otrzymania").wartosc == date(2027, 1, 6)
    assert obl.ustalenie("data_otrzymania").przepisy[0].jednostka == "art. 106nf ust. 10"


def test_awaria_po_wystawieniu_offline_liczy_sie_z_przepisu_nha() -> None:
    # Offline24 z komunikatem o awarii: odbiór 10.02 przed numerem 19.02, więc liczy się odbiór (art. 106nha pkt 1).
    obl = _licz(
        _dane(SposobWystawienia.OFFLINE24, numer=date(2026, 2, 19), odbior=date(2026, 2, 10), awaria_po=True),
        P1_LUTY,
    )
    assert obl.ustalenie("otrzymano_po_numerze").wartosc is False
    assert obl.ustalenie("data_otrzymania").wartosc == date(2026, 2, 10)
    assert obl.ustalenie("data_otrzymania").przepisy[0].jednostka == "art. 106nha pkt 1"


def test_poza_ksef_bez_odbioru_nie_ma_daty_otrzymania() -> None:
    obl = _licz(_dane(SposobWystawienia.POZA_KSEF), P1_STYCZEN)
    assert obl.ustalenie("otrzymana").wartosc is False
    with pytest.raises(KeyError):
        obl.ustalenie("data_otrzymania")
