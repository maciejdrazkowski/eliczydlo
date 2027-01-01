"""Testy `scripts/_jednostki.py` na fikcyjnych tekstach w układzie tekstu jednolitego.

Teksty są zmyślone, ale mają ten sam kształt co w `akty/`: nagłówki artykułów w wierszu,
ustępy z numerem i kropką, punkty z nawiasem, zmiany w `<...>` i `[...]` oraz margines.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

from _jednostki import rozdziel_brzmienia, wytnij_jednostke  # noqa: E402

AKT = """Rozdział 1
Szczególne procedury

Art. 113. 1. Zwalnia się od podatku sprzedaż fikcyjnego podmiotu, który w roku nie przekroczył kwoty 1 000 zł.
<1a. Do wartości sprzedaży, o której mowa w ust. 1, wlicza się czynności z art. 13 ust. 3.>
[margines: Dodany ust. 1a w art. 113 wejdzie w życie z dn. 1.01.2027 r. (Dz. U. z 2026 r. poz. 1270).]
2. Do wartości sprzedaży, o której mowa w ust. 1, nie wlicza się:
1) sprzedaży testowej;
2) sprzedaży próbnej:
a) pierwszej,
b) drugiej;
3) (uchylony)
Art. 114. Ustawa wchodzi w życie z dniem ogłoszenia.
"""

ZMIANA_USTAWY = """Art. 1. W ustawie fikcyjnej wprowadza się zmiany:
1) w art. 5 w ust. 1 wyraz „dwa” zastępuje się wyrazem „trzy”;
2) w art. 6 po ust. 2 dodaje się ust. 3 w brzmieniu:
„3. Fikcyjny ustęp.”.
Art. 2. Ustawa wchodzi w życie z dniem ogłoszenia.
"""

ZALACZNIKI = """Załącznik nr 1
1 pierwszy wiersz
2 drugi wiersz
ciąg dalszy drugiego wiersza
3 trzeci wiersz
Załącznik nr 2
§ 1. Pierwszy paragraf załącznika.
§ 2. Drugi paragraf załącznika.
"""

SPLASZCZONA_TABELA = """Załącznik nr 1
1 pierwszy 2 drugi 3 trzeci
"""


def test_artykul_bez_ustepu_ucina_sie_przed_nastepnym_artykulem() -> None:
    tekst = wytnij_jednostke(AKT, "art. 113")
    assert tekst is not None
    assert tekst.startswith("Art. 113. 1. Zwalnia")
    assert tekst.endswith("3) (uchylony)")
    assert "Art. 114" not in tekst


def test_ustep_1_konczy_sie_przed_zmiana_w_nawiasach() -> None:
    assert wytnij_jednostke(AKT, "art. 113 ust. 1") == (
        "1. Zwalnia się od podatku sprzedaż fikcyjnego podmiotu, "
        "który w roku nie przekroczył kwoty 1 000 zł."
    )


def test_ustep_1a_zostaje_razem_z_nawiasami_i_marginesem() -> None:
    assert wytnij_jednostke(AKT, "art. 113 ust. 1a") == (
        "<1a. Do wartości sprzedaży, o której mowa w ust. 1, wlicza się czynności z art. 13 ust. 3.>\n"
        "[margines: Dodany ust. 1a w art. 113 wejdzie w życie z dn. 1.01.2027 r. (Dz. U. z 2026 r. poz. 1270).]"
    )


def test_punkt_2_ustepu_2_obejmuje_litery() -> None:
    assert wytnij_jednostke(AKT, "art. 113 ust. 2 pkt 2") == (
        "2) sprzedaży próbnej:\na) pierwszej,\nb) drugiej;"
    )


def test_nieistniejacy_ustep_i_artykul_to_none() -> None:
    assert wytnij_jednostke(AKT, "art. 113 ust. 9") is None
    assert wytnij_jednostke(AKT, "art. 999") is None


def test_punkt_bez_ustepu_w_zmieniajacym_artykule() -> None:
    assert wytnij_jednostke(ZMIANA_USTAWY, "art. 1 pkt 2") == (
        "2) w art. 6 po ust. 2 dodaje się ust. 3 w brzmieniu:\n„3. Fikcyjny ustęp.”."
    )


def test_litera_i_tiret_nie_sa_wycinane_i_daja_none() -> None:
    assert wytnij_jednostke(AKT, "art. 113 ust. 2 pkt 2 lit. a") is None


def test_zalacznik_konczy_sie_przed_nastepnym() -> None:
    assert wytnij_jednostke(ZALACZNIKI, "zał. 1") == (
        "Załącznik nr 1\n1 pierwszy wiersz\n2 drugi wiersz\nciąg dalszy drugiego wiersza\n3 trzeci wiersz"
    )


def test_wiersz_zalacznika_zbiera_wiersze_kontynuacji() -> None:
    assert wytnij_jednostke(ZALACZNIKI, "zał. 1 poz. 2") == (
        "2 drugi wiersz\nciąg dalszy drugiego wiersza"
    )


def test_splaszczona_tabela_nie_daje_wiersza() -> None:
    assert wytnij_jednostke(SPLASZCZONA_TABELA, "zał. 1 poz. 2") is None


def test_paragraf_w_zalaczniku() -> None:
    assert wytnij_jednostke(ZALACZNIKI, "§ 2 zał. 2") == "§ 2. Drugi paragraf załącznika."


def test_zapis_poza_gramatyka_to_blad_wywolania() -> None:
    with pytest.raises(ValueError):
        wytnij_jednostke(AKT, "art. 113 i 114")


def test_rozdzielenie_bez_znacznikow_zostawia_tekst() -> None:
    assert rozdziel_brzmienia("1. Zwalnia się.") == ("1. Zwalnia się.", None, None)


def test_dodany_ustep_przed_data_jest_pusty_a_po_dacie_ma_tresc() -> None:
    przed, po, data = rozdziel_brzmienia(wytnij_jednostke(AKT, "art. 113 ust. 1a") or "")
    assert przed == ""
    assert po == "1a. Do wartości sprzedaży, o której mowa w ust. 1, wlicza się czynności z art. 13 ust. 3."
    assert data == date(2027, 1, 1)


def test_uchylona_treść_w_nawiasach_kwadratowych_przed_data_zostaje() -> None:
    tekst = "2. Stare zdanie [uchylone]<nowe>.\n[margines: Zmiana wejdzie w życie z dn. 1.07.2027 r. (Dz. U. z 2026 r. poz. 1).]"
    przed, po, data = rozdziel_brzmienia(tekst)
    assert przed == "2. Stare zdanie uchylone."
    assert po == "2. Stare zdanie nowe."
    assert data == date(2027, 7, 1)


def test_margines_bez_daty_wymaga_agenta() -> None:
    with pytest.raises(ValueError):
        rozdziel_brzmienia("<1a. Nowy ustęp.>\n[margines: …]")


def test_zmiana_bez_marginesu_wymaga_agenta() -> None:
    with pytest.raises(ValueError):
        rozdziel_brzmienia("<1a. Nowy ustęp.>")


def test_dwie_rozne_daty_wymagaja_agenta() -> None:
    tekst = (
        "<1a. Nowy ustęp.>\n"
        "[margines: Dodany ust. 1a wejdzie w życie z dn. 1.01.2027 r. (Dz. U. z 2026 r. poz. 1).]\n"
        "[margines: Dodany ust. 1a wejdzie w życie z dn. 1.07.2027 r. (Dz. U. z 2026 r. poz. 2).]"
    )
    with pytest.raises(ValueError):
        rozdziel_brzmienia(tekst)


# Prawdziwy tekst DU/2026/1541 (kopia z akty-eli), bo przepis zmieniający ma punkty i artykuły, których fikcyjny tekst nie ma.
TEKST_DU_2026_1541 = Path(__file__).resolve().parent / "dane" / "przepisy" / "DU-2026-1541-T.txt"


def test_punkt_artykulu_zmieniajacego_konczy_sie_przed_nastepnym_punktem() -> None:
    tekst = TEKST_DU_2026_1541.read_text(encoding="utf-8")
    brzmienie = wytnij_jednostke(tekst, "art. 1 pkt 1")
    assert brzmienie is not None
    assert brzmienie.startswith("1) w art. 26:")
    assert brzmienie.endswith("uchyla się ust. 6h;")
    assert "uchyla się art. 26gb" in tekst
    assert "uchyla się art. 26gb" not in brzmienie


def test_punkt_3_artykulu_zmieniajacego_to_sam_punkt_1() -> None:
    tekst = TEKST_DU_2026_1541.read_text(encoding="utf-8")
    brzmienie = wytnij_jednostke(tekst, "art. 3 pkt 1")
    assert brzmienie is not None
    assert brzmienie.startswith("1) w ust. 1 wyrazy")
    assert brzmienie.endswith(";")
    assert "\n2)" not in brzmienie


def test_ustep_5_artykulu_zawiera_zdanie_o_roku_2027() -> None:
    tekst = TEKST_DU_2026_1541.read_text(encoding="utf-8")
    brzmienie = wytnij_jednostke(tekst, "art. 5 ust. 1")
    assert brzmienie is not None
    assert brzmienie.startswith("1. Podatnik")
    assert "w zeznaniu podatkowym składanym za 2027 r." in brzmienie


def test_brzmienie_trzech_jednostek_du_2026_1541_jest_w_danych() -> None:
    # FC-5a: `akty_eli.py brzmienia` nie może zgubić tych trzech jednostek przy następnym zapisie.
    from eliczydlo.przepisy.zbior import wczytaj
    from eliczydlo.silnik.podstawa import Podstawa

    zbior = wczytaj()
    oczekiwane = {
        "art. 1 pkt 1 lit. a": "art. 1 pkt 1",
        "art. 3 pkt 1": "art. 3 pkt 1",
        "art. 5 ust. 1": "art. 5 ust. 1",
    }
    for podstawa_jednostka, jednostka in oczekiwane.items():
        brzmienie = zbior.brzmienie(
            Podstawa(eli="DU/2026/1541", jednostka=podstawa_jednostka, cytat=""), date(2026, 12, 31)
        )
        assert brzmienie.jednostka == jednostka
        assert brzmienie.eli_tekstu == "DU/2026/1541"
        assert brzmienie.tresc.strip()
