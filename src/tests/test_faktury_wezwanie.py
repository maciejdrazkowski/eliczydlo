"""Testy `faktury.wezwanie`: arytmetyka odsetek ustawowych za opóźnienie
w transakcjach handlowych, progi rekompensaty i treść dokumentu.

Liczby kontrolne są policzone ręcznie ze stawkami z rejestru reguł
(obwieszczenia w M.P.): 10000 zł * 13,75% * 10 dni / 365 = 37,67 zł,
10000 zł * 14% * 3 / 365 = 11,51 zł, 10000 zł * 13,75% * 2 / 365 =
7,53 zł. Granica półrocza (30.06 -> 01.07) musi rozdzielić
okresy, bo obwieszczenia ogłaszają stawki na pół roku."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.faktury import wezwanie
from eliczydlo.faktury.wezwanie import DaneWezwania


def test_odsetki_w_jednym_okresie_stawki():
    odsetki = wezwanie.odsetki_handlowe(
        Decimal("10000.00"), date(2026, 7, 10), date(2026, 7, 19)
    )

    assert odsetki.dni == 9
    assert len(odsetki.okresy) == 1
    okres = odsetki.okresy[0]
    assert (okres.od, okres.do, okres.dni) == (date(2026, 7, 11), date(2026, 7, 19), 9)
    assert okres.stopa == Decimal("0.1375")
    assert okres.kwota == Decimal("33.90")
    assert odsetki.suma == Decimal("33.90")


def test_odsetki_przez_granice_polrocznego_okresu_obwieszczenia():
    """Termin 28.06.2026 to niedziela, więc art. 115 KC przesuwa go na poniedziałek 29.06 i wymagalność
    wypada 30.06. Odsetki: 30.06 po stawce z I połowy 2026 (14%), 01-02.07 po stawce z II połowy (13,75%).
    Ręcznie: 10000 x 0,14 x 1 / 365 = 3,84 zł; 10000 x 0,1375 x 2 / 365 = 7,53 zł; razem 11,37 zł.
    Suma jest sumą części zaokrąglonych co do grosza w każdym okresie — tyle, co widzi dłużnik w tabeli dokumentu."""
    odsetki = wezwanie.odsetki_handlowe(
        Decimal("10000.00"), date(2026, 6, 28), date(2026, 7, 2)
    )

    assert wezwanie.wymagalnosc(date(2026, 6, 28)) == date(2026, 6, 30)
    assert [(o.od, o.do, o.dni, o.stopa, o.kwota) for o in odsetki.okresy] == [
        (date(2026, 6, 30), date(2026, 6, 30), 1, Decimal("0.14"), Decimal("3.84")),
        (date(2026, 7, 1), date(2026, 7, 2), 2, Decimal("0.1375"), Decimal("7.53")),
    ]
    assert odsetki.dni == 3
    assert odsetki.suma == Decimal("11.37")


def test_odsetki_w_roku_przestepnym_dziela_przez_366_dni():
    """2024 jest przestępny, więc dzielnik to 366 (`dzielnik_roku`), a 2025 ma 365. Termin 30.12.2024
    (poniedziałek, dzień roboczy) daje wymagalność 31.12.2024; naliczenie do 02.01.2025 przechodzi przez
    granicę roku. Stawka 15,75% z rejestru: M.P. 2024 poz. 546 dla II połowy 2024, M.P. 2024 poz. 1106 dla I połowy 2025.
    Ręcznie: 10000 x 0,1575 x 1 / 366 = 4,30 zł (31.12.2024); 10000 x 0,1575 x 2 / 365 = 8,63 zł (01-02.01.2025);
    razem 12,93 zł. Gdyby dzielnik był stały 365, pierwszy dzień dałby 4,32 zł i suma 12,95 zł, więc test pada."""
    odsetki = wezwanie.odsetki_handlowe(
        Decimal("10000.00"), date(2024, 12, 30), date(2025, 1, 2)
    )

    assert [(o.od, o.do, o.dni, o.stopa, o.kwota) for o in odsetki.okresy] == [
        (date(2024, 12, 31), date(2024, 12, 31), 1, Decimal("0.1575"), Decimal("4.30")),
        (date(2025, 1, 1), date(2025, 1, 2), 2, Decimal("0.1575"), Decimal("8.63")),
    ]
    assert odsetki.dni == 3
    assert odsetki.suma == Decimal("12.93")


def test_odsetki_przez_granice_roku_2026_2027_stawka_z_m_p_2026_1231():
    """Termin 29.12.2026, wymagalność 30.12.2026, naliczenie 02.01.2027. Dwa dni
    w 2026 (30 i 31.12) i dwa dni w 2027 (01 i 02.01) po 13,75% (M.P. 2026 poz. 1231,
    pkt 2, od 1.01.2027 do 30.06.2027); ta sama stawka po obu stronach granicy.
    Ręcznie: 36500 x 0,1375 x 2 / 365 = 27,50 zł na okres, razem 55,00 zł."""
    odsetki = wezwanie.odsetki_handlowe(
        Decimal("36500.00"), date(2026, 12, 29), date(2027, 1, 2)
    )

    assert [(o.od, o.do, o.dni, o.stopa, o.kwota) for o in odsetki.okresy] == [
        (date(2026, 12, 30), date(2026, 12, 31), 2, Decimal("0.1375"), Decimal("27.50")),
        (date(2027, 1, 1), date(2027, 1, 2), 2, Decimal("0.1375"), Decimal("27.50")),
    ]
    assert odsetki.dni == 4
    assert odsetki.suma == Decimal("55.00")


def test_odsetki_po_30_06_2027_odmawiaja_bez_nastepnego_obwieszczenia():
    """Obwieszczenie M.P. 2026 poz. 1231 kończy się 30.06.2027. Naliczenie na
    1.07.2027 nie ma stawki w rejestrze, więc wezwanie dostaje odmowę z tą datą."""
    with pytest.raises(PodatkiError, match="2027-07-01"):
        wezwanie.odsetki_handlowe(
            Decimal("36500.00"), date(2027, 6, 28), date(2027, 7, 1)
        )


def test_odsetki_sa_wlacznosciowe_z_obu_stron():
    """Art. 7 ust. 1 mówi „od dnia wymagalności do dnia zapłaty". Wymagalność
    to dzień po terminie płatności (termin 10.07, pierwszy dzień odsetek
    11.07), a dzień naliczenia wlicza się: naliczenie 11.07 to jeden dzień."""
    odsetki = wezwanie.odsetki_handlowe(
        Decimal("36500.00"), date(2026, 7, 10), date(2026, 7, 11)
    )

    assert odsetki.dni == 1
    assert odsetki.suma == Decimal("13.75")


def test_odsetki_poza_obwieszczonymi_okresami_odmawiaja():
    """Dzień poza zakodowanymi oknami obwieszczeń to odmowa z wskazaniem dnia,
    nigdy stawka z pamięci. Data daleka, bo obwieszczenia na kolejne półrocze
    będą dopisywane do rejestru i test nie może się wtedy zaczerwienić."""
    with pytest.raises(PodatkiError, match="2099-01-01"):
        wezwanie.odsetki_handlowe(
            Decimal("1000.00"), date(2098, 12, 31), date(2099, 2, 1)
        )


@pytest.mark.parametrize("na_dzien", [date(2026, 7, 9), date(2026, 7, 10)])
def test_odsetki_przed_dniem_wymagalnosci_odmawiaja(na_dzien: date):
    """Termin 10.07 to ostatni dzień, w którym płatność jest w terminie:
    naliczenie w dniu terminu albo wcześniej nie ma żadnego dnia odsetek."""
    with pytest.raises(ValueError, match="przed dniem wymagalności"):
        wezwanie.odsetki_handlowe(Decimal("1000.00"), date(2026, 7, 10), na_dzien)


@pytest.mark.parametrize(
    ("brutto", "euro"),
    [
        (Decimal("4999.99"), Decimal("40")),
        (Decimal("5000.00"), Decimal("40")),
        (Decimal("5000.01"), Decimal("70")),
        (Decimal("49999.99"), Decimal("70")),
        (Decimal("50000.00"), Decimal("100")),
        (Decimal("100000.00"), Decimal("100")),
    ],
)
def test_progi_rekompensaty_ida_po_wartosci_swadczenia(brutto: Decimal, euro: Decimal):
    """Art. 10 ust. 1: 40 euro, gdy wartość świadczenia nie przekracza 5 000 zł;
    70 euro, gdy jest wyższa niż 5 000 zł i niższa niż 50 000 zł; 100 euro, gdy
    jest równa lub wyższa od 50 000 zł. Progi liczą BRUTTO zaległości, nie
    kwotę odsetek."""
    policzone, _ = wezwanie.rekompensata_euro(brutto)
    assert policzone == euro


def test_przeliczenie_rekompensaty_zl_zaokragla_co_do_grosza():
    assert wezwanie.rekompensata_zl(Decimal("40"), Decimal("4.32")) == Decimal("172.80")
    assert wezwanie.rekompensata_zl(Decimal("40"), Decimal("4.3207")) == Decimal("172.83")


def test_polowa_grosza_zaokragla_w_gore_nie_do_parzystej():
    """Połówka grosza: żaden test nie trafiał dokładnie w nią, więc zamiana
    ROUND_HALF_UP na ROUND_HALF_EVEN przechodziła. 70 euro × 4,3215 = 302,505: HALF_UP daje
    302,51, HALF_EVEN dałby 302,50."""
    assert wezwanie.rekompensata_zl(Decimal("70"), Decimal("4.3215")) == Decimal("302.51")


def test_termin_w_sobote_przesuwa_wymagalnosc_na_poniedzialek_plus_jeden():
    """Art. 115 KC: termin 30.05.2026 (sobota) upływa w poniedziałek 1.06, więc opóźnienie zaczyna się 2.06.
    Odsetki, bramka „przed terminem” i kurs liczą się od tej samej daty, nie od surowego terminu."""
    assert wezwanie.wymagalnosc(date(2026, 5, 30)) == date(2026, 6, 2)
    assert wezwanie.wymagalnosc(date(2026, 5, 29)) == date(2026, 5, 30)


def test_termin_w_swieto_przesuwa_wymagalnosc_za_weekend():
    # 1.05.2026 to piątek, dzień ustawowo wolny od pracy. Termin upływa w poniedziałek 4.05 (pierwszy dzień
    # roboczy po nim), więc opóźnienie zaczyna się we wtorek 5.05.
    assert wezwanie.wymagalnosc(date(2026, 5, 1)) == date(2026, 5, 5)


def test_odsetki_od_sobotniego_terminu_nie_zaczynaja_sie_dzien_wczesniej():
    # Bez przesunięcia wymagalność to 31.05, więc naliczenie 1.06 dawałoby dwa dni odsetek za dużo.
    with pytest.raises(ValueError, match="2026-06-02"):
        wezwanie.odsetki_handlowe(Decimal("1000.00"), date(2026, 5, 30), date(2026, 6, 1))


def test_kurs_wezwania_dla_sobotniego_terminu_z_maja_to_ostatni_dzien_roboczy_maja():
    # Wymagalność 2.06.2026 to czerwiec, więc kurs pochodzi z ostatniego dnia roboczego maja: 31.05 to niedziela,
    # 30.05 sobota, czyli 29.05 (piątek). Bez przesunięcia wybrano by kwiecień (30.04).
    assert wezwanie.dzien_kursu_wezwania(date(2026, 5, 30)) == date(2026, 5, 29)
    assert wezwanie.dzien_pobrania_kursu(date(2026, 5, 30)) == date(2026, 6, 1)


def test_dzien_pobrania_kursu_to_pierwszy_dzien_miesiaca_wymagalnosci():
    """Moduł kursów NBP bierze kurs z ostatniego dnia roboczego
    poprzedzającego podany dzień, więc 1. miesiąca wymagalności daje
    dokładnie kurs z art. 10 ust. 1a."""
    assert wezwanie.dzien_pobrania_kursu(date(2026, 3, 15)) == date(2026, 3, 1)
    assert wezwanie.dzien_pobrania_kursu(date(2026, 3, 1)) == date(2026, 3, 1)
    # Termin w ostatnim dniu miesiąca: wymagalność wpada w miesiąc następny.
    assert wezwanie.dzien_pobrania_kursu(date(2026, 2, 28)) == date(2026, 3, 1)
    assert wezwanie.dzien_pobrania_kursu(date(2026, 6, 30)) == date(2026, 7, 1)
    assert wezwanie.dzien_pobrania_kursu(date(2026, 6, 29)) == date(2026, 6, 1)


def test_dokument_zawiera_wyliczenie_rachunek_i_podstawe(tmp_path):
    odsetki = wezwanie.odsetki_handlowe(
        Decimal("10000.00"), date(2026, 7, 10), date(2026, 7, 19)
    )
    dane = DaneWezwania(
        wierzyciel_nazwa="Wierzyciel sp. z o.o.",
        wierzyciel_nip="1122003017",
        wierzyciel_adres="ul. Wierzyciela 1, 00-001 Testowo",
        dluznik_nazwa="Dłużnik S.A.",
        dluznik_nip="5260001246",
        dluznik_adres="ul. Dłużnika 2, 00-002 Testowo",
        numer_faktury="FV/2026/7/1",
        data_wystawienia=date(2026, 7, 1),
        termin_platnosci=date(2026, 7, 10),
        zaleglosc=Decimal("10000.00"),
        odsetki=odsetki,
        rekompensata=Decimal("171.85"),
        rekompensata_euro=Decimal("40"),
        rekompensata_prog="wartość świadczenia nie przekracza 5 000 zł",
        kurs=Decimal("4.2963"),
        kurs_tabela="124/A/NBP/2026",
        kurs_dzien=date(2026, 6, 30),
        termin_zaplaty=date(2026, 7, 26),
        data_wezwania=date(2026, 7, 19),
        miejsce="Testowo",
        rachunek="PL61109010140000071219812874",
        rachunek_bank="Bank Testowy",
    )
    cel = tmp_path / "wezwanie.pdf"

    wynik = wezwanie.zbuduj_pdf(dane, cel)

    assert wynik == cel
    assert cel.is_file()
    # W zależnościach programu nie ma czytnika PDF, więc treść dokumentu
    # sprawdza wyliczenie (`DaneWezwania.razem`, odsetki okresami), a sam
    # plik — nagłówek `%PDF-`, osadzoną czcionkę IBM Plex (polskie litery)
    # i powtarzalność zapisu (`invariant=1`, jak wydruk KPiR).
    tresc = cel.read_bytes()
    assert tresc.startswith(b"%PDF-")
    assert b"IBMPlexSans" in tresc
    assert dane.razem == Decimal("10205.75")

    drugi = tmp_path / "wezwanie-drugi.pdf"
    assert wezwanie.zbuduj_pdf(dane, drugi).read_bytes() == tresc


def test_dokument_bez_rekompensaty_sumuje_tylko_odsetki(tmp_path):
    odsetki = wezwanie.odsetki_handlowe(
        Decimal("5000.00"), date(2026, 7, 10), date(2026, 7, 19)
    )
    dane = DaneWezwania(
        wierzyciel_nazwa="Wierzyciel sp. z o.o.",
        wierzyciel_nip="1122003017",
        wierzyciel_adres="ul. Wierzyciela 1, 00-001 Testowo",
        dluznik_nazwa="Dłużnik S.A.",
        dluznik_nip="5260001246",
        dluznik_adres="ul. Dłużnika 2, 00-002 Testowo",
        numer_faktury="FV/2026/7/2",
        data_wystawienia=date(2026, 7, 1),
        termin_platnosci=date(2026, 7, 10),
        zaleglosc=Decimal("5000.00"),
        odsetki=odsetki,
        termin_zaplaty=date(2026, 7, 26),
        data_wezwania=date(2026, 7, 19),
        rachunek="PL61109010140000071219812874",
    )
    cel = tmp_path / "wezwanie-bez.pdf"
    wezwanie.zbuduj_pdf(dane, cel)

    assert cel.is_file()
    # 5000 * 13,75% * 9 / 365 = 16,9521 -> 16,95; razem 5 016,95.
    assert odsetki.suma == Decimal("16.95")
    assert dane.razem == Decimal("5016.95")


def test_rekompensata_w_tresci_pokazuje_kurs_tabele_i_dzien_publikacji():
    """Treść czytana z tych samych bloków, które idą do
    druku. Kurs NBP idzie z czterema miejscami, jak go ogłasza NBP, a nie
    zaokrąglony do grosza."""
    odsetki = wezwanie.odsetki_handlowe(
        Decimal("1000.00"), date(2026, 6, 29), date(2026, 7, 19)
    )
    dane = DaneWezwania(
        wierzyciel_nazwa="Wierzyciel sp. z o.o.",
        wierzyciel_nip="1122003017",
        wierzyciel_adres="ul. Wierzyciela 1, 00-001 Testowo",
        dluznik_nazwa="Dłużnik sp. z o.o.",
        dluznik_nip="1111111111",
        dluznik_adres="ul. Dłużnika 2, 00-002 Testowo",
        numer_faktury="FV/2026/7/1",
        data_wystawienia=date(2026, 6, 10),
        termin_platnosci=date(2026, 6, 29),
        zaleglosc=Decimal("1000.00"),
        odsetki=odsetki,
        rekompensata=Decimal("169.29"),
        rekompensata_euro=Decimal("40"),
        rekompensata_prog="wartość świadczenia nie przekracza 5 000 zł",
        kurs=Decimal("4.2322"),
        kurs_tabela="103/A/NBP/2026",
        kurs_dzien=date(2026, 5, 29),
        termin_zaplaty=date(2026, 7, 26),
        data_wezwania=date(2026, 7, 19),
        miejsce="Testowo",
        rachunek="PL61109010140000071219812874",
        rachunek_bank="Bank Testowy",
    )

    teksty = [b.tekst for b in wezwanie.bloki_wezwania(dane) if b.rodzaj == "akapit"]

    rekompensata = next(t for t in teksty if t.startswith("Rekompensata"))
    assert "4,2322" in rekompensata
    assert "103/A/NBP/2026" in rekompensata
    assert "2026-05-29" in rekompensata
    assert "169,29 zł" in rekompensata
    assert dane.razem == Decimal("1176.83")
    assert any("prosimy dokonać do dnia 2026-07-26" in t for t in teksty)
    assert any(t.startswith("Razem do zapłaty na dzień 2026-07-19") for t in teksty)


def test_bez_rekompensaty_dokument_nie_wspomina_kursu_nbp():
    odsetki = wezwanie.odsetki_handlowe(
        Decimal("1000.00"), date(2026, 6, 30), date(2026, 7, 19)
    )
    dane = DaneWezwania(
        wierzyciel_nazwa="Wierzyciel sp. z o.o.",
        wierzyciel_nip="1122003017",
        wierzyciel_adres="ul. Wierzyciela 1, 00-001 Testowo",
        dluznik_nazwa="Dłużnik sp. z o.o.",
        dluznik_nip="1111111111",
        dluznik_adres="ul. Dłużnika 2, 00-002 Testowo",
        numer_faktury="FV/2026/7/1",
        data_wystawienia=date(2026, 6, 10),
        termin_platnosci=date(2026, 6, 29),
        zaleglosc=Decimal("1000.00"),
        odsetki=odsetki,
        termin_zaplaty=date(2026, 7, 26),
        data_wezwania=date(2026, 7, 19),
        rachunek="PL61109010140000071219812874",
    )

    teksty = [b.tekst for b in wezwanie.bloki_wezwania(dane) if b.rodzaj == "akapit"]

    assert not any("NBP" in t or "euro" in t for t in teksty)


def _wezwanie_z_rekompensata() -> DaneWezwania:
    """Wezwanie za 1000 zł z dniem wymagalności w czerwcu i naliczeniem w lipcu:
    odsetki w dwóch okresach (14% i 13,75%), rekompensata z kursem 4,2322 z tabeli
    103/A/NBP/2026. Liczone ręcznie: odsetki 7,54 zł, rekompensata 169,29 zł,
    razem 1176,83 zł."""
    odsetki = wezwanie.odsetki_handlowe(
        Decimal("1000.00"), date(2026, 6, 29), date(2026, 7, 19)
    )
    return DaneWezwania(
        wierzyciel_nazwa="Wierzyciel sp. z o.o.",
        wierzyciel_nip="1122003017",
        wierzyciel_adres="ul. Wierzyciela 1, 00-001 Testowo",
        dluznik_nazwa="Dłużnik sp. z o.o.",
        dluznik_nip="1111111111",
        dluznik_adres="ul. Dłużnika 2, 00-002 Testowo",
        numer_faktury="FV/2026/7/1",
        data_wystawienia=date(2026, 6, 10),
        termin_platnosci=date(2026, 6, 29),
        zaleglosc=Decimal("1000.00"),
        odsetki=odsetki,
        rekompensata=Decimal("169.29"),
        rekompensata_euro=Decimal("40"),
        rekompensata_prog="wartość świadczenia nie przekracza 5 000 zł",
        kurs=Decimal("4.2322"),
        kurs_tabela="103/A/NBP/2026",
        kurs_dzien=date(2026, 5, 29),
        termin_zaplaty=date(2026, 7, 26),
        data_wezwania=date(2026, 7, 19),
        miejsce="Testowo",
        rachunek="PL61109010140000071219812874",
        rachunek_bank="Bank Testowy",
    )


def _akapity(dane: DaneWezwania) -> list[str]:
    return [b.tekst for b in wezwanie.bloki_wezwania(dane) if b.rodzaj == "akapit"]


def test_blok_stron_faktury_i_rachunku_stoja_w_kolejnosci_druku():
    """Wierzyciel stoi przed dłużnikiem, a numer faktury, daty, zaległość i rachunek
    mają swoje akapity. Zamiana stron, zły rachunek albo zły numer faktury
    zmieniają tę kolejność albo treść, więc test ją przypina."""
    dane = _wezwanie_z_rekompensata()
    teksty = _akapity(dane)

    i_dluznik = teksty.index("Dłużnik:")
    assert teksty.index("Wierzyciel sp. z o.o.") < teksty.index("NIP 1122003017") < i_dluznik
    assert teksty.index("Dłużnik sp. z o.o.") > i_dluznik
    assert teksty.index("NIP 1111111111") > i_dluznik
    faktura = next(t for t in teksty if t.startswith("Faktura FV/2026/7/1 z dnia 2026-06-10 na kwotę "))
    assert faktura.endswith(" zł nie została zapłacona w terminie płatności 2026-06-29.")
    i_rachunek = teksty.index("PL61109010140000071219812874")
    assert teksty[i_rachunek - 1] == (
        "Zapłaty zaległości wraz z odsetkami i rekompensatą prosimy dokonać do dnia 2026-07-26 na rachunek:"
    )
    assert teksty[i_rachunek + 1] == "Bank Testowy"


def test_tabela_okresow_ma_stawke_kwote_i_razem():
    dane = _wezwanie_z_rekompensata()
    tabele = [b for b in wezwanie.bloki_wezwania(dane) if b.rodzaj == "tabela"]

    assert len(tabele) == 1
    assert [[tekst for _, tekst in wiersz] for wiersz in tabele[0].wiersze] == [
        ["Okres", "Dni", "Stawka roczna", "Kwota"],
        ["2026-06-30 – 2026-06-30", "1", "14,00%", "0,38 zł"],
        ["2026-07-01 – 2026-07-19", "19", "13,75%", "7,16 zł"],
        ["Razem odsetki", "", "", "7,54 zł"],
    ]
    assert dane.razem == Decimal("1176.83")


def test_naglowek_z_miejscem_i_bez_miejsca():
    dane = _wezwanie_z_rekompensata()

    assert _akapity(dane)[0] == "Testowo, dnia 2026-07-19"
    assert _akapity(replace(dane, miejsce=None))[0] == "dnia 2026-07-19"


def test_zdanie_o_odsetkach_dziennych_w_biezacym_oknie():
    """Naliczenie w środku okna stawki: zdanie podaje stawkę i kwotę dzienną.
    1000 zł po 13,75% to 0,38 zł dziennie."""
    assert (
        "Odsetki naliczane są nadal po dniu 2026-07-19, do dnia zapłaty, według stawki "
        "13,75% rocznie: około 0,38 zł za każdy dzień opóźnienia."
    ) in _akapity(_wezwanie_z_rekompensata())


def test_zdanie_o_dalszych_odsetkach_na_koncu_okna_nie_podaje_stawki():
    """Naliczenie w ostatnim dniu okna obwieszczenia: dzień po nim ma inną stawkę
    albo stawkę jeszcze nieogłoszoną, więc zdanie nie podaje stawki ani kwoty dziennej.
    Dotyczy to też końca roku, bo następny rok ma własne obwieszczenie."""
    for naliczenie in (date(2026, 6, 30), date(2026, 12, 31)):
        odsetki = wezwanie.odsetki_handlowe(
            Decimal("1000.00"), naliczenie - timedelta(days=1), naliczenie
        )
        dane = replace(_wezwanie_z_rekompensata(), odsetki=odsetki)
        zdanie = next(t for t in _akapity(dane) if t.startswith("Odsetki naliczane są nadal"))

        assert zdanie == (
            f"Odsetki naliczane są nadal po dniu {naliczenie.isoformat()}, do dnia zapłaty. "
            "Stawkę na kolejne dni podaje kolejne obwieszczenie w Monitorze Polskim."
        )


def test_termin_w_sobote_uplywa_w_poniedzialek():
    # 13.06.2026 to sobota: termin upływa 15.06 (poniedziałek, art. 115 KC), więc opóźnienie zaczyna się 16.06.
    assert wezwanie.wymagalnosc(date(2026, 6, 13)) == date(2026, 6, 16)
    # 30.06.2026 to wtorek: bez przesunięcia.
    assert wezwanie.wymagalnosc(date(2026, 6, 30)) == date(2026, 7, 1)
