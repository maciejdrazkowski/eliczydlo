"""Rejestr reguł przepisowych z datami obowiązywania.

Sedno: reguła ma DATY, nie rok. Minimalna składka zdrowotna obowiązuje
przez rok SKŁADKOWY (1 lutego – 31 stycznia), więc styczeń liczy się
kwotą roku składkowego, który się jeszcze nie skończył. Plik na rok
kalendarzowy albo trzymałby tę samą liczbę w dwóch miejscach — i
rozjechał się przy pierwszej poprawce — albo liczyłby styczeń kwotą
nowego roku, czyli źle."""

from __future__ import annotations

import ast
import dataclasses
import importlib
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul, stawki_2026


def test_minimalna_skladka_trzyma_sie_roku_skladkowego():
    """Ten test jest powodem istnienia całego rejestru."""
    minimum = rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM

    assert rejestr_regul.wartosc(minimum, date(2026, 7, 1)) == Decimal("432.54")
    assert rejestr_regul.wartosc(minimum, date(2026, 12, 31)) == Decimal("432.54")
    assert rejestr_regul.wartosc(minimum, date(2027, 1, 31)) == Decimal("432.54"), (
        "styczeń 2027 należy jeszcze do roku składkowego 2026/2027 — "
        "odczyt po roku kalendarzowym dałby tu kwotę o miesiąc za nową"
    )
    assert rejestr_regul.wartosc(minimum, date(2026, 1, 31)) == Decimal("314.96"), (
        "styczeń 2026 należy do POPRZEDNIEGO roku składkowego"
    )


def test_granice_okresu_sa_domkniete_z_obu_stron():
    regula = rejestr_regul.obowiazujaca(
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, date(2026, 2, 1)
    )
    assert regula.obowiazuje(date(2026, 2, 1)) is True
    assert regula.obowiazuje(date(2027, 1, 31)) is True
    assert regula.obowiazuje(date(2027, 2, 1)) is False
    assert regula.obowiazuje(date(2026, 1, 31)) is False


def test_reguly_bezterminowe_nie_maja_konca():
    regula = rejestr_regul.obowiazujaca(
        rejestr_regul.PIT_LINIOWY_STAWKA, date(2026, 7, 1)
    )
    assert regula.obowiazuje_do is None
    assert regula.obowiazuje(date(2030, 1, 1)) is True
    assert "do odwołania" in regula.opis_okresu


def test_brak_reguly_na_dzien_konczy_sie_odmowa_a_nie_zgadywaniem():
    """Wyliczenie na dniu bez zakodowanej reguły byłoby liczeniem stawką,
    o której nie wiadomo, czy obowiązuje."""
    with pytest.raises(PodatkiError, match="2028-06-01"):
        rejestr_regul.wartosc(
            rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, date(2028, 6, 1)
        )


def test_nieznany_klucz_wymienia_znane():
    with pytest.raises(PodatkiError, match="Znane klucze"):
        rejestr_regul.wartosc("stawka_ktorej_nie_ma", date(2026, 7, 1))


def test_kazda_regula_ma_zrodlo_z_data():
    """Reguła bez źródła jest cudzą pamięcią, nie przepisem (zasada programu)."""
    for regula in rejestr_regul.REGULY:
        assert regula.zrodlo.strip(), regula.klucz
        assert any(rok in regula.zrodlo for rok in ("2025", "2026")), (
            f"źródło reguły {regula.klucz} nie podaje daty sprawdzenia"
        )


def test_okresy_tego_samego_klucza_nie_zachodza_na_siebie():
    """Zachodzące okna znaczą, że ktoś nie domknął poprzedniej reguły datą
    końca — wynik zależałby wtedy od kolejności wpisów w pliku."""
    for klucz in {r.klucz for r in rejestr_regul.REGULY}:
        okresy = sorted(
            (r for r in rejestr_regul.REGULY if r.klucz == klucz),
            key=lambda r: r.obowiazuje_od,
        )
        for wczesniejsza, pozniejsza in zip(okresy, okresy[1:]):
            assert wczesniejsza.obowiazuje_do is not None, (
                f"{klucz}: reguła od {wczesniejsza.obowiazuje_od} nie ma końca, "
                "a po niej jest następna"
            )
            assert wczesniejsza.obowiazuje_do < pozniejsza.obowiazuje_od, klucz


def test_wersja_regul_zmienia_sie_ze_zmiana_zestawu():
    """Wersja ma odpowiadać na pytanie „czym to policzono". Gdyby nie
    zmieniała się po zmianie kwoty, nie odpowiadałaby na nic."""
    wersja_2026 = rejestr_regul.wersja_regul(date(2026, 7, 1))
    wersja_stycznia_2026 = rejestr_regul.wersja_regul(date(2026, 1, 15))

    assert len(wersja_2026) == 16
    assert wersja_2026 != wersja_stycznia_2026, (
        "inna minimalna składka to inny zestaw reguł"
    )
    assert wersja_2026 == rejestr_regul.wersja_regul(date(2026, 8, 1)), (
        "ten sam zestaw reguł to ta sama wersja — inaczej byłaby to data, "
        "nie wersja"
    )


