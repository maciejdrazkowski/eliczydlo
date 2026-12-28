"""Pozycja skrzynki pracy „Stawki na nowy rok" (`uslugi.skrzynka._pozycje_stawek`).

Od 1 grudnia roku R skrzynka pyta, czy program policzy każdy miesiąc roku
R+1 stawkami, których potrzebuje forma prawna podatnika. Rok kompletny nie
daje nic; brak daje JEDNĄ pozycję z listą braków i aktów, z których wartość
wziąć.

Każda forma czyta swoje stawki swoją drogą, jak w produkcji:
- osoba fizyczna przez moduł `podatki/stawki_{rok}.py`, który przy imporcie
  czyta część rejestru (PIT, składka zdrowotna, minimum). Brak jednej z tych
  reguł zamyka moduł: pozycja mówi wtedy „brak stawek" i nazywa klucz;
- spółka wprost z rejestru: CIT i limit zwolnienia z VAT (art. 113). Moduł
  nie jest jej potrzebny, więc brak PIT ani składki zdrowotnej nic jej nie
  zamyka.

Testy nie mockują rejestru ani modułu. `bez_okresu_rejestru` wycina z
`REGULY` okres jednego klucza (tak jak przepis, którego jeszcze nie ogłoszono),
a moduł czytany jest w świeżym imporcie. Mock `brakujace` pokazywałby stan,
którego produkcja nie widzi, dlatego go tu nie ma.
"""

from __future__ import annotations

import sqlite3
import sys
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import stawki as podatki_stawki
from eliczydlo.uslugi import skrzynka
from eliczydlo.uslugi import zwolnienie_vat
from tests.test_uslugi_skrzynka import cfg, conn  # noqa: F401 — fikstury `cfg`, `conn`
from tests.test_uslugi_skrzynka_spolka import Podmiot, spolka  # noqa: F401 — fikstura spółki

GRUDZIEN_2026 = date(2026, 12, 1)
SYLWESTER_2026 = date(2026, 12, 31)
LISTOPAD_2027 = date(2027, 11, 30)
GRUDZIEN_2027 = date(2027, 12, 15)
CALY_2027 = (date(2027, 1, 1), date(2027, 12, 31))

JEDEN_DZIEN = timedelta(days=1)


def bez_okresu_rejestru(
    monkeypatch: pytest.MonkeyPatch, klucz: str, od: date, do: date
) -> None:
    """Rejestr bez wartości `klucz` w dniach od..do, reszta bez zmian.

    Reguły klucza przecinające okres są przycinane do dni poza nim. Klucz
    zostaje w `klucze_regul()`, a jego brak widać w `braki_roku()` tak jak w
    produkcji. Moduł `stawki_{od.year}` znika z `sys.modules`: Python czyta
    jego ciało przy imporcie, a rejestr czyta się właśnie przy imporcie.
    Monkeypatch przywraca po teście i rejestr, i moduł."""
    nowe: list[rejestr_regul.Regula] = []
    for regula in rejestr_regul.REGULY:
        przecina = (
            regula.klucz == klucz
            and regula.obowiazuje_od <= do
            and (regula.obowiazuje_do is None or regula.obowiazuje_do >= od)
        )
        if not przecina:
            nowe.append(regula)
            continue
        if regula.obowiazuje_od < od:
            nowe.append(replace(regula, obowiazuje_do=od - JEDEN_DZIEN))
        if regula.obowiazuje_do is None or regula.obowiazuje_do > do:
            nowe.append(replace(regula, obowiazuje_od=do + JEDEN_DZIEN))
    monkeypatch.setattr(rejestr_regul, "REGULY", tuple(nowe))
    monkeypatch.delitem(
        sys.modules, f"eliczydlo.podatki.stawki_{od.year}", raising=False
    )


