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

from _jednostki import (  # noqa: E402
    data_zmiany_z_artykulu,
    jednostka_nieobecna,
    normalizuj_zrodlo,
    rozdziel_brzmienia,
    wytnij_jednostke,
    zepsute_kodowanie,
)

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
    # `akty_eli.py brzmienia` nie może zgubić tych trzech jednostek przy następnym zapisie.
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


def test_stopka_wydawcy_z_pdf_nie_wchodzi_do_brzmienia() -> None:
    tekst = (
        "§ 2. Nadpłata wynikająca ze skorygowanej deklaracji podlega zwrotowi w\n\n"
        "terminie:\n\n2026-04-21\n\n©Kancelaria Sejmu\n\n1)\n\ns. 115/347\n\n"
        "45 dni od dnia jej skorygowania.\n§ 3. Inny paragraf."
    )
    brzmienie = wytnij_jednostke(tekst, "§ 2")
    assert brzmienie is not None
    assert "Kancelaria" not in brzmienie
    assert "s. 115/347" not in brzmienie
    assert "2026-04-21" not in brzmienie
    assert "terminie:" in brzmienie and "45 dni od dnia jej skorygowania." in brzmienie


def test_litery_wzoru_z_czcionki_matematycznej_sa_zwyklymi_literami() -> None:
    # Z PDF: 𝑆 = 𝑍 ×𝑟× zapisane czcionką matematyczną; mnożenie × to zwykły znak i zostaje.
    assert normalizuj_zrodlo("\U0001d446 = \U0001d44d \u00d7\U0001d45f\u00d7") == "S = Z \u00d7r\u00d7"


def test_znak_kolejnosci_bajtow_z_pdf_znika() -> None:
    assert normalizuj_zrodlo("A. Domański\n\ufeff") == "A. Domański\n"


def test_znak_z_blednej_czcionki_pdf_zglasza_sie() -> None:
    assert zepsute_kodowanie("2. Warto\u00caci stóp.") == "\u00ca"
    assert zepsute_kodowanie("2. Wartości stóp, częstości, zasadą.") is None


def test_wyraz_dzielony_na_koncu_wiersza_z_pdf_sie_scala() -> None:
    assert normalizuj_zrodlo("zgodnie z zasadą mate-\nmatyczną, z dokładnością") == "zgodnie z zasadą matematyczną, z dokładnością"


def test_myslnik_z_zakresu_i_wielka_litera_po_myslniku_nie_sa_scalane() -> None:
    assert normalizuj_zrodlo("załącznikach nr 1—3 do rozporządzenia") == "załącznikach nr 1—3 do rozporządzenia"
    assert normalizuj_zrodlo("wzór A-\nB") == "wzór A-\nB"


def test_nowe_brzmienie_ustepu_pod_starym_nalezy_do_tego_ustepu() -> None:
    # Tekst jednolity pokazuje nowe brzmienie ust. 1e pod starym, z tym samym numerem; nie zaczyna ust. 1f.
    akt = (
        "Art. 24a. 1. Wstęp.\n"
        "[1e. Stare zdanie.]\n"
        "[margines: Nowe brzmienie ust. 1e wejdzie w życie z dn. 1.07.2026 r. (Dz. U. z 2026 r. poz. 779).]\n"
        "<1e. Nowe zdanie:\n1) punkt;\n2) drugi.>\n"
        "1f. Dalej.\n"
        "Art. 24b. Następny artykuł."
    )
    przed, po, dzien = rozdziel_brzmienia(wytnij_jednostke(akt, "art. 24a ust. 1e") or "")
    assert przed == "1e. Stare zdanie."
    assert po == "1e. Nowe zdanie:\n1) punkt;\n2) drugi."
    assert dzien == date(2026, 7, 1)


def test_wciecia_z_pdf_layout_nie_psuja_wyciecia() -> None:
    # `pdftotext -layout` wcina paragrafy i punkty spacjami; wycięcie dopasowuje je bez wcięcia.
    tekst = "     § 1. Tekst paragrafu.\n     1)    punkt pierwszy;\n     § 2. Dalej."
    assert wytnij_jednostke(tekst, "§ 1") == "§ 1. Tekst paragrafu.\n1)    punkt pierwszy;"


