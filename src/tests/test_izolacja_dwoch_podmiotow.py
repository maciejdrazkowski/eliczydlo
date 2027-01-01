"""ODBIÓR TORU.

Sześć testów a–f, po jednym na każde zdanie z listy „czego NIE MA" w
Każdy cytuje swoje zdanie w docstringu dosłownie, żeby dało się
sprawdzić, że mierzy to, czego brakowało, a nie coś obok.

Scenariusz jest jeden: **JDG na KPiR i spółka z o.o. na pełnych
księgach, obok siebie, w jednym systemie plików i jednej instalacji.**
Dwa podmioty tej samej formy dowiodłyby izolacji dwóch kopii tego samego.
Oba powstają procedurą produkcyjną (`uslugi.inicjacja.zaloz_podmiot`,
fixture `dwa_podmioty_jdg_i_spolka` w `conftest.py`) — fikstura zbudowana
ręcznie sprawdzałaby, czy kod zgadza się z tą fiksturą.

Granica, wprost: mierzy **izolację i
topologię**, nie księgowanie spółki. Zdolność prowadzenia ksiąg
handlowych jest zakresem; tutaj spółka jest drugim podmiotem, nie
drugim zbiorem reguł księgowych.

Co ten plik mierzy inaczej niż `test_izolacja_sekrety_backup_
harmonogram.py`: tamta bierze każdy MECHANIZM osobno (ścieżka sekretu,
segment backupu, nazwa zadania) na configach pisanych ręcznie. Ta bierze
CAŁE URUCHOMIENIA — polecenia z wiersza poleceń i okno programu — na
podmiotach założonych procedurą, i pyta, czy po ich wykonaniu cokolwiek
jednej firmy widać u drugiej.

MUTACJA-DOWOD — pięć celów, każdy zmierzony osobno (mutacja
zastosowana, bieg czerwony, mutacja cofnięta, bieg zielony). Każda trafia
w JEDNĄ gałąź i czerwieni DOKŁADNIE JEDEN z sześciu testów — reszta w tym
samym biegu zostaje zielona, więc widać, czego dowiódł który:
  1. `core/config.Konfiguracja.sekrety_katalog` — zwrócenie
     `sekrety_katalog_wspolny` bez segmentu NIP-u (układ sprzed);
     czerwieni się test (b).
  2. `core/backup.wyslij_do_celow` — `gniazdo = root` bez segmentu
     podmiotu (układ sprzed); czerwieni się test (c).
  3. `uslugi/harmonogram.nazwa_zadania` — zwrócenie samego
     `PREFIKS_ZADANIA` (jedna stała nazwa sprzed); czerwieni się
     test (d).
  4. `core/backup.zrob_snapshot` — nazwa zrzutu bez segmentu NIP-u
     (`eliczydlo-{znacznik}.db`, układ sprzed); czerwieni się
     test (a). Zmierzone przy okazji: oba zrzuty wychodzą wtedy pod
     nazwą IDENTYCZNĄ, bo znacznik ma rozdzielczość sekundy.
  5. `gui/przelaczanie.PrzelacznikPodmiotu.przelacz` — nowy wątek
     otwiera STARĄ bazę; czerwieni się test (f). Czerwień przychodzi
     tam przez przekroczony czas oczekiwania na `okno_zbudowane`, nie
     przez asercję o danych — i tak ma być: `zapewnij_podmiot` odmawia
     otwarcia bazy JDG w imieniu spółki, więc okno się nie buduje w
     ogóle. Przeciek jest zatrzymany szczebel niżej, niż sięga ten test.

Testu (e) nie czerwieni żadna z powyższych: mierzy on ISTNIENIE drogi
(`--config` z argv okna), a nie rozdzielenie przestrzeni nazw. Jego
mutacja to usunięcie parsowania w `gui.aplikacja._wskazany_config` —
zrobione i zmierzone w paczce która tę drogę wprowadziła.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import backup, config as core_config, db, sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import aplikacja as gui_aplikacja
from eliczydlo.gui import okno_glowne as okno_glowne_modul
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.przelaczanie import PrzelacznikPodmiotu
from eliczydlo.gui.screens import kontrahenci as kontrahenci_modul
from eliczydlo.gui.screens import ksiegi_plan_kont as plan_kont_modul
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import harmonogram
from tests.stare_fikstury import (
    DATA_ROZPOCZECIA_TESTOWA,
    NIP_TESTOWY,
    NIP_TESTOWY_SPOLKA,
    DwaPodmioty,
)
from tests.test_core_sekrety import _wygeneruj_p12

NIP_JDG = NIP_TESTOWY
NIP_SPOLKA = NIP_TESTOWY_SPOLKA
# Fikcyjny NIP z poprawną sumą kontrolną: kontrahent wpisany tylko do bazy JDG.
NIP_KONTRAHENTA_JDG = "1234563218"
ROK = DATA_ROZPOCZECIA_TESTOWA.year
_TERAZ = datetime(2026, 8, 29, 9, 0, tzinfo=UTC)


# --- narzędzia wspólne -------------------------------------------------


# Domknięcie obiektów Qt (odłożone usunięcia + zebranie cykli) mieszkało
# tutaj wcześniej jako lokalne `_domknij_obiekty_qt`, wołane z dwóch
# miejsc tego pliku. Robi to teraz WSPÓLNY, autouse fixture
# `_domkniecie_obiektow_qt` w `conftest.py` — po każdym teście proszącym o
# `qtbot`/`qapp`, czyli także w dwudziestu pozostałych plikach GUI, które
# porzucają `StanAplikacji` tak samo, a sprzątania nie miały. Powód,
# pomiar i kontrakt kolejności względem `_czyste_qsettings` są w
# docstringu tamtego fixture'a; kopia tutaj rozjechałaby się z nim przy
# pierwszej zmianie.


def _cli(plik_config: Path, *argv: str) -> int:
    """Uruchomienie programu tak, jak robi to właściciel: przez `main`, z
    jawnym `--config`. Nie przez wywołanie usługi — pytanie (a) brzmi
    „czy DWA URUCHOMIENIA się nie mieszają", a uruchomienie zaczyna się w
    parserze i kończy na `conn.close`."""
    return main(["--config", str(plik_config), *argv])


def _cfg(wynik) -> Konfiguracja:
    return core_config.wczytaj(sciezka_config=wynik.plik_config)


def _z_dysku(sciezka_bazy: Path, odczyt):
    """Odczyt świeżym, krótkotrwałym połączeniem — nigdy przez
    `watek.conn`, który jest wyłączną własnością wątku roboczego
    (wzorzec z `test_gui_przelacznik_podmiotu.py`)."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def _dziennik(sciezka_bazy: Path) -> list[tuple[str, str]]:
    return _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT operacja, entity_id FROM dziennik_zdarzen ORDER BY id"
        ).fetchall(),
    )


