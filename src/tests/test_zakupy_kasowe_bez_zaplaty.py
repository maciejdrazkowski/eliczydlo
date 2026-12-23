"""Metoda kasowa a zakup z prawem do odliczenia bez zapłaty w kwartale dnia obowiązku (art. 86 ust. 10e ustawy o VAT).

Mały podatnik na metodzie kasowej odlicza VAT dopiero w rozliczeniu za okres zapłaty. Program wpisuje odliczenie
w miesiącu dnia obowiązku, więc przy zakupie bez zapłaty w tym samym kwartale odmawia przed zapisem: import usług,
dostawa z art. 17 ust. 1 pkt 5, WNT i import towarów. Datę zapłaty WNT i importu towarów podaje się przy zapisie albo
przy zmianie prawa, a odmowa bez niej wskazuje opcję `--data-zaplaty`. Kwoty policzone ręcznie: 1 000,00 zł netto × 23 % =
230,00 zł VAT, prawo pełne, więc K_42 = 1 000,00 i K_43 = 230,00; po stronie sprzedaży dla dostawcy z UE K_30 = 230,00. Dane fikcyjne.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, VatJpkError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7k
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import import_uslug
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.uslugi import korekty_vat
from eliczydlo.uslugi import towary_ue as uslugi_towary_ue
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


@pytest.fixture(autouse=True)
def _zegar_po_datach_testu(monkeypatch: pytest.MonkeyPatch) -> None:
    """Daty zapłaty w testach leżą w 2027 r., a zegar CI stoi w 2026 r., więc bez zegara programu odmowa daty z
    przyszłości zabrałaby każdy zapis. Zegar stoi po wszystkich datach testów; odmowę z przyszłości testy podmieniają same."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=UTC))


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
    assert "KPiR" in str(blad.value)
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
    assert "nie da się dopisać" in str(blad.value)
    assert "--data-zaplaty" not in str(blad.value)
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
    assert "KPiR" in str(blad.value)
    assert _liczniki(conn) == przed


def test_dostawa_art17_z_zaplata_w_kwartale_wpisuje_k31_k32_i_k42_k43(cfg, conn):
    _metoda_kasowa(conn, True)

    wynik = _dostawa_art17(cfg, conn, data_zaplaty="2027-03-20")

    assert wynik.okres_vat == "2027-02"
    assert _kwoty(conn, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [
        (Decimal("10000.00"), Decimal("2300.00"))
    ]
    assert _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [(Decimal("10000.00"), Decimal("2300.00"))]


# --- WNT i import towarów: data zapłaty podawana przy zapisie albo zmianie prawa ---


def test_wnt_przy_metodzie_kasowej_z_prawem_odmawia_bez_zapisu(cfg, conn):
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)

    with pytest.raises(VatJpkError) as blad:
        _wnt(conn)

    assert blad.value.kod == _KOD
    assert "K_23/K_24" in str(blad.value)
    assert "w informacji VAT-UE za 2027-02" in str(blad.value)
    assert "KPiR" not in str(blad.value)
    assert "--data-zaplaty" in str(blad.value)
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
    assert "--data-zaplaty" in str(blad.value)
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


def _import_towarow(conn, **zmiany):
    """Import towarów z 15.02.2027, podstawa 1 000 zł, stawka 23 %, prawo pełne, bez środka trwałego."""
    dane = dict(
        dowod="MRN-2027-001",
        nazwa_dostawcy="Dostawca Beta",
        data_dopuszczenia=date(2027, 2, 15),
        kwota=Decimal("1000"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        srodek_trwaly=False,
    )
    dane.update(zmiany)
    return rv_nabycie.zapisz_import(conn, **dane)


def _dziennik_odliczenia_nabycia(conn) -> list[tuple[str | None, str | None]]:
    """`data_zaplaty` przed i po zmianie prawa do odliczenia nabycia, z dziennika zdarzeń."""
    wiersze = conn.execute(
        "SELECT json_extract(dane_przed, '$.data_zaplaty'), json_extract(dane_po, '$.data_zaplaty') "
        "FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_nabycie_odliczenie' ORDER BY id"
    ).fetchall()
    return [tuple(w) for w in wiersze]


def test_wnt_zaplacony_w_kwartale_wpisuje_sie_z_data(cfg, conn):
    # WNT z 15.02.2027, 1 000,00 zł netto, 23 % = 230,00 zł VAT, zapłacony 20.03.2027 w tym samym kwartale.
    _metoda_kasowa(conn, True)

    wynik = _wnt(conn, data_zaplaty=date(2027, 3, 20))

    assert wynik.okres == "2027-02"
    assert wynik.netto_pln == Decimal("1000.00")
    assert wynik.podatek_pln == Decimal("230.00")
    assert wynik.vat_do_odliczenia_pln == Decimal("230.00")
    assert [tuple(w) for w in conn.execute("SELECT data_zaplaty FROM rejestr_vat_nabycie_towarow").fetchall()] == [("2027-03-20",)]
    dane = jpk_dane.zbierz(conn, "2027-02")
    assert (dane.k_23, dane.k_24) == (Decimal("1000.00"), Decimal("230.00"))
    assert (dane.k_42, dane.k_43) == (Decimal("1000.00"), Decimal("230.00"))


def test_wnt_zaplacony_w_nastepnym_kwartale_odmawia_bez_zapisu(cfg, conn):
    # Zapłata 02.04.2027 przypada w II kwartale, a dzień obowiązku 15.02.2027 w I: odliczenie przed zapłatą, odmowa.
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)

    with pytest.raises(VatJpkError) as blad:
        _wnt(conn, data_zaplaty=date(2027, 4, 2))

    assert blad.value.kod == _KOD
    assert "późniejszym kwartale" in str(blad.value)
    assert _liczniki(conn) == przed


