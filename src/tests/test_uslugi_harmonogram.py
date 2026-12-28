"""Automat pobierania faktur — czy on w ogóle chodzi.

Sedno tych testów jest jedno: zarejestrowane zadanie i pobierające się
faktury to DWIE RÓŻNE RZECZY. Zadanie, które codziennie wywala się na
wygasłym tokenie, wygląda w Harmonogramie Windows identycznie jak
zadanie działające. Rozstrzyga dziennik zdarzeń, nie system.

Systemu tu nie ma — `zapytaj_system` jest wstrzykiwane, żeby dało się
odegrać także odpowiedź „nie wiem"."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import harmonogram
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

_TERAZ = datetime(2026, 8, 27, 9, 0, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zdarzenie(conn, operacja: str, kiedy: datetime) -> None:
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja) VALUES (?, ?, 'ksef_pull')",
        (kiedy.strftime("%Y-%m-%dT%H:%M:%S.000Z"), operacja),
    )
    conn.commit()


# Nazwa zadania podmiotu testowego — od niesie NIP, więc nie ma
#: już jednej wspólnej stałej, o którą wszyscy pytają.
_ZADANIE_TESTOWE = f"{harmonogram.PREFIKS_ZADANIA}-{NIP_TESTOWY}"


def _stan(conn, *, zadanie: bool | None = True, teraz: datetime = _TERAZ):
    return harmonogram.stan_automatu(
        conn,
        teraz=teraz,
        nazwa_zadania_podmiotu=_ZADANIE_TESTOWE,
        zapytaj_system=lambda: zadanie,
    )


def test_swiezy_pull_to_automat_w_porzadku(conn):
    _zdarzenie(conn, "ksef_pull_start", _TERAZ - timedelta(hours=2))
    _zdarzenie(conn, "ksef_pull_koniec", _TERAZ - timedelta(hours=2))

    stan = _stan(conn)
    assert stan.w_porzadku is True
    assert stan.dni_bez_pobrania == 0
    assert "Automat działa" in stan.komunikat


def test_zarejestrowane_zadanie_bez_pobran_to_awaria(conn):
    """Najważniejszy test w tym pliku. Zadanie jest, wyzwalacz jest,
    „ostatnie uruchomienie" w Harmonogramie jest — a faktur nie ma.
    Gdyby program pytał wyłącznie systemu, powiedziałby, że wszystko
    gra."""
    stan = _stan(conn, zadanie=True)

    assert stan.w_porzadku is False
    assert stan.ostatni_udany_pull is None
    assert "NIGDY" in stan.komunikat
    assert "zadanie może codziennie kończyć się" in stan.komunikat


def test_dwa_dni_ciszy_jeszcze_nie_alarmuje(conn):
    """Weekend i wyłączony komputer to nie awaria. Alarm, który dzwoni w
    każdy poniedziałek, przestaje być czytany."""
    _zdarzenie(conn, "ksef_pull_koniec", _TERAZ - timedelta(days=2))
    assert _stan(conn).w_porzadku is True


def test_ponad_prog_ciszy_alarmuje(conn):
    _zdarzenie(conn, "ksef_pull_koniec", _TERAZ - timedelta(days=harmonogram.PROG_MILCZENIA_DNI + 1))

    stan = _stan(conn)
    assert stan.w_porzadku is False
    assert stan.dni_bez_pobrania == harmonogram.PROG_MILCZENIA_DNI + 1


def test_pull_zaczety_i_nieskonczony_jest_wykryty(conn):
    """`ksef_pull_start` bez `ksef_pull_koniec` znaczy, że proces padł w
    trakcie rozmowy z KSeF. Wpis o zamiarze jest tam właśnie po to."""
    _zdarzenie(conn, "ksef_pull_koniec", _TERAZ - timedelta(days=1))
    _zdarzenie(conn, "ksef_pull_start", _TERAZ - timedelta(hours=1))

    stan = _stan(conn)
    assert stan.przerwany is True
    assert stan.w_porzadku is False, "świeży, ale przerwany pull to nie jest porządek"
    assert "NIE DOKOŃCZYŁ" in stan.komunikat


def test_brak_zadania_prowadzi_do_rejestracji(conn):
    stan = _stan(conn, zadanie=False)
    assert "NIE MA GO" in stan.komunikat
    assert "harmonogram pokaz" in stan.komunikat


def test_swiezy_pull_bez_zadania_w_systemie_nie_jest_automatem(conn):
    """Pull sprzed 2 godzin jest świeży, ale zadania nie ma w systemie, więc nic nie pobierze
    faktur po następnym starcie. Program nie może pokazać zielonego kafla ani „Automat działa”.
    Ręcznie: dni_bez_pobrania == 0, więc sam dziennik daje True; zadanie False ma to odwrócić.
    Kod sprzed poprawki: w_porzadku == True i komunikat zawiera „Automat działa”."""
    _zdarzenie(conn, "ksef_pull_start", _TERAZ - timedelta(hours=2))
    _zdarzenie(conn, "ksef_pull_koniec", _TERAZ - timedelta(hours=2))

    stan = _stan(conn, zadanie=False)

    assert stan.w_porzadku is False
    assert "Automat działa" not in stan.komunikat
    assert "harmonogram pokaz" in stan.komunikat
    assert "same się nie powtórzą" in stan.komunikat


def test_nieznany_stan_zadania_nie_dopisuje_ze_pobrania_sie_nie_powtorza(conn):
    """Schtasks nie odpowiedział (`None`), wczorajszy pobór się udał, a dzisiejszy start nie ma końca. Program nie wie,
    czy zadanie działa, więc zdania „same się nie powtórzą” nie wolno dopisać: to ocena, której program nie zna.
    Ręcznie: koniec poboru 26.08.2026, start 27.08.2026 o 07:00 UTC, czyli dwie godziny przed `_TERAZ`, bez końca.
    Kod sprzed poprawki dopisuje zdanie, bo dni bez pobrania (1) mieszczą się w progu."""
    _zdarzenie(conn, "ksef_pull_koniec", _TERAZ - timedelta(days=1))
    _zdarzenie(conn, "ksef_pull_start", _TERAZ - timedelta(hours=2))

    stan = _stan(conn, zadanie=None)

    assert stan.w_porzadku is False
    assert stan.przerwany is True
    assert "same się nie powtórzą" not in stan.komunikat


def test_nie_wiem_to_nie_to_samo_co_nie_ma(conn):
    """Brak `schtasks` (inny system, okrojony obraz Windows) nie może
    udawać odpowiedzi „zadania nie ma" — pierwsze wymaga sprawdzenia
    ręcznego, drugie rejestracji."""
    stan = _stan(conn, zadanie=None)
    assert stan.zadanie_w_systemie is None
    assert "nie udało się zapytać systemu" in stan.komunikat
    assert "NIE MA GO" not in stan.komunikat


def test_polecenie_ma_sciezki_tej_instalacji(tmp_path: Path):
    """Komenda z dokumentacji ma zaszytą cudzą ścieżkę i po przeniesieniu
    katalogu wskazuje nieistniejący interpreter. Ta ma wskazywać ten
    interpreter, którym program właśnie chodzi."""
    cfg = _cfg_podmiotu(tmp_path)

    tekst = harmonogram.polecenie_rejestracji(cfg, godzina="06:30")

    assert sys.executable in tekst
    assert "ksef pull --raport" in tekst
    # `--config` przed nazwą polecenia — argument globalny parsera CLI
    #: bez niego zadanie schodziłoby na szukanie
    # config.toml w górę od katalogu pakietu, czyli do cudzej bazy.
    assert f'-m eliczydlo --config "{cfg.plik_config}" ksef pull' in tekst
    assert "-At 06:30" in tekst
    assert harmonogram.nazwa_zadania(cfg) in tekst
    assert NIP_TESTOWY in tekst, "opis zadania ma mówić, czyją księgę zasila"
    assert "--srodowisko" not in tekst, (
        "bez jawnego wyboru zadanie ma brać środowisko z config.toml, "
        "a nie zamrażać je na zawsze w ustawieniach systemu"
    )


def _cfg_podmiotu(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def test_zadanie_windows_ma_ustawienia_nadrabiania_i_baterii(tmp_path: Path):
    """Bez `-Settings` zadanie nie nadrabia biegu z wyłączonego komputera i nie startuje na
    baterii, czyli nocna kopia nie powstaje wcale. Obie rejestracje (pull i kopia) mają je nie
    gubić po drodze."""
    cfg = _cfg_podmiotu(tmp_path)
    oczekiwane = (
        "New-ScheduledTaskSettingsSet -StartWhenAvailable "
        "-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries"
    )

    for tekst in (
        harmonogram.polecenie_rejestracji(cfg),
        harmonogram.polecenie_rejestracji_backupu(cfg),
    ):
        assert oczekiwane in tekst
        assert "-Trigger $wyzwalacz -Settings $ustawienia" in tekst


def test_pakiet_exe_wskazuje_cli_a_nie_okno_i_bez_flagi_m(tmp_path: Path, monkeypatch):
    """Z PyInstallera `sys.executable` to `eliczydlo-okno.exe` (bez konsoli). Zadanie ma
    uruchamiać CLI obok niego, bez `-m eliczydlo`, bo parser CLI tej flagi nie zna."""
    cfg = _cfg_podmiotu(tmp_path)
    okno = tmp_path / "eliczydlo" / "eliczydlo-okno.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(okno))

    tekst = harmonogram.polecenie_rejestracji(cfg)

    cli = okno.with_name("eliczydlo.exe")
    assert f"-Execute '{cli}'" in tekst
    assert f"-Argument '--config \"{cfg.plik_config}\" ksef pull --raport'" in tekst
    assert "-m eliczydlo" not in tekst
    assert "eliczydlo-okno.exe" not in tekst


def test_wybrane_srodowisko_ladnie_w_poleceniu(tmp_path: Path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )
    assert "--srodowisko test" in harmonogram.polecenie_rejestracji(
        cfg, srodowisko="test"
    )


# --- drugie zadanie: nocna kopia zapasowa ------------------------------
#
# Sedno jest to samo co przy pullu, tylko o jeden stopień gorsze:
# zadanie backupu zarejestrowane pod TĄ SAMĄ nazwą co pull nadpisałoby je
# bez pytania (`Register-ScheduledTask -TaskName`), a właściciel
# dowiedziałby się o tym dopiero przy odtwarzaniu księgi.

_ZADANIE_BACKUPU_TESTOWE = f"{harmonogram.PREFIKS_ZADANIA_BACKUP}-{NIP_TESTOWY}"


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def _zdarzenie_backupu(conn, kiedy: datetime) -> None:
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja) "
        "VALUES (?, 'backup_zrzut', 'backup')",
        (kiedy.strftime("%Y-%m-%dT%H:%M:%S.000Z"),),
    )
    conn.commit()


def _stan_obu(
    conn,
    *,
    szczegoly: dict[str, harmonogram.WynikZadaniaSystemu] | None = None,
    teraz: datetime = _TERAZ,
):
    dane = szczegoly or {}
    return harmonogram.stan_automatu(
        conn,
        teraz=teraz,
        nazwa_zadania_podmiotu=_ZADANIE_TESTOWE,
        nazwa_zadania_backupu_podmiotu=_ZADANIE_BACKUPU_TESTOWE,
        zapytaj_szczegoly=lambda nazwa: dane.get(
            nazwa, harmonogram.WynikZadaniaSystemu(istnieje=None)
        ),
    )


def test_polecenie_backupu_wola_backup_zrzut_a_nie_ksef_pull(tmp_path: Path):
    """Regresja, która kosztowałaby całą kopię zapasową: drugie zadanie
    uruchamiające `ksef pull` wyglądałoby w Harmonogramie jak backup i
    nigdy nie zrobiłoby kopii."""
    cfg = _cfg(tmp_path)

    tekst = harmonogram.polecenie_rejestracji_backupu(cfg)

    assert "backup zrzut" in tekst
    assert "ksef pull" not in tekst
    assert "--wyslij" in tekst
    assert f"-At {harmonogram.GODZINA_BACKUPU_DOMYSLNA}" in tekst


def test_polecenie_backupu_bez_wysylki_gdy_remote_jeszcze_nie_ma(tmp_path: Path):
    """Zadanie z `--wyslij` przed założeniem remote'u crypt kończy się
    błędem co noc, a codzienny błąd uczy ignorowania błędów."""
    assert "--wyslij" not in harmonogram.polecenie_rejestracji_backupu(
        _cfg(tmp_path), wyslij=False
    )


def test_nazwy_obu_zadan_sa_rozne_i_niosa_nip(tmp_path: Path):
    """`Register-ScheduledTask` z nazwą już istniejącą NADPISUJE zadanie
    bez pytania. Dwa zadania tego samego podmiotu muszą się różnić,
    ZANIM ktokolwiek wklei drugą komendę."""
    cfg = _cfg(tmp_path)

    pull = harmonogram.nazwa_zadania(cfg)
    backup = harmonogram.nazwa_zadania_backupu(cfg)

    assert pull != backup
    assert NIP_TESTOWY in backup
    assert "\\" not in backup, "ukośnik zakłada w Harmonogramie FOLDER, nie zadanie"
    assert f"-TaskName '{backup}'" in harmonogram.polecenie_rejestracji_backupu(cfg)
    assert f"-TaskName '{pull}'" in harmonogram.polecenie_rejestracji(cfg)


def test_polecenie_backupu_niesie_config_w_cudzyslowie(tmp_path: Path):
    """Katalog podmiotu potrafi mieć spację w nazwie (ma ją instalacja
    właściciela). Bez cudzysłowu argparse zobaczyłby dwa argumenty i
    zadanie kończyłoby się błędem parsera co noc."""
    cfg = Konfiguracja(
        katalog_glowny=tmp_path / "katalog ze spacja",
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )

    tekst = harmonogram.polecenie_rejestracji_backupu(cfg)

    assert f'--config "{cfg.plik_config}" backup zrzut' in tekst
    assert f"-WorkingDirectory '{cfg.katalog_glowny}'" in tekst


def test_cisza_backupu_nie_udaje_ciszy_pulla(conn):
    """OSOBNE pola. Świeży pull i brak
    jakiegokolwiek zrzutu mają dać `w_porzadku` prawdziwe, a
    `backup_w_porzadku` fałszywe — inaczej pulpit skłamałby o KSeF
    zdaniem policzonym z backupu."""
    _zdarzenie(conn, "ksef_pull_start", _TERAZ - timedelta(hours=2))
    _zdarzenie(conn, "ksef_pull_koniec", _TERAZ - timedelta(hours=2))

    stan = _stan_obu(conn)

    assert stan.w_porzadku is True
    assert stan.backup_w_porzadku is False
    assert stan.dni_bez_pobrania == 0
    assert stan.dni_bez_backupu is None
    assert "NIGDY" in stan.komunikat_backupu


def test_wylaczony_timer_pobrania_nie_jest_porzadkiem(conn):
    """Timer zainstalowany, ale nie włączony, po restarcie nie pobierze faktur, więc świeży
    pull to jeszcze nie porządek. `None` (nie pytano systemu) tej oceny nie zmienia."""
    _zdarzenie(conn, "ksef_pull_start", _TERAZ - timedelta(hours=2))
    _zdarzenie(conn, "ksef_pull_koniec", _TERAZ - timedelta(hours=2))
    wylaczony = harmonogram.WynikZadaniaSystemu(
        istnieje=True, system=harmonogram.SYSTEM_SYSTEMD, wlaczony=False
    )

    stan = _stan_obu(conn, szczegoly={_ZADANIE_TESTOWE: wylaczony})

    assert stan.w_porzadku is False
    assert "NIE WŁĄCZONE" in stan.komunikat
    assert "Automat działa" not in stan.komunikat
    assert "nie pobierają" not in stan.komunikat

    nieznany = harmonogram.WynikZadaniaSystemu(
        istnieje=True, system=harmonogram.SYSTEM_SYSTEMD, wlaczony=None
    )
    assert _stan_obu(conn, szczegoly={_ZADANIE_TESTOWE: nieznany}).w_porzadku is True


def test_wylaczony_timer_kopii_nie_jest_porzadkiem_i_nazywa_kopie(conn):
    _zdarzenie_backupu(conn, _TERAZ - timedelta(hours=6))
    wylaczony = harmonogram.WynikZadaniaSystemu(
        istnieje=True, system=harmonogram.SYSTEM_SYSTEMD, wlaczony=False
    )

    stan = _stan_obu(conn, szczegoly={_ZADANIE_BACKUPU_TESTOWE: wylaczony})

    assert stan.backup_w_porzadku is False
    assert "Kopia zapasowa powstaje" not in stan.komunikat_backupu
    assert "kopii zapasowej sam" in stan.komunikat_backupu
    assert "pobrania" not in stan.komunikat_backupu


def test_brak_zadania_kopii_w_systemie_nie_jest_porzadkiem_nawet_przy_swiezym_zrzucie(conn):
    """Zrzut sprzed 6 godzin, a zadanie kopii nie istnieje w systemie. Kopia nie powtórzy się sama, więc
    `backup_w_porzadku` ma być fałszywe i komunikat ma o tym mówić. Ręcznie: zrzut 27.08.2026 o 03:00 UTC, czyli
    6 godzin przed `_TERAZ`, a zadanie nie istnieje (0 dni bez zrzutu, próg 3 dni). Gdyby warunek
    `zadanie_backupu_w_systemie is not False` zniknął z `backup_w_porzadku`, ten test by padł, bo świeży zrzut dałby True."""
    _zdarzenie_backupu(conn, _TERAZ - timedelta(hours=6))
    brak = harmonogram.WynikZadaniaSystemu(istnieje=False)

    stan = _stan_obu(conn, szczegoly={_ZADANIE_BACKUPU_TESTOWE: brak})

    assert stan.backup_w_porzadku is False
    assert "Kopie są, ale same się nie powtórzą." in stan.komunikat_backupu


def test_cisza_pulla_nie_udaje_ciszy_backupu(conn):
    """Odwrotnie: świeży backup i milczący pull. Gdyby oba stany dzieliły
    pola, `ostrzezenie_dla_pulpitu` przestałoby ostrzegać o KSeF."""
    _zdarzenie_backupu(conn, _TERAZ - timedelta(hours=6))

    stan = _stan_obu(conn)

    assert stan.backup_w_porzadku is True
    assert stan.w_porzadku is False
    assert harmonogram.ostrzezenie_dla_pulpitu(conn, teraz=_TERAZ) is not None, (
        "pulpit przestał ostrzegać o KSeF, bo zobaczył świeży backup"
    )


def test_nieudana_wysylka_kopii_nie_jest_sprawnym_backupem(conn):
    """Zrzut powstaje co noc, a wysyłka pada: kopia leży tylko obok bazy."""

    def wysylka(operacja: str, ts: datetime) -> None:
        conn.execute(
            "INSERT INTO dziennik_zdarzen (operacja, ts, encja) VALUES (?, ?, 'backup')",
            (operacja, ts.strftime("%Y-%m-%dT%H:%M:%S.000Z")),
        )

    _zdarzenie_backupu(conn, _TERAZ - timedelta(hours=6))
    wysylka("backup_wyslij.nieudana", _TERAZ - timedelta(hours=5))
    stan = _stan_obu(conn)
    assert stan.backup_w_porzadku is False
    assert "wysyłka kopii" in stan.komunikat_backupu

    wysylka("backup_wyslij", _TERAZ - timedelta(hours=4))
    assert _stan_obu(conn).backup_w_porzadku is True


def test_prog_ciszy_backupu_to_trzy_dni(conn):
    """Trzy dni bez zrzutu to jeszcze w porządku, cztery to już cisza."""
    _zdarzenie_backupu(
        conn, _TERAZ - timedelta(days=harmonogram.PROG_MILCZENIA_BACKUPU_DNI)
    )
    assert _stan_obu(conn).backup_w_porzadku is True

    conn.execute("DELETE FROM dziennik_zdarzen WHERE operacja = 'backup_zrzut'")
    _zdarzenie_backupu(
        conn, _TERAZ - timedelta(days=harmonogram.PROG_MILCZENIA_BACKUPU_DNI + 1)
    )
    assert _stan_obu(conn).backup_w_porzadku is False


def test_ostatni_wynik_zadania_dociera_do_stanu(conn):
    """Kod z pola „Last Result" jest jedynym śladem, gdy program w ogóle
    nie wystartował: dziennik milczy wtedy tak samo jak przy braku
    zadania, a to dwie różne diagnozy."""
    stan = _stan_obu(
        conn,
        szczegoly={
            _ZADANIE_TESTOWE: harmonogram.WynikZadaniaSystemu(
                istnieje=True, ostatni_wynik=0
            ),
            _ZADANIE_BACKUPU_TESTOWE: harmonogram.WynikZadaniaSystemu(
                istnieje=True, ostatni_wynik=1
            ),
        },
    )

    assert stan.ostatni_wynik_pulla == 0
    assert stan.ostatni_wynik_backupu == 1
    assert "1 (BŁĄD)" in stan.komunikat_backupu
    assert "0 (sukces)" in stan.komunikat


def test_kody_trwania_i_braku_uruchomienia_nie_sa_bledem(conn):
    """267009 (0x41301) to „zadanie właśnie trwa”, 267011 (0x41303) to „jeszcze nie
    było uruchomione”. Oba znaczą oczekiwanie, nie porażkę, więc komunikaty nie mogą
    zawierać „BŁĄD”. Kod 1 nadal jest błędem (test wyżej)."""
    stan = _stan_obu(
        conn,
        szczegoly={
            _ZADANIE_TESTOWE: harmonogram.WynikZadaniaSystemu(
                istnieje=True, ostatni_wynik=267011
            ),
            _ZADANIE_BACKUPU_TESTOWE: harmonogram.WynikZadaniaSystemu(
                istnieje=True, ostatni_wynik=267009
            ),
        },
    )

    assert "267011 (jeszcze nie było uruchomione)." in stan.komunikat
    assert "267009 (zadanie właśnie trwa)." in stan.komunikat_backupu
    assert "BŁĄD" not in stan.komunikat
    assert "BŁĄD" not in stan.komunikat_backupu
    # Zadanie, które czeka albo właśnie trwa, nie dostaje rady ręcznego uruchomienia ani zdania o błędzie.
    assert "Uruchom `ksef pull`" not in stan.komunikat
    assert "Uruchom `backup zrzut`" not in stan.komunikat_backupu
    assert "codziennie kończyć się błędem" not in stan.komunikat
    assert "codziennie kończyć się błędem" not in stan.komunikat_backupu


def test_bez_pytania_o_backup_pola_backupu_sa_puste(conn, monkeypatch):
    """Wołający, którzy pytają wyłącznie o KSeF (pulpit, Diagnostyka), nie
    mają zacząć uruchamiać drugiego `schtasks` na każdym odświeżeniu.

    Pusta nazwa zadania backupu nie może dojść do `zapytaj_schtasks_szczegoly`:
    atrapa rzuca AssertionError, więc bez strażnika `if not nazwa_zadania_backupu_podmiotu`
    test pada zamiast przechodzić przez `OSError` bez `schtasks` na Linuksie."""

    def nie_pytaj_o_pusta_nazwe(nazwa: str) -> harmonogram.WynikZadaniaSystemu:
        raise AssertionError(f"pytano o zadanie backupu z nazwą {nazwa!r}, a nazwy nie ma")

    monkeypatch.setattr(harmonogram, "zapytaj_schtasks_szczegoly", nie_pytaj_o_pusta_nazwe)
    stan = _stan(conn)

    assert stan.nazwa_zadania_backupu == ""
    assert stan.zadanie_backupu_w_systemie is None
    assert stan.ostatni_wynik_backupu is None


def test_ostatni_wynik_czytany_z_wyjscia_schtasks_po_angielsku():
    """Wyjście zmierzone na prawdziwym Windows (zadanie harmonogramu
    `EliczydloKsefPull-1122003017`): nagłówki po angielsku, mimo że
    komunikaty błędów `schtasks` idą po polsku w cp852."""
    wyjscie = (
        b"\r\nFolder: \\\r\n"
        b"TaskName:                             \\EliczydloKsefPull-1122003017\r\n"
        b"Status:                               Ready\r\n"
        b"Last Run Time:                        5.09.2026 21:47:32\r\n"
        b"Last Result:                          0\r\n"
    )
    assert harmonogram._ostatni_wynik_z_listy(wyjscie) == 0


def test_ostatni_wynik_czytany_z_wyjscia_po_polsku():
    """Ta sama maszyna po zmianie języka systemu ma dać tę samą liczbę."""
    wyjscie = (
        "Stan:                                 Gotowe\r\n"
        "Ostatni wynik:                        267011\r\n"
    ).encode("cp852")
    assert harmonogram._ostatni_wynik_z_listy(wyjscie) == 267011


def test_nieznany_uklad_wyjscia_daje_none_a_nie_zero():
    """`0` znaczy „ostatnie uruchomienie się udało". Zmyślone byłoby
    dokładnie tym fałszywym zielonym, który ten moduł ma likwidować."""
    assert harmonogram._ostatni_wynik_z_listy(b"Status: Ready\r\n") is None
    assert harmonogram._ostatni_wynik_z_listy(b"Last Result: brak\r\n") is None


def test_pulpit_ostrzega_o_pobraniu_starszym_niz_prog(conn):
    """Ostatni udany pull 4 dni przed `_TERAZ` (27.08.2026 09:00Z) to 23.08.2026 09:00Z.
    Ręcznie: od 23.08 do 27.08 jest 4 dni, a to więcej niż PROG_MILCZENIA_DNI (3), więc pulpit podaje liczbę dni i datę."""
    _zdarzenie(conn, "ksef_pull_start", _TERAZ - timedelta(days=4))
    _zdarzenie(conn, "ksef_pull_koniec", _TERAZ - timedelta(days=4))

    ostrzezenie = harmonogram.ostrzezenie_dla_pulpitu(conn, teraz=_TERAZ)

    assert ostrzezenie == (
        "Faktury kosztowe nie pobrały się od 4 dni (ostatnio 2026-08-23)."
    )


def test_pulpit_ostrzega_o_pobraniu_przerwanym_w_trakcie(conn):
    """`ksef_pull_start` bez `ksef_pull_koniec`: proces padł w rozmowie z KSeF. Pulpit mówi o przerwaniu,
    a nie o braku pobrań od dni, bo sam start jest świeży."""
    _zdarzenie(conn, "ksef_pull_start", _TERAZ - timedelta(hours=1))

    ostrzezenie = harmonogram.ostrzezenie_dla_pulpitu(conn, teraz=_TERAZ)

    assert ostrzezenie == (
        "Pobieranie faktur z KSeF przerwało się w trakcie — uruchom "
        "`ksef pull` i sprawdź, na czym staje."
    )


def test_pull_w_toku_po_wczorajszym_koncu_nie_jest_przerwany(conn):
    """Koniec pobrania dzień przed `_TERAZ`, start minutę przed nim. Otwarty start
    młodszy niż 30 minut to pobieranie, które trwa, a nie przerwane.
    Ręcznie: 1 min < 30 min, więc `trwa` i nie `przerwany`; dni od końca to 1, czyli w progu 3 dni."""
    _zdarzenie(conn, "ksef_pull_koniec", _TERAZ - timedelta(days=1))
    _zdarzenie(conn, "ksef_pull_start", _TERAZ - timedelta(minutes=1))

    stan = _stan(conn)
    assert stan.trwa is True
    assert stan.przerwany is False
    assert harmonogram.ostrzezenie_dla_pulpitu(conn, teraz=_TERAZ) is None


def test_pull_w_toku_bez_udanego_pobrania_mowi_od_kiedy_trwa(conn):
    """Sam start minutę przed `_TERAZ` (09:00 UTC), bez udanego pobrania. Pulpit i komunikat
    mówią, od kiedy pobranie trwa (08:59 UTC), a nie „przerwało się” ani „NIGDY”.
    Zadanie wciąż pracuje, więc komunikat nie każe uruchamiać `ksef pull` ręcznie."""
    _zdarzenie(conn, "ksef_pull_start", _TERAZ - timedelta(minutes=1))

    stan = _stan(conn)
    assert harmonogram.ostrzezenie_dla_pulpitu(conn, teraz=_TERAZ) == "Pobieranie trwa od 08:59 UTC."
    assert "Pobieranie trwa od 08:59 UTC." in stan.komunikat
    assert "Uruchom `ksef pull`" not in stan.komunikat


def test_pulpit_bez_zadnego_pobrania_mowi_nigdy(conn):
    """Pusty dziennik pulla to gałąź NIGDY, nie „brak ostrzeżenia”."""
    ostrzezenie = harmonogram.ostrzezenie_dla_pulpitu(conn, teraz=_TERAZ)

    assert ostrzezenie == (
        "Faktury kosztowe NIGDY nie były pobrane z KSeF. Niepobrana "
        "faktura to nieodliczony VAT i niezaksięgowany koszt."
    )


def test_pulpit_przy_swiezym_pobraniu_milczy(conn):
    """Zdrowy stan (pull 2 godziny temu, bez przerwania) to brak ostrzeżenia: `None`."""
    _zdarzenie(conn, "ksef_pull_start", _TERAZ - timedelta(hours=2))
    _zdarzenie(conn, "ksef_pull_koniec", _TERAZ - timedelta(hours=2))

    assert harmonogram.ostrzezenie_dla_pulpitu(conn, teraz=_TERAZ) is None


def test_zamrozony_program_zadania_wola_konsolowe_cli_bez_m(tmp_path: Path, monkeypatch):
    """Pod PyInstallerem `sys.executable` to `eliczydlo-okno.exe` albo `eliczydlo.exe`, a ten drugi
    sam jest CLI. Zadanie z `-m eliczydlo` kończyło się kodem 2 z argparse, więc nocna kopia i
    pobieranie faktur nigdy nie ruszały. Zadanie ma wskazać konsolowy `eliczydlo.exe` obok okna
    i nie nieść `-m`."""
    import sys

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/opt/eliczydlo/eliczydlo-okno.exe")
    cfg = _cfg(tmp_path)

    pull = harmonogram.polecenie_rejestracji(cfg, godzina="06:30")
    backup = harmonogram.polecenie_rejestracji_backupu(cfg)

    assert "-m eliczydlo" not in pull and "-m eliczydlo" not in backup
    konsolowy = Path("/opt/eliczydlo/eliczydlo.exe")
    assert f"-Execute '{konsolowy}'" in pull
    assert f"-Execute '{konsolowy}'" in backup
    assert f"-Argument '--config \"{cfg.plik_config}\" ksef pull --raport'" in pull
    assert f"-Argument '--config \"{cfg.plik_config}\" backup zrzut --wyslij'" in backup


def test_zamrozony_program_bez_jawnego_python_nie_zmienia_interpretera_venv(tmp_path: Path, monkeypatch):
    """Jawny `python` (venv) wygrywa z zamrożeniem: zadanie dalej woła `-m eliczydlo`."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/opt/eliczydlo/eliczydlo-okno.exe")
    cfg = _cfg(tmp_path)
    python = Path("/usr/local/lib/eliczydlo/venv/bin/python")

    tekst = harmonogram.polecenie_rejestracji(cfg, python=python)

    assert f"-Execute '{python}'" in tekst
    assert f"-Argument '-m eliczydlo --config \"{cfg.plik_config}\" ksef pull" in tekst
