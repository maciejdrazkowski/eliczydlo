"""`[harmonogram] system`: `schtasks` (laptop) albo timer systemd (serwer).

`systemctl` nie jest tu
wołany naprawdę: `subprocess.run` jest podmieniony na atrapę zwracającą
bajty w formacie `systemctl show` (bloki `KLUCZ=wartość` rozdzielone pustą
linią), więc testy biegną tak samo na Windows i na Linuksie.
"""

from __future__ import annotations

import sqlite3
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import diagnostyka, harmonogram
from tests.stare_fikstury import NIP_TESTOWY


def _cfg(tmp_path: Path, system: str | None) -> Konfiguracja:
    dane: dict[str, object] = {
        "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
        "ksef": {"srodowisko_domyslne": "test"},
    }
    if system is not None:
        dane["harmonogram"] = {"system": system}
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


class _AtrapaSystemctl:
    def __init__(self, stdout: bytes, returncode: int = 0) -> None:
        self.stdout = stdout
        self.returncode = returncode
        self.wywolania: list[Sequence[str]] = []

    def __call__(self, argv: Sequence[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        self.wywolania.append(argv)
        return subprocess.CompletedProcess(argv, self.returncode, stdout=self.stdout, stderr=b"")


def _wyjscie(timer: dict[str, str], usluga: dict[str, str]) -> bytes:
    def blok(d: dict[str, str]) -> str:
        return "".join(f"{k}={v}\n" for k, v in d.items())

    return (blok(timer) + "\n" + blok(usluga)).encode("utf-8")


# --- reguła 5 --------------------------------------------------------------


def test_brak_klucza_system_to_odmowa(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, None)
    with pytest.raises(KonfiguracjaError, match=r"\[harmonogram\] system"):
        harmonogram.nazwa_zadania(cfg)
    with pytest.raises(KonfiguracjaError, match=r"\[harmonogram\] system"):
        harmonogram.polecenie_rejestracji(cfg)
    with pytest.raises(KonfiguracjaError, match=r"\[harmonogram\] system"):
        harmonogram.zapytaj_szczegoly_zadania(cfg, "cokolwiek")


def test_nieznany_system_to_odmowa(tmp_path: Path) -> None:
    with pytest.raises(KonfiguracjaError, match="cron"):
        harmonogram.nazwa_zadania(_cfg(tmp_path, "cron"))


# --- nazwy i unity -----------------------------------------------------------


def test_nazwy_jednostek_systemd_niosa_nip_i_sa_rozne(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, harmonogram.SYSTEM_SYSTEMD)
    assert harmonogram.nazwa_zadania(cfg) == f"eliczydlo-ksef-pull-{NIP_TESTOWY}"
    assert harmonogram.nazwa_zadania_backupu(cfg) == f"eliczydlo-backup-{NIP_TESTOWY}"


def test_schtasks_zostawia_dotychczasowe_nazwy(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, harmonogram.SYSTEM_SCHTASKS)
    assert harmonogram.nazwa_zadania(cfg) == f"EliczydloKsefPull-{NIP_TESTOWY}"
    assert "Register-ScheduledTask" in harmonogram.polecenie_rejestracji(cfg)


def test_polecenie_rejestracji_systemd_to_wskazowka_bez_jednostek(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, harmonogram.SYSTEM_SYSTEMD)

    tekst = harmonogram.polecenie_rejestracji(cfg, godzina="07:00")

    nazwa = f"eliczydlo-ksef-pull-{NIP_TESTOWY}"
    assert "Register-ScheduledTask" not in tekst
    assert "/etc/systemd/system" not in tekst
    assert "LoadCredentialEncrypted" not in tekst
    assert "deploy/instaluj.sh" in tekst
    assert f"systemctl daemon-reload && systemctl enable --now {nazwa}.timer" in tekst


def test_wskazowka_systemd_nie_wypisuje_zamiennika_utwardzenia(tmp_path: Path) -> None:
    """Zamiennik bez NetworkNamespacePath i IPAddressDeny nadpisałby utwardzone
    jednostki z deploy/ (C215#5). Wydruk niesie tylko wskazówkę i włączenie timera."""
    cfg = _cfg(tmp_path, harmonogram.SYSTEM_SYSTEMD)

    tekst = harmonogram.polecenie_rejestracji_backupu(cfg, godzina="03:00")

    assert f"systemctl enable --now eliczydlo-backup-{NIP_TESTOWY}.timer" in tekst
    assert "backup zrzut --wyslij" not in tekst
    for zakazane in ("[Service]", "[Timer]", "ExecStart=", "OnCalendar=", "NetworkNamespacePath=", "IPAddressDeny="):
        assert zakazane not in tekst


def test_usluga_nie_biegla_w_tym_uruchomieniu_nie_daje_zera(monkeypatch: pytest.MonkeyPatch) -> None:
    """Po restarcie systemu `Result=success` i `ExecMainStatus=0` są wartościami domyślnymi,
    a `LastTriggerUSec` zostaje (`Persistent=true`). Nocny bieg, który padł przed restartem,
    nie może pokazać zera (sukcesu). Brak `ExecMainStartTimestamp` to brak wyniku (C215#8)."""
    monkeypatch.setattr(
        harmonogram.subprocess,
        "run",
        _AtrapaSystemctl(
            _wyjscie(
                {
                    "LoadState": "loaded",
                    "UnitFileState": "enabled",
                    "ActiveState": "active",
                    "LastTriggerUSec": "Mon 2026-12-21 03:00:01 CET",
                },
                {
                    "LoadState": "loaded",
                    "Result": "success",
                    "ExecMainStatus": "0",
                    "ExecMainStartTimestamp": "",
                },
            )
        ),
    )

    wynik = harmonogram.zapytaj_systemd_szczegoly("eliczydlo-backup-1")

    assert (wynik.istnieje, wynik.ostatni_wynik) == (True, None)


def test_timer_zainstalowany_bez_enable_nie_jest_wlaczony(monkeypatch: pytest.MonkeyPatch) -> None:
    """Timer z `LoadState=loaded`, ale `UnitFileState=disabled`, jest w systemie, a nie
    odpali się po restarcie. Program nie może go liczyć jak działającego (C215#9)."""
    monkeypatch.setattr(
        harmonogram.subprocess,
        "run",
        _AtrapaSystemctl(
            _wyjscie(
                {
                    "LoadState": "loaded",
                    "UnitFileState": "disabled",
                    "ActiveState": "inactive",
                    "LastTriggerUSec": "n/a",
                },
                {"LoadState": "loaded", "Result": "success", "ExecMainStatus": "0"},
            )
        ),
    )

    wynik = harmonogram.zapytaj_systemd_szczegoly("eliczydlo-ksef-pull-1")

    assert (wynik.istnieje, wynik.wlaczony) == (True, False)


def test_komunikat_niewlaczonego_timera_podaje_polecenie_wlaczenia(conn: sqlite3.Connection) -> None:
    stan = harmonogram.stan_automatu(
        conn,
        teraz=datetime.now(UTC),
        nazwa_zadania_podmiotu="eliczydlo-ksef-pull-1",
        zapytaj_szczegoly=lambda _n: harmonogram.WynikZadaniaSystemu(
            istnieje=True, system=harmonogram.SYSTEM_SYSTEMD, wlaczony=False
        ),
    )
    assert "NIE WŁĄCZONE" in stan.komunikat
    assert "systemctl enable --now eliczydlo-ksef-pull-1.timer" in stan.komunikat
    assert "zarejestrowane w systemie" not in stan.komunikat


def test_zrzut_bez_udanej_wysylki_do_celu_nie_jest_kopia_poza_dyskiem(conn: sqlite3.Connection) -> None:
    """Cel poza komputerem jest aktywny, a zrzut z 21.12.2026 03:00 UTC nie ma po sobie
    `backup_wyslij`, więc leży tylko na tym dysku. Dni bez kopii: 1 (teraz 22.12 05:00)."""
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, dane_po) VALUES (?, ?, ?)",
        ("2026-12-21T03:00:00+00:00", "backup_zrzut", '{"plik": "zrzut-21.db"}'),
    )

    stan = harmonogram.stan_automatu(
        conn,
        teraz=datetime(2026, 12, 22, 5, 0, tzinfo=UTC),
        nazwa_zadania_podmiotu="eliczydlo-ksef-pull-1",
        zapytaj_szczegoly=lambda _n: harmonogram.WynikZadaniaSystemu(
            istnieje=True, system=harmonogram.SYSTEM_SYSTEMD
        ),
        wysylka_wymagana=True,
    )

    assert stan.dni_bez_backupu == 1
    assert stan.backup_w_porzadku is False
    assert "nie został wysłany do celu" in stan.komunikat_backupu
    assert "Kopia zapasowa powstaje" not in stan.komunikat_backupu