def test_import_towarow_zaplacony_w_kwartale_przechodzi(cfg, conn):
    # Import 1 000,00 zł, 23 % = 230,00 zł, zapłacony 20.03.2027: K_25/K_26 i K_42/K_43 po 1 000,00 i 230,00 zł.
    _metoda_kasowa(conn, True)

    wynik = _import_towarow(conn, data_zaplaty=date(2027, 3, 20))

    assert wynik.okres == "2027-02"
    assert wynik.vat_do_odliczenia_pln == Decimal("230.00")
    assert [tuple(w) for w in conn.execute("SELECT data_zaplaty FROM rejestr_vat_nabycie_towarow").fetchall()] == [("2027-03-20",)]
    dane = jpk_dane.zbierz(conn, "2027-02")
    assert (dane.k_25, dane.k_26) == (Decimal("1000.00"), Decimal("230.00"))
    assert (dane.k_42, dane.k_43) == (Decimal("1000.00"), Decimal("230.00"))


def test_import_towarow_bez_daty_odmawia_bez_zapisu(cfg, conn):
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)

    with pytest.raises(VatJpkError) as blad:
        _import_towarow(conn)

    assert blad.value.kod == _KOD
    assert "--data-zaplaty" in str(blad.value)
    assert "K_25/K_26" in str(blad.value)
    assert "VAT-UE" not in str(blad.value)
    assert _liczniki(conn) == przed


def test_zmiana_brak_na_pelne_wnt_z_data_w_kwartale_przechodzi_i_zapisuje_date(cfg, conn):
    _metoda_kasowa(conn, False)
    wynik = _wnt(conn, prawo_do_odliczenia="brak")
    _metoda_kasowa(conn, True)

    okresy = rv_nabycie.ustaw_odliczenie(
        conn, nabycie_id=wynik.id, prawo_do_odliczenia="pelne", proporcja=None, data_zaplaty=date(2027, 3, 20)
    )

    assert okresy == ("2027-02",)
    assert [tuple(w) for w in conn.execute("SELECT prawo_do_odliczenia, data_zaplaty FROM rejestr_vat_nabycie_towarow").fetchall()] == [
        ("pelne", "2027-03-20")
    ]
    assert _kwoty(conn, "SELECT podatek_pln, vat_do_odliczenia_pln FROM rejestr_vat_nabycie_towarow") == [
        (Decimal("230.00"), Decimal("230.00"))
    ]
    assert _dziennik_odliczenia_nabycia(conn) == [(None, "2027-03-20")]


def test_zmiana_w_dol_wnt_bez_daty_przechodzi(cfg, conn):
    # Pełne 230,00 zł VAT na `brak`: odliczenie spada do zera, więc przed zapłatą nic nie odlicza i odmowy nie ma.
    _metoda_kasowa(conn, False)
    wynik = _wnt(conn)
    _metoda_kasowa(conn, True)

    rv_nabycie.ustaw_odliczenie(conn, nabycie_id=wynik.id, prawo_do_odliczenia="brak", proporcja=None)

    assert conn.execute("SELECT prawo_do_odliczenia FROM rejestr_vat_nabycie_towarow").fetchone()[0] == "brak"
    assert _kwoty(conn, "SELECT podatek_pln, vat_do_odliczenia_pln FROM rejestr_vat_nabycie_towarow") == [
        (Decimal("230.00"), None)
    ]


