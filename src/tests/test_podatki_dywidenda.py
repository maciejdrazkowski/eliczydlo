"""Dywidenda, zaliczka i odsetki od pożyczki wspólnika: reguły wpisu i podatek (bez bazy).

Wartości oczekiwane policzone ręcznie z przepisów:
- dywidenda 10 000 zł, PIT 19 %: 10 000 × 0,19 = 1 900,00 zł (art. 30a ust. 1 pkt 4);
- odsetki 1 234,56 zł, PIT 19 %: 1 234,56 × 0,19 = 234,5664 zł, zaokrąglone do 235 zł (art. 63 § 1 OP);
- zaliczka: najwyżej połowa podstawy (KSH art. 195 § 1), 10 000 zł podstawy daje najwyżej 5 000 zł;
- dzień dywidendy: w ciągu dwóch miesięcy od uchwały (KSH art. 193 § 3): 30.06.2027 + 2 mies. = 30.08.2027.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.ksiegi import art233
from eliczydlo.podatki import dywidenda as podatki_dywidenda
from eliczydlo.podatki import pcc
from eliczydlo.podatki import pit8ar
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz import model as terminarz_model

UCHWALA = date(2027, 6, 30)


def _wpis(**zmiany):
    dane = dict(
        rodzaj="dywidenda",
        rok_obrotowy=2026,
        poczatek_roku=date(2026, 1, 1),
        koniec_roku=date(2026, 12, 31),
        uchwala=UCHWALA,
        dzien_dywidendy=date(2027, 7, 1),
        podstawa_zaliczki_grosze=None,
        kwota_grosze=1_000_000,
        data_wyplaty=date(2027, 7, 15),
        zaliczki_roku_grosze=0,
    )
    dane.update(zmiany)
    return dane


def test_dywidenda_z_uchwaly_i_wyplaty_przechodzi_kontrole():
    assert podatki_dywidenda.sprawdz_wpis(**_wpis()) == date(2027, 7, 15)


def test_dywidenda_za_rok_ktory_trwa_odmawia_mimo_poprawnej_wyplaty():
    # Uchwała 30.06.2027 zapada w trwającym roku 2027, a nie po 31.12.2027 (KSH art. 231 § 1).
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_dywidenda.sprawdz_wpis(
            **_wpis(rok_obrotowy=2027, poczatek_roku=date(2027, 1, 1), koniec_roku=date(2027, 12, 31))
        )
    assert blad.value.kod == "dywidenda.uchwala_przed_koncem_roku"


def test_dywidenda_uchwalona_po_koncu_roku_obrotowego_przechodzi():
    # Rok 2026 zamyka się 31.12.2026, uchwała 30.06.2027 jest po tym dniu.
    assert podatki_dywidenda.sprawdz_wpis(**_wpis(rok_obrotowy=2026)) == date(2027, 7, 15)


def test_zaliczka_za_rok_ktory_trwa_przechodzi_do_polowy_podstawy():
    # Zaliczka 10 000 zł przy podstawie 20 000 zł: dokładnie połowa, dozwolona w trakcie roku (KSH art. 194, 195 § 1).
    wpis = _wpis(
        rodzaj="zaliczka", rok_obrotowy=2027, poczatek_roku=date(2027, 1, 1), koniec_roku=date(2027, 12, 31),
        dzien_dywidendy=None, podstawa_zaliczki_grosze=2_000_000,
    )
    assert podatki_dywidenda.sprawdz_wpis(**wpis) == date(2027, 7, 15)


def test_pit_od_dywidendy_10000_zl_to_1900_zl():
    stawka = rejestr_regul.wartosc(rejestr_regul.DYWIDENDA_PIT_STAWKA, date(2027, 7, 15))
    assert stawka == Decimal("0.19")
    assert pit8ar.wiersz_pit8ar(przychod=Decimal("10000"), stawka=stawka).podatek == Decimal("1900")


@pytest.mark.parametrize(
    ("przychod", "podatek"),
    [
        # Art. 63 § 1a Ordynacji podatkowej: podatek z pkt 1–3 zaokrąglany w górę do grosza.
        ("1234.56", "234.57"),  # 234,5664
        ("123.45", "23.46"),  # 23,4555
        ("2.00", "0.38"),  # 0,38 bez reszty
    ],
)
def test_pit_od_odsetek_zaokragla_w_gore_do_grosza(przychod, podatek):
    stawka = rejestr_regul.wartosc(rejestr_regul.ODSETKI_POZYCZKA_PIT_STAWKA, date(2027, 3, 10))
    assert stawka == Decimal("0.19")
    assert pit8ar.wiersz_pit8ar_grosze(przychod=Decimal(przychod), stawka=stawka).podatek == Decimal(podatek)
    assert pit8ar.podatek_wiersza_grosze(pit8ar.WIERSZ_ODSETEK, Decimal(przychod), stawka) == int(Decimal(podatek) * 100)


def test_wiersz_dywidendy_zaokragla_do_pelnych_zlotych():
    # Dywidenda (pkt 4) zostaje w złotych: 1 234,56 × 0,19 = 234,5664, czyli 235 zł (art. 63 § 1 OP).
    stawka = rejestr_regul.wartosc(rejestr_regul.DYWIDENDA_PIT_STAWKA, date(2027, 3, 10))
    assert pit8ar.podatek_wiersza_grosze(pit8ar.WIERSZ_DYWIDEND, Decimal("1234.56"), stawka) == 23500


@pytest.mark.parametrize(
    ("przychod", "podatek_grosze"),
    [
        # Podstawa najpierw do złotych (art. 63 § 1 OP): 1 002,50 zł to 1 003 zł, 1 003 × 0,19 = 190,57, czyli 191 zł.
        # Bez zaokrąglenia podstawy wyszłoby 1 002,50 × 0,19 = 190,475 → 190 zł (test czerwony przed poprawką).
        ("1002.50", 19100),
        # 1 002,63 zł to 1 003 zł, tak samo 191 zł (bez zaokrąglenia podstawy: 190,4997 → 190 zł).
        ("1002.63", 19100),
        # 1 002,49 zł to 1 002 zł, 1 002 × 0,19 = 190,38, czyli 190 zł.
        ("1002.49", 19000),
        # 1 234,56 zł to 1 235 zł, 1 235 × 0,19 = 234,65, czyli 235 zł.
        ("1234.56", 23500),
    ],
)
def test_wiersz_dywidendy_zaokragla_podstawe_do_zlotych_przed_stawka(przychod, podatek_grosze):
    stawka = rejestr_regul.wartosc(rejestr_regul.DYWIDENDA_PIT_STAWKA, date(2027, 3, 10))
    assert pit8ar.podatek_wiersza_grosze(pit8ar.WIERSZ_DYWIDEND, Decimal(przychod), stawka) == podatek_grosze


def test_termin_wplaty_to_20_dnia_nastepnego_miesiaca():
    # Wypłata 15.07.2027 (czwartek): wpłata do 20.08.2027 (piątek), bez przesunięcia.
    assert terminarz_model.termin_zryczaltowanego_podatku(date(2027, 7, 15)).data == date(2027, 8, 20)


def test_pit8ar_za_rok_wyplaty_do_konca_stycznia_nastepnego_roku():
    assert terminarz_model.pit8ar_roczny([2027])[0][0] == date(2028, 1, 31)


@pytest.mark.parametrize(
    ("dzien", "oczekiwany"),
    [
        (date(2027, 8, 31), date(2027, 10, 31)),
        (date(2027, 12, 31), date(2028, 2, 29)),
        (date(2027, 6, 30), date(2027, 8, 30)),
    ],
)
def test_dodaj_miesiace_obcina_do_ostatniego_dnia_miesiaca(dzien, oczekiwany):
    assert podatki_dywidenda.dodaj_miesiace(dzien, 2) == oczekiwany


def test_dzien_dywidendy_po_dwoch_miesiacach_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="dwóch miesięcy") as blad:
        podatki_dywidenda.sprawdz_wpis(**_wpis(dzien_dywidendy=date(2027, 8, 31)))
    assert blad.value.kod == "dywidenda.dzien"


def test_wyplata_przed_dniem_dywidendy_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="przed dniem dywidendy") as blad:
        podatki_dywidenda.sprawdz_wpis(**_wpis(data_wyplaty=date(2027, 6, 30)))
    assert blad.value.kod == "dywidenda.wyplata"


def test_bez_daty_wyplaty_odmawia_bez_zgadywania():
    with pytest.raises(NieprawidloweDaneError, match="Brak daty wypłaty") as blad:
        podatki_dywidenda.sprawdz_wpis(**_wpis(data_wyplaty=None))
    assert blad.value.kod == "dywidenda.brak_daty_wyplaty"


def test_dywidenda_bez_dnia_dywidendy_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="wymaga dnia dywidendy"):
        podatki_dywidenda.sprawdz_wpis(**_wpis(dzien_dywidendy=None))


def test_zaliczka_w_polowie_podstawy_przechodzi_a_powyzej_odmawia():
    zaliczka = dict(
        rodzaj="zaliczka",
        dzien_dywidendy=None,
        podstawa_zaliczki_grosze=1_000_000,
        data_wyplaty=date(2027, 7, 15),
    )
    podatki_dywidenda.sprawdz_wpis(**_wpis(kwota_grosze=500_000, **zaliczka))
    with pytest.raises(NieprawidloweDaneError, match="połowę podstawy") as blad:
        podatki_dywidenda.sprawdz_wpis(**_wpis(kwota_grosze=500_001, **zaliczka))
    assert blad.value.kod == "dywidenda.zaliczka_limit"


def test_zaliczki_wszystkich_wspolnikow_licza_sie_do_polowy_zysku():
    """Podstawa 10 000 zł, połowa 5 000 zł. Wcześniejsze zaliczki roku 4 999,99 zł (499 999 gr) plus
    0,01 zł dają 5 000 zł: przechodzi. Plus 0,02 zł dają 5 000,01 zł: odmowa."""
    zaliczka = dict(
        rodzaj="zaliczka",
        dzien_dywidendy=None,
        podstawa_zaliczki_grosze=1_000_000,
    )
    podatki_dywidenda.sprawdz_wpis(**_wpis(kwota_grosze=1, zaliczki_roku_grosze=499_999, **zaliczka))
    with pytest.raises(NieprawidloweDaneError, match="połowę podstawy") as blad:
        podatki_dywidenda.sprawdz_wpis(**_wpis(kwota_grosze=2, zaliczki_roku_grosze=499_999, **zaliczka))
    assert blad.value.kod == "dywidenda.zaliczka_limit"


def test_podstawa_dywidendy_zaokragla_sie_do_zlotych_przed_stawka():
    """1 002,63 zł: końcówka 63 gr to w górę do 1 003 zł (art. 63 § 1 OP). 1 002,40 zł to 1 002 zł."""
    assert podatki_dywidenda.podstawa_zlote(Decimal("1002.63")) == Decimal("1003")
    assert podatki_dywidenda.podstawa_zlote(Decimal("1002.40")) == Decimal("1002")
    assert podatki_dywidenda.podstawa_zlote(Decimal("1002.50")) == Decimal("1003")


def test_zaliczka_bez_podstawy_odmawia_i_z_dniem_dywidendy_tez():
    with pytest.raises(NieprawidloweDaneError, match="wymaga podstawy"):
        podatki_dywidenda.sprawdz_wpis(
            **_wpis(rodzaj="zaliczka", dzien_dywidendy=None, podstawa_zaliczki_grosze=None)
        )
    with pytest.raises(NieprawidloweDaneError, match="nie ma dnia dywidendy"):
        podatki_dywidenda.sprawdz_wpis(
            **_wpis(rodzaj="zaliczka", podstawa_zaliczki_grosze=1_000_000)
        )


def test_podstawa_zaliczki_przy_dywidendzie_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="tylko zaliczki"):
        podatki_dywidenda.sprawdz_wpis(**_wpis(podstawa_zaliczki_grosze=1_000_000))


def test_nieznany_rodzaj_i_zerowa_kwota_odmawiaja():
    with pytest.raises(NieprawidloweDaneError, match="nie jest dywidendą"):
        podatki_dywidenda.sprawdz_wpis(**_wpis(rodzaj="premia"))
    with pytest.raises(NieprawidloweDaneError, match="dodatnia"):
        podatki_dywidenda.sprawdz_wpis(**_wpis(kwota_grosze=0))


def test_art233_ostrzega_gdy_strata_przewyzsza_prog():
    # Kapitał 1000 zł, zapasowy 0: próg to połowa kapitału, 500 zł.
    kwargs = dict(kapital_zakladowy=Decimal("1000"), zapasowy_i_rezerwowe=Decimal("0"))
    assert art233.ostrzezenie(**kwargs, zysk_lub_strata=Decimal("-500")) is None
    tekst = art233.ostrzezenie(**kwargs, zysk_lub_strata=Decimal("-501"))
    assert tekst is not None and "KSH art. 233 § 1" in tekst


def test_art233_uwzglednia_kapital_zapasowy_w_progu():
    # Zapasowy 300 zł + połowa kapitału 500 zł = próg 800 zł; strata 800 zł jeszcze nie ostrzega.
    kwargs = dict(kapital_zakladowy=Decimal("1000"), zapasowy_i_rezerwowe=Decimal("300"))
    assert art233.ostrzezenie(**kwargs, zysk_lub_strata=Decimal("-800")) is None
    assert art233.ostrzezenie(**kwargs, zysk_lub_strata=Decimal("-800.01")) is not None


def test_art233_nie_ostrzega_przy_zysku():
    assert (
        art233.ostrzezenie(
            kapital_zakladowy=Decimal("1000"),
            zapasowy_i_rezerwowe=Decimal("0"),
            zysk_lub_strata=Decimal("10"),
        )
        is None
    )


def test_pozyczka_od_wspolnika_jest_zwolniona_z_pcc():
    rozstrzygniecie = pcc.rozstrzygnij_pozyczke_wspolnika(pcc.POZYCZKA_OD_WSPOLNIKA)
    assert rozstrzygniecie.zwolniona is True
    assert rozstrzygniecie.platnik is None
    assert "art. 9 pkt 10 lit. i" in rozstrzygniecie.komunikat


def test_pozyczka_dla_wspolnika_nie_daje_spolce_pozycji_pcc():
    rozstrzygniecie = pcc.rozstrzygnij_pozyczke_wspolnika(pcc.POZYCZKA_DLA_WSPOLNIKA, oprocentowana=False)
    assert rozstrzygniecie.zwolniona is False
    assert rozstrzygniecie.platnik == "wspólnik"
    assert "nie ma pozycji PCC" in rozstrzygniecie.komunikat


def test_oprocentowana_pozyczka_dla_wspolnika_zwalnia_z_pcc_powyzej_progu():
    # 100 000 zł = 10 000 000 gr. Art. 2 pkt 4 lit. b ustawy o PCC: zwolniona z VAT czynność nie podlega PCC.
    rozstrzygniecie = pcc.rozstrzygnij_pozyczke_wspolnika(
        pcc.POZYCZKA_DLA_WSPOLNIKA, wartosc_grosze=10_000_000, na_dzien=date(2027, 3, 10), oprocentowana=True
    )
    assert rozstrzygniecie.zwolniona is True
    assert rozstrzygniecie.platnik is None
    assert "art. 2 pkt 4 lit. b" in rozstrzygniecie.komunikat


def test_pozyczka_dla_wspolnika_bez_odpowiedzi_o_oprocentowaniu_nie_zgaduje():
    with pytest.raises(ValueError, match="wymaga wiedzy"):
        pcc.rozstrzygnij_pozyczke_wspolnika(pcc.POZYCZKA_DLA_WSPOLNIKA)


def test_nieznany_kierunek_pozyczki_odmawia():
    with pytest.raises(ValueError, match="nieznany kierunek"):
        pcc.rozstrzygnij_pozyczke_wspolnika("kto-wie")


# Okres 1.07.2026 do 30.06.2027 wpisany jako rok 2026 (pierwszy rok spółki). Koniec okresu to 30.06.2027, nie 31.12.2026.
_OKRES_PIERWSZY = dict(poczatek_roku=date(2026, 7, 1), koniec_roku=date(2027, 6, 30))


def test_uchwala_w_dniu_konca_okresu_odmawia_i_komunikat_podaje_okres():
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_dywidenda.sprawdz_wpis(
            **_wpis(
                **_OKRES_PIERWSZY, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 6, 30),
                data_wyplaty=date(2027, 6, 30),
            )
        )
    assert blad.value.kod == "dywidenda.uchwala_przed_koncem_roku"
    assert "Okres ksiąg za ten rok trwa od 01.07.2026 do 30.06.2027." in str(blad.value)


def test_uchwala_dzien_po_koncu_okresu_przechodzi():
    wpis = _wpis(
        **_OKRES_PIERWSZY, uchwala=date(2027, 7, 1), dzien_dywidendy=date(2027, 7, 1), data_wyplaty=date(2027, 7, 15),
    )
    assert podatki_dywidenda.sprawdz_wpis(**wpis) == date(2027, 7, 15)


def test_brak_ksiag_odmawia_z_przyjetym_koniecem_roku_31_12():
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_dywidenda.sprawdz_wpis(
            **_wpis(
                poczatek_roku=None, koniec_roku=date(2026, 12, 31), uchwala=date(2026, 12, 31),
                dzien_dywidendy=date(2026, 12, 31), data_wyplaty=date(2026, 12, 31),
            )
        )
    assert blad.value.kod == "dywidenda.uchwala_przed_koncem_roku"
    assert "Ksiąg za rok obrotowy 2026 nie ma, więc przyjęto koniec roku 31.12.2026." in str(blad.value)


def test_zaliczka_w_trakcie_okresu_przechodzi_mimo_uchwaly_przed_koncem():
    wpis = _wpis(
        rodzaj="zaliczka", **_OKRES_PIERWSZY, uchwala=date(2027, 3, 15), dzien_dywidendy=None,
        data_wyplaty=date(2027, 3, 15), kwota_grosze=1_000_000, podstawa_zaliczki_grosze=2_000_000,
    )
    assert podatki_dywidenda.sprawdz_wpis(**wpis) == date(2027, 3, 15)