def test_obowiazujace_i_wartosc_odkrywaja_danine_solidarnosciowa_automatycznie():
    """: nowe klucze `PIT_DANINA_SOLIDARNOSCIOWA_PROG`/`_STAWKA` są
    widoczne przez `obowiazujace`/`wartosc` automatycznie —
    `obowiazujace` czyta WSZYSTKIE klucze obecne w `REGULY`, nie białą
    listę wpisaną gdzieś na stałe, więc to jest DOWÓD na konkretny dzień,
    nie założenie o mechanizmie.

: ten test NIE dowodzi (i nigdy nie powinien był twierdzić, że
    dowodzi) niczego o `wersja_regul` — nazwa i docstring do
    mówiły „mają wejść do stempla wersja_regul", co jest
    ODWROTNE do dzisiejszego zachowania: obie reguły daniny mają
    `zakres=ZAKRES_ROCZNY` i `wersja_regul` JAWNIE je wyklucza ze
    swojej treści (patrz jej docstring, sekcja „TYLKO ZAKRES
    MIESIĘCZNY WCHODZI DO TREŚCI"). Test przeżył naprawę z
    twierdzeniem sprzed niej. Dowód na samą zasadę (dodanie reguły
    nie rusza stempla już zamkniętego miesiąca) jest w dwóch testach
    niżej, które faktycznie wołają `wersja_regul`."""
    dzien = date(2026, 7, 1)
    klucze_widoczne = {r.klucz for r in rejestr_regul.obowiazujace(dzien)}
    assert rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_PROG in klucze_widoczne
    assert rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_STAWKA in klucze_widoczne

    assert rejestr_regul.wartosc(
        rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_STAWKA, dzien
    ) == Decimal("0.04")
    assert rejestr_regul.wartosc(
        rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_PROG, dzien
    ) == Decimal("1000000")

    # Grudzień 2027: `wylicz` czyta próg i stawkę daniny za 2027 na 1 grudnia
    # roku. Okno bez końca obejmuje ten dzień; wycofanie wpisu albo zmiana
    # wartości dla 2027 wyjdzie tutaj, a nie dopiero w liczbach daniny.
    dzien_2027 = date(2027, 12, 1)
    assert rejestr_regul.wartosc(
        rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_PROG, dzien_2027
    ) == Decimal("1000000")
    assert rejestr_regul.wartosc(
        rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_STAWKA, dzien_2027
    ) == Decimal("0.04")


def _regula_testowa(*, klucz: str, obowiazuje_od: date) -> rejestr_regul.Regula:
    return rejestr_regul.Regula(
        klucz=klucz,
        wartosc=Decimal("1"),
        obowiazuje_od=obowiazuje_od,
        obowiazuje_do=None,
        zrodlo="reguła testowa () — nie prawdziwy przepis, wyłącznie do "
        "sprawdzenia mechanizmu dat w wersja_regul()",
        podstawy=(rejestr_regul.Podstawa("DU/2026/1213", "§ 1"),),
    )


def test_dodanie_reguly_z_data_po_stemplowanym_dniu_nie_rusza_starego_stempla(
    monkeypatch: pytest.MonkeyPatch,
):
    """, dokładna zasada, nie tylko jej nazwa: dodanie reguły, która
    zaczyna obowiązywać PO dniu, na który stempel już policzono, nie ma
    prawa poruszyć tego stempla — inaczej rozliczenie sprzed lat
    przestaje się odtwarzać w dniu, w którym ktoś dopisze regułę na
    przyszłość. Mutacja dowodowa zadania na `wersja_regul` (ignorowanie
    dat obowiązywania) ma ten test poczerwienić — patrz test niżej dla
    kontrapunktu, bez którego samo to twierdzenie dałoby się spełnić
    funkcją, która ignoruje swój argument."""
    dzien = date(2026, 7, 1)
    stempel_przed = rejestr_regul.wersja_regul(dzien)

    nowa_regula = _regula_testowa(
        klucz="_test_regula_przyszla_136", obowiazuje_od=date(2026, 8, 1)
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + (nowa_regula,))

    assert rejestr_regul.wersja_regul(dzien) == stempel_przed


def test_dodanie_reguly_obowiazujacej_w_dniu_stempla_zmienia_stempel(
    monkeypatch: pytest.MonkeyPatch,
):
    """Kontrapunkt do testu wyżej: reguła, która NAPRAWDĘ obowiązuje w
    stemplowanym dniu (`obowiazuje_od` sprzed tego dnia, zakres domyślnie
    MIESIĘCZNY), musi zmienić stempel. Bez tego testu poprzedni
    udowadniałby tylko, że `wersja_regul` ignoruje swój argument, nie że
    poprawnie filtruje po dacie."""
    dzien = date(2026, 7, 1)
    stempel_przed = rejestr_regul.wersja_regul(dzien)

    nowa_regula = _regula_testowa(
        klucz="_test_regula_biezaca_136", obowiazuje_od=date(2026, 1, 1)
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + (nowa_regula,))

    assert rejestr_regul.wersja_regul(dzien) != stempel_przed