def test_zrzut_po_udanej_wysylce_to_kopia_poza_dyskiem(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, dane_po) VALUES (?, ?, ?)",
        ("2026-12-21T03:00:00+00:00", "backup_zrzut", '{"plik": "zrzut-21.db"}'),
    )
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, dane_po) VALUES (?, ?, ?)",
        (
            "2026-12-21T03:00:05+00:00",
            "backup_wyslij",
            '{"zrzut": "zrzut-21.db", "wyslane_do": ["gdrive-crypt"]}',
        ),
    )

    stan = harmonogram.stan_automatu(
        conn,
        teraz=datetime(2026, 12, 22, 5, 0, tzinfo=UTC),
        nazwa_zadania_podmiotu="eliczydlo-ksef-pull-1",
        zapytaj_szczegoly=lambda _n: harmonogram.WynikZadaniaSystemu(
            istnieje=True, system=harmonogram.SYSTEM_SYSTEMD
        ),
        wysylka_wymagana=True,
    )

    assert stan.wysylka_kopii_zalegla is False
    assert stan.backup_w_porzadku is True


# --- systemctl show ------------------------------------------------------


def test_timer_po_udanym_biegu_to_istnieje_i_wynik_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    atrapa = _AtrapaSystemctl(
        _wyjscie(
            {"LoadState": "loaded", "LastTriggerUSec": "Wed 2026-09-30 07:00:01 CEST"},
            {"LoadState": "loaded", "Result": "success", "ExecMainStatus": "0",
             "ExecMainStartTimestamp": "Wed 2026-09-30 07:00:02 CEST"},
        )
    )
    monkeypatch.setattr(harmonogram.subprocess, "run", atrapa)

    wynik = harmonogram.zapytaj_systemd_szczegoly("eliczydlo-ksef-pull-1")

    assert (wynik.istnieje, wynik.ostatni_wynik, wynik.system) == (True, 0, "systemd")
    argv = list(atrapa.wywolania[0])
    assert argv[:4] == [
        "systemctl",
        "show",
        "eliczydlo-ksef-pull-1.timer",
        "eliczydlo-ksef-pull-1.service",
    ]


