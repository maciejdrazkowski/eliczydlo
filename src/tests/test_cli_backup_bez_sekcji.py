"""`backup zrzut` i `backup sprawdz` przy braku sekcji `[backup]`.

Po `core.backup.zrob_snapshot` odmawia wykonania kopii, gdy
`config.toml` nie ma sekcji `[backup]`: katalog zrzutów nie dostaje
wartości domyślnej, bo kopia zapisana tam, gdzie właściciel jej nie
kazał zapisać, jest gorsza niż jej brak — wygląda na działający backup,
a miejsce wychodzi na jaw dopiero przy próbie odtworzenia.

Odmowa niosła jednak gotową instrukcję („dopisz to do config.toml"),
której właściciel nie miał szans przeczytać: obie funkcje CLI wołały
`zrob_snapshot` bez `try/except`, więc zdanie tonęło w ostatniej linii
tracebacku. Reszta poleceń backupu obsługiwała `BackupError` przyjaznym
`BŁĄD: ...` już wcześniej — te dwa wywołania były wyłomem, nie regułą.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from tests.stare_fikstury import NIP_TESTOWY


@pytest.fixture
def repo_bez_backupu(tmp_path: Path) -> Path:
    """Konfiguracja kompletna POZA sekcją `[backup]` — dokładnie stan
    świeżej instalacji, w której właściciel nie wybrał jeszcze katalogu
    na kopie."""
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def test_zrzut_bez_sekcji_backup_konczy_sie_komunikatem_nie_tracebackiem(
    repo_bez_backupu, capsys
):
    assert _uruchom(repo_bez_backupu, "backup", "zrzut") == 1

    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: ")
    # Odmowa ma nieść wykonalny krok, nie samą diagnozę: właściciel
    # musi się z niej dowiedzieć, CZEGO brakuje w config.toml.
    assert "backup" in wyjscie
    assert "zrzuty_katalog_lokalny" in wyjscie


def test_sprawdz_bez_sekcji_backup_konczy_sie_komunikatem_nie_tracebackiem(
    repo_bez_backupu, capsys
):
    # `backup sprawdz` bez `--zrzut` robi najpierw świeży zrzut do
    # sprawdzenia — czyli wpada w tę samą odmowę, tylko innym wejściem.
    assert _uruchom(repo_bez_backupu, "backup", "sprawdz") == 1

    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: ")
    assert "zrzuty_katalog_lokalny" in wyjscie


def test_zrzut_nie_tworzy_katalogu_kopii_gdy_odmawia(repo_bez_backupu):
    """Odmowa przed zapisem KOPII, nie w jego trakcie: po nieudanym
    poleceniu nie ma zostać ani plik zrzutu, ani pusty katalog na zrzuty.

    Do test pilnował mocniejszego zdania — że w `dane/` nie
    zostaje NIC. Przestało być prawdziwe i przestało być tym, o co chodzi.
    `backup zrzut` idzie od  przez `uslugi.backup.zrob_kopie`, więc
    najpierw otwiera bazę (`_otworz_baze`), a `sqlite3.connect` tworzy
    plik bazy przy samym otwarciu — tak samo jak dla każdego innego
    polecenia programu. Powstanie pliku bazy nie jest skutkiem ubocznym
    backupu, tylko zwykłym otwarciem księgi.

    Chronione jest to, co naprawdę mylące: katalog `dane/backup/`, którego
    istnienie właściciel odczytałby jako „kopie się robią"."""
    assert _uruchom(repo_bez_backupu, "backup", "zrzut") == 1

    pozostale = sorted(p.name for p in (repo_bez_backupu / "dane").iterdir())
    assert pozostale == ["k.db"], pozostale
    assert not (repo_bez_backupu / "dane" / "backup").exists()
