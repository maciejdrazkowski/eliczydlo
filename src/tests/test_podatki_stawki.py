"""Testy `podatki.stawki` — rozwiązywanie modułu stawek per rok i
gotowość roku na miesiące (skrzynka pracy pyta o nią w grudniu)."""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError
import sys
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.podatki import rejestr_regul, stawki, stawki_2027


def test_pobierz_modul_stawek_2026_istnieje():
    modul = stawki.pobierz_modul_stawek(2026)
    assert modul.PIT_LINIOWY_STAWKA is not None


def test_pobierz_modul_stawek_2027_istnieje():
    assert stawki.pobierz_modul_stawek(2027) is stawki_2027


def test_pobierz_modul_stawek_brak_dla_2028():
    with pytest.raises(PodatkiError, match="2028"):
        stawki.pobierz_modul_stawek(2028)


def test_czy_dostepne_2026_true():
    assert stawki.czy_dostepne(2026) is True


def test_czy_dostepne_2027_true():
    assert stawki.czy_dostepne(2027) is True


def test_czy_dostepne_2028_false():
    assert stawki.czy_dostepne(2028) is False


def test_odmowa_dla_roku_bez_modulu_nazywa_czego_brakuje_w_rejestrze():
    """Odmowa ma być zadaniem, nie zmartwieniem: dla roku bez modułu
    wypisuje klucze rejestru nieznane na ten rok razem z aktem, z którego
    wartość wziąć. MUTACJA-DOWOD: puste `braki_roku` w
    `_komunikat_braku_modulu` — asercja na „Monitor Polski" czerwienieje."""
    with pytest.raises(PodatkiError) as wyjatek:
        stawki.pobierz_modul_stawek(2028)

    komunikat = str(wyjatek.value)
    assert "podatki/stawki_2028.py" in komunikat
    assert "skladka_zdrowotna_limit_odliczenia_roczny" in komunikat
    assert "skladka_zdrowotna_minimum" in komunikat
    assert "Monitor Polski" in komunikat
    assert "komunikat ZUS" in komunikat


def test_modul_bez_kompletu_regul_w_rejestrze_jest_rokiem_bez_stawek(
    monkeypatch: pytest.MonkeyPatch,
):
    """Pole, którego wartości na rok nie ogłoszono, NIE dostaje wartości:
    moduł stawek czyta rejestr przy imporcie, rejestr odmawia, a program
    tłumaczy to na odmowę dla ROKU z nazwą brakującej reguły i jej źródłem.

    Scenariusz z życia: ktoś dopisuje `stawki_2028.py` w październiku
    2027 r., gdy minimalne wynagrodzenie jest już ogłoszone, a
    obwieszczenie Ministra Finansów nie. Rejestr testowy to prawdziwy
    rejestr bez reguły limitu na 2027 r., czytany przez PRAWDZIWY moduł
    2027 od dnia 2027-07-01 — tylko tyle trzeba, by odtworzyć brak."""
    bez_limitu_2027 = tuple(
        r
        for r in rejestr_regul.REGULY
        if not (
            r.klucz == rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
            and r.obowiazuje_od == date(2027, 1, 1)
        )
    )
    assert len(bez_limitu_2027) == len(rejestr_regul.REGULY) - 1
    monkeypatch.setattr(rejestr_regul, "REGULY", bez_limitu_2027)
    # Moduł 2027 jest już zaimportowany przez wcześniejsze testy, a Python
    # czyta ciało modułu tylko przy pierwszym imporcie — w procesie programu
    # też tylko raz, więc scenariusz odtwarzamy tak jak w życiu: świeży
    # proces (pusty `sys.modules`) i rejestr niekompletny.
    monkeypatch.delitem(sys.modules, "eliczydlo.podatki.stawki_2027", raising=False)

    with pytest.raises(PodatkiError) as wyjatek:
        stawki.pobierz_modul_stawek(2027)

    komunikat = str(wyjatek.value)
    assert "roku 2027" in komunikat
    assert "rejestr reguł nie zna" in komunikat
    assert "skladka_zdrowotna_limit_odliczenia_roczny" in komunikat
    assert "Monitor Polski" in komunikat, "odmowa ma powiedzieć, skąd wziąć"
    assert stawki.czy_dostepne(2027) is False