def _pliki(katalog: Path) -> set[str]:
    if not katalog.is_dir():
        return set()
    return {p.name for p in katalog.iterdir() if p.is_file()}


def _wstaw_wpis_ksiegi(conn: sqlite3.Connection, opis: str) -> None:
    """Jeden wiersz KPiR wprost w SQL — test (f) nie sprawdza księgowania,
    tylko to, czy wiersze JEDNEJ firmy potrafią pokazać się w oknie
    DRUGIEJ. Wstawka przez usługę wymagałaby koperty, kontrahenta i
    dowodu, czyli trzech rzeczy nieistotnych dla pytania."""
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa,
            kol7_adres, kol8_opis, kol9_wartosc_sprzedanych_towarow,
            kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki,
            kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi,
            zrodlo_typ, miesiac_zamkniety
        ) VALUES (?, 1, ?, ?, 'RECZNY/1', 'Dostawca', 'ul. Testowa 1',
                  ?, 0, 0, 0, 100, 0, 0, 0, 100, 0, 0, '',
                  'dowod_wewnetrzny', 0)
        """,
        (ROK, f"{ROK}-03", f"{ROK}-03-15", opis),
    )
    conn.commit()


def _wstaw_kontrahenta(conn: sqlite3.Connection, nip: str, nazwa: str) -> None:
    """Jeden wiersz kartoteki kontrahentów wprost w SQL. Ekran Kontrahenci czyta go z tej
    samej tabeli `kontrahenci_cache` w obu formach prawnych, więc to dana widoczna na
    wspólnym ekranie, nie tylko w księdze JDG."""
    conn.execute(
        "INSERT INTO kontrahenci_cache (nip, nazwa, adres, data_zapisu) VALUES (?, ?, ?, ?)",
        (nip, nazwa, "ul. Testowa 2, 00-001 Warszawa", f"{ROK}-03-16T08:00:00Z"),
    )
    conn.commit()


class _FalszywaAplikacja:
    """Zamiast `QApplication`: ta sama powierzchnia, której używa `uruchom()`, a `exec()`
    wraca od razu (bez pętli zdarzeń)."""

    def __init__(self, argv) -> None:
        pass

    def setOrganizationName(self, nazwa: str) -> None:
        pass

    def setApplicationName(self, nazwa: str) -> None:
        pass

    def setStyleSheet(self, arkusz: str) -> None:
        pass

    def exec(self) -> int:
        return 0


def _wlacz_cel_w_chmurze(plik_config: Path) -> None:
    """Włącza w `config.toml` ten sam, WSPÓLNY cel w chmurze.

    Świeży `config.toml` ma cel nieaktywny i bez ścieżki — świadomie
    (`uslugi.inicjacja.SZABLON_CONFIG`, punkt 3). Właściciel uzupełnia go
    po ręcznym `rclone config`, a mając już jeden działający remote crypt
    wpisze DOKŁADNIE TEN SAM napis w obu firmach: hasło crypt nie
    przechodzi przez program, więc drugi remote to drugie ręczne
    ustawienie. Ta funkcja odtwarza właśnie ten, najczęstszy układ — czyli
    ten, w którym przeciek jest realny, a nie teoretyczny."""
    tekst = plik_config.read_text(encoding="utf-8")
    tekst = tekst.replace(
        'rclone_remote_crypt = ""', 'rclone_remote_crypt = "gdrive-crypt"'
    )
    tekst = tekst.replace('sciezka = ""', 'sciezka = "gdrive-crypt:"')
    tekst = tekst.replace(
        "aktywny = false  # DO UZUPEŁNIENIA", "aktywny = true  # uzupełnione"
    )
    tekst = tekst.replace('rclone_exe = "rclone"', 'rclone_exe = "rclone-atrapa"')
    plik_config.write_text(tekst, encoding="utf-8")


def _rclone_atrapa(zebrane: list[list[str]]):
    """Atrapa `subprocess.run` dla rclone: `listremotes` zna remote crypt,
    `copy` i `cryptcheck` zawsze się udają. Zbiera argumenty, bo to ONE są tu
    dowodem — ścieżka zdalna nie wraca żadnym innym kanałem."""

    def uruchom(argumenty, **kwargs):  # noqa: ANN001, ANN003 — atrapa subprocess.run
        zebrane.append(list(argumenty))
        if argumenty[1] == "listremotes":
            return subprocess.CompletedProcess(
                argumenty, 0, stdout="gdrive-crypt: crypt\n", stderr=""
            )
        return subprocess.CompletedProcess(argumenty, 0, stdout="", stderr="")

    return uruchom


# ======================================================================
# (a) dwa uruchomienia z dwoma config.toml
# ======================================================================


def test_a_dwa_uruchomienia_nie_mieszaja_eksportow_zrzutow_ani_dziennika(
    dwa_podmioty_jdg_i_spolka: DwaPodmioty,
) -> None:
    """(a) „dwa uruchomienia z dwoma `config.toml` nie mieszają
    eksportów, zrzutów ani dziennika zdarzeń".

    Każda firma dostaje uruchomienia właściwe dla SWOJEJ księgi — JDG
    zapisuje remanent początkowy (pozycja 1 KPiR), spółka otwiera okres
    obrotowy, zasiewa plan kont i eksportuje zestawienie obrotów i sald.
    To nie jest ozdoba scenariusza: gdyby obie robiły to samo, test
    mierzyłby dwie kopie jednego przebiegu, a nie dwie firmy.

    Trzy kanały, po jednym na rzeczownik z cytatu:

    * **eksporty** — katalogi `dane/eksport` są rozłączne, a plik, który
      powstał tylko u spółki (zestawienie obrotów i sald), u JDG nie
      istnieje;
    * **zrzuty** — nazwy niosą segment NIP-u. Oba zrzuty wychodzą tu
      zwykle w TEJ SAMEJ sekundzie UTC, więc bez segmentu miałyby nazwę
      identyczną — przy wspólnym celu w chmurze zostałby po nich jeden
      plik;
    * **dziennik zdarzeń** — wpisy każdej bazy są stemplowane wyłącznie
      własnym `entity_id`, a operacja wykonana u jednej firmy nie
      pojawia się u drugiej. Sprawdzane też w wyeksportowanym
      `dziennik-zdarzen.jsonl`, bo to on trafia do kontroli."""
    dwa = dwa_podmioty_jdg_i_spolka
    cfg_jdg, cfg_spolka = _cfg(dwa.jdg), _cfg(dwa.spolka)

    # Rozpoznanie księgi — warunek wstępny całego scenariusza. Gdyby obie
    # firmy prowadziły tę samą księgę, poniższe uruchomienia nie byłyby
    # „uruchomieniami dwóch firm", tylko dwoma biegami tego samego.
    assert cfg_jdg.rodzaj_ksiegi == "kpir"
    assert cfg_spolka.rodzaj_ksiegi == "ksiegi_handlowe"

    assert _cli(
        dwa.jdg.plik_config,
        "kpir", "remanent",
        "--rok", str(ROK),
        "--data", DATA_ROZPOCZECIA_TESTOWA.isoformat(),
        "--wartosc", "0",
        "--spis-pusty",
    ) == 0
    assert _cli(
        dwa.spolka.plik_config,
        "ksiegi", "okres", "otworz",
        "--nazwa", str(ROK),
        "--od", DATA_ROZPOCZECIA_TESTOWA.isoformat(),
        "--do", f"{ROK}-12-31",
    ) == 0
    assert _cli(
        dwa.spolka.plik_config,
        "ksiegi", "osoba", "ustal",
        "--nazwa", "Anna Testowa",
        "--od", DATA_ROZPOCZECIA_TESTOWA.isoformat(),
    ) == 0
    assert _cli(
        dwa.spolka.plik_config,
        "ksiegi", "konto", "zasiej",
        "--od", DATA_ROZPOCZECIA_TESTOWA.isoformat(),
    ) == 0
    assert _cli(
        dwa.spolka.plik_config, "ksiegi", "obroty", "--okres", "1", "--csv"
    ) == 0
    assert _cli(dwa.jdg.plik_config, "backup", "zrzut") == 0
    assert _cli(dwa.spolka.plik_config, "backup", "zrzut") == 0

    # --- eksporty ---
    eksport_jdg = cfg_jdg.sciezka("eksport")
    eksport_spolka = cfg_spolka.sciezka("eksport")
    assert eksport_jdg != eksport_spolka
    assert eksport_spolka not in eksport_jdg.parents
    assert eksport_jdg not in eksport_spolka.parents

    tylko_u_spolki = {n for n in _pliki(eksport_spolka) if n.startswith("obroty-salda-")}
    assert tylko_u_spolki, "zestawienie obrotów i sald spółki nie powstało"
    assert not (tylko_u_spolki & _pliki(eksport_jdg)), (
        "plik wyeksportowany przez spółkę pojawił się w katalogu eksportu "
        "JDG — dwa uruchomienia trafiły w jeden katalog"
    )

    # --- zrzuty ---
    zrzuty_jdg = sorted(_pliki(cfg_jdg.katalog_glowny / "dane" / "backup"))
    zrzuty_spolka = sorted(_pliki(cfg_spolka.katalog_glowny / "dane" / "backup"))
    assert len(zrzuty_jdg) == 1 and len(zrzuty_spolka) == 1
    assert NIP_JDG in zrzuty_jdg[0]
    assert NIP_SPOLKA in zrzuty_spolka[0]
    assert zrzuty_jdg[0] != zrzuty_spolka[0], (
        "oba zrzuty mają tę samą nazwę — znacznik czasu ma rozdzielczość "
        "sekundy, więc bez segmentu NIP-u dwie firmy kopiowane jednym "
        "harmonogramem nadpisują się w celu w chmurze"
    )
    assert not backup.zrzut_nalezy_do(zrzuty_spolka[0], NIP_JDG)
    assert not backup.zrzut_nalezy_do(zrzuty_jdg[0], NIP_SPOLKA)

    # --- dziennik zdarzeń ---
    dziennik_jdg = _dziennik(dwa.jdg.sciezka_bazy)
    dziennik_spolka = _dziennik(dwa.spolka.sciezka_bazy)
    assert {e for _op, e in dziennik_jdg} == {NIP_JDG}
    assert {e for _op, e in dziennik_spolka} == {NIP_SPOLKA}

    operacje_jdg = {op for op, _e in dziennik_jdg}
    operacje_spolka = {op for op, _e in dziennik_spolka}
    assert "remanent_poczatkowy" in operacje_jdg
    assert "zasianie_planu_kont" in operacje_spolka
    assert "zasianie_planu_kont" not in operacje_jdg, (
        "operacja wykonana na bazie spółki zostawiła ślad w dzienniku JDG"
    )
    assert "remanent_poczatkowy" not in operacje_spolka

    # Dziennik EKSPORTOWANY — to on trafia do kontroli skarbowej, więc
    # sam wiersz w bazie nie wystarcza za dowód. Powstaje po stronie JDG,
    # bo `uslugi.eksport.eksportuj_po_zmianie` wisi dziś na mutacjach KPiR;
    # po stronie spółki pytanie brzmi więc odwrotnie i mocniej: czy w JEJ
    # katalogu eksportu jest cokolwiek, co mówi o JDG.
    jsonl_jdg = (eksport_jdg / "dziennik-zdarzen.jsonl").read_text(encoding="utf-8")
    assert NIP_JDG in jsonl_jdg, "dziennik JDG nie niesie własnego podmiotu"
    assert NIP_SPOLKA not in jsonl_jdg

    def _obcy_nip_w_eksportach(katalog: Path, obcy: str) -> list[str]:
        return [
            p.name
            for p in katalog.iterdir()
            if p.is_file() and obcy in p.read_text(encoding="utf-8", errors="replace")
        ]

    assert _obcy_nip_w_eksportach(eksport_jdg, NIP_SPOLKA) == []
    assert _obcy_nip_w_eksportach(eksport_spolka, NIP_JDG) == []


# ======================================================================
# (b) sekrety
# ======================================================================


def test_b_sekrety_jdg_sa_nieosiagalne_z_konfiguracji_spolki(
    dwa_podmioty_jdg_i_spolka: DwaPodmioty,
) -> None:
    """(b) „sekrety podmiotu A są nieosiągalne z konfiguracji podmiotu B
    ".

    Oba `config.toml` wskazują TEN SAM, bezwzględny katalog sekretów —
    tak jest skonfigurowana instalacja właściciela i tak wychodzi z
    procedury startu, gdy poda się jej katalog wspólny. To jest układ, w
    którym przeciek jest realny: przed nazwy plików były kluczowane
    wyłącznie środowiskiem (`ksef-prod.p12`), więc dwie firmy dostawały
    jeden certyfikat.

    Skutek, gdyby ten test czerwienił: faktura spółki podpisana
    certyfikatem JDG. Certyfikat KSeF jest wydawany NA NIP — to jest
    skutek prawny, nie usterka interfejsu, i wygląda dokładnie jak
    „działa"."""
    dwa = dwa_podmioty_jdg_i_spolka
    cfg_jdg, cfg_spolka = _cfg(dwa.jdg), _cfg(dwa.spolka)

    # Wspólny katalog jest tu warunkiem testu, nie jego tłem: rozdzielenie
    # przez dwa różne katalogi nie dowodziłoby niczego o kodzie.
    assert cfg_jdg.sekrety_katalog_wspolny == cfg_spolka.sekrety_katalog_wspolny
    assert cfg_jdg.sekrety_katalog_wspolny == dwa.sekrety_wspolne

    cfg_jdg.sekrety_katalog.mkdir(parents=True, exist_ok=True)
    plik_jdg = cfg_jdg.sekrety_katalog / "ksef-prod.p12"
    plik_jdg.write_bytes(_wygeneruj_p12(None))

    assert sekrety.sciezka_sekretu(cfg_jdg, "ksef-prod.p12") == plik_jdg
    assert sekrety.sciezka_sekretu(cfg_spolka, "ksef-prod.p12") != plik_jdg
    assert not sekrety.sciezka_sekretu(cfg_spolka, "ksef-prod.p12").exists()

    # Sama różnica ścieżek nie wystarcza — liczy się, czy odczyt NAPRAWDĘ
    # nie sięgnie po cudzy plik.
    assert sekrety.wczytaj_certyfikat_ksef(cfg_jdg, "prod") is not None
    assert sekrety.wczytaj_certyfikat_ksef(cfg_spolka, "prod") is None

    # `secrets.toml` (hasło do .p12, token e-US) jest osobnym plikiem w
    # osobnym katalogu — token e-US należy do konkretnego podatnika, a
    # JPK spółki wysłane tokenem właściciela JDG to ten sam rodzaj
    # skutku, co faktura podpisana cudzym certyfikatem.
    assert sekrety.sciezka_sekretu(cfg_jdg, "secrets.toml") != sekrety.sciezka_sekretu(
        cfg_spolka, "secrets.toml"
    )


