"""Testy core.backup: zrzut VACUUM INTO, wysyłka przez rclone (zmockowana)
i strażnik szyfrowania (remote crypt musi istnieć przed wysyłką).

Prawdziwy round-trip na Google Drive jest w `test_wyslij_do_celow_prawdziwy_rclone_round_trip`
poniżej — oznaczony `@pytest.mark.rclone_test`, uruchamiany ręcznie
(`pytest -m rclone_test`), bo bije w sieć i prawdziwe konto Google.
"""

from __future__ import annotations

import os
import subprocess
import sqlite3
import time
from pathlib import Path

import pytest

from eliczydlo.bledy import BackupError
from eliczydlo.core import backup, config, db
from tests.conftest import REPO_ROOT


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "config.toml").write_text(
        """
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "test"
nip = "0000000000"
regon = "0"
pkd = "0"

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"
xsd = "src/eliczydlo/core/schematy_xsd"

[sekrety]
zrodlo = 'dpapi'
katalog = "C:\\\\sekrety"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://ksef-test.mf.gov.pl/api"

[ksef.srodowiska.prod]
base_url = "https://ksef.mf.gov.pl/api"

[backup]
zrzuty_katalog_lokalny = "dane/backup"
rclone_exe = "rclone-falszywy-na-testy"
rclone_remote_crypt = "gdrive-crypt"

[[backup.cele]]
nazwa = "google-drive"
typ = "cloud"
sciezka = "gdrive-crypt:"
szyfrowanie_wymagane = true
aktywny = false
""",
        encoding="utf-8",
    )
    return config.wczytaj(tmp_path)


def test_zrob_snapshot_bez_sekcji_backup_odmawia_przed_polaczeniem_z_baza(
    tmp_path, monkeypatch
):
    """dowód mutacyjny na dwie rzeczy naraz:

    1. `zrob_snapshot` na cfg BEZ `[backup]` rzuca nazwaną
       `BackupError`, nie goły `KeyError` (ten sam przypadek
       co `uslugi.backup.lista_zrzutow` naprawione w, patrz
       `test_uslugi_backup.py`).
    2. Odmowa pada PRZED jakąkolwiek próbą zapisu/odczytu — nie tylko wg
       kolejności w pliku, ale zmierzone: `sqlite3.connect` jest
       podmienione na coś, co rzuca `AssertionError`, gdyby zostało
       w ogóle wywołane. Cfg poniżej nie ma NAWET `[sciezki].baza_danych`
       — gdyby `katalog_zrzutow_lokalny(cfg)` nie było naprawdę pierwszą
       instrukcją `zrob_snapshot`, ten test wywaliłby się wcześniej, na
       zupełnie innym, mylącym błędzie (`cfg.sciezka("baza_danych")`),
       zanim doszłoby do sprawdzanej tu odmowy."""

    def _polacz_nie_powinno_byc_wolane(*args: object, **kwargs: object) -> None:
        raise AssertionError(
            "sqlite3.connect nie powinno być wołane — odmowa (brak "
            "[backup]) ma paść PRZED jakąkolwiek próbą dotknięcia bazy."
        )

    monkeypatch.setattr(sqlite3, "connect", _polacz_nie_powinno_byc_wolane)

    cfg_bez_backupu = config.Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})

    with pytest.raises(BackupError, match="zrzuty_katalog_lokalny"):
        backup.zrob_snapshot(cfg_bez_backupu)

    # Ani katalogu zrzutów, ani żadnego pliku — funkcja nie zdążyła
    # dotknąć dysku (poza samym importem modułu).
    assert not (tmp_path / "dane" / "backup").exists()
    assert list(tmp_path.iterdir()) == []


def test_zrob_snapshot_sprzata_robocze_po_zabitym_procesie_starsze_niz_doba(cfg):
    """Zabity proces nie wykona `except`, więc plik roboczy `.eliczydlo-<NIP>-*.tmp` zostaje na zawsze,
    a zawiera kopię ksiąg z PESEL. Przy zrzucie stare (ponad dobę) znikają, świeży zostaje, bo może należeć do
    zrzutu w toku.

    MUTACJA-DOWOD: usunięcie `_usun_osierocone_robocze` z `zrob_snapshot` — stary plik zostaje.
    """
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    conn.close()
    katalog = cfg.katalog_glowny / backup.katalog_zrzutow_lokalny(cfg)
    katalog.mkdir(parents=True, exist_ok=True)
    nip = backup.segment_podmiotu(cfg)
    stary = katalog / f".eliczydlo-{nip}-x.db.abc.tmp"
    swiezy = katalog / f".eliczydlo-{nip}-y.db.def.tmp"
    stary.write_bytes(b"ucieta kopia")
    swiezy.write_bytes(b"zrzut w toku")
    dwa_dni_temu = time.time() - 2 * 24 * 60 * 60
    os.utime(stary, (dwa_dni_temu, dwa_dni_temu))

    backup.zrob_snapshot(cfg)

    assert not stary.exists()
    assert swiezy.exists()