def test_data_w_marginesie_z_lamaniem_spacji_sie_odczytuje() -> None:
    tekst = "<1a. Nowy ustęp.>\n[margines: Dodany ust. 1a wejdzie w życie z dn. 1.07. 2028 r. (Dz. U. z 2026 r. poz. 1).]"
    assert rozdziel_brzmienia(tekst)[2] == date(2028, 7, 1)


def test_nowe_brzmienie_punktu_pod_starym_nalezy_do_tego_punktu() -> None:
    # Nowe brzmienie pkt 3 pod starym, z tym samym numerem, nie zaczyna pkt 4 i nie przepada.
    akt = (
        "Art. 22a. 1. Tekst:\n"
        "[3) stare zdanie.]\n"
        "[margines: Zmiana w pkt 3 w ust. 1 w art. 22a wejdzie w życie z dn. 1.01.2027 r. (Dz. U. z 2026 r. poz. 1509).]\n"
        "<3) nowe zdanie.>\n"
        "4) dalej.\n"
        "Art. 22b. Następny."
    )
    przed, po, dzien = rozdziel_brzmienia(wytnij_jednostke(akt, "art. 22a ust. 1 pkt 3") or "")
    assert przed == "3) stare zdanie."
    assert po == "3) nowe zdanie."
    assert dzien == date(2027, 1, 1)


def test_data_zmiany_ustepu_z_marginesu_przed_wycinkiem() -> None:
    # Margines stoi nad ust. 1a i 2 i wymienia je z artykułem; ust. 3 nie jest wymieniony.
    akt = (
        "Art. 103. 1. Tekst.\n"
        "[margines: Zmiany w ust. 1, 1a i 2 w art. 103 wejdą w życie z dn. 1.01.2027 r. (Dz. U. z 2026 r. poz. 1270).]\n"
        "1a. Inny ustęp.\n"
        "2. Podatnicy [stare]<nowe>.\n"
        "2a. (uchylony)\n"
        "3. Trzeci.\n"
        "Art. 104. Dalej."
    )
    assert data_zmiany_z_artykulu(akt, "art. 103 ust. 2") == date(2027, 1, 1)
    assert data_zmiany_z_artykulu(akt, "art. 103 ust. 3") is None
    przed, po, dzien = rozdziel_brzmienia(wytnij_jednostke(akt, "art. 103 ust. 2") or "", data_z_artykulu=date(2027, 1, 1))
    assert (przed, po, dzien) == ("2. Podatnicy stare.", "2. Podatnicy nowe.", date(2027, 1, 1))


# Fragment DU/2025/1461 (art. 81 ust. 2z–2zb) po złożeniu PDF: ustępy 2za i 2zb stoją po zdaniach poprzedniego ustępu.
ART_81_PDF = (
    "Art. 81. 2z. Podstawę wymiaru składki na ubezpieczenie zdrowotne osób prowadzących działalność stanowi kwota "
    "minimalnego wynagrodzenia obowiązującego w dniu 1 stycznia danego roku. 2za. Podstawę wymiaru składki na "
    "ubezpieczenie zdrowotne pozostałych osób prowadzących działalność. 2zb. W przypadku gdy Zakład po upływie "
    "terminu powstałą różnicę przypisuje się do miesiąca, o którym mowa w ust. 2k.\n"
    "3. Podstawę wymiaru składek dla osób, o których mowa w art. 66.\n"
)


def test_ustep_w_srodku_wiersza_konczy_poprzedni_ustep() -> None:
    brzmienie = wytnij_jednostke(ART_81_PDF, "art. 81 ust. 2z")
    assert brzmienie is not None
    assert brzmienie.endswith("danego roku.")
    assert "2za." not in brzmienie


