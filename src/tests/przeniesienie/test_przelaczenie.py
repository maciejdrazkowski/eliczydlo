"""Przełączenie firmy: sprawdzenie, zgoda, wykonanie i przerwanie w każdym kroku W1 do W10.

Stara baza jest mała, działa w trybie WAL i ma wpis zostawiony w `-wal`. Nowy plik buduje
atrapa ładowania. Wartości oczekiwane są przepisane z opisów kroków FF-10a i FF-10b.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

import pytest

from eliczydlo.operacje import cli
from eliczydlo.operacje.blokada import zajmij, zwolnij
from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.operacje.wykonanie import Zlecenie, wykonaj
from eliczydlo.przeniesienie import alarm, budowa, gotowosc, przelaczenie, zrodlo
from eliczydlo.przeniesienie.operacje import SPRAWDZ, Sprawdz
from eliczydlo.przeniesienie.blokada import zablokuj
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, RodzajOdpowiedzi, SprawaPrzeniesienia, WyborSprawy
from eliczydlo.przeniesienie.moduly import rdzen
from eliczydlo.przeniesienie.gotowosc import Gotowosc
from eliczydlo.przeniesienie.ladowanie import WynikLadowania
from eliczydlo.przeniesienie.przelaczenie import PolecenieWykonaj, Zatwierdzenie
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import StanFirmy, sciezka_nowej, sciezka_starej, stan_firmy

WZORZEC = """tabela|kolumna|typ
kontrahent|id|INTEGER
kontrahent|nazwa|TEXT
kontrahent|dekret_id|INTEGER
kopia_zapasowa|id|INTEGER
lista_plac|id|INTEGER
lista_plac|kwota|TEXT
kolejka_zadan|id|INTEGER
kolejka_zadan|stan|TEXT
plik_oczekujacy|id|INTEGER
proba_wysylki_jpk|id|INTEGER
proba_wysylki_jpk|wynik|TEXT
proba_wysylki_jpk_v7k|id|INTEGER
proba_wysylki_jpk_v7k|wynik|TEXT
proba_wysylki_ksef|id|INTEGER
proba_wysylki_ksef|wynik|TEXT
migracja|0001_start|
migracja|0267_utc|
"""

LOS = """stara|los|nowa|modul|powod
kontrahent|scala|kontrahent_nowy|rdzen|test
kopia_zapasowa|scala|kopia_zapasowa_nowa|rdzen|test
lista_plac|scala|lista_plac_nowa|place|test
kolejka_zadan|znika|-|rdzen|test
plik_oczekujacy|znika|-|rdzen|test
proba_wysylki_jpk|znika|-|rdzen|test
proba_wysylki_jpk_v7k|znika|-|rdzen|test
proba_wysylki_ksef|znika|-|rdzen|test
"""

OPIS_RDZEN = """[[tabela]]
stara = "kontrahent"
nowe = ["kontrahent_nowy"]
klucz = ["id"]
odtworzenie = "SELECT id, nazwa FROM kontrahent_nowy"

[tabela.kolumny]
id = "CALKOWITA"
nazwa = "TEKST"
dekret_id = "KLUCZ_NIEGOTOWY"

[[tabela]]
stara = "kopia_zapasowa"
nowe = ["kopia_zapasowa_nowa"]
klucz = ["id"]
odtworzenie = "SELECT id FROM kopia_zapasowa_nowa"

[tabela.kolumny]
id = "CALKOWITA"

