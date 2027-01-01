"""Trzy przecieki między podmiotami, które leżą POZA katalogiem podmiotu
.

Izolacja danych KSIĘGOWYCH jest zrobiona: osobna baza na podmiot, znacznik
`entity_id` na 20 tabelach, odmowa otwarcia i mutacji cudzej bazy. Ale trzy
rzeczy nie leżą w katalogu podmiotu i dlatego nie chroni ich nic z powyższych:

1. **katalog sekretów** — ścieżka bezwzględna, plik `ksef-{srodowisko}.p12`
   kluczowany samym środowiskiem, a certyfikat KSeF jest wydawany NA NIP;
2. **cel backupu w chmurze** — `{root}/db`, nazwa zrzutu z samego czasu UTC;
3. **zadanie Harmonogramu Windows** — jedna stała nazwa, polecenie bez
   `--config`.

Każdy z tych trzech dostaje tu parę: test IZOLACJI (dwa katalogi
konfiguracyjne w `tmp_path`, asercja że ścieżki/nazwy się NIE pokrywają) i
test, że płaski układ sprzed podziału na podmioty nie jest czytany.

Czwarta sekcja domyka te trzy od strony odbiorcy: zamiast budować
configi ręcznie, zakłada dwa podmioty PROCEDURĄ (`uslugi.inicjacja.
zaloz_podmiot`) i sprawdza, że wynik nie ma ANI JEDNEJ wspólnej ścieżki
ani nazwy. Testy wyżej dowodzą, że mechanizmy rozdzielają; ta sekcja
dowodzi, że nowy podmiot dostaje je rozdzielone od pierwszej sekundy, a
nie dopiero po ręcznym poprawieniu pliku.

To NIE jest odbiór (`test_izolacja_dwoch_podmiotow.py`,
sześć testów a–f z) — tamta mierzy izolację całych uruchomień."""

from __future__ import annotations

import sqlite3
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError, SekretyError
from eliczydlo.core import backup, config, db, podmiot as core_podmiot, sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.uslugi import backup as uslugi_backup
from eliczydlo.uslugi import diagnostyka, harmonogram, inicjacja
from eliczydlo.uslugi import podmiot as uslugi_podmiot
from eliczydlo.uslugi import rejestr_podmiotow
from tests.stare_fikstury import oznacz_podmiot
from tests.test_core_sekrety import _wygeneruj_p12

NIP_A = "1122003017"
NIP_B = "1132988888"
_TERAZ = datetime(2026, 8, 29, 9, 0, tzinfo=UTC)

_SZABLON_CONFIG = """
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "{nazwa}"
nip = "{nip}"

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"

[sekrety]
zrodlo = 'dpapi'
katalog = "{sekrety}"

[backup]
zrzuty_katalog_lokalny = "dane/backup"
rclone_exe = "rclone-falszywy-na-testy"
rclone_remote_crypt = "gdrive-crypt"

[[backup.cele]]
nazwa = "chmura"
typ = "rclone"
sciezka = "gdrive-crypt:"
szyfrowanie_wymagane = true
aktywny = true

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://ksef-test.mf.gov.pl/api"
"""


def _podmiot(katalog: Path, *, nip: str, nazwa: str, sekrety_katalog: str) -> Konfiguracja:
    """Katalog konfiguracyjny jednego podmiotu w `tmp_path`.

    `sekrety_katalog` przekazuje się jawnie, bo w połowie testów ma być
    dla obu podmiotów TEN SAM napis — dokładnie to robi skopiowanie
    `config.toml` z jednej firmy do drugiej, czyli sytuacja, w której
    przeciek jest realny, a nie teoretyczny."""
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / "config.toml").write_text(
        _SZABLON_CONFIG.format(nazwa=nazwa, nip=nip, sekrety=sekrety_katalog),
        encoding="utf-8",
    )
    return config.wczytaj(sciezka_config=katalog / "config.toml")


@pytest.fixture
def wspolny_katalog_sekretow(tmp_path: Path) -> Path:
    katalog = tmp_path / "sekrety-wspolne"
    katalog.mkdir()
    return katalog


# --------------------------------------------------------------------------
# — sekrety
# --------------------------------------------------------------------------


