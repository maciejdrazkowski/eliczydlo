"""Testy `faktury.wezwanie`: arytmetyka odsetek ustawowych za opóźnienie
w transakcjach handlowych, progi rekompensaty i treść dokumentu.

Liczby kontrolne są policzone ręcznie ze stawkami z rejestru reguł
(obwieszczenia w M.P.): 10000 zł * 13,75% * 10 dni / 365 = 37,67 zł,
10000 zł * 14% * 3 / 365 = 11,51 zł, 10000 zł * 13,75% * 2 / 365 =
7,53 zł. Granica półrocza (30.06 -> 01.07) musi rozdzielić
okresy, bo obwieszczenia ogłaszają stawki na pół roku."""

from __future__ import annotations

from datetime import date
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
    """Termin 28.06, naliczenie do 02.07: dwa dni (29.06 i 30.06) po stawce
    z I połowy 2026 (14%) i dwa dni (01.07 i 02.07) po stawce z II połowy (13,75%). Suma jest sumą
    części zaokrąglonych co do grosza w każdym okresie — tyle, co widzi
    dłużnik w tabeli dokumentu."""
    odsetki = wezwanie.odsetki_handlowe(
        Decimal("10000.00"), date(2026, 6, 28), date(2026, 7, 2)
    )

    assert [(o.od, o.do, o.dni, o.stopa, o.kwota) for o in odsetki.okresy] == [
        (date(2026, 6, 29), date(2026, 6, 30), 2, Decimal("0.14"), Decimal("7.67")),
        (date(2026, 7, 1), date(2026, 7, 2), 2, Decimal("0.1375"), Decimal("7.53")),
    ]
    assert odsetki.dni == 4
    assert odsetki.suma == Decimal("15.20")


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
    """Recenzja 07.12, LOW: mutant ROUND_HALF_EVEN przeżywał, bo żaden test nie
    trafiał dokładnie w połówkę grosza. 70 euro × 4,3215 = 302,505: HALF_UP daje
    302,51, HALF_EVEN dałby 302,50."""
    assert wezwanie.rekompensata_zl(Decimal("70"), Decimal("4.3215")) == Decimal("302.51")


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
        rekompensata=Decimal("172.80"),
        rekompensata_euro=Decimal("40"),
        rekompensata_prog="wartość świadczenia nie przekracza 5 000 zł",
        kurs=Decimal("4.32"),
        kurs_tabela="041/A/NBP/2026",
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
    assert dane.razem == Decimal("10206.70")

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
    """Recenzja 07.12, MEDIUM: treść czytana z tych samych bloków, które idą do
    druku. Kurs NBP idzie z czterema miejscami, jak go ogłasza NBP, a nie
    zaokrąglony do grosza."""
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
        rekompensata=Decimal("172.80"),
        rekompensata_euro=Decimal("40"),
        rekompensata_prog="wartość świadczenia nie przekracza 5 000 zł",
        kurs=Decimal("4.3200"),
        kurs_tabela="041/A/NBP/2026",
        kurs_dzien=date(2026, 5, 29),
        termin_zaplaty=date(2026, 7, 26),
        data_wezwania=date(2026, 7, 19),
        miejsce="Testowo",
        rachunek="PL61109010140000071219812874",
        rachunek_bank="Bank Testowy",
    )

    teksty = [b.tekst for b in wezwanie.bloki_wezwania(dane) if b.rodzaj == "akapit"]

    rekompensata = next(t for t in teksty if t.startswith("Rekompensata"))
    assert "4,3200" in rekompensata
    assert "041/A/NBP/2026" in rekompensata
    assert "2026-05-29" in rekompensata
    assert "172,80 zł" in rekompensata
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

