"""Format karty, katalog, walidator i przykłady 1-01 do 1-20. Dane są fikcyjne."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.moduly.doradca import karty as modul_karty
from eliczydlo.moduly.doradca.dane_karty import (
    Karta,
    Liczenie,
    OdpowiedzPytania,
    Ocenia,
    Pewnosc,
    Pytanie,
    RodzajLiczenia,
    TypPytania,
    Warunek,
)
from eliczydlo.moduly.doradca.karty import (
    bledy_karty,
    karta as karta_po_kodzie,
    karta_wazna,
    opisz_miniete_terminy,
    pasuje_do_firmy,
    powod_wstrzymania,
    wczytaj,
)
from eliczydlo.moduly.doradca.szukanie import uprosc
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Brzmienie
from eliczydlo.silnik.wybor import Gdy

DZIEN = date(2026, 12, 23)
PLIK_T01 = Path(__file__).resolve().parent / "karty_probne" / "T01.toml"
KATALOG_KART = Path(modul_karty.__file__).resolve().parent / "karty"

CECHY_SPOLKI = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
CECHY_JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
CECHY_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def t01() -> Karta:
    return wczytaj(PLIK_T01.read_text(encoding="utf-8"), PLIK_T01.name)


def firma_z_cechami(cechy: Cechy, wspolnicy: tuple[Wspolnik, ...] = ()) -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(date(2026, 1, 1), None), cechy=cechy),),
        wspolnicy=wspolnicy,
    )


def test_katalog_karty_bez_bledow() -> None:
    for plik in sorted(KATALOG_KART.glob("*.toml")):
        assert bledy_karty(wczytaj(plik.read_text(encoding="utf-8"), plik.name)) == ()


def test_przyklad_1_01_poprawna_karta_bez_bledow() -> None:
    karta = t01()
    assert karta.sprawdzono == date(2026, 12, 23)
    assert karta.wazna_do == date(2027, 12, 23)
    assert bledy_karty(karta) == ()


def test_przyklad_1_02_wazna_do_za_pozno_po_12_miesiacach() -> None:
    bledy = bledy_karty(replace(t01(), wazna_do=date(2027, 12, 24)))
    assert len(bledy) == 1
    assert "wazna_do" in bledy[0]


def test_przyklad_1_03_jedna_podstawa_bez_skrotu_daje_6_miesiecy() -> None:
    karta = t01()
    najpierw = replace(karta.najpierw, podstawy=(replace(karta.najpierw.podstawy[0], sha256=()),))
    karta = replace(karta, najpierw=najpierw, wazna_do=date(2027, 6, 23))
    assert bledy_karty(karta) == ()


def test_przyklad_1_04_jedna_podstawa_bez_skrotu_za_pozno_po_6_miesiacach() -> None:
    karta = t01()
    najpierw = replace(karta.najpierw, podstawy=(replace(karta.najpierw.podstawy[0], sha256=()),))
    karta = replace(karta, najpierw=najpierw, wazna_do=date(2027, 6, 24))
    bledy = bledy_karty(karta)
    assert len(bledy) == 1
    assert "wazna_do" in bledy[0]


def test_przyklad_1_05_karta_wazna_do_dnia_wazna_do() -> None:
    karta = t01()
    assert karta_wazna(karta, date(2027, 12, 23)) is True
    assert karta_wazna(karta, date(2027, 12, 24)) is False


def test_przyklad_1_06_sporne_bez_przeciw_i_ryzyka() -> None:
    wyjscie = replace(t01().wyjscia[0], pewnosc=Pewnosc.SPORNE, ryzyko="")
    bledy = bledy_karty(replace(t01(), wyjscia=(wyjscie,)))
    assert len(bledy) == 1
    assert "SPORNE" in bledy[0]
    wpisane = replace(wyjscie, ryzyko="Sąd może ocenić inaczej.")
    assert bledy_karty(replace(t01(), wyjscia=(wpisane,))) == ()


def test_przyklad_1_07_data_bez_roku_w_skrot_listy() -> None:
    bledy = bledy_karty(replace(t01(), skrot_listy="do 25.11 zapłać"))
    assert len(bledy) == 1
    assert "skrot_listy" in bledy[0]
    assert bledy_karty(replace(t01(), skrot_listy="do 25.11.2026 zapłać")) == ()


def test_przyklad_1_08_stare_polecenie_jpk_v7m() -> None:
    bledy = bledy_karty(replace(t01(), do_ustalenia=("jpk v7m --okres 2026-10",)))
    assert len(bledy) == 1
    assert "jpk v7m" in bledy[0]
    assert bledy_karty(replace(t01(), do_ustalenia=("Wyślij JPK i zachowaj UPO.",))) == ()


def test_przyklad_1_09_suma_laczy_rozlaczne_rodzaje(monkeypatch: pytest.MonkeyPatch) -> None:
    # Rodzaje SANKCJA_VAT i PODWYZSZONA_STAWKA dochodzą później, więc para w tym teście to istniejące rodzaje.
    monkeypatch.setattr(modul_karty, "_NIE_SUMUJA_SIE", (("KWOTA_SPRAWY", "WZOR"),))
    kwota = t01().liczenia[0]
    wzor = Liczenie(nazwa="wzor", etykieta="Wzór", rodzaj=RodzajLiczenia.WZOR, parametry=(), wzor="", dane="")
    suma = Liczenie(
        nazwa="razem",
        etykieta="Razem",
        rodzaj=RodzajLiczenia.SUMA,
        parametry=(("skladniki", "kwota,wzor"),),
        wzor="",
        dane="",
    )
    bledy = bledy_karty(replace(t01(), liczenia=(kwota, wzor, suma)))
    assert len(bledy) == 1
    assert "SUMA łączy KWOTA_SPRAWY i WZOR" in bledy[0]


def test_przyklad_1_10_dwie_tabele(monkeypatch: pytest.MonkeyPatch) -> None:
    # Żaden rodzaj z pierwszej sześciorki nie daje tabeli, więc tabelę zastępuje WZOR.
    monkeypatch.setattr(modul_karty, "RODZAJE_TABEL", (RodzajLiczenia.WZOR,))
    kwota = t01().liczenia[0]
    wzor_a = Liczenie(nazwa="a", etykieta="A", rodzaj=RodzajLiczenia.WZOR, parametry=(), wzor="", dane="")
    wzor_b = Liczenie(nazwa="b", etykieta="B", rodzaj=RodzajLiczenia.WZOR, parametry=(), wzor="", dane="")
    bledy = bledy_karty(replace(t01(), liczenia=(kwota, wzor_a, wzor_b)))
    assert len(bledy) == 1
    assert "karta ma dwie tabele" in bledy[0]


def test_przyklad_1_11_wyjscie_tylko_dla_spolki_zoo() -> None:
    wyjscie = replace(t01().wyjscia[0], dotyczy=(Gdy(forma=(Forma.SPOLKA_ZOO,)),))
    bledy = bledy_karty(replace(t01(), dotyczy=(), wyjscia=(wyjscie,)))
    assert any("JDG" in blad for blad in bledy)
    assert any("SPOLKA_CYWILNA" in blad for blad in bledy)


def test_przyklad_1_12_zmieniona_jednostka_wstrzymuje_karte() -> None:
    wyjscie = t01().wyjscia[0]
    brzmienie = Brzmienie(
        podstawa=wyjscie.podstawy[0].podstawa,
        jednostka="art. 2",
        tresc="Treść przepisu testowego.",
        eli_tekstu="DU/2099/1",
        stan_prawny=date(2026, 1, 1),
        sha256="1" * 64,
    )
    k = cast(Kontekst, SimpleNamespace(przepisy=SimpleNamespace(brzmienie=lambda _podstawa, _dzien: brzmienie)))
    assert powod_wstrzymania(k, wyjscie, DZIEN, DZIEN) == "Wstrzymane: zmienił się art. 2. Kartę sprawdzono 23.12.2026."


def test_przyklad_1_13_termin_minal_dopisek() -> None:
    tekst = "złóż do 25.11.2026"
    assert opisz_miniete_terminy(tekst, date(2026, 12, 23)) == "złóż do 25.11.2026 (ten termin minął)"
    assert opisz_miniete_terminy(tekst, date(2026, 11, 25)) == "złóż do 25.11.2026"


def test_przyklad_1_14_brak_karty() -> None:
    with pytest.raises(Odmowa) as blad:
        karta_po_kodzie("X99")
    assert blad.value.kod == "doradca.brak_karty"


def test_przyklad_1_15_stare_polecenia_w_szesciu_tekstach() -> None:
    polecenia = (
        "podatki pit36",
        "kpir zamknij",
        "faktury dokoncz",
        "ryczalt jpk-ewp",
        "jpk podglad-upo",
        "--kanal",
    )
    teksty = ("podatki pit36", "kpir zamknij", "faktury dokoncz", "ryczalt jpk-ewp", "jpk podglad-upo", "użyj --kanal")
    bledy = bledy_karty(replace(t01(), do_ustalenia=teksty))
    assert len(bledy) == 6
    for polecenie in polecenia:
        assert any(polecenie in blad for blad in bledy)


def test_przyklad_1_16_pytanie_bez_uzycia() -> None:
    zus = Pytanie(
        fakt="zus",
        tresc="Czy ZUS?",
        typ=TypPytania.WYBOR,
        odpowiedzi=(OdpowiedzPytania(kod="inny", tekst="Inny"),),
        po_co="Do liczenia.",
    )
    bledy = bledy_karty(replace(t01(), pytania=(*t01().pytania, zus)))
    assert len(bledy) == 1
    assert "zus" in bledy[0]


def test_przyklad_1_16_gdy_z_nieznanym_kodem() -> None:
    karta = t01()
    wyjscie = replace(
        karta.wyjscia[0],
        warunki=(
            *karta.wyjscia[0].warunki,
            Warunek(tekst="Zus inny.", fakt="zus", rowne=("inny",), ocenia=Ocenia.CZLOWIEK),
        ),
    )
    zus = Pytanie(
        fakt="zus",
        tresc="Czy ZUS?",
        typ=TypPytania.WYBOR,
        odpowiedzi=(OdpowiedzPytania(kod="inny", tekst="Inny"),),
        po_co="Do liczenia.",
        gdy=(("moze_zaplacic", "nieznany"),),
    )
    bledy = bledy_karty(replace(karta, wyjscia=(wyjscie,), pytania=(*karta.pytania, zus)))
    assert len(bledy) == 1
    assert "nieznanym kodem" in bledy[0]


def test_przyklad_1_17_sytuacja_z_okresem() -> None:
    bledy = bledy_karty(replace(t01(), sytuacja="Za {okres} nie złożono deklaracji."))
    assert len(bledy) == 1
    assert "sytuacja" in bledy[0]


@pytest.mark.parametrize("cechy", [CECHY_JDG, CECHY_SPOLKI, CECHY_ZOO])
def test_przyklad_1_18_pusta_krotka_pasuje_do_kazdej_formy(cechy: Cechy) -> None:
    assert pasuje_do_firmy((), firma_z_cechami(cechy), DZIEN) is True


def _wspolnik(id: str, opodatkowanie: Opodatkowanie) -> Wspolnik:
    return Wspolnik(
        id=id,
        nazwa=f"Wspólnik {id}",
        udzial_licznik=1,
        udzial_mianownik=2,
        opodatkowanie=opodatkowanie,
        okno=Okno(date(2026, 1, 1), None),
    )


@pytest.mark.parametrize(
    ("wspolnicy", "oczekiwane"),
    [
        ((_wspolnik("1", Opodatkowanie.LINIOWY),), True),
        ((_wspolnik("1", Opodatkowanie.SKALA), _wspolnik("2", Opodatkowanie.SKALA)), False),
        ((), True),
    ],
)
def test_przyklad_1_19_spolka_cywilna_wedlug_wspolnikow(
    wspolnicy: tuple[Wspolnik, ...], oczekiwane: bool
) -> None:
    firma = firma_z_cechami(CECHY_SPOLKI, wspolnicy)
    dotyczy = (Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)),)
    assert pasuje_do_firmy(dotyczy, firma, DZIEN) is oczekiwane


def test_przyklad_1_20_firma_bez_cech_na_dzien() -> None:
    firma = Firma(id="bez-cech", nazwa="Bez cech", okresy=())
    with pytest.raises(Odmowa) as blad:
        pasuje_do_firmy((Gdy(forma=(Forma.JDG,)),), firma, DZIEN)
    assert blad.value.kod == "firma.brak_cech"


def test_uprosc_zdejmuje_ogonki_i_przestanki() -> None:
    assert uprosc("  Zażółć gęślą  jaźń!  ") == "zazolc gesla jazn"
    assert uprosc("Wyślij JPK") == "wyslij jpk"
    assert uprosc("jpk-ewp") == uprosc("jpk ewp")