def test_sekrety_dwoch_podmiotow_nie_wskazuja_tego_samego_pliku(
    tmp_path: Path, wspolny_katalog_sekretow: Path
) -> None:
    """Najważniejszy test tej trójki. Oba configi wskazują TEN SAM,
    bezwzględny katalog sekretów — bo `[sekrety] katalog` kopiuje się
    razem z resztą pliku. Bez segmentu NIP-u obie firmy dostają jeden
    `ksef-test.p12`: faktura podmiotu A podpisana certyfikatem podmiotu B
    wygląda jak „działa" i jest skutkiem prawnym, nie usterką UI."""
    wspolny = wspolny_katalog_sekretow.as_posix()
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog=wspolny)
    b = _podmiot(tmp_path / "firma-b", nip=NIP_B, nazwa="B", sekrety_katalog=wspolny)

    assert a.sekrety_katalog != b.sekrety_katalog
    assert a.sekrety_katalog.name == NIP_A
    assert b.sekrety_katalog.name == NIP_B
    assert (
        sekrety.sciezka_sekretu(a, "ksef-test.p12")
        != sekrety.sciezka_sekretu(b, "ksef-test.p12")
    )
    assert (
        sekrety.sciezka_sekretu(a, "secrets.toml")
        != sekrety.sciezka_sekretu(b, "secrets.toml")
    )


def test_certyfikat_podmiotu_a_jest_nieosiagalny_z_konfiguracji_b(
    tmp_path: Path, wspolny_katalog_sekretow: Path
) -> None:
    """Sama różnica ścieżek nie wystarcza — liczy się, czy `wczytaj_
    certyfikat_ksef` NAPRAWDĘ nie sięgnie po cudzy plik."""
    wspolny = wspolny_katalog_sekretow.as_posix()
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog=wspolny)
    b = _podmiot(tmp_path / "firma-b", nip=NIP_B, nazwa="B", sekrety_katalog=wspolny)

    a.sekrety_katalog.mkdir(parents=True)
    (a.sekrety_katalog / "ksef-test.p12").write_bytes(_wygeneruj_p12(None))

    assert sekrety.wczytaj_certyfikat_ksef(a, "test") is not None
    assert sekrety.wczytaj_certyfikat_ksef(b, "test") is None


def test_wzgledny_katalog_sekretow_idzie_za_katalogiem_configu(tmp_path: Path) -> None:
    """Drugi mechanizm izolacji, ten sam co dla `dane/` i `dane/eksport`
    (`core.config.sciezka`): ścieżka WZGLĘDNA rozwija się wobec katalogu
    z `config.toml`, więc drugi config w drugim katalogu ma własne
    sekrety nawet przy identycznej treści pliku."""
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog="sekrety")
    b = _podmiot(tmp_path / "firma-b", nip=NIP_B, nazwa="B", sekrety_katalog="sekrety")

    assert a.sekrety_katalog_wspolny == tmp_path / "firma-a" / "sekrety"
    assert b.sekrety_katalog_wspolny == tmp_path / "firma-b" / "sekrety"
    assert a.sekrety_katalog_wspolny != b.sekrety_katalog_wspolny


def test_plaski_material_sprzed_podzialu_nie_jest_czytany(
    tmp_path: Path, wspolny_katalog_sekretow: Path
) -> None:
    """Płaski układ katalogu sekretów (`ksef-test.p12` wprost w katalogu
    wspólnym, bez segmentu NIP-u) NIE jest brany za materiał podmiotu,
    nawet gdy drugi podmiot jeszcze nie ma podkatalogu. Plik nie ma
    jednoznacznego właściciela, a program nie zgaduje: odczyt zwraca brak
    certyfikatu, a plik zostaje tam, gdzie leżał, do ręcznego przeniesienia."""
    jdg = _podmiot(
        tmp_path / "firma-jdg",
        nip=NIP_A,
        nazwa="JDG",
        sekrety_katalog=wspolny_katalog_sekretow.as_posix(),
    )
    spolka = _podmiot(
        tmp_path / "firma-spolka",
        nip=NIP_B,
        nazwa="Spółka",
        sekrety_katalog=wspolny_katalog_sekretow.as_posix(),
    )
    plaski = wspolny_katalog_sekretow / "ksef-test.p12"
    plaski.write_bytes(_wygeneruj_p12(None))

    assert sekrety.wczytaj_certyfikat_ksef(jdg, "test") is None
    assert sekrety.wczytaj_certyfikat_ksef(spolka, "test") is None
    assert sekrety.sciezka_sekretu(jdg, "ksef-test.p12") == jdg.sekrety_katalog / "ksef-test.p12"
    assert plaski.is_file()