def test_grudzien_2026_ostrzega_ze_stawkami_fp_fs_nieznanymi_w_2027(
    cfg: Konfiguracja,  # noqa: F811
    spolka: Podmiot,  # noqa: F811
):
    """`dzisiaj` = date(2026, 12, 1): rok 2027 ma moduł `stawki_2027` i
    komplet reguł PODATKOWYCH (Dz.U. 2026 poz. 1213, M.P. 2026 poz. 1163),
    ale stawki FP i FS są zbudżetowane tylko na 2026 r., więc na 2027 r.
    brakuje ich, a skrzynka każe zdobyć ustawę budżetową na 2027. Kwota świadczenia
    rodzicielskiego jest bezterminowa, więc na 2027 jej nie brakuje."""
    (pozycja,) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2026)
    (sylwester,) = skrzynka._pozycje_stawek(cfg, SYLWESTER_2026)

    assert pozycja.identyfikator == "stawki:2027"
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.termin == date(2027, 1, 1)
    assert "fp_stawka" in pozycja.zdanie
    assert "2027-01 do 2027-12" in pozycja.zdanie
    assert "fs_stawka" in pozycja.zdanie
    assert "swiadczenie_rodzicielskie_miesieczne" not in pozycja.zdanie
    assert "ustawy budżetowej" in pozycja.zdanie
    assert "program odmawia" in pozycja.zdanie
    assert sylwester.identyfikator == pozycja.identyfikator
    # Lista płac spółki czyta FP i FS tak samo jak osoby fizycznej (`place/obliczenia.py`), więc spółka z
    # pracownikami też dostaje ostrzeżenie. Bez tego FP i FS kończą się w 2026 i lista płac w styczniu odmawia.
    (pozycja_spolki,) = skrzynka._pozycje_stawek(spolka.cfg, GRUDZIEN_2026)
    assert pozycja_spolki.identyfikator == "stawki:2027"
    assert pozycja_spolki.tytul == "Niekompletne stawki na 2027 r. dla spółki"
    assert "fp_stawka" in pozycja_spolki.zdanie
    assert "fs_stawka" in pozycja_spolki.zdanie


def test_stawki_roku_biezacego_nie_maja_terminu_po_terminie(cfg: Konfiguracja):  # noqa: F811
    """Stawki roku, który już trwa (2027 w grudniu 2027), nie mają terminu 1 stycznia: termin minął, a użytkownik nic
    nie przegapił, więc karta nie pokazuje „po terminie od N dni”. Stawki roku następnego (2028) termin nadal mają.
    Na starym kodzie roku bieżącego termin to 1.01.2027, czyli „po terminie od 334 dni” (1.01 do 1.12 to 334 dni)."""
    (biezacy, nastepny) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2027)

    assert biezacy.identyfikator == "stawki:2027"
    assert biezacy.termin is None
    assert biezacy.termin_tekst == ""
    assert nastepny.identyfikator == "stawki:2028"
    assert nastepny.termin == date(2028, 1, 1)