def test_zrob_snapshot_tworzy_plik_z_danymi(cfg):
    sciezka_bazy = cfg.sciezka("baza_danych")
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    conn.close()

    zrzut = backup.zrob_snapshot(cfg)

    assert zrzut.exists()
    assert zrzut.parent == cfg.katalog_glowny / "dane" / "backup"

    kopia = sqlite3.connect(zrzut)
    tabele = {
        row[0]
        for row in kopia.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    kopia.close()
    assert "dziennik_zdarzen" in tabele


def test_wyslij_do_celow_nieaktywny_cel_odmawia_przed_rclone(cfg, tmp_path, monkeypatch):
    """Brak aktywnego celu to odmowa z kodem, nie pusta lista: pusta lista
    byłaby przyjęta przez wołającego jako udana wysyłka."""
    wywolania = []
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: wywolania.append(a) or None
    )
    zrzut = tmp_path / "falszywy.db"
    zrzut.write_bytes(b"")

    with pytest.raises(BackupError) as blad:
        backup.wyslij_do_celow(cfg, zrzut)

    assert blad.value.kod == "backup.brak_aktywnego_celu"
    assert wywolania == []  # cel nieaktywny -> rclone w ogóle nie jest wołany


def test_wyslij_do_celow_aktywny_cel_bez_remote_crypt_odmawia(cfg, tmp_path, monkeypatch):
    """Zasada 2 (szyfrowanie): remote crypt nie istnieje -> wysyłka
    odmówiona, nie ma cichego fallbacku na niezaszyfrowaną kopię."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True

    def falszywe_rclone(argumenty, **kwargs):
        assert argumenty[0] == "rclone-falszywy-na-testy"
        assert argumenty[1] == "listremotes"
        return subprocess.CompletedProcess(argumenty, 0, stdout="gdrive: drive\n", stderr="")

    monkeypatch.setattr(subprocess, "run", falszywe_rclone)

    zrzut = tmp_path / "falszywy.db"
    zrzut.write_bytes(b"")

    with pytest.raises(BackupError, match="gdrive-crypt"):
        backup.wyslij_do_celow(cfg, zrzut)


def test_wyslij_do_celow_remote_innego_typu_niz_crypt_odmawia(cfg, tmp_path, monkeypatch):
    """Remote o nazwie z configu istnieje, ale to zwykły dysk: kopia poszłaby jawnym tekstem, więc nic nie idzie."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True

    def falszywe_rclone(argumenty, **kwargs):
        assert argumenty[1] == "listremotes", argumenty
        return subprocess.CompletedProcess(argumenty, 0, stdout="gdrive-crypt: drive\n", stderr="")

    monkeypatch.setattr(subprocess, "run", falszywe_rclone)
    zrzut = tmp_path / "falszywy.db"
    zrzut.write_bytes(b"")

    with pytest.raises(BackupError) as blad:
        backup.wyslij_do_celow(cfg, zrzut)
    assert blad.value.kod == "backup.remote_nie_szyfruje"


def test_wyslij_do_celow_bez_nazwy_remote_crypt_w_configu_odmawia(cfg, tmp_path, monkeypatch):
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True
    cfg.dane_surowe["backup"]["rclone_remote_crypt"] = ""

    wywolane = []
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: wywolane.append(a) or None
    )

    zrzut = tmp_path / "falszywy.db"
    zrzut.write_bytes(b"")

    with pytest.raises(BackupError, match="rclone_remote_crypt"):
        backup.wyslij_do_celow(cfg, zrzut)
    assert wywolane == []  # nie doszło nawet do zapytania rclone o remote'y


