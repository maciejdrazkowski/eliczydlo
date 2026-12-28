"""Łącze laptopa (`zdalny_klient`): `ssh` z configu, rodzaje porażek, kopia.

Zamiast prawdziwego `ssh` klient uruchamia skrypt udający go: sprawdza
argumenty jak `ssh` (opcje `-o`, `-i`, `-v`, `-T`, host, polecenie), pisze na
stderr wiersze `debug1:` jak `ssh -v` i uruchamia lokalnie prawdziwego
wykonawcę (`python -m eliczydlo zdalnie`) na bazie testowej z fikcyjnym
podmiotem. Tryby skryptu odtwarzają zerwania w różnych chwilach: przed
uwierzytelnieniem, po wysłaniu polecenia przed jego wykonaniem, po wykonaniu
przed odpowiedzią, w połowie pliku, zawieszenie. Dane fikcyjne (NIP
1122003017 ma poprawną sumę kontrolną), nigdy kopia prawdziwej bazy."""

from __future__ import annotations

import io
import json
import logging
import os
import re
import sqlite3
import stat
import subprocess
import sys
import time
import types
import uuid
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest

from eliczydlo.bledy import (
    KonfiguracjaError,
    KpirError,
    OknoError,
    WynikNierozstrzygniety,
)
from eliczydlo.klienci.zdalne_kodek import OdmowaZdalnaError
from eliczydlo import __version__
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import sesja, zdalne, zdalny_klient
from eliczydlo.klienci import zdalne_kodek as kodek
from eliczydlo.klienci.wykonawca_zdalny import (

    KOD_ARGUMENTY,
    KOD_BRAK_POTWIERDZENIA,
    KOD_COMMAND_ID_ZREALIZOWANY,
    KOD_KOPIA_NIEAKTUALNA,
    KOD_PLIK_POZA_KORZENIAMI,
    KOD_ROZJAZD_WERSJI,
    znacznik_swiezosci,
)
from eliczydlo.klienci.zdalny_klient import KlientZdalny, LimityCzasu, OdmowaSerweraError
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

SRC = Path(__file__).resolve().parents[1]
KWOTA_POUFNA = "123456.78"
LIMITY_LUZNE = LimityCzasu(polaczenie_s=10, odpowiedz_s=180, zapis_s=180, kopia_s=180)
LIMITY_CIASNE = LimityCzasu(polaczenie_s=2, odpowiedz_s=2, zapis_s=2, kopia_s=2)

#: Skrypt udający `ssh`. Tryb, repozytorium serwera i pliki zapisu biorą się
#: ze zmiennych środowiska, które klient dziedziczy po teście.
SSH_UDAWANY = '''#!{python}
import json, os, subprocess, sys, time

argv = sys.argv[1:]
host = polecenie = None
opcje = []
i = 0
while i < len(argv):
    a = argv[i]
    if a in ("-v", "-T"):
        opcje.append(a)
    elif a in ("-o", "-i"):
        opcje.append([a, argv[i + 1]])
        i += 1
    elif a.startswith("-"):
        sys.stderr.write("ssh: nieznana opcja " + a + "\\n")
        sys.exit(255)
    elif host is None:
        host = a
    elif polecenie is None:
        polecenie = a
    else:
        sys.stderr.write("ssh: za dużo argumentów\\n")
        sys.exit(255)
    i += 1

with open(os.environ["FAKE_SSH_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": argv, "host": host, "polecenie": polecenie}}) + "\\n")

tryb = os.environ["FAKE_SSH_TRYB"]
err = sys.stderr
err.write("debug1: Reading configuration data /home/jan/.ssh/config\\n")
err.flush()

if tryb == "odmowa_polaczenia":
    err.write("ssh: connect to host " + host + " port 22: Connection refused\\n")
    sys.exit(255)
if tryb == "brak_klucza":
    err.write("debug1: Authentications that can continue: publickey\\n")
    err.write("jan@" + host + ": Permission denied (publickey).\\n")
    sys.exit(255)
if tryb == "zawieszenie_przed_wyslaniem":
    time.sleep(120)
    sys.exit(255)

err.write("Authenticated to " + host + " ([127.0.0.1]:22) using \\"publickey\\".\\n")
if tryb != "zerwanie_bez_wiersza_sending": err.write("debug1: Sending command: " + polecenie + "\\n")
err.flush()
dane = sys.stdin.buffer.read()
with open(os.environ["FAKE_SSH_ZADANIE"], "wb") as f:
    f.write(dane)

if tryb == "zawieszenie_po_wyslaniu":
    time.sleep(120)
    sys.exit(255)
if tryb == "zerwanie_bez_wiersza_sending":
    sys.exit(255)
if tryb == "zerwanie_przed_wykonaniem":
    err.write("Connection to " + host + " closed by remote host.\\n")
    sys.exit(255)

wynik = subprocess.run(
    [sys.executable, "-m", "eliczydlo", "--config", os.environ["FAKE_SSH_CONFIG"], "zdalnie"],
    input=dane,
    stdout=subprocess.PIPE,
    check=False,
).stdout
if tryb == "ok":
    sys.stdout.buffer.write(wynik)
elif tryb == "zerwanie_po_wykonaniu":
    err.write("client_loop: send disconnect: Connection reset\\n")
    sys.exit(255)
elif tryb == "zawieszenie_po_wykonaniu":
    time.sleep(120)
elif tryb == "odpowiedz_w_polowie":
    koniec = wynik.index(b"\\n") + 1
    sys.stdout.buffer.write(wynik[: koniec + (len(wynik) - koniec) // 2])
    sys.stdout.buffer.flush()
    sys.exit(255)
elif tryb == "odpowiedz_uszkodzona":
    sys.stdout.buffer.write(wynik[:-1] + bytes([wynik[-1] ^ 0xFF]))
elif tryb == "cudza_odpowiedz":
    import re, uuid
    cid = re.search(rb"[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}", dane).group(0)
    sys.stdout.buffer.write(wynik.replace(cid, str(uuid.uuid4()).encode()))
elif tryb == "smieci":
    sys.stdout.buffer.write(b"to nie jest odpowiedz wykonawcy\\n")
elif tryb == "odpowiedz_bez_konca_linii":
    sys.stdout.buffer.write(wynik.split(b"\\n")[0][:20])
    sys.exit(255)
else:
    sys.stderr.write("nieznany tryb " + tryb + "\\n")
    sys.exit(2)
'''


