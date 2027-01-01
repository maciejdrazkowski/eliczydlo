"""Przykłady M2a: umowa spółki cywilnej i zmiana umowy każdej spółki. Oczekiwane wartości są z przykładów PCC."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pcc.dane import CzasUzywania, DanePcc, FormaUmowy, Rodzaj, RodzajZmiany
from eliczydlo.moduly.pcc.reguly import wybor_dla
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from tests.moduly.pcc_przepisy_spolki import PrzepisySpolek

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)

DZIEN = date(2027, 3, 3)
TERMIN_14_DNI = date(2027, 3, 17)


def _licz(rodzaj: Rodzaj, cechy: Cechy, dane: DanePcc) -> Obliczenie:
    return policz(
        wybor_dla(rodzaj),
        dane,
        cechy=cechy,
        na_dzien=DZIEN,
        przepisy=PrzepisySpolek(),
    )


def _zmiana(
    _cechy: Cechy,
    *,
    wartosc: Decimal,
    forma_umowy: FormaUmowy | None = None,
    oplaty: Decimal | None = None,
    rodzaj_zmiany: RodzajZmiany | None = None,
    czas_uzywania: CzasUzywania | None = None,
    czesc_zwolniona: Decimal | None = None,
    przewidziane_w_umowie: bool | None = None,
) -> DanePcc:
    # Cechy firmy nie wchodzą do danych zmiany; podaje je wołający przy `policz`.
    return DanePcc(
        Rodzaj.ZMIANA_UMOWY_SPOLKI,
        wartosc,
        forma_umowy=forma_umowy,
        oplaty=oplaty,
        rodzaj_zmiany=rodzaj_zmiany,
        czas_uzywania=czas_uzywania,
        czesc_zwolniona=czesc_zwolniona,
        przewidziane_w_umowie=przewidziane_w_umowie,
    )


def _sprawdz(
    obliczenie: Obliczenie,
    podstawa: str,
    podatek: str,
    termin: date | None,
    platnik: str,
) -> None:
    assert obliczenie.kwota("podstawa").wartosc == Decimal(podstawa)
    assert obliczenie.kwota("podatek").wartosc == Decimal(podatek)
    assert obliczenie.ustalenie("platnik").wartosc == platnik
    dla_terminu = obliczenie.termin("pcc.termin_zaplaty")
    if termin is None:
        assert dla_terminu is None
    else:
        assert dla_terminu is not None
        assert dla_terminu.dzien == termin


# Przykład 1 z planu: umowa spółki cywilnej, wkłady 20 000 zł, pisemnie.
def test_przyklad_1_umowa_spolki_cywilnej_wklady() -> None:
    dane = DanePcc(
        Rodzaj.UMOWA_SPOLKI,
        Decimal("20000.00"),
        forma_umowy=FormaUmowy.PISEMNA,
        oplaty=Decimal("0.00"),
    )
    _sprawdz(_licz(Rodzaj.UMOWA_SPOLKI, SPOLKA_CYWILNA, dane), "20000", "100", TERMIN_14_DNI, "wspólnicy solidarnie")


# Przykład 2 z planu, przykład M2a 002: umowa spółki cywilnej w S24 jest odmową.
def test_przyklad_2_umowa_spolki_cywilnej_s24_odmowa() -> None:
    dane = DanePcc(Rodzaj.UMOWA_SPOLKI, Decimal("5000.00"), forma_umowy=FormaUmowy.S24, oplaty=Decimal("0.00"))
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.UMOWA_SPOLKI, SPOLKA_CYWILNA, dane)
    assert blad.value.kod == "pcc.s24_nie_dotyczy_spolki_cywilnej"
    assert blad.value.pole == "forma_umowy"


# Przykład 2 z planu (zmiana): dodatkowy wkład 1099,99 zł, pisemnie, daje 6 zł.
def test_przyklad_2_zmiana_spolki_cywilnej_wklad_1099_99() -> None:
    dane = _zmiana(
        SPOLKA_CYWILNA,
        wartosc=Decimal("1099.99"),
        forma_umowy=FormaUmowy.PISEMNA,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.WKLAD,
    )
    _sprawdz(_licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane), "1100", "6", TERMIN_14_DNI, "wspólnicy solidarnie")


# Przykład 7 z planu: używanie rzeczy wartej 50 000 zł przez czas określony daje 2000 zł podstawy i 10 zł podatku.
# Forma pisemna, bo od niej zależy płatnik (art. 10 ust. 2), a przy pisemnej płacą wspólnicy.
def test_przyklad_7_zmiana_spolki_cywilnej_uzywanie_okreslone() -> None:
    dane = _zmiana(
        SPOLKA_CYWILNA,
        wartosc=Decimal("50000.00"),
        forma_umowy=FormaUmowy.PISEMNA,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
        czas_uzywania=CzasUzywania.OKRESLONY,
    )
    _sprawdz(_licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane), "2000", "10", TERMIN_14_DNI, "wspólnicy solidarnie")


# Umowa w formie pisemnej nie ma opłat do odliczenia, więc brak pytania o opłaty to zero, a nie odmowa.
def test_umowa_spolki_cywilnej_pisemnej_bez_oplat_liczy_sie_bez_pytania() -> None:
    dane = DanePcc(Rodzaj.UMOWA_SPOLKI, Decimal("5000.00"), forma_umowy=FormaUmowy.PISEMNA)
    _sprawdz(_licz(Rodzaj.UMOWA_SPOLKI, SPOLKA_CYWILNA, dane), "5000", "25", TERMIN_14_DNI, "wspólnicy solidarnie")


# Opłaty ponad zero przy umowie pisemnej dalej odmawiają, bo nie ma czego odliczyć.
def test_umowa_spolki_cywilnej_pisemnej_z_oplatami_odmowa() -> None:
    dane = DanePcc(Rodzaj.UMOWA_SPOLKI, Decimal("5000.00"), forma_umowy=FormaUmowy.PISEMNA, oplaty=Decimal("200.00"))
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.UMOWA_SPOLKI, SPOLKA_CYWILNA, dane)
    assert blad.value.kod == "pcc.oplaty_bez_odliczenia"
    assert blad.value.pole == "oplaty"


# Przy akcie notarialnym opłaty odlicza się, więc brak ich podania dalej pyta.
def test_umowa_spolki_cywilnej_w_akcie_bez_oplat_pyta() -> None:
    dane = DanePcc(Rodzaj.UMOWA_SPOLKI, Decimal("5000.00"), forma_umowy=FormaUmowy.AKT_NOTARIALNY)
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.UMOWA_SPOLKI, SPOLKA_CYWILNA, dane)
    assert blad.value.kod == "pcc.brak_oplat"
    assert blad.value.pole == "oplaty"


# Wkład w formie pisemnej bez opłat też liczy się bez pytania: 1300,40 zł daje podstawę 1300 i 7 zł.
def test_zmiana_spolki_cywilnej_pisemnej_wklad_bez_oplat_liczy_sie_bez_pytania() -> None:
    dane = _zmiana(SPOLKA_CYWILNA, wartosc=Decimal("1300.40"), forma_umowy=FormaUmowy.PISEMNA, rodzaj_zmiany=RodzajZmiany.WKLAD)
    _sprawdz(_licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane), "1300", "7", TERMIN_14_DNI, "wspólnicy solidarnie")


# Używanie w spółce cywilnej nie odlicza opłat, więc z opłatami 500 zł program odmawia.
# Tylko przy akcie opłaty by się odliczały, więc wariant z aktem sprawdza warunek nieodpłatnego używania.
@pytest.mark.parametrize("forma", [FormaUmowy.PISEMNA, FormaUmowy.AKT_NOTARIALNY], ids=["pisemna", "akt"])
def test_uzywanie_w_spolce_cywilnej_z_oplatami_odmowa(forma: FormaUmowy) -> None:
    dane = _zmiana(
        SPOLKA_CYWILNA,
        wartosc=Decimal("50000.00"),
        forma_umowy=forma,
        oplaty=Decimal("500.00"),
        rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
        czas_uzywania=CzasUzywania.OKRESLONY,
    )
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane)
    assert blad.value.kod == "pcc.oplaty_bez_odliczenia"
    assert blad.value.pole == "oplaty"


# Po wpisaniu 0 zł opłat podatek to pełne 10 zł: 50 000 x 0,04 = 2000, x 0,005 = 10.
def test_uzywanie_w_spolce_cywilnej_bez_oplat_daje_10_zl() -> None:
    dane = _zmiana(
        SPOLKA_CYWILNA,
        wartosc=Decimal("50000.00"),
        forma_umowy=FormaUmowy.PISEMNA,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
        czas_uzywania=CzasUzywania.OKRESLONY,
    )
    _sprawdz(_licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane), "2000", "10", TERMIN_14_DNI, "wspólnicy solidarnie")


# Formularz nieodpłatnego używania nie pyta o opłaty, więc czynność bez tego pola też musi dać 10 zł.
def test_uzywanie_w_spolce_cywilnej_bez_pola_oplat_daje_10_zl() -> None:
    dane = _zmiana(
        SPOLKA_CYWILNA,
        wartosc=Decimal("50000.00"),
        forma_umowy=FormaUmowy.PISEMNA,
        rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
        czas_uzywania=CzasUzywania.OKRESLONY,
    )
    assert dane.oplaty is None
    _sprawdz(_licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane), "2000", "10", TERMIN_14_DNI, "wspólnicy solidarnie")


def test_przyklad_8_zmiana_spolki_cywilnej_uzywanie_10_lat() -> None:
    dane = _zmiana(
        SPOLKA_CYWILNA,
        wartosc=Decimal("50000.00"),
        forma_umowy=FormaUmowy.PISEMNA,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
        czas_uzywania=CzasUzywania.NIEOKRESLONY_10_LAT,
    )
    _sprawdz(
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane),
        "20000",
        "100",
        TERMIN_14_DNI,
        "wspólnicy solidarnie",
    )


# Akt nie zmienia podatku od używania, ale podatek pobiera notariusz, więc wspólnicy nie mają terminu (art. 10 ust. 1 i 2).
@pytest.mark.parametrize(
    ("czas", "podstawa", "podatek"),
    [(CzasUzywania.OKRESLONY, "2000", "10"), (CzasUzywania.NIEOKRESLONY_10_LAT, "20000", "100")],
    ids=["okreslony", "10_lat"],
)
def test_uzywanie_w_akcie_pobiera_notariusz_bez_terminu(czas: CzasUzywania, podstawa: str, podatek: str) -> None:
    dane = _zmiana(
        SPOLKA_CYWILNA,
        wartosc=Decimal("50000.00"),
        forma_umowy=FormaUmowy.AKT_NOTARIALNY,
        rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
        czas_uzywania=czas,
    )
    _sprawdz(_licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane), podstawa, podatek, None, "notariusz")


# Bez formy nie wiadomo, kto pobiera podatek, więc program odmawia, a nie przyjmuje wspólników.
# Umowy spółki cywilnej nie zawiera się w S24, także przy używaniu.
@pytest.mark.parametrize(
    ("forma", "kod"),
    [(None, "pcc.brak_formy_umowy"), (FormaUmowy.S24, "pcc.s24_nie_dotyczy_spolki_cywilnej")],
    ids=["bez_formy", "s24"],
)
def test_uzywanie_bez_dozwolonej_formy_odmowa(forma: FormaUmowy | None, kod: str) -> None:
    dane = _zmiana(
        SPOLKA_CYWILNA,
        wartosc=Decimal("50000.00"),
        forma_umowy=forma,
        rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
        czas_uzywania=CzasUzywania.OKRESLONY,
    )
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane)
    assert (blad.value.kod, blad.value.pole) == (kod, "forma_umowy")


# Spółka cywilna nie wybiera S24, więc komunikat o braku formy nie może o niej wspominać.
def test_brak_formy_spolki_cywilnej_nie_wymienia_s24() -> None:
    dane = _zmiana(SPOLKA_CYWILNA, wartosc=Decimal("10000.00"), rodzaj_zmiany=RodzajZmiany.WKLAD)
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane)
    assert blad.value.komunikat == "Nie wiadomo, w jakiej formie zawarto umowę."


# Przykład 9 z planu, zmiana cywilna 004: podwyższenie kapitału w spółce cywilnej nie dotyczy tej formy.
def test_przyklad_9_zmiana_spolki_cywilnej_podwyzszenie_odmowa() -> None:
    dane = _zmiana(
        SPOLKA_CYWILNA,
        wartosc=Decimal("10000.00"),
        forma_umowy=FormaUmowy.PISEMNA,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.PODWYZSZENIE_KAPITALU,
    )
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane)
    assert blad.value.kod == "pcc.zmiana_nie_dotyczy_formy"
    assert blad.value.pole == "rodzaj_zmiany"


# Przykład 10 z planu, zmiana cywilna 005: używanie bez czasu.
def test_przyklad_10_zmiana_spolki_cywilnej_brak_czasu_uzywania() -> None:
    dane = _zmiana(
        SPOLKA_CYWILNA,
        wartosc=Decimal("50000.00"),
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
    )
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane)
    assert blad.value.kod == "pcc.brak_czasu_uzywania"
    assert blad.value.pole == "czas_uzywania"


# Przykład 11 z planu, zmiana cywilna 006: używanie na czas nieokreślony w miarę wykonywania.
def test_przyklad_11_zmiana_spolki_cywilnej_uzywanie_w_miare_odmowa() -> None:
    dane = _zmiana(
        SPOLKA_CYWILNA,
        wartosc=Decimal("50000.00"),
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.UZYWANIE_NIEODPLATNE,
        czas_uzywania=CzasUzywania.NIEOKRESLONY_W_MIARE,
    )
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_CYWILNA, dane)
    assert blad.value.kod == "pcc.uzywanie_w_miare"
    assert blad.value.pole == "czas_uzywania"


# Przykład 1 z planu (zmiana spółki z o.o.): podwyższenie 10 000 zł w S24, opłaty 0, część 0 daje 50 zł.
def test_przyklad_3_zmiana_spolki_zoo_podwyzszenie_s24() -> None:
    dane = _zmiana(
        SPOLKA_ZOO,
        wartosc=Decimal("10000.00"),
        forma_umowy=FormaUmowy.S24,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.PODWYZSZENIE_KAPITALU,
        czesc_zwolniona=Decimal("0.00"),
    )
    _sprawdz(_licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_ZOO, dane), "10000", "50", TERMIN_14_DNI, "spółka")


# Przykład 4 z planu: to samo aktem, opłaty 500 zł: 9500 zł, 47,50 zł, czyli 48 zł, płaci notariusz bez terminu.
def test_przyklad_4_zmiana_spolki_zoo_akt_notarialny_z_oplatami() -> None:
    dane = _zmiana(
        SPOLKA_ZOO,
        wartosc=Decimal("10000.00"),
        forma_umowy=FormaUmowy.AKT_NOTARIALNY,
        oplaty=Decimal("500.00"),
        rodzaj_zmiany=RodzajZmiany.PODWYZSZENIE_KAPITALU,
        czesc_zwolniona=Decimal("0.00"),
    )
    _sprawdz(_licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_ZOO, dane), "9500", "48", None, "notariusz")


# Przykład 5 z planu: podwyższenie 10 000 zł, część zwolniona 4000 zł: 6000 zł, 30 zł.
def test_przyklad_5_zmiana_spolki_zoo_czesc_zwolniona() -> None:
    dane = _zmiana(
        SPOLKA_ZOO,
        wartosc=Decimal("10000.00"),
        forma_umowy=FormaUmowy.S24,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.PODWYZSZENIE_KAPITALU,
        czesc_zwolniona=Decimal("4000.00"),
    )
    _sprawdz(_licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_ZOO, dane), "6000", "30", TERMIN_14_DNI, "spółka")


# Przykład 6 z planu: dopłata 10 000 zł, pisemnie, opłaty 0 daje 50 zł.
def test_przyklad_6_zmiana_spolki_zoo_doplata_pisemnie() -> None:
    dane = _zmiana(
        SPOLKA_ZOO,
        wartosc=Decimal("10000.00"),
        forma_umowy=FormaUmowy.PISEMNA,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.DOPLATA,
    )
    _sprawdz(_licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_ZOO, dane), "10000", "50", TERMIN_14_DNI, "spółka")


# Przykład 12 z planu (zoo 005): zmiana bez rodzaju.
def test_przyklad_12_zmiana_spolki_zoo_brak_rodzaju_zmiany() -> None:
    dane = _zmiana(SPOLKA_ZOO, wartosc=Decimal("10000.00"), forma_umowy=FormaUmowy.S24, oplaty=Decimal("0.00"))
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_ZOO, dane)
    assert blad.value.kod == "pcc.brak_rodzaju_zmiany"
    assert blad.value.pole == "rodzaj_zmiany"


# Przykład 13 z planu (zoo 006): podwyższenie bez odpowiedzi o części zwolnionej.
def test_przyklad_13_zmiana_spolki_zoo_brak_czesci_zwolnionej() -> None:
    dane = _zmiana(
        SPOLKA_ZOO,
        wartosc=Decimal("10000.00"),
        forma_umowy=FormaUmowy.S24,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.PODWYZSZENIE_KAPITALU,
    )
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_ZOO, dane)
    assert blad.value.kod == "pcc.brak_czesci_zwolnionej"
    assert blad.value.pole == "czesc_zwolniona"


# Przykład 14 z planu (zoo 007): część zwolniona 4000 i opłaty 6500 są większe niż wartość 10 000 zł.
def test_przyklad_14_zmiana_spolki_zoo_odliczenia_wieksze() -> None:
    dane = _zmiana(
        SPOLKA_ZOO,
        wartosc=Decimal("10000.00"),
        forma_umowy=FormaUmowy.S24,
        oplaty=Decimal("6500.00"),
        rodzaj_zmiany=RodzajZmiany.PODWYZSZENIE_KAPITALU,
        czesc_zwolniona=Decimal("4000.00"),
    )
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_ZOO, dane)
    assert blad.value.kod == "pcc.odliczenia_wieksze_niz_wartosc"
    assert blad.value.pole == "oplaty"


# Przykład 15 z planu (zoo 008): podwyższenie w formie pisemnej, a umowa go nie przewiduje, więc program przyjmuje tylko S24 albo akt.
def test_przyklad_15_zmiana_spolki_zoo_forma_pisemna_za_malo() -> None:
    dane = _zmiana(
        SPOLKA_ZOO,
        wartosc=Decimal("10000.00"),
        forma_umowy=FormaUmowy.PISEMNA,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.PODWYZSZENIE_KAPITALU,
        czesc_zwolniona=Decimal("0.00"),
        przewidziane_w_umowie=False,
    )
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_ZOO, dane)
    assert blad.value.kod == "pcc.forma_pisemna_za_malo"
    assert blad.value.pole == "forma_umowy"


# Podwyższenie w formie pisemnej, które dotychczasowa umowa przewiduje, liczy się jak S24 (art. 257 § 3 KSH).
def test_zmiana_spolki_zoo_podwyzszenie_pisemne_przewidziane_liczy_sie_jak_s24() -> None:
    dane = _zmiana(
        SPOLKA_ZOO,
        wartosc=Decimal("10000.00"),
        forma_umowy=FormaUmowy.PISEMNA,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.PODWYZSZENIE_KAPITALU,
        czesc_zwolniona=Decimal("0.00"),
        przewidziane_w_umowie=True,
    )
    _sprawdz(_licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_ZOO, dane), "10000", "50", TERMIN_14_DNI, "spółka")


# Bez odpowiedzi, czy umowa przewiduje podwyższenie, program nie liczy podwyższenia w formie pisemnej.
def test_zmiana_spolki_zoo_podwyzszenie_pisemne_bez_odpowiedzi_o_przewidzenie() -> None:
    dane = _zmiana(
        SPOLKA_ZOO,
        wartosc=Decimal("10000.00"),
        forma_umowy=FormaUmowy.PISEMNA,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.PODWYZSZENIE_KAPITALU,
        czesc_zwolniona=Decimal("0.00"),
    )
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, SPOLKA_ZOO, dane)
    assert blad.value.kod == "pcc.brak_przewidzenia_w_umowie"
    assert blad.value.pole == "przewidziane_w_umowie"


# JDG nie zawiera umowy spółki, więc zmiana kończy się brakiem z tabeli, a nie liczeniem.
def test_zmiana_jdg_dostaje_brak_z_planu() -> None:
    dane = _zmiana(
        JDG,
        wartosc=Decimal("10000.00"),
        forma_umowy=FormaUmowy.PISEMNA,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.DOPLATA,
    )
    with pytest.raises(Odmowa) as blad:
        _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, JDG, dane)
    assert blad.value.kod == "pcc.umowa_spolki_jdg"


def test_zmiana_spolki_cywilnej_i_zoo_licza_wszystkie_zestawy_spolek() -> None:
    dla_spolek = [c for c in DOPUSZCZALNE if c.forma in (Forma.SPOLKA_CYWILNA, Forma.SPOLKA_ZOO)]
    # Spółka cywilna to 3 księgi razy 2 statusy VAT, spółka z o.o. to 2 razy 2.
    assert len(dla_spolek) == 10
    for cechy in dla_spolek:
        dane = _zmiana(
            cechy,
            wartosc=Decimal("10000.00"),
            forma_umowy=FormaUmowy.PISEMNA,
            oplaty=Decimal("0.00"),
            rodzaj_zmiany=RodzajZmiany.DOPLATA,
        )
        assert _licz(Rodzaj.ZMIANA_UMOWY_SPOLKI, cechy, dane).kwota("podatek").wartosc == Decimal("50")