@pytest.mark.parametrize(
    ("zmiana_celu", "kod"),
    [
        ({"sciezka": "dropbox:kopie"}, "backup.cel_poza_remote_crypt"),
        ({"sciezka": ""}, "backup.cel_poza_remote_crypt"),
        ({"szyfrowanie_wymagane": False}, "backup.cel_bez_szyfrowania"),
    ],
    ids=["remote_spoza_crypt", "sciezka_pusta", "bez_szyfrowania"],
)
def test_wyslij_do_celow_cel_bez_remote_crypt_odmawia_przed_rclone(
    cfg, tmp_path, monkeypatch, zmiana_celu, kod
):
    """Remote crypt 'gdrive-crypt' istnieje, a cel wskazuje gdzie indziej: bez tej
    odmowy kopia szła do `sciezka` niezaszyfrowana, bo sprawdzany był tylko remote.
    Odmowa pada z configu, zanim wystartuje jakikolwiek proces rclone."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True
    cfg.dane_surowe["backup"]["cele"][0].update(zmiana_celu)

    wywolania = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: wywolania.append(a) or None)

    with pytest.raises(BackupError) as exc:
        backup.wyslij_do_celow(cfg, _zrzut_do_wyslania(tmp_path))
    assert exc.value.kod == kod
    assert wywolania == []


def test_wyslij_do_celow_zly_drugi_cel_nie_zostawia_kopii_w_pierwszym(cfg, tmp_path, monkeypatch):
    """Wszystkie aktywne cele są sprawdzane przed pierwszą wysyłką, więc odmowa
    drugiego celu nie zostawia kopii w pierwszym."""
    cele = cfg.dane_surowe["backup"]["cele"]
    cele[0]["aktywny"] = True
    cele.append({**cele[0], "nazwa": "dropbox", "sciezka": "dropbox:kopie"})

    wywolania = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: wywolania.append(a) or None)

    with pytest.raises(BackupError, match="dropbox:kopie"):
        backup.wyslij_do_celow(cfg, _zrzut_do_wyslania(tmp_path))
    assert wywolania == []


def test_wyslij_do_celow_nieistniejacy_zrzut_odmawia_przed_rclone(cfg, tmp_path, monkeypatch):
    """Zrzut usunięty przez retencję (wiersz listy jest nieaktualny): odmowa z kodem `backup.brak_zrzutu`
    przed jakimkolwiek procesem rclone. Przed poprawką wysyłka wołała rclone, a `--include` przy braku
    pliku dawało kod 0, czyli fałszywe „wysłano”."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True

    wywolania = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: wywolania.append(a) or None)

    with pytest.raises(BackupError) as exc:
        backup.wyslij_do_celow(cfg, tmp_path / "eliczydlo-usuniety.db")
    assert exc.value.kod == "backup.brak_zrzutu"
    assert wywolania == []


def test_domyslny_config_toml_przechodzi_kontrole_celu():
    """Domyślna konfiguracja w repo (sciezka pod remote crypt 'gdrive-crypt') jest
    poprawna: poprawka nie może jej odrzucać."""
    cfg_repo = config.wczytaj(REPO_ROOT)
    aktywne = [cel for cel in backup.cele_backupu(cfg_repo) if cel.aktywny]
    assert aktywne
    for cel in aktywne:
        assert backup.odmowa_celu(cfg_repo, cel) is None


def test_wyslij_do_celow_rclone_niedostepny_daje_czytelny_blad(cfg, tmp_path, monkeypatch):
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True

    def brak_rclone(argumenty, **kwargs):
        raise FileNotFoundError(argumenty[0])

    monkeypatch.setattr(subprocess, "run", brak_rclone)

    zrzut = tmp_path / "falszywy.db"
    zrzut.write_bytes(b"")

    with pytest.raises(BackupError, match="rclone"):
        backup.wyslij_do_celow(cfg, zrzut)