def test_brak_timera_to_nie_ma(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        harmonogram.subprocess,
        "run",
        _AtrapaSystemctl(_wyjscie({"LoadState": "not-found"}, {"LoadState": "not-found"})),
    )
    wynik = harmonogram.zapytaj_systemd_szczegoly("x")
    assert wynik.istnieje is False
    assert wynik.ostatni_wynik is None


def test_timer_nigdy_nie_uruchomiony_to_wynik_nieznany(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        harmonogram.subprocess,
        "run",
        _AtrapaSystemctl(
            _wyjscie(
                {"LoadState": "loaded", "LastTriggerUSec": "n/a"},
                {"Result": "success", "ExecMainStatus": "0"},
            )
        ),
    )
    wynik = harmonogram.zapytaj_systemd_szczegoly("x")
    assert (wynik.istnieje, wynik.ostatni_wynik) == (True, None)


def test_bieg_z_bledem_niesie_kod(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        harmonogram.subprocess,
        "run",
        _AtrapaSystemctl(
            _wyjscie(
                {"LoadState": "loaded", "LastTriggerUSec": "Wed 2026-09-30 07:00:01 CEST"},
                {"Result": "exit-code", "ExecMainStatus": "2",
                 "ExecMainStartTimestamp": "Wed 2026-09-30 07:00:02 CEST"},
            )
        ),
    )
    assert harmonogram.zapytaj_systemd_szczegoly("x").ostatni_wynik == 2


def test_porazka_bez_kodu_nie_udaje_sukcesu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        harmonogram.subprocess,
        "run",
        _AtrapaSystemctl(
            _wyjscie(
                {"LoadState": "loaded", "LastTriggerUSec": "Wed 2026-09-30 07:00:01 CEST"},
                {"Result": "timeout", "ExecMainStatus": "0",
                 "ExecMainStartTimestamp": "Wed 2026-09-30 07:00:02 CEST"},
            )
        ),
    )
    assert harmonogram.zapytaj_systemd_szczegoly("x").ostatni_wynik is None


def test_brak_systemctl_to_nie_wiem(monkeypatch: pytest.MonkeyPatch) -> None:
    def brak(*_a: object, **_k: object) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError("systemctl")

    monkeypatch.setattr(harmonogram.subprocess, "run", brak)
    assert harmonogram.zapytaj_systemd_szczegoly("x").istnieje is None


def test_niezerowy_kod_systemctl_to_nie_wiem(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        harmonogram.subprocess, "run", _AtrapaSystemctl(b"Failed to connect to bus\n", 1)
    )
    assert harmonogram.zapytaj_systemd_szczegoly("x").istnieje is None


# --- od strony odbiorcy: komunikat i Diagnostyka -------------------------