def test_gotowosc_roku_2027_brakuje_fgsp_oraz_fp_i_fs():
    """Stawki FP i FS są zbudżetowane ustawą budżetową na 2026 r. (okno
    reguł: rok 2026; dwa klucze — art. 25 i art. 26 ustawy budżetowej),
    a razem z nimi od płac E2a dołączyła stawka FGŚP — też z ustawy
    budżetowej, na podstawie art. 29 ust. 2 ustawy o ochronie roszczeń
    pracowniczych (`fgsp_stawka`, art. 27 budżetowej na 2026, Dz.U. 2026
    poz. 62). Na cały rok 2027 program żadnej z nich nie zna. Kwota świadczenia
    rodzicielskiego (art. 17c ust. 5 ustawy o świadczeniach rodzinnych) jest
    bezterminowa, więc na 2027 nie brakuje jej. Do tego dochodzi przeciętne wynagrodzenie GUS za IV
    kwartał 2026 r. (składka ryczałtu): obwieszczenie ogłasza się w styczniu 2027 r."""
    gotowosc = stawki.gotowosc_roku(2027)

    assert gotowosc.modul_dostepny is True
    assert gotowosc.kompletna is False
    assert [(b.klucz, b.miesiace) for b in gotowosc.braki] == [
        (rejestr_regul.FGSP_STAWKA, tuple(range(1, 13))),
        (rejestr_regul.FP_STAWKA, tuple(range(1, 13))),
        (rejestr_regul.FS_STAWKA, tuple(range(1, 13))),
        (rejestr_regul.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW, tuple(range(1, 13))),
    ]
    opis = gotowosc.opis_brakow()
    assert "fgsp_stawka" in opis
    assert "fp_stawka" in opis
    assert "fs_stawka" in opis
    assert "ryczalt_zdrowotna_przecietne_iv_kw" in opis
    assert "swiadczenie_rodzicielskie_miesieczne" not in opis
    assert "2027-01 do 2027-12" in opis
    assert "ustawy budżetowej" in opis
    assert "program odmawia" in opis


def test_gotowosc_roku_2028_bez_modulu_i_z_jedenastoma_brakami():
    """Nowe braki rokolarne to stawka FGŚP od płac E2a (art. 29 ust. 2
    ustawy o ochronie roszczeń pracowniczych), limit zwolnienia z VAT,
    minimalne wynagrodzenie i minimalna stawka godzinowa, FP z FS (dwa klucze), próg sprzedaży konsumentom
    z rozporządzenia o kasach (zwolnienie kończy się 31.12.2027), prognoza i kwota ograniczenia
    rocznej podstawy ZUS, przeciętne wynagrodzenie GUS do składki ryczałtu, limit wpłat na IKZE z obwieszczenia MRPiPS. Kwota świadczenia
    rodzicielskiego jest bezterminowa, więc nie jest brakiem. Reguły mają okna z końcem 31.12, więc grudzień 2027 pyta o 2028."""
    gotowosc = stawki.gotowosc_roku(2028)

    assert gotowosc.modul_dostepny is False
    assert gotowosc.kompletna is False
    assert [(b.klucz, b.miesiace) for b in gotowosc.braki] == [
        (
            rejestr_regul.FGSP_STAWKA,
            tuple(range(1, 13)),
        ),
        (
            rejestr_regul.FP_STAWKA,
            tuple(range(1, 13)),
        ),
        (
            rejestr_regul.FS_STAWKA,
            tuple(range(1, 13)),
        ),
        (
            rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM,
            tuple(range(1, 13)),
        ),
        (
            rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113,
            tuple(range(1, 13)),
        ),
        (
            rejestr_regul.MINIMALNA_STAWKA_GODZINOWA,
            tuple(range(1, 13)),
        ),
        (
            rejestr_regul.MINIMALNE_WYNAGRODZENIE,
            tuple(range(1, 13)),
        ),
        # Okna z końcem 31.12.2027 (IKZE z obwieszczenia MRPiPS, ulga internetowa uchylona od 2027 r.):
        # na 2028 program odmawia, więc oba klucze są brakami całego roku.
        (
            rejestr_regul.PIT_IKZE_LIMIT_JDG,
            tuple(range(1, 13)),
        ),
        (
            rejestr_regul.PIT_INTERNET_LIMIT,
            tuple(range(1, 13)),
        ),
        (
            rejestr_regul.PIT_IKZE_LIMIT_JDG,
            tuple(range(1, 13)),
        ),
        (
            rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ,
            tuple(range(2, 13)),
        ),
        (
            rejestr_regul.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW,
            tuple(range(1, 13)),
        ),
        (
            rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
            tuple(range(1, 13)),
        ),
        (rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, tuple(range(2, 13))),
        (
            rejestr_regul.ZUS_KWOTA_OGRANICZENIA_ROCZNEJ,
            tuple(range(1, 13)),
        ),
        (
            rejestr_regul.ZUS_PROGNOZOWANE_WYNAGRODZENIE,
            tuple(range(1, 13)),
        ),
    ]
    opis = gotowosc.opis_brakow()
    assert "podatki/stawki_2028.py" in opis
    # Styczeń 2028 zna jeszcze minimum (koniec roku składkowego 2027/2028),
    # więc brak idzie od lutego; limit wygasł 31 grudnia, więc od stycznia.
    assert "minimalne_wynagrodzenie" in opis
    assert "limit_zwolnienia_vat_art113" in opis
    assert "pit_ikze_limit_jdg" in opis
    assert "pit_internet_limit" in opis
    assert "fp_stawka" in opis
    assert "fs_stawka" in opis
    assert "skladka_zdrowotna_minimum" in opis
    assert "ryczalt_zdrowotna_przecietne_iv_kw" in opis
    assert "swiadczenie_rodzicielskie_miesieczne" not in opis
    assert "2028-02 do 2028-12" in opis
    assert "2028-01 do 2028-12" in opis