def test_wyslij_do_celow_szczesliwa_sciezka_kopiuje_i_weryfikuje(cfg, tmp_path, monkeypatch):
    """Remote crypt istnieje, `rclone copy` i `rclone cryptcheck` obie
    zwracają sukces -> wysyłka przechodzi i zwraca zdalną ścieżkę."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True

    wywolania = []

    def falszywe_rclone(argumenty, **kwargs):
        wywolania.append(argumenty)
        if argumenty[1] == "listremotes":
            return subprocess.CompletedProcess(
                argumenty, 0, stdout="gdrive: drive\ngdrive-crypt: crypt\n", stderr=""
            )
        if argumenty[1] in ("copy", "cryptcheck"):
            return subprocess.CompletedProcess(argumenty, 0, stdout="", stderr="")
        raise AssertionError(f"nieoczekiwane wywołanie rclone: {argumenty}")

    monkeypatch.setattr(subprocess, "run", falszywe_rclone)

    zrzut = tmp_path / "dane" / "backup" / "eliczydlo-20260101T000000Z.db"
    zrzut.parent.mkdir(parents=True)
    zrzut.write_bytes(b"snapshot")
    # katalog eksportu pusty -> nie powinien wywołać drugiej wysyłki
    eksport = tmp_path / "dane" / "eksport"
    eksport.mkdir(parents=True)

    wyslane = backup.wyslij_do_celow(cfg, zrzut, katalog_eksportu=eksport)

    # Segment podmiotu MIĘDZY korzeniem celu a `db` —
    # `[[backup.cele]] sciezka` kopiuje się razem z resztą config.toml.
    assert wyslane == [f"gdrive-crypt:/{cfg.firma_nip}/db/{zrzut.name}"]
    polecenia = [a[1] for a in wywolania]
    assert polecenia == ["listremotes", "copy", "cryptcheck"]


def test_wyslij_do_celow_check_wykrywa_niezgodnosc(cfg, tmp_path, monkeypatch):
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True

    def falszywe_rclone(argumenty, **kwargs):
        if argumenty[1] == "listremotes":
            return subprocess.CompletedProcess(
                argumenty, 0, stdout="gdrive-crypt: crypt\n", stderr=""
            )
        if argumenty[1] == "copy":
            return subprocess.CompletedProcess(argumenty, 0, stdout="", stderr="")
        if argumenty[1] == "cryptcheck":
            return subprocess.CompletedProcess(
                argumenty, 1, stdout="", stderr="1 differences found"
            )
        raise AssertionError(argumenty)

    monkeypatch.setattr(subprocess, "run", falszywe_rclone)

    zrzut = tmp_path / "dane" / "backup" / "eliczydlo-20260101T000000Z.db"
    zrzut.parent.mkdir(parents=True)
    zrzut.write_bytes(b"snapshot")

    with pytest.raises(BackupError, match="niezgodność"):
        backup.wyslij_do_celow(cfg, zrzut, katalog_eksportu=tmp_path / "brak")


@pytest.mark.rclone_test
def test_wyslij_do_celow_prawdziwy_rclone_round_trip(tmp_path):
    """Kryterium akceptacji zadania B, punkt 6: prawdziwy round-trip na
    Google Drive w podkatalogu `_test`, ze sprzątaniem po sobie.

    Jeśli remote crypt nie jest jeszcze skonfigurowany (użytkownik nie
    uruchomił ręcznie `rclone config` wg core/README.md), test to
    wykrywa i **pomija** (`pytest.skip`) z jasnym komunikatem — nie
    przechodzi na zielono udając, że wysyłka się powiodła.
    """
    cfg_prawdziwy = config.wczytaj(REPO_ROOT)
    remote_crypt = backup._rclone_remote_crypt(cfg_prawdziwy)
    if not remote_crypt or remote_crypt not in backup._rclone_remotes(cfg_prawdziwy):
        pytest.skip(
            f"Remote rclone '{remote_crypt}' (crypt) nie jest skonfigurowany — "
            "pomijam prawdziwy round-trip. Uruchom ręcznie komendę z "
            "src/eliczydlo/core/README.md (sekcja 'Konfiguracja crypt'), "
            "żeby go założyć."
        )

    testowy_cel = f"{remote_crypt}:_test"
    lokalny = tmp_path / "roundtrip.txt"
    lokalny.write_text("rclone round-trip test — bezpieczne do skasowania")

    try:
        backup._rclone_wyslij_i_zweryfikuj(
            cfg_prawdziwy, lokalny.parent, testowy_cel, include=lokalny.name
        )
    finally:
        backup._rclone_uruchom(cfg_prawdziwy, ["purge", testowy_cel])


# --- kod `backup.cel_niedostepny`: awaria przejściowa odróżniona od trwałego błędu ---
#
# Bez tego rozróżnienia zerwane łącze do Drive'a
# wyglądało na ekranie Backupu identycznie jak źle skonfigurowany remote
# crypt albo wykryta niezgodność kopii — trzy sytuacje z trzema różnymi
# wnioskami dla właściciela: „poczekaj", „popraw config", „kopia jest
# podejrzana".


def _rclone_z_kodem(kod: int, *, gdzie: str):
    """Fałszywe rclone: `listremotes` zawsze OK (żeby dojść do właściwego
    kroku), a polecenie `gdzie` kończy się kodem `kod`."""

    def _uruchom(argumenty, **kwargs):
        if argumenty[1] == "listremotes":
            return subprocess.CompletedProcess(
                argumenty, 0, stdout="gdrive: drive\ngdrive-crypt: crypt\n", stderr=""
            )
        if argumenty[1] == gdzie:
            return subprocess.CompletedProcess(
                argumenty, kod, stdout="", stderr="i/o timeout"
            )
        return subprocess.CompletedProcess(argumenty, 0, stdout="", stderr="")

    return _uruchom


def _zrzut_do_wyslania(tmp_path):
    zrzut = tmp_path / "dane" / "backup" / "eliczydlo-20260101T000000Z.db"
    zrzut.parent.mkdir(parents=True, exist_ok=True)
    zrzut.write_bytes(b"snapshot")
    (tmp_path / "dane" / "eksport").mkdir(parents=True, exist_ok=True)
    return zrzut


def test_timeout_rclone_to_cel_niedostepny_a_nie_goly_subprocess(cfg, tmp_path, monkeypatch):
    """Do tej pory `subprocess.TimeoutExpired` wychodził z modułu SUROWY —
    obok `BackupError`, którego wołający się spodziewają. Na ekranie
    kończyło się to oknem z nazwą klasy z biblioteki standardowej: awaria
    łącza opisana jako błąd programu."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True

    def timeout_rclone(argumenty, **kwargs):
        raise subprocess.TimeoutExpired(argumenty, backup._RCLONE_TIMEOUT_S)

    monkeypatch.setattr(subprocess, "run", timeout_rclone)

    with pytest.raises(BackupError) as exc:
        backup.wyslij_do_celow(cfg, _zrzut_do_wyslania(tmp_path))
    assert "nieosiągalny" in str(exc.value)
    # Podklasa `BackupError` — każdy istniejący `except BackupError` łapie ją dalej.
    assert exc.value.kod == "backup.cel_niedostepny"


