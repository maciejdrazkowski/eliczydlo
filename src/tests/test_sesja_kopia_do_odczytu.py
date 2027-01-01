"""Kopia ksiąg z serwera na laptopie: przechowanie, otwarcie tylko do
odczytu, config serwera jako `cfg` odczytów i sekcja `[zdalny]`.

Dane fikcyjne (NIP z poprawną sumą kontrolną). Kopia powstaje tak jak na
serwerze, przez `VACUUM INTO` z bazy w trybie WAL; nagłówek ma kształt z
łącza (słownik), bez transportu."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import sys
import tomllib
from datetime import date
from decimal import Decimal
from pathlib import Path, PureWindowsPath

import pytest

from eliczydlo.bledy import BazaError, KonfiguracjaError, OknoError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja, wczytaj, wczytaj_config_serwera_do_odczytu
from eliczydlo.kpir import model as kpir_model
from eliczydlo.klienci import polecenia, sesja
from tests.stare_fikstury import (
    klucz_kwoty_autoryzujacej,
    kontekst_testowy,
    oznacz_podmiot,
    oznacz_profil_vat,
    zasiej_zbieg_tytulow,
)

NIP = "1122003135"
INNY_NIP = "1122003141"
DZIS = date(2026, 5, 26)

CONFIG_SERWERA = f"""
[firma]
nazwa = "Fikcyjna Firma Testowa"
nip = "{NIP}"
forma_prawna = "jdg"

[podatnik]
imie = "Jan"
nazwisko = "Fikcyjny"
data_urodzenia = 1990-01-01
email = "jan@example.invalid"

[dzialalnosc]
data_rozpoczecia = 2026-04-14
status_vat = "niezarejestrowany"

[sciezki]
baza_danych = "/var/lib/eliczydlo/dane/eliczydlo.db"
eksport = "/var/lib/eliczydlo/dane/eksport"
biezace = "../../etc/biezace"
xsd = "/opt/eliczydlo/xsd"

[baza]
migracja_przy_starcie = false

[sekrety]
zrodlo = "systemd-credentials"
katalog = "/var/lib/eliczydlo/sekrety"

[harmonogram]
system = "systemd"

[web]
baza_kont = "C:\\\\serwer\\\\web.db"

[ksef]
srodowisko_domyslne = "prod"

[backup]
zrzuty_katalog_lokalny = "/var/lib/eliczydlo/dane/backup"
rclone_exe = "/usr/local/bin/rclone"

[podatki]
nip_pracodawcow = ["2222222222"]

