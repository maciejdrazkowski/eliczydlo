"""`backup zrzut` i `backup sprawdz` z KONSOLI zostawiają ślad w bazie.

To jest test od strony odbiorcy śladu, nie od strony kodu, który go
pisze. Zadanie nocne Harmonogramu Windows uruchamia `python -m eliczydlo
backup zrzut --wyslij`, czyli DOKŁADNIE tę drogę — a `harmonogram
sprawdz` i kafel „ostatnie odtworzenie" w oknie czytają wyłącznie
`dziennik_zdarzen`. Dopóki CLI schodziło prosto do `core.backup`, w
dzienniku nie powstawał ani jeden wiersz: automat, który naprawdę robił
kopie, meldował ciszę nieodróżnialną od ciszy automatu padniętego
.

Asercje idą na WIERSZ W TABELI, nie na napis na ekranie. Napis jest
deklaracją; wiersz jest dowodem (reguła 3).

Testy jadą przez `main(argv)`, tą samą drogą co właściciel i co zadanie
nocne. Wysyłki nie ma nigdzie — żadnego `--wyslij`, zero rclone."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import backup as core_backup
from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import backup as uslugi_backup
from tests.conftest import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Piaskownica: własny `config.toml`, własna baza, własny katalog
    zrzutów. Prawdziwe `dane/eliczydlo.db` i prawdziwe `dane/backup/`
    nie są tu dotykane w żaden sposób."""
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[backup]\nzrzuty_katalog_lokalny = "dane/backup"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _cfg(repo: Path) -> Konfiguracja:
    return core_config.wczytaj(sciezka_config=str(repo / "config.toml"))


def _wiersze(repo: Path, operacja: str) -> list[sqlite3.Row]:
    conn = sqlite3.connect(repo / "dane" / "k.db")
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id",
            (operacja,),
        ).fetchall()
    finally:
        conn.close()


def _dni_zrzutow(repo: Path) -> set[str]:
    """Dni, z których zostały zrzuty — przez `uslugi.backup.lista_zrzutow`,
    NIE przez zaszytą nazwę pliku."""
    return {z.nazwa_pliku.split("-")[2][:8] for z in uslugi_backup.lista_zrzutow(_cfg(repo))}


def test_zrzut_z_konsoli_zostawia_wiersz_backup_zrzut(repo: Path):
    """Warunek wstępny całej: bez tego wiersza `harmonogram
    sprawdz` codziennie meldowałby ciszę o backupie, który się wykonuje."""
    assert _uruchom(repo, "backup", "zrzut") == 0

    wiersze = _wiersze(repo, "backup_zrzut")
    assert len(wiersze) == 1
    assert wiersze[0]["encja"] == "backup"
    # Koperta kontekstu też ma dojść — po `source` poznaje się, że kopię
    # zrobił automat/konsola, a nie ktoś klikający w oknie.
    assert wiersze[0]["source"] == "cli"
    assert wiersze[0]["reason"] == "backup zrzut"
    # Plik naprawdę powstał — wiersz w dzienniku bez pliku byłby
    # deklaracją bez pokrycia.
    assert len(uslugi_backup.lista_zrzutow(_cfg(repo))) == 1


def test_sprawdz_z_konsoli_zostawia_wiersz_odtworzenia(repo: Path):
    """Rozjazd GUI/CLI : dopóki `backup sprawdz` schodził
    prosto do `core`, sprawdzenie z konsoli nie odświeżało kafla
    „ostatnie odtworzenie" w oknie."""
    assert _uruchom(repo, "backup", "sprawdz") == 0

    wiersze = _wiersze(repo, "backup_testuj_odtworzenie")
    assert len(wiersze) == 1
    assert wiersze[0]["source"] == "cli"
    assert _wiersze(repo, "backup_testuj_odtworzenie.nieudana") == []


