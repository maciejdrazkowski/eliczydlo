"""Dopłata z zeznania rocznego: rodzaj wpłaty, okres roczny i tytuł przelewu.

Wartości liczone ręcznie z przepisów:
* okres roczny `26R` za 2026 (rozporządzenie MF z 8.04.2026, Dz.U. 2026 poz. 537,
  pole 11: `R` oznacza rok),
* symbole zeznań z wykazu (Dz.U. 2026 poz. 1510, część II): PIT-36L Lp. 8,
  PIT-36 Lp. 7, PIT-28 Lp. 5.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.podatki import mikrorachunek
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.stare_fikstury import NIP_TESTOWY
from tests.test_przelew_qr import _config


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zasiej_forme(conn, forma: str, *, od: date, do: date | None = None) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        obowiazuje_do=do,
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="URZĄD SKARBOWY W BOLESŁAWCU",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def test_doplata_zapisana_z_okresem_roku_i_poza_zaliczkami(conn):
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA,
        data_wplaty=date(2027, 4, 20),
        okres="2026-12",
        kwota=Decimal("1234.56"),
    )

    lista = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA)
    assert [(w.okres, w.kwota) for w in lista] == [("2026-12", Decimal("1234.56"))]
    assert wplaty.NAZWY_RODZAJOW[wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA] == "dopłata z zeznania (mikrorachunek)"
    # Dopłata nie zmienia tego, co zapłacono za miesiące zaliczki.
    assert wplaty.sumy_po_okresach(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, rok=2026) == {}


@pytest.mark.parametrize("okres", ["2026-06", "2026-11"])
def test_doplata_odmowa_gdy_okres_nie_jest_grudniem(conn, okres):
    with pytest.raises(NieprawidloweDaneError, match="RRRR-12"):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA,
            data_wplaty=date(2027, 4, 20),
            okres=okres,
            kwota=Decimal("100"),
        )
    assert wplaty.lista(conn, rodzaj=wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA) == []


def test_okres_roczny_26R_za_2026():
    assert mikrorachunek.okres_przelewu_roczny(2026) == "26R"


def test_tytul_roczny_ma_symbol_i_okres_26R():
    assert (
        mikrorachunek.tytul_przelewu("PIT-36L", rok=2026, roczny=True, nip=NIP_TESTOWY)
        == f"PIT-36L 26R / NIP {NIP_TESTOWY}"
    )


def test_tytul_przelewu_odmawia_zero_albo_dwoch_okresow():
    with pytest.raises(ValueError):
        mikrorachunek.tytul_przelewu("PIT-36L", rok=2026, nip=NIP_TESTOWY)
    with pytest.raises(ValueError):
        mikrorachunek.tytul_przelewu("PIT-36L", rok=2026, miesiac=12, roczny=True, nip=NIP_TESTOWY)


@pytest.mark.parametrize(
    ("forma", "symbol"),
    [("liniowy", "PIT-36L"), ("skala", "PIT-36"), ("ryczalt", "PIT-28")],
)
def test_tytul_doplaty_zalezy_od_formy_na_koniec_roku(tmp_path, forma, symbol):
    cfg, conn = _config(tmp_path)
    try:
        _zasiej_forme(conn, forma, od=date(2026, 7, 14))
        assert (
            uslugi_podatki.tytul_doplaty_z_zeznania(cfg, conn, 2026)
            == f"{symbol} 26R / NIP {NIP_TESTOWY}"
        )
    finally:
        conn.close()


def test_tytul_doplaty_odmawia_gdy_profil_nie_obejmuje_konca_roku(tmp_path):
    cfg, conn = _config(tmp_path)
    try:
        _zasiej_forme(conn, "liniowy", od=date(2026, 1, 1), do=date(2026, 6, 30))
        with pytest.raises(PodatkiError) as blad:
            uslugi_podatki.tytul_doplaty_z_zeznania(cfg, conn, 2026)
        assert blad.value.kod == "podatki.brak_profilu"
    finally:
        conn.close()


def test_cli_wplata_doplaty_wypisuje_tytul_przelewu(tmp_path, capsys):
    """Po zapisie dopłaty CLI wypisuje tytuł przelewu z formularzem wg formy na koniec roku
    (skala: PIT-36, okres roczny RRR), ten sam co okno i strona."""
    from tests.test_przelew_qr import _config, _uruchom

    cfg, conn = _config(tmp_path)
    _zasiej_forme(conn, "skala", od=date(2026, 7, 14))
    conn.close()

    kod = _uruchom(
        tmp_path, "podatki", "wplata", "dodaj", "--rodzaj", "doplata_z_zeznania",
        "--data", "2027-04-20", "--kwota", "1234,56", "--okres", "2026-12",
    )
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert f"Tytuł przelewu dopłaty za 2026: PIT-36 26R / NIP {NIP_TESTOWY}." in wyjscie


def test_cli_wplata_dodaj_przyjmuje_doplate_i_odrzuca_zly_okres(tmp_path, capsys):
    from tests.test_przelew_qr import _config, _uruchom

    cfg, conn = _config(tmp_path)
    conn.close()

    wspolne = ["podatki", "wplata", "dodaj", "--rodzaj", "doplata_z_zeznania",
               "--data", "2027-04-20", "--kwota", "1234,56"]
    kod = _uruchom(tmp_path, *wspolne, "--okres", "2026-12")
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "dopłata z zeznania" in wyjscie
    # Bez profilu na koniec roku wpłata zostaje zapisana, a zdanie mówi, czemu nie ma tytułu.
    assert "Tytułu przelewu dopłaty za 2026 nie da się ustalić" in wyjscie

    kod = _uruchom(tmp_path, *wspolne, "--okres", "2026-08")
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wyjscie and "RRRR-12" in wyjscie


def test_cli_wplata_odsetek_od_zaliczek_zapisuje_i_jest_w_ewidencji_z_nazwa(tmp_path, capsys):
    """Odsetki od zaliczek po zeznaniu: 100,00 zł za rok 2026, wpłacone 20.04.2027. CLI nazywa rodzaj, ewidencja roku wpłaty
    ma wiersz z nazwą, a formularz okna i strony (ta sama lista `rodzaje`) go podaje. Okres inny niż RRRR-12 to odmowa."""
    from tests.test_przelew_qr import _config, _uruchom

    cfg, conn = _config(tmp_path)
    conn.close()

    wspolne = ["podatki", "wplata", "dodaj", "--rodzaj", "odsetki_zaliczek_pit", "--data", "2027-04-20", "--kwota", "100,00"]
    assert _uruchom(tmp_path, *wspolne, "--okres", "2026-12") == 0
    assert "odsetki od zaliczek PIT" in capsys.readouterr().out

    assert _uruchom(tmp_path, *wspolne, "--okres", "2026-08") == 1
    assert "RRRR-12" in capsys.readouterr().out

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert [(w.rodzaj, w.okres, w.kwota) for w in wplaty.lista(conn)] == [
            ("odsetki_zaliczek_pit", "2026-12", Decimal("100.00"))
        ]
        dane = uslugi_podatki.dane_ewidencji_wplat(cfg, conn, 2027)
    finally:
        conn.close()
    assert len(dane.pozycje) == 1
    assert "odsetki_zaliczek_pit" in dict(dane.rodzaje)