def test_ustep_w_srodku_wiersza_wycina_sie_od_swojego_numeru() -> None:
    assert wytnij_jednostke(ART_81_PDF, "art. 81 ust. 2za") == (
        "2za. Podstawę wymiaru składki na ubezpieczenie zdrowotne pozostałych osób prowadzących działalność."
    )
    brzmienie_2zb = wytnij_jednostke(ART_81_PDF, "art. 81 ust. 2zb")
    assert brzmienie_2zb is not None
    assert brzmienie_2zb.startswith("2zb. W przypadku")
    assert brzmienie_2zb.endswith("o którym mowa w ust. 2k.")


def test_odwolanie_w_zdaniu_nie_zaczyna_ustepu() -> None:
    # „lub 2za.” to odwołanie w zdaniu, nie ustęp: nie stoi po kropce.
    tekst = "Art. 81. 2z. Osoba, o której mowa w ust. 2z lub 2za. Dalej.\n3. Trzeci.\n"
    assert wytnij_jednostke(tekst, "art. 81 ust. 2za") is None
    brzmienie_2z = wytnij_jednostke(tekst, "art. 81 ust. 2z")
    assert brzmienie_2z is not None and brzmienie_2z.endswith("lub 2za. Dalej.")


def test_skrot_z_kropka_przed_liczba_nie_zaczyna_ustepu() -> None:
    # „50 zł. 2.” to kwota, a nie ustęp 2 po kropce; bez ustępu 2 wycięcie nie istnieje.
    tekst = "Art. 5. 1. Kwota wynosi 50 zł. 2. Tekst drugi.\n3. Trzeci.\n"
    assert wytnij_jednostke(tekst, "art. 5 ust. 2") is None


def test_numer_cofniety_wzgledem_poprzedniego_nie_zaczyna_ustepu() -> None:
    # Po 2zb numer „2k.” cofa się w kolejności, więc to odwołanie w zdaniu, nie ustęp.
    tekst = "Art. 81. 2zb. Zdanie pierwsze. 2k. Przypis do kwoty.\n3. Trzeci.\n"
    brzmienie = wytnij_jednostke(tekst, "art. 81 ust. 2zb")
    assert brzmienie is not None
    assert brzmienie.endswith("Zdanie pierwsze. 2k. Przypis do kwoty.")
    assert wytnij_jednostke(tekst, "art. 81 ust. 2k") is None


def test_odwolanie_ust_po_skrocie_ust_nie_zaczyna_ustepu() -> None:
    tekst = "Art. 1. 1. Tekst zgodnie z ust. 2c. Dalej.\n2. Drugi ustęp.\n"
    assert wytnij_jednostke(tekst, "art. 1 ust. 1") == "1. Tekst zgodnie z ust. 2c. Dalej."
    assert wytnij_jednostke(tekst, "art. 1 ust. 2c") is None


def test_wyraz_dzielony_z_wcieciem_layoutu_sie_scala() -> None:
    # `pdftotext -layout`: po łamaniu kolejny wiersz zaczyna się spacjami, a wyraz dalej jest jednym słowem.
    assert normalizuj_zrodlo("dla grup działal-\n      ności dla płatników") == "dla grup działalności dla płatników"


def test_naglowek_narzedzia_nie_wchodzi_do_brzmienia_poz() -> None:
    # Pobieranie dopisuje na początku tekstu tytuł, adres PDF i uwagę; to nie jest tekst obwieszczenia.
    tekst = (
        "# MP 2026 poz. 1098 — tekst (z urzędowego PDF przez pdftotext -layout)\n\n"
        "ELI_TEXT_SOURCE_PDF=https://api.sejm.gov.pl/eli/acts/MP/2026/1098/text/O/M20261098.pdf\n"
        "UWAGA: text.html dla MP 2026 poz. 1098 jest PUSTE w API\n\n"
        "MONITOR POLSKI\n\nOgłasza się, co następuje:\n"
    )
    assert wytnij_jednostke(tekst, "poz. 1098") == "MONITOR POLSKI\n\nOgłasza się, co następuje:"


def test_naglowek_w_srodku_tekstu_zostaje() -> None:
    # Na początku nagłówka nie ma: linia „# …” w środku to treść, nie blok narzędzia.
    assert normalizuj_zrodlo("Art. 1.\n# MP 2026 poz. 5 — tekst\nDalej.") == "Art. 1.\n# MP 2026 poz. 5 — tekst\nDalej."