def test_sprawdz_nie_doklada_pliku_do_puli_retencji(repo: Path):
    """Zrzut robiony po to, żeby go zaraz odtworzyć, nie jest kopią
    zapasową i nie ma prawa wypychać z puli kopii sprzed tygodnia."""
    assert _uruchom(repo, "backup", "zrzut") == 0
    przed = {z.nazwa_pliku for z in uslugi_backup.lista_zrzutow(_cfg(repo))}

    assert _uruchom(repo, "backup", "sprawdz") == 0

    assert {z.nazwa_pliku for z in uslugi_backup.lista_zrzutow(_cfg(repo))} == przed
    # …ale plik istnieje, tylko obok puli: dowód nieudanego odtworzenia
    # nie ma znikać razem z katalogiem tymczasowym systemu.
    probne = list(uslugi_backup.katalog_zrzutow_probnych(_cfg(repo)).glob("*.db"))
    assert len(probne) == 1


def test_sprawdz_bez_katalogu_usuwa_kopie_a_zrzut_zrodlowy_zostaje(repo: Path, tmp_path: Path, monkeypatch):
    """C159#5: bez `--katalog` odtworzona kopia (NIP, PESEL, płace, księgi) znika po sprawdzeniu, a dobry wynik
    nie zostawia jej na dysku. Zrzut źródłowy w `dane/backup/probne/` istnieje po sprawdzeniu: to jego dowód,
    nie kopia do usunięcia. Kwota nie dotyczy.

    Systemowy katalog tymczasowy idzie pod `tmp_path`, a kopia nie zostaje w żadnym miejscu tego drzewa.
    Szukanie jest po całym `tmp_path`, nie tylko w `dane/probne-odtworzenie`: kopia z NIP-em i płacami
    zostawiona w katalogu tymczasowym systemu to wyciek, a samo sprawdzenie katalogu go nie widzi."""
    # Katalog tymczasowy to `tmp_path`, czyli katalog nad bazą repozytorium. Bezpiecznik bazy liczy katalog
    # tymczasowy dynamicznie, więc baza testu musi leżeć pod nim; podkatalog poza `tmp_path` odrzucałby ją.
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    assert _uruchom(repo, "backup", "sprawdz") == 0

    assert list(tmp_path.rglob("eliczydlo-odtworzona.db")) == []
    zrzuty_zrodlowe = list(uslugi_backup.katalog_zrzutow_probnych(_cfg(repo)).glob("*.db"))
    assert len(zrzuty_zrodlowe) == 1
    assert zrzuty_zrodlowe[0].is_file()


def test_sprawdz_z_katalogiem_zostawia_kopie_tam_gdzie_wskazano(repo: Path):
    """C159#5: `--katalog` to wybór właściciela. Kopia zostaje w tym katalogu po sprawdzeniu, bo program jej nie
    zakłada ani nie kasuje."""
    wskazany = repo / "wskazany"

    assert _uruchom(repo, "backup", "sprawdz", "--katalog", str(wskazany)) == 0

    assert (wskazany / "eliczydlo-odtworzona.db").is_file()


def test_retencja_z_konsoli_zostawia_co_najmniej_dziesiec_dni(repo: Path):
    """Kryterium odbioru  (d): katalog z 15 podrobionymi zrzutami z 12
    dni, wszystkie przeterminowane. Po `backup zrzut` zostaje co najmniej
    `MIN_DNI_ZACHOWANYCH` różnych dni, a dziennik mówi, co zniknęło."""
    # Pierwszy zrzut zakłada bazę. Podrobione pliki MUSZĄ powstać dopiero
    # po nim: `db.zapewnij_baze_nie_zniknela` widzi katalog kopii bez bazy
    # i słusznie odmawia założenia nowej, pustej księgi.
    assert _uruchom(repo, "backup", "zrzut") == 0

    katalog = _cfg(repo).katalog_glowny / "dane" / "backup"
    najstarszy = datetime.now(UTC) - timedelta(
        days=uslugi_backup.PROG_RETENCJI_DNI + 40
    )
    for i in range(12):
        dzien = najstarszy + timedelta(days=i)
        for godzina in (3, 21) if i < 3 else (3,):
            znacznik = dzien.strftime("%Y%m%d") + f"T{godzina:02d}0000Z"
            (katalog / f"eliczydlo-{NIP_TESTOWY}-{znacznik}.db").write_bytes(b"atrapa")
    assert len(uslugi_backup.lista_zrzutow(_cfg(repo))) == 16
    assert len(_dni_zrzutow(repo)) == 13

    assert _uruchom(repo, "backup", "zrzut") == 0

    zostale = _dni_zrzutow(repo)
    assert len(zostale) >= uslugi_backup.MIN_DNI_ZACHOWANYCH
    assert len(zostale) == uslugi_backup.MIN_DNI_ZACHOWANYCH, (
        "z 13 dni miało zostać dokładnie minimum — trzy najstarsze dni "
        f"powinny zniknąć, zostały: {sorted(zostale)}"
    )
    wiersze = _wiersze(repo, "backup_retencja")
    assert len(wiersze) == 1
    assert wiersze[0]["source"] == "cli"
    # Pierwszy przebieg (13 dni ≤ minimum + okno wieku) nie miał czego
    # kasować i słusznie nie zostawił wpisu — dziennik niesie zdarzenia,
    # nie codzienne „nic nie zrobiłem".
    assert len(_wiersze(repo, "backup_zrzut")) == 2


