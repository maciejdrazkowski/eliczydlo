"""Testy `uslugi.backup` — brama warstwy usług nad
`core.backup`, dla widoku „Centrum systemu > Backup"
.

Zero prawdziwego rclone (reguła 4 zadania): `wyslij` jest testowana
przez podmianę `core.backup.wyslij_do_celow` atrapą (`monkeypatch`);
`stan_kopii` dostaje atrapę `sprawdz_crypt` wprost jako parametr — ten
sam wzorzec wstrzykiwania co `zapytaj_system` w
`uslugi.harmonogram.stan_automatu`."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import time
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import BackupError
from eliczydlo.core import backup as core_backup
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.uslugi import aktualizacje as uslugi_aktualizacje
from eliczydlo.uslugi import backup as uslugi_backup
from tests.conftest import NIP_TESTOWY, oznacz_podmiot


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                "baza_danych": "dane/eliczydlo.db",
            },
            "backup": {
                "zrzuty_katalog_lokalny": "dane/backup",
                "rclone_exe": "rclone",
                "rclone_remote_crypt": "gdrive-crypt",
                "cele": [
                    {
                        "nazwa": "google-drive",
                        "typ": "cloud",
                        "sciezka": "gdrive-crypt:",
                        "szyfrowanie_wymagane": True,
                        "aktywny": True,
                    }
                ],
            },
        },
    )


@pytest.fixture
def cfg_bez_celow(tmp_path: Path) -> Konfiguracja:
    """Backup skonfigurowany bez żadnego celu chmurowego — `stan_kopii`
    nie ma wtedy żadnego powodu pytać o gotowość crypt."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                "baza_danych": "dane/eliczydlo.db",
            },
            "backup": {"zrzuty_katalog_lokalny": "dane/backup", "cele": []},
        },
    )


