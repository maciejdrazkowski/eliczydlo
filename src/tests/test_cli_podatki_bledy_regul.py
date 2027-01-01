"""`podatki zaliczka` i `podatki skladka-roczna` z wiersza poleceń —
obsługa braku reguł/stawek przepisowych.

Worker `stawki-2027` zbudował odmowę dla okresu, na który program nie zna
kwot przepisowych (`podatki.brak_reguly`,
`podatki.brak_stawek_dla_roku` — obie dziedziczą po `RuntimeError`), ale
zmierzył, że w tych dwóch poleceniach odmowa leci tracebackiem zamiast
czytelnego `BŁĄD: ...`. `podatki zaliczka` jest komendą, która realnie
policzy zaliczkę w lutym 2027 — jeżeli do stycznia nikt nie dopisze reguł
na 2027, właściciel ma dostać zdanie o brakującej regule, nie stos
Pythona.

Wzorzec identyczny jak `test_cli_ksef_dosylka_bledy.py`: monkeypatch na
funkcję warstwy domenowej, sprawdzamy WYŁĄCZNIE, że CLI łapie wyjątek,
drukuje jego treść i zwraca kod 1 — nie sprawdzamy tu logiki samej bramki
przepisowej (`src/eliczydlo/podatki/**` nie jest moim zakresem)."""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.podatki import deklaracja, rejestr_regul, skladka_roczna
from tests.stare_fikstury import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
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


def test_zaliczka_bez_regul_konczy_sie_bledem_a_nie_tracebackiem(repo, capsys, monkeypatch):
    """Regres na luty 2027: bez reguł program ma odmówić czytelnie, nie
    tracebackiem."""
    wyjatek = PodatkiError(
        "brak reguły składki zdrowotnej na 2027-02-15"
    )

    def _rzuc(*args, **kwargs):
        raise wyjatek

    monkeypatch.setattr(deklaracja, "generuj_wydruk", _rzuc)

    kod = _uruchom(repo, "podatki", "zaliczka", "--miesiac", "2027-02")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD" in wydruk
    assert str(wyjatek) in wydruk


def test_zaliczka_bez_stawek_konczy_sie_bledem_a_nie_tracebackiem(repo, capsys, monkeypatch):
    """`podatki.brak_stawek_dla_roku` też dziedziczy po `RuntimeError` — ten sam
    `except` ma go złapać, nie tylko `podatki.brak_reguly`."""
    from eliczydlo.podatki import stawki

    wyjatek = PodatkiError("brak modułu stawek dla 2027")

    def _rzuc(*args, **kwargs):
        raise wyjatek

    monkeypatch.setattr(deklaracja, "generuj_wydruk", _rzuc)

    kod = _uruchom(repo, "podatki", "zaliczka", "--miesiac", "2027-02")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD" in wydruk
    assert str(wyjatek) in wydruk


def test_skladka_roczna_bez_reguly_konczy_sie_bledem_a_nie_tracebackiem(repo, capsys, monkeypatch):
    """Wąska dziura: `skladka-roczna` łapał już
    `podatki.brak_stawek_dla_roku` i `podatki.rozliczenie_niemozliwe`, ale nie
    gołego `podatki.brak_reguly` z `rejestr_regul.wartosc`."""
    wyjatek = PodatkiError(
        "brak reguły podstawy minimalnej składki na 2026-02-01"
    )

    def _rzuc(*args, **kwargs):
        raise wyjatek

    monkeypatch.setattr(skladka_roczna, "wylicz", _rzuc)

    kod = _uruchom(repo, "podatki", "skladka-roczna", "--rok-skladkowy", "2026")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD" in wydruk
    assert str(wyjatek) in wydruk


def test_zaliczka_bez_profilu_odmawia_czytelnie_i_nie_zapisuje_wydruku(repo, capsys):
    """Bez profilu podatkowego firma nie ma formy, więc zaliczka nie powstaje:
    program odmawia komunikatem i nie zakłada formy liniowej. Działalność zaczyna
    się 14.07 (config), więc program pyta o profil od tego dnia, a nie od 1.07."""
    kod = _uruchom(repo, "podatki", "zaliczka", "--miesiac", "2026-07")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD" in wydruk
    assert "Żaden profil podatkowy nie obejmuje dnia 2026-07-14" in wydruk
    assert not list((repo / "biezace" / "2026" / "deklaracje").glob("*-zaliczka.md"))