def test_odmowa_kasowania_konczy_komunikatem_i_kodem_1_nie_tracebackiem(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    """ od strony ODBIORCY: zadania nocnego
    Harmonogramu Windows.

    `PermissionError` z `unlink` (uchwyt rclone po `--wyslij`, skaner
    antywirusowy) nie jest `BackupError`, a `_polecenie_backup_zrzut`
    łapie wyłącznie `BackupError` — zadanie kończyło się tracebackiem, a
    `harmonogram sprawdz` liczy traceback tak samo jak zadanie, które w
    ogóle się nie uruchomiło. Ma wyjść kod 1 i komunikat, w którym widać
    nazwę pliku ORAZ to, co zdążyło zniknąć."""
    assert _uruchom(repo, "backup", "zrzut") == 0

    katalog = _cfg(repo).katalog_glowny / "dane" / "backup"
    najstarszy = datetime.now(UTC) - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 40)
    for i in range(13):
        znacznik = (najstarszy + timedelta(days=i)).strftime("%Y%m%d") + "T030000Z"
        (katalog / f"eliczydlo-{NIP_TESTOWY}-{znacznik}.db").write_bytes(b"atrapa")

    prawdziwy_unlink = Path.unlink
    proby: list[str] = []

    def _unlink_odmawiajacy(self: Path, *args, **kwargs) -> None:
        # Odmowa tylko w katalogu kopii — reszta biegu (pliki tymczasowe
        # SQLite, sprzątanie pytest) ma działać normalnie.
        # Liczą się tylko kopie zrzutów: plik `.db.tmp` sprząta sam zrzut, nie retencja.
        if self.parent == katalog and self.suffix == ".db":
            proby.append(self.name)
            if len(proby) >= 3:
                raise PermissionError(13, "Plik otwarty przez inny proces")
        prawdziwy_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", _unlink_odmawiajacy)
    capsys.readouterr()

    kod = _uruchom(repo, "backup", "zrzut")

    monkeypatch.undo()
    assert kod == 1, "odmowa kasowania wyszła tracebackiem zamiast kodem 1"
    wypisane = capsys.readouterr().out
    assert "BŁĄD:" in wypisane
    assert proby[2] in wypisane, "komunikat nie mówi, którego pliku nie dało się skasować"
    # Dwa pliki zniknęły — i widać to i w dzienniku, i na ekranie, i na
    # dysku (reguła 3).
    wiersze = _wiersze(repo, "backup_retencja")
    assert len(wiersze) == 1
    import json

    assert json.loads(wiersze[0]["dane_po"])["usuniete"] == proby[:2]
    for nazwa in proby[:2]:
        assert not (katalog / nazwa).exists()
        assert nazwa in wypisane
    assert (katalog / proby[2]).exists()


