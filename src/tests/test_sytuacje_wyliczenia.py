"""Liczenia kart sytuacji bez bazy: licznik okresów bez JPK i podstawianie tekstu.

Okresy są zestawione ręcznie: JPK_V7M liczy miesiące, JPK_V7K kwartały. Zdarzenia spoza ciągu nie mieszają się
z sąsiednimi, a okres ze złożeniem nie liczy się wcale.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from eliczydlo.podatki import rejestr_regul as rr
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


def _stan_firmy(forma: str | None, *, dzisiaj: date = date(2026, 12, 28), vat: str = "czynny"):
    """Stan z formą i statusem VAT na każdy dzień, bez bazy."""
    return SimpleNamespace(dzisiaj=dzisiaj, forma_na=lambda dzien: forma, vat_na=lambda dzien: vat)


def _trafienie(kwota: Decimal | None, termin: date | None = None, zaleglosc: object | None = None) -> sy_wykrywacze.Trafienie:
    return sy_wykrywacze.Trafienie(
        karta="A02", klucz="X", okres=None, termin=termin, kwota=kwota, pozycja_skrzynki=None, zaleglosc=zaleglosc
    )


def test_sankcja_vat_spolka_zoo_podaje_najwyzej_2400_zl():
    # Zaniżenie 8 000 zł × 30 % = 2 400 zł. Spółka odpowiada za wykroczenie skarbowe sama, więc urząd ustala tę kwotę.
    wynik = sl.LICZYDLA["sankcja_vat"](_stan_firmy("sp_zoo"), _trafienie(Decimal("8000")), {}, {}, {})

    assert wynik.kwota == Decimal("2400")
    assert wynik.dopisek == "najwyżej"


def test_sankcja_vat_spolka_cywilna_tez_podaje_najwyzej():
    wynik = sl.LICZYDLA["sankcja_vat"](_stan_firmy("sp_cywilna"), _trafienie(Decimal("8000")), {}, {}, {})

    assert wynik.kwota == Decimal("2400")


def test_sankcja_vat_jdg_bez_kwoty_ze_zdaniem_o_kodeksie_karnym_skarbowym():
    for forma in ("jdg_kpir", "jdg_ryczalt"):
        wynik = sl.LICZYDLA["sankcja_vat"](_stan_firmy(forma), _trafienie(Decimal("8000")), {}, {}, {})

        assert wynik.kwota is None
        assert "kodeksu karnego skarbowego" in wynik.powod


def test_sankcja_vat_bez_formy_to_nie_wiadomo_a_nie_zero():
    wynik = sl.LICZYDLA["sankcja_vat"](_stan_firmy(None), _trafienie(Decimal("8000")), {}, {}, {})

    assert wynik.kwota is None
    assert wynik.powod


def test_podwyzszona_stawka_30000_tak_24000_nie():
    # Odsetki od 30 000 zł z 25.11.2026 do 28.12.2026: 33 dni, 30 000 × 10,5 % × 33 × 1,5 / 365 = 427,19 zł, czyli 427 zł.
    # Od 24 000 zł warunek 5 × 4 806 = 24 030 zł nie jest spełniony.
    trafienie = _trafienie(Decimal("30000"), termin=date(2026, 11, 25))
    wynik = sl.LICZYDLA["podwyzszona_stawka"](_stan_firmy("jdg_kpir"), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc"}, {})

    assert wynik.kwota == Decimal("427")

    mniej = _trafienie(Decimal("24000"), termin=date(2026, 11, 25))
    wynik_mniej = sl.LICZYDLA["podwyzszona_stawka"](_stan_firmy("jdg_kpir"), mniej, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc"}, {})

    assert wynik_mniej.kwota is None
    assert wynik_mniej.powod == "Warunki podwyższonej stawki nie są spełnione."


def test_podwyzszona_stawka_spolka_ma_dopisek_o_dodatkowym_zobowiazaniu():
    trafienie = _trafienie(Decimal("30000"), termin=date(2026, 11, 25))
    wynik = sl.LICZYDLA["podwyzszona_stawka"](_stan_firmy("sp_zoo"), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc"}, {})

    assert wynik.kwota == Decimal("427")
    assert wynik.dopisek == "Odsetek 150% nie stosuje się, gdy urząd ustala dodatkowe zobowiązanie VAT."


def test_podwyzszona_stawka_tylko_dla_czynnego_vat():
    trafienie = _trafienie(Decimal("30000"), termin=date(2026, 11, 25))
    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_firmy("jdg_kpir", vat="zwolniony"), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc"}, {}
    )

    assert wynik.kwota is None


def test_plan_rat_trzy_raty_oplata_26_zl():
    # Wniosek i termin 21.12.2026. Raty 21.01, 21.02 i 21.03.2027 po 1 000 zł; po 31, 62 i 90 dniach.
    # Opłata: 1 000 × 10,5 % × 0,5 × dni / 365 = 4,46 + 8,92 + 12,95, po zaokrągleniu 4 + 9 + 13 = 26 zł.
    # Odsetki bez decyzji: 1 000 × 10,5 % × (31 + 62 + 90) / 365 = 52,64 zł, czyli 53 zł.
    trafienie = _trafienie(Decimal("3000"), termin=date(2026, 12, 21))
    stan = _stan_firmy("jdg_kpir", dzisiaj=date(2026, 12, 21))
    wynik = sl.LICZYDLA["plan_rat"](
        stan, trafienie, {"pierwsza_rata": "2027-01-21", "liczba_rat": "3"}, {}, {}
    )

    assert wynik.kwota == Decimal("26")
    assert "szacunek" in wynik.dopisek.lower()
    assert "53,00 zł" in wynik.dopisek


def test_plan_rat_bez_odpowiedzi_pyta_o_rate():
    trafienie = _trafienie(Decimal("3000"), termin=date(2026, 12, 21))
    wynik = sl.LICZYDLA["plan_rat"](_stan_firmy("jdg_kpir", dzisiaj=date(2026, 12, 21)), trafienie, {}, {}, {})

    assert wynik.kwota is None
    assert wynik.powod == "Podaj pierwszą ratę i liczbę rat, wtedy policzymy koszt."


def test_plan_rat_liczba_rat_tylko_3_6_albo_12():
    trafienie = _trafienie(Decimal("3000"), termin=date(2026, 12, 21))
    wynik = sl.LICZYDLA["plan_rat"](
        _stan_firmy("jdg_kpir", dzisiaj=date(2026, 12, 21)),
        trafienie,
        {"pierwsza_rata": "2027-01-21", "liczba_rat": "5"},
        {},
        {},
    )

    assert wynik.kwota is None


ZALEGLOSC_Z_DWOMA_TERMINAMI = SimpleNamespace(transze=((date(2026, 11, 25), Decimal("1000")), (date(2026, 12, 25), Decimal("2000"))))
NIE_LICZYMY_JEDNA_DATA = "Ta zaległość ma kilka terminów, więc program nie liczy tego jedną datą."


def test_zaleglosc_z_kilkoma_terminami_daje_nie_wiadomo_w_trzech_liczydlach():
    trafienie = _trafienie(Decimal("3000"), termin=date(2026, 11, 25), zaleglosc=ZALEGLOSC_Z_DWOMA_TERMINAMI)
    odpowiedzi = {"pierwsza_rata": "2027-01-21", "liczba_rat": "3"}
    stan = _stan_firmy("jdg_kpir", dzisiaj=date(2026, 12, 21))

    for rodzaj in ("plan_rat", "bez_odsetek_do", "dzienny_koszt"):
        wynik = sl.LICZYDLA[rodzaj](stan, trafienie, odpowiedzi, {}, {})
        assert wynik.kwota is None, rodzaj
        assert wynik.powod == NIE_LICZYMY_JEDNA_DATA, rodzaj


def test_dni_robocze_pomijaja_weekendy_i_swieta():
    # 11.01.2027 to poniedziałek. Trzy dni robocze po nim: 12 (wt), 13 (śr), 14 (czw), więc 14.01.2027.
    # Po 14.01.2027: 15 (pt), 18 (pon), 19 (wt), więc 19.01.2027. Dzień wolny 6.01 nie wchodzi w okno.
    parametry = {"od_z": "od", "dni": "3"}
    wynik = sl.LICZYDLA["dni_robocze"](_stan_firmy("jdg_kpir"), _trafienie(None), {"od": "2027-01-11"}, parametry, {})
    wynik_2 = sl.LICZYDLA["dni_robocze"](_stan_firmy("jdg_kpir"), _trafienie(None), {"od": "2027-01-14"}, parametry, {})

    assert wynik.dzien == date(2027, 1, 14)
    assert wynik_2.dzien == date(2027, 1, 19)


def test_kara_z_widelca_minimalnego_wynagrodzenia():
    # Czyn 25.11.2026, minimalne wynagrodzenie 4 806 zł: 1/10 = 480,60 zł.
    wynik = sl.LICZYDLA["kara"](
        _stan_firmy("jdg_kpir"), _trafienie(None), {"dzien": "2026-11-25"}, {"dzien_z": "dzien", "pole": "grzywna_od"}, {}
    )

    assert wynik.kwota == Decimal("480.60")


def test_udzial_to_kwota_razy_ulamek_z_rejestru():
    # Zaniżenie 8 000 zł × 30 % (sankcja pełna, art. 112b ust. 1) = 2 400 zł.
    wynik = sl.LICZYDLA["udzial"](
        _stan_firmy("sp_zoo"), _trafienie(Decimal("8000")), {}, {"klucz": rr.SANKCJA_VAT_PELNA}, {}
    )

    assert wynik.kwota == Decimal("2400.00")