def test_przepis_innej_ustawy_przytoczony_w_obwieszczeniu_nie_zastepuje_wlasnego() -> None:
    # Obwieszczenie o tekście jednolitym przytacza przed ustawą przepisy przejściowe z własnym art. 113.
    obwieszczenie = (
        "2. Podany tekst nie obejmuje art. 112 i art. 113 ustawy zmieniającej, które stanowią:\n"
        "„Art. 112. Do spraw wszczętych stosuje się przepisy dotychczasowe.\n"
        "Art. 113. Ustawa zmieniająca wchodzi w życie po 14 dniach.”.\n"
    )
    wycinek = wytnij_jednostke(obwieszczenie + AKT, "art. 113 ust. 1")
    assert wycinek is not None
    assert wycinek.startswith("1. Zwalnia się")


def test_niedomkniety_nawias_w_zmianie_to_blad() -> None:
    # Zmiana bez zamknięcia nie jest pusta ani bez zmian, a rozdzielenie jej zgadywałoby treść.
    with pytest.raises(ValueError):
        rozdziel_brzmienia("<1a. Nowy ustęp.")
    with pytest.raises(ValueError):
        rozdziel_brzmienia("1. Tekst> dalej.")


def test_niedomkniety_nawias_z_marginesem_to_blad() -> None:
    tekst = "<1a. Nowy ustęp.\n[margines: Dodany ust. 1a wejdzie w życie z dn. 1.01.2027 r. (Dz. U. z 2026 r. poz. 1).]"
    with pytest.raises(ValueError):
        rozdziel_brzmienia(tekst)


# Zmiana rozpięta na dwie jednostki: `<` stoi w ust. 1a, a `>` zamyka ją w ust. 2. Każda jednostka osobno ma nawias bez pary.
AKT_ROZPIETY = (
    "Art. 7. 1. Zwalnia się.\n"
    "<1a. Do wartości sprzedaży wlicza się czynności.\n"
    "2. Do wartości nie wlicza się sprzedaży testowej.>\n"
    "Art. 8. Dalej.\n"
)


def test_nawias_rozpiety_na_dwie_jednostki_to_blad_przy_kazdej() -> None:
    for jednostka in ("art. 7 ust. 1a", "art. 7 ust. 2"):
        wycinek = wytnij_jednostke(AKT_ROZPIETY, jednostka)
        assert wycinek is not None
        with pytest.raises(ValueError):
            rozdziel_brzmienia(wycinek)


def test_przypis_w_srodku_wiersza_nie_jest_niedomknietym_nawiasem() -> None:
    tekst = "1. Zwalnia się.[przypis 3)] Dalej."
    assert rozdziel_brzmienia(tekst) == (tekst, None, None)


# Dwa razy „pkt 1” w różnych ustępach tego samego artykułu: wycięcie nie wybiera pierwszego z nich.
DWA_USTEPY_PKT_1 = (
    "Art. 5. 1. Pierwszy ustęp.\n"
    "1) punkt pierwszy pierwszego ustępu;\n"
    "2. Drugi ustęp.\n"
    "1) punkt pierwszy drugiego ustępu;\n"
    "Art. 6. Dalej.\n"
)


def test_pkt_w_dwoch_ustepach_artykulu_bez_ustepu_to_none() -> None:
    assert wytnij_jednostke(DWA_USTEPY_PKT_1, "art. 5 pkt 1") is None


def test_pkt_w_dwoch_ustepach_z_ustepem_wycina_wlasciwy() -> None:
    assert wytnij_jednostke(DWA_USTEPY_PKT_1, "art. 5 ust. 1 pkt 1") == "1) punkt pierwszy pierwszego ustępu;"
    assert wytnij_jednostke(DWA_USTEPY_PKT_1, "art. 5 ust. 2 pkt 1") == "1) punkt pierwszy drugiego ustępu;"