def test_stawki_2026_sa_widokiem_na_rejestr():
    """Po kwoty mają jedno źródło. Gdyby plik roczny trzymał własne
    literały, poprawka w rejestrze zostawiałaby go po cichu w tyle."""
    dzien = date(2026, 7, 1)
    assert stawki_2026.PIT_LINIOWY_STAWKA == rejestr_regul.wartosc(
        rejestr_regul.PIT_LINIOWY_STAWKA, dzien
    )
    assert stawki_2026.SKLADKA_ZDROWOTNA_MINIMUM == rejestr_regul.wartosc(
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, dzien
    )
    assert stawki_2026.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY == (
        rejestr_regul.wartosc(
            rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, dzien
        )
    )


def test_stawki_2026_czytaja_rejestr_a_nie_wlasne_literaly(monkeypatch):
    """Porównanie wartości nie dowodzi, że plik roczny czyta rejestr: literał o tej samej wartości też przechodzi.
    Zmieniamy kwotę w rejestrze i przeładowujemy moduł: stała musi pójść za rejestrem, a nie zostać przy literale."""
    zmieniona = Decimal("0.21")
    reguly = tuple(
        dataclasses.replace(r, wartosc=zmieniona) if r.klucz == rejestr_regul.PIT_LINIOWY_STAWKA else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", reguly)
    try:
        importlib.reload(stawki_2026)
        assert stawki_2026.PIT_LINIOWY_STAWKA == zmieniona
    finally:
        monkeypatch.undo()
        importlib.reload(stawki_2026)


def test_minimum_zgadza_sie_z_podstawa_i_stawka_ogolna():
    """Kontrola spójności, nie wyliczenie: ZUS podaje obie liczby, a 9% z
    podstawy musi dać kwotę minimalną co do grosza. Rozjazd znaczy, że
    ktoś poprawił jedną i zapomniał o drugiej."""
    dzien = date(2026, 7, 1)
    podstawa = rejestr_regul.wartosc(
        rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ, dzien
    )
    minimum = rejestr_regul.wartosc(rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, dzien)
    assert (podstawa * stawki_2026._STAWKA_OGOLNA_UZYTA_DO_WYLICZENIA_MINIMUM).quantize(
        Decimal("0.01")
    ) == minimum


def test_prog_odsetek_zus_to_jeden_procent_minimalnego_wynagrodzenia_roku():
    """Ręcznie: 1% z 4806 zł (rozporządzenie na 2026 r.) to 48,06 zł, 1% z
    4950 zł (rozporządzenie na 2027 r.) to 49,50 zł. Okna idą po roku
    KALENDARZOWYM, nie składkowym: 1 stycznia 2027 obowiązuje już próg
    z 2027 r., choć minimum składki zdrowotnej tego dnia jest jeszcze z
    roku składkowego 2026/2027."""
    prog = rejestr_regul.prog_odsetek_zus

    assert prog(date(2026, 1, 1)) == Decimal("48.06")
    assert prog(date(2026, 12, 31)) == Decimal("48.06")
    assert prog(date(2027, 1, 1)) == Decimal("49.50")
    assert prog(date(2027, 12, 31)) == Decimal("49.50")


def test_prog_odsetek_zus_odmawia_poza_zakodowanymi_latami():
    with pytest.raises(PodatkiError, match="minimalne_wynagrodzenie"):
        rejestr_regul.prog_odsetek_zus(date(2028, 1, 1))


def test_stawki_vat_od_2024_bez_konca_okresu():
    """Art. 146ef ust. 1 pkt 1 i 2 ustawy o VAT: 23 % i 8 % od 1.01.2024.
    Koniec okresu ustala obwieszczenie z ust. 2, którego w rejestrze nie ma,
    więc stawka obowiązuje w każdym dniu od 2024 r., także w 2027 r."""
    for dzien in (date(2024, 1, 1), date(2026, 12, 31), date(2027, 1, 1), date(2030, 6, 1)):
        assert rejestr_regul.wartosc(rejestr_regul.VAT_STAWKA_PODSTAWOWA, dzien) == Decimal(
            "0.23"
        )
        assert rejestr_regul.wartosc(rejestr_regul.VAT_STAWKA_OBNIZONA_8, dzien) == Decimal(
            "0.08"
        )
    assert not {
        rejestr_regul.VAT_STAWKA_PODSTAWOWA,
        rejestr_regul.VAT_STAWKA_OBNIZONA_8,
    } & set(rejestr_regul.brakujace(date(2027, 1, 1)))


def test_stawki_vat_przed_2024_maja_okna_z_artykulow_bez_luki():
    """Art. 146a pkt 1 i 2 ustawy o VAT: 23 % i 8 % od 1.01.2011 do 31.12.2018. Art. 146aa
    ust. 1 pkt 1 i 2: od 1.01.2019 do 31.12.2022 (ust. 1a: niedłużej niż do końca 2022 r.).
    Art. 146ea pkt 1 i 2: w 2023 r. 23 % i 8 %. Art. 146ef ust. 1 pkt 1 i 2: od 1.01.2024.
    Przed 1.01.2011 rejestr nie ma okna i odmawia zamiast zgadywać."""
    for dzien in (
        date(2011, 1, 1),
        date(2018, 12, 31),
        date(2019, 1, 1),
        date(2022, 12, 31),
        date(2023, 1, 1),
        date(2023, 6, 15),
        date(2023, 12, 31),
        date(2024, 1, 1),
    ):
        assert rejestr_regul.wartosc(rejestr_regul.VAT_STAWKA_PODSTAWOWA, dzien) == Decimal(
            "0.23"
        )
        assert rejestr_regul.wartosc(rejestr_regul.VAT_STAWKA_OBNIZONA_8, dzien) == Decimal(
            "0.08"
        )
    with pytest.raises(PodatkiError) as blad:
        rejestr_regul.wartosc(rejestr_regul.VAT_STAWKA_PODSTAWOWA, date(2010, 12, 31))
    assert blad.value.kod == "podatki.brak_reguly"


def test_stawki_vat_na_granicach_2022_2023_2024_maja_podstawe_z_wlasciwego_przepisu():
    """Ręcznie z przepisu: 31.12.2022 r. to ostatni dzień art. 146aa ust. 1 pkt 1 i 2
    (23 % i 8 %), 1.01.2023 r. i 31.12.2023 r. to art. 146ea pkt 1 i 2 (23 % i 8 %),
    1.01.2024 r. to art. 146ef ust. 1 pkt 1 i 2. Test czyta podstawę wskazaną przez
    regułę, a nie tylko wartość, bo na tych dniach zmienia się przepis, nie stawka."""
    oczekiwane = (
        (date(2022, 12, 31), "art. 146aa ust. 1 pkt 1", "art. 146aa ust. 1 pkt 2"),
        (date(2023, 1, 1), "art. 146ea pkt 1", "art. 146ea pkt 2"),
        (date(2023, 6, 15), "art. 146ea pkt 1", "art. 146ea pkt 2"),
        (date(2023, 12, 31), "art. 146ea pkt 1", "art. 146ea pkt 2"),
        (date(2024, 1, 1), "art. 146ef ust. 1 pkt 1", "art. 146ef ust. 1 pkt 2"),
    )
    for dzien, podstawa_23, podstawa_8 in oczekiwane:
        regula_23 = rejestr_regul.obowiazujaca(rejestr_regul.VAT_STAWKA_PODSTAWOWA, dzien)
        regula_8 = rejestr_regul.obowiazujaca(rejestr_regul.VAT_STAWKA_OBNIZONA_8, dzien)
        assert [p.jednostka for p in regula_23.podstawy] == [podstawa_23], dzien
        assert [p.jednostka for p in regula_8.podstawy] == [podstawa_8], dzien


def test_stawki_vat_nie_zmieniaja_stempli_zamknietych_miesiecy(
    monkeypatch: pytest.MonkeyPatch,
):
    """Zakres VAT nie wchodzi ani do stempla miesiąca, ani do stempla CIT.
    Stempel na 31.10.2026 liczony z regułami VAT i bez nich ma być ten sam;
    gdyby stawki weszły do zakresu MIESIĘCZNEGO, różnica zmieniłaby stempel
    zamkniętego miesiąca."""
    dzien = date(2026, 10, 31)
    stempel_miesieczny = rejestr_regul.wersja_regul(dzien)
    stempel_cit = rejestr_regul.wersja_regul_cit(dzien)
    bez_vat = tuple(
        r for r in rejestr_regul.REGULY if r.zakres != rejestr_regul.ZAKRES_VAT
    )
    assert len(bez_vat) < len(rejestr_regul.REGULY)

    monkeypatch.setattr(rejestr_regul, "REGULY", bez_vat)

    assert rejestr_regul.wersja_regul(dzien) == stempel_miesieczny
    assert rejestr_regul.wersja_regul_cit(dzien) == stempel_cit


def test_minimalne_wynagrodzenie_wchodzi_do_stempla_miesiecznego_a_nie_cit(
    monkeypatch: pytest.MonkeyPatch,
):
    """`minimalne_wynagrodzenie` liczy się z siebie (próg FP — art. 259
    ust. 2 ustawy o rynku pracy, dolne granice podstaw preferencyjnej
    i MZP), więc ma zakres MIESIĘCZNY: jego zmiana MUSI zmienić stempel
    zamkniętego miesiąca. Stempel CIT zostaje ten sam — CIT z tej kwoty
    niczego nie liczy. Dowód przez usunięcie: stempel z regułą i bez niej
    różni się dla miesiąca i jest ten sam dla CIT, a widok reguł
    obowiązkowo się różni (inaczej test niczego nie usuwałby)."""
    dzien = date(2026, 7, 1)
    bez_minimalnego = tuple(
        r
        for r in rejestr_regul.REGULY
        if r.klucz != rejestr_regul.MINIMALNE_WYNAGRODZENIE
    )
    assert len(bez_minimalnego) < len(rejestr_regul.REGULY)
    assert rejestr_regul.MINIMALNE_WYNAGRODZENIE in {
        r.klucz for r in rejestr_regul.obowiazujace(dzien)
    }
    stempel_miesieczny = rejestr_regul.wersja_regul(dzien)
    stempel_cit = rejestr_regul.wersja_regul_cit(dzien)

    monkeypatch.setattr(rejestr_regul, "REGULY", bez_minimalnego)

    assert rejestr_regul.MINIMALNE_WYNAGRODZENIE not in {
        r.klucz for r in rejestr_regul.obowiazujace(dzien)
    }
    assert rejestr_regul.wersja_regul(dzien) != stempel_miesieczny
    assert rejestr_regul.wersja_regul_cit(dzien) == stempel_cit


def test_odsetki_wezwania_poza_gotowoscia_roku_a_odmowa_zostaje():
    """Odsetki (zakres WEZWANIA) nie wchodzą do inwentarza gotowości, więc nie
    zgłaszają braku na 2027 i 2028. Wezwanie na dzień bez obwieszczenia dalej
    dostaje odmowę `podatki.brak_reguly` z `obowiazujaca`."""
    klucz = rejestr_regul.ODSETEKI_HANDLOWE_STOPA
    for dzien in (date(2027, 1, 1), date(2027, 7, 1), date(2028, 2, 1)):
        assert klucz not in rejestr_regul.brakujace(dzien)
        assert klucz not in rejestr_regul.nieznane_przepisy(dzien)
    # 2099, nie 2027: gdy ktoś dopisze obwieszczenie na 2027, ten test ma dalej
    # pilnować odmowy po ostatnim oknie, a nie konkretnego roku.
    with pytest.raises(PodatkiError) as blad:
        rejestr_regul.obowiazujaca(klucz, date(2099, 1, 1))
    assert blad.value.kod == "podatki.brak_reguly"
    assert rejestr_regul.obowiazujaca(klucz, date(2026, 7, 1)).wartosc == Decimal("0.1375")


def test_odsetki_wezwania_nie_wchodza_do_stempla(monkeypatch: pytest.MonkeyPatch):
    """Stempel miesiąca i CIT nie zależy od odsetek za opóźnienie: bez nich
    ta sama wartość (dowód przez usunięcie, jak przy regule informacyjnej)."""
    dzien = date(2026, 7, 1)
    bez_wezwan = tuple(
        r for r in rejestr_regul.REGULY if r.zakres != rejestr_regul.ZAKRES_WEZWANIA
    )
    assert len(bez_wezwan) < len(rejestr_regul.REGULY)
    stempel_miesieczny = rejestr_regul.wersja_regul(dzien)
    stempel_cit = rejestr_regul.wersja_regul_cit(dzien)

    monkeypatch.setattr(rejestr_regul, "REGULY", bez_wezwan)

    assert rejestr_regul.wersja_regul(dzien) == stempel_miesieczny
    assert rejestr_regul.wersja_regul_cit(dzien) == stempel_cit


_ELI = re.compile(r"^(DU|MP)/\d{4}/\d+$")
#: Jedno miejsce w akcie: `art. 27 ust. 1`, `§ 6 ust. 2`, `pkt 2`, `poz. 3`.
#: Tokeny oddzielone pojedynczą spacją (format opisany w `Podstawa`).
_TOKEN = r"(?:art\. \d+[a-z]*|§ \d+[a-z]*|ust\. \d+[a-z]*|pkt \d+[a-z]*|lit\. [a-z]|poz\. \d+|zał\. \d+)"
_JEDNOSTKA = re.compile(rf"^{_TOKEN}(?: {_TOKEN})*$")


def test_kazda_regula_ma_podstawe_z_eli_i_jednostka():
    """Wartość bez aktu i miejsca w akcie nie jest przepisem; zapis musi być
    taki, żeby czujka i tekst zgłoszenia mogły go odczytać."""
    for regula in rejestr_regul.REGULY:
        assert regula.podstawy, regula.klucz
        for podstawa in regula.podstawy:
            assert _ELI.match(podstawa.eli), (regula.klucz, podstawa.eli)
            assert _JEDNOSTKA.match(podstawa.jednostka), (
                regula.klucz,
                podstawa.jednostka,
            )


def test_poz_w_jednostce_wskazuje_ten_sam_akt_co_eli():
    """`poz. N` to pozycja obwieszczenia w Monitorze, więc N musi być numerem
    z ELI, inaczej podstawa wskazywałaby inny dokument niż ten, który
    wpisano."""
    for regula in rejestr_regul.REGULY:
        for podstawa in regula.podstawy:
            if podstawa.jednostka.startswith("poz. "):
                numer = podstawa.jednostka.removeprefix("poz. ")
                assert podstawa.eli.split("/")[2] == numer, (
                    regula.klucz,
                    podstawa.eli,
                )


def test_format_jednostki_przyjmuje_zapisy_z_opisu_i_odrzuca_zakresy():
    for poprawna in ("art. 27 ust. 1", "§ 6 ust. 2", "poz. 3", "pkt 2"):
        assert _JEDNOSTKA.match(poprawna), poprawna
    for zla in ("art. 22 ust. 2 i 3", "art. 28 ustawy o VAT", "art. 9 ust. 3-4"):
        assert not _JEDNOSTKA.match(zla), zla


def test_regula_bez_podstawy_sie_nie_tworzy():
    """Pole `podstawy` nie ma wartości domyślnej: brak podstawy to błąd przy
    tworzeniu reguły, a nie pusta krotka w rejestrze."""
    with pytest.raises(TypeError):
        rejestr_regul.Regula(  # type: ignore[call-arg]
            klucz="klucz_testowy",
            wartosc=Decimal("1"),
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=None,
            zrodlo="źródło testowe z 2026 roku",
        )


def test_gdzie_szukac_nie_powtarza_klucza():
    """Słownik literalny po cichu nadpisuje powtórzony klucz: ostatni wpis
    wygrywa, a pierwszy jest martwy i żaden test po wartościach go nie
    zobaczy. Liczymy klucze w kodzie, nie w słowniku już zbudowanym."""
    drzewo = ast.parse(Path(rejestr_regul.__file__).read_text(encoding="utf-8"))
    klucze: list[str] = []
    for wezel in drzewo.body:
        if (
            isinstance(wezel, ast.AnnAssign)
            and isinstance(wezel.target, ast.Name)
            and wezel.target.id == "GDZIE_SZUKAC"
            and isinstance(wezel.value, ast.Dict)
        ):
            klucze = [k.id for k in wezel.value.keys if isinstance(k, ast.Name)]
    assert klucze, "nie znaleziono słownika GDZIE_SZUKAC"
    powtorzone = sorted({k for k in klucze if klucze.count(k) > 1})
    assert not powtorzone
    assert len(klucze) == len(rejestr_regul.GDZIE_SZUKAC)


def test_kazde_okno_minimalnej_podstawy_skladki_ma_ustawe_o_swiadczeniach() -> None:
    """Art. 81 ustawy o świadczeniach jest źródłem obowiązku, więc zmiana tej ustawy wskazuje klucz.

    Każde okno klucza ma tę podstawę obok rozporządzeń i DU/2024/1915, a czujka czyta ją z `podstawy`.
    """
    okna = [r for r in rejestr_regul.REGULY if r.klucz == rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ]
    assert len(okna) == 3
    for regula in okna:
        assert rejestr_regul.Podstawa("DU/2004/2135", "art. 81") in regula.podstawy


def test_minimalny_okres_zawieszenia_w_ceidg_to_30_dni_od_wejscia_w_zycie_ustawy():
    """Art. 23 ust. 1 ustawy Prawo przedsiębiorców (DU/2018/646): zawieszenie w CEIDG niekrótsze niż
    30 dni. Wejście w życie ustawy według ELI: 30.04.2018, więc reguła zaczyna się od tego dnia.
    Przed nim program nie zna przepisu i odmawia, zamiast zgadywać."""
    klucz = rejestr_regul.ZAWIESZENIE_MINIMALNY_OKRES_DNI
    assert rejestr_regul.wartosc(klucz, date(2018, 4, 30)) == Decimal("30")
    assert rejestr_regul.wartosc(klucz, date(2027, 2, 1)) == Decimal("30")
    with pytest.raises(PodatkiError):
        rejestr_regul.wartosc(klucz, date(2018, 4, 29))
    regula = rejestr_regul.obowiazujaca(klucz, date(2027, 2, 1))
    assert regula.zakres == rejestr_regul.ZAKRES_TERMINY
    assert regula.podstawy == (
        rejestr_regul.Podstawa("DU/2018/646", "art. 23 ust. 1"),
        rejestr_regul.Podstawa("DU/2018/646", "art. 23 ust. 3"),
    )


def test_zwolnienie_z_jpk_st_pit_obejmuje_lata_2026_2028_a_od_2029_wraca_obowiazek():
    """Rozporządzenie MFiG z Dz.U. 2026 poz. 1695 § 1 pkt 2 obejmuje lata 2026–2028. Wpis 0 od
    1.01.2029 zapisuje, że zwolnienie się kończy, dlatego 2029 r. nie jest brakiem w inwentarzu."""
    klucz = rejestr_regul.JPK_ST_PIT_ZWOLNIENIE
    assert rejestr_regul.zwolnienie_na_dzien(klucz, date(2026, 1, 1))
    assert rejestr_regul.zwolnienie_na_dzien(klucz, date(2028, 12, 31))
    assert not rejestr_regul.zwolnienie_na_dzien(klucz, date(2029, 1, 1))
    regula = rejestr_regul.obowiazujaca(klucz, date(2026, 1, 1))
    assert regula.zakres == rejestr_regul.ZAKRES_TERMINY
    assert rejestr_regul.Podstawa("DU/2026/1695", "§ 1") in regula.podstawy
    assert klucz not in rejestr_regul.brakujace(date(2029, 6, 1))


def test_zwolnienie_z_ksiag_st_cit_liczy_rok_od_poczatku_roku_podatkowego():
    """Rozporządzenie MF z Dz.U. 2026 poz. 1444 § 1: rok podatkowy rozpoczynający się po 31.12.2025
    a przed 1.01.2029. Rok obrotowy 2028/2029 zaczyna się 1.07.2028, więc objęty jest zwolnieniem."""
    klucz = rejestr_regul.KSIEGI_ST_CIT_ZWOLNIENIE
    assert rejestr_regul.zwolnienie_na_dzien(klucz, date(2026, 1, 1))
    assert rejestr_regul.zwolnienie_na_dzien(klucz, date(2028, 7, 1))
    assert not rejestr_regul.zwolnienie_na_dzien(klucz, date(2029, 1, 1))


def test_wniosek_rzs_r_konczy_sie_16_09_2027_a_od_17_09_zwrot_z_urzedu():
    """Ustawa z 19.11.2026 (Dz.U. 2026 poz. 1713), art. 11 pkt 2: art. 1 pkt 25 wchodzi po 9 miesiącach od ogłoszenia
    16.12.2026, czyli 17.09.2027. Przed tą datą wniosek RZS-R obowiązuje, od niej już nie."""
    klucz = rejestr_regul.ZWROT_NADPLATY_SKLADKI_WNIOSEK_RZS_R
    assert rejestr_regul.wartosc(klucz, date(2027, 5, 31)) == Decimal("1")
    assert rejestr_regul.wartosc(klucz, date(2027, 9, 16)) == Decimal("1")
    assert rejestr_regul.wartosc(klucz, date(2027, 9, 17)) == Decimal("0")
    assert klucz not in rejestr_regul.brakujace(date(2028, 6, 1))


def test_samochod_kat_b_i_c_maja_opis_po_nowelizacji_bez_zmiany_kwot():
    """DU/2026/1585 art. 1 pkt 10 zmienia lit. b (dowody emisji) i lit. c (każdy samochód osobowy
    inny niż z lit. a i b). Kwoty 150 000 zł i 100 000 zł zostają, zmienia się opis w `zrodlo`."""
    lit_b = rejestr_regul.obowiazujaca(rejestr_regul.SAMOCHOD_LIMIT_KAT_B, date(2026, 6, 1))
    lit_c = rejestr_regul.obowiazujaca(rejestr_regul.SAMOCHOD_LIMIT_KAT_C, date(2026, 6, 1))
    assert lit_b.wartosc == Decimal("150000")
    assert lit_c.wartosc == Decimal("100000")
    assert "1585" in lit_b.zrodlo and "dowodów" in lit_b.zrodlo
    assert "innego niż określony w lit. a i b" in lit_c.zrodlo


@pytest.mark.parametrize("klucz", [rejestr_regul.KOREKTA_PROG_UZASADNIENIA, rejestr_regul.ZWROT_NADPLATY_MIESIECY_KOREKTA])
def test_opis_zrodla_korekty_wskazuje_poz_846_a_nie_tekst_622(klucz: str) -> None:
    """Przepisy o korekcie weszły ustawą Dz.U. 2026 poz. 846; t.j. poz. 622 ich nie zawiera."""
    opis = rejestr_regul.gdzie_szukac(klucz)
    assert "Dz.U. 2026 poz. 846" in opis
    assert "poz. 622" not in opis


def test_opis_zrodla_zwrotu_rozdziela_622_od_846() -> None:
    """Termin 3 miesiące od dnia skorygowania jest w t.j. poz. 622, dolna granica od deklaracji w poz. 846."""
    opis = rejestr_regul.gdzie_szukac(rejestr_regul.ZWROT_NADPLATY_MIESIECY_ZLOZENIA)
    assert "§ 2 pkt 3" in opis and "poz. 622" in opis
    assert "Dz.U. 2026 poz. 846" in opis


def test_brak_reguly_progu_korekty_przed_1_pazdziernika_podaje_poz_846() -> None:
    """Odmowa z datą 30.09.2026 mówi, skąd wziąć próg, i wskazuje akt, który wprowadził § 2b."""
    with pytest.raises(PodatkiError) as blad:
        rejestr_regul.wartosc(rejestr_regul.KOREKTA_PROG_UZASADNIENIA, date(2026, 9, 30))
    komunikat = str(blad.value)
    assert "Dz.U. 2026 poz. 846" in komunikat
    assert "poz. 622" not in komunikat


def test_liczby_z_przepisow_czytane_z_rejestru_maja_wartosci_z_tekstu_aktu():
    """Wartości z tekstu aktów, które dawniej stały w kodzie:
    50 % składki zdrowotnej w odliczeniu ryczałtu (art. 11 ust. 1a, DU/1998/930, t.j. poz. 843),
    14 dni na korektę po zawiadomieniu (art. 81b § 1a Ordynacji, DU/1997/926, t.j. poz. 622),
    wiek 2 lata w wyjątku z art. 34 zdanie drugie ustawy zasiłkowej (DU/1999/636, t.j. poz. 854)."""
    na_dzien = date(2026, 12, 17)
    assert rejestr_regul.wartosc(rejestr_regul.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL, na_dzien) == Decimal("0.5")
    assert rejestr_regul.wartosc(rejestr_regul.KOREKTA_119G_TERMIN_DNI, na_dzien) == Decimal("14")
    assert rejestr_regul.wartosc(rejestr_regul.ZASILEK_OPIEKA_CHORE_DZIECKO_WIEK_LAT, na_dzien) == Decimal("2")


def test_termin_pcc_czyta_dni_z_rejestru(monkeypatch: pytest.MonkeyPatch):
    """Termin zgłoszenia PCC (art. 10 ust. 1 ustawy o PCC) idzie z rejestru: 14 dni od 10.03.2027 to 24.03.2027,
    a po zmianie wpisu na 7 dni — 17.03.2027."""
    from dataclasses import replace

    from eliczydlo.podatki import pcc

    assert pcc.termin_zaplaty(date(2027, 3, 10)) == date(2027, 3, 24)
    zmienione = tuple(
        replace(r, wartosc=Decimal("7")) if r.klucz == rejestr_regul.PCC_ZGLOSZENIE_TERMIN_DNI else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", zmienione)
    assert pcc.termin_zaplaty(date(2027, 3, 10)) == date(2027, 3, 17)


def test_progi_mikro_i_malej_jednostki_od_roku_obrotowego_2024() -> None:
    """Art. 14 ust. 3 ustawy z 6.12.2024 (DU/2024/1863): progi z art. 3 ust. 1 pkt 1a-1b obowiązują od roku
    obrotowego rozpoczynającego się po 31.12.2023. Dane fikcyjne; wartości z ustawy: mikro 2 000 000 zł
    aktywów i 4 000 000 zł przychodów, mała 33 000 000 zł i 66 000 000 zł."""
    dzien = date(2024, 1, 1)
    assert rejestr_regul.wartosc(rejestr_regul.UOR_MIKRO_AKTYWA_ZL, dzien) == Decimal("2000000")
    assert rejestr_regul.wartosc(rejestr_regul.UOR_MIKRO_PRZYCHODY_ZL, dzien) == Decimal("4000000")
    assert rejestr_regul.wartosc(rejestr_regul.UOR_MALA_AKTYWA_ZL, dzien) == Decimal("33000000")
    assert rejestr_regul.wartosc(rejestr_regul.UOR_MALA_PRZYCHODY_ZL, dzien) == Decimal("66000000")


def test_progi_mikro_przed_rokiem_obrotowym_2024_odmawiaja() -> None:
    """Przed 1.01.2024 reguły nie ma, więc program odmawia zamiast liczyć progiem z nowelizacji."""
    with pytest.raises(PodatkiError) as blad:
        rejestr_regul.wartosc(rejestr_regul.UOR_MIKRO_AKTYWA_ZL, date(2023, 12, 31))
    assert blad.value.kod == "podatki.brak_reguly"


def test_progi_badania_od_roku_obrotowego_2025_nie_2024() -> None:
    """Art. 14 ust. 2 ustawy z 6.12.2024: lit. b i c art. 64 ust. 1 pkt 4 od roku obrotowego po 31.12.2024.
    Ręcznie: 2 500 000 euro x 1,25 = 3 125 000 euro, 5 000 000 euro x 1,25 = 6 250 000 euro. Rok 2024 odmawia."""
    with pytest.raises(PodatkiError) as blad:
        rejestr_regul.wartosc(rejestr_regul.UOR_BADANIE_AKTYWA_EURO, date(2024, 1, 1))
    assert blad.value.kod == "podatki.brak_reguly"
    with pytest.raises(PodatkiError):
        rejestr_regul.wartosc(rejestr_regul.UOR_BADANIE_PRZYCHODY_EURO, date(2024, 1, 1))
    assert rejestr_regul.wartosc(rejestr_regul.UOR_BADANIE_AKTYWA_EURO, date(2025, 1, 1)) == Decimal("3125000")
    assert rejestr_regul.wartosc(rejestr_regul.UOR_BADANIE_PRZYCHODY_EURO, date(2025, 1, 1)) == Decimal("6250000")
