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


def _podmien_wartosc(monkeypatch, klucz: str, wartosc: Decimal) -> None:
    """Podmienia wartość każdej reguły klucza, żeby tekst nie zależał od dnia uruchomienia."""
    nowe = tuple(replace(r, wartosc=wartosc) if r.klucz == klucz else r for r in rejestr_regul.REGULY)
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)


def test_pomoc_przychodu_mzp_podaje_limit_z_rejestru(monkeypatch, capsys):
    _podmien_wartosc(monkeypatch, rejestr_regul.ZUS_MZP_LIMIT_ROCZNEJ_BAZY, Decimal("130000"))

    tekst = _pomoc(capsys, "podatki", "mzp-podstawa", "--help")

    # Limit 130 000 zł z rejestru zamiast wpisanego w pomocy 120 000 zł (art. 18c ust. 1 u.s.u.s.).
    assert "limit 130 000 zł, art. 18c ust. 1); przy ryczałcie" in tekst


def test_pomoc_zawieszenia_podaje_najkrotszy_okres_z_rejestru(monkeypatch, capsys):
    _podmien_wartosc(monkeypatch, rejestr_regul.ZAWIESZENIE_MINIMALNY_OKRES_DNI, Decimal("45"))

    tekst = _pomoc(capsys, "podatki", "zawieszenie", "--help")

    assert "co najmniej 45 dni, albo cały luty" in tekst


def test_pomoc_straty_cit_podaje_udzial_i_limit_z_rejestru(monkeypatch, capsys):
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY, Decimal("0.4"))
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STRATA_LIMIT_JEDNORAZOWY, Decimal("4000000"))

    tekst = _pomoc(capsys, "cit", "cit8", "strata", "--help")

    # Art. 7 ust. 5 pkt 1 i 2 ustawy o CIT: 40% w roku albo jednorazowo do 4 000 000 zł.
    assert "(limit 40% albo jednorazowo 4 000 000 zł)" in tekst


def test_pomoc_wnip_podaje_okresy_z_rejestru(monkeypatch, capsys):
    _podmien_wartosc(monkeypatch, rejestr_regul.WNIP_OKRES_LICENCJA_PROGRAM, Decimal("30"))
    _podmien_wartosc(monkeypatch, rejestr_regul.WNIP_OKRES_LICENCJA_FILM_EMISJA, Decimal("36"))
    _podmien_wartosc(monkeypatch, rejestr_regul.WNIP_OKRES_PRACE_ROZWOJOWE, Decimal("18"))
    _podmien_wartosc(monkeypatch, rejestr_regul.WNIP_OKRES_POZOSTALE, Decimal("72"))

    tekst = _pomoc(capsys, "srodki-trwale", "przyjmij", "--help")

    assert "licencja_program 30 miesiące, licencja_film_emisja 36, prace_rozwojowe 18, pozostale 72" in tekst


def test_pomoc_stawek_cit_podaje_stawki_z_rejestru(monkeypatch, capsys):
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STAWKA_OBNIZONA, Decimal("0.07"))
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STAWKA_PODSTAWOWA, Decimal("0.23"))

    profil = _pomoc(capsys, "cit", "profil", "ustal", "--help")
    stawka = _pomoc(capsys, "cit", "--help")

    assert "dają stawkę 7% tylko po `cit stawka potwierdz`" in profil
    assert "„pozostaly” 23%. Dwa tytuły" in profil
    assert "warunki stawki 7% (art. 19 ust. 1 pkt 2" in stawka


def test_pomoc_amortyzacji_podaje_limity_z_rejestru(monkeypatch, capsys):
    _podmien_wartosc(monkeypatch, rejestr_regul.AMORT_JEDNORAZOWY_LIMIT_EURO, Decimal("60000"))

    tekst = _pomoc(capsys, "srodki-trwale", "przyjmij", "--help")

    # Jednorazowa amortyzacja do limitu w euro z art. 22k ust. 7 ustawy o PIT, przeliczanego kursem NBP.
    assert "z limitem 60 000 euro w złotych po kursie NBP" in tekst


def test_pomoc_zakupu_podaje_prog_amortyzacji_z_rejestru(monkeypatch, capsys):
    _podmien_wartosc(monkeypatch, rejestr_regul.AMORT_JEDNORAZOWY_PROG_ZL, Decimal("12000"))

    zakup = _pomoc(capsys, "kpir", "zaksieguj", "zakup", "--help")
    zagraniczny = _pomoc(capsys, "kpir", "zaksieguj", "zakup-zagraniczny", "--help")

    # Art. 22d ust. 1 ustawy o PIT: powyżej progu koszt idzie odpisami, nie od razu do KPiR.
    assert "powyżej 12 000 zł wartości początkowej (z VAT nieodliczonym)" in zakup
    assert "powyżej 12 000 zł wartości początkowej koszt nie idzie do KPiR" in zagraniczny


def test_pomoc_kategorii_samochodu_podaje_limity_z_rejestru(monkeypatch, capsys):
    _podmien_wartosc(monkeypatch, rejestr_regul.SAMOCHOD_LIMIT_KAT_A, Decimal("230000"))
    _podmien_wartosc(monkeypatch, rejestr_regul.SAMOCHOD_LIMIT_KAT_B, Decimal("160000"))
    _podmien_wartosc(monkeypatch, rejestr_regul.SAMOCHOD_LIMIT_KAT_C, Decimal("110000"))

    tekst = _pomoc(capsys, "kpir", "zaksieguj", "zakup", "--help")

    assert "a (230 000 zł, także pojazd elektryczny), b (160 000), c (110 000)" in tekst


def test_pomoc_kup_tworcy_podaje_procent_z_rejestru(monkeypatch, capsys):
    _podmien_wartosc(monkeypatch, rejestr_regul.KUP_PROCENT_TWORCA, Decimal("0.40"))

    umowa = _pomoc(capsys, "place", "umowa", "dodaj", "--help")
    pozycja = _pomoc(capsys, "place", "lista", "pozycja", "--help")

    # KUP twórcy z praw autorskich (art. 22 ust. 9 pkt 3 ustawy o PIT, zgodnie z rejestrem).
    assert "tworca: KUP 40% z praw autorskich" in umowa
    assert "część gotówki z praw autorskich (KUP 40%)" in pozycja