def test_ustep_dwa_razy_w_artykule_nie_jest_nieobecny() -> None:
    # Dwa ustępy 2 to niejednoznaczne wskazanie, a nie brak: starsze wydanie z nim nie może być pominięte po cichu.
    tekst = "Art. 5. 1. Tekst.\n2. Pierwszy ustęp dwa.\n3. Trzeci.\n2. Drugi ustęp dwa.\n"
    assert wytnij_jednostke(tekst, "art. 5 ust. 2") is None
    assert jednostka_nieobecna(tekst, "art. 5 ust. 2") is False


def test_brak_ustepu_w_artykule_jest_nieobecny() -> None:
    assert jednostka_nieobecna("Art. 5. 1. Tekst.\n3. Trzeci.\n", "art. 5 ust. 2") is True


# Stare i nowe brzmienie tego samego punktu stoją obok siebie: to jedno miejsce, a nie dwa punkty 1.
STARE_I_NOWE_PUNKT = (
    "Art. 5. 1. Tekst.\n"
    "2. Ustęp dwa:\n"
    "[1) stare brzmienie;]\n"
    "<1) nowe brzmienie;>\n"
    "2) punkt drugi.\n"
    "Art. 6. Dalej.\n"
)


def test_stare_i_nowe_brzmienie_punktu_to_jedno_miejsce() -> None:
    assert wytnij_jednostke(STARE_I_NOWE_PUNKT, "art. 5 ust. 2 pkt 1") == "[1) stare brzmienie;]\n<1) nowe brzmienie;>"


# Numer w przytoczeniu, czyli cudzy tekst, nie kończy ustępu aktu.
def test_ustep_w_przytoczeniu_nie_konczy_ustepu() -> None:
    tekst = (
        "Art. 5. 1. Ustęp pierwszy, w brzmieniu:\n"
        "„Wiersz pierwszy,\n"
        "2. Cudzy ustęp.”\n"
        "Dalej ciąg ustępu.\n"
        "2. Drugi ustęp.\n"
    )
    assert wytnij_jednostke(tekst, "art. 5 ust. 1") == (
        "1. Ustęp pierwszy, w brzmieniu:\n„Wiersz pierwszy,\n2. Cudzy ustęp.”\nDalej ciąg ustępu."
    )


# Punkt w przytoczeniu („2) b;”) stoi przed punktem aktu o tym samym numerze i nie może go zastąpić.
PRZYTOCZENIE_PUNKTU = (
    "Art. 1. W ustawie zmienia się:\n"
    "1) w art. 5 w ust. 1 otrzymuje brzmienie:\n"
    "„1) a,\n"
    "2) b;”;\n"
    "2) w art. 6 po ust. 2 dodaje się ust. 3.\n"
    "Art. 2. Ustawa wchodzi w życie.\n"
)


def test_punkt_w_przytoczeniu_nie_wygrywa_z_punktem_aktu() -> None:
    assert wytnij_jednostke(PRZYTOCZENIE_PUNKTU, "art. 1 pkt 2") == "2) w art. 6 po ust. 2 dodaje się ust. 3."


# `w ust.` kończy wiersz, a `2.` zaczyna następny: PDF złamał odwołanie, więc to nie jest ustęp 2.
ODWOLANIE_ZAWINIETE = (
    "Art. 5.\n"
    "1. Fundusz tworzy się.\n"
    "2. Wysokość odpisu wynosi 37,5%.\n"
    "3. Wysokość na pracownika, o którym mowa w ust.\n"
    "2.\n"
    "4. Dalej.\n"
)


def test_odwolanie_zawiniete_przez_pdf_nie_jest_drugim_ustepem() -> None:
    assert wytnij_jednostke(ODWOLANIE_ZAWINIETE, "art. 5 ust. 2") == "2. Wysokość odpisu wynosi 37,5%."


def test_dwa_naglowki_zalacznika_o_tym_samym_numerze_to_none() -> None:
    assert wytnij_jednostke("Załącznik nr 1\n1 pierwszy wiersz\nZałącznik nr 1\n1 drugi wiersz\n", "zał. 1") is None