def test_listopad_ostrzega_o_biezacym_roku_grudzien_o_nastepnym(
    cfg: Konfiguracja,  # noqa: F811
):
    """Rok bieżący ma pozycję, dopóki jego stawki są niekompletne: w listopadzie 2027 jedna o 2027 r.
    (rejestr nie ma fp_stawka i fs_stawka na 2027 r.). W grudniu 2027 dochodzi druga o 2028 r.
    (modułu `stawki_2028` nie ma, rejestr nie zna reguł 2028/2029 ani limitu na 2028 r.)."""
    (listopad,) = skrzynka._pozycje_stawek(cfg, LISTOPAD_2027)
    assert listopad.identyfikator == "stawki:2027"

    (biezacy, pozycja) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2027)
    assert biezacy.identyfikator == "stawki:2027"

    assert pozycja.identyfikator == "stawki:2028"
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.waga == "Wysoki"
    assert pozycja.zrodlo == "Stawki"
    assert pozycja.termin == date(2028, 1, 1)
    assert pozycja.termin_tekst == "01.01.2028"
    assert pozycja.tytul == "Brak stawek podatkowych na 2028 r."
    assert pozycja.zdanie.startswith(
        "Program nie policzy zaliczek PIT, składki zdrowotnej ani DRA za 2028 r.: "
    )
    # Lista brakujących pól z aktami: komunikat ZUS (minimum i podstawa,
    # od lutego, bo styczeń 2028 należy jeszcze do roku składkowego
    # 2027/2028) i obwieszczenie MF (limit, od stycznia).
    assert "podatki/stawki_2028.py" in pozycja.zdanie
    assert "skladka_zdrowotna_minimum" in pozycja.zdanie
    assert "podstawa_minimalna_skladki_zdrowotnej" in pozycja.zdanie
    assert "2028-02 do 2028-12" in pozycja.zdanie
    assert "skladka_zdrowotna_limit_odliczenia_roczny" in pozycja.zdanie
    assert "2028-01 do 2028-12" in pozycja.zdanie
    assert "komunikat ZUS" in pozycja.zdanie
    assert "Monitor Polski" in pozycja.zdanie
    assert "podatki gotowosc --na-dzien 2028-02-01" in pozycja.naprawa
    assert pozycja.cel_nawigacji == "Ustawienia firmy"


def test_styczen_bez_stawek_na_biezacy_rok_daje_pozycje(cfg: Konfiguracja):  # noqa: F811
    """Styczeń 2030 r. dla JDG: moduł `stawki_2030` i reguły 2030 nie istnieją, więc jedna pozycja o braku stawek na
    2030 r. Przed poprawką źródło działało tylko w grudniu i pytało o rok następny, więc w styczniu lista była pusta."""
    (pozycja,) = skrzynka._pozycje_stawek(cfg, date(2030, 1, 5))

    assert pozycja.identyfikator == "stawki:2030"
    assert pozycja.tytul == "Brak stawek podatkowych na 2030 r."


def test_jdg_brak_klucza_ktorego_modul_nie_czyta_daje_niekompletne(
    monkeypatch: pytest.MonkeyPatch,
    cfg: Konfiguracja,  # noqa: F811
    spolka: Podmiot,  # noqa: F811
):
    """Moduł 2027 działa (nie czyta progu daniny solidarnościowej), a rejestr
    nie zna tego progu na 2027 r. Pozycja JDG to „Niekompletne", nazywa klucz
    i nie mówi o braku modułu, bo moduł jest. Spółki ten klucz nie dotyczy.

    MUTACJA-DOWOD: JDG zawsze z „Brak stawek" przy niedostępnym module albo
    spółka z kluczem osoby fizycznej czerwienią asercje poniżej."""
    bez_okresu_rejestru(
        monkeypatch, rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_PROG, *CALY_2027
    )
    assert podatki_stawki.czy_dostepne(2027)

    (pozycja,) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2026)

    assert pozycja.identyfikator == "stawki:2027"
    assert pozycja.tytul == "Niekompletne stawki podatkowe na 2027 r."
    assert pozycja.zdanie.startswith(
        "Moduł stawek na 2027 r. jest, ale rejestr reguł nie zna części wartości: "
    )
    assert rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_PROG in pozycja.zdanie
    assert "2027-01 do 2027-12" in pozycja.zdanie
    assert "brak modułu" not in pozycja.zdanie
    assert "podatki gotowosc --na-dzien 2027-02-01" in pozycja.naprawa

    # Spółka nie dostaje klucza osoby fizycznej. Jej własne braki na 2027 (CIT, FP, FS) to osobne pozycje,
    # pilnowane w `test_braki_cit_ida_do_spolki_a_nie_do_jdg`.
    assert all(
        rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_PROG not in p.zdanie
        for p in skrzynka._pozycje_stawek(spolka.cfg, GRUDZIEN_2026)
    )


