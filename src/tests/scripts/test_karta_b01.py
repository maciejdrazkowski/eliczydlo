"""Przyjęcie kroku N15-1-14: przykłady 14-01 do 14-05 i każda forma firmy na karcie B01.

W wyjściu 6 odstępujemy od N15-1-14: JDG też je widzi, bo o wyłączeniu decyduje art. 112b ust. 3 pkt 3 VAT.

Test czyta gotową kartę `M/karty/B01.toml`, którą tworzy `scripts/karty_doradcy.py` z JSON wydania i nakładki.
Skryptu nie uruchamia, bo JSON leży poza repozytorium.
"""

from __future__ import annotations

import re
from pathlib import Path

from eliczydlo.moduly.doradca.dane_karty import Karta, Ocenia, Pytanie, RodzajLiczenia, TypPytania, Wyjscie
from eliczydlo.moduly.doradca.karty import bledy_karty, pasuje, wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, Forma, StatusVat

KARTA = Path(__file__).resolve().parents[2] / "eliczydlo" / "moduly" / "doradca" / "karty" / "B01.toml"

# Wyjście 6 widzi każda forma z VAT czynnym. Art. 112b ust. 3 pkt 3 VAT wyłącza dodatkowe zobowiązanie tylko dla osoby fizycznej, która za ten sam czyn sama odpowiada z KKS. Program tego nie wie, więc to jest warunek na wyjściu 6.
WIDOCZNE = ("w1", "w2", "w3", "w4", "w5", "w6")
WARUNEK_KKS = "Nie dotyczy osoby fizycznej, która za ten sam czyn odpowiada z KKS."

OPISY_WYJSCIA_5 = (
    "Mandat tylko za Twoją zgodą i po zapłacie zaległości.",
    "Dobrowolne poddanie się wymaga zapłaty należności, co najmniej najniższej grzywny i kosztów, przed aktem oskarżenia.",
)


def _karta() -> Karta:
    return wczytaj(KARTA.read_text(encoding="utf-8"), "B01.toml")


def _wyjscie(karta: Karta, kod: str) -> Wyjscie:
    return next(w for w in karta.wyjscia if w.kod == kod)


def _pytanie(karta: Karta, fakt: str) -> Pytanie:
    return next(p for p in karta.pytania if p.fakt == fakt)


def _widoczne(pytanie: Pytanie, odpowiedzi: dict[str, str]) -> bool:
    # Pytanie widać, gdy zgadzają się wszystkie pary `gdy`, tak jak w widoku karty.
    return all(odpowiedzi.get(fakt) == wartosc for fakt, wartosc in pytanie.gdy)


def test_14_01_karta_przechodzi_walidator_i_ma_szesc_wyjsc_i_siedem_pytan() -> None:
    # Przykład 14-01: karta powstaje bez błędów walidatora, ma sześć wyjść i siedem pytań.
    karta = _karta()
    assert bledy_karty(karta) == ()
    assert len(karta.wyjscia) == 6
    assert len(karta.pytania) == 7


def test_14_02_podstawa_najpierw_zgodna_z_art_99_ust_1_vat() -> None:
    # Przykład 14-02: podstawa „najpierw” to VAT, art. 99 ust. 1, z cytatem o terminie do 25. dnia.
    karta = _karta()
    (podstawa,) = karta.najpierw.podstawy
    assert podstawa.podstawa.eli == "DU/2004/535"
    assert podstawa.podstawa.jednostka == "art. 99 ust. 1"
    assert podstawa.podstawa.cytat == "w terminie do 25. dnia miesiąca następującego po każdym kolejnym miesiącu"


def test_14_03_krok_3_wyjscia_3_wpisuje_zawieszenie_w_programie() -> None:
    # Przykład 14-03: wyjście 3, krok 3 to polecenie wpisania zawieszenia, bez żadnej operacji programu.
    krok = _wyjscie(_karta(), "w3").kroki[2]
    assert krok.tekst == "Wpisz zawieszenie w programie."
    assert krok.operacja == ""


def test_14_04_opisy_wyjscia_5_sa_w_do_ustalenia_a_nie_w_pytaniach() -> None:
    # Przykład 14-04: dwa zdania o mandacie i dobrowolnym poddaniu się wchodzą do do_ustalenia, nie do pytań.
    karta = _karta()
    for zdanie in OPISY_WYJSCIA_5:
        assert zdanie in karta.do_ustalenia
        assert not any(zdanie in pytanie.tresc for pytanie in karta.pytania)
        assert zdanie not in {w.tekst for w in _wyjscie(karta, "w5").warunki}


def test_14_05_pytanie_o_date_wykreslenia_tylko_przy_wykresleniu() -> None:
    # Przykład 14-05: przy wezwaniu nie ma pytania o datę, przy wykreśleniu jest.
    karta = _karta()
    data = _pytanie(karta, "data_wykreslenia")
    assert data.typ is TypPytania.DATA
    assert _widoczne(data, {"wezwanie_lub_wykreslenie": "wezwanie"}) is False
    assert _widoczne(data, {"wezwanie_lub_wykreslenie": "wykreslenie"}) is True