# ======================================================================
# (c) cel backupu w chmurze
# ======================================================================


def test_c_wysylka_do_celow_dwoch_podmiotow_nie_nadpisuje_sie_w_chmurze(
    dwa_podmioty_jdg_i_spolka: DwaPodmioty, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(c) „`wyslij_do_celow` dwóch podmiotów nie nadpisuje się w celu
    chmurowym ".

    Oba configi wskazują ten sam remote crypt — bo hasło crypt nie
    przechodzi przez program, więc drugi remote znaczy drugie ręczne
    `rclone config`, a właściciel mający już działający wpisze ten sam
    napis w obu firmach.

    Idzie przez `backup zrzut --wyslij`, czyli przez uruchomienie, a nie
    przez samo wywołanie `wyslij_do_celow`: pytanie odbiorcze brzmi, czy
    dwa POLECENIA nie nadpisują sobie kopii, a polecenie składa zrzut i
    wysyłkę w jedno.

    Sprawdzane są też ścieżki `rclone cryptcheck`, nie tylko `copy` — przy
    wspólnym katalogu drugi podmiot zbierałby niezgodności, których nie
    spowodował."""
    dwa = dwa_podmioty_jdg_i_spolka
    _wlacz_cel_w_chmurze(dwa.jdg.plik_config)
    _wlacz_cel_w_chmurze(dwa.spolka.plik_config)

    # Wysyłka pomija katalog eksportu, gdy jest pusty — a to właśnie
    # eksporty obu firm mieszały się w jednym `{root}/eksport`. Bez pliku
    # test mierzyłby tylko połowę przecieku.
    for wynik in (dwa.jdg, dwa.spolka):
        eksport = _cfg(wynik).sciezka("eksport")
        eksport.mkdir(parents=True, exist_ok=True)
        (eksport / f"kpir-{ROK}.csv").write_text("cokolwiek", encoding="utf-8")

    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _rclone_atrapa(wywolania))

    assert _cli(dwa.jdg.plik_config, "backup", "zrzut", "--wyslij") == 0
    assert _cli(dwa.spolka.plik_config, "backup", "zrzut", "--wyslij") == 0

    # Pozycje argumentów liczone bez flag (`cryptcheck --one-way <lok> <zdalny>`),
    # inaczej flaga przesuwa cel i test porównuje ścieżkę lokalną.
    pozycyjne = [
        [x for x in a if not x.startswith("--")]
        for a in wywolania
        if a[1] in ("copy", "cryptcheck")
    ]
    zdalne = [p[3] for p in pozycyjne]
    katalogi_jdg = {s for s in zdalne if f"/{NIP_JDG}/" in s + "/"}
    katalogi_spolka = {s for s in zdalne if f"/{NIP_SPOLKA}/" in s + "/"}

    assert katalogi_jdg == {
        f"gdrive-crypt:/{NIP_JDG}/db",
        f"gdrive-crypt:/{NIP_JDG}/eksport",
    }
    assert katalogi_spolka == {
        f"gdrive-crypt:/{NIP_SPOLKA}/db",
        f"gdrive-crypt:/{NIP_SPOLKA}/eksport",
    }
    assert not (katalogi_jdg & katalogi_spolka)
    assert set(zdalne) == katalogi_jdg | katalogi_spolka, (
        "któraś wysyłka poszła pod ścieżkę BEZ segmentu podmiotu — dwie "
        "firmy mieszają wtedy zrzuty i eksporty w jednym katalogu, "
        "nierozróżnialne po nazwie"
    )


# ======================================================================
# (d) zadanie Harmonogramu Windows
# ======================================================================


def test_d_rejestracja_harmonogramu_spolki_nie_kasuje_zadania_jdg_ani_o_nim_nie_klamie(
    dwa_podmioty_jdg_i_spolka: DwaPodmioty, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(d) „rejestracja harmonogramu dla B nie kasuje zadania A i nie
    kłamie o jego stanie ".

    Dwa skutki jednej stałej nazwy, oba mierzone tutaj:

    1. **kasowanie** — `Register-ScheduledTask` z tą samą `-TaskName`
       NADPISUJE zadanie. Program nie rejestruje zadań sam (czyta system
       wyłącznie `/Query`), więc dowodem jest polecenie, które WYPISUJE:
       jeżeli obie firmy dostają w nim tę samą nazwę, druga rejestracja
       skasuje pierwszą — i zrobi to ręką właściciela.
    2. **kłamstwo o stanie** — `stan_automatu` pytające o jedną nazwę
       pokazywało drugiemu podmiotowi „automat zarejestrowany" także
       wtedy, gdy własnego automatu nie miał. Cichy fałszywy zielony na
       ekranie, który ma OSTRZEGAĆ przed brakiem pobrań.

    Sprawdzane jest też, że polecenie niesie `--config` własnej firmy:
    bez niego obie rejestracje pobierałyby faktury do TEJ SAMEJ bazy —
    czwartym szczeblem pierwszeństwa `core.config.wczytaj`, czyli
    szukaniem w górę od katalogu pakietu."""
    dwa = dwa_podmioty_jdg_i_spolka
    cfg_jdg, cfg_spolka = _cfg(dwa.jdg), _cfg(dwa.spolka)

    nazwa_jdg = harmonogram.nazwa_zadania(cfg_jdg)
    nazwa_spolka = harmonogram.nazwa_zadania(cfg_spolka)
    assert nazwa_jdg != nazwa_spolka
    assert NIP_JDG in nazwa_jdg and NIP_SPOLKA in nazwa_spolka

    # 1. Polecenie rejestracji spółki nie wymienia nazwy zadania JDG.
    polecenie_spolki = harmonogram.polecenie_rejestracji(cfg_spolka)
    assert f"-TaskName '{nazwa_spolka}'" in polecenie_spolki
    assert f"-TaskName '{nazwa_jdg}'" not in polecenie_spolki
    assert f'--config "{cfg_spolka.plik_config}"' in polecenie_spolki
    assert str(cfg_jdg.plik_config) not in polecenie_spolki
    # Katalog roboczy zadania to katalog TEGO podmiotu — nie katalog
    # pakietu, od którego szukanie w górę trafia w cudzy config.
    assert f"-WorkingDirectory '{cfg_spolka.katalog_glowny}'" in polecenie_spolki

    # 2. System zna WYŁĄCZNIE zadanie JDG. Spółka ma zobaczyć „nie ma", a
    #    nie cudzy zielony. Podmieniamy `zapytaj_schtasks`, z której `stan_automatu`
    #    czyta system, a nie `zapytaj_system`: ta druga zwraca wynik dla nazwy, którą test
    #    zna z góry, więc błędna nazwa w `stan_automatu` byłaby przez nią niewidoczna.
    zapytane: list[str] = []

    def _schtasks_zna_tylko_jdg(nazwa: str) -> bool:
        zapytane.append(nazwa)
        return nazwa == nazwa_jdg

    monkeypatch.setattr(harmonogram, "zapytaj_schtasks", _schtasks_zna_tylko_jdg)

    def _stan(cfg: Konfiguracja, sciezka_bazy: Path):
        return _z_dysku(
            sciezka_bazy,
            lambda c: harmonogram.stan_automatu(
                c,
                teraz=_TERAZ,
                nazwa_zadania_podmiotu=harmonogram.nazwa_zadania(cfg),
            ),
        )

    stan_jdg = _stan(cfg_jdg, dwa.jdg.sciezka_bazy)
    stan_spolki = _stan(cfg_spolka, dwa.spolka.sciezka_bazy)

    assert stan_jdg.zadanie_w_systemie is True
    assert stan_spolki.zadanie_w_systemie is False, (
        "spółka widzi zadanie JDG jako swoje — ekran, który ma ostrzegać "
        "przed brakiem pobrań, pokazuje cudzy zielony"
    )
    assert stan_spolki.nazwa_zadania == nazwa_spolka
    assert zapytane == [nazwa_jdg, nazwa_spolka], (
        "`stan_automatu` zapytał systemu o inną nazwę niż nazwa podmiotu, "
        "w którego imieniu został wywołany"
    )


# ======================================================================
# (e) i (f) — okno programu
# ======================================================================


@pytest.fixture
def watek_na_spolce(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Wątek bazy otwarty na configu SPÓŁKI — czyli start programu na
    drugim podmiocie."""
    cfg = _cfg(dwa_podmioty_jdg_i_spolka.spolka)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=10000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


@pytest.fixture
def przelacznik_na_jdg(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Przełącznik z otwartą JDG i zbudowanym oknem — stan po normalnym
    starcie programu."""
    dwa = dwa_podmioty_jdg_i_spolka
    cfg = _cfg(dwa.jdg)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=10000):
        watek.start()

    przelacznik = PrzelacznikPodmiotu(cfg, watek, rejestr=dwa.rejestr)
    przelacznik.zbuduj_okno()
    yield przelacznik
    # Okna NIE idą do `qtbot.addWidget`: przełącznik sam kasuje stare okno
    # (`deleteLater`), a `qtbot` przy sprzątaniu wołałby `close` na
    # obiekcie, którego strona C++ już nie istnieje (wzorzec z
    # `test_gui_przelacznik_podmiotu.py`).
    ostatnie = przelacznik.okno
    if ostatnie is not None:
        ostatnie.close()
        ostatnie.deleteLater()
    przelacznik.watek.zatrzymaj()
    przelacznik.watek.wait()
    przelacznik.deleteLater()
    # Odłożone usunięcia wystawione wyżej domyka wspólny fixture
    # `_domkniecie_obiektow_qt` z `conftest.py` — patrz uwaga na górze pliku.


def _przelacz_i_poczekaj(qtbot, pomost_zadan, przelacznik, entity_id: str) -> OknoGlowne:
    """Przełączenie z czekaniem na NOWE okno, drogą kliknięcia w
    nagłówku (emisja sygnału okna), a nie wywołaniem `przelacz` wprost."""
    stare_okno = przelacznik.okno
    assert stare_okno is not None
    qtbot.waitUntil(lambda: przelacznik.watek.zadan_w_toku() == 0, timeout=15000)
    with qtbot.waitSignal(przelacznik.okno_zbudowane, timeout=15000) as blok:
        stare_okno.zadano_przelaczenie_podmiotu.emit(entity_id)
    okno = blok.args[0]
    pomost_zadan.sledz(przelacznik.watek)
    return okno


def test_e_gui_da_sie_wystartowac_na_drugim_configu(
    qtbot, dwa_podmioty_jdg_i_spolka: DwaPodmioty, watek_na_spolce, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(e) „GUI da się wystartować na drugim configu ".

    Do `gui.aplikacja.uruchom` przyjmowało `argv` i nigdy go nie
    parsowało — `argv` szło WYŁĄCZNIE do Qt, a jedyną drogą do drugiej
    bazy z okna była zmienna `ELICZYDLO_CONFIG`. Test idzie tą samą
    ścieżką co uruchomienie z wiersza poleceń: `--config` z argv →
    `core_config.wczytaj` → `WatekBazy` → okno.

    Startuje na SPÓŁCE, nie na JDG. Podmiot startowy programu jest tym,
    którego config leży „w górę od pakietu", więc uruchomienie okna na
    drugim podmiocie jest dokładnie tym, czego nie dało się zrobić."""
    dwa = dwa_podmioty_jdg_i_spolka
    cfg_ze_startu, watek = watek_na_spolce

    # 0. Start programu z argv: `uruchom` sam czyta `--config` i wczytuje ten config. Zmienna
    #    ELICZYDLO_CONFIG wskazuje JDG, więc start bez `--config` dałby NIP JDG i test by
    #    to złapał. Qt, start okna i logowanie są atrapami: logowanie nie dotyka dysku ani
    #    globalnego `sys.excepthook`.
    monkeypatch.setenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, str(dwa.jdg.plik_config))
    monkeypatch.setattr(gui_aplikacja.logowanie, "skonfiguruj_logowanie", lambda *a, **k: Path("gui.log"))
    monkeypatch.setattr(gui_aplikacja.logowanie, "zainstaluj_excepthook", lambda *a, **k: None)
    monkeypatch.setattr(gui_aplikacja, "QApplication", _FalszywaAplikacja)
    startowane: list[Konfiguracja] = []
    monkeypatch.setattr(gui_aplikacja, "_wystartuj", lambda cfg, log, uchwyty: startowane.append(cfg))
    assert gui_aplikacja.uruchom(["eliczydlo-okno", "--config", str(dwa.spolka.plik_config)]) == 0
    assert [c.firma_nip for c in startowane] == [NIP_SPOLKA]
    assert startowane[0].plik_config == dwa.spolka.plik_config

    # 1. `--config` z argv okna wskazuje config spółki (a nie jest
    #    zjadane przez Qt).
    wskazany = gui_aplikacja._wskazany_config(
        ["--config", str(dwa.spolka.plik_config), "-platform", "offscreen"]
    )
    assert wskazany == dwa.spolka.plik_config
    assert cfg_ze_startu.plik_config == dwa.spolka.plik_config
    assert cfg_ze_startu.firma_nip == NIP_SPOLKA
    assert cfg_ze_startu.rodzaj_ksiegi == "ksiegi_handlowe"

    # 2. Okno budowane tą samą drogą, którą buduje je start programu
    #    (`gui.aplikacja` woła `PrzelacznikPodmiotu.zbuduj_okno` na
    #    sygnale `gotowy`) — okno złożone tu ręcznie mogłoby różnić się
    #    od prawdziwego dokładnie tym, o czym ten test ma mówić.
    przelacznik = PrzelacznikPodmiotu(cfg_ze_startu, watek, rejestr=dwa.rejestr)
    okno: OknoGlowne = przelacznik.zbuduj_okno()
    try:
        assert okno.kontekst_powloki.entity_id == NIP_SPOLKA
        assert "Firma Spolka" in okno.windowTitle()
        # Nagłówek zna obie firmy z rejestru, a OTWARTA jest spółka —
        # czyli okno wystartowało na drugim podmiocie, a nie przełączyło
        # się na niego po starcie na pierwszym.
        lista = okno._naglowek.wybor_podmiotu._lista
        assert [lista.itemData(i) for i in range(lista.count())] == [
            NIP_SPOLKA,
            NIP_JDG,
        ]
    finally:
        okno.close()
        okno.deleteLater()
        przelacznik.deleteLater()
        # `del` zdejmuje OSTATNIE referencje pythonowe jeszcze w ciele
        # testu — samo domknięcie odłożonych usunięć i zebranie cykli robi
        # wspólny fixture `_domkniecie_obiektow_qt` z `conftest.py`.
        del okno, przelacznik

    # 3. Baza spółki zna wyłącznie spółkę — `zapewnij_podmiot` przeszedł
    #    przy starcie wątku, więc gdyby okno otworzyło bazę JDG, ten start
    #    skończyłby się `blad_startu`, a nie `gotowy`.
    assert _z_dysku(
        dwa.spolka.sciezka_bazy,
        lambda c: c.execute("SELECT entity_id, nazwa FROM podmiot").fetchall(),
    ) == [(NIP_SPOLKA, "Firma Spolka")]


def test_f_przelaczenie_w_oknie_zamyka_baze_jdg_i_otwiera_spolke_bez_przeciekow(
    qtbot, dwa_podmioty_jdg_i_spolka: DwaPodmioty, przelacznik_na_jdg, pomost_zadan
) -> None:
    """(f) „przełączenie podmiotu w oknie faktycznie zamyka bazę A i
    otwiera B, a ekrany nie pokazują ani przez chwilę danych A pod
    nagłówkiem B ".

    Trzy pytania, trzy odpowiedzi w jednym biegu:

    * **czy zamyka** — stary `WatekBazy` kończy pracę, a jego `conn` jest
      zamknięte i ustawione na `None`. Drugie połączenie DOŁOŻONE obok
      pierwszego przechodziłoby test „okno pokazuje spółkę" i zostawiało
      otwartą księgę JDG;
    * **czy otwiera** — nowy wątek pracuje na bazie spółki, a `cfg`
      przełącznika wskazuje jej `config.toml`;
    * **czy coś przeciekło** — JDG ma wiersz w księdze, spółka nie ma
      żadnego. Pod nagłówkiem spółki nie ma nawet EKRANU KPiR (nawigacja
      filtrowana `grupy_nawigacji(rodzaj_ksiegi)` go nie buduje), a ekran
      ksiąg handlowych, który spółka MA, jest pusty i zgodny z
      jej bazą; po powrocie ekran KPiR i wiersz JDG są z powrotem.
      Sprawdzane też na dysku: pusty ekran mógłby być pusty również
      dlatego, że nikt go nie wypełnił.

    Powrót na JDG jest częścią testu, nie ozdobą: przełączenie w jedną
    stronę przeszłoby także wtedy, gdyby zniszczyło kontekst poprzedniej
    firmy."""
    dwa = dwa_podmioty_jdg_i_spolka
    _z_dysku(dwa.jdg.sciezka_bazy, lambda c: _wstaw_wpis_ksiegi(c, "wpis JDG"))
    _z_dysku(dwa.jdg.sciezka_bazy, lambda c: _wstaw_kontrahenta(c, NIP_KONTRAHENTA_JDG, "Kontrahent JDG"))

    przelacznik = przelacznik_na_jdg
    stary_watek = przelacznik.watek
    okno_jdg = przelacznik.okno
    assert okno_jdg is not None
    with pomost_zadan.czekaj_na(qtbot, okno_glowne_modul._POL_KSIEGA, timeout=10000):
        okno_jdg._odswiez_dane()
    qtbot.waitUntil(
        lambda: len(okno_jdg._ekran_ksiega._wszystkie_wiersze) == 1, timeout=10000
    )
    assert "Firma JDG" in okno_jdg.windowTitle()
    # Kontrola: ekran Kontrahenci u JDG pokazuje wiersz, który za chwilę ma nie być widoczny u spółki.
    with pomost_zadan.czekaj_na(qtbot, kontrahenci_modul._POL_LISTA, timeout=10000):
        okno_jdg._ekran_kontrahenci.odswiez()
    assert okno_jdg._ekran_kontrahenci._model.rowCount() == 1

    okno_spolki = _przelacz_i_poczekaj(qtbot, pomost_zadan, przelacznik, NIP_SPOLKA)

    # --- zamknięcie bazy JDG ---
    assert przelacznik.watek is not stary_watek
    assert stary_watek.isFinished()
    assert stary_watek.conn is None, (
        "połączenie z bazą JDG zostało otwarte po przełączeniu na spółkę — "
        "przełącznik dołożył drugą bazę zamiast wymienić pierwszą"
    )

    # --- otwarcie bazy spółki ---
    assert przelacznik.watek.conn is not None
    assert przelacznik.cfg.plik_config == dwa.spolka.plik_config
    assert przelacznik.cfg.firma_nip == NIP_SPOLKA
    assert przelacznik.cfg.rodzaj_ksiegi == "ksiegi_handlowe"
    assert "Firma Spolka" in okno_spolki.windowTitle()
    assert okno_spolki.kontekst_powloki.entity_id == NIP_SPOLKA

    # --- zero przecieku ---
    assert okno_spolki._ekran_ksiega is None, (
        "okno spółki zbudowało ekran KPiR — nawigacja filtrowana po "
        "rodzaju księgi ma nie budować ekranów podmiotu, który tej "
        "księgi nie prowadzi"
    )
    assert okno_spolki._ekran_plan_kont is not None
    with pomost_zadan.czekaj_na(qtbot, plan_kont_modul._POL_PLAN_KONT, timeout=10000):
        okno_spolki._odswiez_dane()
    qtbot.waitUntil(
        lambda: "zasiej" in okno_spolki._ekran_plan_kont._etykieta_stan.text(),
        timeout=10000,
    )
    assert okno_spolki._ekran_plan_kont._tabela.rowCount() == 0
    assert _z_dysku(
        dwa.spolka.sciezka_bazy,
        lambda c: c.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0],
    ) == 0

    # --- wspólny ekran: kontrahenci są na nim w obu formach ---
    # Wiersz JDG był widoczny u JDG (kontrola wyżej). Spółka wczytuje ekran z własnej bazy,
    # więc po odczycie tabela ma być pusta, a na dysku spółki nie ma tego wiersza.
    with pomost_zadan.czekaj_na(qtbot, kontrahenci_modul._POL_LISTA, timeout=10000):
        okno_spolki._ekran_kontrahenci.odswiez()
    assert okno_spolki._ekran_kontrahenci._model.rowCount() == 0
    assert _z_dysku(
        dwa.spolka.sciezka_bazy,
        lambda c: c.execute("SELECT COUNT(*) FROM kontrahenci_cache").fetchone()[0],
    ) == 0

    # --- powrót ---
    okno_jdg2 = _przelacz_i_poczekaj(qtbot, pomost_zadan, przelacznik, NIP_JDG)
    assert przelacznik.cfg.firma_nip == NIP_JDG
    assert przelacznik.cfg.rodzaj_ksiegi == "kpir"
    assert "Firma JDG" in okno_jdg2.windowTitle()
    with pomost_zadan.czekaj_na(qtbot, okno_glowne_modul._POL_KSIEGA, timeout=10000):
        okno_jdg2._odswiez_dane()
    qtbot.waitUntil(
        lambda: len(okno_jdg2._ekran_ksiega._wszystkie_wiersze) == 1, timeout=10000
    )
    assert okno_jdg2._ekran_ksiega._wszystkie_wiersze[0].kol8_opis == "wpis JDG"
