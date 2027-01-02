"""Złe długi w PIT: warunki pozycji, kwota ulgi w roku i odmowy. Oczekiwane wartości liczone ręcznie z art. 26i."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_zle_dlugi import DanePozycjiDlugu, DaneWarunkow, Strona
from eliczydlo.moduly.pit.podstawy import PIT_26I_1, PIT_26I_11, PIT_26I_14, PIT_26I_17, PIT_26I_21
from eliczydlo.moduly.pit.reguly_zle_dlugi import ZLY_DLUG_POZYCJA, ZLY_DLUG_WARUNKI
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, DOPUSZCZALNE_WSPOLNIKA, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

# Rachunki liczone na koniec 2026 roku, kiedy reguła działa w pełnym zakresie.
DZIEN = date(2026, 12, 31)


def _cechy(forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie) -> Cechy:
    return Cechy(forma=forma, ksiega=ksiega, opodatkowanie=opodatkowanie, vat=StatusVat.CZYNNY)


JDG_KPIR_SKALA = _cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA)

# Faktura wierzyciela z 15.01.2026 w całości nieuregulowana. Termin wypada w 2026 r., dwa lata są spełnione.
BAZA = DaneWarunkow(
    strona=Strona.WIERZYCIEL,
    wartosc_w_ksiedze=Decimal("10000"),
    brutto=Decimal("10000"),
    nieuregulowane=Decimal("10000"),
    udzial_licznik=1,
    udzial_mianownik=1,
    termin_zaplaty=date(2026, 1, 15),
    data_faktury=date(2025, 11, 20),
    data_umowy=None,
    dzien_badania=date(2026, 12, 31),
    transakcja_handlowa=True,
    powiazany=False,
    dluznik_w_postepowaniu=False,
    opodatkowane_w_polsce=True,
    w_kosztach_inaczej=False,
    metoda_kasowa=False,
    przychod_kasowy_ustalony=None,
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _warunki(przepisy: Przepisy, d: DaneWarunkow, cechy: Cechy = JDG_KPIR_SKALA) -> Obliczenie:
    return policz(ZLY_DLUG_WARUNKI, d, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)


def _pozycja(przepisy: Przepisy, d: DanePozycjiDlugu) -> Obliczenie:
    return policz(ZLY_DLUG_POZYCJA, d, cechy=JDG_KPIR_SKALA, na_dzien=DZIEN, przepisy=przepisy)


# Dzień prawa to 90. dzień od terminu. Liczymy ręcznie: 15.01 plus 90 dni to 15.04, a 1.03 plus 90 dni to 30.05.
@pytest.mark.parametrize(
    ("termin", "dzien_prawa"),
    [(date(2026, 1, 15), date(2026, 4, 15)), (date(2026, 3, 1), date(2026, 5, 30))],
)
def test_dzien_prawa_to_90_dzien_od_terminu(przepisy: Przepisy, termin: date, dzien_prawa: date) -> None:
    wynik = _warunki(przepisy, replace(BAZA, termin_zaplaty=termin))
    assert wynik.ustalenie("dzien_prawa").wartosc == dzien_prawa


# Przy metodzie kasowej wierzyciela dzień prawa to dzień ustalenia przychodu, a nie 90. dzień od terminu (ust. 21).
def test_metoda_kasowa_wierzyciela_ma_dzien_ustalenia_przychodu(przepisy: Przepisy) -> None:
    wynik = _warunki(
        przepisy,
        replace(BAZA, metoda_kasowa=True, przychod_kasowy_ustalony=date(2026, 5, 10), dzien_badania=date(2029, 1, 1)),
    )
    assert wynik.ustalenie("dzien_prawa").wartosc == date(2026, 5, 10)
    assert wynik.kwota("czesc_dlugu").wartosc == Decimal("10000")


# Przy ustalonym przychodzie kasowym dwuletni warunek nie obowiązuje, więc badanie po dwóch latach nie zeruje ulgi.
def test_metoda_kasowa_pomija_dwa_lata(przepisy: Przepisy) -> None:
    wynik = _warunki(
        przepisy,
        replace(BAZA, metoda_kasowa=True, przychod_kasowy_ustalony=date(2026, 5, 10), dzien_badania=date(2029, 1, 1)),
    )
    assert wynik.ustalenie("spelnione").wartosc is True


# Faktura z 2024 r., 90 dni mija w 2026 r. Badanie 31.12.2026 daje 10 000 zł, a badanie 30.04.2027 daje 0 zł.
@pytest.mark.parametrize(
    ("dzien_badania", "kwota", "powod"),
    [(date(2026, 12, 31), Decimal("10000"), None), (date(2027, 4, 30), Decimal("0"), "dwa_lata")],
)
def test_przypadek_niejasny_dzien_badania_dwa_lata(
    przepisy: Przepisy, dzien_badania: date, kwota: Decimal, powod: str | None
) -> None:
    wynik = _warunki(
        przepisy,
        replace(BAZA, data_faktury=date(2024, 6, 10), termin_zaplaty=date(2026, 1, 20), dzien_badania=dzien_badania),
    )
    assert wynik.kwota("czesc_dlugu").wartosc == kwota
    if powod is not None:
        assert wynik.ustalenie("powod").wartosc == powod


# Dwa lata liczą się od późniejszej z faktury i umowy. Sama faktura z 2024 r. już nie wystarcza przy badaniu w 2027 r.
def test_dwa_lata_bierze_pozniejsza_z_faktury_i_umowy(przepisy: Przepisy) -> None:
    dane = replace(BAZA, data_faktury=date(2024, 6, 10), termin_zaplaty=date(2026, 1, 20), dzien_badania=date(2027, 12, 31))
    sama_faktura = _warunki(przepisy, dane)
    z_umowa = _warunki(przepisy, replace(dane, data_umowy=date(2025, 3, 1)))
    assert sama_faktura.kwota("czesc_dlugu").wartosc == Decimal("0")
    assert z_umowa.kwota("czesc_dlugu").wartosc == Decimal("10000")


def test_brak_obu_dat_odmawia_kodem_brak_daty(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _warunki(przepisy, replace(BAZA, data_faktury=None, data_umowy=None))
    assert blad.value.kod == "pit.zly_dlug_brak_daty"
    assert blad.value.pole == "data_faktury"


# Brak odpowiedzi w którymkolwiek z czterech pytań to odmowa, a nie „nie”, bo od niej zależy prawo.
@pytest.mark.parametrize(
    "pole",
    ["transakcja_handlowa", "powiazany", "dluznik_w_postepowaniu", "opodatkowane_w_polsce"],
)
def test_brak_odpowiedzi_odmawia_z_nazwa_pola(przepisy: Przepisy, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _warunki(przepisy, replace(BAZA, **{pole: None}))
    assert blad.value.kod == "pit.zly_dlug_brak_odpowiedzi"
    assert blad.value.pole == pole


# Kwota nieuregulowana musi mieścić się od zera do wartości faktury brutto.
@pytest.mark.parametrize("nieuregulowane", [Decimal("-1"), Decimal("10001")])
def test_kwota_nieuregulowana_poza_zakresem_odmawia(przepisy: Przepisy, nieuregulowane: Decimal) -> None:
    with pytest.raises(Odmowa) as blad:
        _warunki(przepisy, replace(BAZA, nieuregulowane=nieuregulowane))
    assert blad.value.kod == "pit.zly_dlug_bledna_kwota"
    assert blad.value.pole == "nieuregulowane"


# Każdy powód braku prawa daje zero i nazwę powodu. Liczymy każdy z osobna, bo każdy sam wyklucza ulgę.
@pytest.mark.parametrize(
    ("strona", "zmiana", "powod"),
    [
        (Strona.WIERZYCIEL, {"powiazany": True}, "powiazany"),
        (Strona.WIERZYCIEL, {"transakcja_handlowa": False}, "nie_handlowa"),
        (Strona.WIERZYCIEL, {"dluznik_w_postepowaniu": True}, "dluznik_w_postepowaniu"),
        (Strona.WIERZYCIEL, {"opodatkowane_w_polsce": False}, "poza_polska"),
        (Strona.WIERZYCIEL, {"w_kosztach_inaczej": True}, "w_kosztach_inaczej"),
        (Strona.WIERZYCIEL, {"metoda_kasowa": True}, "metoda_kasowa"),
        (
            Strona.DLUZNIK,
            {"metoda_kasowa": True, "przychod_kasowy_ustalony": date(2026, 5, 10)},
            "metoda_kasowa",
        ),
    ],
)
def test_powod_braku_prawa_daje_zero(przepisy: Przepisy, strona: Strona, zmiana: dict[str, object], powod: str) -> None:
    wynik = _warunki(przepisy, replace(BAZA, strona=strona, **zmiana))
    assert wynik.kwota("czesc_dlugu").wartosc == Decimal("0")
    assert wynik.ustalenie("powod").wartosc == powod


# Przy zaliczeniu do kosztów dłużnik nie ma tego warunku, bo dotyczy tylko wierzyciela (ust. 13).
def test_w_kosztach_inaczej_nie_dotyczy_dluznika(przepisy: Przepisy) -> None:
    wynik = _warunki(przepisy, replace(BAZA, strona=Strona.DLUZNIK, w_kosztach_inaczej=True))
    assert wynik.kwota("czesc_dlugu").wartosc == Decimal("10000")


# Wierzyciel ma prawo do zmniejszenia podstawy, a dłużnik obowiązek jej zwiększenia: nazwa warunku zależy od strony.
def test_wierzyciel_ma_prawo_do_zmniejszenia_podstawy(przepisy: Przepisy) -> None:
    spelnione = _warunki(przepisy, BAZA).ustalenie("spelnione")
    assert spelnione.nazwa == "Prawo do zmniejszenia podstawy"
    assert spelnione.wartosc is True


def test_dluznik_ma_obowiazek_zwiekszenia_podstawy(przepisy: Przepisy) -> None:
    spelnione = _warunki(przepisy, replace(BAZA, strona=Strona.DLUZNIK)).ustalenie("spelnione")
    assert spelnione.nazwa == "Obowiązek zwiększenia podstawy"
    assert spelnione.wartosc is True


# Część długu to wartość w księdze razy nieuregulowane ÷ brutto razy udział, zaokrąglone do groszy od połowy.
@pytest.mark.parametrize(
    ("wartosc", "nieuregulowane", "brutto", "licznik", "mianownik", "oczekiwana"),
    [
        (Decimal("1000"), Decimal("1000"), Decimal("1000"), 1, 2, Decimal("500.00")),
        (Decimal("1000"), Decimal("1000"), Decimal("1000"), 1, 3, Decimal("333.33")),
        (Decimal("0.05"), Decimal("1"), Decimal("2"), 1, 1, Decimal("0.03")),
    ],
)
def test_czesc_dlugu_z_udzialem_i_zaokragleniem(
    przepisy: Przepisy,
    wartosc: Decimal,
    nieuregulowane: Decimal,
    brutto: Decimal,
    licznik: int,
    mianownik: int,
    oczekiwana: Decimal,
) -> None:
    dane = replace(
        BAZA,
        wartosc_w_ksiedze=wartosc,
        nieuregulowane=nieuregulowane,
        brutto=brutto,
        udzial_licznik=licznik,
        udzial_mianownik=mianownik,
    )
    assert _warunki(przepisy, dane).kwota("czesc_dlugu").wartosc == oczekiwana


# Pozycja w roku: prawo z 15.01.2026 przypada na rok 2026, więc ulga to pełna część długu.
def test_pozycja_w_roku_daje_czesc_dlugu(przepisy: Przepisy) -> None:
    wynik = _pozycja(przepisy, DanePozycjiDlugu(warunki=BAZA, dzien_zeznania=date(2027, 4, 30), ostatni_rok_formy=False))
    assert wynik.kwota("kwota_ulgi").wartosc == Decimal("10000")


# Prawo z 1.10.2025 wypada 30.12.2025, więc przypada na rok wcześniejszy i w 2026 r. daje zero.
def test_pozycja_prawo_z_roku_wczesniejszego_daje_zero(przepisy: Przepisy) -> None:
    dane = replace(BAZA, termin_zaplaty=date(2025, 10, 1), data_faktury=date(2025, 9, 1))
    wynik = _pozycja(przepisy, DanePozycjiDlugu(warunki=dane, dzien_zeznania=date(2027, 4, 30), ostatni_rok_formy=False))
    assert wynik.kwota("kwota_ulgi").wartosc == Decimal("0")
    assert wynik.ustalenie("powod").wartosc == "wczesniejszy_rok"


# Prawo z 15.11.2026 wypada 13.02.2027, więc przypada na rok następny. Bez roku formy to zero.
@pytest.mark.parametrize(
    ("ostatni_rok_formy", "kwota"),
    [(False, Decimal("0")), (True, Decimal("10000"))],
)
def test_pozycja_prawo_z_roku_pozniejszego_i_ostatni_rok_formy(
    przepisy: Przepisy, ostatni_rok_formy: bool, kwota: Decimal
) -> None:
    dane = replace(BAZA, termin_zaplaty=date(2026, 11, 15), data_faktury=date(2026, 10, 1))
    wynik = _pozycja(
        przepisy,
        DanePozycjiDlugu(warunki=dane, dzien_zeznania=date(2027, 4, 30), ostatni_rok_formy=ostatni_rok_formy),
    )
    assert wynik.kwota("kwota_ulgi").wartosc == kwota


# Ostatni rok formy, termin 31.01.2027: 90. dzień to 1.05.2027, czyli po zeznaniu z 30.04.2027. Ulgi w nim nie ma,
# a powód to po_zeznaniu z opisem, że trzeba poprawić zeznanie.
@pytest.mark.parametrize("strona", [Strona.WIERZYCIEL, Strona.DLUZNIK])
def test_ostatni_rok_formy_90_dzien_po_zeznaniu_daje_zero(przepisy: Przepisy, strona: Strona) -> None:
    dane = replace(BAZA, strona=strona, termin_zaplaty=date(2027, 1, 31), data_faktury=date(2026, 12, 1))
    wynik = _pozycja(
        przepisy,
        DanePozycjiDlugu(warunki=dane, dzien_zeznania=date(2027, 4, 30), ostatni_rok_formy=True),
    )
    assert wynik.kwota("kwota_ulgi").wartosc == Decimal("0")
    assert wynik.ustalenie("powod").wartosc == "po_zeznaniu"
    assert wynik.ustalenie("powod").opis == "W dniu zeznania nie minęło 90 dni. Gdy miną, popraw to zeznanie."


# Korekta z 4.05.2027 jest już po 90. dniu, więc u dłużnika zwiększenie 10 000 zł wchodzi do tego roku.
def test_ostatni_rok_formy_korekta_po_90_dniu_daje_zwiekszenie(przepisy: Przepisy) -> None:
    dane = replace(BAZA, strona=Strona.DLUZNIK, termin_zaplaty=date(2027, 1, 31), data_faktury=date(2026, 12, 1))
    wynik = _pozycja(
        przepisy,
        DanePozycjiDlugu(warunki=dane, dzien_zeznania=date(2027, 5, 4), ostatni_rok_formy=True),
    )
    assert wynik.kwota("kwota_ulgi").wartosc == Decimal("10000")


# Ryczałt, spółka cywilna i spółka z o.o. nie liczą złego długu według tej reguły, tylko odmawiają z powodem.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        (_cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT), "pit.zle_dlugi_ryczalt"),
        (_cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW), "pit.licz_dla_wspolnika"),
        (_cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT), "pit.podatnik_nie_osoba"),
    ],
)
def test_formy_bez_skali_i_liniowego_odmawiaja(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _warunki(przepisy, BAZA, cechy=cechy)
    assert blad.value.kod == kod


# Każdy dopuszczalny zestaw cech firmy i wspólnika ma odpowiedź obu wyborów, a nie wyjątek.
@pytest.mark.parametrize("cechy", [*DOPUSZCZALNE, *DOPUSZCZALNE_WSPOLNIKA])
def test_wybor_warunkow_odpowiada_na_kazdy_dopuszczalny_zestaw(cechy: Cechy) -> None:
    assert ZLY_DLUG_WARUNKI.dostepnosc(cechy, DZIEN).stan in {Stan.LICZY, Stan.NIE_DOTYCZY}


@pytest.mark.parametrize("cechy", [*DOPUSZCZALNE, *DOPUSZCZALNE_WSPOLNIKA])
def test_wybor_pozycji_odpowiada_na_kazdy_dopuszczalny_zestaw(cechy: Cechy) -> None:
    assert ZLY_DLUG_POZYCJA.dostepnosc(cechy, DZIEN).stan in {Stan.LICZY, Stan.NIE_DOTYCZY}


# Porównania dnia prawa w śladzie pozycji niosą podstawę, która ten dzień ustaliła: 90 dni od terminu to ust. 11.
def test_pozycja_dzien_prawa_z_90_dni_cytuje_ust_11(przepisy: Przepisy) -> None:
    wynik = _pozycja(przepisy, DanePozycjiDlugu(warunki=BAZA, dzien_zeznania=date(2027, 4, 30), ostatni_rok_formy=False))
    assert wynik.ustalenie("uplynelo_od_poczatku_roku").przepisy == (PIT_26I_1, PIT_26I_11)
    assert wynik.ustalenie("uplynelo_do_granicy").przepisy == (PIT_26I_14, PIT_26I_11)


# Przy metodzie kasowej dzień prawa to dzień ustalenia przychodu, a jego podstawą jest ust. 21.
def test_pozycja_metoda_kasowa_cytuje_ust_21(przepisy: Przepisy) -> None:
    dane = replace(BAZA, metoda_kasowa=True, przychod_kasowy_ustalony=date(2026, 5, 10))
    wynik = _pozycja(przepisy, DanePozycjiDlugu(warunki=dane, dzien_zeznania=date(2027, 4, 30), ostatni_rok_formy=False))
    assert wynik.ustalenie("uplynelo_od_poczatku_roku").przepisy == (PIT_26I_1, PIT_26I_21)
    assert wynik.ustalenie("uplynelo_do_granicy").przepisy == (PIT_26I_14, PIT_26I_21)


# Kwota ulgi to część długu, więc przy częściowym uregulowaniu jej podstawą jest ust. 17.
def test_kwota_ulgi_pozycji_cytuje_ust_17(przepisy: Przepisy) -> None:
    wynik = _pozycja(przepisy, DanePozycjiDlugu(warunki=BAZA, dzien_zeznania=date(2027, 4, 30), ostatni_rok_formy=False))
    assert wynik.kwota("kwota_ulgi").wartosc == Decimal("10000")
    assert wynik.kwota("kwota_ulgi").przepisy == (PIT_26I_1, PIT_26I_17)
