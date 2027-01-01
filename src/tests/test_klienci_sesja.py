"""`klienci.sesja`.

Każdy test sprawdza skutek w pliku albo w bazie, nie tylko wyjątek:
odmowa, która zostawia po sobie plik bazy albo zmigrowany schemat, nie
jest odmową."""

from __future__ import annotations

import os
import shutil
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError, KonfiguracjaError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import sesja
from tests.stare_fikstury import NIP_TESTOWY


def _cfg(tmp_path: Path, **sekcje: dict) -> Konfiguracja:
    dane: dict = {
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"baza_danych": "dane/eliczydlo.db", "eksport": "dane/eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
    }
    dane.update(sekcje)
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def _baza(tmp_path: Path) -> Path:
    return tmp_path / "dane" / "eliczydlo.db"


def _migracje_w_bazie(sciezka: Path) -> set[str]:
    conn = sqlite3.connect(sciezka)
    try:
        return {r[0] for r in conn.execute("SELECT wersja FROM schema_migrations")}
    finally:
        conn.close()


# --- [baza] migracja_przy_starcie -------------------------------------


def test_brak_klucza_migracji_to_odmowa_bez_pliku_bazy(tmp_path):
    cfg = _cfg(tmp_path)
    with pytest.raises(KonfiguracjaError, match="migracja_przy_starcie"):
        sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    assert not _baza(tmp_path).exists()
    assert not _baza(tmp_path).parent.exists()


def test_klucz_migracji_nie_bool_to_odmowa(tmp_path):
    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": "true"})
    with pytest.raises(KonfiguracjaError, match="true"):
        sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    assert not _baza(tmp_path).exists()


def test_odmowa_konfiguracji_jest_konfiguracja_error(tmp_path):
    """`KonfiguracjaError` dziedziczy po `KonfiguracjaError`, więc
    kod łapiący odmowy configu łapie i tę."""
    with pytest.raises(KonfiguracjaError):
        sesja.migracja_przy_starcie(_cfg(tmp_path))


def test_true_zaklada_i_migruje_baze(tmp_path):
    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": True})
    conn = sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        assert db.oczekujace_migracje(conn) == []
        nip = conn.execute("SELECT entity_id FROM podmiot").fetchone()[0]
    finally:
        conn.close()
    assert nip == NIP_TESTOWY
    assert _migracje_w_bazie(_baza(tmp_path)) == {
        p.stem for p in db.dostepne_migracje()
    }


def test_false_bez_pliku_bazy_odmawia_i_nie_tworzy_katalogu(tmp_path):
    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": False})
    with pytest.raises(BazaError, match="Pliku bazy nie ma"):
        sesja.otworz_baze(cfg, zrodlo="web", tryb_migracji="wedlug_configu")
    assert not _baza(tmp_path).parent.exists()


def test_false_z_oczekujacymi_migracjami_odmawia_i_nie_migruje(tmp_path):
    sciezka = _baza(tmp_path)
    sciezka.parent.mkdir(parents=True)
    wszystkie = [p.stem for p in db.dostepne_migracje()]
    conn = db.polacz(sciezka)
    db.migruj(conn)
    conn.execute("DELETE FROM schema_migrations WHERE wersja = ?", (wszystkie[-1],))
    conn.close()

    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": False})
    with pytest.raises(BazaError, match=wszystkie[-1]):
        sesja.otworz_baze(cfg, zrodlo="worker", tryb_migracji="wedlug_configu")
    assert wszystkie[-1] not in _migracje_w_bazie(sciezka)


def test_false_na_zmigrowanej_bazie_otwiera(tmp_path):
    sciezka = _baza(tmp_path)
    sciezka.parent.mkdir(parents=True)
    conn = db.polacz(sciezka)
    db.migruj(conn)
    conn.close()

    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": False})
    conn = sesja.otworz_baze(cfg, zrodlo="web", tryb_migracji="wedlug_configu")
    try:
        assert conn.execute("SELECT entity_id FROM podmiot").fetchone()[0] == NIP_TESTOWY
    finally:
        conn.close()


