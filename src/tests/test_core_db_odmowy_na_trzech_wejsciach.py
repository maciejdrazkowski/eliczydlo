"""`BazaError` i `BazaError` na
trzech PRAWDZIWYCH wejściach programu — CLI, `gui/watek_bazy.py` i ścieżka
`ksef pull` — nie na `core/db.py` wprost.

Oba wyjątki są poprawnie okablowane we WSZYSTKICH trzech miejscach (sprawdzone
czytaniem kodu), ale nic nigdy nie doprowadziło ich do faktycznego rzutu —
`grep -rln` na obie nazwy w `src/tests/*.py` nie zwracał nic. Test na samym
`core/db.py` dowiódłby tylko, że funkcja działa, nie że ktokolwiek jej
używa — dlatego każdy test tutaj wchodzi przez PRAWDZIWĄ funkcję wejścia
(`eliczydlo.__main__.main`, `WatekBazy.run` przez `.start`,
`main([... "ksef", "pull"])`), tą samą drogą co właściciel/Harmonogram
Windows.

Dwie rzeczy sprawdzone dla każdego z sześciu przypadków:
1. wyjątek WŁAŚCIWEGO typu faktycznie wylatuje z PRAWDZIWEGO wejścia;
2. odmowa nastąpiła PRZED jakimkolwiek zapisem — nie tylko wyjątek, ale
   BRAK skutku ubocznego (plik bazy nieutworzony dla; wiersz
   `podmiot` niedopisany, albo `faktura_zakupu` niezmieniona, dla).
   Wyjątek po zapisie byłby raportem, nie odmową.

Warunki budowane uczciwie, nie przez podmianę porównania:
-: plik bazy NAPRAWDĘ nie istnieje, katalog eksportu NAPRAWDĘ ma
  plik w środku (ślad wcześniejszej pracy) — dokładnie sygnał, który
  `core.db.zapewnij_baze_nie_zniknela` czyta z dysku.
-: baza NAPRAWDĘ zmigrowana prawdziwymi plikami z
  `core/migrations/`, potem PRAWDZIWY wiersz dopisany wprost SQL-em do
  `schema_migrations` dla wersji, której nie ma wśród plików tej
  instalacji — `core.db.zapewnij_baze_nie_wyprzedzila_programu` czyta tę
  tabelę i ten katalog naprawdę, żadna z jego dwóch stron nie jest
  podmieniona."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError
from eliczydlo.core import backup as core_backup
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.__main__ import main
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

#: Wersja migracji, której NIE MA wśród plików `core/migrations/` tej
#: instalacji — sprawdzone przez sam fakt, że `db.migruj` (wołany na tej
#: samej bazie w każdym z sześciu testów niżej, przez wejście, nie przez
#: setup) nigdy nie tworzy pliku o tej nazwie, więc rozbieżność jest
#: prawdziwa, nie założona.
_WERSJA_Z_PRZYSZLOSCI = "9999_migracja_z_przyszlosci"


def _migruj_prawdziwie_i_dopisz_migracje_z_przyszlosci(
    sciezka_bazy: Path, *, z_podmiotem: bool = False
) -> None:
    """Buduje warunek uczciwie: prawdziwe `db.migruj` na prawdziwych
    plikach z `core/migrations/`, potem jeden PRAWDZIWY wiersz SQL-em w
    `schema_migrations` dla wersji spoza tego katalogu — dokładnie stan,
    w jakim baza by była, gdyby naprawdę nowsza wersja programu już ją
    otworzyła.

    `z_podmiotem`: ścieżka `ksef pull` sprawdza brak skutku po
    `faktura_zakupu`, więc bazę dostaje z podmiotem, jak po zwykłej pracy.
    CLI (`kpir status`) i GUI dowodzą „przed zapisem" brakiem wiersza
    `podmiot` (`uslugi.podmiot.zapewnij_podmiot` ZAKŁADA go, gdy go nie
    ma), więc tam podmiot musi zostać NIEOBECNY."""
    conn = db.polacz(sciezka_bazy)
    try:
        db.migruj(conn)
        if z_podmiotem:
            oznacz_podmiot(conn, nip=NIP_TESTOWY)
        conn.execute(
            "INSERT INTO schema_migrations (wersja) VALUES (?)",
            (_WERSJA_Z_PRZYSZLOSCI,),
        )
    finally:
        conn.close()


def _tekst_configu(nip: str = NIP_TESTOWY) -> str:
    return (
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{nip}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
    )


# ---------------------------------------------------------------------------
# CLI (eliczydlo.__main__.main) — komenda `kpir status`: czysty odczyt,
# najmniejszy CLI-owy klient `_otworz_baze`, bez pól config.toml, których
# żadna inna komenda by nie potrzebowała (JPK, podatnik).
# ---------------------------------------------------------------------------


def test_cli_odmawia_gdy_baza_zniknela_ze_sladami_eksportu(tmp_path: Path, capsys):
    (tmp_path / "config.toml").write_text(_tekst_configu(), encoding="utf-8")
    (tmp_path / "dane" / "eksport").mkdir(parents=True)
    (tmp_path / "dane" / "eksport" / "kpir-2026.csv").write_text("slad\n", encoding="utf-8")
    sciezka_bazy = tmp_path / "dane" / "k.db"
    assert not sciezka_bazy.exists()

    kod = main(["--config", str(tmp_path / "config.toml"), "kpir", "status"])

    assert kod == 1
    assert "BAZA NIE ISTNIEJE" in capsys.readouterr().out
    # Odmowa PRZED zapisem: `sqlite3.connect` tworzy plik przy samym
    # otwarciu, więc jego brak PO wywołaniu dowodzi, że `db.polacz`
    # nigdy nie zdążył wystartować.
    assert not sciezka_bazy.exists()


def test_cli_backup_sprawdz_zrzutu_bez_bazy_odtwarza_kopie_i_nie_tworzy_bazy(tmp_path: Path, capsys):
    """Zrzut istnieje, baza robocza zniknęła. `backup sprawdz --zrzut` ma odtworzyć kopię bez otwierania bazy:
    kod 0 i plik bazy nadal nie istnieje. Przed poprawką polecenie otwiera bazę, na tym etapie odmawia
    `BazaError` (baza zniknęła ze śladami kopii) i kończy się kodem 1, więc asercja kodu pada."""
    (tmp_path / "config.toml").write_text(
        _tekst_configu() + '[backup]\nzrzuty_katalog_lokalny = "dane/backup"\n', encoding="utf-8"
    )
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    sciezka_bazy = tmp_path / "dane" / "k.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    kopia = core_backup.zrob_snapshot(cfg)
    sciezka_bazy.unlink()

    kod = main(["--config", str(tmp_path / "config.toml"), "backup", "sprawdz", "--zrzut", str(kopia)])

    assert kod == 0
    assert not sciezka_bazy.exists()
    assert "BAZA NIE ISTNIEJE" not in capsys.readouterr().out


def test_cli_odmawia_gdy_baza_nowsza_niz_program(tmp_path: Path, capsys):
    (tmp_path / "config.toml").write_text(_tekst_configu(), encoding="utf-8")
    sciezka_bazy = tmp_path / "dane" / "k.db"
    _migruj_prawdziwie_i_dopisz_migracje_z_przyszlosci(sciezka_bazy)

    kod = main(["--config", str(tmp_path / "config.toml"), "kpir", "status"])

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "NOWSZA NIŻ TA INSTALACJA" in wyjscie
    assert _WERSJA_Z_PRZYSZLOSCI in wyjscie
    # `_otworz_baze` woła `zapewnij_baze_nie_wyprzedzila_programu` i
    # `uslugi_podmiot.zapewnij_podmiot` w JEDNYM bloku `try` — rzut 
    # ma przerwać PRZED drugą linią, więc `podmiot` ma zostać pusty.
    # Wyjątek po dopisaniu wiersza `podmiot` byłby raportem, nie odmową.
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT count(*) FROM podmiot").fetchone()[0] == 0
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# GUI (gui.watek_bazy.WatekBazy) — wzorem test_gui_ekran_awaryjny.py:
# prawdziwy QThread, `.start`, sygnał `blad_startu` łapany przez qtbot.
# ---------------------------------------------------------------------------


def _cfg_gui(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "sciezki": {"eksport": "eksport"},
        },
    )


def test_watek_bazy_blad_startu_gdy_baza_zniknela_ze_sladami_eksportu(qtbot, tmp_path: Path):
    (tmp_path / "eksport").mkdir()
    (tmp_path / "eksport" / "slad.csv").write_text("slad\n", encoding="utf-8")
    cfg = _cfg_gui(tmp_path)
    sciezka_bazy = tmp_path / "dane" / "k.db"

    watek = WatekBazy(cfg, sciezka_bazy)
    with qtbot.waitSignal(watek.blad_startu, timeout=5000) as blok:
        watek.start()
    watek.wait()

    (wyjatek,) = blok.args
    assert isinstance(wyjatek, BazaError)
    assert not sciezka_bazy.exists()
    # `self.conn` zostaje `None`, bo `db.zapewnij_baze_nie_zniknela` jest
    # PIERWSZĄ instrukcją `run`, przed `self.conn = db.polacz` —
    # połączenie nigdy nie powstało, nie tylko wyjątek wyleciał.
    assert watek.conn is None


def test_watek_bazy_blad_startu_gdy_baza_nowsza_niz_program(qtbot, tmp_path: Path):
    sciezka_bazy = tmp_path / "k.db"
    _migruj_prawdziwie_i_dopisz_migracje_z_przyszlosci(sciezka_bazy)
    cfg = _cfg_gui(tmp_path)

    watek = WatekBazy(cfg, sciezka_bazy)
    with qtbot.waitSignal(watek.blad_startu, timeout=5000) as blok:
        watek.start()
    watek.wait()

    (wyjatek,) = blok.args
    assert isinstance(wyjatek, BazaError)
    # `run` woła `zapewnij_baze_nie_wyprzedzila_programu` PRZED
    # `uslugi_podmiot.zapewnij_podmiot` — odmowa ma przerwać zanim ten
    # drugi zdąży dopisać wiersz `podmiot` do świeżo otwartej bazy.
    kontrola = db.polacz(sciezka_bazy)
    try:
        assert kontrola.execute("SELECT count(*) FROM podmiot").fetchone()[0] == 0
    finally:
        kontrola.close()


# ---------------------------------------------------------------------------
# Ścieżka `ksef pull` — chodzi z Harmonogramu Windows, bez człowieka; i
# mają tu odmówić bez żadnego wywołania sieciowego. Obecnie
# `ksef.pull.pull` nie otwiera własnego połączenia: bazę
# otwiera `ksef pull` w CLI przez `klienci.sesja.otworz_baze`, więc
# prawdziwym wejściem jest `main([... "ksef", "pull"])`.
# ---------------------------------------------------------------------------


def _tekst_configu_ksef() -> str:
    # `[ksef]` z adresem, którego nic nigdy nie wybiera: obie odmowy
    # padają przy otwarciu bazy, zanim cokolwiek zapyta KSeF.
    return _tekst_configu() + (
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[ksef.srodowiska.test]\nbase_url = "https://ksef.invalid.test"\n'
    )


def test_ksef_pull_odmawia_gdy_baza_zniknela_ze_sladami_eksportu(tmp_path: Path, capsys):
    (tmp_path / "config.toml").write_text(_tekst_configu_ksef(), encoding="utf-8")
    (tmp_path / "dane" / "eksport").mkdir(parents=True)
    (tmp_path / "dane" / "eksport" / "slad.csv").write_text("slad\n", encoding="utf-8")
    sciezka_bazy = tmp_path / "dane" / "k.db"
    assert not sciezka_bazy.exists()

    kod = main(["--config", str(tmp_path / "config.toml"), "ksef", "pull"])

    assert kod == 1
    assert "BAZA NIE ISTNIEJE" in capsys.readouterr().out
    # Straż stoi w `otworz_baze` PRZED `db.polacz`, więc plik bazy
    # nie miał szansy powstać.
    assert not sciezka_bazy.exists()


def test_ksef_pull_odmawia_gdy_baza_nowsza_niz_program(tmp_path: Path, capsys):
    (tmp_path / "config.toml").write_text(_tekst_configu_ksef(), encoding="utf-8")
    sciezka_bazy = tmp_path / "dane" / "k.db"
    _migruj_prawdziwie_i_dopisz_migracje_z_przyszlosci(sciezka_bazy, z_podmiotem=True)

    conn = db.polacz(sciezka_bazy)
    try:
        przed = conn.execute("SELECT count(*) FROM faktura_zakupu").fetchone()[0]
    finally:
        conn.close()
    assert przed == 0, "warunek testu: baza świeża poza migracją-znacznikiem"

    kod = main(["--config", str(tmp_path / "config.toml"), "ksef", "pull"])

    assert kod == 1
    assert "NOWSZA NIŻ TA INSTALACJA" in capsys.readouterr().out
    # Odmowa przy otwarciu bazy, przed `pull_i_zapisz` i przed kontaktem z
    # KSeF (test nie podaje klienta HTTP, adres jest `.invalid`).
    conn = db.polacz(sciezka_bazy)
    try:
        po = conn.execute("SELECT count(*) FROM faktura_zakupu").fetchone()[0]
    finally:
        conn.close()
    assert po == przed


def test_cli_backup_sprawdz_zrzutu_bez_bazy_brak_miejsca_daje_komunikat_bez_sladu(tmp_path: Path, capsys, monkeypatch):
    """Baza zniknęła, zrzut jest, a zapis kopii próbnej się nie udaje (brak miejsca). Komunikat ma być zwykłym
    błędem programu, kod 1, bez śladu stosu. Ręcznie: `OSError` z `probne_odtworzenie` przechodzi przez
    `_blad_kopiowania` do `BackupError`. Przed poprawką `OSError` ucieka z `main()` jako wyjątek, więc asercja
    kodu wyjścia i brak „Traceback” pada."""
    from eliczydlo.core import backup as core_backup_mod
    from eliczydlo.uslugi import backup as uslugi_backup

    (tmp_path / "config.toml").write_text(
        _tekst_configu() + '[backup]\nzrzuty_katalog_lokalny = "dane/backup"\n', encoding="utf-8"
    )
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    sciezka_bazy = tmp_path / "dane" / "k.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    kopia = core_backup_mod.zrob_snapshot(cfg)
    sciezka_bazy.unlink()

    def brak_miejsca(*_args, **_kwargs):
        raise OSError("brak miejsca na dysku")

    monkeypatch.setattr(core_backup_mod, "probne_odtworzenie", brak_miejsca)
    assert uslugi_backup.sprawdz_zrzut_bez_bazy is not None

    kod = main(["--config", str(tmp_path / "config.toml"), "backup", "sprawdz", "--zrzut", str(kopia)])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "Traceback" not in wydruk
    assert "brak miejsca" in wydruk or "kopii próbnej" in wydruk