def test_plaski_certyfikat_ma_komunikat_skad_dokad_bez_czytania_pliku(
    tmp_path: Path, wspolny_katalog_sekretow: Path
) -> None:
    """Po aktualizacji program nie czyta płaskiego pliku, więc mówi wprost, co
    przenieść i dokąd: pełna stara ścieżka, pełna nowa i katalog do utworzenia.
    Treść pliku nie trafia do komunikatu, bo nie jest otwierana."""
    jdg = _podmiot(
        tmp_path / "firma-jdg",
        nip=NIP_A,
        nazwa="JDG",
        sekrety_katalog=wspolny_katalog_sekretow.as_posix(),
    )
    plaski = wspolny_katalog_sekretow / "ksef-test.p12"
    plaski.write_bytes(b"TAJNA-TRESC-PLIKU")

    komunikat = sekrety.komunikat_ukladu_plaskiego(jdg, "ksef-test.p12")

    assert komunikat is not None
    assert str(plaski) in komunikat
    assert str(jdg.sekrety_katalog / "ksef-test.p12") in komunikat
    assert "TAJNA-TRESC-PLIKU" not in komunikat
    assert sekrety.wczytaj_certyfikat_ksef(jdg, "test") is None

    jdg.sekrety_katalog.mkdir(parents=True)
    plaski.rename(jdg.sekrety_katalog / "ksef-test.p12")
    assert sekrety.komunikat_ukladu_plaskiego(jdg, "ksef-test.p12") is None


def test_plaski_klucz_gus_i_haslo_smtp_odmawiaja_ze_sciezka(
    tmp_path: Path, wspolny_katalog_sekretow: Path
) -> None:
    """Sekrety, które program czyta wprost (klucz GUS, hasło SMTP), w starym
    układzie płaskim dają odmowę z pełną ścieżką, a nie zwykłe `None`, bo
    `None` wyglądałoby jak brak konfiguracji."""
    jdg = _podmiot(
        tmp_path / "firma-jdg",
        nip=NIP_A,
        nazwa="JDG",
        sekrety_katalog=wspolny_katalog_sekretow.as_posix(),
    )
    (wspolny_katalog_sekretow / "klucz-gus.txt").write_text("TAJNY-KLUCZ-GUS", encoding="utf-8")
    (wspolny_katalog_sekretow / "secrets.toml").write_text(
        '[mail]\nhaslo_smtp_dpapi = "TAJNE"\n', encoding="utf-8"
    )

    with pytest.raises(SekretyError) as gus:
        sekrety.wczytaj_klucz_gus(jdg)
    with pytest.raises(SekretyError) as smtp:
        sekrety.wczytaj_haslo_smtp(jdg)

    assert str(wspolny_katalog_sekretow / "klucz-gus.txt") in str(gus.value)
    assert str(jdg.sekrety_katalog / "klucz-gus.txt") in str(gus.value)
    assert "TAJNY-KLUCZ-GUS" not in str(gus.value)
    assert str(wspolny_katalog_sekretow / "secrets.toml") in str(smtp.value)
    assert str(jdg.sekrety_katalog / "secrets.toml") in str(smtp.value)


def test_diagnostyka_pokazuje_plik_do_przeniesienia(
    tmp_path: Path, wspolny_katalog_sekretow: Path
) -> None:
    """Ekran diagnostyki (Certyfikat) ma mówić o pliku do przeniesienia, a nie
    tylko o braku certyfikatu."""
    jdg = _podmiot(
        tmp_path / "firma-jdg",
        nip=NIP_A,
        nazwa="JDG",
        sekrety_katalog=wspolny_katalog_sekretow.as_posix(),
    )
    plaski = wspolny_katalog_sekretow / "ksef-test.p12"
    plaski.write_bytes(b"TAJNA-TRESC-PLIKU")

    stan = diagnostyka.stan_sekretow(jdg, "test")

    assert stan.certyfikat_obecny is False
    assert stan.przeniesienie_z_ukladu is not None
    assert str(plaski) in stan.przeniesienie_z_ukladu


# --------------------------------------------------------------------------
# — cel backupu
# --------------------------------------------------------------------------


def _baza_podmiotu(cfg: Konfiguracja, nip: str) -> Path:
    """Zmigrowana baza z zapisanym właścicielem — zrzut z bazy bez wiersza
    `podmiot` nie dowiódłby niczego o rozróżnianiu podmiotów."""
    sciezka = cfg.sciezka("baza_danych")
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    conn = db.polacz(sciezka)
    try:
        db.migruj(conn)
        oznacz_podmiot(conn, nip=nip, nazwa=f"Firma {nip}")
    finally:
        conn.close()
    return sciezka


def _polaczenie(cfg: Konfiguracja, nip: str) -> sqlite3.Connection:
    """Otwarta baza podmiotu — `stan_automatu` czyta `dziennik_zdarzen`,
    więc atrapa połączenia by nie wystarczyła."""
    return db.polacz(_baza_podmiotu(cfg, nip))