def test_tryb_migruj_migruje_mimo_false(tmp_path):
    """`serwis migruj` — jedyny klient, któremu wolno migrować przy
    `false` (zrzut przed migracją robi samo podpolecenie)."""
    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": False})
    conn = sesja.otworz_baze(cfg, zrodlo="cli", tryb_migracji="migruj")
    conn.close()
    assert _migracje_w_bazie(_baza(tmp_path)) == {
        p.stem for p in db.dostepne_migracje()
    }


def test_oczekujace_migracje_nie_zaklada_tabeli(tmp_path):
    sciezka = tmp_path / "pusta.db"
    conn = db.polacz(sciezka)
    try:
        assert db.oczekujace_migracje(conn) == [p.stem for p in db.dostepne_migracje()]
        tabela = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'schema_migrations'"
        ).fetchone()
    finally:
        conn.close()
    assert tabela is None


# --- zrzut przed migracją przy starcie (`migracja_przy_starcie = true`) ---

#: Ostatnia migracja wydania 0.1.0. Baza sprzed aktualizacji ma migracje do niej
#: włącznie; reszta to migracje, które program dopisuje przy starcie.
_OSTATNIA_MIGRACJA_0_1_0 = "0051_data_wplywu_dzien"
_BACKUP = {"zrzuty_katalog_lokalny": "dane/backup"}


def _baza_sprzed_aktualizacji(tmp_path: Path) -> set[str]:
    """Baza z pierwszymi migracjami (bez reszty), zapisana tak, jak zostawiła ją
    poprzednia wersja. Zwraca nazwy zastosowanych migracji."""
    sciezka = _baza(tmp_path)
    sciezka.parent.mkdir(parents=True)
    katalog = tmp_path / "stare_migracje"
    katalog.mkdir()
    pierwsze = [p for p in db.dostepne_migracje() if p.stem <= _OSTATNIA_MIGRACJA_0_1_0]
    for plik in pierwsze:
        shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(sciezka)
    try:
        db.migruj(conn, katalog=katalog)
    finally:
        conn.close()
    stare = {p.stem for p in pierwsze}
    assert _migracje_w_bazie(sciezka) == stare
    assert len(stare) < len(db.dostepne_migracje())
    return stare


def _zrzuty(tmp_path: Path) -> list[Path]:
    katalog = tmp_path / "dane" / "backup"
    return sorted(katalog.glob("eliczydlo-*.db")) if katalog.exists() else []


def test_migracja_przy_starcie_robi_zrzut_starego_stanu_przed_migracja(tmp_path):
    stare = _baza_sprzed_aktualizacji(tmp_path)
    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": True}, backup=_BACKUP)

    sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu").close()

    zrzuty = _zrzuty(tmp_path)
    assert len(zrzuty) == 1
    assert _migracje_w_bazie(zrzuty[0]) == stare
    assert _migracje_w_bazie(_baza(tmp_path)) == {p.stem for p in db.dostepne_migracje()}


def test_nieudany_zrzut_zostawia_baze_bez_zmian(tmp_path):
    """Bez sekcji [backup] zrzut odmawia, zanim dotknie dysku. Migracja ma
    wtedy nie ruszyć bazy, a użytkownik ma dostać przyczynę."""
    stare = _baza_sprzed_aktualizacji(tmp_path)
    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": True})

    with pytest.raises(BazaError, match="Zrzut bazy przed migracją") as info:
        sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")

    assert info.value.kod == "baza.zrzut_przed_migracja"
    assert "zrzuty_katalog_lokalny" in str(info.value)
    assert _migracje_w_bazie(_baza(tmp_path)) == stare
    assert _zrzuty(tmp_path) == []


def test_nowa_pusta_baza_nie_robi_zrzutu(tmp_path):
    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": True}, backup=_BACKUP)

    sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu").close()

    assert _zrzuty(tmp_path) == []
    assert _migracje_w_bazie(_baza(tmp_path)) == {p.stem for p in db.dostepne_migracje()}


def test_baza_aktualna_nie_robi_zrzutu(tmp_path):
    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": True}, backup=_BACKUP)
    sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu").close()

    sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu").close()

    assert _zrzuty(tmp_path) == []