def test_braki_roku_lacza_ciagle_miesiace_w_zakres_a_nieciagle_listuja():
    zakres = stawki.BrakKluczaWRoku(klucz="x", miesiace=(2, 3, 4)).zakres(2028)
    assert zakres == "2028-02 do 2028-04"
    assert stawki.BrakKluczaWRoku(klucz="x", miesiace=(3,)).zakres(2028) == "2028-03"
    nieciagle = stawki.BrakKluczaWRoku(klucz="x", miesiace=(1, 12)).zakres(2028)
    assert nieciagle == "2028-01, 2028-12"


def test_braki_roku_2026_i_2027():
    """Styczeń 2026 należy do sezonu 2025/2026, którego podstawa minimalna (3499,50 zł, art. 4 ustawy
    z 6.12.2024) jest w rejestrze, więc rok 2026 nie ma braków. Brak na 2027 to kwoty nieogłoszone."""
    assert stawki.braki_roku(2026) == ()
    assert stawki.braki_roku(2027) == (
        stawki.BrakKluczaWRoku(
            klucz=rejestr_regul.FGSP_STAWKA, miesiace=tuple(range(1, 13))
        ),
        stawki.BrakKluczaWRoku(
            klucz=rejestr_regul.FP_STAWKA, miesiace=tuple(range(1, 13))
        ),
        stawki.BrakKluczaWRoku(
            klucz=rejestr_regul.FS_STAWKA, miesiace=tuple(range(1, 13))
        ),
        stawki.BrakKluczaWRoku(
            klucz=rejestr_regul.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW, miesiace=tuple(range(1, 13))
        ),
    )

def test_estonski_stawki_i_pomniejszenie_od_2022_nie_2021():
    # Dz.U. 2021 poz. 2105, art. 89: ustawa wchodzi w życie 1.01.2022 r., a punkty zmieniające art. 28o ust. 1
    # i art. 30a ust. 19 nie są w wyjątkach. Ryczałt za 2021 r. liczy się więc na brzmieniu sprzed zmiany,
    # którego program nie zna: odmawia, zamiast liczyć 10 %/20 % i pomniejszenie 90 %/70 %.
    # Dla 2022 r.: podstawa 100 000 zł x 10 % = 10 000 zł ryczałtu; pomniejszenie 90 % z 10 000 zł = 9 000 zł.
    assert rejestr_regul.wartosc(rejestr_regul.CIT_EST_STAWKA_MALY, date(2022, 6, 1)) == Decimal("0.10")
    assert rejestr_regul.wartosc(rejestr_regul.PIT_EST_POMNIEJSZENIE_MALY, date(2022, 6, 1)) == Decimal("0.90")
    for klucz in (
        rejestr_regul.CIT_EST_STAWKA_MALY,
        rejestr_regul.CIT_EST_STAWKA_POZOSTALY,
        rejestr_regul.PIT_EST_POMNIEJSZENIE_MALY,
        rejestr_regul.PIT_EST_POMNIEJSZENIE_POZOSTALY,
    ):
        with pytest.raises(PodatkiError):
            rejestr_regul.wartosc(klucz, date(2021, 12, 31))