def _rclone_atrapa(zebrane: list[list[str]]):
    """Atrapa `subprocess.run` dla rclone: `listremotes` zna remote crypt,
    `copy` i `check` zawsze się udają. Zbiera argumenty, bo to ONE są tu
    dowodem — ścieżka zdalna nie wraca żadnym innym kanałem."""

    def uruchom(argumenty, **kwargs):  # noqa: ANN001, ANN003 — atrapa subprocess.run
        zebrane.append(list(argumenty))
        if argumenty[1] == "listremotes":
            return subprocess.CompletedProcess(argumenty, 0, stdout="gdrive-crypt: crypt\n", stderr="")
        return subprocess.CompletedProcess(argumenty, 0, stdout="", stderr="")

    return uruchom


def test_zrzuty_dwoch_podmiotow_nie_maja_tej_samej_nazwy(tmp_path: Path) -> None:
    """Nazwa zrzutu była samym znacznikiem czasu UTC z rozdzielczością
    sekundy. Dwa podmioty kopiowane tym samym harmonogramem trafiają w tę
    samą sekundę bez żadnego wysiłku — i wtedy w chmurze zostaje jeden
    plik, bez śladu, czyja to księga."""
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog="sekrety")
    b = _podmiot(tmp_path / "firma-b", nip=NIP_B, nazwa="B", sekrety_katalog="sekrety")

    zrzut_a = backup.zrob_snapshot(a, _baza_podmiotu(a, NIP_A))
    zrzut_b = backup.zrob_snapshot(b, _baza_podmiotu(b, NIP_B))

    assert zrzut_a.name != zrzut_b.name
    assert NIP_A in zrzut_a.name
    assert NIP_B in zrzut_b.name


def test_cel_w_chmurze_dwoch_podmiotow_sie_nie_pokrywa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Oba configi wskazują TEN SAM remote crypt — bo `[[backup.cele]]`
    kopiuje się razem z resztą pliku. Bez segmentu podmiotu zrzuty i
    eksporty obu firm lądują w jednym `{root}/db` i `{root}/eksport`,
    nierozróżnialne po nazwie."""
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog="sekrety")
    b = _podmiot(tmp_path / "firma-b", nip=NIP_B, nazwa="B", sekrety_katalog="sekrety")

    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _rclone_atrapa(wywolania))

    sciezki: list[list[str]] = []
    for cfg, nip in ((a, NIP_A), (b, NIP_B)):
        zrzut = backup.zrob_snapshot(cfg, _baza_podmiotu(cfg, nip))
        eksport = cfg.sciezka("eksport")
        eksport.mkdir(parents=True, exist_ok=True)
        (eksport / "kpir-2026.csv").write_text("cokolwiek", encoding="utf-8")
        sciezki.append(backup.wyslij_do_celow(cfg, zrzut, katalog_eksportu=eksport))

    assert sciezki[0] == [
        f"gdrive-crypt:/{NIP_A}/db/{Path(sciezki[0][0]).name}",
        f"gdrive-crypt:/{NIP_A}/eksport",
    ]
    assert not set(sciezki[0]) & set(sciezki[1])

    # `rclone cryptcheck` (weryfikacja po wysyłce) dostaje tę samą ścieżkę co
    # `copy` — inaczej drugi podmiot zbierałby niezgodności, których nie
    # spowodował.
    # Pozycje liczone bez flagi `--one-way`: przed nią cel
    # był pod a[3], a flaga przesunęła go o jedno miejsce w prawo.
    sprawdzenia = [a for a in wywolania if a[1] == "cryptcheck"]
    assert all("--one-way" in a for a in sprawdzenia)
    zdalne_check = [[x for x in a if x != "--one-way"][3] for a in sprawdzenia]
    assert zdalne_check == [
        f"gdrive-crypt:/{NIP_A}/db",
        f"gdrive-crypt:/{NIP_A}/eksport",
        f"gdrive-crypt:/{NIP_B}/db",
        f"gdrive-crypt:/{NIP_B}/eksport",
    ]


def test_probne_odtworzenie_odmawia_zrzutu_cudzego_podmiotu(tmp_path: Path) -> None:
    """Przy wspólnym celu w chmurze pomyłka o jeden plik jest tania do
    popełnienia. Odtworzenie ma o tym powiedzieć PRZED podmianą żywej
    bazy, a nie po — czyli tym samym wzorcem co ostrzeżenie „zrzut nowszy
    niż program"."""
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog="sekrety")
    b = _podmiot(tmp_path / "firma-b", nip=NIP_B, nazwa="B", sekrety_katalog="sekrety")
    zrzut_b = backup.zrob_snapshot(b, _baza_podmiotu(b, NIP_B))

    wynik = backup.probne_odtworzenie(
        a, zrzut_b, tmp_path / "probne", sciezka_bazy=_baza_podmiotu(a, NIP_A)
    )

    assert wynik.udane is False
    assert any(NIP_B in r and NIP_A in r for r in wynik.rozbieznosci)
    assert "CUDZEJ" in wynik.komunikat


