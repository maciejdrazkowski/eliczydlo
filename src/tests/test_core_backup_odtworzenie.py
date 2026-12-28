"""Próbne odtworzenie zrzutu bazy.

Backup, którego nikt nigdy nie odtworzył, nie jest backupem — jest
plikiem o uspokajającej nazwie. `rclone cryptcheck` po wysyłce dowodzi, że
bajty doszły; nie dowodzi, że plik otworzy się jako baza i że są w nim
wpisy księgi. Te testy sprawdzają dokładnie tę drugą rzecz, łącznie z
przypadkiem, w którym zrzut jest uszkodzony."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import BackupError
from eliczydlo.core import backup, db
from eliczydlo.core.config import Konfiguracja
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
            "backup": {"zrzuty_katalog_lokalny": "dane/backup"},
        },
    )


@pytest.fixture
def baza_z_ksiega(cfg: Konfiguracja) -> Path:
    """Baza z prawdziwym wpisem w księdze — pusta baza przeszłaby każde
    sprawdzenie i niczego by nie dowiodła."""
    from eliczydlo.kpir import model as kpir_model

    sciezka = cfg.sciezka("baza_danych")
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    conn = db.polacz(sciezka)
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn.close()
    return sciezka


def test_odtworzenie_zrzutu_daje_czytelna_ksiege(cfg, baza_z_ksiega, tmp_path):
    zrzut = backup.zrob_snapshot(cfg, baza_z_ksiega)
    wynik = backup.probne_odtworzenie(
        cfg, zrzut, tmp_path / "probne", sciezka_bazy=baza_z_ksiega
    )

    assert wynik.udane is True
    assert wynik.integralnosc == "ok"
    assert wynik.migracje > 0
    assert wynik.liczby_wierszy["kpir_wpis"] >= 1
    assert "odtworzony poprawnie" in wynik.komunikat


def test_odtworzenie_nie_nadpisuje_katalogu_z_danymi(cfg, baza_z_ksiega, tmp_path):
    """Ćwiczenie z odtwarzania nie może zamienić się w awarię — katalog
    z czymkolwiek w środku kończy się odmową, nie nadpisaniem."""
    zrzut = backup.zrob_snapshot(cfg, baza_z_ksiega)
    zajety = tmp_path / "zajety"
    zajety.mkdir()
    (zajety / "wazny.txt").write_bytes(b"nie kasuj mnie")

    with pytest.raises(BackupError, match="nie jest pusty"):
        backup.probne_odtworzenie(cfg, zrzut, zajety, sciezka_bazy=baza_z_ksiega)

    assert (zajety / "wazny.txt").read_bytes() == b"nie kasuj mnie"


def test_uszkodzony_zrzut_nie_przechodzi_sprawdzenia(cfg, baza_z_ksiega, tmp_path):
    """Dowód, że sprawdzenie w ogóle coś sprawdza. Bez tego testu
    „udane" znaczyłoby tylko tyle, że plik dało się skopiować."""
    zrzut = backup.zrob_snapshot(cfg, baza_z_ksiega)
    bajty = zrzut.read_bytes()
    # Ucięcie pliku w połowie, nie przestawienie kilku bajtów: SQLite nie
    # liczy sum kontrolnych stron, więc zmiana w nieużywanym miejscu
    # przechodzi `integrity_check` bez mrugnięcia. Zmierzone — pierwsza
    # wersja tego testu przechodziła na uszkodzonym pliku.
    zrzut.write_bytes(bajty[: len(bajty) // 2])

    wynik = backup.probne_odtworzenie(
        cfg, zrzut, tmp_path / "probne", sciezka_bazy=baza_z_ksiega
    )
    assert wynik.udane is False
    assert "NIEUDANE" in wynik.komunikat


def test_pusta_tabela_w_zrzucie_jest_rozbieznoscia(cfg, baza_z_ksiega, tmp_path):
    """Zrzut, który otwiera się poprawnie, ale nie ma wpisów księgi, jest
    gorszy od zrzutu uszkodzonego — bo wygląda na dobry."""
    zrzut = backup.zrob_snapshot(cfg, baza_z_ksiega)
    okaleczony = sqlite3.connect(zrzut)
    try:
        okaleczony.execute("DELETE FROM kpir_wpis")
        okaleczony.commit()
    finally:
        okaleczony.close()

    wynik = backup.probne_odtworzenie(
        cfg, zrzut, tmp_path / "probne", sciezka_bazy=baza_z_ksiega
    )
    assert wynik.integralnosc == "ok"
    assert wynik.udane is False
    assert any("kpir_wpis" in r for r in wynik.rozbieznosci)


def test_pusta_tabela_dekret_w_zrzucie_jest_rozbieznoscia(cfg, baza_z_ksiega, tmp_path):
    """Księgi handlowe nie są w KPiR: zrzut bez dekretów przy dekretach w bazie
    to księga do wyrzucenia, a wynik musi to powiedzieć. Zrzut robi się PRZED
    dekretem, więc w kopii dekretów jest zero, a w bazie jeden."""
    from eliczydlo.ksiegi import model as ksiegi_model
    from eliczydlo.ksiegi import osoba

    zrzut = backup.zrob_snapshot(cfg, baza_z_ksiega)
    conn = db.polacz(baza_z_ksiega)
    try:
        okres_id = ksiegi_model.otworz_okres(
            conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31)
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
        conn.execute(
            """
            INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania, opis, status,
                                osoba_odpowiedzialna)
            VALUES (?, 1, '2026-07-14', '2026-07-14', 'ręczny', 'roboczy', 'Anna Testowa')
            """,
            (okres_id,),
        )
        conn.commit()
    finally:
        conn.close()

    wynik = backup.probne_odtworzenie(
        cfg, zrzut, tmp_path / "probne", sciezka_bazy=baza_z_ksiega
    )
    assert wynik.udane is False
    assert wynik.liczby_wierszy["dekret"] == 0
    assert any(r.startswith("dekret: w bazie 1 wierszy") for r in wynik.rozbieznosci)


def test_dopisanie_wiersza_po_zrzucie_nie_jest_bledem(cfg, baza_z_ksiega, tmp_path):
    """Zrzut powstaje na żywej bazie, więc wpis dopisany po nim jest
    normalny. Rozstrzyga wyłącznie ZERO w zrzucie przy niepustej bazie —
    pilnowanie równości krzyczałoby przy każdej pracującej firmie, czyli
    byłoby alarmem, który się wyłącza."""
    from eliczydlo.kpir import model as kpir_model

    zrzut = backup.zrob_snapshot(cfg, baza_z_ksiega)

    conn = db.polacz(baza_z_ksiega)
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa po zrzucie",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
    )
    conn.close()

    wynik = backup.probne_odtworzenie(
        cfg, zrzut, tmp_path / "probne", sciezka_bazy=baza_z_ksiega
    )
    assert wynik.udane is True


def test_dwa_zrzuty_w_tej_samej_sekundzie_nie_kolidują(cfg, baza_z_ksiega):
    """`VACUUM INTO` ODMAWIA zapisu do istniejącego pliku, a znacznik w
    nazwie ma rozdzielczość sekundy. Dwa zrzuty w tej samej sekundzie to
    nie teoria — dokładnie tak wychodzi `backup zrzut` wywołany tuż przed
    `backup sprawdz`, i dokładnie tak wywróciła się pierwsza wersja tej
    ścieżki (`output file already exists`)."""
    pierwszy = backup.zrob_snapshot(cfg, baza_z_ksiega)
    drugi = backup.zrob_snapshot(cfg, baza_z_ksiega)

    assert pierwszy != drugi
    assert pierwszy.exists() and drugi.exists()


def test_zrzut_w_katalogu_z_apostrofem_w_nazwie(cfg):
    """`VACUUM INTO '<ścieżka>'` z apostrofem w nazwie katalogu kończył się błędem składni SQL
    (C008#10). Ścieżka idzie jako parametr, więc zrzut powstaje i jest odczytywalną bazą."""
    cfg_z_apostrofem = Konfiguracja(katalog_glowny=cfg.katalog_glowny / "O'Brien", dane_surowe=cfg.dane_surowe)
    baza = cfg_z_apostrofem.sciezka("baza_danych")
    baza.parent.mkdir(parents=True, exist_ok=True)
    conn = db.polacz(baza)
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()

    zrzut = backup.zrob_snapshot(cfg_z_apostrofem, baza)

    assert zrzut.is_file()
    assert "O'Brien" in zrzut.as_posix()
    kopia = sqlite3.connect(zrzut)
    try:
        assert kopia.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    finally:
        kopia.close()


class _PelnyDysk:
    """Połączenie, którego VACUUM INTO zapisuje ucięty plik i pada jak przy braku miejsca."""

    def __init__(self, prawdziwe: sqlite3.Connection) -> None:
        self._prawdziwe = prawdziwe

    def execute(self, sql: str, parametry: tuple = ()) -> None:
        Path(parametry[0]).write_bytes(b"SQLite format 3\x00ucieta-kopia")
        raise sqlite3.OperationalError("database or disk is full")

    def close(self) -> None:
        self._prawdziwe.close()


def test_przerwany_zrzut_nie_zostawia_niepelnej_kopii(cfg, baza_z_ksiega, monkeypatch):
    """Brak miejsca w środku VACUUM INTO zostawiał niepełny `eliczydlo-<NIP>-<czas>.db`, który
    liczy się jako dzień retencji i może być wskazany jako „Najnowsza kopia” (C008#4).
    Teraz zrzut kończy się `BackupError` i w katalogu zrzutów zostaje 0 plików."""
    prawdziwe_connect = sqlite3.connect

    def connect_pelny_dysk(sciezka, *args, **kwargs):
        return _PelnyDysk(prawdziwe_connect(sciezka, *args, **kwargs))

    monkeypatch.setattr(backup.sqlite3, "connect", connect_pelny_dysk)

    with pytest.raises(BackupError):
        backup.zrob_snapshot(cfg, baza_z_ksiega)

    katalog = cfg.katalog_glowny / "dane" / "backup"
    assert list(katalog.iterdir()) == []


# ---: wykrycie zrzutu nowszego niż ta instalacja ----------------------


@pytest.fixture
def katalog_starej_instalacji(tmp_path: Path) -> Path:
    """Podzbiór PRAWDZIWYCH plików migracji (0001–0005) — symuluje
    instalację programu sprzed migracji 0006 i dalszych, bez dotykania
    prawdziwego `core/migrations/`. Kopiuje realne pliki (nie fikcyjne
    nazwy), żeby test mierzył prawdziwe porównanie zbiorów, nie własną
    fikcję zgodną sama ze sobą."""
    katalog = tmp_path / "stare_migracje"
    katalog.mkdir()
    for nazwa in (
        "0001_init.sql",
        "0002_ksef_faktury_zakupu.sql",
        "0003_kpir.sql",
        "0004_faktury_sprzedazy.sql",
        "0005_rejestr_vat.sql",
    ):
        (katalog / nazwa).write_text(
            (db.MIGRACJE_DIR / nazwa).read_text(encoding="utf-8"), encoding="utf-8"
        )
    return katalog


def test_zrzut_nowszy_niz_program_wykryty_przed_odtworzeniem(
    cfg, baza_z_ksiega, tmp_path, katalog_starej_instalacji
):
    """Sedno: baza prawdziwie zmigrowana (31 migracji, `db.migruj`
    w fixturze `baza_z_ksiega` przez `cfg`/`db.polacz`) sprawdzona
    „instalacją", która zna tylko pierwsze pięć — ma wyjść z odmowy
    ZANIM ktokolwiek zrobi `copy` na żywą bazę, nie po."""
    zrzut = backup.zrob_snapshot(cfg, baza_z_ksiega)

    wynik = backup.probne_odtworzenie(
        cfg,
        zrzut,
        tmp_path / "probne",
        sciezka_bazy=baza_z_ksiega,
        katalog_migracji_znanych=katalog_starej_instalacji,
    )

    assert wynik.udane is True, "zrzut sam w sobie jest w pełni odtwarzalny"
    assert wynik.zrzut_nowszy_niz_program is True
    assert "0006_" in "".join(wynik.migracje_nieznane_tej_instalacji)
    assert "0001_init" not in wynik.migracje_nieznane_tej_instalacji
    assert "NOWSZY NIŻ TA INSTALACJA" in wynik.komunikat
    assert "0006_" in wynik.komunikat


def test_zrzut_nie_nowszy_gdy_instalacja_zna_wszystko(cfg, baza_z_ksiega, tmp_path):
    """Kontrola: sprawdzenie prawdziwym `core/migrations/` (parametr
    domyślny) na bazie zmigrowanej tym samym katalogiem NIE ma prawa
    zgłosić nowszości — inaczej alarm odzywałby się przy każdym zwykłym
    `backup sprawdz`."""
    zrzut = backup.zrob_snapshot(cfg, baza_z_ksiega)

    wynik = backup.probne_odtworzenie(
        cfg, zrzut, tmp_path / "probne", sciezka_bazy=baza_z_ksiega
    )

    assert wynik.zrzut_nowszy_niz_program is False
    assert wynik.migracje_nieznane_tej_instalacji == ()
    assert "NOWSZY NIŻ TA INSTALACJA" not in wynik.komunikat


def test_uszkodzony_zrzut_nie_pokazuje_nowszosci_bo_wersji_nie_ma(
    cfg, baza_z_ksiega, tmp_path, katalog_starej_instalacji
):
    """Zrzut ucięty w pół nie daje się otworzyć, więc nie ma z niego wersji
    `schema_migrations`: nowość jest NIEZNANA, nie potwierdzona. Ostrzeżenie
    o wersji pojawia się tylko wtedy, gdy wersję da się odczytać (patrz
    `test_ostrzezenie_o_wersji_jest_takze_przy_nieudanym_odtworzeniu`)."""
    zrzut = backup.zrob_snapshot(cfg, baza_z_ksiega)
    bajty = zrzut.read_bytes()
    zrzut.write_bytes(bajty[: len(bajty) // 2])

    wynik = backup.probne_odtworzenie(
        cfg,
        zrzut,
        tmp_path / "probne",
        sciezka_bazy=baza_z_ksiega,
        katalog_migracji_znanych=katalog_starej_instalacji,
    )

    assert wynik.udane is False
    # Plik uszkodzony -> nawet `SELECT wersja FROM schema_migrations` nie
    # wykonuje się (patrz gałąź `except sqlite3.DatabaseError` w
    # `probne_odtworzenie`) — nie ma z czego wyczytać wersji zrzutu, więc
    # nowość jest tu NIEZNANA, nie potwierdzona ani zaprzeczona.
    assert wynik.zrzut_nowszy_niz_program is False
    assert "NOWSZY NIŻ TA INSTALACJA" not in wynik.komunikat


def test_ostrzezenie_o_wersji_jest_takze_przy_nieudanym_odtworzeniu(
    cfg, baza_z_ksiega, tmp_path, katalog_starej_instalacji
):
    """Ostrzeżenie o wersji ma się pojawić w komunikacie TAKŻE dla zrzutu,
    który sam w sobie się nie odtwarza — właściciel ma wiedzieć oba fakty
    naraz, nie tylko ten, który akurat trafił w pierwszą gałąź `if`.

    Zrzut z pustą tabelą `kpir_wpis` otwiera się normalnie, więc wersja jest
    czytelna i nowość jest potwierdzona (migracje 0006 i dalsze). Odtworzenie
    nie przechodzi przez rozbieżność wierszy, a komunikat łączy oba fakty.
    """
    zrzut = backup.zrob_snapshot(cfg, baza_z_ksiega)
    okaleczony = sqlite3.connect(zrzut)
    try:
        okaleczony.execute("DELETE FROM kpir_wpis")
        okaleczony.commit()
    finally:
        okaleczony.close()

    wynik = backup.probne_odtworzenie(
        cfg,
        zrzut,
        tmp_path / "probne",
        sciezka_bazy=baza_z_ksiega,
        katalog_migracji_znanych=katalog_starej_instalacji,
    )

    assert wynik.integralnosc == "ok"
    assert wynik.udane is False
    assert any("kpir_wpis" in r for r in wynik.rozbieznosci)
    assert wynik.zrzut_nowszy_niz_program is True
    assert "PRÓBNE ODTWORZENIE NIEUDANE" in wynik.komunikat
    assert "NOWSZY NIŻ TA INSTALACJA" in wynik.komunikat
    assert "0006_" in wynik.komunikat


def test_nieczytelna_baza_zrodlowa_nie_wywraca_sprawdzenia_kopii(cfg, baza_z_ksiega, tmp_path, monkeypatch):
    """Y14-08: uszkodzona ŻYWA baza nie może wywrócić sprawdzenia zrzutu wyjątkiem. Kopia jest dobra, więc wynik
    jest udany, a komunikat mówi, że porównania z bazą źródłową nie było.

    MUTACJA-DOWOD: usunięcie `except sqlite3.DatabaseError` wokół porównania — test czerwienieje wyjątkiem z
    `probne_odtworzenie`.
    """
    zrzut = backup.zrob_snapshot(cfg, baza_z_ksiega)
    prawdziwe = backup._policz_wiersze
    wywolania: list[int] = []

    def _druga_baza_uszkodzona(conn):
        wywolania.append(1)
        if len(wywolania) == 2:
            raise sqlite3.DatabaseError("database disk image is malformed")
        return prawdziwe(conn)

    monkeypatch.setattr(backup, "_policz_wiersze", _druga_baza_uszkodzona)

    wynik = backup.probne_odtworzenie(
        cfg, zrzut, tmp_path / "probne", sciezka_bazy=baza_z_ksiega
    )

    assert wynik.udane is True
    assert wynik.zrodlo_nieczytelne != ""
    assert "malformed" in wynik.zrodlo_nieczytelne
    assert "porównania" in wynik.komunikat
    assert "bazy źródłowej nie dało się odczytać" in wynik.komunikat
