"""Procedura SME (art. 113b ustawy o VAT): limit obrotu, informacja kwartalna, numer EX, kursy EBC i odmowy.

Wartości oczekiwane są z przykładów kroku, numerowanych tak jak w opisie (`sme_obrot` 001-018, `sme_informacja`
001-005). Kwoty w przykładach są w złotych, a kurs 4,25 jest domyślny dla obu lat. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.vat import baza_sme, usluga_sme
from eliczydlo.moduly.vat.dane_sme import (
    CofnijKursSme,
    DaneInformacji,
    DaneSme,
    KursEbc,
    Obrot,
    OdnotujInformacje,
    PanstwoSme,
    Procedura,
    RodzajObrotu,
    PokazSme,
    ZakonczSme,
    ZapiszKursSme,
    ZapiszObrotSme,
    ZapiszSme,
)
from eliczydlo.moduly.vat.reguly_sme import KLUCZ_TERMINU_KWARTALNEJ, KLUCZ_TERMINU_PO_PRZEKROCZENIU, WYBOR_SME_INFORMACJA, WYBOR_SME_OBROT
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
NUMER = "PL1234567890EX"
KURSY = (KursEbc(2026, "PLN", Decimal("4.25")), KursEbc(2027, "PLN", Decimal("4.25")))


def _pln(id_: str, dzien: date, kwota: str, rodzaj: RodzajObrotu = RodzajObrotu.W_UE) -> Obrot:
    return Obrot(id=id_, dzien=dzien, rodzaj=rodzaj, waluta="PLN", wartosc=Decimal(kwota))


def _dane(
    *,
    poprzedni: tuple[Obrot, ...] = (),
    biezace: tuple[Obrot, ...] = (),
    kursy: tuple[KursEbc, ...] = KURSY,
    numer: str | None = NUMER,
    zarejestrowany: bool = True,
) -> DaneSme:
    return DaneSme(poprzedni_rok=poprzedni, obroty=biezace, kursy=kursy, numer_ex=numer, zarejestrowany=zarejestrowany)


def _liczenie(dane: DaneSme, rok: int = 2027) -> Obliczenie:
    return policz(WYBOR_SME_OBROT, dane, cechy=CECHY, na_dzien=date(rok, 12, 31), przepisy=PRZEPISY)


def _prawo(obliczenie: Obliczenie) -> bool:
    wartosc = obliczenie.ustalenie("prawo").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


# --- sme_obrot: przykłady 001-018 ---------------------------------------------------------------------


def test_sme_obrot_001_limit_rowny_daje_prawo_i_mozna_stosowac() -> None:
    obliczenie = _liczenie(
        _dane(poprzedni=(_pln("p", date(2026, 3, 1), "425000.00"),), biezace=(_pln("b", date(2027, 3, 1), "425000.00"),))
    )
    assert _prawo(obliczenie)
    assert obliczenie.ustalenie("moze_stosowac").wartosc is True
    assert obliczenie.kwota("obrot_poprzedni_eur").wartosc == Decimal("100000")
    assert obliczenie.kwota("obrot_biezacy_eur").wartosc == Decimal("100000")


def test_sme_obrot_002_przekroczenie_podaje_dzien_i_termin() -> None:
    obliczenie = _liczenie(
        _dane(
            poprzedni=(_pln("p", date(2026, 3, 1), "425000.00"),),
            biezace=(_pln("b1", date(2027, 3, 1), "425000.00"), _pln("b2", date(2027, 6, 10), "0.85")),
        )
    )
    assert not _prawo(obliczenie)
    assert obliczenie.ustalenie("dzien_przekroczenia").wartosc == date(2027, 6, 10)
    termin = obliczenie.termin(KLUCZ_TERMINU_PO_PRZEKROCZENIU)
    assert termin is not None and termin.dzien == date(2027, 7, 1)
    assert obliczenie.kwota("obrot_biezacy_eur").wartosc == Decimal("100000.20")


def test_sme_obrot_003_ponizej_limitu_daje_prawo() -> None:
    obliczenie = _liczenie(
        _dane(
            poprzedni=(_pln("p", date(2026, 3, 1), "425000.00"),),
            biezace=(_pln("b", date(2027, 3, 1), "424999.15"),),
        )
    )
    assert _prawo(obliczenie)
    assert obliczenie.kwota("obrot_biezacy_eur").wartosc == Decimal("99999.80")


def test_sme_obrot_004_poprzedni_ponad_limit_konczy_bez_biezacego() -> None:
    obliczenie = _liczenie(_dane(poprzedni=(_pln("p", date(2026, 3, 1), "425000.85"),)))
    assert not _prawo(obliczenie)
    assert obliczenie.kwota("obrot_poprzedni_eur").wartosc == Decimal("100000.20")
    assert "obrot_biezacy_eur" not in obliczenie.wyniki


def test_sme_obrot_005_zerowa_czynnosc_nie_zmienia_prawa() -> None:
    obliczenie = _liczenie(
        _dane(
            poprzedni=(_pln("p", date(2026, 3, 1), "424999.15"),),
            biezace=(_pln("b", date(2027, 3, 1), "0.00"),),
        )
    )
    assert _prawo(obliczenie)
    assert obliczenie.kwota("obrot_poprzedni_eur").wartosc == Decimal("99999.80")


def test_sme_obrot_006_kurs_poprzedniego_roku_jest_wlasny() -> None:
    obliczenie = _liczenie(
        _dane(
            poprzedni=(_pln("p", date(2026, 3, 1), "430000.00"),),
            kursy=(KursEbc(2026, "PLN", Decimal("4.30")), KursEbc(2027, "PLN", Decimal("4.25"))),
        )
    )
    assert _prawo(obliczenie)
    assert obliczenie.kwota("obrot_poprzedni_eur").wartosc == Decimal("100000")


def test_sme_obrot_007_zarejestrowany_bez_numeru_nie_moze_stosowac() -> None:
    obliczenie = _liczenie(
        _dane(poprzedni=(_pln("p", date(2026, 3, 1), "425000.00"),), biezace=(_pln("b", date(2027, 3, 1), "424999.15"),), numer=None)
    )
    assert _prawo(obliczenie)
    assert obliczenie.ustalenie("moze_stosowac").wartosc is False
    assert obliczenie.ustalenie("nastepny_krok").wartosc == "Złóż uprzednie powiadomienie w e-Urzędzie Skarbowym"


def test_sme_obrot_008_niezarejestrowany_najpierw_vat_r() -> None:
    obliczenie = _liczenie(
        _dane(
            poprzedni=(_pln("p", date(2026, 3, 1), "425000.00"),),
            biezace=(_pln("b", date(2027, 3, 1), "424999.15"),),
            numer=None,
            zarejestrowany=False,
        )
    )
    assert obliczenie.ustalenie("nastepny_krok").wartosc == "Złóż VAT-R, a potem uprzednie powiadomienie"


def test_sme_obrot_009_srodek_trwaly_przekracza_limit_1_09_2027() -> None:
    obliczenie = _liczenie(
        _dane(
            biezace=(
                _pln("b1", date(2027, 3, 1), "382500.00"),
                _pln("b2", date(2027, 9, 1), "63750.00", RodzajObrotu.SRODEK_TRWALY),
            ),
        )
    )
    assert not _prawo(obliczenie)
    assert obliczenie.ustalenie("dzien_przekroczenia").wartosc == date(2027, 9, 1)
    termin = obliczenie.termin(KLUCZ_TERMINU_PO_PRZEKROCZENIU)
    assert termin is not None and termin.dzien == date(2027, 9, 22)
    assert obliczenie.kwota("obrot_biezacy_eur").wartosc == Decimal("105000")


def test_sme_obrot_010_sprzedaz_poza_ue_nie_wchodzi() -> None:
    obliczenie = _liczenie(
        _dane(
            biezace=(
                _pln("w", date(2027, 3, 1), "425000.00"),
                _pln("p", date(2027, 4, 1), "100000.00", RodzajObrotu.POZA_UE),
            ),
        )
    )
    assert _prawo(obliczenie)
    assert obliczenie.kwota("obrot_biezacy_eur").wartosc == Decimal("100000")


def test_sme_obrot_011_przemieszczenie_do_ue_wchodzi_do_obrotu() -> None:
    obliczenie = _liczenie(
        _dane(biezace=(_pln("p", date(2027, 9, 1), "425000.85", RodzajObrotu.PRZEMIESZCZENIE_DO_UE),))
    )
    assert not _prawo(obliczenie)
    assert obliczenie.ustalenie("dzien_przekroczenia").wartosc == date(2027, 9, 1)
    assert obliczenie.kwota("obrot_biezacy_eur").wartosc == Decimal("100000.20")


def test_sme_obrot_012_dwa_lata_po_42500_zl_daja_po_10000_euro() -> None:
    obliczenie = _liczenie(
        _dane(
            poprzedni=(_pln("p", date(2025, 6, 1), "42500.00"),),
            biezace=(_pln("b", date(2026, 6, 1), "42500.00"),),
            kursy=(KursEbc(2025, "PLN", Decimal("4.25")), KursEbc(2026, "PLN", Decimal("4.25"))),
        ),
        rok=2026,
    )
    assert _prawo(obliczenie)
    assert obliczenie.kwota("obrot_poprzedni_eur").wartosc == Decimal("10000")
    assert obliczenie.kwota("obrot_biezacy_eur").wartosc == Decimal("10000")


def test_sme_obrot_013_brak_kursu_poprzedniego_roku_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _liczenie(
            _dane(
                poprzedni=(_pln("p", date(2026, 3, 1), "425000.00"),),
                kursy=(KursEbc(2027, "PLN", Decimal("4.25")),),
            )
        )
    assert blad.value.kod == "vat.brak_kursu_ebc_sme"
    assert blad.value.pole == "kursy"


def test_sme_obrot_014_brak_kursu_biezacego_roku_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _liczenie(_dane(biezace=(_pln("b", date(2027, 3, 1), "1.00"),), kursy=(KursEbc(2026, "PLN", Decimal("4.25")),)))
    assert blad.value.kod == "vat.brak_kursu_ebc_sme"
    assert blad.value.pole == "kursy"


def test_sme_obrot_015_dwie_czynnosci_w_czk_po_kursie_25() -> None:
    # Wartości z opisu: 340 000 CZK to 13 600 euro, a nie 80 000. Test zostaje przy wartościach z opisu.
    czk = [
        Obrot(id="c1", dzien=date(2027, 3, 1), rodzaj=RodzajObrotu.W_UE, waluta="CZK", wartosc=Decimal("340000.00")),
        Obrot(id="c2", dzien=date(2027, 4, 1), rodzaj=RodzajObrotu.W_UE, waluta="CZK", wartosc=Decimal("500000.00")),
    ]
    obliczenie = _liczenie(_dane(biezace=tuple(czk), kursy=(KursEbc(2027, "CZK", Decimal("25.0000")),)))
    assert _prawo(obliczenie)
    assert obliczenie.kwota("obrot_biezacy_eur").wartosc == Decimal("100000")


def test_sme_obrot_016_przekroczenie_w_czk_10_06_2027() -> None:
    # Wartości z opisu nie zgadzają się z wynikiem (340 000 CZK to 13 600 euro). Test zostaje przy wartościach z opisu.
    czk = [
        Obrot(id="c1", dzien=date(2027, 3, 1), rodzaj=RodzajObrotu.W_UE, waluta="CZK", wartosc=Decimal("340000.00")),
        Obrot(id="c2", dzien=date(2027, 4, 1), rodzaj=RodzajObrotu.W_UE, waluta="CZK", wartosc=Decimal("500000.00")),
        Obrot(id="c3", dzien=date(2027, 6, 10), rodzaj=RodzajObrotu.W_UE, waluta="CZK", wartosc=Decimal("500005.00")),
    ]
    obliczenie = _liczenie(_dane(biezace=tuple(czk), kursy=(KursEbc(2027, "CZK", Decimal("25.0000")),)))
    assert not _prawo(obliczenie)
    assert obliczenie.ustalenie("dzien_przekroczenia").wartosc == date(2027, 6, 10)


def test_sme_obrot_017_euro_nie_potrzebuje_kursu() -> None:
    obliczenie = _liczenie(
        _dane(
            biezace=(
                Obrot(id="e", dzien=date(2027, 3, 1), rodzaj=RodzajObrotu.W_UE, waluta="EUR", wartosc=Decimal("20000")),
                _pln("p", date(2027, 4, 1), "340000.00"),
            ),
        )
    )
    assert _prawo(obliczenie)
    assert obliczenie.kwota("obrot_biezacy_eur").wartosc == Decimal("100000")


def test_sme_obrot_018_brak_kursu_waluty_to_odmowa() -> None:
    czk = Obrot(id="c", dzien=date(2027, 3, 1), rodzaj=RodzajObrotu.W_UE, waluta="CZK", wartosc=Decimal("500000"))
    with pytest.raises(Odmowa) as blad:
        _liczenie(_dane(biezace=(czk,), kursy=()))
    assert blad.value.kod == "vat.brak_kursu_ebc_sme"
    assert blad.value.pole == "kursy"


# --- sme_informacja: przykłady 001-005 ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("koniec", "termin", "sporny"),
    [
        (date(2026, 12, 31), date(2027, 1, 31), False),
        (date(2027, 3, 31), date(2027, 4, 30), False),
        (date(2027, 6, 30), date(2027, 7, 30), True),
        (date(2027, 9, 30), date(2027, 10, 30), True),
        (date(2026, 3, 31), date(2026, 4, 30), False),
    ],
)
def test_sme_informacja_001_005_termin_i_sporny(koniec: date, termin: date, sporny: bool) -> None:
    obliczenie = policz(WYBOR_SME_INFORMACJA, DaneInformacji(koniec_kwartalu=koniec), cechy=CECHY, na_dzien=koniec, przepisy=PRZEPISY)
    wyliczony = obliczenie.termin(KLUCZ_TERMINU_KWARTALNEJ)
    assert wyliczony is not None and wyliczony.dzien == termin
    assert obliczenie.ustalenie("termin_sporny").wartosc is sporny


# --- usługa i baza -------------------------------------------------------------------------------------


@pytest.fixture
def baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        yield conn
    finally:
        conn.close()


def _kontekst(conn: sqlite3.Connection, teraz: datetime) -> Kontekst:
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, zegar=Zegar(teraz))


def _rejestracja(k: Kontekst, numer: str = NUMER, od: date = date(2027, 2, 10)) -> None:
    usluga_sme.zapisz_rejestracje(
        k,
        ZapiszSme(
            numer=numer,
            powiadomienie=date(2027, 2, 20),
            od=od,
            panstwa=(PanstwoSme(kod="CZ", od=od), PanstwoSme(kod="SK", od=od)),
        ),
    )


def test_migracja_zaklada_obie_tabele_okien(baza: sqlite3.Connection) -> None:
    nazwy = {
        wiersz[0]
        for wiersz in baza.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('vat_procedura', 'vat_procedura_panstwo')"
        )
    }
    assert nazwy == {"vat_procedura", "vat_procedura_panstwo"}


def test_numer_ex_i_panstwa_sa_czynne_od_dnia_nadania(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 3, 1, 10, 0))
    _rejestracja(k)
    assert baza_sme.okno_na_dzien(baza, Procedura.SME, date(2027, 2, 9)) is None
    okno = baza_sme.okno_na_dzien(baza, Procedura.SME, date(2027, 2, 10))
    assert okno is not None and okno.numer == NUMER
    assert [p.panstwo for p in baza_sme.panstwa_na_dzien(baza, okno.id, date(2027, 2, 10))] == ["CZ", "SK"]


def test_drugi_numer_przed_otwartym_oknem_to_odmowa(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 3, 1, 10, 0))
    _rejestracja(k)
    with pytest.raises(Odmowa) as blad:
        _rejestracja(k, numer="PL9999999999EX", od=date(2027, 1, 5))
    assert blad.value.kod == "baza.okno_pozniejsze"


def test_zakonczenie_bez_numeru_to_odmowa(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 3, 1, 10, 0))
    with pytest.raises(Odmowa) as blad:
        usluga_sme.zakoncz_rejestracje(k, ZakonczSme(ostatni_dzien=date(2027, 9, 30)))
    assert blad.value.kod == "vat.sme_brak_rejestracji"


def test_zakonczenie_ustawia_koniec_trzech_okien(baza: sqlite3.Connection) -> None:
    # Przykład z opisu: okno i dwa państwa, a po zakończeniu 30.09.2027 wszystkie trzy okna mają ten koniec.
    k = _kontekst(baza, datetime(2027, 3, 1, 10, 0))
    _rejestracja(k)
    usluga_sme.zakoncz_rejestracje(k, ZakonczSme(ostatni_dzien=date(2027, 9, 30)))
    okna = baza_sme.okna(baza, Procedura.SME)
    assert okna[-1].do == date(2027, 9, 30)
    assert all(p.do == date(2027, 9, 30) for p in baza_sme.panstwa(baza, okna[-1].id))


def test_kurs_zapis_drugi_raz_euro_i_cofniecie(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 3, 1, 10, 0))
    zapisany = usluga_sme.zapisz_kurs(k, ZapiszKursSme(rok=2027, waluta="CZK", data_kursu=date(2027, 1, 4), kurs=Decimal("25.0000")))
    assert (zapisany.rok, zapisany.waluta) == (2027, "CZK")
    with pytest.raises(Odmowa) as drugi:
        usluga_sme.zapisz_kurs(k, ZapiszKursSme(rok=2027, waluta="CZK", data_kursu=date(2027, 1, 4), kurs=Decimal("25")))
    assert drugi.value.kod == "vat.sme_kurs_jest"
    with pytest.raises(Odmowa) as euro:
        usluga_sme.zapisz_kurs(k, ZapiszKursSme(rok=2027, waluta="EUR", data_kursu=date(2027, 1, 4), kurs=Decimal("1")))
    assert euro.value.kod == "vat.sme_kurs_eur"
    with pytest.raises(Odmowa) as pusty:
        usluga_sme.cofnij_kurs(k, CofnijKursSme(kurs_id=zapisany.id, powod="  "))
    assert pusty.value.kod == "rdzen.brak_powodu"
    cofniety = usluga_sme.cofnij_kurs(k, CofnijKursSme(kurs_id=zapisany.id, powod="Pomyłka w kursie"))
    assert (cofniety.rok, cofniety.waluta) == (2027, "CZK")


def test_obrot_z_przyszlosci_to_odmowa(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza, datetime(2027, 3, 1, 10, 0))
    with pytest.raises(Odmowa) as blad:
        usluga_sme.zapisz_obrot(
            k,
            ZapiszObrotSme(dzien=date(2027, 3, 2), panstwo="CZ", rodzaj=RodzajObrotu.W_UE, waluta="CZK", kwota=Decimal("1")),
        )
    assert blad.value.kod == "vat.sprzedaz_z_przyszlosci"


def test_kwartal_ktory_trwa_nie_da_sie_odnotowac(baza: sqlite3.Connection) -> None:
    # Przykład z opisu: zegar 20.09.2027, III kwartał jeszcze trwa.
    k = _kontekst(baza, datetime(2027, 9, 20, 10, 0))
    with pytest.raises(Odmowa) as blad:
        usluga_sme.odnotuj_informacje(k, OdnotujInformacje(rok=2027, kwartal=3, dzien=date(2027, 9, 20)))
    assert blad.value.kod == "vat.sme_kwartal_trwa"


def test_stan_powiadomienie_20_03_i_numer_od_10_05_daje_dwie_informacje(baza: sqlite3.Connection) -> None:
    # Przykład z opisu: powiadomienie 20.03.2027, numer EX od 10.05.2027, zegar 15.07.2027.
    # Informacje za I i II kwartał są do 30.07.2027, bo kwartały sprzed nadania składa się razem.
    k = _kontekst(baza, datetime(2027, 7, 15, 10, 0))
    usluga_sme.zapisz_rejestracje(
        k,
        ZapiszSme(numer=NUMER, powiadomienie=date(2027, 3, 20), od=date(2027, 5, 10), panstwa=()),
    )
    stan = usluga_sme.stan_sme(k, PokazSme(rok=2027))
    assert len(stan.informacje) == 2
    for informacja in stan.informacje:
        termin = informacja.obliczenie.termin(KLUCZ_TERMINU_KWARTALNEJ)
        assert termin is not None and termin.dzien == date(2027, 7, 30)
        assert informacja.zlozono is None
