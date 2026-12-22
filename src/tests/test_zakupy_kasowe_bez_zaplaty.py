"""Metoda kasowa a zakup z prawem do odliczenia bez zapłaty w kwartale dnia obowiązku (art. 86 ust. 10e ustawy o VAT).

Mały podatnik na metodzie kasowej odlicza VAT dopiero w rozliczeniu za okres zapłaty. Program wpisuje odliczenie
w miesiącu dnia obowiązku, więc przy zakupie bez zapłaty w tym samym kwartale odmawia przed zapisem: import usług,
dostawa z art. 17 ust. 1 pkt 5 i WNT. Kwoty policzone ręcznie: 1 000,00 zł netto × 23 % = 230,00 zł VAT, prawo
pełne, więc K_42 = 1 000,00 i K_43 = 230,00; po stronie sprzedaży dla dostawcy z UE K_30 = 230,00. Dane fikcyjne.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import VatJpkError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.jpk import v7k
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import import_uslug
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.uslugi import zakupy_zagraniczne
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.test_jpk_v7m import _zapisz_config

_TABELE = (
    "faktura_zakupu",
    "rejestr_vat_import_uslug",
    "rejestr_vat_zakup",
    "rejestr_vat_dostawa_art17",
    "rejestr_vat_nabycie_towarow",
    "kpir_wpis",
)
_KOD = "rejestr_vat.kasowy_import"


@pytest.fixture
def cfg(tmp_path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    # Profil kwartalny: metoda kasowa to odpowiedź podatnika, którą każdy test ustawia sam.
    oznacz_profil_vat(polaczenie, czestotliwosc_jpk="kwartalna")
    yield polaczenie
    polaczenie.close()


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="test", reason="test: metoda kasowa a zakup bez zapłaty")


def _metoda_kasowa(conn, tak: bool) -> None:
    pid = conn.execute("SELECT id FROM profil_podatkowy ORDER BY id").fetchone()[0]
    podatki_profil.ustaw_metode_kasowa(conn, profil_id=pid, metoda_kasowa=tak)


def _liczniki(conn) -> dict[str, int]:
    return {tabela: conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0] for tabela in _TABELE}


def _kwoty(conn, sql: str) -> list[tuple[Decimal | None, ...]]:
    return [tuple(None if w is None else Decimal(str(w)) for w in wiersz) for wiersz in conn.execute(sql).fetchall()]


def _zakup(cfg, conn, **zmiany):
    """Import usług z Irlandii (kraj UE, K_29/K_30), 15.02.2027, 1 000,00 zł netto, stawka 23 %, prawo pełne."""
    dane = dict(
        numer_faktury="IE-2027-001",
        nazwa_dostawcy="Dostawca Alfa Ireland, Limited",
        kraj_dostawcy="IE",
        nr_vat_dostawcy="IE1234567FA",
        adres_dostawcy="Testowa 1, Dublin",
        data_wystawienia="2027-02-15",
        data_wykonania="2027-02-15",
        data_zaplaty="",
        waluta="PLN",
        kwota_netto="1000,00",
        odliczenie="pelne",
        stawka_vat="23",
        usluga_zwolniona=False,
        potwierdzam_art_28b=True,
    )
    dane.update(zmiany)
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(cfg, conn, kontekst=_kontekst(), **dane)


def _dostawa_art17(cfg, conn, **zmiany):
    """Dostawa towaru z Niemiec z odwrotnym obciążeniem (art. 17 ust. 1 pkt 5), 15.02.2027, 10 000,00 zł, 23 %."""
    dane = dict(
        numer_faktury="DE-2027-001",
        nazwa_dostawcy="Dostawca Rhein GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        adres_dostawcy="Testowa 1, Berlin",
        data_wystawienia="2027-02-15",
        data_wykonania="2027-02-15",
        data_zaplaty="",
        waluta="PLN",
        kwota_netto="10000,00",
        odliczenie="pelne",
        towar_art17=True,
        stawka_vat="23",
        oswiadczenie_art17=True,
        usluga_zwolniona=False,
    )
    dane.update(zmiany)
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(cfg, conn, kontekst=_kontekst(), **dane)


def _wnt(conn, **zmiany):
    """WNT z Niemiec, 15.02.2027, 1 000 zł netto, stawka 23 %, prawo pełne (bez kursu: PLN)."""
    dane = dict(
        dowod="DE-FV/2027/1",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2027, 2, 15),
        data_wystawienia=date(2027, 2, 15),
        waluta="PLN",
        kwota=Decimal("1000"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        srodek_trwaly=False,
    )
    dane.update(zmiany)
    return rv_nabycie.zapisz_wnt(conn, **dane)


# --- import usług ---


def test_import_bez_zaplaty_na_metodzie_kasowej_odmawia_bez_zapisu(cfg, conn):
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)

    with pytest.raises(VatJpkError) as blad:
        _zakup(cfg, conn)

    assert blad.value.kod == _KOD
    assert "art. 86 ust. 10e" in str(blad.value)
    assert "K_29/K_30" in str(blad.value)
    assert "VAT należny trzeba wykazać na czas" in str(blad.value)
    assert "Nic nie zapisano." in str(blad.value)
    assert _liczniki(conn) == przed


def test_zaplata_w_tym_samym_kwartale_wpisuje_k30_i_k43(cfg, conn):
    _metoda_kasowa(conn, True)

    wynik = _zakup(cfg, conn, data_zaplaty="2027-03-20")

    assert wynik.pola_jpk == "K_29/K_30"
    assert wynik.okres_vat == "2027-02"
    assert _kwoty(conn, "SELECT k_29, k_30 FROM rejestr_vat_import_uslug") == [(Decimal("1000.00"), Decimal("230.00"))]
    assert _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [(Decimal("1000.00"), Decimal("230.00"))]


def test_zaplata_w_nastepnym_kwartale_odmawia_bez_zapisu(cfg, conn):
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)

    with pytest.raises(VatJpkError) as blad:
        _zakup(cfg, conn, data_zaplaty="2027-04-02")

    assert blad.value.kod == _KOD
    assert "późniejszym kwartale" in str(blad.value)
    assert _liczniki(conn) == przed


def test_prawo_brak_bez_zaplaty_wpisuje_wiersz_bez_k43(cfg, conn):
    _metoda_kasowa(conn, True)

    wynik = _zakup(cfg, conn, odliczenie="brak")

    assert wynik.rejestr_zakup_id is not None
    assert _kwoty(conn, "SELECT k_30 FROM rejestr_vat_import_uslug") == [(Decimal("230.00"),)]
    assert conn.execute("SELECT prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup").fetchall()[0][0] == "brak"
    assert _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [(None, None)]


def test_bez_metody_kasowej_wpis_bez_zaplaty_jak_dotad(cfg, conn):
    _metoda_kasowa(conn, False)

    wynik = _zakup(cfg, conn)

    assert wynik.okres_vat == "2027-02"
    assert _kwoty(conn, "SELECT k_30 FROM rejestr_vat_import_uslug") == [(Decimal("230.00"),)]
    assert _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [(Decimal("1000.00"), Decimal("230.00"))]


def test_zmiana_brak_na_pelne_przy_metodzie_kasowej_bez_zaplaty_odmawia(cfg, conn):
    _metoda_kasowa(conn, False)
    wynik = _zakup(cfg, conn, odliczenie="brak")
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)
    wiersz_przed = _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup")

    with pytest.raises(VatJpkError) as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg,
            conn,
            kontekst=_kontekst(),
            faktura_zakupu_id=wynik.faktura_zakupu_id,
            odliczenie="pelne",
            rodzaj_zmiany="poprawa_bledu",
        )

    assert blad.value.kod == _KOD
    # VAT należny jest już w rejestrze, więc odmowa nie każe wykazać go drugi raz poza programem.
    assert "także VAT należny" in str(blad.value)
    assert "trzeba wykazać" not in str(blad.value)
    assert conn.execute("SELECT prawo_do_odliczenia_importu FROM faktura_zakupu").fetchone()[0] == "brak"
    assert conn.execute("SELECT prawo_do_odliczenia FROM rejestr_vat_zakup").fetchone()[0] == "brak"
    assert _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == wiersz_przed
    # Korekta kosztu KPiR (VAT wraca do odliczenia) nie może zostać zapisana przy odmowie.
    assert _liczniki(conn) == przed


def test_stara_faktura_bez_dnia_obowiazku_zmienia_prawo_jak_dotad(cfg, conn):
    """Faktura sprzed migracji 0144 nie ma dnia obowiązku, więc reguły nie da się sprawdzić i zmiana przechodzi."""
    _metoda_kasowa(conn, False)
    wynik = _zakup(cfg, conn, odliczenie="brak")
    conn.execute("UPDATE faktura_zakupu SET data_obowiazku = NULL")
    _metoda_kasowa(conn, True)

    import_uslug.ustaw_odliczenie(
        conn,
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        prawo_do_odliczenia="pelne",
        proporcja=None,
        podstawa_czesciowego=None,
    )

    assert _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [(Decimal("1000.00"), Decimal("230.00"))]


# --- dostawa towaru z art. 17 ust. 1 pkt 5 ---


def test_dostawa_art17_bez_zaplaty_na_metodzie_kasowej_odmawia_bez_zapisu(cfg, conn):
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)

    with pytest.raises(VatJpkError) as blad:
        _dostawa_art17(cfg, conn)

    assert blad.value.kod == _KOD
    assert "K_31/K_32" in str(blad.value)
    assert _liczniki(conn) == przed


def test_dostawa_art17_z_zaplata_w_kwartale_wpisuje_k31_k32_i_k42_k43(cfg, conn):
    _metoda_kasowa(conn, True)

    wynik = _dostawa_art17(cfg, conn, data_zaplaty="2027-03-20")

    assert wynik.okres_vat == "2027-02"
    assert _kwoty(conn, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [
        (Decimal("10000.00"), Decimal("2300.00"))
    ]
    assert _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [(Decimal("10000.00"), Decimal("2300.00"))]


# --- WNT (nabycie bez daty zapłaty w programie) ---


def test_wnt_przy_metodzie_kasowej_z_prawem_odmawia_bez_zapisu(cfg, conn):
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)

    with pytest.raises(VatJpkError) as blad:
        _wnt(conn)

    assert blad.value.kod == _KOD
    assert "K_23/K_24" in str(blad.value)
    assert "Nic nie zapisano." in str(blad.value)
    assert _liczniki(conn) == przed


def test_wnt_przy_metodzie_kasowej_bez_prawa_wpisuje_sie(cfg, conn):
    _metoda_kasowa(conn, True)

    wynik = _wnt(conn, prawo_do_odliczenia="brak")

    assert wynik.okres == "2027-02"
    assert wynik.vat_do_odliczenia_pln is None
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 1


def test_zmiana_prawa_wnt_na_pelne_przy_metodzie_kasowej_odmawia_bez_zmian(cfg, conn):
    _metoda_kasowa(conn, False)
    wynik = _wnt(conn, prawo_do_odliczenia="brak")
    _metoda_kasowa(conn, True)

    with pytest.raises(VatJpkError) as blad:
        rv_nabycie.ustaw_odliczenie(conn, nabycie_id=wynik.id, prawo_do_odliczenia="pelne", proporcja=None)

    assert blad.value.kod == _KOD
    assert "trzeba wykazać" not in str(blad.value)
    assert _kwoty(conn, "SELECT podatek_pln, vat_do_odliczenia_pln FROM rejestr_vat_nabycie_towarow") == [
        (Decimal("230.00"), None)
    ]
    assert conn.execute("SELECT prawo_do_odliczenia FROM rejestr_vat_nabycie_towarow").fetchone()[0] == "brak"


# --- ostrzeżenie JPK_V7K dla wiersza zapisanego przed włączeniem metody ---


def test_ostrzezenie_jpk_podaje_numer_faktury_zapisanej_przed_metoda_kasowa(cfg, conn):
    _metoda_kasowa(conn, False)
    _zakup(cfg, conn, numer_faktury="IE-2027-007")
    przed = _liczniki(conn)
    _metoda_kasowa(conn, True)

    tekst = v7k.ostrzezenie_kasowe_bez_zaplaty(conn, "2027-03")

    assert "IE-2027-007" in tekst
    assert "art. 86 ust. 10e" in tekst
    assert "Program ich nie zmienia i nie przelicza" in tekst
    assert _liczniki(conn) == przed
    assert v7k.ostrzezenie_kasowe_bez_zaplaty(conn, "2027-07") == ""