[[blokada_cofniecia]]
tabela = "kontrahent_nowy"
warunek = "nazwa IS NOT NULL"
opis = "kontrahent z nazwą"
"""

CONFIG = """[sciezki]
baza_danych = "eliczydlo.db"
"""

ZEGAR = Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc))
MIGRACJA_KSIEG = Path(budowa.__file__).resolve().parents[1] / "silnik" / "baza" / "migracje" / "0002_przeniesienie.sql"
KOD_ZABICIA = 77
# Zmieniane przez testy: `psuj` daje niezgodny dowód, `sprawa` daje otwartą sprawę w raporcie.
USTAWIENIA: dict[str, object] = {"psuj": False, "sprawa": False}


def _migruj(conn: sqlite3.Connection, *, teraz: datetime) -> tuple[str, ...]:
    # Nowa baza dostaje tylko tabele dziennika przeniesienia, reszta schematu nie jest tu potrzebna.
    conn.executescript(MIGRACJA_KSIEG.read_text(encoding="utf-8"))
    return ()


def _zaladuj(
    z: zrodlo.Zrodlo,
    conn: sqlite3.Connection,
    moduly: tuple[str, ...],
    wybory: tuple[WyborSprawy, ...],
    zegar: Zegar,
) -> WynikLadowania:
    # Atrapa ładowania: przenosi kontrahentów i kopie zapasowe, a przy `psuj` zmienia nazwę.
    # Odmowa karty podatkowej idzie z prawdziwej funkcji rdzen, która czyta tylko config.
    cel_karty = Cel(conn, wybory, zegar)
    rdzen._forma_w_configu(z, cel_karty)
    # Karta w profilu idzie tą samą prawdziwą odmową co w configu, gdy stara baza ma tabelę profilu.
    if z.polaczenie.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'profil_podatkowy'").fetchone():
        for wiersz in z.wiersze("profil_podatkowy"):
            if wiersz["forma_opodatkowania"] == "karta":
                rdzen._odmowa_karty(cel_karty, (Pochodzenie("profil_podatkowy", str(wiersz["id"])),))
    conn.execute("CREATE TABLE dziennik_zdarzen (id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE kontrahent_nowy (id INTEGER PRIMARY KEY, nazwa TEXT)")
    conn.execute("CREATE TABLE kopia_zapasowa_nowa (id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE przeniesienie_id (stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER)")
    for wiersz in z.wiersze("kontrahent"):
        nazwa = wiersz["nazwa"]
        if USTAWIENIA["psuj"]:
            nazwa = f"{nazwa} (zmieniona)"
        conn.execute("INSERT INTO kontrahent_nowy (id, nazwa) VALUES (?, ?)", (wiersz["id"], nazwa))
        conn.execute(
            "INSERT INTO przeniesienie_id VALUES ('kontrahent', ?, 'kontrahent_nowy', ?)",
            (str(wiersz["id"]), wiersz["id"]),
        )
    for wiersz in z.wiersze("kopia_zapasowa"):
        conn.execute("INSERT INTO kopia_zapasowa_nowa (id) VALUES (?)", (wiersz["id"],))
        conn.execute(
            "INSERT INTO przeniesienie_id VALUES ('kopia_zapasowa', ?, 'kopia_zapasowa_nowa', ?)",
            (str(wiersz["id"]), wiersz["id"]),
        )
    sprawy: tuple[SprawaPrzeniesienia, ...] = ()
    if USTAWIENIA["sprawa"]:
        sprawy = (
            SprawaPrzeniesienia(
                sprawa="kontrahent:1",
                kod="kontrahent.nazwa",
                opis="Nazwa kontrahenta do potwierdzenia.",
                rodzaj=RodzajOdpowiedzi.WYBOR,
                wybory=("stara", "nowa"),
            ),
        )
    return WynikLadowania(
        sprawy=sprawy, odmowy=cel_karty.odmowy, przyjete=(), ostrzezenia=(), nieuzyte_wybory=()
    )


@pytest.fixture
def swiat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    USTAWIENIA["psuj"] = False
    USTAWIENIA["sprawa"] = False
    wzorzec = tmp_path / "stary_schemat.tsv"
    wzorzec.write_text(WZORZEC, encoding="utf-8")
    monkeypatch.setattr(zrodlo, "STARY_SCHEMAT", wzorzec)
    los = tmp_path / "los_tabel.tsv"
    los.write_text(LOS, encoding="utf-8")
    monkeypatch.setattr(budowa, "LOS_TABEL", los)
    opisy = tmp_path / "opisy"
    opisy.mkdir()
    (opisy / "rdzen.toml").write_text(OPIS_RDZEN, encoding="utf-8")
    monkeypatch.setattr(budowa, "OPISY_DIR", opisy)
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj)
    monkeypatch.setattr(budowa.baza, "migruj", _migruj)
    monkeypatch.setattr(gotowosc, "GOTOWE", (Gotowosc(modul="rdzen", gdy=Gdy()),))
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    _stara_baza(tmp_path / "eliczydlo.db")
    return tmp_path


def _stara_baza(plik: Path) -> None:
    # Tryb WAL i wyłączone przepisywanie `-wal` przy zamknięciu zostawiają wpis w `-wal`, jak u starego programu.
    conn = sqlite3.connect(plik, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA wal_autocheckpoint = 0")
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT, dekret_id INTEGER)")
        conn.execute("CREATE TABLE kopia_zapasowa (id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE lista_plac (id INTEGER PRIMARY KEY, kwota TEXT)")
        conn.execute("CREATE TABLE kolejka_zadan (id INTEGER PRIMARY KEY, stan TEXT)")
        conn.execute("CREATE TABLE plik_oczekujacy (id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE proba_wysylki_jpk (id INTEGER PRIMARY KEY, wynik TEXT)")
        conn.execute("CREATE TABLE proba_wysylki_jpk_v7k (id INTEGER PRIMARY KEY, wynik TEXT)")
        conn.execute("CREATE TABLE proba_wysylki_ksef (id INTEGER PRIMARY KEY, wynik TEXT)")
        conn.execute("CREATE TABLE schema_migrations (wersja TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO schema_migrations (wersja) VALUES ('0001_start'), ('0267_utc')")
        conn.execute("INSERT INTO kontrahent (id, nazwa, dekret_id) VALUES (1, 'Kontrahent Próbny 1', NULL)")
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    finally:
        conn.close()


def _kontekst(katalog: Path, *, potwierdzony: str | None = None) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog,
        config=katalog / "config.toml",
        zegar=ZEGAR,
        przepisy=cast(Przepisy, object()),
        wykonawca=Wykonawca(osoba="Osoba Próbna", wejscie=Wejscie.CLI),
        id_polecenia="polecenie-1",
        potwierdzony_podglad=potwierdzony,
    )


def _skroty_plikow(stara: Path) -> tuple[str, str]:
    wal = stara.with_name(stara.name + "-wal")
    return _sha256(stara), _sha256(wal)


def _sha256(plik: Path) -> str:
    return hashlib.sha256(plik.read_bytes()).hexdigest()


def _sprawdz_i_zatwierdz(katalog: Path) -> str:
    raport = przelaczenie.sprawdz(_kontekst(katalog), ())
    przelaczenie.zatwierdz(_kontekst(katalog), raport.skrot, ())
    return raport.skrot


def _potwierdzony_kontekst(katalog: Path, skrot: str) -> KontekstProgramu:
    pod = przelaczenie.podglad_wykonaj(_kontekst(katalog), PolecenieWykonaj(skrot_raportu=skrot))
    return _kontekst(katalog, potwierdzony=potwierdzenie.skrot(pod))


def _wykonaj(katalog: Path, skrot: str) -> przelaczenie.WynikPrzelaczenia:
    return przelaczenie.wykonaj(_potwierdzony_kontekst(katalog, skrot), PolecenieWykonaj(skrot_raportu=skrot))


def _pliki_ksiag(katalog: Path) -> list[str]:
    return sorted(p.name for p in katalog.glob("eliczydlo.ksiegi*"))


def test_sprawdz_nie_zmienia_starej_bazy_i_zapisuje_raport(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)

    raport = przelaczenie.sprawdz(_kontekst(swiat), ())

    assert _skroty_plikow(stara) == przed
    assert (swiat / "przeniesienie" / "raport.json").exists()
    assert not (swiat / "przeniesienie" / "sprawdzenie").exists()
    assert raport.zgodny
    assert raport.pelny


def test_sprawdz_z_podgladem_zostawia_plik_do_odczytu_a_kolejne_go_usuwa(swiat: Path) -> None:
    podglad = swiat / "eliczydlo.podglad.sqlite"

    przelaczenie.sprawdz(_kontekst(swiat), (), podglad=True)
    assert podglad.exists()

    przelaczenie.sprawdz(_kontekst(swiat), ())
    assert not podglad.exists()


def test_zatwierdz_z_innym_skrotem_niczego_nie_zapisuje(swiat: Path) -> None:
    przelaczenie.sprawdz(_kontekst(swiat), ())

    with pytest.raises(Odmowa) as blad:
        przelaczenie.zatwierdz(_kontekst(swiat), "inny-skrot", ())

    assert blad.value.kod == "przeniesienie.raport_nieaktualny"
    assert not (swiat / "przeniesienie" / "zatwierdzenie.json").exists()


def test_zatwierdz_z_otwarta_sprawa_niczego_nie_zapisuje(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(USTAWIENIA, "sprawa", True)
    raport = przelaczenie.sprawdz(_kontekst(swiat), ())
    assert len(raport.sprawy) == 1

    with pytest.raises(Odmowa) as blad:
        przelaczenie.zatwierdz(_kontekst(swiat), raport.skrot, ())

    assert blad.value.kod == "przeniesienie.sprawy_otwarte"
    assert not (swiat / "przeniesienie" / "zatwierdzenie.json").exists()


def test_zatwierdz_zapisuje_skrot_wybory_osobe_i_czas(swiat: Path) -> None:
    wybor = WyborSprawy(sprawa="kontrahent:1", wybor="nowa", powod="Nazwa z nowego programu.")
    raport = przelaczenie.sprawdz(_kontekst(swiat), (wybor,))

    przelaczenie.zatwierdz(_kontekst(swiat), raport.skrot, (wybor,))

    zapisane = z_json(Zatwierdzenie, (swiat / "przeniesienie" / "zatwierdzenie.json").read_text(encoding="utf-8"))
    assert zapisane.skrot == raport.skrot
    assert zapisane.wybory == (wybor,)
    assert zapisane.osoba == "Osoba Próbna"
    assert zapisane.czas == ZEGAR.teraz()


def test_wykonaj_przelacza_firme_i_nie_rusza_starej_bazy(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)

    wynik = _wykonaj(swiat, skrot)

    assert _skroty_plikow(stara) == przed
    assert wynik.stan_firmy is StanFirmy.NOWA
    assert wynik.powtorzone is False
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert _pliki_ksiag(swiat) == ["eliczydlo.ksiegi.sqlite", "eliczydlo.ksiegi.znacznik.json"]
    assert not sciezka_nowej(stara).with_name(sciezka_nowej(stara).name + "-wal").exists()


def test_karta_w_configu_odmawia_wykonaj_przed_plikiem_ksiag(swiat: Path) -> None:
    (swiat / "config.toml").write_text(CONFIG + '\n[podatki]\nforma_opodatkowania = "karta"\n', encoding="utf-8")
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)

    raport = przelaczenie.sprawdz(_kontekst(swiat), ())
    assert [o.kod for o in raport.odmowy] == ["rdzen.karta_podatkowa"]
    assert raport.zgodny is False
    # `zatwierdz` sam odmawia, więc zgodę zapisujemy wprost, żeby sprawdzić kontrolę `wykonaj`.
    zgoda = przelaczenie.Zatwierdzenie(skrot=raport.skrot, wybory=(), osoba="Osoba Próbna", czas=ZEGAR.teraz())
    przelaczenie.zapisz_plik(
        przelaczenie.katalog_przeniesienia(stara) / przelaczenie.NAZWA_ZATWIERDZENIA, do_json(zgoda)
    )

    with pytest.raises(Odmowa) as blad:
        przelaczenie.wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=raport.skrot))

    assert blad.value.kod == "rdzen.karta_podatkowa"
    assert blad.value.komunikat == "Program nie prowadzi karty podatkowej."
    assert _pliki_ksiag(swiat) == []
    assert not (swiat / przelaczenie.NAZWA_ROBOCZEJ).exists()
    assert _skroty_plikow(stara) == przed


def test_karta_w_profilu_odmawia_wykonaj_i_nie_tworzy_plikow_ksiag(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    _dopisz_do_starej(stara, "CREATE TABLE profil_podatkowy (id INTEGER PRIMARY KEY, forma_opodatkowania TEXT)")
    _dopisz_do_starej(stara, "INSERT INTO profil_podatkowy (id, forma_opodatkowania) VALUES (1, 'karta')")
    przed = _skroty_plikow(stara)

    raport = przelaczenie.sprawdz(_kontekst(swiat), ())
    assert [o.kod for o in raport.odmowy] == ["rdzen.karta_podatkowa"]
    # Zgodę zapisujemy wprost, żeby kontrola sprawdziła `wykonaj`, a nie `zatwierdz`.
    zgoda = przelaczenie.Zatwierdzenie(skrot=raport.skrot, wybory=(), osoba="Osoba Próbna", czas=ZEGAR.teraz())
    przelaczenie.zapisz_plik(
        przelaczenie.katalog_przeniesienia(stara) / przelaczenie.NAZWA_ZATWIERDZENIA, do_json(zgoda)
    )

    with pytest.raises(Odmowa) as blad:
        przelaczenie.wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=raport.skrot))

    assert blad.value.kod == "rdzen.karta_podatkowa"
    assert not (swiat / "eliczydlo.ksiegi.sqlite").exists()
    assert _pliki_ksiag(swiat) == []
    assert not (swiat / przelaczenie.NAZWA_ROBOCZEJ).exists()
    assert _skroty_plikow(stara) == przed


def test_zatwierdz_z_odmowa_karty_niczego_nie_zapisuje(swiat: Path) -> None:
    (swiat / "config.toml").write_text(CONFIG + '\n[podatki]\nforma_opodatkowania = "karta"\n', encoding="utf-8")
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)
    raport = przelaczenie.sprawdz(_kontekst(swiat), ())

    with pytest.raises(Odmowa) as blad:
        przelaczenie.zatwierdz(_kontekst(swiat), raport.skrot, ())

    # Ten sam kod i opis co w `wykonaj`, a zgoda nie powstaje.
    assert blad.value.kod == "rdzen.karta_podatkowa"
    assert blad.value.komunikat == "Program nie prowadzi karty podatkowej."
    assert not (przelaczenie.katalog_przeniesienia(stara) / przelaczenie.NAZWA_ZATWIERDZENIA).exists()
    assert _pliki_ksiag(swiat) == []
    assert _skroty_plikow(stara) == przed


def test_podglad_wykonania_ma_skutki_bez_sciezek_komputera(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)

    podglad = przelaczenie.podglad_wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=skrot))

    assert podglad.skutki[:2] == (
        "Firma przejdzie na nowe księgi w pliku eliczydlo.ksiegi.sqlite.",
        "Stara baza przestaje być używana po przełączeniu.",
    )
    assert not any(str(swiat) in skutek for skutek in podglad.skutki)


def test_wykonaj_zapisuje_wiersz_przeniesienie_ksiag_z_raportem_i_blokadami(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)

    _wykonaj(swiat, skrot)

    conn = sqlite3.connect(sciezka_nowej(swiat / "eliczydlo.db"))
    try:
        wiersz = conn.execute(
            "SELECT id_polecenia, kopia_sha256, blokady_json, raport_json FROM przeniesienie_ksiag"
        ).fetchone()
    finally:
        conn.close()
    assert wiersz[0] == "polecenie-1"
    assert len(wiersz[1]) == 64
    assert '"id": [1]' in wiersz[2]
    assert skrot in wiersz[3]


def test_druga_polaczenie_w_trakcie_wykonania_daje_baza_w_uzyciu(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    stara = swiat / "eliczydlo.db"
    polaczenie = zablokuj(stara)
    try:
        with pytest.raises(Odmowa) as blad:
            zablokuj(stara)
        assert blad.value.kod == "przeniesienie.baza_w_uzyciu"
    finally:
        polaczenie.close()
    # Po zwolnieniu blokady wykonanie przechodzi bez zmian w danych.
    assert _wykonaj(swiat, skrot).stan_firmy is StanFirmy.NOWA


def test_zmiana_faktury_po_zgodzie_daje_raport_nieaktualny(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    _dopisz_do_starej(swiat / "eliczydlo.db", "INSERT INTO kontrahent (id, nazwa) VALUES (2, 'Nowy kontrahent')")

    with pytest.raises(Odmowa) as blad:
        _wykonaj(swiat, skrot)

    assert blad.value.kod == "przeniesienie.raport_nieaktualny"
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA
    assert _pliki_ksiag(swiat) == []


def test_zmiana_kopii_zapasowej_po_zgodzie_nie_daje_raport_nieaktualnego(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    _dopisz_do_starej(swiat / "eliczydlo.db", "INSERT INTO kopia_zapasowa (id) VALUES (7)")

    assert _wykonaj(swiat, skrot).stan_firmy is StanFirmy.NOWA


def test_niezgodny_dowod_nie_tworzy_pliku_ksiag(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(USTAWIENIA, "psuj", True)
    skrot = _sprawdz_i_zatwierdz(swiat)

    with pytest.raises(Odmowa) as blad:
        _wykonaj(swiat, skrot)

    assert blad.value.kod == "przeniesienie.niezgodne"
    assert _pliki_ksiag(swiat) == []
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA


def test_praca_w_toku_odmawia_przed_zapisem(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    _dopisz_do_starej(swiat / "eliczydlo.db", "INSERT INTO kolejka_zadan (id, stan) VALUES (1, 'w_toku')")

    with pytest.raises(Odmowa) as blad:
        _wykonaj(swiat, skrot)

    assert blad.value.kod == "przeniesienie.praca_w_toku"
    assert _pliki_ksiag(swiat) == []


def test_firma_bez_kompletu_modulow_zostaje_w_starym_programie(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Bez gotowego modułu rdzen tabela z danymi nie ma gdzie trafić, więc zgoda odmawia przed przełączeniem.
    monkeypatch.setattr(gotowosc, "GOTOWE", ())

    with pytest.raises(Odmowa) as blad:
        _sprawdz_i_zatwierdz(swiat)

    assert blad.value.kod == "przeniesienie.modul_niegotowy"
    assert blad.value.komunikat.startswith("Niegotowe moduły: ") and "rdzen" in blad.value.komunikat
    assert not (swiat / "przeniesienie" / "zatwierdzenie.json").exists()
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA


def test_sprawdzenie_z_zajeta_blokada_odmawia_i_nie_rusza_katalogu_pracy(swiat: Path) -> None:
    pracy = swiat / "przeniesienie" / przelaczenie.KATALOG_SPRAWDZENIA
    pracy.mkdir(parents=True)
    (pracy / "zostawione.txt").write_text("x", encoding="utf-8")
    trzyma = zajmij(swiat / "eliczydlo.db", przelaczenie.BLOKADA_SPRAWDZENIA)
    assert trzyma is not None

    with pytest.raises(Odmowa) as blad:
        przelaczenie.sprawdz(_kontekst(swiat), ())
    zwolnij(trzyma)

    assert blad.value.kod == "przeniesienie.praca_w_toku"
    assert (pracy / "zostawione.txt").exists()


def test_sprawdzenie_po_przerwaniu_sprzata_katalog_pracy_bez_zywego_wlasciciela(swiat: Path) -> None:
    pracy = swiat / "przeniesienie" / przelaczenie.KATALOG_SPRAWDZENIA
    pracy.mkdir(parents=True)
    (pracy / "zostawione.txt").write_text("x", encoding="utf-8")

    przelaczenie.sprawdz(_kontekst(swiat), ())

    assert not pracy.exists()


def test_odpowiedz_na_nieistniejaca_sprawe_daje_ostrzezenie_z_jej_nazwa(swiat: Path) -> None:
    raport = przelaczenie.sprawdz(_kontekst(swiat), (WyborSprawy(sprawa="nieistnieje:1", wybor="tak", powod="test"),))

    assert any("nieistnieje:1" in ostrzezenie for ostrzezenie in raport.ostrzezenia)


def test_za_malo_miejsca_odmawia_przed_zmiana_stanu(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    monkeypatch.setattr(przelaczenie.shutil, "disk_usage", lambda _: _Miejsce(free=1))

    with pytest.raises(Odmowa) as blad:
        _wykonaj(swiat, skrot)

    assert blad.value.kod == "przeniesienie.brak_miejsca"
    assert _pliki_ksiag(swiat) == []


class _Miejsce:
    def __init__(self, free: int) -> None:
        self.free = free


def _dopisz_do_starej(stara: Path, sql: str) -> None:
    conn = sqlite3.connect(stara, isolation_level=None)
    try:
        conn.execute(sql)
    finally:
        conn.close()


def _przerwij_w_kroku(monkeypatch: pytest.MonkeyPatch, krok: int, wywolanie: Callable[[], object]) -> None:
    """Wykonuje wywołanie w procesie potomnym, który ginie z kodem `KOD_ZABICIA` przed krokiem `krok`.

    Wyjście przez `os._exit` nie wykonuje sprzątania, więc zostaje stan taki, jaki zostawiłby zabity proces.
    """
    pid = os.fork()
    if pid == 0:
        try:

            def zabij(numer: int) -> None:
                if numer == krok:
                    os._exit(KOD_ZABICIA)

            monkeypatch.setattr(przelaczenie, "_krok", zabij)
            wywolanie()
        finally:
            os._exit(0)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == KOD_ZABICIA


@pytest.mark.skipif(os.name != "posix", reason="Przerwanie w procesie potomnym wymaga fork.")
@pytest.mark.parametrize("krok", range(1, 11))
def test_przerwanie_w_kazdym_kroku_i_powtorzenie_z_tym_samym_id(
    swiat: Path, monkeypatch: pytest.MonkeyPatch, krok: int
) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    stara = swiat / "eliczydlo.db"
    # Skrót obejmuje też `-wal`, bo stary program może mieć w nim zapisy, których plik główny nie pokazuje.
    przed = _skroty_plikow(stara)
    pod = przelaczenie.podglad_wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=skrot))
    potwierdzony = potwierdzenie.skrot(pod)

    _przerwij_w_kroku(
        monkeypatch,
        krok,
        lambda: przelaczenie.wykonaj(
            _kontekst(swiat, potwierdzony=potwierdzony), PolecenieWykonaj(skrot_raportu=skrot)
        ),
    )

    # Po W8 nowa nazwa już istnieje, więc firma jest w nowym programie, a znacznik może jeszcze brakować.
    oczekiwany = StanFirmy.NOWA if krok >= 9 else StanFirmy.STARA
    assert stan_firmy(stara) is oczekiwany
    assert _skroty_plikow(stara) == przed

    if oczekiwany is StanFirmy.NOWA:
        wynik = przelaczenie.wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=skrot))
    else:
        wynik = _wykonaj(swiat, skrot)

    assert wynik.stan_firmy is StanFirmy.NOWA
    assert wynik.powtorzone is (krok >= 9)
    assert _pliki_ksiag(swiat) == ["eliczydlo.ksiegi.sqlite", "eliczydlo.ksiegi.znacznik.json"]
    assert not (swiat / "eliczydlo.ksiegi.robocza").exists()
    assert _skroty_plikow(stara) == przed


def test_wpis_tylko_w_wal_po_przelaczeniu_wywoluje_alarm_z_nazwa_tabeli(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    _wykonaj(swiat, skrot)
    stara = swiat / "eliczydlo.db"
    rozmiar_glownego = stara.stat().st_size
    conn_nowa = sqlite3.connect(sciezka_nowej(stara))
    try:
        assert alarm.zmienione_tabele(conn_nowa, stara) == ()
        # Stary program zapisuje tylko do `-wal`, więc plik główny zostaje taki sam.
        _dopisz_tylko_do_wal(stara, "INSERT INTO kontrahent (id, nazwa) VALUES (3, 'Dopisany starym programem')")
        assert stara.stat().st_size == rozmiar_glownego
        assert alarm.zmienione_tabele(conn_nowa, stara) == ("kontrahent",)
    finally:
        conn_nowa.close()


def _dopisz_tylko_do_wal(stara: Path, sql: str) -> None:
    conn = sqlite3.connect(stara, isolation_level=None)
    try:
        conn.execute("PRAGMA wal_autocheckpoint = 0")
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        conn.execute(sql)
    finally:
        conn.close()


ID_CLI = "0123456789abcdef0123456789abcdef"
ID_STRONY = "fedcba9876543210fedcba9876543210"


def _srodowisko_operacji(katalog: Path) -> Srodowisko:
    return Srodowisko(
        rejestr=REJESTR,
        zegar=ZEGAR,
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: ID_CLI,
        katalog_danych=katalog,
        baza=sciezka_starej,
    )


def _skrot_podgladu_cli(argv: list[str], sr: Srodowisko, capsys: pytest.CaptureFixture[str]) -> str:
    # Podgląd nic nie zmienia, a jego skrót użytkownik przepisuje do `--potwierdzam`.
    capsys.readouterr()
    assert cli.main([*argv, "--json"], sr) == 0
    dane = json.loads(capsys.readouterr().out)
    skrot = dane["skrot"]
    assert isinstance(skrot, str)
    return skrot


def test_sprawdz_z_cli_i_ze_strony_daje_ten_sam_raport(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sr = _srodowisko_operacji(swiat)
    config = swiat / "config.toml"

    capsys.readouterr()
    assert cli.main(["przeniesienie", "sprawdz", "--config", str(config), "--id-polecenia", ID_CLI, "--json"], sr) == 0
    koperta = json.loads(capsys.readouterr().out)
    # Odczyt bez odpowiedzi idzie przez CLI jako wykonany, a nie przez ścieżkę zapisu
    assert koperta["stan"] == "wykonane"
    cli_wynik = koperta["wynik"]

    # Strona woła tę samą operację, więc dane widoku muszą być takie jak w wierszu poleceń.
    strona = wykonaj(
        sr,
        Zlecenie(
            config=config,
            wykonawca=Wykonawca(osoba="Osoba Próbna", wejscie=Wejscie.STRONA),
            op=SPRAWDZ,
            dane=Sprawdz(wybory=(), podglad=False),
            id_polecenia=ID_STRONY,
        ),
    )

    assert strona.stan is StanWykonania.WYKONANE
    assert json.loads(do_json(strona.wynik)) == cli_wynik


@pytest.mark.skipif(os.name != "posix", reason="Przerwanie w procesie potomnym wymaga fork.")
@pytest.mark.parametrize("krok", range(1, 11))
def test_powtorzenie_w_cli_po_przerwaniu_daje_kod_0(
    swiat: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], krok: int
) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    sr = _srodowisko_operacji(swiat)
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)
    argv = [
        "przeniesienie",
        "wykonaj",
        "--config",
        str(swiat / "config.toml"),
        "--skrot-raportu",
        skrot,
        "--id-polecenia",
        ID_CLI,
    ]
    argv_potwierdzony = [*argv, "--potwierdzam", _skrot_podgladu_cli(argv, sr, capsys)]

    _przerwij_w_kroku(monkeypatch, krok, lambda: cli.main(argv_potwierdzony, sr))

    # Po W8 nowa nazwa już istnieje, więc firma jest w nowym programie.
    oczekiwany = StanFirmy.NOWA if krok >= 9 else StanFirmy.STARA
    assert stan_firmy(stara) is oczekiwany
    assert _skroty_plikow(stara) == przed

    # Powtórzenie z tym samym id kończy się kodem 0 i zostawia tylko pliki księg.
    capsys.readouterr()
    assert cli.main(argv_potwierdzony, sr) == 0
    assert _pliki_ksiag(swiat) == ["eliczydlo.ksiegi.sqlite", "eliczydlo.ksiegi.znacznik.json"]
    assert not (swiat / "eliczydlo.ksiegi.robocza").exists()
    assert _skroty_plikow(stara) == przed


def _odmowa_po_budowie(*_: object) -> None:
    raise Odmowa(kod="przeniesienie.test_odmowy", komunikat="Odmowa po budowie.", co_dalej="Nic nie zmienia.")


def test_odmowa_po_budowie_nie_zostawia_katalogu_kopii_ani_pliku_roboczego(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    potwierdzony = _potwierdzony_kontekst(swiat, skrot)
    monkeypatch.setattr(przelaczenie, "_kontrola_po_budowie", _odmowa_po_budowie)

    with pytest.raises(Odmowa):
        przelaczenie.wykonaj(potwierdzony, PolecenieWykonaj(skrot_raportu=skrot))

    katalog = przelaczenie.katalog_przeniesienia(swiat / "eliczydlo.db")
    assert sorted(p.name for p in katalog.iterdir() if p.is_dir()) == []
    assert _pliki_ksiag(swiat) == []


def test_plik_roboczy_z_sidecarami_po_zabitym_procesie_znika_przy_wykonaj(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    koncowki = ("", "-journal", "-wal", "-shm")
    for koncowka in koncowki:
        (swiat / f"eliczydlo.ksiegi.robocza{koncowka}").write_bytes(b"zostawiony")
    monkeypatch.setattr(przelaczenie, "_kontrola_po_budowie", _odmowa_po_budowie)

    with pytest.raises(Odmowa):
        przelaczenie.wykonaj(_potwierdzony_kontekst(swiat, skrot), PolecenieWykonaj(skrot_raportu=skrot))

    assert not any((swiat / f"eliczydlo.ksiegi.robocza{koncowka}").exists() for koncowka in koncowki)
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA


def test_plik_roboczy_po_zabitym_procesie_znika_takze_przy_odmowie_wykonaj(swiat: Path) -> None:
    _sprawdz_i_zatwierdz(swiat)
    (swiat / "eliczydlo.ksiegi.robocza").write_bytes(b"zostawiony")

    with pytest.raises(Odmowa):
        przelaczenie.wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu="zly-skrot"))

    assert not (swiat / "eliczydlo.ksiegi.robocza").exists()
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA
