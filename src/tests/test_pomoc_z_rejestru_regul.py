"""Pomoc CLI o podstawie 60% i tekst o stracie czytają kwoty z rejestru reguł.

Zmiana wartości w rejestrze ma zmienić to, co widzi człowiek w pomocy i w
zdaniu nad tabelą strat. Liczby w tekście wpisane na sztywno rozjeżdżałyby się
z przepisem po pierwszej nowelizacji.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.__main__ import main
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import straty as uslugi_straty


def _zmien_regule(monkeypatch, klucz: str, na_dzien: date, wartosc: Decimal) -> None:
    """Podmienia wartość reguły obowiązującej `na_dzien`; reszta rejestru bez zmian."""
    nowe = tuple(
        replace(r, wartosc=wartosc) if r.klucz == klucz and r.obowiazuje(na_dzien) else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)


def _pomoc(capsys, *argv: str) -> str:
    """Wydruk `--help` z pojedynczymi spacjami, żeby łamanie wiersza argparse nie psuło porównań."""
    with pytest.raises(SystemExit) as koniec:
        main(list(argv))
    assert koniec.value.code == 0
    return " ".join(capsys.readouterr().out.split())


def test_pomoc_podstawy_skladek_liczy_60_procent_z_prognozy_w_rejestrze(monkeypatch, capsys):
    _zmien_regule(monkeypatch, rejestr_regul.ZUS_PROGNOZOWANE_WYNAGRODZENIE, date(2026, 1, 1), Decimal("10000"))

    tekst = _pomoc(capsys, "podatki", "okres-ubezpieczenia", "--help")

    # 60% z 10 000 zł = 6 000 zł (art. 18 ust. 8 u.s.u.s.); 2027 bez zmiany: 60% z 10 033 zł = 6 019,80 zł.
    assert "nie niższa niż 60% prognozy: 6000,00 zł w 2026 r., 6019,80 zł w 2027 r." in tekst


def test_pomoc_podstawy_skladek_bez_zmiany_rejestru_podaje_wartosci_z_rejestru(capsys):
    tekst = _pomoc(capsys, "podatki", "okres-ubezpieczenia", "--help")

    # 60% z 9 420 zł = 5 652 zł i z 10 033 zł = 6 019,80 zł (M.P. 2025 poz. 1206 i M.P. 2026 poz. 1098).
    assert "nie niższa niż 60% prognozy: 5652,00 zł w 2026 r., 6019,80 zł w 2027 r." in tekst


def test_wskazowka_strat_podaje_udzial_i_limit_z_rejestru(monkeypatch):
    _zmien_regule(monkeypatch, rejestr_regul.PIT_STRATA_UDZIAL_ROCZNY, date(2026, 12, 1), Decimal("0.4"))
    _zmien_regule(monkeypatch, rejestr_regul.PIT_STRATA_LIMIT_JEDNORAZOWY, date(2026, 12, 1), Decimal("6000000"))

    tekst = uslugi_straty.wskazowka_strat(2026)

    assert tekst == (
        "Strata obniża dochód tego źródła w kolejnych 5 latach: w każdym roku najwyżej 40% straty, "
        "a jednorazowo do 6 000 000 zł, raz dla tej straty w dowolnym roku okresu."
    )


def test_wskazowka_strat_bez_reguly_na_rok_mowi_o_braku_zamiast_podawac_liczby():
    tekst = uslugi_straty.wskazowka_strat(2025)

    assert tekst.startswith("Limitów straty za 2025 program nie zna:")
    assert "najwyżej" not in tekst