def _config_serwera() -> str:
    return (
        '[baza]\nmigracja_przy_starcie = false\n\n[harmonogram]\nsystem = "schtasks"\n\n'
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        '[podatnik]\nimie = "Jan"\nnazwisko = "Testowy"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-04-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[backup]\nzrzuty_katalog_lokalny = "dane/backup"\n'
    )


class Stanowisko:
    """Serwer testowy (baza i config), udawany `ssh` i config laptopa."""

    def __init__(self, tmp_path: Path) -> None:
        self.serwer = tmp_path / "serwer"
        (self.serwer / "dane" / "eksport").mkdir(parents=True)
        (self.serwer / "biezace").mkdir()
        (self.serwer / "config.toml").write_text(_config_serwera(), encoding="utf-8")
        conn = db.polacz(self.serwer / "dane" / "k.db")
        db.migruj(conn)
        oznacz_podmiot(conn, nip=NIP_TESTOWY, nazwa="Testowa")
        conn.close()
        self.laptop = tmp_path / "laptop"
        self.ssh = tmp_path / "bin" / "ssh-udawany"
        self.ssh.parent.mkdir()
        self.ssh.write_text(SSH_UDAWANY.format(python=sys.executable), encoding="utf-8", newline="\n")
        self.ssh.chmod(self.ssh.stat().st_mode | stat.S_IXUSR)
        self.dziennik_ssh = tmp_path / "ssh.log"
        self.zadanie = tmp_path / "zadanie.json"

    def cfg(self, **zdalny: Any) -> Konfiguracja:
        sekcja = {
            "ssh": str(self.ssh),
            "host": "serwer-testowy",
            "polecenie": "eliczydlo zdalnie",
            "katalog_kopii": "kopie",
            **zdalny,
        }
        dane = {
            "firma": {"nazwa": "Laptop", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "baza": {"migracja_przy_starcie": True},
            "zdalny": {k: v for k, v in sekcja.items() if v is not None},
        }
        return Konfiguracja(katalog_glowny=self.laptop, dane_surowe=dane)

    def klient(
        self,
        tryb: str = "ok",
        *,
        limity: LimityCzasu = LIMITY_LUZNE,
        plik_klucza: Path | None = None,
        **zdalny: Any,
    ) -> KlientZdalny:
        srodowisko = {
            **os.environ,
            "PYTHONPATH": str(SRC),
            "FAKE_SSH_TRYB": tryb,
            "FAKE_SSH_LOG": str(self.dziennik_ssh),
            "FAKE_SSH_ZADANIE": str(self.zadanie),
            "FAKE_SSH_CONFIG": str(self.serwer / "config.toml"),
        }
        return KlientZdalny(self.cfg(**zdalny), limity=limity, plik_klucza=plik_klucza, srodowisko=srodowisko)

    @property
    def katalog_kopii(self) -> Path:
        return self.laptop / "kopie"

    def wywolania_ssh(self) -> list[dict[str, Any]]:
        if not self.dziennik_ssh.exists():
            return []
        return [json.loads(w) for w in self.dziennik_ssh.read_text(encoding="utf-8").splitlines()]

    def zadanie_wyslane(self) -> dict[str, Any]:
        zadanie = kodek.z_json(self.zadanie.read_text(encoding="utf-8"))
        assert isinstance(zadanie, dict)
        return zadanie

    def znacznik(self) -> str:
        conn = sqlite3.connect(f"{(self.serwer / 'dane' / 'k.db').as_uri()}?mode=ro", uri=True, isolation_level=None)
        try:
            return znacznik_swiezosci(conn)
        finally:
            conn.close()

    def wpisy_dziennika(self, command_id: str) -> list[str]:
        conn = sqlite3.connect(self.serwer / "dane" / "k.db")
        try:
            return [
                w[0]
                for w in conn.execute(
                    "SELECT operacja FROM dziennik_zdarzen WHERE command_id = ? ORDER BY id", (command_id,)
                )
            ]
        finally:
            conn.close()

    def zapisz_srodowisko(self, klient: KlientZdalny, **kw: Any) -> Any:
        """Zapis nieszkodliwy: zmiana środowiska KSeF (wpis w dzienniku)."""
        return klient.wykonaj(
            NIP_TESTOWY,
            "zmien_srodowisko_ksef",
            ("test", "prod"),
            powod="test",
            wersja_kopii=kw.pop("wersja_kopii", self.znacznik()),
            **kw,
        )


@pytest.fixture
def st(tmp_path: Path) -> Stanowisko:
    return Stanowisko(tmp_path)


# --- ssh z configu ------------------------------------------------------------


def test_polecenie_ssh_idzie_z_configu_i_nie_pyta_o_haslo(st: Stanowisko) -> None:
    klient = st.klient(plik_klucza=None, host="serwer", polecenie="eliczydlo zdalnie")
    argumenty = klient.argumenty_ssh()
    assert argumenty[0] == str(st.ssh)
    assert argumenty[-2:] == ["serwer", "eliczydlo zdalnie"]
    assert "BatchMode=yes" in argumenty
    assert "ConnectTimeout=10" in argumenty
    assert "ClearAllForwardings=yes" in argumenty
    assert "ControlMaster=no" in argumenty and "ControlPath=none" in argumenty
    assert "-T" in argumenty and "-v" in argumenty
    assert "-i" not in argumenty and "IdentitiesOnly=yes" not in argumenty


def test_plik_klucza_dodaje_tylko_ten_klucz(st: Stanowisko) -> None:
    klucz = PureWindowsPath(r"C:\Users\Jan\.ssh\id_ed25519")
    klient = st.klient(plik_klucza=klucz)  # type: ignore[arg-type]
    argumenty = klient.argumenty_ssh()
    assert argumenty[argumenty.index("-i") + 1] == str(klucz)
    assert "IdentitiesOnly=yes" in argumenty
    assert argumenty[-2:] == ["serwer-testowy", "eliczydlo zdalnie"]
    assert all(isinstance(a, str) for a in argumenty)


def test_ssh_ma_kompresje_przed_hostem(st: Stanowisko) -> None:
    """Kopia bazy idzie po każdym zapisie. Na fikcyjnej bazie zlib zmniejsza ją ponad 17 razy, a bez `Compression=yes`
    ssh wysyła ją surowo (o ustawieniach z własnego ~/.ssh/config program nie wie). Opcja stoi przed hostem, a host i polecenie zostają na końcu.
    Dziś takiego argumentu nie ma."""
    argumenty = st.klient(plik_klucza=None, host="serwer", polecenie="eliczydlo zdalnie").argumenty_ssh()
    indeks = argumenty.index("Compression=yes")
    assert argumenty[indeks - 1] == "-o"
    assert indeks < argumenty.index("serwer")
    assert argumenty[-2:] == ["serwer", "eliczydlo zdalnie"]


def test_wersja_przechodzi_przez_ssh_z_ustawieniami_z_configu(st: Stanowisko) -> None:
    wynik = st.klient(host="alias-z-configu").wersja()
    assert wynik["wersja_programu"] == __version__
    assert wynik["migracje"] == sorted(p.stem for p in db.dostepne_migracje())
    assert wynik["skrot_rejestru"] == kodek.skrot_rejestru()
    wywolanie = st.wywolania_ssh()[0]
    assert wywolanie["host"] == "alias-z-configu"
    assert wywolanie["polecenie"] == "eliczydlo zdalnie"
    assert wywolanie["argv"][-2:] == ["alias-z-configu", "eliczydlo zdalnie"]


def test_podmioty_oddaje_liste_serwera(st: Stanowisko) -> None:
    assert [p.entity_id for p in st.klient().podmioty()] == [NIP_TESTOWY]


@pytest.mark.parametrize("klucz", sesja.KLUCZE_ZDALNY)
def test_brak_klucza_w_zdalny_daje_odmowe_z_nazwa_klucza_bez_uruchamiania_ssh(st: Stanowisko, klucz: str) -> None:
    with pytest.raises(KonfiguracjaError, match=rf"\[zdalny\] {klucz}"):
        st.klient(**{klucz: None})  # type: ignore[arg-type]
    assert st.wywolania_ssh() == []


def test_brak_sekcji_zdalny_daje_odmowe(st: Stanowisko) -> None:
    cfg = Konfiguracja(katalog_glowny=st.laptop, dane_surowe={"firma": {"nip": NIP_TESTOWY}})
    with pytest.raises(KonfiguracjaError, match=r"\[zdalny\]"):
        KlientZdalny(cfg)


@pytest.mark.parametrize("host", ["-oProxyCommand=calc", "dwa slowa", "ho\nst"])
def test_host_z_opcja_lub_spacja_jest_odrzucony(st: Stanowisko, host: str) -> None:
    with pytest.raises(KonfiguracjaError, match="host"):
        st.klient(host=host)


# --- błędy przed wysłaniem ----------------------------------------------------


@pytest.mark.parametrize(
    ("tryb", "fragment"),
    [("odmowa_polaczenia", "Connection refused"), ("brak_klucza", "Permission denied")],
)
def test_zerwanie_przed_wyslaniem_daje_polaczenie_zdalne_error_nawet_dla_zapisu(
    st: Stanowisko, tryb: str, fragment: str
) -> None:
    command_id = str(uuid.uuid4())
    with pytest.raises(OknoError, match=fragment) as e:
        st.zapisz_srodowisko(st.klient(tryb), command_id=command_id)
    assert e.value.wyslano is False
    assert "Nic nie zostało wykonane" in str(e.value)
    # Dowód z serwera: polecenie nie ruszyło.
    assert st.klient().stan(NIP_TESTOWY, command_id) == {"stan": "brak", "wpisy": []}


def test_brak_pliku_ssh_daje_polaczenie_zdalne_error(st: Stanowisko) -> None:
    klient = st.klient(ssh=str(st.ssh.parent / "nie-ma-ssh.exe"))
    with pytest.raises(OknoError, match="Nie uruchomiono ssh") as e:
        klient.wersja()
    assert e.value.wyslano is False


def test_limit_czasu_przed_wyslaniem_daje_polaczenie_zdalne_error(st: Stanowisko) -> None:
    start = time.monotonic()
    with pytest.raises(OknoError, match="limit czasu 2 s") as e:
        st.zapisz_srodowisko(st.klient("zawieszenie_przed_wyslaniem", limity=LIMITY_CIASNE))
    assert e.value.wyslano is False
    assert time.monotonic() - start < 60


# --- błędy po wysłaniu --------------------------------------------------------


def test_zerwanie_po_uwierzytelnieniu_bez_wiersza_sending_daje_wynik_nierozstrzygniety(st: Stanowisko) -> None:
    """Linii „Sending command” może nie być (klient z masterem multipleksowania jej nie loguje).
    Dowodem zostaje wiersz „Authenticated to” z `ssh -v`, bo po uwierzytelnieniu polecenie mogło
    wyjść: zerwany zapis to wynik nierozstrzygnięty."""
    command_id = str(uuid.uuid4())
    with pytest.raises(WynikNierozstrzygniety) as e:
        st.zapisz_srodowisko(st.klient("zerwanie_bez_wiersza_sending"), command_id=command_id)
    assert e.value.command_id == command_id


def test_zerwanie_po_wyslaniu_przed_wykonaniem_daje_wynik_nierozstrzygniety(st: Stanowisko) -> None:
    command_id = str(uuid.uuid4())
    with pytest.raises(WynikNierozstrzygniety) as e:
        st.zapisz_srodowisko(st.klient("zerwanie_przed_wykonaniem"), command_id=command_id)
    assert e.value.command_id == command_id
    assert e.value.podmiot == NIP_TESTOWY
    assert e.value.nazwa == "zmien_srodowisko_ksef"
    assert "sprawdź stan" in str(e.value)
    # Klient nie wie, czy serwer zdążył: stan odpowiada prawdą (tu: nie ruszył).
    assert st.klient().stan(NIP_TESTOWY, command_id)["stan"] == "brak"


def test_zerwanie_po_wykonaniu_daje_wynik_nierozstrzygniety_a_stan_pokazuje_wpisy_dziennika(
    st: Stanowisko,
) -> None:
    command_id = str(uuid.uuid4())
    with pytest.raises(WynikNierozstrzygniety) as e:
        st.zapisz_srodowisko(st.klient("zerwanie_po_wykonaniu"), command_id=command_id)
    assert e.value.command_id == command_id

    stan = st.klient().stan(e.value.podmiot, e.value.command_id)
    assert stan["stan"] == "zakonczone"
    operacje = [w["operacja"] for w in stan["wpisy"]]
    assert operacje[0] == "zdalne.rezerwacja" and operacje[-1] == "zdalne.zakonczenie"
    assert len(operacje) >= 3  # rezerwacja, wpis adaptera, zakończenie
    assert {w["source"] for w in stan["wpisy"]} == {"gui"}
    assert operacje == st.wpisy_dziennika(command_id)


def test_ponowienie_tego_samego_command_id_po_nierozstrzygnietym_daje_odmowe_i_nie_dubluje_skutku(
    st: Stanowisko,
) -> None:
    command_id = str(uuid.uuid4())
    with pytest.raises(WynikNierozstrzygniety):
        st.zapisz_srodowisko(st.klient("zerwanie_po_wykonaniu"), command_id=command_id)
    przed = st.wpisy_dziennika(command_id)
    with pytest.raises(OdmowaSerweraError) as e:
        st.zapisz_srodowisko(st.klient(), command_id=command_id, wersja_kopii=st.znacznik())
    assert e.value.kod == KOD_COMMAND_ID_ZREALIZOWANY
    assert st.wpisy_dziennika(command_id) == przed


@pytest.mark.parametrize("tryb", ["zawieszenie_po_wyslaniu", "zawieszenie_po_wykonaniu"])
def test_limit_czasu_po_wyslaniu_zapisu_daje_wynik_nierozstrzygniety(st: Stanowisko, tryb: str) -> None:
    start = time.monotonic()
    with pytest.raises(WynikNierozstrzygniety, match="limit czasu"):
        st.zapisz_srodowisko(st.klient(tryb, limity=LimityCzasu(2, 2, 12, 2)))
    assert time.monotonic() - start < 60


def test_odpowiedz_na_inne_polecenie_nie_jest_przyjeta_jako_wynik(st: Stanowisko) -> None:
    with pytest.raises(WynikNierozstrzygniety, match="innego polecenia"):
        st.zapisz_srodowisko(st.klient("cudza_odpowiedz"))


@pytest.mark.parametrize("tryb", ["smieci", "odpowiedz_bez_konca_linii"])
def test_niepelna_albo_zla_odpowiedz_na_zapis_to_wynik_nierozstrzygniety(st: Stanowisko, tryb: str) -> None:
    with pytest.raises(WynikNierozstrzygniety):
        st.zapisz_srodowisko(st.klient(tryb))


def test_zerwany_odczyt_po_wyslaniu_to_polaczenie_zdalne_error_do_powtorzenia(st: Stanowisko) -> None:
    with pytest.raises(OknoError, match="można powtórzyć") as e:
        st.klient("zerwanie_po_wykonaniu").wersja()
    assert e.value.wyslano is True


# --- kopia --------------------------------------------------------------------


def _stan_katalogu(katalog: Path) -> dict[str, bytes]:
    return {str(p.relative_to(katalog)): p.read_bytes() for p in sorted(katalog.rglob("*")) if p.is_file()}


def test_kopia_jest_pobrana_i_otwarta_tylko_do_odczytu_z_metadanymi_serwera(st: Stanowisko) -> None:
    otwarta = st.klient().pobierz_kopie(NIP_TESTOWY)
    try:
        assert otwarta.metadane.znacznik_swiezosci == st.znacznik()
        assert otwarta.metadane.wersja_programu == __version__
        with pytest.raises(sqlite3.OperationalError):
            otwarta.conn.execute("CREATE TABLE zapis_zakazany (x)")
        zrodlo = sqlite3.connect(st.serwer / "dane" / "k.db")
        try:
            na_serwerze = zrodlo.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
        finally:
            zrodlo.close()
        assert otwarta.conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == na_serwerze
    finally:
        otwarta.conn.close()
    # Poza kopią, configiem serwera i metadanymi nic nie zostaje (katalog pobierania sprzątnięty).
    assert sorted(p.name for p in st.katalog_kopii.iterdir()) == [NIP_TESTOWY]
    assert sorted(p.name for p in (st.katalog_kopii / NIP_TESTOWY).iterdir()) == sorted(
        [sesja.PLIK_CONFIGU_SERWERA, sesja.PLIK_KOPII, sesja.PLIK_METADANYCH]
    )
    assert st.zadanie_wyslane() == {
        "op": "kopia",
        "podmiot": NIP_TESTOWY,
        "wersja_programu": __version__,
        "migracje": sorted(p.stem for p in db.dostepne_migracje()),
        "skrot_rejestru": kodek.skrot_rejestru(),
    }


def test_odswiezenie_po_zapisie_daje_kopie_z_wpisami_polecenia(st: Stanowisko) -> None:
    klient = st.klient()
    command_id = str(uuid.uuid4())
    st.zapisz_srodowisko(klient, command_id=command_id)
    otwarta = klient.pobierz_kopie(NIP_TESTOWY)
    try:
        wpisy = [
            w[0]
            for w in otwarta.conn.execute(
                "SELECT operacja FROM dziennik_zdarzen WHERE command_id = ? ORDER BY id", (command_id,)
            )
        ]
    finally:
        otwarta.conn.close()
    assert wpisy == st.wpisy_dziennika(command_id) and "zdalne.rezerwacja" in wpisy


@pytest.mark.parametrize("tryb", ["odpowiedz_w_polowie", "odpowiedz_uszkodzona", "zerwanie_po_wykonaniu"])
def test_zla_kopia_daje_polaczenie_zdalne_error_a_poprzednia_zostaje(st: Stanowisko, tryb: str) -> None:
    st.klient().pobierz_kopie(NIP_TESTOWY).conn.close()
    przed = _stan_katalogu(st.katalog_kopii)
    with pytest.raises(OknoError):
        st.klient(tryb).pobierz_kopie(NIP_TESTOWY)
    assert _stan_katalogu(st.katalog_kopii) == przed
    assert [p.name for p in st.katalog_kopii.iterdir()] == [NIP_TESTOWY]


def test_zla_kopia_przy_pierwszym_pobraniu_nie_zostawia_plikow(st: Stanowisko) -> None:
    with pytest.raises(OknoError, match="SHA-256"):
        st.klient("odpowiedz_uszkodzona").pobierz_kopie(NIP_TESTOWY)
    assert list(st.katalog_kopii.rglob("*")) == []


def test_kopia_nieznanego_podmiotu_to_odmowa_serwera(st: Stanowisko) -> None:
    with pytest.raises(OdmowaSerweraError) as e:
        st.klient().pobierz_kopie("1122003141")
    assert e.value.kod == "nieznany_podmiot"


def test_plik_serwera_jest_pobrany_z_zachowaniem_nazwy_i_tresci(st: Stanowisko, tmp_path: Path) -> None:
    plik = st.serwer / "dane" / "eksport" / "ksiega.txt"
    plik.write_bytes(b"fikcyjna ksiega\n" * 1000)
    cel = st.klient().pobierz_plik(NIP_TESTOWY, str(plik), tmp_path / "podreczny")
    assert cel == tmp_path / "podreczny" / "ksiega.txt"
    assert cel.read_bytes() == plik.read_bytes()
    assert [p.name for p in (tmp_path / "podreczny").iterdir()] == ["ksiega.txt"]


def test_plik_spoza_korzeni_to_odmowa_serwera(st: Stanowisko, tmp_path: Path) -> None:
    obcy = tmp_path / "obcy.txt"
    obcy.write_text("x", encoding="utf-8")
    with pytest.raises(OdmowaSerweraError) as e:
        st.klient().pobierz_plik(NIP_TESTOWY, str(obcy), tmp_path / "podreczny")
    assert e.value.kod == KOD_PLIK_POZA_KORZENIAMI
    assert not (tmp_path / "podreczny" / "obcy.txt").exists()


def test_plik_uszkodzony_w_drodze_nie_trafia_do_katalogu(st: Stanowisko, tmp_path: Path) -> None:
    # Tryb `odpowiedz_uszkodzona` psuje ostatni bajt treści, a nagłówek niesie SHA-256 poprawnego pliku.
    # Bez sprawdzenia skrótu w `_odbierz` plik trafiłby pod właściwą nazwą do katalogu podręcznego.
    plik = st.serwer / "dane" / "eksport" / "ksiega.txt"
    plik.write_bytes(b"fikcyjna ksiega\n" * 1000)
    podreczny = tmp_path / "podreczny"
    with pytest.raises(OknoError, match="SHA-256"):
        st.klient("odpowiedz_uszkodzona").pobierz_plik(NIP_TESTOWY, str(plik), podreczny)
    assert list(podreczny.iterdir()) == []


def test_plik_otwarty_w_innym_programie_mowi_ktory_zamknac(st: Stanowisko, tmp_path: Path, monkeypatch) -> None:
    """Excel trzyma `eksport.csv`, więc podmiana pobranego pliku pod tą nazwą rzuca PermissionError. Ma to
    dojść do użytkownika jako OknoError z nazwą pliku, a nie surowy [Errno 13]. Katalog tymczasowy ma zostać sprzątnięty.
    Dziś PermissionError idzie na ekran bez żadnego komunikatu."""
    plik = st.serwer / "dane" / "eksport" / "eksport.csv"
    plik.parent.mkdir(parents=True, exist_ok=True)
    plik.write_bytes(b"fikcyjny eksport\n" * 100)
    oryginalny_replace = Path.replace

    def zablokowany_replace(self: Path, cel: str | Path) -> Path:
        if self.name == "plik":
            raise PermissionError(13, "Permission denied")
        return oryginalny_replace(self, cel)

    monkeypatch.setattr(Path, "replace", zablokowany_replace)
    podreczny = tmp_path / "podreczny"
    with pytest.raises(OknoError, match="eksport.csv") as blad:
        st.klient().pobierz_plik(NIP_TESTOWY, str(plik), podreczny)
    assert blad.value.kod == "okno.plik_zajety"
    assert [p.name for p in podreczny.iterdir() if p.name.startswith("pobieranie-")] == []


# --- zapisy i odmowy ----------------------------------------------------------


def test_zapis_przechodzi_z_nowym_command_id_i_zostawia_dowod_w_dzienniku(st: Stanowisko) -> None:
    wynik = st.zapisz_srodowisko(st.klient())
    zadanie = st.zadanie_wyslane()
    assert re.fullmatch(r"[0-9a-f-]{36}", zadanie["command_id"])
    assert str(uuid.UUID(zadanie["command_id"])) == zadanie["command_id"]
    assert isinstance(wynik, int)
    assert "zdalne.zakonczenie" in st.wpisy_dziennika(zadanie["command_id"])


def test_kazde_wywolanie_dostaje_inny_command_id_a_podany_jest_zachowany(st: Stanowisko) -> None:
    klient = st.klient()
    st.zapisz_srodowisko(klient)
    pierwszy = st.zadanie_wyslane()["command_id"]
    st.zapisz_srodowisko(klient)
    drugi = st.zadanie_wyslane()["command_id"]
    assert pierwszy != drugi
    wlasny = str(uuid.uuid4())
    st.zapisz_srodowisko(klient, command_id=wlasny)
    assert st.zadanie_wyslane()["command_id"] == wlasny


def test_potwierdzenie_idzie_tylko_gdy_wywolujacy_poda_je_jawnie(st: Stanowisko) -> None:
    klient = st.klient()
    assert "zamknij_miesiac" in zdalne.WYMAGAJA_POTWIERDZENIA
    wersja = st.znacznik()
    with pytest.raises(OdmowaSerweraError) as e:
        klient.wykonaj(NIP_TESTOWY, "zamknij_miesiac", ("2026-08",), powod="t", wersja_kopii=wersja)
    assert e.value.kod == KOD_BRAK_POTWIERDZENIA
    assert st.zadanie_wyslane()["potwierdzenie"] is False

    # Z potwierdzeniem serwer doszedł do adaptera (zły miesiąc daje KpirError),
    # a nie zatrzymał się na bramce potwierdzenia.
    with pytest.raises(KpirError):
        klient.wykonaj(NIP_TESTOWY, "zamknij_miesiac", ("zly",), powod="t", wersja_kopii=wersja, potwierdzenie=True)
    assert st.zadanie_wyslane()["potwierdzenie"] is True

    st.zapisz_srodowisko(klient)
    assert st.zadanie_wyslane()["potwierdzenie"] is False


def test_potwierdzenie_nie_logiczne_jest_odrzucone_w_oknie(st: Stanowisko) -> None:
    with pytest.raises(TypeError):
        st.klient().wykonaj(
            NIP_TESTOWY, "zamknij_miesiac", ("2026-08",), powod="t", wersja_kopii="x", potwierdzenie="tak"  # type: ignore[arg-type]
        )
    assert st.wywolania_ssh() == []


def test_kopia_nieaktualna_to_odmowa_serwera_z_kodem(st: Stanowisko) -> None:
    command_id = str(uuid.uuid4())
    with pytest.raises(OdmowaSerweraError) as e:
        st.zapisz_srodowisko(st.klient(), command_id=command_id, wersja_kopii="stara-kopia")
    assert e.value.kod == KOD_KOPIA_NIEAKTUALNA
    assert "nieaktualna" in str(e.value)
    assert st.wpisy_dziennika(command_id) == []


def test_rozjazd_wersji_to_odmowa_serwera_z_kodem(st: Stanowisko, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(zdalny_klient, "__version__", "0.0.0-stara")
    with pytest.raises(OdmowaSerweraError) as e:
        st.klient().pobierz_kopie(NIP_TESTOWY)
    assert e.value.kod == KOD_ROZJAZD_WERSJI
    assert "zaktualizuj program" in str(e.value)
    assert __version__ not in str(e.value)


def test_wyjatek_adaptera_z_rejestru_kodeka_wraca_jako_ta_sama_klasa(st: Stanowisko) -> None:
    with pytest.raises(KpirError, match="Miesiąc 'zly' nie ma postaci RRRR-MM") as e:
        st.klient().wykonaj(
            NIP_TESTOWY, "zamknij_miesiac", ("zly",), powod="t", wersja_kopii=st.znacznik(), potwierdzenie=True
        )
    assert type(e.value) is KpirError


def test_wyjatek_adaptera_spoza_rejestru_wraca_jako_odmowa_zdalna_z_typem_i_trescia(st: Stanowisko) -> None:
    with pytest.raises(OdmowaZdalnaError, match="dozwolone test, prod") as e:
        st.klient().wykonaj(
            NIP_TESTOWY, "zmien_srodowisko_ksef", ("zle", "prod"), powod="t", wersja_kopii=st.znacznik()
        )
    assert e.value.typ.endswith("UstawieniaError")


def test_argumenty_niepasujace_do_adaptera_to_odmowa_z_kodem(st: Stanowisko) -> None:
    with pytest.raises(OdmowaSerweraError) as e:
        st.klient().wykonaj(
            NIP_TESTOWY,
            "zmien_srodowisko_ksef",
            ("a", "b", "c", "d"),
            powod="t",
            wersja_kopii=st.znacznik(),
        )
    assert e.value.kod == KOD_ARGUMENTY


def test_adapter_lokalny_i_nieznany_to_odmowa_w_oknie_bez_ssh(st: Stanowisko) -> None:
    klient = st.klient()
    with pytest.raises(OknoError):
        klient.wykonaj(NIP_TESTOWY, "pobierz_dane_pulpitu_z_kopii", (2026,), powod="t")
    with pytest.raises(OknoError):
        klient.wykonaj(NIP_TESTOWY, "nie_ma_takiego_adaptera", powod="t")
    assert st.wywolania_ssh() == []


def test_zapis_bez_znacznika_kopii_jest_odrzucony_w_oknie(st: Stanowisko) -> None:
    for brak in (None, ""):
        with pytest.raises(ValueError, match="wersja_kopii"):
            st.klient().wykonaj(NIP_TESTOWY, "zmien_srodowisko_ksef", ("test", "prod"), powod="t", wersja_kopii=brak)
    assert st.wywolania_ssh() == []


def test_odczyt_serwera_idzie_bez_znacznika_kopii(st: Stanowisko) -> None:
    wynik = st.klient().wykonaj(NIP_TESTOWY, "pobierz_dane_firmy", powod="odczyt")
    assert wynik is not None
    assert st.zadanie_wyslane()["wersja_kopii"] == ""


# --- log okna -----------------------------------------------------------------


def test_log_ma_czas_wywolania_i_nie_ma_argumentow_ani_wynikow(
    st: Stanowisko, caplog: pytest.LogCaptureFixture
) -> None:
    klient = st.klient()
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(OdmowaZdalnaError):
            klient.wykonaj(
                NIP_TESTOWY,
                "zmien_srodowisko_ksef",
                (KWOTA_POUFNA, "prod"),
                powod="powód z kwotą",
                wersja_kopii=st.znacznik(),
            )
        st.zapisz_srodowisko(klient)
        klient.podmioty()
    tekst = caplog.text
    assert KWOTA_POUFNA not in tekst and "powód z kwotą" not in tekst
    assert NIP_TESTOWY not in tekst  # identyfikator podmiotu też nie jest potrzebny w logu
    wiersze = [r.getMessage() for r in caplog.records if r.name == zdalny_klient.__name__]
    assert len(wiersze) == 3
    for wiersz in wiersze:
        assert re.search(r"zdalny: wykonaj|zdalny: podmioty", wiersz)
        assert re.search(r", \d+\.\d{3} s, ", wiersz), wiersz
    assert wiersze[0].endswith("wyjatek OdmowaZdalnaError")
    assert wiersze[1].endswith(", ok") and "zmien_srodowisko_ksef" in wiersze[1]


def test_log_zawiera_rodzaj_porazki(st: Stanowisko, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger=zdalny_klient.__name__):
        with pytest.raises(OknoError):
            st.klient("odmowa_polaczenia").wersja()
        with pytest.raises(WynikNierozstrzygniety):
            st.zapisz_srodowisko(st.klient("zerwanie_po_wykonaniu"))
        with pytest.raises(OdmowaSerweraError):
            st.zapisz_srodowisko(st.klient(), wersja_kopii="stara")
    zakonczenia = [r.getMessage().rsplit(", ", 1)[1] for r in caplog.records]
    assert zakonczenia == ["polaczenie", "nierozstrzygniety", f"odmowa {KOD_KOPIA_NIEAKTUALNA}"]


def test_czas_pobrania_kopii_jest_w_logu(st: Stanowisko, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger=zdalny_klient.__name__):
        st.klient().pobierz_kopie(NIP_TESTOWY).conn.close()
    wiersze = [r.getMessage() for r in caplog.records]
    assert any(re.fullmatch(r"zdalny: kopia, pobranie i otwarcie \d+\.\d{3} s, \d+ B", w) for w in wiersze), wiersze


# --- Windows ------------------------------------------------------------------


def test_flagi_procesu_na_windows_ukrywaja_okno_konsoli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    assert zdalny_klient._flagi_procesu("win32") == 0x08000000
    assert zdalny_klient._flagi_procesu("linux") == 0


def test_na_windows_ssh_exe_startuje_z_lista_argumentow_bez_powloki_i_flaga_bez_okna(
    st: Stanowisko, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(zdalny_klient, "sys", types.SimpleNamespace(platform="win32"))
    zapisane: list[dict[str, Any]] = []
    prawdziwy = subprocess.Popen

    def popen(args: list[str], **kw: Any) -> Any:
        zapisane.append({"args": args, **kw})
        kw.pop("creationflags")  # na Linuksie flaga Windows jest niedozwolona
        return prawdziwy(args, **kw)

    monkeypatch.setattr(subprocess, "Popen", popen)
    ssh_exe = r"C:\Windows\System32\OpenSSH\ssh.exe"
    klient = KlientZdalny(
        st.cfg(ssh=ssh_exe, host="serwer"),
        limity=LIMITY_LUZNE,
        plik_klucza=PureWindowsPath(r"C:\Users\Jan\.ssh\klucz"),  # type: ignore[arg-type]
    )
    with pytest.raises(OknoError, match="Nie uruchomiono ssh"):
        klient.wersja()  # ssh.exe nie istnieje na tym systemie; liczy się sposób uruchomienia
    assert len(zapisane) == 1
    wywolanie = zapisane[0]
    assert wywolanie["args"][0] == ssh_exe
    assert wywolanie["args"][wywolanie["args"].index("-i") + 1] == r"C:\Users\Jan\.ssh\klucz"
    assert isinstance(wywolanie["args"], list) and not wywolanie.get("shell")
    assert wywolanie["creationflags"] == 0x08000000


def test_na_linuksie_nie_przekazuje_flag_windows(st: Stanowisko, monkeypatch: pytest.MonkeyPatch) -> None:
    zapisane: list[dict[str, Any]] = []
    prawdziwy = subprocess.Popen

    def popen(args: list[str], **kw: Any) -> Any:
        zapisane.append(kw)
        return prawdziwy(args, **kw)

    monkeypatch.setattr(subprocess, "Popen", popen)
    st.klient().wersja()
    assert zapisane[0]["creationflags"] == 0


# --- limity -------------------------------------------------------------------


@pytest.mark.parametrize("pole", ["polaczenie_s", "odpowiedz_s", "zapis_s", "kopia_s"])
@pytest.mark.parametrize("zla", [0, -1, 1.5, True, "10"])
def test_limity_czasu_musza_byc_dodatnimi_calkowitymi(pole: str, zla: Any) -> None:
    wartosci: Mapping[str, Any] = {"polaczenie_s": 1, "odpowiedz_s": 1, "zapis_s": 1, "kopia_s": 1, pole: zla}
    with pytest.raises(ValueError, match=pole):
        LimityCzasu(**wartosci)


def test_limit_czasu_idzie_do_ssh_jako_connect_timeout(st: Stanowisko) -> None:
    argumenty = st.klient(limity=LimityCzasu(7, 8, 9, 10)).argumenty_ssh()
    assert "ConnectTimeout=7" in argumenty


def test_wiersz_uwierzytelnienia_ssh_dowodzi_wyslania_i_nie_jest_bledem() -> None:
    """OpenSSH po uwierzytelnieniu pisze `Authenticated to ...` zwykłym komunikatem `ssh -v`, bez
    przedrostka `debug`. Ten wiersz dowodzi, że polecenie mogło wyjść do serwera, więc wynik zapisu
    jest nierozstrzygnięty, a nie „nic nie zostało wykonane". Nie trafia też do tekstu błędu."""
    stderr = zdalny_klient._Stderr()

    stderr.czytaj(io.BytesIO(b'Authenticated to 192.0.2.1 ([192.0.2.1]:22) using "publickey".\n'))

    assert stderr.wyslano.is_set()
    assert stderr.opis() == ""