@pytest.mark.parametrize(
    "klucz",
    (
        rejestr_regul.PIT_LINIOWY_STAWKA,
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM,
    ),
)
def test_pit_i_zdrowotna_wchodza_tylko_do_pozycji_osoby_fizycznej(
    klucz: str,
    monkeypatch: pytest.MonkeyPatch,
    cfg: Konfiguracja,  # noqa: F811
    spolka: Podmiot,  # noqa: F811
):
    """Rejestr bez PIT albo składki zdrowotnej na 2027 r. (brak prawdziwy, nie
    mock). Moduł 2027 się nie ładuje, więc JDG dostaje „Brak stawek" z nazwą
    klucza. Spółka nie dostaje nic: jej stawki idą wprost z rejestru, a limit
    VAT dalej się czyta.

    MUTACJA-DOWOD: spółka liczona z kluczy osoby fizycznej dostaje pozycję
    i czerwieni asercję `== ()`; plik modułu istnieje, więc zdanie o
    „braku modułu" czerwieni asercję `not in`."""
    bez_okresu_rejestru(monkeypatch, klucz, *CALY_2027)
    assert not podatki_stawki.czy_dostepne(2027)

    (pozycja,) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2026)

    assert pozycja.identyfikator == "stawki:2027"
    assert pozycja.tytul == "Brak stawek podatkowych na 2027 r."
    assert pozycja.zdanie.startswith(
        "Program nie policzy zaliczek PIT, składki zdrowotnej ani DRA za 2027 r.: "
    )
    assert klucz in pozycja.zdanie
    assert "2027-01 do 2027-12" in pozycja.zdanie
    assert "brak modułu" not in pozycja.zdanie
    assert "podatki gotowosc --na-dzien 2027-02-01" in pozycja.naprawa

    # Spółka nie dostaje klucza osoby fizycznej. Jej własne braki na 2027 (CIT, FP, FS) to osobne pozycje,
    # pilnowane w `test_braki_cit_ida_do_spolki_a_nie_do_jdg`.
    assert all(
        klucz not in p.zdanie for p in skrzynka._pozycje_stawek(spolka.cfg, GRUDZIEN_2026)
    )
    assert zwolnienie_vat.limit_roku(2027) == Decimal("240000.00")


def test_braki_cit_ida_do_spolki_a_nie_do_jdg(
    monkeypatch: pytest.MonkeyPatch,
    cfg: Konfiguracja,  # noqa: F811
    spolka: Podmiot,  # noqa: F811
):
    """Spółka liczy CIT z rejestru wprost, więc brak stawki CIT na 2027 r.
    to jej pozycja. Moduł osoby fizycznej CIT nie czyta, więc moduł działa,
    a JDG tej stawki nie liczy: w jego pozycji nie ma CIT, tylko braki FP i FS.

    MUTACJA-DOWOD: pusty zestaw kluczy spółki (`_KLUCZE_SPOLKI`) czerwieni
    asercję o tytule pozycji spółki."""
    bez_okresu_rejestru(monkeypatch, rejestr_regul.CIT_STAWKA_PODSTAWOWA, *CALY_2027)
    assert podatki_stawki.czy_dostepne(2027)

    (pozycja_jdg_fp,) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2026)
    assert rejestr_regul.CIT_STAWKA_PODSTAWOWA not in pozycja_jdg_fp.zdanie
    assert "fp_stawka" in pozycja_jdg_fp.zdanie

    (pozycja,) = skrzynka._pozycje_stawek(spolka.cfg, GRUDZIEN_2026)
    assert pozycja.identyfikator == "stawki:2027"
    assert pozycja.tytul == "Niekompletne stawki na 2027 r. dla spółki"
    assert rejestr_regul.CIT_STAWKA_PODSTAWOWA in pozycja.zdanie
    assert "PIT" not in pozycja.zdanie
    assert "zdrowotn" not in pozycja.zdanie
    assert pozycja.naprawa.endswith("--na-dzien 2027-01-01")