def test_drugi_start_po_zrzucie_nie_robi_kolejnego(tmp_path):
    _baza_sprzed_aktualizacji(tmp_path)
    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": True}, backup=_BACKUP)
    sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu").close()

    sesja.otworz_baze(cfg, zrodlo="gui", tryb_migracji="wedlug_configu").close()

    assert len(_zrzuty(tmp_path)) == 1


def test_baza_zajeta_przez_inny_proces_odmawia_bez_zrzutu_i_migracji(tmp_path):
    """Drugi proces trzyma blokadę pisarza. Zrzut i migracja nie mogą ruszyć
    bazy, a odmowa mówi, że baza jest zajęta."""
    stare = _baza_sprzed_aktualizacji(tmp_path)
    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": True}, backup=_BACKUP)
    inny = sqlite3.connect(_baza(tmp_path), isolation_level=None)
    inny.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(BazaError, match="zajęta"):
            sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    finally:
        inny.execute("ROLLBACK")
        inny.close()

    assert _zrzuty(tmp_path) == []
    assert _migracje_w_bazie(_baza(tmp_path)) == stare


def test_awaria_po_polacz_zamyka_polaczenie(tmp_path, monkeypatch):
    """Awaria po `db.polacz` (tu: `zapewnij_podmiot`) zamyka połączenie w
    `otworz_baze`. Na Windows otwarty uchwyt blokuje plik, więc dowodem
    jest przeniesienie pliku bazy zaraz po odmowie.

    MUTACJA-DOWOD: usuń `conn.close` z gałęzi `except` w
    `otworz_baze` — `os.replace` pada na zablokowanym pliku (Windows) albo
    asercja `_otwarte` wskazuje połączenie, którego nikt nie zamknął."""
    otwarte: list[sqlite3.Connection] = []
    prawdziwe_polacz = db.polacz

    def _polacz(*args, **kwargs):
        conn = prawdziwe_polacz(*args, **kwargs)
        otwarte.append(conn)
        return conn

    def _rzuc(*args, **kwargs):
        raise RuntimeError("baza innej firmy")

    monkeypatch.setattr(sesja.db, "polacz", _polacz)
    monkeypatch.setattr(sesja.uslugi_podmiot, "zapewnij_podmiot", _rzuc)
    cfg = _cfg(tmp_path, baza={"migracja_przy_starcie": True})
    with pytest.raises(RuntimeError, match="innej firmy"):
        sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")

    (conn,) = otwarte
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    os.replace(_baza(tmp_path), tmp_path / "przeniesiona.db")


# --- [tryb] przeniesiono_na ------------------------------------


def test_przeniesiono_na_odmawia_przed_dotknieciem_pliku(tmp_path, monkeypatch):
    """Odmowa PRZED `zapewnij_baze_nie_zniknela` i `db.polacz`: na
    laptopie po dniu P baza jest zarchiwizowana, więc bez tej kolejności
    straż odpowiedziałaby o „zniknięciu", a nie o serwerze."""
    wolane: list[str] = []
    monkeypatch.setattr(
        sesja.db, "zapewnij_baze_nie_zniknela", lambda *a, **k: wolane.append("straz")
    )
    cfg = _cfg(
        tmp_path,
        baza={"migracja_przy_starcie": True},
        tryb={"przeniesiono_na": "https://eliczydlo.kowalski.example"},
    )
    with pytest.raises(BazaError, match="eliczydlo.kowalski.example"):
        sesja.otworz_baze(cfg, zrodlo="gui", tryb_migracji="wedlug_configu")
    assert wolane == []
    assert not _baza(tmp_path).parent.exists()


def test_przeniesiono_na_pusty_to_odmowa_konfiguracji(tmp_path):
    cfg = _cfg(
        tmp_path, baza={"migracja_przy_starcie": True}, tryb={"przeniesiono_na": " "}
    )
    with pytest.raises(KonfiguracjaError, match="przeniesiono_na"):
        sesja.otworz_baze(cfg, zrodlo="cli", tryb_migracji="wedlug_configu")
    assert not _baza(tmp_path).exists()


