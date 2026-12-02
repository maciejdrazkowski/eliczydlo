"""`podatki zaliczka` i `podatki skladka-roczna` z wiersza poleceń —
obsługa braku reguł/stawek przepisowych.

Worker `stawki-2027` zbudował odmowę dla okresu, na który program nie zna
kwot przepisowych (`rejestr_regul.BrakRegulyError`,
`stawki.BrakStawekDlaRokuError` — obie dziedziczą po `RuntimeError`), ale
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

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.podatki import deklaracja, rejestr_regul, skladka_roczna
from tests.conftest import NIP_TESTOWY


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
    wyjatek = rejestr_regul.BrakRegulyError(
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
    """`BrakStawekDlaRokuError` też dziedziczy po `RuntimeError` — ten sam
    `except` ma go złapać, nie tylko `BrakRegulyError`."""
    from eliczydlo.podatki import stawki

    wyjatek = stawki.BrakStawekDlaRokuError("brak modułu stawek dla 2027")

    def _rzuc(*args, **kwargs):
        raise wyjatek

    monkeypatch.setattr(deklaracja, "generuj_wydruk", _rzuc)

    kod = _uruchom(repo, "podatki", "zaliczka", "--miesiac", "2027-02")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD" in wydruk
    assert str(wyjatek) in wydruk


def test_skladka_roczna_bez_reguly_konczy_sie_bledem_a_nie_tracebackiem(repo, capsys, monkeypatch):
    """Wąska dziura z briefu: `skladka-roczna` łapał już
    `BrakStawekDlaRokuError` i `RozliczenieNiemozliweError`, ale nie
    gołego `BrakRegulyError` z `rejestr_regul.wartosc`."""
    wyjatek = rejestr_regul.BrakRegulyError(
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