@pytest.fixture
def conn() -> sqlite3.Connection:
    polaczenie = sqlite3.connect(":memory:")
    polaczenie.execute(
        "CREATE TABLE dziennik_zdarzen (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, operacja TEXT, dane_po TEXT)"
    )
    return polaczenie


def test_komunikat_systemd_nie_mowi_o_harmonogramie_windows(conn: sqlite3.Connection) -> None:
    stan = harmonogram.stan_automatu(
        conn,
        teraz=datetime.now(UTC),
        nazwa_zadania_podmiotu="eliczydlo-ksef-pull-1",
        zapytaj_szczegoly=lambda _n: harmonogram.WynikZadaniaSystemu(
            istnieje=False, system=harmonogram.SYSTEM_SYSTEMD
        ),
    )
    assert "timerach systemd" in stan.komunikat
    assert "Windows" not in stan.komunikat


def test_diagnostyka_przy_systemd_pyta_systemctl(
    tmp_path: Path, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytane: list[str] = []

    def systemctl(nazwa: str) -> harmonogram.WynikZadaniaSystemu:
        pytane.append(nazwa)
        return harmonogram.WynikZadaniaSystemu(
            istnieje=True, ostatni_wynik=0, system=harmonogram.SYSTEM_SYSTEMD
        )

    def schtasks(_nazwa: str) -> bool | None:
        raise AssertionError("serwer nie może pytać schtasks")

    monkeypatch.setattr(harmonogram, "zapytaj_systemd_szczegoly", systemctl)
    monkeypatch.setattr(harmonogram, "zapytaj_schtasks", schtasks)
    cfg = _cfg(tmp_path, harmonogram.SYSTEM_SYSTEMD)

    stan = diagnostyka.stan_systemu(cfg, conn, teraz=datetime.now(UTC), pytaj_system=True)

    assert pytane == [f"eliczydlo-ksef-pull-{NIP_TESTOWY}"]
    assert stan.automat.zadanie_w_systemie is True
    assert stan.automat_blad == ""


def test_diagnostyka_bez_klucza_harmonogramu_izoluje_odmowe(
    tmp_path: Path, conn: sqlite3.Connection
) -> None:
    cfg = _cfg(tmp_path, None)

    stan = diagnostyka.stan_systemu(cfg, conn, teraz=datetime.now(UTC), pytaj_system=True)

    assert "[harmonogram] system" in stan.automat_blad


# --- CLI: `harmonogram pokaz` ---------------------------------------------


def _config_na_dysku(tmp_path: Path, system: str | None) -> Path:
    linia_systemu = f'[harmonogram]\nsystem = "{system}"\n' if system else ""
    plik = tmp_path / "config.toml"
    # `main` wczytuje config przez `wczytaj`, który wymaga [sciezki] baza_danych przy każdym starcie.
    plik.write_text(
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n\n'
        '[sciezki]\nbaza_danych = "dane/eliczydlo.db"\n\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n\n' + linia_systemu,
        encoding="utf-8",
    )
    return plik


def test_cli_pokaz_systemd_drukuje_unity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from eliczydlo.__main__ import main

    kod = main(["--config", str(_config_na_dysku(tmp_path, "systemd")), "harmonogram", "pokaz"])

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "/etc/systemd/system" not in wyjscie
    assert "deploy/instaluj.sh" in wyjscie
    assert f"systemctl enable --now eliczydlo-ksef-pull-{NIP_TESTOWY}.timer" in wyjscie
    assert f"systemctl enable --now eliczydlo-backup-{NIP_TESTOWY}.timer" in wyjscie
    assert "PowerShell" not in wyjscie
    assert "Register-ScheduledTask" not in wyjscie
    assert "SERWERA" in wyjscie
    assert "Na stanowisku z Linuksem" in wyjscie
    assert "rclone listremotes" not in wyjscie


def test_cli_pokaz_bez_klucza_odmawia(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from eliczydlo.__main__ import main

    kod = main(["--config", str(_config_na_dysku(tmp_path, None)), "harmonogram", "pokaz"])

    assert kod == 1
    assert "[harmonogram] system" in capsys.readouterr().out


def test_cli_sprawdz_przy_systemd_pyta_systemctl_nie_schtasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Od strony odbiorcy: `harmonogram sprawdz` na serwerze woła
    dyspozytor, a nie `schtasks` na sztywno."""
    from eliczydlo.__main__ import main

    (tmp_path / "dane").mkdir()
    plik = tmp_path / "config.toml"
    plik.write_text(
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[harmonogram]\nsystem = "systemd"\n'
        "[baza]\nmigracja_przy_starcie = true\n",
        encoding="utf-8",
    )
    pytane: list[str] = []

    def systemctl(nazwa: str) -> harmonogram.WynikZadaniaSystemu:
        pytane.append(nazwa)
        return harmonogram.WynikZadaniaSystemu(istnieje=False, system=harmonogram.SYSTEM_SYSTEMD)

    def schtasks(_nazwa: str) -> harmonogram.WynikZadaniaSystemu:
        raise AssertionError("serwer nie może pytać schtasks")

    monkeypatch.setattr(harmonogram, "zapytaj_systemd_szczegoly", systemctl)
    monkeypatch.setattr(harmonogram, "zapytaj_schtasks_szczegoly", schtasks)

    kod = main(["--config", str(plik), "harmonogram", "sprawdz"])

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert pytane == [
        f"eliczydlo-ksef-pull-{NIP_TESTOWY}",
        f"eliczydlo-backup-{NIP_TESTOWY}",
    ]
    assert "timerach systemd" in wyjscie


def _wpis_dziennika(conn: sqlite3.Connection, ts: str, operacja: str, dane_po: str | None = None) -> None:
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, dane_po) VALUES (?, ?, ?)",
        (ts, operacja, dane_po),
    )


def _stan_zrzutow(conn: sqlite3.Connection) -> harmonogram.StanAutomatu:
    return harmonogram.stan_automatu(
        conn,
        teraz=datetime(2026, 12, 22, 5, 0, tzinfo=UTC),
        nazwa_zadania_podmiotu="eliczydlo-ksef-pull-1",
        zapytaj_szczegoly=lambda _n: harmonogram.WynikZadaniaSystemu(
            istnieje=True, system=harmonogram.SYSTEM_SYSTEMD
        ),
        wysylka_wymagana=True,
    )


def test_wysylka_starszego_zrzutu_nie_gasi_zaleglosci_nowszego(conn: sqlite3.Connection) -> None:
    """Regresja: sprawdzanie po czasie uznało, że nowszy zrzut jest wysłany, bo wysyłka
    STAREGO zrzutu zrobiona później miała późniejszy znacznik. Liczy się nazwa pliku."""
    _wpis_dziennika(conn, "2026-12-21T03:00:00+00:00", "backup_zrzut", '{"plik": "stary.db"}')
    _wpis_dziennika(
        conn,
        "2026-12-21T03:00:05+00:00",
        "backup_wyslij",
        '{"zrzut": "stary.db", "wyslane_do": ["gdrive-crypt"]}',
    )
    _wpis_dziennika(conn, "2026-12-22T03:00:00+00:00", "backup_zrzut", '{"plik": "nowy.db"}')
    _wpis_dziennika(
        conn,
        "2026-12-22T04:00:00+00:00",
        "backup_wyslij",
        '{"zrzut": "stary.db", "wyslane_do": ["gdrive-crypt"]}',
    )

    stan = _stan_zrzutow(conn)

    assert stan.wysylka_kopii_zalegla is True
    assert stan.backup_w_porzadku is False


def test_wpis_bez_nazwy_pliku_nie_wywraca_zaleglosci(conn: sqlite3.Connection) -> None:
    """Wpisy ze starego formatu (bez `plik` i bez `zrzut`) są pomijane: ani nie gaszą
    zaległości nowszego zrzutu, ani nie tworzą fałszywej."""
    _wpis_dziennika(conn, "2026-12-21T02:00:00+00:00", "backup_zrzut")
    _wpis_dziennika(conn, "2026-12-21T03:00:05+00:00", "backup_wyslij")
    _wpis_dziennika(conn, "2026-12-21T04:00:00+00:00", "backup_zrzut", '{"plik": "nowy.db"}')
    _wpis_dziennika(
        conn,
        "2026-12-21T04:00:05+00:00",
        "backup_wyslij",
        '{"zrzut": "nowy.db", "wyslane_do": ["gdrive-crypt"]}',
    )

    stan = _stan_zrzutow(conn)

    assert stan.wysylka_kopii_zalegla is False
    assert stan.backup_w_porzadku is True


def test_wskazowka_systemd_mowi_ze_dotyczy_serwera_i_ktorych_flag_nie_ma(tmp_path: Path) -> None:
    tekst = harmonogram.polecenie_rejestracji_backupu(_cfg(tmp_path, "systemd"))

    assert "SERWERA" in tekst
    assert "Na stanowisku z Linuksem" in tekst
    assert "--godzina-backup" in tekst
    assert "--backup-bez-wysylki" in tekst