def test_cli_konczy_sie_odmowa_z_adresem_serwera(tmp_path, capsys):
    """Od strony odbiorcy: `python -m eliczydlo kpir status` na laptopie
    po przełączeniu wypisuje serwer i kończy się kodem 1."""
    from eliczydlo.__main__ import main

    plik = tmp_path / "config.toml"
    plik.write_bytes(
        (
            "[firma]\n"
            'nazwa = "Testowa Firma"\n'
            f'nip = "{NIP_TESTOWY}"\n'
            'forma_prawna = "jdg"\n'
            "[dzialalnosc]\n"
            "data_rozpoczecia = 2026-07-14\n"
            "[sciezki]\n"
            'baza_danych = "dane/eliczydlo.db"\n'
            'eksport = "dane/eksport"\n'
            "[baza]\n"
            "migracja_przy_starcie = true\n"
            "[tryb]\n"
            'przeniesiono_na = "https://eliczydlo.kowalski.example"\n'
        ).encode()
    )
    kod = main(["--config", str(plik), "kpir", "status", "--rok", "2026"])
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "https://eliczydlo.kowalski.example" in wyjscie
    assert not _baza(tmp_path).exists()


# --- koperta i proxy ---------------------------------------------------


def test_nowy_kontekst_niesie_zrodlo_web(tmp_path):
    k1 = sesja.nowy_kontekst(NIP_TESTOWY, zrodlo="web", powod="zaksięgowanie")
    k2 = sesja.nowy_kontekst(NIP_TESTOWY, zrodlo="worker")
    assert (k1.entity_id, k1.source, k1.reason) == (NIP_TESTOWY, "web", "zaksięgowanie")
    assert k2.source == "worker"
    assert k1.command_id != k2.command_id


def test_proxy_z_poswiadczen_ustawia_https_proxy(tmp_path, monkeypatch):
    (tmp_path / "proxy_haslo").write_bytes(b"ta:jne@has/lo\n")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    # Setenv+delenv: `ustaw_proxy_z_poswiadczen` zapisuje HTTPS_PROXY poza monkeypatch, a zwykłe delenv przy
    # nieobecnej zmiennej nic nie zapamiętuje i wyciek trwa do końca sesji.
    monkeypatch.setenv("HTTPS_PROXY", "-")
    monkeypatch.delenv("HTTPS_PROXY")
    adres = sesja.ustaw_proxy_z_poswiadczen()
    assert adres == "http://127.0.0.1:3129"
    assert os.environ["HTTPS_PROXY"] == (
        "http://eliczydlo:ta%3Ajne%40has%2Flo@127.0.0.1:3129"
    )


def test_proxy_dziedziczy_podproces(tmp_path, monkeypatch):
    """Podproces (docelowo `rclone`) widzi zmienną ustawioną w procesie."""
    import subprocess
    import sys

    (tmp_path / "proxy_haslo").write_bytes(b"sekret")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    # `ustaw_proxy_z_poswiadczen` zapisuje HTTPS_PROXY wprost w `os.environ`. Setenv+delenv zapisuje stan
    # sprzed testu, więc zmienna nie zostaje w procesie i nie przekierowuje poczty w następnych testach.
    monkeypatch.setenv("HTTPS_PROXY", "-")
    monkeypatch.delenv("HTTPS_PROXY")
    sesja.ustaw_proxy_z_poswiadczen()
    wynik = subprocess.run(
        [sys.executable, "-c", "import os; print(os.environ['HTTPS_PROXY'])"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert wynik.stdout.strip() == "http://eliczydlo:sekret@127.0.0.1:3129"


@pytest.mark.parametrize("przypadek", ["bez_zmiennej", "bez_pliku", "puste"])
def test_proxy_bez_poswiadczenia_odmawia(tmp_path, monkeypatch, przypadek):
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    if przypadek == "bez_zmiennej":
        monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    else:
        monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
        if przypadek == "puste":
            (tmp_path / "proxy_haslo").write_bytes(b"\n")
    with pytest.raises(KonfiguracjaError):
        sesja.ustaw_proxy_z_poswiadczen()
    assert "HTTPS_PROXY" not in os.environ