@pytest.fixture
def cfg_bez_backupu(tmp_path: Path) -> Konfiguracja:
    """Cała sekcja `[backup]` NIEOBECNA w config.toml — stan świeżej
    instalacji (`[backup].zrzuty_katalog_lokalny` nie ma wartości
    domyślnej, w odróżnieniu od `cele` w `cfg_bez_celow` wyżej — patrz
    `BackupError` z kodem `backup.konfiguracja`), NIE sztuczna sytuacja
    testowa. `sciezki.baza_danych` wskazuje ten sam plik co fixture
    `cfg` (dzielą `tmp_path`), więc fixture `conn` (zbudowana na `cfg`)
    pasuje też do testów wołanych z tym cfg."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                "baza_danych": "dane/eliczydlo.db",
            },
        },
    )


@pytest.fixture
def conn(cfg: Konfiguracja):
    sciezka = cfg.sciezka("baza_danych")
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    polaczenie = db.polacz(sciezka)
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def kontekst() -> Kontekst:
    return Kontekst.nowy(NIP_TESTOWY, "test", reason="test uslugi.backup")


def _wpisy_dziennika(conn: sqlite3.Connection, operacja: str) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id", (operacja,)
    ).fetchall()


# --- lista_zrzutow / stan_kopii (odczyt) -----------------------------------


def test_lista_zrzutow_pusty_katalog_daje_pusta_krotke(cfg: Konfiguracja):
    assert uslugi_backup.lista_zrzutow(cfg) == ()


def test_lista_zrzutow_bez_sekcji_backup_rzuca_nazwana_odmowe(
    cfg_bez_backupu: Konfiguracja,
):
    """`lista_zrzutow` (przez `core_backup.katalog_zrzutow_
    lokalny`) rzuca `BackupError` nazwaną, nie goły
    `KeyError('backup')` — `gui.screens.centrum_backup._blad` łapie ten
    konkretny typ i pokazuje stan 9 zamiast okna błędu."""
    with pytest.raises(BackupError, match="zrzuty_katalog_lokalny"):
        uslugi_backup.lista_zrzutow(cfg_bez_backupu)


def test_stan_kopii_bez_sekcji_backup_rzuca_ta_sama_odmowe(
    cfg_bez_backupu: Konfiguracja, conn: sqlite3.Connection
):
    """`stan_kopii` woła `lista_zrzutow` bez owijania w nic innego — ta
    sama nazwana odmowa dociera aż do ekranu, nie ginie po drodze jako
    coś ogólniejszego."""
    with pytest.raises(BackupError):
        uslugi_backup.stan_kopii(cfg_bez_backupu, conn)


def test_lista_zrzutow_liczy_prawdziwy_sha256_i_rozmiar(cfg: Konfiguracja):
    katalog = cfg.katalog_glowny / "dane" / "backup"
    katalog.mkdir(parents=True)
    tresc = b"tresc-testowego-zrzutu-bazy"
    (katalog / "eliczydlo-20260101T000000Z.db").write_bytes(tresc)

    zrzuty = uslugi_backup.lista_zrzutow(cfg)

    assert len(zrzuty) == 1
    zrzut = zrzuty[0]
    assert zrzut.nazwa_pliku == "eliczydlo-20260101T000000Z.db"
    assert zrzut.sha256 == hashlib.sha256(tresc).hexdigest()
    assert str(len(tresc)) in zrzut.rozmiar_tekst or "B" in zrzut.rozmiar_tekst
    assert zrzut.wyslany_do == ()


def test_lista_zrzutow_najnowszy_pierwszy(cfg: Konfiguracja):
    katalog = cfg.katalog_glowny / "dane" / "backup"
    katalog.mkdir(parents=True)
    (katalog / "eliczydlo-20260101T000000Z.db").write_bytes(b"stary")
    (katalog / "eliczydlo-20260815T120000Z.db").write_bytes(b"nowy")

    zrzuty = uslugi_backup.lista_zrzutow(cfg)

    assert [z.nazwa_pliku for z in zrzuty] == [
        "eliczydlo-20260815T120000Z.db",
        "eliczydlo-20260101T000000Z.db",
    ]


def test_lista_zrzutow_nie_liczy_skrotu_od_nowa(
    cfg: Konfiguracja, monkeypatch: pytest.MonkeyPatch
):
    """SHA-256 zrzutu (dziesiątki MB) nie jest liczony przy każdym listowaniu, a zmiana pliku go odwieża.

    Stary kod liczył skrót wszystkich zrzutów przy każdym `lista_zrzutow`, więc dwa listowania trzech zrzutów to 6
    wywołań `_sha256_pliku`. Oczekiwane: 3 po dwóch listowaniach, 4 po dopisaniu bajtu do jednego pliku i trzecim
    listowaniu, a skrót tego pliku jest inny niż przed zmianą.
    """
    katalog = cfg.katalog_glowny / "dane" / "backup"
    katalog.mkdir(parents=True)
    nazwy = (
        "eliczydlo-20260101T000000Z.db",
        "eliczydlo-20260102T000000Z.db",
        "eliczydlo-20260103T000000Z.db",
    )
    for nazwa in nazwy:
        (katalog / nazwa).write_bytes(b"tresc-" + nazwa.encode())

    wywolania: list[Path] = []
    prawdziwy_skrot = uslugi_backup._sha256_pliku

    def _licznik(sciezka: Path) -> str:
        wywolania.append(sciezka)
        return prawdziwy_skrot(sciezka)

    monkeypatch.setattr(uslugi_backup, "_sha256_pliku", _licznik)

    pierwsze = uslugi_backup.lista_zrzutow(cfg)
    uslugi_backup.lista_zrzutow(cfg)
    assert len(wywolania) == 3

    zmieniony = katalog / nazwy[1]
    with zmieniony.open("ab") as plik:
        plik.write(b"x")
    trzecie = uslugi_backup.lista_zrzutow(cfg)

    assert len(wywolania) == 4
    sha_przed = next(z.sha256 for z in pierwsze if z.nazwa_pliku == zmieniony.name)
    sha_po = next(z.sha256 for z in trzecie if z.nazwa_pliku == zmieniony.name)
    assert sha_po != sha_przed
    assert sha_po == hashlib.sha256(zmieniony.read_bytes()).hexdigest()


def test_stan_kopii_bez_celow_wymagajacych_szyfrowania_nie_pyta_o_crypt(
    cfg_bez_celow: Konfiguracja, conn: sqlite3.Connection
):
    """Dowód, że `sprawdz_crypt` jest wołane wyłącznie wtedy, gdy jest
    czego pilnować — atrapa, która rzuca, jeśli w ogóle ją wywołać."""

    def _nigdy_nie_wolaj(_cfg: Konfiguracja) -> str:
        raise AssertionError("sprawdz_crypt nie powinno być wołane bez celów")

    stan = uslugi_backup.stan_kopii(cfg_bez_celow, conn, sprawdz_crypt=_nigdy_nie_wolaj)

    assert stan.crypt_gotowy is True
    assert stan.powod_blokady_wysylki == ""
    assert stan.cele == ()


def test_stan_kopii_crypt_gotowy(cfg: Konfiguracja, conn: sqlite3.Connection):
    stan = uslugi_backup.stan_kopii(cfg, conn, sprawdz_crypt=lambda _cfg: "")

    assert stan.crypt_gotowy is True
    assert stan.powod_blokady_wysylki == ""
    assert len(stan.cele) == 1
    assert stan.cele[0].nazwa == "google-drive"


def test_stan_kopii_crypt_niegotowy_niesie_powod(cfg: Konfiguracja, conn: sqlite3.Connection):
    powod = "Remote rclone 'gdrive-crypt' (typ crypt) nie jest skonfigurowany"
    stan = uslugi_backup.stan_kopii(cfg, conn, sprawdz_crypt=lambda _cfg: powod)

    assert stan.crypt_gotowy is False
    assert stan.powod_blokady_wysylki == powod


def test_stan_kopii_ostatnie_odtworzenie_puste_gdy_nigdy(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    stan = uslugi_backup.stan_kopii(cfg, conn, sprawdz_crypt=lambda _cfg: "")
    assert stan.ostatnie_odtworzenie == ""


def test_stan_kopii_ostatnie_odtworzenie_ignoruje_proby_nieudane(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Wpis `.nieudana` NIE jest udanym odtworzeniem — kafel „Ostatnie
    pełne odtworzenie" nie wolno mu podstawić."""
    conn.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja) VALUES "
        "('backup_testuj_odtworzenie.nieudana', 'backup')"
    )
    conn.commit()

    stan = uslugi_backup.stan_kopii(cfg, conn, sprawdz_crypt=lambda _cfg: "")
    assert stan.ostatnie_odtworzenie == ""