def test_karta_pokazuje_kazda_forme_z_opisu_i_jej_wyjscia() -> None:
    # Każda forma z VAT CZYNNY dostaje kartę i wszystkie sześć wyjść.
    karta = _karta()
    formy = {cechy.forma for cechy in DOPUSZCZALNE if cechy.vat is StatusVat.CZYNNY}
    assert formy == {Forma.JDG, Forma.SPOLKA_CYWILNA, Forma.SPOLKA_ZOO}

    for cechy in DOPUSZCZALNE:
        if cechy.vat is StatusVat.ZWOLNIONY:
            # Karta dotyczy tylko VAT czynnego, więc zwolniony podatnik jej nie dostaje.
            assert not pasuje(karta.dotyczy, cechy)
            continue
        assert pasuje(karta.dotyczy, cechy)
        widoczne = tuple(w.kod for w in karta.wyjscia if pasuje(w.dotyczy, cechy))
        assert widoczne == WIDOCZNE


def test_jdg_bez_odpowiedzialnosci_z_kks_widzi_wyjscie_6_z_warunkiem() -> None:
    # Biuro rachunkowe odpowiada z KKS (art. 9 § 3), a właściciel JDG bez winy nie. Wyłączenie z art. 112b ust. 3 pkt 3 VAT dotyczy tylko osoby, która sama odpowiada, więc wyjście 6 jest dla JDG dostępne.
    karta = _karta()
    w6 = _wyjscie(karta, "w6")
    cechy_jdg = [c for c in DOPUSZCZALNE if c.forma is Forma.JDG and c.vat is StatusVat.CZYNNY]
    assert cechy_jdg
    assert all(pasuje(w6.dotyczy, c) for c in cechy_jdg)
    warunek = next(w for w in w6.warunki if w.tekst == WARUNEK_KKS)
    assert warunek.ocenia is Ocenia.URZAD
    assert warunek.fakt == ""


def test_kwoty_karty_pochodza_z_regul_silnika() -> None:
    # Kwoty nie są wpisane w tekst: każdy symbol w tekstach to liczenie o rodzaju z silnika, nie WZOR.
    karta = _karta()
    liczenia = {liczenie.nazwa: liczenie for liczenie in karta.liczenia}

    assert liczenia["zalegly_vat"].rodzaj is RodzajLiczenia.KWOTA_SPRAWY
    assert liczenia["odsetki"].rodzaj is RodzajLiczenia.ODSETKI
    assert dict(liczenia["odsetki"].parametry) == {"stawka": "podstawowa"}
    assert liczenia["odsetki_urzad"].rodzaj is RodzajLiczenia.ODSETKI
    assert dict(liczenia["odsetki_urzad"].parametry) == {"stawka": "podwyzszona"}
    assert liczenia["okresy_bez_jpk"].rodzaj is RodzajLiczenia.LICZNIK_JPK
    assert liczenia["przywrocenie"].rodzaj is RodzajLiczenia.TERMIN
    assert dict(liczenia["przywrocenie"].parametry) == {
        "klucz": "vat.przywrocenie_rejestracji",
        "od": "data_wykreslenia",
    }

    najpierw = " ".join(
        (karta.najpierw.tekst, karta.najpierw.do_kiedy, karta.najpierw.ile, karta.najpierw.ile_bez_kwoty, karta.skrot_listy)
    )
    for symbol in re.findall(r"\{([^{}]*)\}", najpierw):
        if symbol in {"okres", "termin", "dzis"}:
            continue
        assert liczenia[symbol].rodzaj is not RodzajLiczenia.WZOR

    assert "{zalegly_vat}" in karta.najpierw.ile
    assert "{odsetki}" in karta.najpierw.ile


def test_razem_sumuje_vat_i_odsetki_i_stoi_za_nimi() -> None:
    # Suma z planu: zaległy VAT i odsetki, a `razem` pokazany w tekście „ile”.
    karta = _karta()
    nazwy = [liczenie.nazwa for liczenie in karta.liczenia]
    razem = next(liczenie for liczenie in karta.liczenia if liczenie.nazwa == "razem")
    assert razem.rodzaj is RodzajLiczenia.SUMA
    assert dict(razem.parametry) == {"skladniki": "zalegly_vat,odsetki"}
    assert nazwy.index("razem") > nazwy.index("zalegly_vat")
    assert nazwy.index("razem") > nazwy.index("odsetki")
    assert "{razem}" in karta.najpierw.ile


def test_poprawka_jednostki_wariantu_1_jest_zastosowana() -> None:
    # Zdanie „oraz wpłacił” jest w pkt 1 ust. 3 art. 112b, więc w karcie nie ma jednostki z dopiskiem.
    karta = _karta()
    jednostki = {p.podstawa.jednostka for w in karta.wyjscia for p in w.podstawy}
    assert "art. 112b ust. 3 pkt 1" in jednostki
    assert "art. 112b ust. 3 pkt 1, część wspólna" not in jednostki
