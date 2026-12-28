"""Liczenia kart sytuacji bez bazy: licznik okresów bez JPK i podstawianie tekstu.

Okresy są zestawione ręcznie: JPK_V7M liczy miesiące, JPK_V7K kwartały. Zdarzenia spoza ciągu nie mieszają się
z sąsiednimi, a okres ze złożeniem nie liczy się wcale.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from eliczydlo.uslugi.sytuacje import wykrywacze as sy_wykrywacze
from eliczydlo.uslugi.sytuacje import wyliczenia as sl


def _stan(*brakujace: tuple[str, str]):
    """Stan z pozycjami „złożenie” bez złożenia: (obowiązek, okres)."""
    pozycje = tuple(SimpleNamespace(obowiazek=o, czego_brak="złożenie", okres=okres) for o, okres in brakujace)
    return SimpleNamespace(zaleglosci=SimpleNamespace(pozycje=pozycje, nie_sprawdzono=()))


def _trafienie(klucz: str, okres: str | None) -> sy_wykrywacze.Trafienie:
    return sy_wykrywacze.Trafienie(
        karta="B01", klucz=klucz, okres=okres, termin=None, kwota=Decimal("0"), pozycja_skrzynki=None
    )


def _licznik(stan, trafienie: sy_wykrywacze.Trafienie) -> sl.Wynik:
    return sl.licznik_jpk(stan, trafienie, {}, {}, {})


def test_licznik_miesiecy_liczy_caly_ciag_przylegajacych():
    stan = _stan(("JPK_V7M", "2026-08"), ("JPK_V7M", "2026-09"), ("JPK_V7M", "2026-10"))

    assert _licznik(stan, _trafienie("JPK_V7M:2026-10", "2026-10")).liczba == 3
    assert _licznik(stan, _trafienie("JPK_V7M:2026-08", "2026-08")).liczba == 3


def test_przerwa_w_ciagu_dzieli_okresy():
    stan = _stan(("JPK_V7M", "2026-07"), ("JPK_V7M", "2026-09"))

    assert _licznik(stan, _trafienie("JPK_V7M:2026-09", "2026-09")).liczba == 1


def test_licznik_kwartalny_liczy_kwartaly_a_nie_miesiace():
    # Trzy miesiące jednego kwartału to jeden kwartał bez złożenia JPK_V7K.
    stan = _stan(("JPK_V7K", "2026-07"), ("JPK_V7K", "2026-08"), ("JPK_V7K", "2026-09"))

    assert _licznik(stan, _trafienie("JPK_V7K:2026-09", "2026-09")).liczba == 1


def test_licznik_kwartalny_sasiednie_kwartaly_sie_licza():
    # Deklaracje za III i IV kwartał (wrzesień i grudzień) bez złożenia to dwa przylegające kwartały. Ewidencja
    # za październik nie jest deklaracją, ale należy do IV kwartału, więc trafienie za październik liczy ten sam ciąg.
    stan = _stan(("JPK_V7K", "2026-09"), ("JPK_V7K", "2026-12"))

    assert _licznik(stan, _trafienie("JPK_V7K:2026-10", "2026-10")).liczba == 2


def test_okres_ze_zlozeniem_nie_liczy_sie():
    stan = _stan(("JPK_V7M", "2026-08"))

    wynik = _licznik(stan, _trafienie("JPK_V7M:2026-09", "2026-09"))

    assert wynik.liczba == 0


def test_brak_okresu_daje_nieznane_z_powodem():
    wynik = _licznik(_stan(), _trafienie("JPK_V7M", None))

    assert wynik.liczba is None
    assert wynik.powod


def test_wstaw_podstawia_wartosci_stale_i_nie_zgaduje_brakow():
    tekst = sl.wstaw("JPK za {okres} i {nieznany}", {}, {"okres": "2026-10"})

    assert tekst == "JPK za 2026-10 i {nieznany}"


def test_zero_to_zero_zl_a_nieznane_to_kwoty_program_nie_zna():
    assert sl.napis(sl.Wynik(Decimal("0"), None, None, "")) == "0,00 zł"
    assert sl.napis(sl.Wynik(None, None, None, "Powód")) == "kwoty program nie zna"
    assert sl.napis(sl.Wynik(None, None, None, "Powód"), z_powodem=True) == "kwoty program nie zna. Powód"


def _odsetki_z_odpowiedziami(odpowiedzi: dict[str, str]) -> sl.Wynik:
    """Odsetki od kwoty i terminu podanych przez człowieka (parametry `kwota_z` i `termin_z`), bez zaległości w programie."""
    trafienie = sy_wykrywacze.Trafienie(
        karta="B01", klucz="X", okres=None, termin=None, kwota=None, pozycja_skrzynki=None
    )
    parametry = {"kwota_z": "kwota", "termin_z": "termin"}
    return sl.odsetki(SimpleNamespace(dzisiaj=date(2026, 12, 23)), trafienie, odpowiedzi, parametry, {})


def test_odsetki_zla_kwota_daje_nieznane_z_powodem_a_nie_wyjatek():
    wynik = _odsetki_z_odpowiedziami({"kwota": "NaN", "termin": "2026-11-25"})

    assert wynik.kwota is None
    assert "NaN" in wynik.powod


def test_odsetki_nie_wiem_jako_termin_daje_nieznane_z_powodem():
    wynik = _odsetki_z_odpowiedziami({"kwota": "8000", "termin": "nie_wiem"})

    assert wynik.kwota is None
    assert "nie_wiem" in wynik.powod


def test_odsetki_z_poprawnej_odpowiedzi_sa_dodatnie():
    wynik = _odsetki_z_odpowiedziami({"kwota": "8000", "termin": "2026-11-25"})

    assert wynik.kwota is not None
    assert wynik.kwota > Decimal("0")


def test_raty_vat_za_okres_wchodza_do_kwoty_a_odsetki_sa_nie_wiadomo():
    """Uwaga 11: raty z decyzji za ten sam okres dają sumę w kwocie okresu, a odsetki zostają nie wiadomo (każda rata
    ma własny termin)."""
    jpk = SimpleNamespace(obowiazek="JPK_V7M", czego_brak="złożenie", okres="2026-10", termin=date(2026, 11, 25))
    rata_1 = SimpleNamespace(
        obowiazek="VAT", czego_brak="wpłata raty 1 decyzji 7", okres="2026-10", brakuje=Decimal("1500"), termin=date(2026, 12, 1)
    )
    rata_2 = SimpleNamespace(
        obowiazek="VAT", czego_brak="wpłata raty 2 decyzji 7", okres="2026-10", brakuje=Decimal("1500"), termin=date(2027, 1, 2)
    )
    stan = SimpleNamespace(
        zaleglosci=SimpleNamespace(pozycje=(jpk, rata_1, rata_2), nie_sprawdzono=()),
        wplaty_vat=[],
    )

    (trafienie,) = sy_wykrywacze.b01(stan)

    assert trafienie.kwota == Decimal("3000")
    assert trafienie.powod_odsetek
    assert "rat" in trafienie.powod_odsetek


def test_napis_kwoty_ma_odstep_miedzy_tysiacami_a_bez_niego_dla_mniejszych():
    """Ręcznie: 8064 = „8” + grupa „064”, z niełamliwym odstępem; 999,5 nie ma grupy tysięcy; 1000000 = 1 | 000 | 000."""
    assert sl.napis(sl.Wynik(Decimal("8064"), None, None, "")) == "8\u00a0064,00 zł"
    assert sl.napis(sl.Wynik(Decimal("999.5"), None, None, "")) == "999,50 zł"
    assert sl.napis(sl.Wynik(Decimal("1000000"), None, None, "")) == "1\u00a0000\u00a0000,00 zł"
    assert sl.napis(sl.Wynik(Decimal("-1234.5"), None, None, "")) == "-1\u00a0234,50 zł"