def test_wnt_pelne_na_czesciowe_60_przechodzi_bez_daty_a_60_na_80_odmawia(cfg, conn):
    # 230,00 zł VAT: 60 % odlicza 138,00 zł (K_43), 80 % odlicza 184,00 zł. Zmiana w dół przechodzi bez daty,
    # zmiana w górę przy metodzie kasowej bez zapłaty odmawia i nic nie zmienia.
    _metoda_kasowa(conn, False)
    wynik = _wnt(conn)
    _metoda_kasowa(conn, True)

    rv_nabycie.ustaw_odliczenie(conn, nabycie_id=wynik.id, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.6"))

    assert _kwoty(conn, "SELECT vat_do_odliczenia_pln FROM rejestr_vat_nabycie_towarow") == [(Decimal("138.00"),)]
    assert jpk_dane.zbierz(conn, "2027-02").k_43 == Decimal("138.00")
    przed = _kwoty(conn, "SELECT vat_do_odliczenia_pln, proporcja_odliczenia FROM rejestr_vat_nabycie_towarow")

    with pytest.raises(VatJpkError) as blad:
        rv_nabycie.ustaw_odliczenie(conn, nabycie_id=wynik.id, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.8"))

    assert blad.value.kod == _KOD
    assert _kwoty(conn, "SELECT vat_do_odliczenia_pln, proporcja_odliczenia FROM rejestr_vat_nabycie_towarow") == przed


def test_import_uslug_pelne_na_czesciowe_60_przechodzi_bez_daty_a_60_na_80_odmawia(cfg, conn):
    # Import usług: K_43 230,00 zł przy prawie pełnym; 60 % to 138,00 zł, 80 % to 184,00 zł. Zmiana w dół przechodzi,
    # zmiana w górę odmawia przed korektą KPiR, więc nic nie zostaje zapisane.
    _metoda_kasowa(conn, False)
    wynik = _zakup(cfg, conn)
    _metoda_kasowa(conn, True)

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="proporcja-art90",
        rodzaj_zmiany="poprawa_bledu",
        proporcja_szacunkowa="0,6",
    )

    assert _kwoty(conn, "SELECT k_43 FROM rejestr_vat_zakup") == [(Decimal("138.00"),)]
    przed = _liczniki(conn)

    with pytest.raises(VatJpkError) as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg,
            conn,
            kontekst=_kontekst(),
            faktura_zakupu_id=wynik.faktura_zakupu_id,
            odliczenie="proporcja-art90",
            rodzaj_zmiany="poprawa_bledu",
            proporcja_szacunkowa="0,8",
        )

    assert blad.value.kod == _KOD
    assert _kwoty(conn, "SELECT k_43 FROM rejestr_vat_zakup") == [(Decimal("138.00"),)]
    assert _liczniki(conn) == przed


def test_ostrzezenie_jpk_wymienia_nabycie_bez_daty_a_z_data_w_kwartale_nie(cfg, conn):
    _metoda_kasowa(conn, False)
    _wnt(conn)
    _wnt(conn, dowod="DE-FV/2027/2", data_zaplaty=date(2027, 3, 20))
    _metoda_kasowa(conn, True)

    tekst = v7k.ostrzezenie_kasowe_bez_zaplaty(conn, "2027-03")

    assert "DE-FV/2027/1 (nabycie)" in tekst
    assert "DE-FV/2027/2" not in tekst


# --- JPK_V7K: ostrzeżenie kasowe i plik za kwartał ---


def test_v7k_za_kwartal_z_wnt_bez_daty_przed_metoda_kasowa_podaje_numer_i_pisze_plik(cfg, conn):
    # WNT 1 000,00 zł netto, VAT 230,00 zł, zapisany 15.02.2027 przy wyłączonej metodzie kasowej, bez daty zapłaty.
    # Plik za marzec 2027 niesie deklarację kwartału. Numer dokumentu idzie do obu ostrzeżeń, a plik powstaje.
    _metoda_kasowa(conn, False)
    _wnt(conn)
    _metoda_kasowa(conn, True)
    jpk_dane.zapisz_nadwyzke_otwarcia(conn, "2027-03", Decimal("0"))
    # Firma działa od 14.07.2026 bez sprzedaży w 2026 r.: limit małego podatnika na 2027 r. wymaga potwierdzonego zera.
    # Wpis wprost do tabeli, jak robi to usługa, bo wynik nie ma zależeć od dzisiejszej daty.
    conn.execute("INSERT INTO zerowa_sprzedaz_vat (rok) VALUES (2026)")

    wynik = v7k.generuj(conn, cfg, "2027-03", data_wytworzenia=datetime(2027, 4, 10, 8, 0, 0))

    assert "DE-FV/2027/1 (nabycie)" in wynik.ostrzezenie_kasowe
    assert "DE-FV/2027/1 (nabycie)" in wynik.ostrzezenie
    assert wynik.sciezka_xml.exists()