def test_kod_5_przy_copy_to_awaria_przejsciowa(cfg, tmp_path, monkeypatch):
    """Kod 5 to jedyny kod, który rclone rezerwuje dla błędu
    przejściowego („Temporary error ... more retries might fix")."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True
    monkeypatch.setattr(subprocess, "run", _rclone_z_kodem(5, gdzie="copy"))

    with pytest.raises(BackupError) as exc:
        backup.wyslij_do_celow(cfg, _zrzut_do_wyslania(tmp_path))
    # Kod 5 w copy to awaria przejściowa: ekran pokazuje „cel nieosiągalny”, nie zwykły błąd.
    assert exc.value.kod == "backup.cel_niedostepny"


def test_kod_trwalego_bledu_przy_copy_zostaje_zwyklym_backup_error(cfg, tmp_path, monkeypatch):
    """Zapadka na przesadę w drugą stronę: kod 7 („fatal error") opisuje
    błąd TRWAŁY. Zaklasyfikowanie go jako niedostępności kazałoby
    właścicielowi czekać na powrót łącza, które działa."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True
    monkeypatch.setattr(subprocess, "run", _rclone_z_kodem(7, gdzie="copy"))

    with pytest.raises(BackupError) as exc:
        backup.wyslij_do_celow(cfg, _zrzut_do_wyslania(tmp_path))
    assert exc.value.kod != "backup.cel_niedostepny"


def test_check_kod_5_nie_twierdzi_ze_wykryl_niezgodnosc(cfg, tmp_path, monkeypatch):
    """Najostrzejszy przypadek z tej trójki. `rclone cryptcheck` kodem 5 mówi
    „nie dało się sprawdzić", a kodem 1 — „są różnice". Napisanie
    właścicielowi „wykrył niezgodność", gdy prawdą jest „nie doszło do
    sprawdzenia", każe mu podejrzewać kopię, która może być całkiem
    dobra."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True
    monkeypatch.setattr(subprocess, "run", _rclone_z_kodem(5, gdzie="cryptcheck"))

    with pytest.raises(BackupError) as exc:
        backup.wyslij_do_celow(cfg, _zrzut_do_wyslania(tmp_path))
    # Produkt zwraca kod przy kodzie 5 w `check` (core/backup.py, gałąź cryptcheck),
    # więc test sprawdza kod, a nie tylko treść: usunięcie kodu nie może przejść po cichu.
    assert exc.value.kod == "backup.cel_niedostepny"
    tekst = str(exc.value)
    assert "niezgodność" not in tekst, "Nie doszło do sprawdzenia — to nie to samo."
    assert "NIE jest zweryfikowana" in tekst, "Ale kopia NADAL nie jest potwierdzona."


def test_check_kod_1_nadal_mowi_o_niezgodnosci(cfg, tmp_path, monkeypatch):
    """Druga strona tej samej granicy: prawdziwa niezgodność ma dalej
    brzmieć jak niezgodność i NIE być stanem 6."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True
    monkeypatch.setattr(subprocess, "run", _rclone_z_kodem(1, gdzie="cryptcheck"))

    with pytest.raises(BackupError) as exc:
        backup.wyslij_do_celow(cfg, _zrzut_do_wyslania(tmp_path))
    assert exc.value.kod != "backup.cel_niedostepny"
    assert "niezgodność" in str(exc.value)


def test_check_jest_jednokierunkowy_zeby_kopia_zatrzymala_plik_usuniety_lokalnie(
    cfg, tmp_path, monkeypatch
):
    """`rclone cryptcheck --one-way`:
    plik skasowany lokalnie zostaje w celu i NIE jest różnicą.
    Bez flagi `backup pliki` czerwieniłby się na zawsze po pierwszym
    usuniętym skanie z `20_BIEZACE`."""
    cfg.dane_surowe["backup"]["cele"][0]["aktywny"] = True
    wywolania = []

    def falszywe_rclone(argumenty, **kwargs):
        wywolania.append(argumenty)
        if argumenty[1] == "listremotes":
            return subprocess.CompletedProcess(argumenty, 0, stdout="gdrive-crypt: crypt\n", stderr="")
        return subprocess.CompletedProcess(argumenty, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", falszywe_rclone)
    zrzut = tmp_path / "dane" / "backup" / "eliczydlo-20260101T000000Z.db"
    zrzut.parent.mkdir(parents=True)
    zrzut.write_bytes(b"snapshot")

    backup.wyslij_do_celow(cfg, zrzut, katalog_eksportu=tmp_path / "brak")

    sprawdzenia = [a for a in wywolania if a[1] == "cryptcheck"]
    assert sprawdzenia and all(a[2] == "--one-way" for a in sprawdzenia)
    kopie = [a for a in wywolania if a[1] == "copy"]
    assert all("--one-way" not in a for a in kopie)


def test_sprzatanie_robocze_nie_pada_gdy_plik_znika_w_trakcie(tmp_path, monkeypatch):
    """Recenzja: drugi zrzut może w chwili sprzątania zamienić plik roboczy (`os.replace`), więc `stat` rzuca
    `FileNotFoundError`. Sprzątanie ma przeskoczyć taki plik, a nie zostawić śladu stosu.

    MUTACJA-DOWOD: usunięcie `except FileNotFoundError` — `_usun_osierocone_robocze` rzuca wyjątek.
    """
    katalog = tmp_path / "zrzuty"
    katalog.mkdir()
    stary = katalog / ".eliczydlo-1112223344-zniknie.db.abc.tmp"
    stary.write_bytes(b"x")
    os.utime(stary, (time.time() - 3 * 24 * 3600,) * 2)
    oryginalny_stat = Path.stat

    def stat_znikajacy(self, *args, **kwargs):
        if self == stary:
            raise FileNotFoundError(str(stary))
        return oryginalny_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat_znikajacy)

    backup._usun_osierocone_robocze(katalog, "1112223344")


def test_copy_i_cryptcheck_maja_limit_transferu_a_listremotes_krotki(cfg, tmp_path, monkeypatch):
    """Duża kopia do chmury nie przerywa się po 300 s: `copy` i `cryptcheck` mają 3 h, `listremotes` zostaje przy 300 s.

    Na starym kodzie wszystkie trzy polecenia dostają 300 s, więc test pada na asercji limitu `copy`."""
    limity: dict[str, int] = {}

    def atrapa(argumenty, **kwargs):
        limity[argumenty[1]] = kwargs["timeout"]
        return subprocess.CompletedProcess(argumenty, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", atrapa)

    backup._rclone_remotes(cfg)
    backup._rclone_wyslij_i_zweryfikuj(cfg, tmp_path, "gdrive:eliczydlo")

    assert limity == {"listremotes": 300, "copy": 3 * 3600, "cryptcheck": 3 * 3600}
