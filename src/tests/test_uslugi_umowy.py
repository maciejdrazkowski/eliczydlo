"""Testy `uslugi.umowy`: zapis umowy i
polisy, odmowy bez daty końca, plik przez rejestr dokumentów, próg
ostrzeżenia z config.toml BEZ wartości domyślnej i pozycja Skrzynki."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import skrzynka
from eliczydlo.uslugi import umowy as uslugi_umowy
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat

DZISIAJ = date(2026, 10, 28)

def _cfg(tmp_path: Path, **sekcje) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
        "sciezki": {
            "baza_danych": "dane/eliczydlo.db",
            "eksport": "dane/eksport",
            "biezace": "20_BIEZACE",
        },
    }
    dane.update(sekcje)
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)

@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie, status_vat="niezarejestrowany")
    yield polaczenie
    polaczenie.close()

def _dodaj(cfg, conn, **nadpisania):
    parametry = dict(
        rodzaj="polisa",
        nazwa="OC działalności",
        data_wygasniecia_tekst="2026-11-10",
        bezterminowa=False,
    )
    parametry.update(nadpisania)
    return uslugi_umowy.dodaj_umowe(
        cfg, conn, kontekst=kontekst_testowy("umowy"), **parametry
    )

def test_dodanie_i_lista_od_najblizszego_wygasniecia(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _dodaj(cfg, conn, nazwa="Późna", data_wygasniecia_tekst="2027-05-01")
    _dodaj(cfg, conn, nazwa="Bezterminowa", data_wygasniecia_tekst=None, bezterminowa=True)
    _dodaj(cfg, conn, nazwa="Wczesna", data_wygasniecia_tekst="2026-12-01")

    nazwy = [u.nazwa for u in uslugi_umowy.lista_umow(conn)]

    assert nazwy == ["Wczesna", "Późna", "Bezterminowa"]

def test_odmowa_bez_daty_i_bez_znacznika_bezterminowa(tmp_path, conn):
    cfg = _cfg(tmp_path)
    with pytest.raises(uslugi_umowy.NieprawidloweDaneError, match="bezterminow"):
        _dodaj(cfg, conn, data_wygasniecia_tekst=None)
    assert uslugi_umowy.lista_umow(conn) == ()

def test_odmowa_gdy_data_i_bezterminowa_naraz(tmp_path, conn):
    cfg = _cfg(tmp_path)
    with pytest.raises(uslugi_umowy.NieprawidloweDaneError):
        _dodaj(cfg, conn, bezterminowa=True)

def test_odmowa_zlej_daty_i_pustej_nazwy(tmp_path, conn):
    cfg = _cfg(tmp_path)
    with pytest.raises(uslugi_umowy.NieprawidloweDaneError, match="RRRR-MM-DD"):
        _dodaj(cfg, conn, data_wygasniecia_tekst="31.03.2027")
    with pytest.raises(uslugi_umowy.NieprawidloweDaneError, match="nazw"):
        _dodaj(cfg, conn, nazwa="  ")

def test_plik_idzie_przez_rejestr_dokumentow_jako_kopia_w_dane(tmp_path, conn):
    cfg = _cfg(tmp_path)
    zrodlo = tmp_path / "pobrane" / "polisa.pdf"
    zrodlo.parent.mkdir()
    zrodlo.write_bytes(b"%PDF polisa")

    wynik = _dodaj(cfg, conn, plik=zrodlo, numer="POL/1")

    assert wynik.dokument_id is not None
    dokument = dokumenty_model.po_id(conn, wynik.dokument_id)
    assert dokument is not None
    kopia = Path(dokument.sciezka)
    assert kopia.parent == cfg.katalog_zalacznikow
    assert kopia.parent == tmp_path / "dane" / "zalaczniki"
    assert kopia.read_bytes() == b"%PDF polisa"
    assert zrodlo.read_bytes() == b"%PDF polisa"  # oryginał nietknięty
    assert uslugi_umowy.lista_umow(conn)[0].dokument_id == wynik.dokument_id

def test_ten_sam_plik_drugi_raz_to_odmowa_duplikatu_bez_drugiej_umowy(tmp_path, conn):
    cfg = _cfg(tmp_path)
    zrodlo = tmp_path / "polisa.pdf"
    zrodlo.write_bytes(b"%PDF polisa")
    _dodaj(cfg, conn, plik=zrodlo)

    with pytest.raises(uslugi_dokumenty.DuplikatDokumentuError):
        _dodaj(cfg, conn, nazwa="Druga", plik=zrodlo)

    assert len(uslugi_umowy.lista_umow(conn)) == 1
    assert len(list(cfg.katalog_zalacznikow.iterdir())) == 1

def test_nowy_plik_znika_z_dane_gdy_zapis_umowy_sie_wycofa(tmp_path, conn, monkeypatch):
    cfg = _cfg(tmp_path)
    zrodlo = tmp_path / "polisa.pdf"
    zrodlo.write_bytes(b"%PDF polisa")

    def wywroc(*_a, **_k):
        raise sqlite3.OperationalError("awaria zapisu")

    monkeypatch.setattr(uslugi_umowy.umowy, "zapisz", wywroc)

    with pytest.raises(sqlite3.OperationalError):
        _dodaj(cfg, conn, plik=zrodlo)

    assert list(cfg.katalog_zalacznikow.glob("*")) == []
    assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 0

def test_brak_progu_w_configu_to_none_a_nie_domyslna_liczba(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _dodaj(cfg, conn)

    stan = uslugi_umowy.wygasajace(cfg, conn, DZISIAJ)

    assert stan.prog is None
    assert stan.umowy == ()
    assert stan.sa_umowy_z_data is True

@pytest.mark.parametrize("zla", [0, -5, "30", 2.5, True])
def test_zly_prog_to_odmowa(tmp_path, zla):
    cfg = _cfg(tmp_path, umowy={"dni_ostrzezenia_o_wygasnieciu": zla})
    with pytest.raises(ValueError, match="dni_ostrzezenia_o_wygasnieciu"):
        uslugi_umowy.prog_ostrzezenia(cfg)

def test_wygasajace_granica_progu(tmp_path, conn):
    cfg = _cfg(tmp_path, umowy={"dni_ostrzezenia_o_wygasnieciu": 30})
    _dodaj(cfg, conn, nazwa="Dziś", data_wygasniecia_tekst="2026-10-28")
    _dodaj(cfg, conn, nazwa="Za 29 dni", data_wygasniecia_tekst="2026-11-26")
    _dodaj(cfg, conn, nazwa="Za 30 dni", data_wygasniecia_tekst="2026-11-27")
    _dodaj(cfg, conn, nazwa="Wczoraj", data_wygasniecia_tekst="2026-10-27")
    _dodaj(cfg, conn, nazwa="Bez końca", data_wygasniecia_tekst=None, bezterminowa=True)

    stan = uslugi_umowy.wygasajace(cfg, conn, DZISIAJ)

    # Wygasła wczoraj i niezamknięta zostaje.
    assert [(u.nazwa, dni) for u, dni in stan.umowy] == [
        ("Wczoraj", -1),
        ("Dziś", 0),
        ("Za 29 dni", 29),
    ]

def test_wygasla_umowa_zostaje_w_skrzynce_az_do_zamkniecia(tmp_path, conn):
    cfg = _cfg(tmp_path, umowy={"dni_ostrzezenia_o_wygasnieciu": 30})
    wynik = _dodaj(cfg, conn, data_wygasniecia_tekst="2026-09-28", kontrahent="PZU")

    pozycje = _ident(skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ, okres="2026-10"))
    pozycja = pozycje[f"umowa-wygasa:{wynik.umowa_id}"]
    assert pozycja.tytul == "Polisa wygasła: OC działalności"
    assert "wygasła 30 dni temu" in pozycja.zdanie
    assert f"umowy zamknij --id {wynik.umowa_id}" in pozycja.naprawa

    zamknieta = uslugi_umowy.zamknij_umowe(
        conn, wynik.umowa_id, dzisiaj=DZISIAJ, kontekst=kontekst_testowy("zamknij")
    )

    assert zamknieta.zamknieta_dnia == DZISIAJ
    assert uslugi_umowy.wygasajace(cfg, conn, DZISIAJ).umowy == ()
    pozycje = _ident(skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ, okres="2026-10"))
    assert f"umowa-wygasa:{wynik.umowa_id}" not in pozycje
    assert conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'umowa_zamknieta' "
        "AND encja_id = ?",
        (wynik.umowa_id,),
    ).fetchone()[0] == '{"zamknieta_dnia": "2026-10-28"}'

def test_zamkniecie_nieistniejacej_albo_zamknietej_to_odmowa(tmp_path, conn):
    cfg = _cfg(tmp_path)
    wynik = _dodaj(cfg, conn)
    kontekst = kontekst_testowy("zamknij")

    with pytest.raises(uslugi_umowy.NieprawidloweDaneError, match="Nie ma umowy nr 999"):
        uslugi_umowy.zamknij_umowe(conn, 999, dzisiaj=DZISIAJ, kontekst=kontekst)
    uslugi_umowy.zamknij_umowe(conn, wynik.umowa_id, dzisiaj=DZISIAJ, kontekst=kontekst)
    with pytest.raises(uslugi_umowy.NieprawidloweDaneError, match="już zamknięta"):
        uslugi_umowy.zamknij_umowe(
            conn, wynik.umowa_id, dzisiaj=date(2026, 11, 1), kontekst=kontekst
        )
    assert uslugi_umowy.lista_umow(conn)[0].zamknieta_dnia == DZISIAJ

def test_brak_progu_milczy_gdy_wszystkie_umowy_z_data_zamkniete(tmp_path, conn):
    cfg = _cfg(tmp_path)
    wynik = _dodaj(cfg, conn)
    uslugi_umowy.zamknij_umowe(
        conn, wynik.umowa_id, dzisiaj=DZISIAJ, kontekst=kontekst_testowy("zamknij")
    )

    assert uslugi_umowy.wygasajace(cfg, conn, DZISIAJ).sa_umowy_z_data is False

# --- Plik umowy w rejestrze dokumentów ---------

def test_skan_umowy_jest_powiazany_z_umowa_a_nie_lezacy(tmp_path, conn):
    cfg = _cfg(tmp_path)
    zrodlo = tmp_path / "polisa.pdf"
    zrodlo.write_bytes(b"%PDF polisa")

    wynik = _dodaj(cfg, conn, plik=zrodlo)

    assert wynik.dokument_id is not None
    dokument = dokumenty_model.po_id(conn, wynik.dokument_id)
    assert dokument is not None
    assert (dokument.encja_typ, dokument.encja_id) == ("umowa", wynik.umowa_id)
    assert dokumenty_model.niezaksiegowane(conn) == []

def test_plik_wskazany_przez_umowe_przy_drugiej_umowie_odmowa_z_numerem(tmp_path, conn):
    cfg = _cfg(tmp_path)
    zrodlo = tmp_path / "polisa.pdf"
    zrodlo.write_bytes(b"%PDF polisa")
    pierwsza = _dodaj(cfg, conn, plik=zrodlo)

    with pytest.raises(
        uslugi_dokumenty.DuplikatDokumentuError, match=f"umowy nr {pierwsza.umowa_id}"
    ):
        _dodaj(cfg, conn, nazwa="Druga", plik=zrodlo)

def test_plik_lezacy_bez_wskazania_jest_uzyty_ponownie(tmp_path, conn):
    """Dokument `inny`, niczym niewskazany (np. został po usuniętej
    wpłacie) — ten sam plik przy umowie używa tamtego wiersza zamiast
    odmawiać duplikatu."""
    cfg = _cfg(tmp_path)
    zrodlo = tmp_path / "polisa.pdf"
    zrodlo.write_bytes(b"%PDF polisa")
    lezacy = uslugi_dokumenty.zarejestruj_kopie(
        cfg, conn, zrodlo, rodzaj="inny", kontekst=kontekst_testowy("kopia")
    )

    wynik = _dodaj(cfg, conn, plik=zrodlo)

    assert wynik.dokument_id == lezacy.dokument_id
    assert any("użyto tego wpisu" in o for o in wynik.ostrzezenia)
    assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 1
    dokument = dokumenty_model.po_id(conn, lezacy.dokument_id)
    assert dokument is not None and dokument.encja_typ == "umowa"

# --- Skrzynka ---------------------------------------------------------------

def _ident(wynik) -> dict[str, skrzynka.PozycjaSkrzynki]:
    return {p.identyfikator: p for p in wynik.pozycje}

def test_skrzynka_pokazuje_polise_wygasajaca_za_mniej_niz_prog(tmp_path, conn):
    cfg = _cfg(tmp_path, umowy={"dni_ostrzezenia_o_wygasnieciu": 30})
    wynik_dodania = _dodaj(cfg, conn, data_wygasniecia_tekst="2026-11-10", kontrahent="PZU")

    pozycje = _ident(skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ, okres="2026-10"))

    pozycja = pozycje[f"umowa-wygasa:{wynik_dodania.umowa_id}"]
    assert pozycja.kategoria == "Terminy"
    assert pozycja.termin == date(2026, 11, 10)
    assert "OC działalności" in pozycja.tytul
    assert "PZU" in pozycja.zdanie and "10.11.2026" in pozycja.zdanie

def test_skrzynka_nie_pokazuje_polisy_poza_progiem(tmp_path, conn):
    cfg = _cfg(tmp_path, umowy={"dni_ostrzezenia_o_wygasnieciu": 5})
    _dodaj(cfg, conn, data_wygasniecia_tekst="2026-11-10")

    pozycje = _ident(skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ, okres="2026-10"))

    assert not [i for i in pozycje if i.startswith("umowa")]

def test_skrzynka_bez_progu_i_z_umowa_daje_jedna_pozycje_o_braku_progu(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _dodaj(cfg, conn)
    _dodaj(cfg, conn, nazwa="Druga", data_wygasniecia_tekst="2026-10-30")

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ, okres="2026-10")

    brak = [p for p in wynik.pozycje if p.identyfikator == "umowy:brak-progu"]
    assert len(brak) == 1
    assert brak[0].zdanie.startswith("Nie ustawiono progu ostrzeżenia o wygaśnięciu umów")
    assert not [p for p in wynik.pozycje if p.identyfikator.startswith("umowa-wygasa")]
    assert "Umowy i polisy" not in [nazwa for nazwa, _ in wynik.bledy_zrodel]

def test_skrzynka_bez_progu_i_bez_umow_milczy(tmp_path, conn):
    cfg = _cfg(tmp_path)

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ, okres="2026-10")

    assert "umowy:brak-progu" not in _ident(wynik)

def test_skrzynka_bez_progu_i_tylko_z_umowa_bezterminowa_milczy(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _dodaj(cfg, conn, data_wygasniecia_tekst=None, bezterminowa=True)

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ, okres="2026-10")

    assert "umowy:brak-progu" not in _ident(wynik)