def test_ostrzezenie_nie_zna_daty_zaplaty_podaje_polecenie_i_znika_po_dopisaniu(cfg, conn):
    # WNT 1 000,00 zł z 15.02.2027 zapisany przy wyłączonej metodzie, bez daty. Ostrzeżenie mówi, jak dopisać datę.
    # Po dopisaniu daty z tego samego kwartału (20.03.2027) z tym samym prawem pełnym ostrzeżenie jest puste.
    _metoda_kasowa(conn, False)
    wynik = _wnt(conn)
    _metoda_kasowa(conn, True)

    tekst = v7k.ostrzezenie_kasowe_bez_zaplaty(conn, "2027-03")

    assert "nie zna daty zapłaty" in tekst
    assert "rejestr-vat nabycie-odliczenie" in tekst
    assert "--data-zaplaty" in tekst
    assert f"id {wynik.id}" in tekst

    rv_nabycie.ustaw_odliczenie(
        conn, nabycie_id=wynik.id, prawo_do_odliczenia="pelne", proporcja=None, data_zaplaty=date(2027, 3, 20)
    )

    assert v7k.ostrzezenie_kasowe_bez_zaplaty(conn, "2027-03") == ""


def test_ostrzezenie_wiersz_z_data_w_pozniejszym_kwartale_ma_tylko_druga_grupe(cfg, conn):
    # WNT z 15.02.2027 zapłacony 02.04.2027 (II kwartał) zapisany przy wyłączonej metodzie. Ostrzeżenie mówi o późniejszym
    # kwartale, a nie o braku daty.
    _metoda_kasowa(conn, False)
    _wnt(conn, dowod="DE-FV/2027/2", data_zaplaty=date(2027, 4, 2))
    _metoda_kasowa(conn, True)

    tekst = v7k.ostrzezenie_kasowe_bez_zaplaty(conn, "2027-03")

    assert "DE-FV/2027/2" in tekst
    assert "w późniejszym kwartale" in tekst
    assert "nie zna daty zapłaty" not in tekst


def test_wnt_z_dwiema_stawkami_jest_w_ostrzezeniu_raz_z_nazwa_dostawcy(cfg, conn):
    # Ten sam dokument WNT 1 000,00 zł netto: raz 23 % (230,00 zł VAT), raz 8 % (80,00 zł VAT), bez daty zapłaty.
    _metoda_kasowa(conn, False)
    _wnt(conn, stawka_vat="23")
    _wnt(conn, stawka_vat="8")
    _metoda_kasowa(conn, True)

    tekst = v7k.ostrzezenie_kasowe_bez_zaplaty(conn, "2027-03")

    assert tekst.count("DE-FV/2027/1") == 1
    assert "DE-FV/2027/1 (nabycie) od Muster GmbH" in tekst


# --- zmiana prawa importu usług zapisanego bez wierszy rejestru ---


def test_zmiana_na_pelne_bez_wiersza_rejestru_odmawia_komunikatem_o_braku_wiersza(cfg, conn):
    # Import 1 000,00 zł netto, VAT 230,00 zł, zapisany 15.02.2027, gdy podatnik był zwolniony: wiersza rejestru nie ma.
    # Po zmianie statusu na czynny i przy metodzie kasowej bez zapłaty zmiana na pełne wprowadziłaby VAT należny,
    # którego w rejestrze nie ma. Odmowa nie może mówić o wpisie, który nie istnieje.
    _metoda_kasowa(conn, True)
    conn.execute("UPDATE profil_podatkowy SET status_vat = 'zwolniony'")
    conn.commit()
    wynik = _zakup(cfg, conn, odliczenie=None)
    conn.execute("UPDATE profil_podatkowy SET status_vat = 'czynny'")
    conn.commit()
    przed = _liczniki(conn)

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
    assert "Tego zakupu nie ma w rejestrze VAT" in str(blad.value)
    assert "Należny wykaż" in str(blad.value)
    assert "Dotychczasowy wpis zostaje bez zmian" not in str(blad.value)
    assert _liczniki(conn) == przed


# --- usługa zwolniona u usługodawcy: odmowa z kodem odliczenia, nie kasowym ---


def test_zwolniona_usluga_bez_daty_na_metodzie_kasowej_odmawia_kodem_odliczenia(cfg, conn):
    # Zapisana usługa zwolniona u usługodawcy nie ma VAT z importu, więc wybór prawa odmawia kodem odliczenia importu,
    # a nie regułą kasową, która szukałaby daty zapłaty.
    _metoda_kasowa(conn, True)
    wynik = _zakup(cfg, conn, usluga_zwolniona=True, odliczenie=None, stawka_vat=None)
    przed = _liczniki(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg,
            conn,
            kontekst=_kontekst(),
            faktura_zakupu_id=wynik.faktura_zakupu_id,
            odliczenie="pelne",
            rodzaj_zmiany="poprawa_bledu",
        )

    assert blad.value.kod == "rejestr_vat.import_uslug_odliczenie"
    assert blad.value.kod != _KOD
    assert _liczniki(conn) == przed


# --- data zapłaty z przyszłości i zły format w usłudze towary UE ---


