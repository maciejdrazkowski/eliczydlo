"""Prawo do odliczenia z formularza (`uslugi.prawo_odliczenia`): pojazd-50 z proporcją art. 90.

Liczby policzone ręcznie: import usług, VAT 1 000 zł do samochodu. Połowa z art. 86a ust. 1
to 500 zł. Proporcja z art. 90 za rok wynosi 40 %, więc odliczenie to 1 000 × 0,5 × 0,4 = 200 zł,
czyli udział 0,2. Bez poprawki udział wychodził 0,5 (500 zł), bo proporcja była ignorowana.
Obrót i proporcję podstawiamy monkeypatchem `_obroty_roku` i `proporcja_roku`, bo ich liczenie ma własne testy.
Udział pojazdu (połowa) przychodzi z rejestru stawek.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import korekty_vat, prawo_odliczenia
from tests.conftest import oznacz_podmiot
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy


def test_zaplata_z_przyszlosci_nie_radzi_zostawic_pola_puste_bo_data_jest_wymagana(monkeypatch):
    # `vat-kasowy zaplata --data` wymaga daty, więc komunikat nie może radzić zostawienia pola pustego. Ta sama bramka
    # obsługuje pole opcjonalne (towary UE), gdzie "nie wpisuj" znaczy to samo co pusty wpis.
    monkeypatch.setattr(prawo_odliczenia, "dzisiaj", lambda: date(2026, 9, 1))

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.data_zaplaty_nie_z_przyszlosci(date(2026, 9, 2))

    assert blad.value.kod == "rejestr_vat.data_zaplaty_przyszla"
    assert "zostaw pole puste" not in str(blad.value)
    assert "nie wpisuj jej" in str(blad.value)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _proporcja(monkeypatch, wartosc):
    """Rok poprzedni ze sprzedażą mieszaną i proporcją `wartosc` albo, przy `None`, bez obrotu."""
    calkowity = Decimal("0") if wartosc is None else Decimal("100000")
    z_prawem = Decimal("0") if wartosc is None else wartosc * calkowity
    monkeypatch.setattr(korekty_vat, "_obroty_roku", lambda conn, rok: (z_prawem, calkowity))
    monkeypatch.setattr(
        korekty_vat, "proporcja_roku", lambda conn, rok: SimpleNamespace(proporcja=wartosc)
    )


def test_pojazd_50_mnozy_polowe_przez_proporcje_art_90(monkeypatch):
    _proporcja(monkeypatch, Decimal("0.4"))

    assert prawo_odliczenia.prawo_do_odliczenia(None, "pojazd-50", 2026) == (
        "czesciowe",
        Decimal("0.2"),
        "pojazd_86a",
        Decimal("0.5"),
    )


def test_pojazd_50_bez_proporcji_odmawia_i_wskazuje_szacunek(monkeypatch):
    _proporcja(monkeypatch, None)

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(None, "pojazd-50", 2026)

    assert blad.value.kod == "rejestr_vat.nabycie_proporcja"
    assert "proporcję szacunkową" in str(blad.value)


def test_pojazd_50_przy_proporcji_zero_to_brak_odliczenia(monkeypatch):
    _proporcja(monkeypatch, Decimal("0"))

    assert prawo_odliczenia.prawo_do_odliczenia(None, "pojazd-50", 2026) == ("brak", None, None, Decimal("0.5"))


def test_proporcja_art90_bez_sprzedazy_zwolnionej_to_pelne_takze_ponizej_progu(conn):
    """Rok poprzedni i bieżący: 20 000 zł obrotu, całość z prawem. Proporcja 100 % wynika z danych, więc nie ma
    czego szacować."""
    # Bieżący rok czyta się z bazy (`_sprzedaz_bez_zwolnien`): zwolnienie w 2026 zmieniłoby wynik na szacunek, więc
    # test daje prawdziwe faktury obu lat zamiast podstawiać obroty.
    rv.zasilanie_sprzedaz(
        conn,
        _dodaj_fakture_sprzedazy(conn, numer="FV/2025/1", pozycje=(("23", "20000.00", "4600.00"),), data="2025-06-10"),
    )
    rv.zasilanie_sprzedaz(
        conn,
        _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "20000.00", "4600.00"),), data="2026-06-10"),
    )

    assert prawo_odliczenia.prawo_do_odliczenia(conn, "proporcja-art90", 2026) == ("pelne", None, "art90", None)


def test_proporcja_art90_zero_daje_brak_ze_zrodlem_art90(monkeypatch):
    # Liczby: obrót roku poprzedniego bez prawa do odliczenia, czyli proporcja 0 %. Źródło `art90` zostaje jak przy 100 %.
    _proporcja(monkeypatch, Decimal("0"))

    assert prawo_odliczenia.prawo_do_odliczenia(None, "proporcja-art90", 2026) == ("brak", None, "art90", None)


# Proporcja szacunkowa (art. 90 ust. 8): podatnik bez obrotu roku poprzedniego podaje ją sam.
# Liczby: WNT z VAT 1 000 zł, szacunek 60 %. Odliczenie 1 000 × 0,6 = 600 zł, nieodliczone 400 zł.
# Bez poprawki (brak parametru) ta funkcja odmawiała i nie dało się wybrać 60 %.


def test_proporcja_art90_bez_historii_bierze_szacunkowa_od_czlowieka(monkeypatch):
    _proporcja(monkeypatch, None)

    prawo, proporcja, podstawa, udzial = prawo_odliczenia.prawo_do_odliczenia(
        None, "proporcja-art90", 2026, proporcja_szacunkowa=Decimal("0.6")
    )

    assert (prawo, proporcja, podstawa, udzial) == ("czesciowe", Decimal("0.6"), "szacunek_ust8", None)
    assert rv.vat_nieodliczony(Decimal("1000.00"), prawo, proporcja) == Decimal("400.00")


def test_proporcja_art90_bez_historii_bez_szacunkowej_odmawia_z_wyborem(monkeypatch):
    _proporcja(monkeypatch, None)

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(None, "proporcja-art90", 2026)

    assert blad.value.kod == "rejestr_vat.nabycie_proporcja"
    assert "proporcję szacunkową" in str(blad.value)
    assert "prewspółczynnik" not in str(blad.value)


def test_pojazd_50_bez_proporcji_przyjmuje_szacunek_i_mnozy_go_przez_polowe(monkeypatch):
    # Obrót poniżej 30 000 zł: proporcja szacunkowa 60 % z ust. 8, połowa VAT 0,5 × 0,6 = 0,3.
    _proporcja(monkeypatch, None)

    assert prawo_odliczenia.prawo_do_odliczenia(
        None, "pojazd-50", 2026, proporcja_szacunkowa=Decimal("0.6")
    ) == ("czesciowe", Decimal("0.3"), "pojazd_86a", Decimal("0.5"))


def test_proporcja_szacunkowa_przy_znanej_proporcji_odmawia(monkeypatch):
    _proporcja(monkeypatch, Decimal("0.4"))

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(
            None, "proporcja-art90", 2026, proporcja_szacunkowa=Decimal("0.6")
        )

    assert blad.value.kod == "korekty.szacunek_zbedny"
    # Liczby: znana proporcja 40 %, szacunek 60 %. Bez poprawki komunikat nazywał szacunek „niepotrzebnym”,
    # a program nie mówił, że przypadku z art. 90 ust. 9 nie obsługuje.
    tekst = str(blad.value)
    assert "nie jest potrzebna" not in tekst
    assert "Program nie obsługuje przypadku z art. 90 ust. 9 ustawy o VAT" in tekst
    assert "proporcję z art. 90 (0.4)" in tekst


def test_szacunek_przy_znanej_proporcji_odmawia_takze_dla_pojazd_50(monkeypatch):
    _proporcja(monkeypatch, Decimal("0.4"))

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(None, "pojazd-50", 2026, proporcja_szacunkowa=Decimal("0.6"))

    assert blad.value.kod == "korekty.szacunek_zbedny"


def test_proporcja_szacunkowa_przy_pelnym_i_brak_odmawia(monkeypatch):
    _proporcja(monkeypatch, None)

    for wybor in ("pelne", "brak"):
        with pytest.raises(NieprawidloweDaneError) as blad:
            prawo_odliczenia.prawo_do_odliczenia(None, wybor, 2026, proporcja_szacunkowa=Decimal("0.6"))

        assert blad.value.kod == "rejestr_vat.proporcja_szacunkowa_bez_art90"


# Sprzedaż roku 2026 z np I obok zwolnionej: `_obroty_roku` odmawia kodem `korekty.np_bez_wskazania`.
# Ta sama reguła dla pojazd-50 i proporcja-art90: szacunek podatnika jest proporcją, a bez niego odmowa mówi, co podać.

_BLAD_NP_BEZ_WSKAZANIA = (
    "W 2026 r. jest sprzedaż poza krajem bez oznaczenia np II (100000.00 zł) obok sprzedaży zwolnionej."
)


def _np_bez_wskazania(monkeypatch):
    def obroty(_conn, _rok):
        raise NieprawidloweDaneError(_BLAD_NP_BEZ_WSKAZANIA, kod="korekty.np_bez_wskazania")

    monkeypatch.setattr(korekty_vat, "_obroty_roku", obroty)


@pytest.mark.parametrize("wybor", ["pojazd-50", "proporcja-art90"])
def test_np_bez_wskazania_odmowa_mowi_co_podac_bez_rady_np_ii_i_pelne(monkeypatch, wybor):
    _np_bez_wskazania(monkeypatch)

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(None, wybor, 2027)

    tekst = str(blad.value)
    assert blad.value.kod == "korekty.np_bez_wskazania"
    assert "bez oznaczenia np II (100000.00 zł)" in tekst  # treść usługi zostaje
    # Rada nie mówi „np II” dla każdej sprzedaży ani nie proponuje wyboru pełne albo brak.
    assert "np II" not in tekst.replace("bez oznaczenia np II (100000.00 zł)", "")
    assert "pełne" not in tekst
    assert "pelne" not in tekst
    assert "Poprawia się tylko faktura błędnie oznaczona" in tekst
    assert "usługa z art. 28b dla podatnika zidentyfikowanego do VAT UE (art. 100 ust. 1 pkt 4)" in tekst
    assert "proporcję z obrotu roku 2026 policzoną według art. 90 ust. 3" in tekst
    assert "art. 86 ust. 8 pkt 1" in tekst
    assert "proporcji za 2027" in tekst


@pytest.mark.parametrize(
    ("wybor", "oczekiwane"),
    [
        ("pojazd-50", ("czesciowe", Decimal("0.4"), "pojazd_86a", Decimal("0.5"))),
        ("proporcja-art90", ("czesciowe", Decimal("0.8"), "szacunek_ust8", None)),
    ],
)
def test_np_bez_wskazania_przyjmuje_szacunek_podatnika(monkeypatch, wybor, oczekiwane):
    # Szacunek 80 %: pojazd-50 odlicza połowę VAT razy 80 % = 40 %, proporcja-art90 odlicza 80 %.
    _np_bez_wskazania(monkeypatch)

    assert prawo_odliczenia.prawo_do_odliczenia(None, wybor, 2027, proporcja_szacunkowa=Decimal("0.8")) == oczekiwane


def test_np_bez_wskazania_szacunek_poza_zakresem_odmawia(monkeypatch):
    _np_bez_wskazania(monkeypatch)

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(None, "proporcja-art90", 2027, proporcja_szacunkowa=Decimal("1.2"))

    assert blad.value.kod == "korekty.szacunek_zly"


def test_proporcja_szacunkowa_poza_zakresem_odmawia(monkeypatch):
    _proporcja(monkeypatch, None)

    with pytest.raises(NieprawidloweDaneError) as blad:
        prawo_odliczenia.prawo_do_odliczenia(
            None, "proporcja-art90", 2026, proporcja_szacunkowa=Decimal("1.2")
        )

    assert blad.value.kod == "korekty.szacunek_zly"