[jpk]
kod_urzedu_skarbowego = "2207"
# Pulpit bierze klucz kwoty z tego samego zegara co program, więc klucz idzie za regułą roku składania.
{klucz_kwoty_autoryzujacej()} = "50000"
"""


def _zrob_baze_zrodlowa(katalog: Path, *, nip: str = NIP, zmien=None) -> Path:
    """Baza serwera w WAL z fikcyjnymi księgowaniami; zwraca ścieżkę KOPII
    zrobionej `VACUUM INTO`, tak jak robi to serwer."""
    shutil.rmtree(katalog / "zrodlo", ignore_errors=True)
    zrodlo = katalog / "zrodlo" / "eliczydlo.db"
    conn = db.polacz(zrodlo)
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn, nip, "Fikcyjna Firma Testowa")
        oznacz_profil_vat(conn)
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2026, data_spisu=date(2026, 4, 14), wartosc=Decimal("0")
        )
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac="2026-05",
            data_zdarzenia=date(2026, 5, 20),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Fikcyjna",
            opis="Faktura fikcyjna",
            kwota_netto=Decimal("10000.33"),
            nip_pracodawcow=[],
        )
        if zmien is not None:
            zmien(conn)
        kopia = katalog / "wysylka" / "kopia-z-lacza.sqlite3"
        kopia.parent.mkdir(parents=True, exist_ok=True)
        kopia.unlink(missing_ok=True)
        conn.execute("VACUUM INTO ?", (str(kopia),))
    finally:
        conn.close()
    return kopia


def _naglowek(plik: Path, *, zmien: dict | None = None) -> dict:
    zrodlo = sqlite3.connect(f"{plik.as_uri()}?mode=ro", uri=True)
    try:
        migracje = sorted(r[0] for r in zrodlo.execute("SELECT wersja FROM schema_migrations"))
        znacznik = zrodlo.execute("SELECT COALESCE(MAX(id), 0) FROM dziennik_zdarzen").fetchone()[0]
    finally:
        zrodlo.close()
    naglowek = {
        "sha256": hashlib.sha256(plik.read_bytes()).hexdigest(),
        "rozmiar": plik.stat().st_size,
        "wersja_programu": "0.0.1",
        "migracje": migracje,
        "znacznik": znacznik,
        "config_toml": CONFIG_SERWERA,
    }
    naglowek.update(zmien or {})
    return naglowek


def _cfg_laptopa(tmp_path: Path, **zdalny) -> Konfiguracja:
    sekcja = {
        "ssh": "C:/Windows/System32/OpenSSH/ssh.exe",
        "host": "serwer-testowy",
        "polecenie": "eliczydlo zdalnie",
        "katalog_kopii": "kopie",
        **zdalny,
    }
    dane: dict = {
        "firma": {"nazwa": "Laptop", "nip": NIP, "forma_prawna": "jdg"},
        "baza": {"migracja_przy_starcie": True},
        "zdalny": {k: v for k, v in sekcja.items() if v is not None},
    }
    return Konfiguracja(katalog_glowny=tmp_path / "laptop", dane_surowe=dane)


def _otworz(tmp_path: Path, **kw):
    kopia = _zrob_baze_zrodlowa(tmp_path)
    return sesja.otworz_kopie_do_odczytu(
        _cfg_laptopa(tmp_path),
        entity_id=NIP,
        plik_kopii=kopia,
        naglowek=_naglowek(kopia),
        **kw,
    )


def _katalog_kopii(tmp_path: Path) -> Path:
    return tmp_path / "laptop" / "kopie" / NIP


def _stan_katalogu(katalog: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(katalog.iterdir())}


# --- golden: odczyty na kopii dają liczby bazy źródłowej -----------------


def test_pulpit_na_kopii_ma_te_same_liczby_co_na_bazie_zrodlowej(tmp_path):
    kopia = _zrob_baze_zrodlowa(tmp_path)
    zrodlowa = db.polacz(tmp_path / "zrodlo" / "eliczydlo.db")
    cfg_zrodla = Konfiguracja(
        katalog_glowny=tmp_path / "zrodlo", dane_surowe=tomllib.loads(CONFIG_SERWERA)
    )
    otwarta = sesja.otworz_kopie_do_odczytu(
        _cfg_laptopa(tmp_path), entity_id=NIP, plik_kopii=kopia, naglowek=_naglowek(kopia)
    )
    try:
        kontekst = kontekst_testowy(nip=NIP)
        na_zrodle = polecenia.pobierz_dane_pulpitu(
            cfg_zrodla, zrodlowa, 2026, kontekst=kontekst, dzisiaj=DZIS
        )
        na_kopii = polecenia.pobierz_dane_pulpitu(
            otwarta.cfg, otwarta.conn, 2026, kontekst=kontekst, dzisiaj=DZIS
        )
        assert na_kopii == na_zrodle
        assert na_kopii.stan.remanent_istnieje is True
        assert na_kopii.rodzaj_ksiegi == "kpir"
        assert [m.miesiac for m in na_kopii.stan.miesiace] == ["2026-04", "2026-05"]
        assert na_kopii.miesiace_bez_wpisow == ()
        assert na_kopii.blokady == ()

        zaliczka_zrodlo = polecenia.pobierz_dane_zaliczki(
            cfg_zrodla, zrodlowa, "2026-05", kontekst=kontekst
        )
        zaliczka_kopia = polecenia.pobierz_dane_zaliczki(
            otwarta.cfg, otwarta.conn, "2026-05", kontekst=kontekst
        )
        assert zaliczka_kopia == zaliczka_zrodlo
        assert zaliczka_kopia.mikrorachunek_nip == NIP
        assert zaliczka_kopia.wynik.przychod == Decimal("10000.33")
        assert zaliczka_kopia.wynik.zaliczka_biezaca == Decimal("1900")
        assert zaliczka_kopia.wynik.skladka_zdrowotna_narastajaco == Decimal("865.08")
    finally:
        otwarta.conn.close()
        zrodlowa.close()


# --- tylko do odczytu -------------------------------------------------------


def test_zapis_przez_polaczenie_kopii_konczy_sie_bledem_sqlite(tmp_path):
    otwarta = _otworz(tmp_path)
    try:
        przed = otwarta.sciezka.read_bytes()
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            otwarta.conn.execute("DELETE FROM dziennik_zdarzen")
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            otwarta.conn.execute("CREATE TABLE nowa (x)")
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            otwarta.conn.execute("UPDATE podmiot SET nazwa = 'Inna'")
    finally:
        otwarta.conn.close()
    assert otwarta.sciezka.read_bytes() == przed


def test_obok_kopii_nie_powstaja_pliki_wal_i_shm(tmp_path):
    otwarta = _otworz(tmp_path)
    try:
        polecenia.pobierz_dane_pulpitu(
            otwarta.cfg, otwarta.conn, 2026, kontekst=kontekst_testowy(nip=NIP), dzisiaj=DZIS
        )
        otwarta.conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()
        nazwy = {p.name for p in _katalog_kopii(tmp_path).iterdir()}
    finally:
        otwarta.conn.close()
    assert nazwy == {
        sesja.PLIK_KOPII,
        sesja.PLIK_CONFIGU_SERWERA,
        sesja.PLIK_METADANYCH,
    }
    assert {p.name for p in _katalog_kopii(tmp_path).iterdir()} == nazwy


# --- przechowanie: metadane, podmiana, porażki ---------------------------


def test_metadane_zapisane_obok_kopii(tmp_path):
    kopia = _zrob_baze_zrodlowa(tmp_path)
    naglowek = _naglowek(kopia, zmien={"wersja_programu": "1.2.3", "znacznik": 42})
    from datetime import datetime, timezone

    otwarta = sesja.otworz_kopie_do_odczytu(
        _cfg_laptopa(tmp_path),
        entity_id=NIP,
        plik_kopii=kopia,
        naglowek=naglowek,
        teraz=datetime(2026, 3, 2, 21, 30, 5, tzinfo=timezone.utc),
    )
    otwarta.conn.close()
    meta = json.loads((_katalog_kopii(tmp_path) / sesja.PLIK_METADANYCH).read_text("utf-8"))
    assert meta["pobrano"] == "2026-03-02T21:30:05+00:00"
    assert meta["wersja_programu"] == "1.2.3"
    assert meta["znacznik_swiezosci"] == 42
    assert meta["migracje"] == naglowek["migracje"]
    assert meta["sha256"] == naglowek["sha256"]
    assert meta["rozmiar"] == naglowek["rozmiar"]
    assert (_katalog_kopii(tmp_path) / sesja.PLIK_KOPII).read_bytes() == kopia.read_bytes()
    assert (_katalog_kopii(tmp_path) / sesja.PLIK_CONFIGU_SERWERA).read_text("utf-8") == CONFIG_SERWERA
    assert otwarta.metadane.znacznik_swiezosci == 42


def test_nowa_kopia_podmienia_poprzednia_bez_smieci(tmp_path):
    pierwsza = _otworz(tmp_path)
    pierwsza.conn.close()
    stara = (_katalog_kopii(tmp_path) / sesja.PLIK_KOPII).read_bytes()

    def dopisz(conn):
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac="2026-05",
            data_zdarzenia=date(2026, 5, 21),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Fikcyjna",
            opis="Druga faktura fikcyjna",
            kwota_netto=Decimal("500.00"),
            nip_pracodawcow=[],
        )

    kopia = _zrob_baze_zrodlowa(tmp_path, zmien=dopisz)
    druga = sesja.otworz_kopie_do_odczytu(
        _cfg_laptopa(tmp_path), entity_id=NIP, plik_kopii=kopia, naglowek=_naglowek(kopia)
    )
    try:
        nowa = (_katalog_kopii(tmp_path) / sesja.PLIK_KOPII).read_bytes()
        assert nowa == kopia.read_bytes() != stara
        wiersze = druga.conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]
    finally:
        druga.conn.close()
    assert wiersze > 0
    assert {p.name for p in _katalog_kopii(tmp_path).iterdir()} == {
        sesja.PLIK_KOPII,
        sesja.PLIK_CONFIGU_SERWERA,
        sesja.PLIK_METADANYCH,
    }


@pytest.mark.parametrize(
    "zmien",
    [
        {"sha256": "0" * 64},
        {"rozmiar": 1},
    ],
    ids=["zla-suma", "zly-rozmiar"],
)
def test_uszkodzona_suma_daje_odmowe_a_poprzednia_kopia_zostaje(tmp_path, zmien):
    pierwsza = _otworz(tmp_path)
    pierwsza.conn.close()
    przed = _stan_katalogu(_katalog_kopii(tmp_path))

    kopia = _zrob_baze_zrodlowa(tmp_path, zmien=lambda c: c.execute("PRAGMA user_version = 7"))
    with pytest.raises(OknoError, match="uszkodzona"):
        sesja.otworz_kopie_do_odczytu(
            _cfg_laptopa(tmp_path),
            entity_id=NIP,
            plik_kopii=kopia,
            naglowek=_naglowek(kopia, zmien=zmien),
        )
    assert _stan_katalogu(_katalog_kopii(tmp_path)) == przed


def test_kopia_z_migracja_nieznana_oknu_daje_odmowe_a_poprzednia_zostaje(tmp_path):
    pierwsza = _otworz(tmp_path)
    pierwsza.conn.close()
    przed = _stan_katalogu(_katalog_kopii(tmp_path))

    kopia = _zrob_baze_zrodlowa(
        tmp_path,
        zmien=lambda c: c.execute("INSERT INTO schema_migrations (wersja) VALUES ('9999_przyszla')"),
    )
    with pytest.raises(BazaError, match="9999_przyszla"):
        sesja.otworz_kopie_do_odczytu(
            _cfg_laptopa(tmp_path), entity_id=NIP, plik_kopii=kopia, naglowek=_naglowek(kopia)
        )
    assert _stan_katalogu(_katalog_kopii(tmp_path)) == przed


def test_kopia_ze_starszym_schematem_daje_odmowe_bez_podmiany(tmp_path):
    kopia = _zrob_baze_zrodlowa(
        tmp_path,
        zmien=lambda c: c.execute(
            "DELETE FROM schema_migrations WHERE wersja = (SELECT max(wersja) FROM schema_migrations)"
        ),
    )
    with pytest.raises(OknoError, match="starszy schemat"):
        sesja.otworz_kopie_do_odczytu(
            _cfg_laptopa(tmp_path), entity_id=NIP, plik_kopii=kopia, naglowek=_naglowek(kopia)
        )
    assert not (_katalog_kopii(tmp_path) / sesja.PLIK_KOPII).exists()
    assert list(_katalog_kopii(tmp_path).iterdir()) == []


def test_kopia_bez_ostatniej_migracji_programu_wskazuje_brakujaca_a_poprzednia_zostaje(tmp_path):
    pierwsza = _otworz(tmp_path)
    pierwsza.conn.close()
    przed = _stan_katalogu(_katalog_kopii(tmp_path))
    ostatnia = db.dostepne_migracje()[-1].stem

    kopia = _zrob_baze_zrodlowa(
        tmp_path,
        zmien=lambda c: c.execute("DELETE FROM schema_migrations WHERE wersja = ?", (ostatnia,)),
    )
    naglowek = _naglowek(kopia)
    assert ostatnia not in naglowek["migracje"]
    with pytest.raises(OknoError, match="starszy schemat") as blad:
        sesja.otworz_kopie_do_odczytu(
            _cfg_laptopa(tmp_path), entity_id=NIP, plik_kopii=kopia, naglowek=naglowek
        )
    assert ostatnia in str(blad.value)
    assert "1 migracji brakuje" in str(blad.value)
    assert _stan_katalogu(_katalog_kopii(tmp_path)) == przed


def test_migracje_w_naglowku_niezgodne_z_plikiem_daja_odmowe(tmp_path):
    kopia = _zrob_baze_zrodlowa(tmp_path)
    naglowek = _naglowek(kopia)
    naglowek["migracje"] = naglowek["migracje"][:-1]
    with pytest.raises(OknoError, match="Migracje w nagłówku"):
        sesja.otworz_kopie_do_odczytu(
            _cfg_laptopa(tmp_path), entity_id=NIP, plik_kopii=kopia, naglowek=naglowek
        )
    assert list(_katalog_kopii(tmp_path).iterdir()) == []


def test_kopia_innego_podmiotu_daje_odmowe(tmp_path):
    kopia = _zrob_baze_zrodlowa(tmp_path, nip=INNY_NIP)
    with pytest.raises(BazaError, match=INNY_NIP):
        sesja.otworz_kopie_do_odczytu(
            _cfg_laptopa(tmp_path), entity_id=NIP, plik_kopii=kopia, naglowek=_naglowek(kopia)
        )
    assert list(_katalog_kopii(tmp_path).iterdir()) == []


@pytest.mark.parametrize(
    ("nip_bazy", "nip_configu"),
    [(INNY_NIP, INNY_NIP), (NIP, INNY_NIP)],
)
def test_kopia_z_niezgodnym_podmiotem_bazy_i_configu_daje_odmowe(tmp_path, nip_bazy, nip_configu):
    """Okno firmy NIP nie otwiera kopii, w której baza albo config serwera należą do innej firmy.
    Pierwszy przypadek łapie warunek `podmiot.entity_id != entity_id`, drugi warunek z configiem serwera."""
    kopia = _zrob_baze_zrodlowa(tmp_path, nip=nip_bazy)
    config = CONFIG_SERWERA.replace(f'nip = "{NIP}"', f'nip = "{nip_configu}"')
    with pytest.raises(BazaError, match=INNY_NIP):
        sesja.otworz_kopie_do_odczytu(
            _cfg_laptopa(tmp_path),
            entity_id=NIP,
            plik_kopii=kopia,
            naglowek=_naglowek(kopia, zmien={"config_toml": config}),
        )
    assert list(_katalog_kopii(tmp_path).iterdir()) == []


def test_plik_nie_bedacy_baza_daje_odmowe_z_przyczyna(tmp_path):
    zly = tmp_path / "zly.sqlite3"
    zly.write_bytes(b"to nie jest baza sqlite" * 100)
    with pytest.raises(OknoError, match="nie jest poprawną kopią"):
        sesja.otworz_kopie_do_odczytu(
            _cfg_laptopa(tmp_path), entity_id=NIP, plik_kopii=zly, naglowek=_naglowek_surowy(zly)
        )
    assert list(_katalog_kopii(tmp_path).iterdir()) == []


def _naglowek_surowy(plik: Path) -> dict:
    return {
        "sha256": hashlib.sha256(plik.read_bytes()).hexdigest(),
        "rozmiar": plik.stat().st_size,
        "wersja_programu": "0.0.1",
        "migracje": ["0001_x"],
        "znacznik": 0,
        "config_toml": CONFIG_SERWERA,
    }


@pytest.mark.parametrize(
    "pole", ["sha256", "rozmiar", "wersja_programu", "migracje", "znacznik", "config_toml"]
)
def test_brak_pola_naglowka_to_odmowa_z_nazwa_pola(tmp_path, pole):
    kopia = _zrob_baze_zrodlowa(tmp_path)
    naglowek = _naglowek(kopia)
    del naglowek[pole]
    with pytest.raises(OknoError, match=pole):
        sesja.otworz_kopie_do_odczytu(
            _cfg_laptopa(tmp_path), entity_id=NIP, plik_kopii=kopia, naglowek=naglowek
        )
    assert not (tmp_path / "laptop" / "kopie").exists()


@pytest.mark.parametrize("entity", ["../x", "a/b", "", "a b", "x" * 65])
def test_identyfikator_podmiotu_nie_wychodzi_z_katalogu_kopii(tmp_path, entity):
    kopia = _zrob_baze_zrodlowa(tmp_path)
    with pytest.raises(OknoError, match="nazwę katalogu"):
        sesja.otworz_kopie_do_odczytu(
            _cfg_laptopa(tmp_path), entity_id=entity, plik_kopii=kopia, naglowek=_naglowek(kopia)
        )


# --- start bez sieci: zapisana kopia ---------------------------------------


def test_zapisana_kopia_otwiera_sie_bez_nowego_pobrania(tmp_path):
    _otworz(tmp_path).conn.close()
    otwarta = sesja.otworz_zapisana_kopie(_cfg_laptopa(tmp_path), entity_id=NIP)
    try:
        assert otwarta.metadane.znacznik_swiezosci == 0 or otwarta.metadane.znacznik_swiezosci > 0
        assert otwarta.conn.execute("SELECT entity_id FROM podmiot").fetchone()[0] == NIP
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            otwarta.conn.execute("DELETE FROM podmiot")
    finally:
        otwarta.conn.close()


def test_zapisana_kopia_bez_plikow_to_odmowa(tmp_path):
    with pytest.raises(OknoError, match="Brak zapisanej kopii"):
        sesja.otworz_zapisana_kopie(_cfg_laptopa(tmp_path), entity_id=NIP)


@pytest.mark.parametrize("plik", [sesja.PLIK_KOPII, sesja.PLIK_CONFIGU_SERWERA])
def test_zapisana_kopia_z_rozjechanymi_plikami_to_odmowa(tmp_path, plik):
    _otworz(tmp_path).conn.close()
    cel = _katalog_kopii(tmp_path) / plik
    cel.write_bytes(cel.read_bytes() + b"\n")
    with pytest.raises(OknoError, match="nie zgadza się z metadanymi"):
        sesja.otworz_zapisana_kopie(_cfg_laptopa(tmp_path), entity_id=NIP)


def test_zapisana_kopia_z_podmienionym_bajtem_o_tym_samym_rozmiarze_to_odmowa(tmp_path):
    """Jeden bajt zmieniony w `kopia.sqlite3` bez zmiany rozmiaru: rozmiar się zgadza, więc odmowę daje tylko suma SHA-256."""
    _otworz(tmp_path).conn.close()
    cel = _katalog_kopii(tmp_path) / sesja.PLIK_KOPII
    bajty = bytearray(cel.read_bytes())
    bajty[len(bajty) // 2] ^= 0x01
    cel.write_bytes(bytes(bajty))
    with pytest.raises(OknoError, match="nie zgadza się z metadanymi"):
        sesja.otworz_zapisana_kopie(_cfg_laptopa(tmp_path), entity_id=NIP)


def test_zapisana_kopia_z_uszkodzonymi_metadanymi_to_odmowa(tmp_path):
    _otworz(tmp_path).conn.close()
    (_katalog_kopii(tmp_path) / sesja.PLIK_METADANYCH).write_text("{", encoding="utf-8")
    with pytest.raises(OknoError, match="metadanych"):
        sesja.otworz_zapisana_kopie(_cfg_laptopa(tmp_path), entity_id=NIP)


# --- [zdalny] ------------------------------------------------------------


@pytest.mark.parametrize("klucz", sesja.KLUCZE_ZDALNY)
def test_brak_klucza_zdalny_to_odmowa_z_nazwa_klucza_bez_plikow(tmp_path, klucz):
    kopia = _zrob_baze_zrodlowa(tmp_path)
    cfg = _cfg_laptopa(tmp_path, **{klucz: None})
    with pytest.raises(KonfiguracjaError, match=f"\\[zdalny\\] {klucz}"):
        sesja.otworz_kopie_do_odczytu(
            cfg, entity_id=NIP, plik_kopii=kopia, naglowek=_naglowek(kopia)
        )
    assert not (tmp_path / "laptop").exists()


def test_brak_sekcji_zdalny_to_odmowa(tmp_path):
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={"firma": {"nip": NIP}})
    with pytest.raises(KonfiguracjaError, match="sekcji \\[zdalny\\]"):
        sesja.ustawienia_zdalne(cfg)


@pytest.mark.parametrize("wartosc", ["", "   ", 5, True])
def test_pusta_albo_nie_napisowa_wartosc_zdalny_to_odmowa(tmp_path, wartosc):
    with pytest.raises(KonfiguracjaError, match="\\[zdalny\\] host"):
        sesja.ustawienia_zdalne(_cfg_laptopa(tmp_path, host=wartosc))


def test_ustawienia_zdalne_czytane_z_configu(tmp_path):
    ust = sesja.ustawienia_zdalne(_cfg_laptopa(tmp_path))
    assert ust.ssh == "C:/Windows/System32/OpenSSH/ssh.exe"
    assert ust.host == "serwer-testowy"
    assert ust.polecenie == "eliczydlo zdalnie"
    assert ust.katalog_kopii == tmp_path / "laptop" / "kopie"


# --- config serwera na Windows -------------------------------------------


def test_wczytaj_przyjmuje_config_serwera_na_windows_ale_zostawia_sciezki_serwera(
    tmp_path, monkeypatch
):
    """`wczytaj` nie czyta systemu ani `[sekrety]`/`[harmonogram]`, więc nie
    odmawia; zostawia jednak ścieżki serwera, które na Windows składają się
    z katalogiem w pliki laptopa (dlatego istnieje wczytanie do odczytu)."""
    monkeypatch.setattr(sys, "platform", "win32")
    plik = tmp_path / "config.toml"
    plik.write_text(CONFIG_SERWERA, encoding="utf-8")
    cfg = wczytaj(sciezka_config=plik)
    assert cfg.dane_surowe["sekrety"]["zrodlo"] == "systemd-credentials"
    assert cfg.dane_surowe["harmonogram"]["system"] == "systemd"
    zlozona = PureWindowsPath("C:/Users/jan/kopie") / cfg.dane_surowe["sciezki"]["baza_danych"]
    assert zlozona == PureWindowsPath("C:/var/lib/eliczydlo/dane/eliczydlo.db")


def test_config_serwera_do_odczytu_nie_prowadzi_poza_katalog_kopii(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    katalog = tmp_path / "k"
    cfg = wczytaj_config_serwera_do_odczytu(
        CONFIG_SERWERA,
        katalog=katalog,
        plik_config=katalog / sesja.PLIK_CONFIGU_SERWERA,
        plik_bazy=sesja.PLIK_KOPII,
    )
    assert cfg.dane_surowe["sekrety"]["zrodlo"] == "systemd-credentials"
    assert cfg.dane_surowe["harmonogram"]["system"] == "systemd"
    assert cfg.firma_nip == NIP
    assert cfg.sciezka("baza_danych") == katalog / sesja.PLIK_KOPII
    assert cfg.sciezka("eksport") == katalog / "serwer" / "eksport"
    assert cfg.sciezka("biezace") == katalog / "serwer" / "biezace"
    assert cfg.sciezka("xsd").name == "schematy_xsd"
    assert cfg.plik_config == katalog / sesja.PLIK_CONFIGU_SERWERA
    assert "rclone_exe" not in cfg.dane_surowe["backup"]
    wszystkie = [
        cfg.dane_surowe["sciezki"]["baza_danych"],
        cfg.dane_surowe["sciezki"]["eksport"],
        cfg.dane_surowe["sciezki"]["biezace"],
        cfg.dane_surowe["sekrety"]["katalog"],
        cfg.dane_surowe["backup"]["zrzuty_katalog_lokalny"],
        cfg.dane_surowe["web"]["baza_kont"],
    ]
    for wartosc in wszystkie:
        zlozona = PureWindowsPath("C:/Users/jan/kopie/1122003135") / wartosc
        assert zlozona.is_relative_to(PureWindowsPath("C:/Users/jan/kopie/1122003135")), wartosc
        assert ".." not in zlozona.parts


@pytest.mark.parametrize(
    "wartosc, oczekiwana",
    [
        ("dane/eksport", "dane/eksport"),
        ("/etc/x", "serwer/eksport"),
        ("\\\\serwer\\udzial", "serwer/eksport"),
        ("D:dane", "serwer/eksport"),
        ("a/../../b", "serwer/eksport"),
        ("", "serwer/eksport"),
    ],
)
def test_sciezki_wzgledne_zostaja_a_niebezpieczne_ida_pod_serwer(tmp_path, wartosc, oczekiwana):
    tresc = CONFIG_SERWERA.replace('eksport = "/var/lib/eliczydlo/dane/eksport"', "eksport = ''")
    tresc = tresc.replace("eksport = ''", f"eksport = {json.dumps(wartosc)}")
    cfg = wczytaj_config_serwera_do_odczytu(
        tresc, katalog=tmp_path, plik_config=tmp_path / "c.toml", plik_bazy="kopia.sqlite3"
    )
    assert cfg.dane_surowe["sciezki"]["eksport"] == oczekiwana


@pytest.mark.parametrize(
    "tresc, fragment",
    [
        ("[firma\nnip=", "TOML"),
        ('[firma]\nnazwa = "x"\n', "[firma] nip"),
    ],
)
def test_zly_config_serwera_to_odmowa(tmp_path, tresc, fragment):
    with pytest.raises(KonfiguracjaError, match=fragment.replace("[", "\\[")):
        wczytaj_config_serwera_do_odczytu(
            tresc, katalog=tmp_path, plik_config=tmp_path / "c.toml", plik_bazy="kopia.sqlite3"
        )


def test_zepsuty_config_w_naglowku_nie_podmienia_kopii(tmp_path):
    pierwsza = _otworz(tmp_path)
    pierwsza.conn.close()
    przed = _stan_katalogu(_katalog_kopii(tmp_path))
    kopia = _zrob_baze_zrodlowa(tmp_path, zmien=lambda c: c.execute("PRAGMA user_version = 3"))
    with pytest.raises(OknoError, match="TOML"):
        sesja.otworz_kopie_do_odczytu(
            _cfg_laptopa(tmp_path),
            entity_id=NIP,
            plik_kopii=kopia,
            naglowek=_naglowek(kopia, zmien={"config_toml": "[to nie jest"}),
        )
    assert _stan_katalogu(_katalog_kopii(tmp_path)) == przed