def _wnt_przez_usluge(conn, **zmiany):
    """WNT z Niemiec przez usługę (tekst z formularza), 15.02.2027, 1 000 zł, 23 %, prawo pełne, bez środka trwałego."""
    dane = dict(
        kontekst=_kontekst(),
        dowod="DE-FV/2027/1",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy="2027-02-15",
        data_wystawienia="2027-02-15",
        waluta="PLN",
        kwota="1000",
        stawka_vat="23",
        odliczenie="pelne",
        srodek_trwaly="nie",
    )
    dane.update(zmiany)
    return uslugi_towary_ue.zapisz_wnt(conn, **dane)


def _import_przez_usluge(conn, **zmiany):
    """Import towarów przez usługę, dopuszczenie 15.02.2027, 1 000 zł, 23 %, prawo pełne, bez środka trwałego."""
    dane = dict(
        kontekst=_kontekst(),
        dowod="MRN-2027-001",
        nazwa_dostawcy="Dostawca Beta",
        data_dopuszczenia="2027-02-15",
        kwota="1000",
        stawka_vat="23",
        odliczenie="pelne",
        srodek_trwaly="nie",
    )
    dane.update(zmiany)
    return uslugi_towary_ue.zapisz_import(conn, **dane)


def test_data_zaplaty_w_zlym_formacie_odmawia_bez_wiersza(cfg, conn, monkeypatch):
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 20, 10, 0, tzinfo=UTC))
    przed = _liczniki(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt_przez_usluge(conn, data_zaplaty="20.03.2027")

    assert blad.value.kod == "rejestr_vat.nabycie_dane"
    assert _liczniki(conn) == przed


def test_data_zaplaty_z_jutra_odmawia_w_wnt_i_imporcie_bez_wiersza(cfg, conn, monkeypatch):
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 20, 10, 0, tzinfo=UTC))
    przed = _liczniki(conn)

    with pytest.raises(NieprawidloweDaneError) as blad_wnt:
        _wnt_przez_usluge(conn, data_zaplaty="2027-03-21")
    with pytest.raises(NieprawidloweDaneError) as blad_importu:
        _import_przez_usluge(conn, data_zaplaty="2027-03-21")

    assert blad_wnt.value.kod == "rejestr_vat.data_zaplaty_przyszla"
    assert blad_importu.value.kod == "rejestr_vat.data_zaplaty_przyszla"
    assert _liczniki(conn) == przed


def test_data_zaplaty_z_jutra_odmawia_przy_zmianie_prawa_i_zostawia_prawo(cfg, conn, monkeypatch):
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 20, 10, 0, tzinfo=UTC))
    wynik = _wnt_przez_usluge(conn, data_zaplaty="2027-03-20")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.ustaw_odliczenie(
            conn,
            kontekst=_kontekst(),
            nabycie_id=wynik.id,
            odliczenie="brak",
            srodek_trwaly="nie",
            data_zaplaty="2027-03-21",
        )

    assert blad.value.kod == "rejestr_vat.data_zaplaty_przyszla"
    assert conn.execute("SELECT prawo_do_odliczenia FROM rejestr_vat_nabycie_towarow").fetchone()[0] == "pelne"


def test_data_zaplaty_z_dzisiaj_przechodzi_i_zapisuje_date(cfg, conn, monkeypatch):
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 20, 10, 0, tzinfo=UTC))

    wynik = _wnt_przez_usluge(conn, data_zaplaty="2027-03-20")

    assert wynik.okres == "2027-02"
    assert [tuple(w) for w in conn.execute("SELECT data_zaplaty FROM rejestr_vat_nabycie_towarow").fetchall()] == [
        ("2027-03-20",)
    ]


def test_import_i_art17_z_zaplata_z_przyszlosci_odmawiaja_tym_samym_zdaniem_co_wnt(cfg, conn, monkeypatch):
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 20, 10, 0, tzinfo=UTC))
    przed = _liczniki(conn)

    with pytest.raises(NieprawidloweDaneError) as blad_wnt:
        _wnt_przez_usluge(conn, data_zaplaty="2027-03-21")
    with pytest.raises(NieprawidloweDaneError) as blad_importu:
        _zakup(cfg, conn, data_zaplaty="2027-03-21")
    with pytest.raises(NieprawidloweDaneError) as blad_art17:
        _dostawa_art17(cfg, conn, data_zaplaty="2027-03-21")

    assert blad_importu.value.kod == blad_art17.value.kod == blad_wnt.value.kod == "rejestr_vat.data_zaplaty_przyszla"
    # Jedno zdanie dla czterech dróg: ta sama data, ten sam tekst.
    assert str(blad_importu.value) == str(blad_art17.value) == str(blad_wnt.value)
    assert "Data zapłaty 2027-03-21 jest późniejsza niż dziś." in str(blad_importu.value)
    assert "Nic nie zapisano." in str(blad_importu.value)
    assert _liczniki(conn) == przed


