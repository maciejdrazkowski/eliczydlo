"""Liczenia kart sytuacji bez bazy: licznik okresów bez JPK i podstawianie tekstu.

Okresy są zestawione ręcznie: JPK_V7M liczy miesiące, JPK_V7K kwartały. Zdarzenia spoza ciągu nie mieszają się
z sąsiednimi, a okres ze złożeniem nie liczy się wcale.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.podatki import rejestr_regul as rr
from eliczydlo.uslugi import zaleglosci as uz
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


def _stan_firmy(forma: str | None, *, dzisiaj: date = date(2026, 12, 28), vat: str = "czynny"):
    """Stan z formą i statusem VAT na każdy dzień, bez bazy."""
    return SimpleNamespace(dzisiaj=dzisiaj, forma_na=lambda dzien: forma, vat_na=lambda dzien: vat)


def _sprawa(kwota: Decimal | None, termin: date | None = None, zaleglosc: object | None = None) -> sy_wykrywacze.Trafienie:
    return sy_wykrywacze.Trafienie(
        karta="A02", klucz="X", okres=None, termin=termin, kwota=kwota, pozycja_skrzynki=None, zaleglosc=zaleglosc
    )


def test_sankcja_vat_spolka_zoo_podaje_najwyzej_2400_zl():
    # Zaniżenie 8 000 zł × 30 % = 2 400 zł. Spółka odpowiada za wykroczenie skarbowe sama, więc urząd ustala tę kwotę.
    wynik = sl.LICZYDLA["sankcja_vat"](_stan_firmy("sp_zoo"), _sprawa(Decimal("8000")), {}, {}, {})

    assert wynik.kwota == Decimal("2400")
    assert wynik.dopisek == "najwyżej"


def test_sankcja_vat_spolka_cywilna_tez_podaje_najwyzej():
    wynik = sl.LICZYDLA["sankcja_vat"](_stan_firmy("sp_cywilna"), _sprawa(Decimal("8000")), {}, {}, {})

    assert wynik.kwota == Decimal("2400")


def test_sankcja_vat_jdg_bez_kwoty_ze_zdaniem_o_kodeksie_karnym_skarbowym():
    for forma in ("jdg_kpir", "jdg_ryczalt"):
        wynik = sl.LICZYDLA["sankcja_vat"](_stan_firmy(forma), _sprawa(Decimal("8000")), {}, {}, {})

        assert wynik.kwota is None
        assert "kodeksu karnego skarbowego" in wynik.powod


def test_sankcja_vat_bez_formy_to_nie_wiadomo_a_nie_zero():
    wynik = sl.LICZYDLA["sankcja_vat"](_stan_firmy(None), _sprawa(Decimal("8000")), {}, {}, {})

    assert wynik.kwota is None
    assert wynik.powod


def test_podwyzszona_stawka_30000_tak_24000_nie():
    # Odsetki od 30 000 zł z 25.11.2026 do 28.12.2026: 33 dni, 30 000 × 10,5 % × 33 × 1,5 / 365 = 427,19 zł, czyli 427 zł.
    # Od 24 000 zł warunek 5 × 4 806 = 24 030 zł nie jest spełniony.
    trafienie = _sprawa(Decimal("30000"), termin=date(2026, 11, 25))
    wynik = sl.LICZYDLA["podwyzszona_stawka"](_stan_firmy("jdg_kpir"), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {})

    assert wynik.kwota == Decimal("427")

    mniej = _sprawa(Decimal("24000"), termin=date(2026, 11, 25))
    wynik_mniej = sl.LICZYDLA["podwyzszona_stawka"](_stan_firmy("jdg_kpir"), mniej, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {})

    assert wynik_mniej.kwota is None
    assert "25 %" in wynik_mniej.powod and "pięciokrotn" in wynik_mniej.powod


def test_podwyzszona_stawka_spolka_ma_dopisek_o_dodatkowym_zobowiazaniu():
    trafienie = _sprawa(Decimal("30000"), termin=date(2026, 11, 25))
    wynik = sl.LICZYDLA["podwyzszona_stawka"](_stan_firmy("sp_zoo"), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {})

    assert wynik.kwota == Decimal("427")
    assert wynik.dopisek == "Odsetek 150% nie stosuje się, gdy urząd ustala dodatkowe zobowiązanie VAT."


def test_podwyzszona_stawka_tylko_dla_czynnego_vat():
    trafienie = _sprawa(Decimal("30000"), termin=date(2026, 11, 25))
    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_firmy("jdg_kpir", vat="zwolniony"), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {}
    )

    assert wynik.kwota is None


def test_plan_rat_trzy_raty_oplata_26_zl():
    # Wniosek i termin 21.12.2026. Raty 21.01, 21.02 i 21.03.2027 po 1 000 zł; po 31, 62 i 90 dniach.
    # Opłata: 1 000 × 10,5 % × 0,5 × dni / 365 = 4,46 + 8,92 + 12,95, po zaokrągleniu 4 + 9 + 13 = 26 zł.
    # Odsetki bez decyzji: 1 000 × 10,5 % × (31 + 62 + 90) / 365 = 52,64 zł, czyli 53 zł.
    trafienie = _sprawa(Decimal("3000"), termin=date(2026, 12, 21))
    stan = _stan_firmy("jdg_kpir", dzisiaj=date(2026, 12, 21))
    wynik = sl.LICZYDLA["plan_rat"](
        stan, trafienie, {"pierwsza_rata": "2027-01-21", "liczba_rat": "3"}, {}, {}
    )

    assert wynik.kwota == Decimal("26")
    assert "szacunek" in wynik.dopisek.lower()
    assert "53,00 zł" in wynik.dopisek


def test_plan_rat_bez_odpowiedzi_pyta_o_rate():
    trafienie = _sprawa(Decimal("3000"), termin=date(2026, 12, 21))
    wynik = sl.LICZYDLA["plan_rat"](_stan_firmy("jdg_kpir", dzisiaj=date(2026, 12, 21)), trafienie, {}, {}, {})

    assert wynik.kwota is None
    assert wynik.powod == "Podaj pierwszą ratę i liczbę rat, wtedy policzymy koszt."


def test_plan_rat_liczba_rat_tylko_3_6_albo_12():
    trafienie = _sprawa(Decimal("3000"), termin=date(2026, 12, 21))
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
    trafienie = _sprawa(Decimal("3000"), termin=date(2026, 11, 25), zaleglosc=ZALEGLOSC_Z_DWOMA_TERMINAMI)
    odpowiedzi = {"pierwsza_rata": "2027-01-21", "liczba_rat": "3"}
    stan = _stan_firmy("jdg_kpir", dzisiaj=date(2026, 12, 21))

    for rodzaj in ("plan_rat", "bez_odsetek_do", "dzienny_koszt"):
        wynik = sl.LICZYDLA[rodzaj](stan, trafienie, odpowiedzi, {}, {})
        assert wynik.kwota is None, rodzaj
        assert wynik.powod == NIE_LICZYMY_JEDNA_DATA, rodzaj


def _zaleglosc_z_transza(
    termin: date,
    *,
    kwota: Decimal = Decimal("3000"),
    transze: tuple[tuple[date, Decimal], ...] | None = None,
    obowiazek: str = "VAT",
    odsetki_do: date | None = None,
) -> uz.Zaleglosc:
    """Prawdziwa `Zaleglosc` bez bazy: jedna transza na `termin` o kwocie `kwota`, chyba że podano `transze`."""
    return uz.Zaleglosc(
        obowiazek=obowiazek,
        czego_brak="wpłata",
        okres="2026-11",
        termin=termin,
        termin_ustawowy=termin,
        dni_po_terminie=0,
        brakuje=kwota,
        zdanie="Zaległość testowa.",
        naprawa="",
        transze=transze if transze is not None else ((termin, kwota),),
        odsetki_do=odsetki_do,
    )


def _sprawa_z_zaleglosci(zaleglosc, *, kwota, termin, powod_odsetek: str = "", okres: str = "2026-11"):
    return sy_wykrywacze.Trafienie(
        karta="B01",
        klucz=f"VAT:{okres}",
        okres=okres,
        termin=termin,
        kwota=kwota,
        pozycja_skrzynki=None,
        zaleglosc=zaleglosc,
        powod_odsetek=powod_odsetek,
    )


def _stan_na(dzisiaj: date, forma: str | None = "jdg_kpir", vat: str = "czynny"):
    return SimpleNamespace(dzisiaj=dzisiaj, forma_na=lambda dzien: forma, vat_na=lambda dzien: vat)


def test_podwyzszona_stawka_liczy_prog_z_dnia_po_terminie_w_roku_terminu():
    # Art. 56b pkt 2 Ordynacji: próg 5 × minimalnego wynagrodzenia z dnia następującego po upływie terminu.
    # Termin 28.12.2026, dzień po terminie 29.12.2026, rok 2026: minimalne 4 806 zł, próg 5 × = 24 030 zł.
    # Dziś jest 5.01.2027, więc gdyby program brał dziś, próg byłby z 2027 r. (24 750 zł) i zaniżenie 24 500 zł
    # by go nie spełniało. Zaniżenie 24 500 zł przekracza 24 030 zł, więc warunki są spełnione.
    zaleglosc = _zaleglosc_z_transza(date(2026, 12, 28), kwota=Decimal("24500"))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("24500"), termin=date(2026, 12, 28))

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2027, 1, 5)), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {}
    )

    assert wynik.kwota is not None
    assert wynik.powod == ""


def test_podwyzszona_stawka_prog_z_roku_terminu_nie_z_dzisiaj_gdy_termin_w_poprzednim_roku():
    # Termin 16.12.2025, dzień po terminie 17.12.2025, rok 2025: minimalne 4 666 zł, próg 23 330 zł.
    # Zaniżenie 23 500 zł przekracza próg z 2025 r. Dziś (28.12.2026) próg z 2026 r. wynosi 24 030 zł.
    zaleglosc = _zaleglosc_z_transza(date(2025, 12, 16), kwota=Decimal("23500"), obowiazek="VAT")
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("23500"), termin=date(2025, 12, 16), okres="2025-11")

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 28)), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {}
    )

    assert wynik.kwota is not None
    assert wynik.powod == ""


def test_podwyzszona_stawka_odmowa_nazywa_sprawdzone_warunki():
    # Zaniżenie 23 500 zł przy termin 28.12.2026: próg z dnia 29.12.2026 (rok 2026) to 24 030 zł, więc nie spełniony.
    # 25 % z 90 000 zł to 22 500 zł, więc ten warunek spełniony. Odmowa mówi o obu warunkach.
    zaleglosc = _zaleglosc_z_transza(date(2026, 12, 28), kwota=Decimal("23500"))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("23500"), termin=date(2026, 12, 28))

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 28)), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {}
    )

    assert wynik.kwota is None
    assert "25 %" in wynik.powod
    assert "pięciokrotn" in wynik.powod
    assert "29.12.2026" in wynik.powod
    assert "niezłożona" not in wynik.powod
    assert "pkt 1" not in wynik.powod and "pkt 3" not in wynik.powod


def test_podwyzszona_stawka_bez_terminu_to_nie_wiadomo():
    trafienie = sy_wykrywacze.Trafienie(
        karta="A02", klucz="X", okres=None, termin=None, kwota=Decimal("24500"), pozycja_skrzynki=None
    )

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 28)), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {}
    )

    assert wynik.kwota is None
    assert wynik.powod


def test_podwyzszona_stawka_zaleglosc_z_powodem_odsetek_daje_nie_wiadomo_z_powodem():
    # Raty z decyzji: VAT za okres to suma rat, każda z innym terminem. Program nie liczy 150 % z jednej daty.
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("30000")),
        kwota=Decimal("30000"),
        termin=date(2026, 11, 25),
        powod_odsetek="VAT za 2026-11 składa się z rat z decyzji.",
    )

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 28)), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {}
    )

    assert wynik.kwota is None
    assert wynik.powod == "VAT za 2026-11 składa się z rat z decyzji."
    assert wynik.dopisek == sl.NIE_WIADOMO


def test_podwyzszona_stawka_tylko_dla_czynnego_vat_z_okresu_zaleglosci():
    # Czynny w 2026, zwolniony od 2027. Zaległość za 2026-11, pytanie w styczniu 2027: liczy się status z 2026-11.
    stan = SimpleNamespace(
        dzisiaj=date(2027, 1, 10),
        forma_na=lambda dzien: "jdg_kpir",
        vat_na=lambda dzien: "czynny" if dzien.year == 2026 else "zwolniony",
    )
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("30000")),
        kwota=Decimal("30000"),
        termin=date(2026, 11, 25),
        okres="2026-11",
    )

    wynik = sl.LICZYDLA["podwyzszona_stawka"](stan, trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {})

    assert wynik.kwota is not None


def test_podwyzszona_stawka_naleznosc_zerowa_albo_ujemna_to_nie_wiadomo():
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("30000")), kwota=Decimal("30000"), termin=date(2026, 11, 25)
    )
    for naleznosc in ("0", "-90000"):
        wynik = sl.LICZYDLA["podwyzszona_stawka"](
            _stan_na(date(2026, 12, 28)), trafienie, {"naleznosc": naleznosc}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {}
        )
        assert wynik.kwota is None, naleznosc
        assert wynik.powod, naleznosc


def test_podwyzszona_stawka_naleznosc_mniejsza_niz_zanizenie_to_nie_wiadomo():
    # Zaniżenie 30 000 zł nie może być większe niż należność 20 000 zł.
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("30000")), kwota=Decimal("30000"), termin=date(2026, 11, 25)
    )

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 28)), trafienie, {"naleznosc": "20000"}, {"naleznosc_z": "naleznosc", "przypadek": "korekta"}, {}
    )

    assert wynik.kwota is None
    assert wynik.powod


def test_naliczanie_z_transzy_a_nie_z_terminu_pozycji():
    # Pozycja z terminem 20.02.2026, jedna transza 20.11.2026 po 3 000 zł. Naliczanie idzie od transzy.
    # Ręcznie: 3 000 × 10,5 % × n / 365, zaokr. do zł. n = 9 (29.11.2026): 7,77 zł → 8 zł, nie przekracza 8,70 zł.
    # n = 10 (30.11.2026): 8,63 zł → 9 zł, przekracza. Ostatni dzień bez odsetek: 29.11.2026.
    # Gdyby liczono od terminu pozycji (20.02.2026), dzień wypadłby w lutym, a nie w listopadzie.
    zaleglosc = _zaleglosc_z_transza(date(2026, 2, 20), transze=((date(2026, 11, 20), Decimal("3000")),))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("3000"), termin=date(2026, 2, 20))

    wynik = sl.LICZYDLA["bez_odsetek_do"](_stan_na(date(2026, 12, 21)), trafienie, {}, {}, {})

    assert wynik.dzien == date(2026, 11, 29)


def test_plan_rat_data_pierwszej_raty_w_przeszlosci_to_odmowa():
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 12, 21)), kwota=Decimal("3000"), termin=date(2026, 12, 21)
    )
    odpowiedzi = {"pierwsza_rata": "2026-01-21", "liczba_rat": "3"}

    wynik = sl.LICZYDLA["plan_rat"](_stan_na(date(2026, 12, 28)), trafienie, odpowiedzi, {}, {})

    assert wynik.kwota is None
    assert wynik.powod == "Pierwsza rata nie może być wcześniej niż dziś."


def test_plan_rat_data_pierwszej_raty_powyzej_dziesieciu_lat_to_odmowa():
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 12, 21)), kwota=Decimal("3000"), termin=date(2026, 12, 21)
    )
    odpowiedzi = {"pierwsza_rata": "2927-01-21", "liczba_rat": "3"}

    wynik = sl.LICZYDLA["plan_rat"](_stan_na(date(2026, 12, 28)), trafienie, odpowiedzi, {}, {})

    assert wynik.kwota is None
    assert "10 lat" in wynik.powod
    assert "28.12.2036" in wynik.powod


def test_plan_rat_data_skrajna_nie_rzuca_wyjatku():
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 12, 21)), kwota=Decimal("3000"), termin=date(2026, 12, 21)
    )
    for pierwsza in ("9999-12-31", "9999-12-01"):
        wynik = sl.LICZYDLA["plan_rat"](
            _stan_na(date(2026, 12, 28)), trafienie, {"pierwsza_rata": pierwsza, "liczba_rat": "12"}, {}, {}
        )
        assert wynik.kwota is None, pierwsza
        assert wynik.powod, pierwsza


def test_plan_rat_i_dzienny_koszt_po_odsetki_do_nie_licza_od_dzisiaj():
    # Zeznanie złożone, odsetki liczą się do 01.12.2026. Od 02.12.2026 program nie podaje dziennego kosztu ani planu.
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), odsetki_do=date(2026, 12, 1)),
        kwota=Decimal("3000"),
        termin=date(2026, 11, 25),
    )
    stan = _stan_na(date(2026, 12, 21))

    plan = sl.LICZYDLA["plan_rat"](stan, trafienie, {"pierwsza_rata": "2027-01-21", "liczba_rat": "3"}, {}, {})
    dzienny = sl.LICZYDLA["dzienny_koszt"](stan, trafienie, {}, {}, {})

    assert plan.kwota is None
    assert "01.12.2026" in plan.powod
    assert dzienny.kwota is None
    assert "01.12.2026" in dzienny.powod


def test_dzienny_koszt_przed_odsetki_do_liczy_zwykla_stawke():
    # 3 000 zł × 10,5 % / 365 = 0,8630 zł, do grosza 0,86 zł. Dzień 28.11.2026 jest przed 01.12.2026.
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), odsetki_do=date(2026, 12, 1)),
        kwota=Decimal("3000"),
        termin=date(2026, 11, 25),
    )

    dzienny = sl.LICZYDLA["dzienny_koszt"](_stan_na(date(2026, 11, 28)), trafienie, {}, {}, {})

    assert dzienny.kwota == Decimal("0.86")


def test_koszty_egzekucji_zero_zaplaconego_podatku_daje_zero():
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("0")), kwota=Decimal("0"), termin=date(2026, 11, 25)
    )
    wczesniej = {"odsetki": sl.Wynik(Decimal("0"), None, None, "")}

    wynik = sl.LICZYDLA["koszty_egzekucji"](
        _stan_na(date(2026, 12, 28)),
        trafienie,
        {"upomnienie": "0"},
        {"odsetki": "odsetki", "upomnienie_z": "upomnienie", "dobrowolnie": "tak"},
        wczesniej,
    )

    assert wynik.kwota == Decimal("0")


def test_koszty_egzekucji_z_odsetkami_i_upomnieniem_dla_8000():
    # 8 000 zł + odsetki 64 zł + upomnienie 16 zł = 8 080 zł. Dobrowolnie: 100 + 5 % × 8 080 = 100 + 404 = 504 zł.
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("8000")), kwota=Decimal("8000"), termin=date(2026, 11, 25)
    )
    wczesniej = {"odsetki": sl.Wynik(Decimal("64"), None, None, "")}

    wynik = sl.LICZYDLA["koszty_egzekucji"](
        _stan_na(date(2026, 12, 28)),
        trafienie,
        {"upomnienie": "16"},
        {"odsetki": "odsetki", "upomnienie_z": "upomnienie", "dobrowolnie": "tak"},
        wczesniej,
    )

    assert wynik.kwota == Decimal("504.00")


def test_koszty_egzekucji_bez_wskazania_dobrowolnosci_to_nie_wiadomo():
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("8000")), kwota=Decimal("8000"), termin=date(2026, 11, 25)
    )
    wczesniej = {"odsetki": sl.Wynik(Decimal("64"), None, None, "")}

    wynik = sl.LICZYDLA["koszty_egzekucji"](
        _stan_na(date(2026, 12, 28)),
        trafienie,
        {"upomnienie": "16"},
        {"odsetki": "odsetki", "upomnienie_z": "upomnienie", "dobrowolnie": ""},
        wczesniej,
    )

    assert wynik.kwota is None
    assert wynik.powod == "Nie wiadomo, czy zapłata jest dobrowolna."


def test_odsetki_stale_zlicza_dni_i_odmawia_zlej_stopy():
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("100000")),
        kwota=Decimal("100000"),
        termin=date(2026, 11, 25),
    )
    odpowiedzi = {"od": "2027-01-01", "do": "2027-04-01"}

    wynik = sl.LICZYDLA["odsetki_stale"](
        _stan_na(date(2026, 12, 28)), trafienie, odpowiedzi, {"stopa": "0.08", "od_z": "od", "do_z": "do"}, {}
    )
    assert wynik.kwota == Decimal("1972.60")

    zla = sl.LICZYDLA["odsetki_stale"](
        _stan_na(date(2026, 12, 28)), trafienie, odpowiedzi, {"stopa": "abc", "od_z": "od", "do_z": "do"}, {}
    )
    assert zla.kwota is None
    assert zla.powod


def test_odsetki_stale_stopa_z_pochodzi_z_odpowiedzi_czlowieka():
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("100000")),
        kwota=Decimal("100000"),
        termin=date(2026, 11, 25),
    )
    odpowiedzi = {"stopa": "0.08", "od": "2027-01-01", "do": "2027-04-01"}

    wynik = sl.LICZYDLA["odsetki_stale"](
        _stan_na(date(2026, 12, 28)),
        trafienie,
        odpowiedzi,
        {"stopa_z": "stopa", "od_z": "od", "do_z": "do"},
        {},
    )

    assert wynik.kwota == Decimal("1972.60")


def test_odsetki_stale_stopa_z_pusta_ujemna_i_nieliczbowa_to_nie_wiadomo():
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("100000")),
        kwota=Decimal("100000"),
        termin=date(2026, 11, 25),
    )
    parametry = {"stopa_z": "stopa", "od_z": "od", "do_z": "do"}
    for stopa in ("", "-0.08", "osiem procent", "8"):
        odpowiedzi = {"stopa": stopa, "od": "2027-01-01", "do": "2027-04-01"}
        wynik = sl.LICZYDLA["odsetki_stale"](_stan_na(date(2026, 12, 28)), trafienie, odpowiedzi, parametry, {})
        assert wynik.kwota is None, stopa
        assert wynik.powod, stopa


def test_bez_odsetek_do_dla_podatku_z_progiem_trzech_oplat():
    # Podatek 3 000 zł, termin 25.11.2026, stawka 10,5 %. Próg podatku: 3 × 2,90 zł = 8,70 zł.
    # Odsetki zaokrąglone do złotego. n = 9 (4.12.2026): 7,77 zł → 8 zł, nie przekracza progu.
    # n = 10 (5.12.2026): 8,63 zł → 9 zł, przekracza. Ostatni dzień bez odsetek: 4.12.2026.
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25)), kwota=Decimal("3000"), termin=date(2026, 11, 25)
    )

    wynik = sl.LICZYDLA["bez_odsetek_do"](_stan_na(date(2026, 12, 21)), trafienie, {}, {}, {})

    assert wynik.dzien == date(2026, 12, 4)


def test_bez_odsetek_do_dla_skladki_ma_prog_1_proc_minimalnego():
    # Składka zdrowotna: próg 1 % minimalnego wynagrodzenia z roku dnia obliczenia. Dla dni w 2027 r.: 49,50 zł.
    # Składka 2 000 zł, termin 25.11.2026, stawka 10,5 %, odsetki zaokrąglone do złotego.
    # n = 84 (17.02.2027): 48,33 zł → 48 zł ≤ 49,50 zł. n = 85 (18.02.2027): 48,90 zł → 49 zł ≤ 49,50 zł.
    # n = 86 (19.02.2027): 49,48 zł → 49 zł ≤ 49,50 zł. n = 87 (20.02.2027): 50,05 zł → 50 zł > 49,50 zł.
    # Ostatni dzień bez odsetek: 19.02.2027. (Dni w 2026 r. miały próg 48,06 zł, ale do nich nie dochodzimy.)
    trafienie = _sprawa_z_zaleglosci(
        _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("2000"), obowiazek=uz.OBOWIAZEK_SKLADKA_ZDROWOTNA),
        kwota=Decimal("2000"),
        termin=date(2026, 11, 25),
    )

    wynik = sl.LICZYDLA["bez_odsetek_do"](_stan_na(date(2026, 12, 21)), trafienie, {}, {}, {})

    assert wynik.dzien == date(2027, 2, 19)


def test_dni_robocze_pomijaja_weekendy():
    # 11.01.2027 to poniedziałek. Trzy dni robocze po nim: 12 (wt), 13 (śr), 14 (czw), więc 14.01.2027.
    # Po 14.01.2027: 15 (pt), 18 (pon), 19 (wt), więc 19.01.2027. Dzień wolny 6.01 nie wchodzi w okno.
    parametry = {"od_z": "od", "dni": "3"}
    wynik = sl.LICZYDLA["dni_robocze"](_stan_na(date(2026, 12, 28)), _sprawa_z_zaleglosci(None, kwota=None, termin=None), {"od": "2027-01-11"}, parametry, {})
    wynik_2 = sl.LICZYDLA["dni_robocze"](_stan_na(date(2026, 12, 28)), _sprawa_z_zaleglosci(None, kwota=None, termin=None), {"od": "2027-01-14"}, parametry, {})

    assert wynik.dzien == date(2027, 1, 14)
    assert wynik_2.dzien == date(2027, 1, 19)


def test_dni_robocze_od_daty_przed_swietem_pomija_swieta():
    # Od 31.12.2026 (czwartek). 1.01 (pt) to Nowy Rok, 2–3.01 weekend, 4–5.01 (pon, wt) to dni 1 i 2,
    # 6.01 (śr) to Trzech Króli, 7.01 (czw) to dzień 3. Wynik 7.01.2027.
    wynik = sl.LICZYDLA["dni_robocze"](
        _stan_na(date(2026, 12, 28)), _sprawa_z_zaleglosci(None, kwota=None, termin=None), {"od": "2026-12-31"}, {"od_z": "od", "dni": "3"}, {}
    )

    assert wynik.dzien == date(2027, 1, 7)


def test_kara_z_widelca_minimalnego_wynagrodzenia():
    # Czyn 25.11.2026, minimalne wynagrodzenie 4 806 zł: 1/10 = 480,60 zł.
    wynik = sl.LICZYDLA["kara"](
        _stan_na(date(2026, 12, 28)), _sprawa_z_zaleglosci(None, kwota=None, termin=None), {"dzien": "2026-11-25"}, {"dzien_z": "dzien", "pole": "grzywna_od"}, {}
    )

    assert wynik.kwota == Decimal("480.60")


def test_udzial_to_kwota_razy_ulamek_z_rejestru():
    # Zaniżenie 8 000 zł × 30 % (sankcja pełna, art. 112b ust. 1) = 2 400 zł.
    wynik = sl.LICZYDLA["udzial"](
        _stan_na(date(2026, 12, 28)), _sprawa_z_zaleglosci(None, kwota=Decimal("8000"), termin=None), {}, {"klucz": rr.SANKCJA_VAT_PELNA}, {}
    )

    assert wynik.kwota == Decimal("2400.00")


def test_tekst_karty_pokazuje_najwyzej_przed_kwota_sankcji():
    # Dopisek „najwyżej” musi trafić na kartę przed kwotą: 2 400,00 zł to najwyższa sankcja spółki.
    wyniki = {
        "sankcja": sl.LICZYDLA["sankcja_vat"](
            _stan_na(date(2026, 12, 28), forma="sp_zoo"),
            _sprawa_z_zaleglosci(None, kwota=Decimal("8000"), termin=None),
            {},
            {},
            {},
        )
    }

    tekst = sl.wstaw("Dodatkowe zobowiązanie VAT: {sankcja}.", wyniki, {})

    assert tekst == "Dodatkowe zobowiązanie VAT: najwyżej 2 400,00 zł."


def test_tekst_karty_pokazuje_szacunek_po_kwocie_kosztow_egzekucji():
    wyniki = {"koszt": sl.Wynik(Decimal("504.00"), None, None, "", dopisek="szacunek dla jednego tytułu wykonawczego")}

    tekst = sl.wstaw("Koszty egzekucji: {koszt}.", wyniki, {})

    assert tekst == "Koszty egzekucji: 504,00 zł (szacunek dla jednego tytułu wykonawczego)."


def test_tekst_karty_bez_dopisku_nie_dostaje_nawiasu():
    wyniki = {"kwota": sl.Wynik(Decimal("24030.00"), None, None, "")}

    assert sl.wstaw("Kwota: {kwota}.", wyniki, {}) == "Kwota: 24 030,00 zł."


def test_podwyzszona_stawka_niezlozona_deklaracja_nie_ma_progu_i_nie_pyta_o_naleznosc():
    # Art. 56b pkt 3 Ordynacji: deklaracja niezłożona i brak zapłaty. Progu nie ma, tak jak przy pkt 1.
    # Ta sama kwota co wyżej: 3 000 zł × 10,5 % × 1,5 × 26 / 365 = 33,66 zł → 34 zł.
    zaleglosc = _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("3000"))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("3000"), termin=date(2026, 11, 25))

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 21)), trafienie, {}, {"przypadek": "niezlozona_deklaracja"}, {}
    )

    assert wynik.kwota == Decimal("34")
    assert wynik.powod == ""


def test_podwyzszona_stawka_korekta_bez_progu_odmawia_z_oboma_warunkami_i_bez_pkt_1_i_3():
    # Art. 56b pkt 2 Ordynacji (korekta): 25 % z 90 000 zł to 22 500 zł; 3 000 zł tego nie przekracza.
    # Próg 5 × minimalnego z dnia po terminie (26.11.2026, rok 2026, 4 806 zł): 24 030 zł; 3 000 zł też nie.
    # Odmowa mówi o obu warunkach, a komunikat nie odnosi się do pkt 1 ani pkt 3.
    zaleglosc = _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("3000"))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("3000"), termin=date(2026, 11, 25))

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 21)),
        trafienie,
        {"naleznosc": "90000"},
        {"naleznosc_z": "naleznosc", "przypadek": "korekta"},
        {},
    )

    assert wynik.kwota is None
    assert wynik.powod.count("niespełniony") == 2
    assert "26.11.2026" in wynik.powod
    assert "pkt 1" not in wynik.powod
    assert "pkt 3" not in wynik.powod


def test_podwyzszona_stawka_bez_przypadku_to_nie_wiadomo_z_powodem():
    zaleglosc = _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("3000"))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("3000"), termin=date(2026, 11, 25))

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 21)), trafienie, {"naleznosc": "90000"}, {"naleznosc_z": "naleznosc"}, {}
    )

    assert wynik.kwota is None
    assert "art. 56b" in wynik.powod


def test_napis_kwoty_ma_odstep_miedzy_tysiacami_a_bez_niego_dla_mniejszych():
    """Ręcznie: 8064 = „8” + grupa „064”, z niełamliwym odstępem; 999,5 nie ma grupy tysięcy; 1000000 = 1 | 000 | 000."""
    assert sl.napis(sl.Wynik(Decimal("8064"), None, None, "")) == "8\u00a0064,00 zł"
    assert sl.napis(sl.Wynik(Decimal("999.5"), None, None, "")) == "999,50 zł"
    assert sl.napis(sl.Wynik(Decimal("1000000"), None, None, "")) == "1\u00a0000\u00a0000,00 zł"
    assert sl.napis(sl.Wynik(Decimal("-1234.5"), None, None, "")) == "-1\u00a0234,50 zł"


def test_kwota_powyzej_tysiaca_ma_odstep_w_odmowie_korekty():
    """Art. 56b pkt 2, korekta; należność 90 000 zł, zaniżenie 3 000 zł, dzień progu 26.11.2026 (rok 2026).
    25 % z 90 000 zł = 22 500 zł, więc napis „22 500,00 zł” z niełamliwym odstępem.
    Pięciokrotność minimalnego wynagrodzenia 2026: 5 × 4 806 zł = 24 030 zł, napis „24 030,00 zł”.
    Oba warunki są niespełnione (3 000 zł nie przekracza ani 22 500 zł, ani 24 030 zł), więc odmowa je obie podaje."""
    zaleglosc = _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("3000"))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("3000"), termin=date(2026, 11, 25))

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 21)),
        trafienie,
        {"naleznosc": "90000"},
        {"naleznosc_z": "naleznosc", "przypadek": "korekta"},
        {},
    )

    assert wynik.kwota is None
    assert "22\u00a0500,00 zł" in wynik.powod
    assert "24\u00a0030,00 zł" in wynik.powod


def test_kwota_powyzej_tysiaca_ma_odstep_w_dopisku_planu_rat():
    """Zaległość 90 000 zł, termin 25.11.2026, wniosek o plan 21.01.2027: 57 dni (25.11.2026 → 21.01.2027).
    Odsetki do wniosku: 90 000 × 10,5 % × 57 / 365 = 1 475,75 zł, zaokr. do zł: 1 476 zł.
    Napis dopisku: „Szacunek. Odsetki do wniosku: 1 476,00 zł.” z niełamliwym odstępem po tysiącach."""
    zaleglosc = _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("90000"))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("90000"), termin=date(2026, 11, 25))

    wynik = sl.LICZYDLA["plan_rat"](
        _stan_na(date(2027, 1, 21)),
        trafienie,
        {"pierwsza_rata": "2027-02-21", "liczba_rat": "3"},
        {},
        {},
    )

    assert wynik.kwota is not None
    assert "Odsetki do wniosku: 1\u00a0476,00 zł." in wynik.dopisek


def test_podwyzszona_stawka_korekta_bez_kwoty_sprawy_to_nie_wiadomo_z_powodem():
    """Wykrywacz nie zna kwoty sprawy i podaje powód. Przy korekcie z podaną należnością wynik ma być nieznany z tym
    powodem: bez zera, bez progów i bez odsetek. Parametry jak w `policz` dla karty z przypadkiem `korekta`."""
    trafienie = sy_wykrywacze.Trafienie(
        karta="A02",
        klucz="X",
        okres=None,
        termin=date(2026, 11, 25),
        kwota=None,
        pozycja_skrzynki=None,
        powod_kwoty="Kwoty tej sytuacji program jeszcze nie zna.",
    )

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_firmy("jdg_kpir"),
        trafienie,
        {"naleznosc": "90000"},
        {"naleznosc_z": "naleznosc", "przypadek": "korekta"},
        {},
    )

    assert wynik.kwota is None
    assert wynik.powod == "Kwoty tej sytuacji program jeszcze nie zna."


def test_podwyzszona_stawka_ujawnione_ponizej_progu_to_nie_wiadomo():
    """Art. 56b pkt 1 (zaniżenie ujawnione przez organ). Należność 90 000 zł, zaniżenie 3 000 zł, termin 25.11.2026,
    dzień progu 26.11.2026 (rok 2026). Próg 25 %: 22 500 zł, zaniżenie 3 000 zł go nie przekracza. Próg 5 × 4 806 zł =
    24 030 zł, też nie. Poniżej progu wynik nieznany, bez kwoty 150 %. Odsetki podstawowe, bez mnożnika, z liczenia
    `odsetki`: 3 000 × 10,5 % × 26 / 365 = 22,44 zł, zaokr. do zł: 22,00 zł."""
    zaleglosc = _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("3000"))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("3000"), termin=date(2026, 11, 25))

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 21)),
        trafienie,
        {"naleznosc": "90000"},
        {"naleznosc_z": "naleznosc", "przypadek": "ujawnione_przez_organ", "odsetki_podstawowe": "odsetki"},
        {"odsetki": sl.Wynik(Decimal("22"), None, None, "")},
    )

    assert wynik.kwota is None
    assert wynik.dopisek == sl.NIE_WIADOMO
    assert "Nie wiadomo, czy odsetki wynoszą 150 %" in wynik.powod
    assert "22\u00a0500,00 zł" in wynik.powod
    assert "24\u00a0030,00 zł" in wynik.powod
    assert "Odsetki podstawowe, bez mnożnika: 22,00 zł." in wynik.powod


def test_podwyzszona_stawka_ujawnione_bez_odsetek_podstawowych_nie_podaje_zdania_o_nich():
    """Gdy karta nie liczy odsetek podstawowych, odmowa nie mówi o nich ani słowem."""
    zaleglosc = _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("3000"))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("3000"), termin=date(2026, 11, 25))

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 21)),
        trafienie,
        {"naleznosc": "90000"},
        {"naleznosc_z": "naleznosc", "przypadek": "ujawnione_przez_organ"},
        {},
    )

    assert wynik.kwota is None
    assert "Odsetki podstawowe" not in wynik.powod


def test_podwyzszona_stawka_ujawnione_powyzej_progu_liczy_150_procent():
    """Art. 56b pkt 1, zaniżenie 30 000 zł przy należności 90 000 zł: 30 000 > 22 500 zł i 30 000 > 24 030 zł, oba progi
    spełnione, więc 150 %. Ręcznie: 30 000 × 10,5 % × 1,5 × 26 / 365 = 336,58 zł, zaokr. do zł: 337 zł."""
    zaleglosc = _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("30000"))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("30000"), termin=date(2026, 11, 25))

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 21)),
        trafienie,
        {"naleznosc": "90000"},
        {"naleznosc_z": "naleznosc", "przypadek": "ujawnione_przez_organ"},
        {},
    )

    assert wynik.kwota == Decimal("337")
    assert wynik.powod == ""


def test_podwyzszona_stawka_ujawnione_spolka_ma_dopisek_o_art_56ba():
    """Spółka, ujawnione przez organ, ponad progiem: 337 zł (jak wyżej) z dopiskiem o art. 56ba."""
    zaleglosc = _zaleglosc_z_transza(date(2026, 11, 25), kwota=Decimal("30000"))
    trafienie = _sprawa_z_zaleglosci(zaleglosc, kwota=Decimal("30000"), termin=date(2026, 11, 25))

    wynik = sl.LICZYDLA["podwyzszona_stawka"](
        _stan_na(date(2026, 12, 21), forma="sp_zoo"),
        trafienie,
        {"naleznosc": "90000"},
        {"naleznosc_z": "naleznosc", "przypadek": "ujawnione_przez_organ"},
        {},
    )

    assert wynik.kwota == Decimal("337")
    assert wynik.dopisek == "Odsetek 150% nie stosuje się, gdy urząd ustala dodatkowe zobowiązanie VAT."


@pytest.mark.parametrize(
    ("liczenie", "odpowiedzi"),
    [
        pytest.param("plan_rat", {"pierwsza_rata": "2027-01-21", "liczba_rat": "3"}, id="plan_rat"),
        pytest.param("bez_odsetek_do", {}, id="bez_odsetek_do"),
        pytest.param("dzienny_koszt", {}, id="dzienny_koszt"),
    ],
)
def test_straznik_powodu_odsetek_z_decyzji_daje_nie_wiadomo_z_powodem(liczenie, odpowiedzi):
    """Raty z decyzji albo wpłata po terminie: `powod_odsetek` z wykrywacza zastępuje wynik odsetkowy powodem,
    bez zera i bez dnia. Powód jest dokładnie ten, który podał wykrywacz."""
    trafienie = _sprawa_z_zaleglosci(
        None,
        kwota=Decimal("3000"),
        termin=date(2026, 11, 25),
        powod_odsetek="VAT wpłacono po terminie (05.12.2026).",
    )

    wynik = sl.LICZYDLA[liczenie](_stan_na(date(2026, 12, 21)), trafienie, odpowiedzi, {}, {})

    assert wynik.kwota is None
    assert wynik.dzien is None
    assert wynik.powod == "VAT wpłacono po terminie (05.12.2026)."
    assert wynik.dopisek == sl.NIE_WIADOMO


def test_suma_przenosi_dopiski_skladnikow():
    """Suma 2 400 zł („najwyżej”, sankcja VAT) i 504 zł (szacunek kosztów egzekucji): 2 400 + 504 = 2 904 zł.
    Dopisek sumy niesie oba: „najwyżej” przed kwotą, szacunek po niej w nawiasie."""
    wczesniej = {
        "sankcja": sl.Wynik(Decimal("2400"), None, None, "", dopisek="najwyżej"),
        "koszt": sl.Wynik(Decimal("504"), None, None, "", dopisek="szacunek dla jednego tytułu wykonawczego"),
    }

    wynik = sl.suma(_stan_firmy("jdg_kpir"), _sprawa(None), {}, {"skladniki": "sankcja,koszt"}, wczesniej)

    assert wynik.kwota == Decimal("2904")
    assert sl.napis(wynik) == "najwyżej 2\u00a0904,00 zł (szacunek dla jednego tytułu wykonawczego)"