def test_probne_odtworzenie_wlasnego_zrzutu_przechodzi(tmp_path: Path) -> None:
    """Kontrola do testu wyżej: strażnik podmiotu nie ma prawa zaczerwienić
    zwykłego, poprawnego odtworzenia."""
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog="sekrety")
    baza = _baza_podmiotu(a, NIP_A)
    zrzut = backup.zrob_snapshot(a, baza)

    wynik = backup.probne_odtworzenie(a, zrzut, tmp_path / "probne", sciezka_bazy=baza)

    assert wynik.udane is True
    assert wynik.rozbieznosci == ()


def test_lista_zrzutow_pokazuje_stare_nazwy_a_odsiewa_cudze(tmp_path: Path) -> None:
    """REGRESJA + izolacja w jednym. Zrzuty sprzed nie mają segmentu
    podmiotu i mają zostać na liście właściciela — zmiana konwencji nazw
    nie może mu ukryć kopii, które już leżą w `dane/backup/`. Zrzut z
    CUDZYM segmentem to jedyny przypadek, który znika."""
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog="sekrety")
    katalog = a.katalog_glowny / "dane" / "backup"
    katalog.mkdir(parents=True)
    (katalog / "eliczydlo-20260101T000000Z.db").write_bytes(b"stary uklad")
    (katalog / f"eliczydlo-{NIP_A}-20260815T120000Z.db").write_bytes(b"moj")
    (katalog / f"eliczydlo-{NIP_B}-20260815T120000Z.db").write_bytes(b"cudzy")

    nazwy = {z.nazwa_pliku for z in uslugi_backup.lista_zrzutow(a)}

    assert nazwy == {
        "eliczydlo-20260101T000000Z.db",
        f"eliczydlo-{NIP_A}-20260815T120000Z.db",
    }


# --------------------------------------------------------------------------
# — zadanie Harmonogramu Windows
# --------------------------------------------------------------------------


def test_zadanie_harmonogramu_dwoch_podmiotow_ma_rozne_nazwy(tmp_path: Path) -> None:
    """Jedna stała `-TaskName` znaczyła, że `Register-ScheduledTask` dla
    drugiego podmiotu NADPISUJE zadanie pierwszego — pierwszy przestaje
    pobierać faktury i nikt się o tym nie dowiaduje, bo zadanie o tej
    nazwie nadal jest na liście."""
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog="sekrety")
    b = _podmiot(tmp_path / "firma-b", nip=NIP_B, nazwa="B", sekrety_katalog="sekrety")

    assert harmonogram.nazwa_zadania(a) != harmonogram.nazwa_zadania(b)
    assert NIP_A in harmonogram.nazwa_zadania(a)
    assert NIP_B in harmonogram.nazwa_zadania(b)
    assert "\\" not in harmonogram.nazwa_zadania(a), (
        "ukośnik w -TaskName zakłada FOLDER w Harmonogramie Windows, "
        "a wtedy `schtasks /Query /TN` musiałby znać całą ścieżkę"
    )


def test_polecenie_rejestracji_niesie_config_wlasnego_podmiotu(tmp_path: Path) -> None:
    """Polecenie bez `--config` i z `-WorkingDirectory` katalogu PAKIETU
    znaczyło, że obie rejestracje pobierają faktury do tej samej bazy —
    czwartym szczeblem pierwszeństwa `core.config.wczytaj`, czyli
    szukaniem `config.toml` w górę od pakietu."""
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog="sekrety")
    b = _podmiot(tmp_path / "firma-b", nip=NIP_B, nazwa="B", sekrety_katalog="sekrety")

    tekst_a = harmonogram.polecenie_rejestracji(a)
    tekst_b = harmonogram.polecenie_rejestracji(b)

    assert f'--config "{a.plik_config}"' in tekst_a
    assert f'--config "{b.plik_config}"' in tekst_b
    assert str(b.plik_config) not in tekst_a
    assert f"-WorkingDirectory '{a.katalog_glowny}'" in tekst_a
    assert f"-TaskName '{harmonogram.nazwa_zadania(a)}'" in tekst_a


def test_polecenie_rejestracji_mowi_co_zrobic_ze_starym_zadaniem(
    tmp_path: Path,
) -> None:
    """Decyzja program nie przemianowuje zadania systemowego sam (całą
    resztą tego modułu czyta system wyłącznie `/Query`), ale ma
    powiedzieć, co z nim zrobić — inaczej stare `EliczydloKsefPull`
    zostaje obok nowego i oba pobierają do tej samej bazy."""
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog="sekrety")

    tekst = harmonogram.polecenie_rejestracji(a)

    assert harmonogram.NAZWA_ZADANIA_SPRZED_PODZIALU in tekst
    assert "Unregister-ScheduledTask" in tekst