def test_import_z_zaplata_z_dzisiaj_przechodzi(cfg, conn, monkeypatch):
    # Granica: data zapłaty równa dzisiejszej dacie jest zapłatą, nie planem.
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 20, 10, 0, tzinfo=UTC))
    _metoda_kasowa(conn, True)

    wynik = _zakup(cfg, conn, data_zaplaty="2027-03-20")

    assert wynik.okres_vat == "2027-02"
    assert _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [(Decimal("1000.00"), Decimal("230.00"))]


def test_druga_stawka_wnt_bez_daty_w_pierwszej_odsyla_do_nabycia_odliczenia(cfg, conn):
    # Pierwsza stawka zapisana bez daty (metoda wyłączona), druga przy włączonej metodzie kasowej: odmowa wskazuje
    # `nabycie-odliczenie` z id pierwszego wiersza, bo datę zapłaty dopisuje się na cały dokument, a nie na drugiej stawce.
    _metoda_kasowa(conn, False)
    pierwsza = _wnt(conn)
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)

    with pytest.raises(VatJpkError) as blad:
        _wnt(conn, stawka_vat="8", kwota=Decimal("500"))

    assert blad.value.kod == _KOD
    tekst = str(blad.value)
    assert (
        f"Najpierw podaj datę zapłaty pierwszej stawki poleceniem: rejestr-vat nabycie-odliczenie --id {pierwsza.id} "
        "--odliczenie pelne --srodek-trwaly nie --data-zaplaty RRRR-MM-DD."
    ) in tekst
    assert "Zakup nie ma daty zapłaty." in tekst
    assert "nabycie-wnt" not in tekst
    assert ".:" not in tekst and ".." not in tekst
    assert _liczniki(conn) == przed