# Artykuł dodawany w przytoczeniu („Art. 5a.” w cudzysłowie) nie kończy artykułu 1 nowelizacji, w którym stoi.
NOWELIZACJA_Z_PRZYTOCZONYM_ARTYKULEM = (
    "Art. 1. W ustawie zmienia się:\n"
    "1) w art. 5 dodaje się art. 5a w brzmieniu:\n"
    "„\n"
    "Art. 5a. Fikcyjny nowy artykuł.\n"
    "”;\n"
    "2) w art. 6 uchyla się ust. 2;\n"
    "Art. 2. Ustawa wchodzi w życie z dniem ogłoszenia.\n"
)


def test_artykul_cytowany_w_przytoczeniu_nie_konczy_artykulu_nowelizacji() -> None:
    assert wytnij_jednostke(NOWELIZACJA_Z_PRZYTOCZONYM_ARTYKULEM, "art. 1 pkt 2") == "2) w art. 6 uchyla się ust. 2;"


# Para `[1)` i `<1)` rozdzielona ustępem to dwa różne miejsca. Wskazanie bez ustępu nie może wyciąć pierwszego z nich.
PARA_PKT_ROZDZIELONA_USTEPEM = (
    "Art. 5. 1. Tekst:\n"
    "[1) stare;]\n"
    "2. Drugi:\n"
    "<1) nowe;>\n"
    "Art. 6. Dalej.\n"
)


def test_para_pkt_rozdzielona_ustepem_bez_ustepu_to_none() -> None:
    assert wytnij_jednostke(PARA_PKT_ROZDZIELONA_USTEPEM, "art. 5 pkt 1") is None


# Ustęp 1 otwiera `[` w nagłówku, a zamyka go dopiero punkt 3. Nowe brzmienie ustępu 1 stoi pod nim z `<` i marginesem z datą.
ART_15D_Z_NAWIASEM = (
    "Art. 15d. [1. Podatnicy nie zaliczają do kosztów kosztu w tej części, w jakiej:\n"
    "[margines: Nowe brzmienie ust. 1 w art. 15d wejdzie w życie z dn. 1.01.2027 r. (Dz. U. z 2026 r. poz. 1371).]\n"
    "1) płatność została dokonana bez pośrednictwa rachunku;\n"
    "2) została dokonana przelewem na rachunek inny niż zawarty;\n"
    "3) pomimo zawarcia wyrazów, została dokonana z pominięciem mechanizmu.]\n"
    "<1. Podatnicy nie zaliczają do kosztów kosztu w tej części, w jakiej płatność bez pośrednictwa.>\n"
    "2. W przypadku zaliczenia kosztu.\n"
)


def test_punkt_w_nawiasie_z_ustepu_dostaje_otwarcie_i_daje_okno() -> None:
    wycinek = wytnij_jednostke(ART_15D_Z_NAWIASEM, "art. 15d ust. 1 pkt 3")
    assert wycinek == "[3) pomimo zawarcia wyrazów, została dokonana z pominięciem mechanizmu.]"
    przed, po, dzien = rozdziel_brzmienia(wycinek or "", data_z_artykulu=data_zmiany_z_artykulu(ART_15D_Z_NAWIASEM, "art. 15d ust. 1 pkt 3"))
    assert (przed, po, dzien) == ("3) pomimo zawarcia wyrazów, została dokonana z pominięciem mechanizmu.", "", date(2027, 1, 1))


def test_punkt_bez_wlasnego_zamkniecia_czyta_sie_bez_nawiasu_ustepu() -> None:
    # Blok `[1.` obowiązuje w całości do 2026 r., a zamyka go dopiero punkt 3. Punkty 1 i 2 nie mają własnego zamknięcia,
    # więc nie dostają nawiasu ustępu.
    assert wytnij_jednostke(ART_15D_Z_NAWIASEM, "art. 15d ust. 1 pkt 1") == "1) płatność została dokonana bez pośrednictwa rachunku;"
    assert wytnij_jednostke(ART_15D_Z_NAWIASEM, "art. 15d ust. 1 pkt 2") == "2) została dokonana przelewem na rachunek inny niż zawarty;"


