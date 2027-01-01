"""Budowa nowej bazy: tabele niegotowych modułów, odmowa i przeniesienie częściowe.

Stara baza jest mała, a ładowanie to atrapa, która kopiuje tylko tabelę `kontrahent`.
Wartości oczekiwane są przepisane z opisu kroku FF-6b.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import budowa, zrodlo
from eliczydlo.przeniesienie.budowa import zbuduj
from eliczydlo.przeniesienie.cel import WyborSprawy
from eliczydlo.przeniesienie.ladowanie import WynikLadowania
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar

WZORZEC = """tabela|kolumna|typ
kontrahent|id|INTEGER
kontrahent|nazwa|TEXT
kontrahent|dekret_id|INTEGER
lista_plac|id|INTEGER
lista_plac|kwota|TEXT
migracja|0001_start|
migracja|0267_utc|
"""

LOS = """stara|los|nowa|modul|powod
kontrahent|scala|kontrahent_nowy|rdzen|test
lista_plac|scala|lista_plac_nowa|place|test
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
"""

CONFIG = """[firma]
forma_prawna = "JDG"
"""

ZEGAR = Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc))


def _zaladuj_rdzen(
    z: zrodlo.Zrodlo,
    conn: sqlite3.Connection,
    moduly: tuple[str, ...],
    wybory: tuple[WyborSprawy, ...],
    zegar: Zegar,
) -> WynikLadowania:
    # Atrapa ładowania: przenosi tylko kontrahentów modułu rdzen, bez wyborów i odmów.
    if "rdzen" in moduly:
        conn.execute("CREATE TABLE kontrahent_nowy (id INTEGER PRIMARY KEY, nazwa TEXT)")
        conn.execute(
            "CREATE TABLE przeniesienie_id "
            "(stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER)"
        )
        for wiersz in z.wiersze("kontrahent"):
            conn.execute("INSERT INTO kontrahent_nowy (id, nazwa) VALUES (?, ?)", (wiersz["id"], wiersz["nazwa"]))
            conn.execute(
                "INSERT INTO przeniesienie_id VALUES ('kontrahent', ?, 'kontrahent_nowy', ?)",
                (str(wiersz["id"]), wiersz["id"]),
            )
    return WynikLadowania(sprawy=(), odmowy=(), przyjete=(), ostrzezenia=())


@pytest.fixture
def swiat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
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
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj_rdzen)
    # Migrator ma własny test, a tu tabele nowej bazy tworzy atrapa ładowania.
    monkeypatch.setattr(budowa.baza, "migruj", lambda conn, *, teraz: ())
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    return tmp_path


def _stara(katalog: Path, kontrahent: list[tuple[object, ...]], lista: list[tuple[object, ...]]) -> Path:
    plik = katalog / "stara.db"
    conn = sqlite3.connect(plik)
    try:
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT, dekret_id INTEGER)")
        conn.execute("CREATE TABLE lista_plac (id INTEGER PRIMARY KEY, kwota TEXT)")
        conn.execute("CREATE TABLE schema_migrations (wersja TEXT PRIMARY KEY)")
        conn.executemany("INSERT INTO schema_migrations (wersja) VALUES (?)", [("0001_start",), ("0267_utc",)])
        conn.executemany("INSERT INTO kontrahent (id, nazwa, dekret_id) VALUES (?, ?, ?)", kontrahent)
        conn.executemany("INSERT INTO lista_plac (id, kwota) VALUES (?, ?)", lista)
        conn.commit()
    finally:
        conn.close()
    return plik


def _zbuduj(katalog: Path, moduly: tuple[str, ...], *, czesciowo: bool) -> Raport:
    return zbuduj(
        katalog / "stara.db",
        katalog / "config.toml",
        katalog / "nowa.db",
        moduly,
        (),
        ZEGAR,
        czesciowo=czesciowo,
    )


def test_pusta_tabela_niegotowego_modulu_przechodzi_i_jest_w_pominiete(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=False)

    assert raport.pominiete == ("lista_plac",)
    assert raport.zgodny is True
    assert raport.pelny is True
    assert raport.brakujace_moduly == ()


def test_jeden_wiersz_niegotowego_modulu_przy_czesciowo_false_daje_modul_niegotowy(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[(1, "100.00")])

    with pytest.raises(Odmowa) as info:
        _zbuduj(swiat, ("rdzen",), czesciowo=False)

    assert info.value.kod == "przeniesienie.modul_niegotowy"
    assert "lista_plac" in info.value.komunikat
    assert "place" in info.value.komunikat
    # Odmowa przychodzi przed zapisem, więc nie zostaje plik nowej bazy.
    assert not (swiat / "nowa.db").exists()


def test_jeden_wiersz_niegotowego_modulu_przy_czesciowo_true_daje_pelny_false(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[(1, "100.00")])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert raport.pelny is False
    assert raport.brakujace_moduly == ("place",)
    assert raport.pominiete == ("lista_plac",)
    assert len(raport.ostrzezenia) == 1


def test_niepusty_klucz_niegotowy_przy_czesciowo_false_daje_modul_niegotowy(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", 7)], lista=[])

    with pytest.raises(Odmowa) as info:
        _zbuduj(swiat, ("rdzen",), czesciowo=False)

    assert info.value.kod == "przeniesienie.modul_niegotowy"
    assert "kontrahent.dekret_id" in info.value.komunikat
    assert "liczba wierszy 1" in info.value.komunikat


def test_niepusty_klucz_niegotowy_przy_czesciowo_true_daje_pelny_false(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", 7)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=True)

    assert raport.pelny is False
    assert raport.pominiete == ("lista_plac",)
    assert any("kontrahent.dekret_id" in o for o in raport.ostrzezenia)


def test_pusty_klucz_niegotowy_przechodzi_i_firma_jest_pelna(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=False)

    assert raport.pelny is True
    assert raport.ostrzezenia == ()


def test_istniejaca_nowa_baza_to_blad_programu(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])
    (swiat / "nowa.db").write_bytes(b"")

    with pytest.raises(ValueError, match="już istnieje"):
        _zbuduj(swiat, ("rdzen",), czesciowo=False)


def test_prog_reguly_zakupu_z_losem_znika_jest_w_pominiete(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])
    (swiat / "config.toml").write_text(CONFIG + "\n[kpir]\nprog_reguly_zakupu = 3\n", encoding="utf-8")

    raport = _zbuduj(swiat, ("rdzen",), czesciowo=False)

    assert raport.pominiete == ("lista_plac", "kpir.prog_reguly_zakupu")


SKROT_NAZWY = ("kontrahent", "dziennik_zdarzen", "kopia_zapasowa", "kolejka_zadan", "ksef_stan_pobierania")
ZDARZENIOWE = ("dziennik_zdarzen", "kopia_zapasowa", "kolejka_zadan", "ksef_stan_pobierania")


def _skrot_bazy(plik: Path, kontrahent: str, zdarzenia: tuple[str, ...]) -> str:
    conn = sqlite3.connect(plik)
    try:
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT)")
        conn.execute("INSERT INTO kontrahent (id, nazwa) VALUES (1, ?)", (kontrahent,))
        for tabela in ZDARZENIOWE:
            conn.execute(f"CREATE TABLE {tabela} (id INTEGER PRIMARY KEY, opis TEXT)")
            conn.executemany(f"INSERT INTO {tabela} (opis) VALUES (?)", [(z,) for z in zdarzenia])
        conn.commit()
        return budowa._skrot(zrodlo.Zrodlo(polaczenie=conn, konfiguracja={}), SKROT_NAZWY, ())
    finally:
        conn.close()


def test_skrot_pomija_dziennik_kopie_kolejke_i_stan_ksef(tmp_path: Path) -> None:
    """Wpisy w dzienniku, kopiach, kolejce i stanie KSeF nie zmieniają skrótu, a zmiana kontrahenta już tak."""
    bez_zdarzen = _skrot_bazy(tmp_path / "a.db", "Anna", ())
    ze_zdarzeniami = _skrot_bazy(tmp_path / "b.db", "Anna", ("wpis", "wpis"))
    inny_kontrahent = _skrot_bazy(tmp_path / "c.db", "Beata", ())

    assert ze_zdarzeniami == bez_zdarzen
    assert inny_kontrahent != bez_zdarzen


def _skrot_konfiguracji(konfiguracja: dict[str, object]) -> str:
    conn = sqlite3.connect(":memory:")
    try:
        return budowa._skrot(zrodlo.Zrodlo(polaczenie=conn, konfiguracja=konfiguracja), (), ())
    finally:
        conn.close()


def _konfiguracja(baza: str, katalog_sekretow: str, forma: str) -> dict[str, object]:
    return {
        "firma": {"forma_prawna": forma},
        "sciezki": {"baza_danych": baza},
        "sekrety": {"katalog": katalog_sekretow},
    }


def test_skrot_nie_zmienia_sie_gdy_zmieni_sie_sciezka_na_komputerze() -> None:
    przed = _skrot_konfiguracji(_konfiguracja("eliczydlo.db", "/srv/sekrety", "JDG"))
    po = _skrot_konfiguracji(_konfiguracja("D:/dane/eliczydlo.db", "C:/sekrety", "JDG"))

    assert po == przed


def test_skrot_zmienia_sie_gdy_zmieni_sie_klucz_firmowy() -> None:
    przed = _skrot_konfiguracji(_konfiguracja("eliczydlo.db", "/srv/sekrety", "JDG"))
    po = _skrot_konfiguracji(_konfiguracja("eliczydlo.db", "/srv/sekrety", "SPOLKA"))

    assert po != przed


def test_raport_nie_zmienia_skrotu_gdy_inna_sciezka_bazy_na_komputerze(swiat: Path) -> None:
    _stara(swiat, kontrahent=[(1, "Anna", None)], lista=[])
    drugi_config = swiat / "config-drugi.toml"
    drugi_config.write_text(CONFIG + '\n[sciezki]\nbaza_danych = "inne/eliczydlo.db"\n', encoding="utf-8")

    pierwszy = zbuduj(
        swiat / "stara.db", swiat / "config.toml", swiat / "nowa-1.db", ("rdzen",), (), ZEGAR, czesciowo=False
    )
    drugi = zbuduj(swiat / "stara.db", drugi_config, swiat / "nowa-2.db", ("rdzen",), (), ZEGAR, czesciowo=False)

    assert drugi.skrot == pierwszy.skrot