def test_sprawdzenie_automatu_pyta_o_zadanie_wlasnego_podmiotu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Najcięższy z trzech skutków: `stan_automatu` pytał o jedną,
    wspólną nazwę, więc drugi podmiot ZAWSZE widział „automat
    zarejestrowany", także gdy własnego zadania nie miał. Cichy fałszywy
    zielony na ekranie, który ma ostrzegać przed brakiem pobrań."""
    a = _podmiot(tmp_path / "firma-a", nip=NIP_A, nazwa="A", sekrety_katalog="sekrety")
    b = _podmiot(tmp_path / "firma-b", nip=NIP_B, nazwa="B", sekrety_katalog="sekrety")

    zarejestrowane = {harmonogram.nazwa_zadania(a)}
    pytania: list[str] = []

    def zapytaj_schtasks_zapisujacy(nazwa: str) -> bool | None:
        pytania.append(nazwa)
        return nazwa in zarejestrowane

    # Podmiana zapytaj_schtasks, nie `zapytaj_system`: ta druga omijała gałąź, w której
    # stan_automatu wybiera nazwę zadania podmiotu, więc regresja nazwy przechodziła.
    monkeypatch.setattr(harmonogram, "zapytaj_schtasks", zapytaj_schtasks_zapisujacy)

    conn_a = _polaczenie(a, NIP_A)
    conn_b = _polaczenie(b, NIP_B)
    try:
        stan_a = harmonogram.stan_automatu(
            conn_a,
            teraz=_TERAZ,
            nazwa_zadania_podmiotu=harmonogram.nazwa_zadania(a),
        )
        stan_b = harmonogram.stan_automatu(
            conn_b,
            teraz=_TERAZ,
            nazwa_zadania_podmiotu=harmonogram.nazwa_zadania(b),
        )
    finally:
        conn_a.close()
        conn_b.close()

    assert stan_a.zadanie_w_systemie is True
    assert stan_b.zadanie_w_systemie is False, (
        "podmiot bez własnego zadania ma zobaczyć jego BRAK, nie cudzy zielony"
    )
    assert pytania == [harmonogram.nazwa_zadania(a), harmonogram.nazwa_zadania(b)]
    assert NIP_B in stan_b.komunikat
    assert NIP_A not in stan_b.komunikat


def test_zapytaj_schtasks_nie_ma_domyslnej_nazwy(tmp_path: Path) -> None:
    """REGRESJA na zapadkę, nie na zachowanie. Domyślna nazwa w
    `zapytaj_schtasks` była właśnie tym, co pozwalało pytać o cudze
    zadanie bez świadomej decyzji — jej brak ma zostać brakiem."""
    import inspect

    parametr = inspect.signature(harmonogram.zapytaj_schtasks).parameters["nazwa"]

    assert parametr.default is inspect.Parameter.empty


# --------------------------------------------------------------------------
# — dwa podmioty ZAŁOŻONE PROCEDURĄ, zero przecięć
# --------------------------------------------------------------------------

_DATA_STARTU = date(2026, 9, 1)


def _zaloz(
    katalog: Path,
    *,
    nip: str,
    nazwa: str,
    rejestr: Path,
    sekrety_katalog: str = "sekrety",
    forma_prawna: str = "jdg",
) -> inicjacja.WynikZalozenia:
    return inicjacja.zaloz_podmiot(
        katalog,
        kontekst=Kontekst.nowy(entity_id=nip, source="test", reason="izolacja"),
        nip=nip,
        nazwa=nazwa,
        data_rozpoczecia=_DATA_STARTU,
        sekrety_katalog=sekrety_katalog,
        rejestr=rejestr,
        forma_prawna=forma_prawna,
    )


def _sciezki_podmiotu(wynik: inicjacja.WynikZalozenia) -> dict[str, str]:
    """Wszystko, co ten podmiot zajmuje na dysku i w systemie, jednym
    słownikiem — łącznie z rzeczami leżącymi POZA jego katalogiem (
    ). Porównanie dwóch takich słowników jest całym testem."""
    cfg = config.wczytaj(sciezka_config=wynik.plik_config)
    return {
        "katalog": str(wynik.katalog.resolve()),
        "config": str(wynik.plik_config.resolve()),
        "baza": str(wynik.sciezka_bazy.resolve()),
        "eksport": str(cfg.sciezka("eksport").resolve()),
        "biezace": str(cfg.sciezka("biezace").resolve()),
        "backup_lokalny": str((cfg.katalog_glowny / "dane" / "backup").resolve()),
        "sekrety": str(cfg.sekrety_katalog.resolve()),
        "certyfikat_prod": str(sekrety.sciezka_sekretu(cfg, "ksef-prod.p12").resolve()),
        "secrets_toml": str(sekrety.sciezka_sekretu(cfg, "secrets.toml").resolve()),
        "zadanie_harmonogramu": harmonogram.nazwa_zadania(cfg),
        "segment_backupu": backup.segment_podmiotu(cfg),
    }


@pytest.fixture
def rejestr_dwoch(tmp_path: Path) -> Path:
    return tmp_path / "rejestr" / "podmioty.toml"


def test_dwa_podmioty_zalozone_procedura_nie_dziela_zadnej_sciezki(
    tmp_path: Path, rejestr_dwoch: Path
) -> None:
    """Test spinający z... Dwa podmioty założone jednym
    poleceniem, w dwóch katalogach — i ANI JEDNA wspólna wartość:
    ani ścieżka danych, ani plik sekretu, ani nazwa zadania systemowego,
    ani segment kopii zapasowych.

    Wartość tego testu jest w tym, że mierzy WYNIK PROCEDURY, a nie
    ręcznie napisanych configów. Nowy podmiot ma dostać izolację od
    pierwszej sekundy — szablon `config.toml`, który zgubiłby jedną z
    tych rzeczy, przechodziłby wszystkie testy wyżej.

    MUTACJA-DOWOD: celem jest linia `eksport = "dane/eksport"`
    w `uslugi.inicjacja.SZABLON_CONFIG` — wskazanie nią katalogu POZA
    katalogiem podmiotu (`"../wspolny-eksport"`) czerwieni ten test na
    kluczu `eksport`, nie ruszając pozostałych."""
    a = _zaloz(tmp_path / "firma-a", nip=NIP_A, nazwa="Firma A", rejestr=rejestr_dwoch)
    b = _zaloz(tmp_path / "firma-b", nip=NIP_B, nazwa="Firma B", rejestr=rejestr_dwoch)

    sciezki_a = _sciezki_podmiotu(a)
    sciezki_b = _sciezki_podmiotu(b)

    assert sciezki_a.keys() == sciezki_b.keys()
    wspolne = {k for k in sciezki_a if sciezki_a[k] == sciezki_b[k]}
    assert not wspolne, f"podmioty dzielą: {sorted(wspolne)}"
    assert not set(sciezki_a.values()) & set(sciezki_b.values()), (
        "żadna wartość jednego podmiotu nie ma prawa być wartością drugiego, "
        "nawet pod innym kluczem"
    )
    assert NIP_A in sciezki_a["zadanie_harmonogramu"]
    assert NIP_B in sciezki_b["zadanie_harmonogramu"]


def test_wspolny_katalog_sekretow_wskazany_przy_zakladaniu_tez_sie_rozchodzi(
    tmp_path: Path, rejestr_dwoch: Path, wspolny_katalog_sekretow: Path
) -> None:
    """Realny przypadek właściciela: oba podmioty mają wskazywać JEDEN,
    bezwzględny katalog sekretów poza repo (tak jest skonfigurowana
    dzisiejsza instalacja). Segment NIP-u z ma zadziałać także
    wtedy, gdy katalog wskazano jawnie przy zakładaniu."""
    wspolny = wspolny_katalog_sekretow.as_posix()
    a = _zaloz(
        tmp_path / "firma-a",
        nip=NIP_A,
        nazwa="Firma A",
        rejestr=rejestr_dwoch,
        sekrety_katalog=wspolny,
    )
    b = _zaloz(
        tmp_path / "firma-b",
        nip=NIP_B,
        nazwa="Firma B",
        rejestr=rejestr_dwoch,
        sekrety_katalog=wspolny,
    )

    cfg_a = config.wczytaj(sciezka_config=a.plik_config)
    cfg_b = config.wczytaj(sciezka_config=b.plik_config)

    assert cfg_a.sekrety_katalog_wspolny == cfg_b.sekrety_katalog_wspolny
    assert cfg_a.sekrety_katalog != cfg_b.sekrety_katalog
    assert cfg_a.sekrety_katalog.name == NIP_A
    assert cfg_b.sekrety_katalog.name == NIP_B
    assert sekrety.sciezka_sekretu(cfg_a, "ksef-prod.p12") != sekrety.sciezka_sekretu(
        cfg_b, "ksef-prod.p12"
    )


def test_zrzuty_dwoch_zalozonych_podmiotow_rozniaja_sie_nazwa(
    tmp_path: Path, rejestr_dwoch: Path
) -> None:
    """Nazwa zrzutu jest kluczem odczytu (`lista_zrzutow` globuje katalog),
    więc dwa podmioty kopiowane tym samym harmonogramem muszą się różnić
    NAZWĄ pliku, nie tylko katalogiem."""
    a = _zaloz(tmp_path / "firma-a", nip=NIP_A, nazwa="Firma A", rejestr=rejestr_dwoch)
    b = _zaloz(tmp_path / "firma-b", nip=NIP_B, nazwa="Firma B", rejestr=rejestr_dwoch)

    cfg_a = config.wczytaj(sciezka_config=a.plik_config)
    cfg_b = config.wczytaj(sciezka_config=b.plik_config)
    zrzut_a = backup.zrob_snapshot(cfg_a, a.sciezka_bazy)
    zrzut_b = backup.zrob_snapshot(cfg_b, b.sciezka_bazy)

    assert zrzut_a.name != zrzut_b.name
    assert backup.zrzut_nalezy_do(zrzut_a.name, NIP_A)
    assert not backup.zrzut_nalezy_do(zrzut_a.name, NIP_B)


def test_rejestr_zna_oba_podmioty_a_kazda_baza_zna_tylko_siebie(
    tmp_path: Path, rejestr_dwoch: Path
) -> None:
    """Dwie strony tej samej topologii. Rejestr jest JEDYNYM miejscem,
    które wie o obu firmach — bo leży poza bazami. Każda baza wie
    wyłącznie o sobie i odmawia otwarcia w kontekście drugiego configu,
    od pierwszego otwarcia, a nie od pierwszego księgowania."""
    a = _zaloz(tmp_path / "firma-a", nip=NIP_A, nazwa="Firma A", rejestr=rejestr_dwoch)
    b = _zaloz(tmp_path / "firma-b", nip=NIP_B, nazwa="Firma B", rejestr=rejestr_dwoch)

    wpisy = rejestr_podmiotow.wczytaj(rejestr_dwoch)
    assert {w.entity_id for w in wpisy} == {NIP_A, NIP_B}
    assert {w.plik_config for w in wpisy} == {
        a.plik_config.resolve(),
        b.plik_config.resolve(),
    }

    cfg_b = config.wczytaj(sciezka_config=b.plik_config)
    conn = db.polacz(a.sciezka_bazy)
    try:
        with pytest.raises(BazaError):
            uslugi_podmiot.zapewnij_podmiot(cfg_b, conn)
    finally:
        conn.close()


def test_jdg_i_spolka_obok_siebie_maja_ten_sam_schemat_i_rozne_ksiegi(
    tmp_path: Path, rejestr_dwoch: Path
) -> None:
    """Cena decyzji zmierzona zamiast obiecanej.

    Migracje NIE rozgałęziają się po formie prawnej: baza spółki dostaje
    pusty `kpir_wpis`, baza JDG — pusty `konto`. To jest wybrany koszt,
    nie przeoczenie, bo `schema_migrations` musi jednoznacznie odpowiadać
    na pytanie „jaka to wersja bazy" — na niej stoi odtworzenie z kopii
    zapasowej. Test pilnuje OBU stron tej decyzji naraz: schemat ma być
    identyczny, a rozpoznana księga — różna. Gdyby ktoś kiedyś
    „posprzątał" migracje warunkiem po formie prawnej, ta asercja
    czerwieni się pierwsza.

    Pusta tabela nie kłamie; kłamie dopiero ekran, który ją pokaże — i to
    jest problem warstwy GUI, nie tej."""
    jednoosobowa = _zaloz(
        tmp_path / "firma-a",
        nip=NIP_A,
        nazwa="Firma A",
        rejestr=rejestr_dwoch,
        forma_prawna="jdg",
    )
    spolka = _zaloz(
        tmp_path / "firma-b",
        nip=NIP_B,
        nazwa="Firma B sp. z o.o.",
        rejestr=rejestr_dwoch,
        forma_prawna="sp_zoo",
    )

    assert jednoosobowa.rodzaj_ksiegi == "kpir"
    assert spolka.rodzaj_ksiegi == "ksiegi_handlowe"
    assert jednoosobowa.migracje == spolka.migracje, (
        ": wszystkie migracje stosują się do każdej bazy"
    )

    def _tabele(sciezka: Path) -> set[str]:
        conn = db.polacz(sciezka)
        try:
            return {
                nazwa
                for (nazwa,) in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        finally:
            conn.close()

    tabele_jdg = _tabele(jednoosobowa.sciezka_bazy)
    tabele_spolki = _tabele(spolka.sciezka_bazy)

    assert tabele_jdg == tabele_spolki
    assert {"kpir_wpis", "konto", "dekret", "zapis"} <= tabele_spolki, (
        "spółka ma pusty kpir_wpis, JDG ma pusty plan kont — obie tabele "
        "istnieją w obu bazach i obie są puste"
    )

    # Izolacja z nie słabnie od tego, że podmioty mają różne formy.
    assert not set(_sciezki_podmiotu(jednoosobowa).values()) & set(
        _sciezki_podmiotu(spolka).values()
    )