def test_druga_stawka_wnt_z_data_przy_pierwszej_bez_daty_odmawia_bez_zapisu(cfg, conn):
    # Druga stawka podaje datę, której pierwsza nie ma: to nie „inne dane”, tylko brak daty na dokumencie.
    _metoda_kasowa(conn, False)
    pierwsza = _wnt(conn)
    przed = _liczniki(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt(conn, stawka_vat="8", kwota=Decimal("500"), data_zaplaty=date(2027, 3, 20))

    assert blad.value.kod == "rejestr_vat.nabycie_dokument"
    assert f"rejestr-vat nabycie-odliczenie --id {pierwsza.id} " in str(blad.value)
    assert "Nic nie zapisano." in str(blad.value)
    assert ".:" not in str(blad.value) and ".." not in str(blad.value)
    assert _liczniki(conn) == przed


def test_po_nabycie_odliczenia_z_data_druga_stawka_wnt_przechodzi(cfg, conn):
    # Wskazana droga działa: data dopisana na pierwszej stawce idzie na cały dokument, więc druga stawka przechodzi.
    _metoda_kasowa(conn, False)
    pierwsza = _wnt(conn)
    rv_nabycie.ustaw_odliczenie(
        conn, nabycie_id=pierwsza.id, prawo_do_odliczenia="pelne", proporcja=None, data_zaplaty=date(2027, 3, 20)
    )
    _metoda_kasowa(conn, True)

    _wnt(conn, stawka_vat="8", kwota=Decimal("500"))

    assert [tuple(w) for w in conn.execute("SELECT stawka_vat, data_zaplaty FROM rejestr_vat_nabycie_towarow ORDER BY id").fetchall()] == [
        ("23", "2027-03-20"),
        ("8", "2027-03-20"),
    ]


@pytest.mark.parametrize(
    ("srodek_pierwszej", "srodek_drugiej", "znacznik_rady", "k_40_41", "k_42_43"),
    [
        # Pierwsza to środek trwały: 1 000,00 zł x 23 % = 230,00 zł do K_40/K_41. Druga to zwykły zakup:
        # 500,00 zł x 8 % = 40,00 zł do K_42/K_43.
        (True, False, "tak", (Decimal("1000.00"), Decimal("230.00")), (Decimal("500.00"), Decimal("40.00"))),
        # Odwrotnie: pierwsza to zwykły zakup (K_42/K_43 = 1 000,00 zł i 230,00 zł), druga środek (K_40/K_41 = 500,00 zł i 40,00 zł).
        (False, True, "nie", (Decimal("500.00"), Decimal("40.00")), (Decimal("1000.00"), Decimal("230.00"))),
    ],
    ids=["pierwsza-srodek", "druga-srodek"],
)
def test_rada_nabycia_odliczenia_podaje_znacznik_pierwszej_stawki(
    cfg, conn, srodek_pierwszej, srodek_drugiej, znacznik_rady, k_40_41, k_42_43
):
    # Pierwsza stawka bez daty zapłaty, druga bez daty przy włączonej metodzie kasowej: odmowa podaje znacznik pierwszej
    # stawki, a nie drugiej. Wykonanie rady nie przestawia pierwszej stawki między K_40/K_41 a K_42/K_43 i przepuszcza drugą.
    _metoda_kasowa(conn, False)
    pierwsza = _wnt(conn, srodek_trwaly=srodek_pierwszej)
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)

    with pytest.raises(VatJpkError) as blad:
        _wnt(conn, stawka_vat="8", kwota=Decimal("500"), srodek_trwaly=srodek_drugiej)

    assert blad.value.kod == _KOD
    assert f"--id {pierwsza.id} --odliczenie pelne --srodek-trwaly {znacznik_rady} --data-zaplaty RRRR-MM-DD" in str(blad.value)
    assert _liczniki(conn) == przed

    uslugi_towary_ue.ustaw_odliczenie(
        conn,
        kontekst=_kontekst(),
        nabycie_id=pierwsza.id,
        odliczenie="pelne",
        srodek_trwaly=znacznik_rady,
        data_zaplaty="2027-03-20",
    )
    _wnt(conn, stawka_vat="8", kwota=Decimal("500"), srodek_trwaly=srodek_drugiej)

    wiersze = conn.execute(
        "SELECT srodek_trwaly, stawka_vat, data_zaplaty FROM rejestr_vat_nabycie_towarow ORDER BY id"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [
        (int(srodek_pierwszej), "23", "2027-03-20"),
        (int(srodek_drugiej), "8", "2027-03-20"),
    ]
    dane = jpk_dane.zbierz(conn, "2027-02")
    assert (dane.k_40, dane.k_41) == k_40_41
    assert (dane.k_42, dane.k_43) == k_42_43


@pytest.mark.parametrize(
    ("odliczenie", "szacunek", "prawo", "udzial", "vat_pierwszej", "vat_drugiej"),
    [
        # Częściowe z udziałem 0,5 i proporcją szacunkową 0,6: VAT do odliczenia 230,00 zł x 0,5 x 0,6 = 69,00 zł,
        # a 40,00 zł x 0,5 x 0,6 = 12,00 zł.
        ("pojazd-50", "0,6", "czesciowe", "0.5", Decimal("69.00"), Decimal("12.00")),
        # Częściowe bez udziału, proporcja 0,6: 230,00 zł x 0,6 = 138,00 zł, 40,00 zł x 0,6 = 24,00 zł.
        ("proporcja-art90", "0,6", "czesciowe", None, Decimal("138.00"), Decimal("24.00")),
    ],
    ids=["pojazd-50-czesciowe", "proporcja-art90"],
)
def test_rada_wskazuje_odliczenie_pierwszej_stawki_i_wykonana_przepuszcza_druga(
    cfg, conn, odliczenie, szacunek, prawo, udzial, vat_pierwszej, vat_drugiej
):
    # Rada czyta wybór z wiersza pierwszej stawki (udział pojazdu przed prawem), a po jej wykonaniu druga stawka
    # z tym samym wyborem przechodzi. Odmowa to błąd daty z drugiej drogi (`rejestr_vat.nabycie_dokument`).
    _metoda_kasowa(conn, False)
    pierwsza = _wnt_przez_usluge(conn, odliczenie=odliczenie, proporcja_szacunkowa=szacunek, srodek_trwaly="tak")
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt_przez_usluge(
            conn,
            stawka_vat="8",
            kwota="500",
            odliczenie=odliczenie,
            proporcja_szacunkowa=szacunek,
            srodek_trwaly="nie",
            data_zaplaty="2027-03-20",
        )

    tekst = str(blad.value)
    assert blad.value.kod == "rejestr_vat.nabycie_dokument"
    assert f"--id {pierwsza.id} --odliczenie {odliczenie} --srodek-trwaly tak --data-zaplaty RRRR-MM-DD." in tekst
    assert "--proporcja-szacunkowa tej samej wartości." in tekst
    assert "--odliczenie brak" not in tekst
    assert ".:" not in tekst and ".." not in tekst
    assert "Nic nie zapisano." in tekst
    assert _liczniki(conn) == przed

    uslugi_towary_ue.ustaw_odliczenie(
        conn,
        kontekst=_kontekst(),
        nabycie_id=pierwsza.id,
        odliczenie=odliczenie,
        proporcja_szacunkowa=szacunek,
        srodek_trwaly="tak",
        data_zaplaty="2027-03-20",
    )
    _wnt_przez_usluge(
        conn, stawka_vat="8", kwota="500", odliczenie=odliczenie, proporcja_szacunkowa=szacunek, srodek_trwaly="nie"
    )

    wiersze = conn.execute(
        "SELECT srodek_trwaly, stawka_vat, prawo_do_odliczenia, udzial_pojazdu, data_zaplaty "
        "FROM rejestr_vat_nabycie_towarow ORDER BY id"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [
        (1, "23", prawo, udzial, "2027-03-20"),
        (0, "8", prawo, udzial, "2027-03-20"),
    ]
    assert _kwoty(conn, "SELECT vat_do_odliczenia_pln FROM rejestr_vat_nabycie_towarow") == [
        (vat_pierwszej,),
        (vat_drugiej,),
    ]


def test_rada_dla_pojazdu_z_proporcja_zero_nie_gubi_udzialu(cfg, conn, monkeypatch):
    # Obrót roku poprzedniego cały zwolniony (proporcja z danych 0 %): odliczenie z pojazdu daje prawo `brak`,
    # ale wiersz niesie udział 0,5. Rada ma mówić `pojazd-50`, a nie `brak`, bo inaczej gubi udział.
    # Druga stawka z tym samym wyborem przechodzi dopiero po wykonaniu rady.
    monkeypatch.setattr(korekty_vat, "_obroty_roku", lambda _conn, _rok: (Decimal("0"), Decimal("100000")))
    _metoda_kasowa(conn, False)
    pierwsza = _wnt_przez_usluge(conn, odliczenie="pojazd-50", srodek_trwaly="tak")
    assert _kwoty(conn, "SELECT vat_do_odliczenia_pln, udzial_pojazdu FROM rejestr_vat_nabycie_towarow") == [
        (None, Decimal("0.5"))
    ]
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt_przez_usluge(
            conn,
            stawka_vat="8",
            kwota="500",
            odliczenie="pojazd-50",
            srodek_trwaly="nie",
            data_zaplaty="2027-03-20",
        )

    tekst = str(blad.value)
    assert f"--id {pierwsza.id} --odliczenie pojazd-50 --srodek-trwaly tak --data-zaplaty RRRR-MM-DD." in tekst
    assert "--odliczenie brak" not in tekst
    assert ".:" not in tekst and ".." not in tekst
    assert _liczniki(conn) == przed

    uslugi_towary_ue.ustaw_odliczenie(
        conn,
        kontekst=_kontekst(),
        nabycie_id=pierwsza.id,
        odliczenie="pojazd-50",
        srodek_trwaly="tak",
        data_zaplaty="2027-03-20",
    )
    _wnt_przez_usluge(conn, stawka_vat="8", kwota="500", odliczenie="pojazd-50", srodek_trwaly="nie")

    wiersze = conn.execute(
        "SELECT srodek_trwaly, stawka_vat, prawo_do_odliczenia, udzial_pojazdu, data_zaplaty "
        "FROM rejestr_vat_nabycie_towarow ORDER BY id"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [(1, "23", "brak", "0.5", "2027-03-20"), (0, "8", "brak", "0.5", "2027-03-20")]
    # Brak prawa: VAT należny zostaje w podatku (230,00 zł i 40,00 zł), do odliczenia nic.
    assert _kwoty(conn, "SELECT podatek_pln, vat_do_odliczenia_pln FROM rejestr_vat_nabycie_towarow") == [
        (Decimal("230.00"), None),
        (Decimal("40.00"), None),
    ]


def test_import_sprzed_0216_z_tym_samym_pelnym_prawem_nie_jest_wzrostem(cfg, conn):
    # Faktura sprzed migracji 0216 nie niesie prawa do odliczenia, a jej wiersz zakupu ma już K_43 = 230,00 zł (wybór `pelne`
    # przy zapisie). Ten sam wybór nie zwiększa odliczenia, więc metoda kasowa nie odmawia. Ręcznie: 1 000,00 x 23 % = 230,00.
    _metoda_kasowa(conn, False)
    wynik = _zakup(cfg, conn, odliczenie="pelne")
    conn.execute("UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = NULL, proporcja_odliczenia_importu = NULL")
    _metoda_kasowa(conn, True)

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne"
    )

    assert conn.execute("SELECT prawo_do_odliczenia_importu FROM faktura_zakupu").fetchone()[0] == "pelne"
    assert _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [(Decimal("1000.00"), Decimal("230.00"))]


def test_import_sprzed_0216_brak_na_pelne_przy_metodzie_kasowej_odmawia_bez_zapisu(cfg, conn):
    # Ten sam stan sprzed 0216, ale wiersz ma `brak` (K_43 pusty): zmiana na `pelne` to prawdziwy wzrost i odmawia.
    _metoda_kasowa(conn, False)
    wynik = _zakup(cfg, conn, odliczenie="brak")
    conn.execute("UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = NULL, proporcja_odliczenia_importu = NULL")
    _metoda_kasowa(conn, True)
    przed = _liczniki(conn)
    wiersz_przed = _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup")

    with pytest.raises(VatJpkError) as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne"
        )

    assert blad.value.kod == _KOD
    assert conn.execute("SELECT prawo_do_odliczenia_importu FROM faktura_zakupu").fetchone()[0] is None
    assert _kwoty(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == wiersz_przed
    assert _liczniki(conn) == przed