def test_brak_limitu_vat_dotyka_obu_form(
    monkeypatch: pytest.MonkeyPatch,
    cfg: Konfiguracja,  # noqa: F811
    spolka: Podmiot,  # noqa: F811
):
    """Limit zwolnienia z VAT jest wspólny dla obu form. Czyta go licznik
    spółki wprost z rejestru, a moduł osoby fizycznej go nie czyta, więc
    moduł działa. Obie formy dostają pozycję, która nazywa klucz i nie
    wspomina o module."""
    bez_okresu_rejestru(
        monkeypatch, rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113, *CALY_2027
    )

    with pytest.raises(PodatkiError) as wyjatek:
        zwolnienie_vat.limit_roku(2027)
    assert wyjatek.value.kod == "podatki.brak_stawek_dla_roku"

    (pozycja_spolki,) = skrzynka._pozycje_stawek(spolka.cfg, GRUDZIEN_2026)
    assert pozycja_spolki.tytul == "Niekompletne stawki na 2027 r. dla spółki"
    assert rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113 in pozycja_spolki.zdanie
    assert "brak modułu" not in pozycja_spolki.zdanie
    assert pozycja_spolki.naprawa.endswith("--na-dzien 2027-01-01")

    (pozycja_jdg,) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2026)
    assert pozycja_jdg.tytul == "Niekompletne stawki podatkowe na 2027 r."
    assert rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113 in pozycja_jdg.zdanie


def test_brak_kwoty_swiadczenia_rodzicielskiego_dotyka_obu_form(
    monkeypatch: pytest.MonkeyPatch,
    cfg: Konfiguracja,  # noqa: F811
    spolka: Podmiot,  # noqa: F811
):
    """Kwota z art. 17c ust. 5 ustawy o świadczeniach rodzinnych jest wspólna: płatnikiem zasiłku
    macierzyńskiego może być spółka, a podwyższenie z art. 31 ust. 3a czyta ją z rejestru dla obu form.
    Gdy kwoty na 2027 r. zabraknie, pozycję z jej nazwą dostają obie formy, a nie tylko JDG."""
    bez_okresu_rejestru(
        monkeypatch, rejestr_regul.SWIADCZENIE_RODZICIELSKIE_MIESIECZNE, *CALY_2027
    )

    (pozycja_spolki,) = skrzynka._pozycje_stawek(spolka.cfg, GRUDZIEN_2026)
    assert pozycja_spolki.tytul == "Niekompletne stawki na 2027 r. dla spółki"
    assert rejestr_regul.SWIADCZENIE_RODZICIELSKIE_MIESIECZNE in pozycja_spolki.zdanie
    assert "PIT" not in pozycja_spolki.zdanie

    (pozycja_jdg,) = skrzynka._pozycje_stawek(cfg, GRUDZIEN_2026)
    assert rejestr_regul.SWIADCZENIE_RODZICIELSKIE_MIESIECZNE in pozycja_jdg.zdanie


def test_opis_braku_nazywa_plik_tylko_gdy_pliku_nie_ma():
    """Czysta wartość `GotowoscRoku`, bez importu. Brak pliku daje „brak
    modułu"; plik obecny, moduł niezaładowany i bez nazwanych braków daje
    „nie daje się załadować". Drugi przypadek nigdy nie mówi o braku pliku."""
    bez_pliku = podatki_stawki.GotowoscRoku(
        rok=2027, modul_istnieje=False, modul_dostepny=False, braki=()
    )
    z_plikiem = podatki_stawki.GotowoscRoku(
        rok=2027, modul_istnieje=True, modul_dostepny=False, braki=()
    )

    assert bez_pliku.opis_brakow() == "brak modułu stawek podatki/stawki_2027.py"
    assert (
        z_plikiem.opis_brakow()
        == "moduł stawek podatki/stawki_2027.py nie daje się załadować"
    )