def test_stan_kopii_ostatnie_odtworzenie_ignoruje_wpis_bez_sufiksu_ale_nieudany(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Dziennik jest append-only: wpis zapisany BUGIEM sprzed poprawki
    `testuj_odtworzenie` (szedł gałęzią sukcesu mimo `wynik.udane is
    False`) niesie operację BEZ sufiksu `.nieudana`, ale prawdziwy wynik
    ("udane": false) w `dane_po`. Nie da się takiego wpisu przepisać —
    `_ostatnie_udane_odtworzenie` musi go rozpoznać i odrzucić mimo
    pasującej nazwy operacji."""
    conn.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja, dane_po) VALUES "
        "('backup_testuj_odtworzenie', 'backup', "
        "'{\"sciezka_zrzutu\": \"x.db\", \"udane\": false, \"integralnosc\": \"zle\"}')"
    )
    conn.commit()

    stan = uslugi_backup.stan_kopii(cfg, conn, sprawdz_crypt=lambda _cfg: "")
    assert stan.ostatnie_odtworzenie == ""


# --- zrob_kopie (mutacja) ---------------------------------------------------


def test_zrob_kopie_tworzy_plik_i_wpis_w_dzienniku(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    zrzut = uslugi_backup.zrob_kopie(cfg, conn, kontekst=kontekst)

    sciezka = cfg.katalog_glowny / "dane" / "backup" / zrzut.nazwa_pliku
    assert sciezka.is_file()
    assert zrzut.sha256 == hashlib.sha256(sciezka.read_bytes()).hexdigest()

    wpisy = _wpisy_dziennika(conn, "backup_zrzut")
    assert len(wpisy) == 1
    assert wpisy[0]["command_id"] == kontekst.command_id
    assert wpisy[0]["source"] == "test"


def test_zrob_kopie_odmawia_bez_zgodnego_podmiotu(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    inny = Kontekst.nowy("0000000000", "test")
    with pytest.raises(Exception):
        uslugi_backup.zrob_kopie(cfg, conn, kontekst=inny)


def test_kopia_przed_aktualizacja_zapisuje_wersje_mimo_bledu_retencji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    monkeypatch: pytest.MonkeyPatch,
):
    """Kopia przed aktualizacją ma wpis `aktualizacja_kopia` także wtedy, gdy retencja rzuca `BackupError`.

    Stary kod zapisywał wpis dopiero po `zrob_kopie`, a ta kończyła się retencją, więc wyjątek omijał wpis i po
    aktualizacji nie widać, która kopia zabezpieczała którą wersję. Oczekiwane: `BackupError` i jeden wpis
    z `wersja_docelowa` "v0.3.0". Dziś: wpisu nie ma.
    """

    def _retencja_rzuca(*_args, **_kwargs):
        raise BackupError("Nie udało się usunąć zrzutu", kod="backup.odmowa_kasowania")

    monkeypatch.setattr(uslugi_backup, "zastosuj_retencje", _retencja_rzuca)

    with pytest.raises(BackupError):
        uslugi_aktualizacje.kopia_przed_aktualizacja(cfg, conn, kontekst=kontekst, wersja_docelowa="v0.3.0")

    wpisy = _wpisy_dziennika(conn, "aktualizacja_kopia")
    assert len(wpisy) == 1
    assert json.loads(wpisy[0]["dane_po"])["wersja_docelowa"] == "v0.3.0"


# --- sprawdz_integralnosc (mutacja: dziennik) -------------------------------


def test_sprawdz_integralnosc_zdrowej_bazy_daje_ok_i_zapisuje_dziennik(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    wynik = uslugi_backup.sprawdz_integralnosc(cfg, conn, kontekst=kontekst)

    assert wynik == "ok"
    wpisy = _wpisy_dziennika(conn, "backup_sprawdz_integralnosc")
    assert len(wpisy) == 1
    assert '"ok"' in (wpisy[0]["dane_po"] or "")


# --- testuj_odtworzenie (mutacja: katalog + dziennik) -----------------------


def test_sprawdz_integralnosc_zwraca_wszystkie_usterki(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """Każda usterka idzie do wyniku, a nie tylko pierwszy wiersz `PRAGMA integrity_check`.

    Tabela z CHECK i dwiema wstawionymi złamanymi wierszami (przy wyłączonych ograniczeniach) daje dwie linie o CHECK.
    Stary kod brał `fetchone()`, więc wynik miał jedną linię. Oczekiwane: dokładnie dwie linie, obie o CHECK constraint.
    """
    conn.execute("CREATE TABLE t(x INTEGER CHECK(x > 0))")
    conn.execute("PRAGMA ignore_check_constraints = 1")
    conn.execute("INSERT INTO t(x) VALUES (-1)")
    conn.execute("INSERT INTO t(x) VALUES (-2)")
    conn.execute("PRAGMA ignore_check_constraints = 0")

    wynik = uslugi_backup.sprawdz_integralnosc(cfg, conn, kontekst=kontekst)

    linie = wynik.splitlines()
    assert len(linie) == 2
    assert all("CHECK constraint" in linia for linia in linie)


class _PolaczenieZBlednaKontrola(sqlite3.Connection):
    """Połączenie, w którym kontrola integralności rzuca błąd SQLite zamiast zwrócić listę usterek."""

    def execute(self, sql, *args, **kwargs):
        if sql.startswith("PRAGMA integrity_check"):
            raise sqlite3.DatabaseError("database disk image is malformed")
        return super().execute(sql, *args, **kwargs)


def test_sprawdz_integralnosc_blad_sqlite_idzie_do_opisu_i_dziennika(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """SQLite może nie zwrócić listy usterek, tylko rzucić `DatabaseError` (np. przy uszkodzonym schemacie). Wtedy
    treść błędu idzie do wyniku jako usterka, z instrukcją odtworzenia, i zostaje w dzienniku.

    Stary kod nie łapał `DatabaseError`: wyjątek wychodził z usługi bez opisu i bez wpisu w dzienniku. Oczekiwane:
    `sprawdz_integralnosc` zwraca tekst błędu, `opis_integralnosci` mówi „Nie zapisuj dalej”, a dziennik ma wpis
    z `dane_po.wynik` = `blad`. Dziś: wyjątek bez wpisu.
    """
    sciezka = conn.execute("PRAGMA database_list").fetchone()[2]
    conn.close()
    polaczenie = sqlite3.connect(sciezka, factory=_PolaczenieZBlednaKontrola)
    try:
        wynik = uslugi_backup.sprawdz_integralnosc(cfg, polaczenie, kontekst=kontekst)
        wpisy = polaczenie.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'backup_sprawdz_integralnosc'"
        ).fetchall()
    finally:
        polaczenie.close()

    assert "malformed" in wynik
    assert "Nie zapisuj dalej" in uslugi_backup.opis_integralnosci(wynik)
    assert len(wpisy) == 1
    assert json.loads(wpisy[0][0])["wynik"] == "blad"


def test_sprawdz_integralnosc_zwraca_pelna_liste_ponad_1000_usterek(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """Lista usterek idzie cała, także gdy jest więcej niż 1000 wierszy. Domyślny limit SQLite to 100, a poprzedni
    kod ograniczał listę do 1000 i tylko to sygnalizował.

    Wstawiam 1100 wierszy łamiących CHECK. Oczekiwane: dokładnie 1100 linii usterek i brak informacji o obcięciu.
    Stary kod (limit 1000) dawał 1000 linii i linię „ucięta”, więc ten test na nim pada.
    """
    conn.execute("CREATE TABLE t(x INTEGER CHECK(x > 0))")
    conn.execute("PRAGMA ignore_check_constraints = 1")
    conn.executemany("INSERT INTO t(x) VALUES (?)", [(-1,)] * 1100)
    conn.execute("PRAGMA ignore_check_constraints = 0")

    wynik = uslugi_backup.sprawdz_integralnosc(cfg, conn, kontekst=kontekst)

    linie = wynik.splitlines()
    assert sum("CHECK constraint" in linia for linia in linie) == 1100
    assert not any("ucięta" in linia for linia in linie)


def test_sprawdz_integralnosc_atrapa_ponad_limit_mowi_o_obcieciu(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, monkeypatch
):
    """Gdy usterek jest więcej niż limit, opis mówi, że lista jest ucięta, zamiast udawać, że to wszystko.

    Atrapa: limit podstawiony na 3, a w tabeli 5 wierszy łamiących CHECK. Oczekiwane: 3 linie usterek i linia
    z informacją o obcięciu. Ten test sprawdza samą gałąź komunikatu, więc przechodzi i na starym kodzie.
    """
    monkeypatch.setattr(uslugi_backup, "_LIMIT_USTEREK", 3)
    conn.execute("CREATE TABLE t(x INTEGER CHECK(x > 0))")
    conn.execute("PRAGMA ignore_check_constraints = 1")
    conn.executemany("INSERT INTO t(x) VALUES (?)", [(-1,)] * 5)
    conn.execute("PRAGMA ignore_check_constraints = 0")

    wynik = uslugi_backup.sprawdz_integralnosc(cfg, conn, kontekst=kontekst)

    linie = wynik.splitlines()
    assert sum("CHECK constraint" in linia for linia in linie) == 3
    assert any("ucięta" in linia for linia in linie)


def test_opis_integralnosci_rozroznia_zdrowa_i_uszkodzona_baze():
    """Zdrowa baza dostaje zdanie o zdrowiu, uszkodzona listę usterek i instrukcję odtworzenia.

    Stary kod nie znał opisu, więc o uszkodzeniu komunikat był surowym tekstem SQLite bez instrukcji. Oczekiwane:
    w opisie wszystkie usterki i zdanie "nie zapisuj dalej, odtwórz z kopii sprzed uszkodzenia".
    """
    assert "zdrow" in uslugi_backup.opis_integralnosci("ok").lower()

    opis = uslugi_backup.opis_integralnosci("row 12 missing from index\nCHECK constraint failed in t")

    assert "row 12 missing from index" in opis
    assert "CHECK constraint failed in t" in opis
    assert "Nie zapisuj dalej, odtwórz z kopii sprzed uszkodzenia." in opis


def test_testuj_odtworzenie_sukces_zapisuje_dziennik_i_widoczny_w_stan_kopii(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, tmp_path: Path
):
    katalog_probny = tmp_path / "probny"

    wynik = uslugi_backup.testuj_odtworzenie(cfg, conn, katalog_probny, kontekst=kontekst)

    assert wynik.udane is True
    wpisy = _wpisy_dziennika(conn, "backup_testuj_odtworzenie")
    assert len(wpisy) == 1
    assert _wpisy_dziennika(conn, "backup_testuj_odtworzenie.nieudana") == []

    stan = uslugi_backup.stan_kopii(cfg, conn, sprawdz_crypt=lambda _cfg: "")
    assert stan.ostatnie_odtworzenie != ""


def test_testuj_odtworzenie_porazka_zapisuje_nieudana_i_rzuca(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, tmp_path: Path
):
    """Katalog próbny NIEPUSTY — `core.backup.probne_odtworzenie` odmawia
    (`BackupError`, patrz `core/backup.py`). Ślad musi zostać, mimo że
    operacja się nie powiodła (kontrakt: „wpis do dziennika (także przy
    niepowodzeniu)")."""
    katalog_probny = tmp_path / "zajety"
    katalog_probny.mkdir()
    (katalog_probny / "cos.txt").write_bytes(b"nie kasuj")

    with pytest.raises(BackupError, match="nie jest pusty"):
        uslugi_backup.testuj_odtworzenie(cfg, conn, katalog_probny, kontekst=kontekst)

    wpisy = _wpisy_dziennika(conn, "backup_testuj_odtworzenie.nieudana")
    assert len(wpisy) == 1
    # porządki T0: w dzienniku kod przyczyny (`nazwa_bledu`), nie nazwa klasy
    assert "backup.katalog_probny_niepusty" in (wpisy[0]["dane_po"] or "")
    assert _wpisy_dziennika(conn, "backup_testuj_odtworzenie") == []
    # Katalog zajęty nie został naruszony przez próbę.
    assert (katalog_probny / "cos.txt").read_bytes() == b"nie kasuj"


def test_testuj_odtworzenie_wynik_nieudany_bez_wyjatku_zapisuje_nieudana(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """`core.backup.probne_odtworzenie` CELOWO nie rzuca dla zrzutu
    uszkodzonego (patrz jego docstring: „ma się kończyć raportem, a nie
    wywróceniem programu") — zwraca `WynikProbnegoOdtworzenia` z
    `udane=False`, BEZ wyjątku. To jest droga, którą `testuj_odtworzenie`
    kiedyś mylił z sukcesem: wpis lądował bez sufiksu `.nieudana`, więc
    `_ostatnie_udane_odtworzenie` (i kafel „Ostatnie udane odtworzenie"
    na ekranie) pokazywał nieudaną próbę jako udaną.

    `testuj_odtworzenie` sam robi swój zrzut (`core_backup.zrob_snapshot`
    wewnątrz), więc nie da się podsunąć mu z góry uszkodzonego pliku —
    podmieniamy `zrob_snapshot`, żeby zrobił PRAWDZIWY zrzut i dopiero
    go uciął w pół (dokładnie jak `test_uszkodzony_zrzut_nie_przechodzi_
    sprawdzenia` w `test_core_backup_odtworzenie.py`: SQLite nie liczy
    sum kontrolnych stron, więc tylko ucięcie, nie przestawienie bajtów,
    bije naprawdę). `core.backup.probne_odtworzenie` sam NIE jest
    podmieniony — wynik `udane=False` jest tu prawdziwym wynikiem
    prawdziwej funkcji na prawdziwie uszkodzonym pliku, nie atrapą."""

    oryginalny_zrob_snapshot = core_backup.zrob_snapshot

    def _zrzut_ale_uciety(cfg_arg: Konfiguracja) -> Path:
        sciezka = oryginalny_zrob_snapshot(cfg_arg)
        bajty = sciezka.read_bytes()
        sciezka.write_bytes(bajty[: len(bajty) // 2])
        return sciezka

    monkeypatch.setattr(core_backup, "zrob_snapshot", _zrzut_ale_uciety)

    katalog_probny = tmp_path / "probny"

    wynik = uslugi_backup.testuj_odtworzenie(cfg, conn, katalog_probny, kontekst=kontekst)

    assert wynik.udane is False

    assert _wpisy_dziennika(conn, "backup_testuj_odtworzenie") == []
    wpisy_nieudane = _wpisy_dziennika(conn, "backup_testuj_odtworzenie.nieudana")
    assert len(wpisy_nieudane) == 1
    dane_po = wpisy_nieudane[0]["dane_po"] or ""
    assert '"udane": false' in dane_po

    stan = uslugi_backup.stan_kopii(cfg, conn, sprawdz_crypt=lambda _cfg: "")
    assert stan.ostatnie_odtworzenie == ""


# --- wyslij (mutacja: cele zdalne + dziennik; ZERO prawdziwego rclone) -----


def test_wyslij_sukces_zapisuje_dziennik(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    zrzut = tmp_path / "eliczydlo-20260101T000000Z.db"
    zrzut.write_bytes(b"atrapa-zrzutu")

    wywolania: list[Path] = []

    def _atrapa_wyslij_do_celow(cfg_arg: Konfiguracja, zrzut_arg: Path, katalog_eksportu=None):
        wywolania.append(zrzut_arg)
        return [f"gdrive-crypt:db/{zrzut_arg.name}"]

    monkeypatch.setattr(core_backup, "wyslij_do_celow", _atrapa_wyslij_do_celow)

    wynik = uslugi_backup.wyslij(cfg, conn, zrzut, kontekst=kontekst)

    assert wynik == (f"gdrive-crypt:db/{zrzut.name}",)
    assert wywolania == [zrzut]
    wpisy = _wpisy_dziennika(conn, "backup_wyslij")
    assert len(wpisy) == 1
    assert _wpisy_dziennika(conn, "backup_wyslij.nieudana") == []


def test_wyslij_przerwany_zapisuje_rozpoczecie_przed_wysylka(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Proces ginie w trakcie wysyłki (tu `KeyboardInterrupt` zamiast odpowiedzi rclone). Dziennik ma pokazać, że
    wysyłka się zaczął: wpis `backup_wyslij_rozpoczeta` z nazwą zrzutu zapisany przed wysłaniem, a sukcesu
    (`backup_wyslij`) nie ma. Przed poprawką dziennik nie miał żadnego wpisu."""
    zrzut = tmp_path / "eliczydlo-20260101T000000Z.db"
    zrzut.write_bytes(b"atrapa-zrzutu")

    def _przerwane(cfg_arg: Konfiguracja, zrzut_arg: Path, katalog_eksportu=None):
        raise KeyboardInterrupt

    monkeypatch.setattr(core_backup, "wyslij_do_celow", _przerwane)

    with pytest.raises(KeyboardInterrupt):
        uslugi_backup.wyslij(cfg, conn, zrzut, kontekst=kontekst)

    rozpoczete = _wpisy_dziennika(conn, "backup_wyslij_rozpoczeta")
    assert len(rozpoczete) == 1
    assert json.loads(rozpoczete[0]["dane_po"])["zrzut"] == zrzut.name
    assert _wpisy_dziennika(conn, "backup_wyslij") == []


def test_wyslij_porazka_zapisuje_nieudana_i_rzuca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    zrzut = tmp_path / "eliczydlo-20260101T000000Z.db"
    zrzut.write_bytes(b"atrapa-zrzutu")

    def _atrapa_awaria(cfg_arg: Konfiguracja, zrzut_arg: Path, katalog_eksportu=None):
        raise BackupError("rclone check wykrył niezgodność")

    monkeypatch.setattr(core_backup, "wyslij_do_celow", _atrapa_awaria)

    with pytest.raises(BackupError, match="niezgodność"):
        uslugi_backup.wyslij(cfg, conn, zrzut, kontekst=kontekst)

    wpisy = _wpisy_dziennika(conn, "backup_wyslij.nieudana")
    assert len(wpisy) == 1
    assert "BackupError" in (wpisy[0]["dane_po"] or "")
    assert _wpisy_dziennika(conn, "backup_wyslij") == []


def test_wyslij_bez_aktywnego_celu_odmawia_przed_rclone(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Cel z `aktywny = false` (taki zostawia szablon nowego podmiotu) nie jest celem.
    Wysyłka odmawia przed `core.backup.wyslij_do_celow`, bo pusta lista z niego
    byłaby przyjęta jako udana kopia. Próba zostaje w dzienniku jako nieudana."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = False
    zrzut = tmp_path / "eliczydlo-20260101T000000Z.db"
    zrzut.write_bytes(b"atrapa-zrzutu")

    wywolania: list[Path] = []

    def _atrapa_wyslij_do_celow(cfg_arg: Konfiguracja, zrzut_arg: Path, katalog_eksportu=None):
        wywolania.append(zrzut_arg)
        return []

    monkeypatch.setattr(core_backup, "wyslij_do_celow", _atrapa_wyslij_do_celow)

    with pytest.raises(BackupError) as blad:
        uslugi_backup.wyslij(cfg, conn, zrzut, kontekst=kontekst)

    assert blad.value.kod == "backup.brak_aktywnego_celu"
    assert wywolania == []
    assert _wpisy_dziennika(conn, "backup_wyslij") == []
    assert len(_wpisy_dziennika(conn, "backup_wyslij.nieudana")) == 1


def test_stan_kopii_pokazuje_cele_wyslanego_zrzutu(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, monkeypatch
):
    """Kolumna „Wysłano do” bierze cele z wpisu `backup_wyslij` w dzienniku. Atrapa
    zwraca jeden cel dla zrzutu wysłanego, więc oczekiwana krotka ma jeden element;
    zrzut niewysłany zostaje pustą krotką. Bez poprawki obie krotki były puste."""
    katalog = cfg.katalog_glowny / "dane" / "backup"
    katalog.mkdir(parents=True)
    wyslany = katalog / "eliczydlo-20260101T000000Z.db"
    wyslany.write_bytes(b"zrzut-wyslany")
    (katalog / "eliczydlo-20260102T000000Z.db").write_bytes(b"zrzut-niewyslany")

    def _atrapa_wyslij_do_celow(cfg_arg: Konfiguracja, zrzut_arg: Path, katalog_eksportu=None):
        return [f"gdrive-crypt:db/{zrzut_arg.name}"]

    monkeypatch.setattr(core_backup, "wyslij_do_celow", _atrapa_wyslij_do_celow)
    uslugi_backup.wyslij(cfg, conn, wyslany, kontekst=kontekst)

    stan = uslugi_backup.stan_kopii(cfg, conn, sprawdz_crypt=lambda _cfg: "")

    assert {z.nazwa_pliku: z.wyslany_do for z in stan.zrzuty} == {
        "eliczydlo-20260101T000000Z.db": ("gdrive-crypt:db/eliczydlo-20260101T000000Z.db",),
        "eliczydlo-20260102T000000Z.db": (),
    }


# --- testuj_odtworzenie bez katalogu (C159#5): kopia z danymi firmy nie zostaje na dysku ---


def _baza_probnych(cfg: Konfiguracja) -> Path:
    baza = cfg.katalog_glowny / "dane" / "probne-odtworzenie"
    baza.mkdir(parents=True, exist_ok=True)
    return baza


def test_testuj_odtworzenie_sprzata_stare_katalogi_probne(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """Katalog `sprawdzenie-*` starszy niż godzina to pozostałość po przerwanej próbie, której nikt nie skasuje.

    Stary kod nie sprzątał nic, więc `sprawdzenie-stare` zostawał na dysku z kopią firmy. Oczekiwane: stary katalog
    znika, świeży (trwająca próba) zostaje. Dziś: stary katalog zostaje.
    """
    baza = _baza_probnych(cfg)
    stary = baza / "sprawdzenie-stare"
    stary.mkdir()
    (stary / "kopia.db").write_bytes(b"dane")
    teraz = time.time()
    os.utime(stary, (teraz - 7200, teraz - 7200))
    swieze = baza / "sprawdzenie-swieze"
    swieze.mkdir()

    uslugi_backup.testuj_odtworzenie(cfg, conn, kontekst=kontekst)

    assert not stary.exists()
    assert swieze.exists()


def test_stary_katalog_bez_uprawnien_nie_przerywa_proby(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """Błąd usuwania starego katalogu zostaje ostrzeżeniem ze ścieżką, a próba idzie dalej.

    Stary kod nie znał tego katalogu, więc nie było też ostrzeżenia. Oczekiwane: próba udana, katalog zostaje,
    w logu ścieżka do ręcznego usunięcia. Dziś: brak ostrzeżenia.
    """
    baza = _baza_probnych(cfg)
    stary = baza / "sprawdzenie-stare"
    stary.mkdir()
    teraz = time.time()
    os.utime(stary, (teraz - 7200, teraz - 7200))
    prawdziwy_rmtree = shutil.rmtree

    def _rmtree_odmawia(sciezka, *args, **kwargs):
        if Path(sciezka) == stary:
            raise PermissionError(13, "Odmowa dostępu")
        prawdziwy_rmtree(sciezka, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", _rmtree_odmawia)

    with caplog.at_level(logging.WARNING):
        wynik = uslugi_backup.testuj_odtworzenie(cfg, conn, kontekst=kontekst)

    assert wynik.udane is True
    assert stary.exists()
    assert str(stary) in caplog.text


def test_odtworzenie_pelny_dysk_zapisuje_nieudana_i_rzuca_backup_error(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Pełny dysk przy kopiowaniu kopii próbnej ma dać `BackupError` z kodem i wpis `.nieudana`.

    Stary kod łapał wyłącznie `BackupError`, więc goły `OSError` omijał dziennik. Oczekiwane: `BackupError` z kodem
    `backup.odtworzenie_kopiowanie` i jeden wpis `backup_testuj_odtworzenie.nieudana`. Dziś: leci `OSError`, wpisu nie ma.
    """
    zrzut = tmp_path / "eliczydlo-20260101T000000Z.db"
    zrzut.write_bytes(b"atrapa")

    def _brak_miejsca(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(core_backup, "probne_odtworzenie", _brak_miejsca)

    with pytest.raises(BackupError) as blad:
        uslugi_backup.testuj_odtworzenie(
            cfg, conn, tmp_path / "probny", kontekst=kontekst, zrzut=zrzut
        )

    assert blad.value.kod == "backup.odtworzenie_kopiowanie"
    assert len(_wpisy_dziennika(conn, "backup_testuj_odtworzenie.nieudana")) == 1


def test_pelny_dysk_przy_zrzucie_probnym_zapisuje_nieudana(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    monkeypatch: pytest.MonkeyPatch,
):
    """Pełny dysk już przy zrzucie próbnym też zostawia ślad porażki, bez `sciezka_zrzutu` (zrzutu nie ma).

    Oczekiwane: `BackupError` i jeden wpis `backup_testuj_odtworzenie.nieudana` z `blad` i `komunikat`. Stary kod:
    `OSError` szedł mimo dziennika, wpisu nie było.
    """

    def _brak_miejsca(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(core_backup, "zrob_snapshot", _brak_miejsca)

    with pytest.raises(BackupError):
        uslugi_backup.testuj_odtworzenie(cfg, conn, kontekst=kontekst)

    wpisy = _wpisy_dziennika(conn, "backup_testuj_odtworzenie.nieudana")
    assert len(wpisy) == 1
    dane = json.loads(wpisy[0]["dane_po"])
    assert set(dane) == {"blad", "komunikat"}


def test_testuj_odtworzenie_bez_katalogu_kasuje_kopie_po_sukcesie(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst
):
    """Usługa zakłada katalog sama i kasuje w nim kopię po dobrym sprawdzeniu. Zrzut źródłowy, z którego powstała
    kopia (`dane/backup/probne/`), zostaje. Kwota nie dotyczy."""
    wynik = uslugi_backup.testuj_odtworzenie(cfg, conn, None, kontekst=kontekst)

    assert wynik.udane is True
    katalog_probny = cfg.katalog_glowny / "dane" / "probne-odtworzenie"
    assert list(katalog_probny.rglob("eliczydlo-odtworzona.db")) == []
    zrzuty_zrodlowe = list(uslugi_backup.katalog_zrzutow_probnych(cfg).glob("*.db"))
    assert len(zrzuty_zrodlowe) == 1


def test_testuj_odtworzenie_bez_katalogu_sprzata_takze_po_bledzie(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, tmp_path: Path
):
    """Sprawdzenie, które się nie udaje (brak pliku zrzutu), też nie zostawia pustego ani zapełnionego katalogu:
    katalog zakładany przez usługę znika w `finally`, a wyjątek idzie dalej."""
    with pytest.raises(FileNotFoundError):
        uslugi_backup.testuj_odtworzenie(
            cfg, conn, None, kontekst=kontekst, zrzut=tmp_path / "nie-ma-takiego.db"
        )

    katalog_probny = cfg.katalog_glowny / "dane" / "probne-odtworzenie"
    assert not katalog_probny.exists() or list(katalog_probny.iterdir()) == []