# Fragmenty prawdziwych tekstów ustaw z `akty/`, przepisane bez zmian. Krótkie, bo testują jeden wzorzec.
# Ustawa o VAT (DU/2025/775): numer przypisu doklejony do numeru artykułu przed numerem ustępu.
VAT_ART_113A_PRZYPIS_PRZY_NAGLOWKU = """    Art. 113a.150) 1. Zwalnia się od podatku sprzedaż dokonywaną przez podatnika posiadającego siedzibę działalności
gospodarczej na terytorium państwa członkowskiego innym niż terytorium kraju, jeżeli łącznie są spełnione następujące
warunki:
1)   całkowita roczna wartość dostaw towarów i świadczenia usług dokonanych przez podatnika w roku podatkowym, dla
"""

# Ustawa o VAT (DU/2025/775): przypis przy numerze artykułu w innym artykule tego samego tekstu.
VAT_ART_106NG_PRZYPIS_PRZY_NAGLOWKU = """    Art. 106ng.116) W przypadku, o którym mowa w art. 106ne ust. 3, podatnik w okresie trwania awarii wystawia
faktury w postaci papierowej lub faktury elektroniczne.
"""

# Ustawa o PIT (DU/2024/226): artykuł 26i bez ustępu 20, który doszedł w późniejszym tekście.
PIT_ART_26I_BEZ_USTEPU_20 = """     Art. 26i. 1. Podstawa obliczenia podatku ustalona zgodnie z art. 26 ust. 1, art. 30c ust. 2 lub art. 30ca ust. 3 oraz po
uprzednim odliczeniu kwot określonych w art. 26e, art. 26ga, art. 26gb, art. 26h–26hd i art. 52jb:
     19. (uchylony)
      Art. 27. 1. Podatek dochodowy, z zastrzeżeniem art. 29–30f, pobiera się od podstawy jego obliczenia według następującej
"""


def test_przypis_przy_numerze_artykulu_nie_zmienia_ustepu_ani_punktu() -> None:
    punkt = wytnij_jednostke(VAT_ART_113A_PRZYPIS_PRZY_NAGLOWKU, "art. 113a ust. 1 pkt 1")
    assert punkt == "1)   całkowita roczna wartość dostaw towarów i świadczenia usług dokonanych przez podatnika w roku podatkowym, dla"
    ustep = wytnij_jednostke(VAT_ART_113A_PRZYPIS_PRZY_NAGLOWKU, "art. 113a ust. 1")
    assert ustep is not None
    assert ustep.startswith("1. Zwalnia się od podatku sprzedaż dokonywaną")
    assert "150)" not in ustep


def test_przypis_przy_numerze_artykulu_znika_z_brzmienia_artykulu() -> None:
    assert wytnij_jednostke(VAT_ART_106NG_PRZYPIS_PRZY_NAGLOWKU, "art. 106ng") == (
        "Art. 106ng. W przypadku, o którym mowa w art. 106ne ust. 3, podatnik w okresie trwania awarii wystawia\n"
        "faktury w postaci papierowej lub faktury elektroniczne."
    )


def test_ustep_nieobecny_w_starszym_tekscie_to_nieobecnosc_a_nie_sprawa() -> None:
    assert jednostka_nieobecna(PIT_ART_26I_BEZ_USTEPU_20, "art. 26i ust. 20 pkt 1") is True
    assert wytnij_jednostke(PIT_ART_26I_BEZ_USTEPU_20, "art. 26i ust. 20 pkt 1") is None


def test_ustep_obecny_i_artykul_nieobecny_nie_sa_nieobecnoscia_jednostki() -> None:
    assert jednostka_nieobecna(PIT_ART_26I_BEZ_USTEPU_20, "art. 26i ust. 19") is False
    assert wytnij_jednostke(PIT_ART_26I_BEZ_USTEPU_20, "art. 26i ust. 19") == "19. (uchylony)"
    assert jednostka_nieobecna(PIT_ART_26I_BEZ_USTEPU_20, "art. 26j ust. 1") is False