def test_skrzynka_pracy_przekazuje_cfg_do_stawek(
    monkeypatch: pytest.MonkeyPatch,
    cfg: Konfiguracja,  # noqa: F811
    conn: sqlite3.Connection,  # noqa: F811
    spolka: Podmiot,  # noqa: F811
):
    """Ścieżka wiązania: `skrzynka_pracy` z konfiguracją spółki daje pozycję
    spółki, a JDG dostaje pozycję bez CIT. Test idzie przez wejście
    publiczne, więc zamienienie `cfg` na inny obiekt w wywołaniu zostanie
    złapane."""
    bez_okresu_rejestru(monkeypatch, rejestr_regul.CIT_STAWKA_PODSTAWOWA, *CALY_2027)

    wynik_spolki = skrzynka.skrzynka_pracy(
        spolka.cfg, spolka.conn, dzisiaj=GRUDZIEN_2026
    )
    ze_stawkami = [p for p in wynik_spolki.pozycje if p.zrodlo == "Stawki"]
    assert [p.identyfikator for p in ze_stawkami] == ["stawki:2027"]
    assert rejestr_regul.CIT_STAWKA_PODSTAWOWA in ze_stawkami[0].zdanie

    wynik_jdg = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=GRUDZIEN_2026)
    (stawki_jdg,) = [p for p in wynik_jdg.pozycje if p.zrodlo == "Stawki"]
    assert stawki_jdg.identyfikator == "stawki:2027"
    assert rejestr_regul.CIT_STAWKA_PODSTAWOWA not in stawki_jdg.zdanie


def test_kazdy_klucz_rejestru_nalezy_do_dokladnie_jednej_formy() -> None:
    """Nowy klucz w rejestrze musi dostać formę. Bez tego jego braki zniknęłyby
    z pozycji albo trafiłyby do spółki jako podatek, którego ona nie płaci."""
    formy = (
        skrzynka._KLUCZE_OSOBY_FIZYCZNEJ,
        skrzynka._KLUCZE_SPOLKI,
        skrzynka._KLUCZE_WSPOLNE,
    )
    razem = frozenset().union(*formy)

    assert sum(len(f) for f in formy) == len(razem), "klucz należy do dwóch form"
    assert razem == frozenset(rejestr_regul.klucze_regul()), (
        "klucz rejestru bez formy albo klucz formy spoza rejestru"
    )


def test_skrzynka_pracy_wnosi_pozycje_stawek_do_listy_i_licznikow(
    cfg: Konfiguracja, conn: sqlite3.Connection  # noqa: F811
):
    """Pozycja idzie przez agregat: jest na liście, ma pigułkę „Stawki"
    i liczy się w zakładce „Do decyzji". W grudniu 2026 jest wersja o
    2027 r., w grudniu 2027 o 2027 i 2028 r."""
    w_grudniu = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=GRUDZIEN_2027)
    ze_stawkami = [p for p in w_grudniu.pozycje if p.zrodlo == "Stawki"]
    assert [p.identyfikator for p in ze_stawkami] == ["stawki:2027", "stawki:2028"]
    assert dict(w_grudniu.liczniki)["Do decyzji"] >= 1
    assert w_grudniu.bledy_zrodel == ()

    w_grudniu_2026 = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=GRUDZIEN_2026)
    # W grudniu 2026 jest jedna pozycja stawek: o 2027 r. (brak fp_stawki
    # i fs_stawki po wygaśnięciu ustawy budżetowej na 2026).
    (stawki_2027,) = [p for p in w_grudniu_2026.pozycje if p.zrodlo == "Stawki"]
    assert stawki_2027.identyfikator == "stawki:2027"
    assert "fp_stawka" in stawki_2027.zdanie
    assert w_grudniu_2026.bledy_zrodel == ()
    assert "fs_stawka" in stawki_2027.zdanie


def test_pozycja_stawek_nie_mutuje_bazy(
    cfg: Konfiguracja, conn: sqlite3.Connection  # noqa: F811
):
    przed = conn.total_changes
    skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=GRUDZIEN_2027)
    skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=GRUDZIEN_2026)
    assert conn.total_changes == przed