def test_wysylka_zostaje_w_dzienniku_gdy_retencja_nie_moze_skasowac(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    """Kopia wysłana do chmury ma wpis `backup_wyslij` także wtedy, gdy retencja nie może skasować starego zrzutu.

    Stary kod kończył `zrob_kopie` retencją, więc `PermissionError` przy kasowaniu rzucało `BackupError` jeszcze
    przed `wyslij`: polecenie wracało kodem 1 bez wysyłki i bez wiersza w dzienniku. Oczekiwane: kod 1 i dokładnie
    jeden wiersz `backup_wyslij` z nazwą nowego zrzutu. Dziś: wiersza `backup_wyslij` nie ma.
    """
    # Pierwsze uruchomienie zakłada bazę. Ślady zrzutów wstawione przed nią wyglądałyby na utratę bazy
    # (`db.zapewnij_baze_nie_zniknela` odmawia założenia nowej), więc test zaczyna od zwykłej kopii.
    assert _uruchom(repo, "backup", "zrzut") == 0

    with (repo / "config.toml").open("a", encoding="utf-8") as plik:
        plik.write(
            '\n[[backup.cele]]\nnazwa = "google-drive"\ntyp = "cloud"\nsciezka = "gdrive-crypt:"\n'
            "szyfrowanie_wymagane = true\naktywny = true\n"
        )

    katalog = _cfg(repo).katalog_glowny / "dane" / "backup"
    katalog.mkdir(parents=True, exist_ok=True)
    najstarszy = datetime.now(UTC) - timedelta(days=uslugi_backup.PROG_RETENCJI_DNI + 40)
    for i in range(13):
        znacznik = (najstarszy + timedelta(days=i)).strftime("%Y%m%d") + "T030000Z"
        (katalog / f"eliczydlo-{NIP_TESTOWY}-{znacznik}.db").write_bytes(b"atrapa")

    wyslane_zrzuty: list[str] = []

    def _atrapa_wyslij_do_celow(cfg_arg, zrzut_arg, katalog_eksportu=None):
        wyslane_zrzuty.append(zrzut_arg.name)
        return ("cel",)

    monkeypatch.setattr(core_backup, "wyslij_do_celow", _atrapa_wyslij_do_celow)

    prawdziwy_unlink = Path.unlink

    def _unlink_odmawiajacy(self: Path, *args, **kwargs) -> None:
        if self.parent == katalog and self.suffix == ".db":
            raise PermissionError(13, "Plik otwarty przez inny proces")
        prawdziwy_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", _unlink_odmawiajacy)
    kod = _uruchom(repo, "backup", "zrzut", "--wyslij")
    monkeypatch.undo()

    assert kod == 1, "odmowa kasowania powinna zakończyć polecenie kodem 1"
    wysylki = _wiersze(repo, "backup_wyslij")
    assert len(wysylki) == 1, "kopia wysłana do chmury nie ma wpisu w dzienniku"
    zrzuty = _wiersze(repo, "backup_zrzut")
    assert json.loads(wysylki[0]["dane_po"])["zrzut"] == json.loads(zrzuty[-1]["dane_po"])["plik"]
    assert wyslane_zrzuty == [json.loads(zrzuty[-1]["dane_po"])["plik"]]


def test_harmonogram_sprawdz_mowi_skad_kod_1(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    """ obie sekcje wydruku kończą się prozą, a
    cotygodniowe przypomnienie pokazuje zwykle ostatnie linie albo sam kod
    wyjścia. Bez tego zdania „1" nie mówi, KTÓRA sekcja je spowodowała."""
    from eliczydlo.uslugi import harmonogram

    def _stan_atrapa(conn, **kwargs) -> harmonogram.StanAutomatu:
        return harmonogram.StanAutomatu(
            nazwa_zadania="eliczydlo-pull-testowy",
            zadanie_w_systemie=True,
            ostatni_udany_pull=datetime.now(UTC),
            ostatni_start_pulla=datetime.now(UTC),
            dni_bez_pobrania=0,
            przerwany=False,
            nazwa_zadania_backupu="eliczydlo-backup-testowy",
            zadanie_backupu_w_systemie=False,
            ostatni_udany_backup=None,
            dni_bez_backupu=None,
        )

    monkeypatch.setattr(harmonogram, "stan_automatu", _stan_atrapa)
    capsys.readouterr()

    kod = _uruchom(repo, "harmonogram", "sprawdz")

    assert kod == 1
    wypisane = capsys.readouterr().out
    assert "Kod wyjścia 1" in wypisane
    assert "nocna kopia zapasowa" in wypisane
    assert "pobieranie faktur z KSeF" not in wypisane.split("Kod wyjścia 1")[1], (
        "wskazana została sekcja, która jest w porządku"
    )
