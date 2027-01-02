"""Testy ewidencji przebiegu pojazdu w KPiR: przykłady E-01 do E-21 i H-01 do H-05, usługa U-35 i U-36.

Wartości są przepisane z przykładów kroku N03-3-8. Gdy opis pomija wpisy, przyjmuje się wpisy z E-01
(70 i 50 km), licznik 10 000 na początek i 10 120 na koniec.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.kpir import operacje_pojazd
from eliczydlo.moduly.kpir import usluga_pojazd as kpir_pojazd
from eliczydlo.moduly.kpir.dane_pojazd import (
    CofnijPrzejazd,
    DaneKilometrowki,
    DanePrzebiegu,
    DodajPrzejazd,
    PojazdSpecjalny,
    PrzeznaczeniePojazdu,
    Przejazd,
    RozpocznijEwidencje,
    ZakonczEwidencje,
    ZapiszLicznik,
)
from eliczydlo.moduly.kpir.reguly_pojazd import (
    WYBOR_EWIDENCJA_KILOMETROWKI,
    WYBOR_EWIDENCJA_PRZEBIEGU,
    WYBOR_POJAZD_SPECJALNY,
)
from eliczydlo.moduly.vat import usluga_pojazd as vat_pojazd
from eliczydlo.moduly.vat.dane_pojazd import PodstawaPelnego, ZapiszPojazd
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.silnik.przepisy_testowe import PrzepisyTestowe

CZYNNA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
ZWOLNIONA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
PRZEPISY = PrzepisyTestowe()
MAJ = Okres(date(2026, 5, 1), date(2026, 5, 31))


def _przebieg(
    przejazdy: tuple[Przejazd, ...],
    *,
    poczatek: int | None = 10_000,
    koniec: int | None = 10_120,
    nr: str | None = "WA00001",
    potwierdzono: date | None = None,
) -> DanePrzebiegu:
    return DanePrzebiegu(
        nr_rejestracyjny=nr,
        okres=MAJ,
        licznik_poczatek=poczatek,
        licznik_koniec=koniec,
        przejazdy=przejazdy,
        potwierdzono=potwierdzono,
    )


def _przejazd(
    nr: int = 1,
    km: int = 70,
    *,
    podatnik: bool = True,
    udostepnienie: bool = False,
    licznik_wydania: int | None = None,
    licznik_zwrotu: int | None = None,
    okno_od: date | None = None,
) -> Przejazd:
    return Przejazd(
        nr=nr,
        dzien=date(2026, 5, 10),
        cel="Dostawa",
        skad="Warszawa",
        dokad="Łódź",
        km=km,
        osoba="Jan Kowalski",
        podatnik=podatnik,
        udostepnienie=udostepnienie,
        licznik_wydania=licznik_wydania,
        licznik_zwrotu=licznik_zwrotu,
        okno_od=okno_od,
    )


def _oblicz(dane: DanePrzebiegu, cechy: Cechy = CZYNNA) -> Obliczenie:
    return policz(WYBOR_EWIDENCJA_PRZEBIEGU, dane, cechy=cechy, na_dzien=MAJ.do, przepisy=PRZEPISY)


def _kompletna(obliczenie: Obliczenie) -> bool:
    return obliczenie.ustalenie("kompletna").wartosc is True


def _pojazd_specjalny(przeznaczenie: PrzeznaczeniePojazdu, **pola: bool) -> bool:
    dane = PojazdSpecjalny(
        przeznaczenie=przeznaczenie,
        dokument_pojazdu_specjalnego=pola.get("dokument", True),
        warunki_odrebne=pola.get("warunki", True),
        przedmiot_dzialalnosci=pola.get("przedmiot", True),
    )
    obliczenie = policz(WYBOR_POJAZD_SPECJALNY, dane, cechy=CZYNNA, na_dzien=date(2026, 6, 1), przepisy=PRZEPISY)
    return obliczenie.ustalenie("bez_ewidencji").wartosc is True


def _kilometrowka(potwierdzono: date | None, ewidencja_jest: bool = True) -> bool:
    dane = DaneKilometrowki(
        miesiac=MAJ, ewidencja_jest=ewidencja_jest, pola_ust_7=True, potwierdzono=potwierdzono
    )
    obliczenie = policz(WYBOR_EWIDENCJA_KILOMETROWKI, dane, cechy=CZYNNA, na_dzien=MAJ.do, przepisy=PRZEPISY)
    return obliczenie.ustalenie("koszt_dozwolony").wartosc is True


# --- Ewidencja przebiegu: przykłady E-01 do E-21 ---


def test_e01_wpisy_zgodne_z_licznikiem_i_kompletna() -> None:
    obliczenie = _oblicz(_przebieg((_przejazd(nr=1, km=70), _przejazd(nr=2, km=50))))
    assert obliczenie.kwota("km_licznik").wartosc == Decimal("120")
    assert obliczenie.kwota("km_wpisy").wartosc == Decimal("120")
    assert obliczenie.ustalenie("kilometry_zgodne").wartosc is True
    assert _kompletna(obliczenie) is True


def test_e02_wpisy_niezgodne_z_licznikiem_niekompletna() -> None:
    obliczenie = _oblicz(_przebieg((_przejazd(nr=1, km=70), _przejazd(nr=2, km=49))))
    assert obliczenie.kwota("km_wpisy").wartosc == Decimal("119")
    assert obliczenie.ustalenie("kilometry_zgodne").wartosc is False
    assert _kompletna(obliczenie) is False


def test_e03_wpisy_o_jeden_km_za_duze_niekompletna() -> None:
    obliczenie = _oblicz(_przebieg((_przejazd(nr=1, km=70), _przejazd(nr=2, km=51))))
    assert obliczenie.kwota("km_wpisy").wartosc == Decimal("121")
    assert _kompletna(obliczenie) is False


def test_e04_kierowal_pracownik_bez_potwierdzenia_niekompletna() -> None:
    obliczenie = _oblicz(
        _przebieg((_przejazd(nr=1, km=70, podatnik=False), _przejazd(nr=2, km=50, podatnik=False)))
    )
    assert obliczenie.ustalenie("potwierdzona").wartosc is False
    assert _kompletna(obliczenie) is False


def test_e05_kierowal_pracownik_potwierdzono_31_05_kompletna() -> None:
    obliczenie = _oblicz(
        _przebieg(
            (_przejazd(nr=1, km=70, podatnik=False), _przejazd(nr=2, km=50, podatnik=False)),
            potwierdzono=date(2026, 5, 31),
        )
    )
    assert _kompletna(obliczenie) is True


def test_e06_licznik_koncowy_brak_odmowa_brak_stanu() -> None:
    with pytest.raises(Odmowa) as blad:
        _oblicz(_przebieg((_przejazd(),), koniec=None))
    assert blad.value.kod == "kpir.brak_stanu_licznika"


def test_e07_licznik_koncowy_mniejszy_odmowa_cofniety() -> None:
    with pytest.raises(Odmowa) as blad:
        _oblicz(_przebieg((_przejazd(),), poczatek=10_000, koniec=9_999))
    assert blad.value.kod == "kpir.licznik_cofniety"


def test_e08_pomoc_drogowa_z_dokumentem_i_warunkami_bez_ewidencji() -> None:
    assert _pojazd_specjalny(PrzeznaczeniePojazdu.POMOC_DROGOWA) is True


def test_e09_pogrzebowy_z_przedmiotem_bez_ewidencji() -> None:
    assert _pojazd_specjalny(PrzeznaczeniePojazdu.POGRZEBOWY, przedmiot=True) is True


def test_e10_pogrzebowy_bez_przedmiotu_wymaga_ewidencji() -> None:
    assert _pojazd_specjalny(PrzeznaczeniePojazdu.POGRZEBOWY, przedmiot=False) is False


def test_e11_bankowoz_z_transportem_wartosci_bez_ewidencji() -> None:
    assert _pojazd_specjalny(PrzeznaczeniePojazdu.BANKOWOZ_A_B, przedmiot=True) is True


def test_e12_bankowoz_bez_dokumentu_wymaga_ewidencji() -> None:
    assert _pojazd_specjalny(PrzeznaczeniePojazdu.BANKOWOZ_A_B, dokument=False) is False


def test_e13_inne_pojazdy_wymagaja_ewidencji() -> None:
    assert _pojazd_specjalny(PrzeznaczeniePojazdu.INNE) is False


def test_e14_udostepnienie_z_dwoma_licznikami_wpisy_pelne() -> None:
    przejazd = _przejazd(nr=1, km=70, udostepnienie=True, licznik_wydania=1, licznik_zwrotu=2)
    obliczenie = _oblicz(_przebieg((przejazd,), koniec=10_070))
    assert obliczenie.ustalenie("wpisy_pelne").wartosc is True


def test_e15_udostepnienie_bez_licznika_zwrotu_niekompletna() -> None:
    przejazd = _przejazd(nr=1, km=70, udostepnienie=True, licznik_wydania=1, licznik_zwrotu=None)
    obliczenie = _oblicz(_przebieg((przejazd,), koniec=10_070))
    assert obliczenie.ustalenie("wpisy_pelne").wartosc is False
    assert _kompletna(obliczenie) is False


def test_e16_firma_zwolniona_z_vat_odmowa_ewidencji_niepotrzebnej() -> None:
    with pytest.raises(Odmowa) as blad:
        _oblicz(_przebieg((_przejazd(),)), cechy=ZWOLNIONA)
    assert blad.value.kod == "kpir.ewidencja_vat_niepotrzebna"


def test_e17_ewidencja_od_30_04_2014_najstarszy_pelny_miesiac_to_maj(k: Kontekst) -> None:
    # Ewidencja zaczyna się 30.04.2014, więc kwiecień nie jest pełnym miesiącem. Wynik to maj 2014.
    pojazd_id = _pojazd(k)
    kpir_pojazd.rozpocznij_ewidencje(
        k, RozpocznijEwidencje(pojazd_id=pojazd_id, od=date(2014, 4, 30), stan_km=10_000)
    )
    assert kpir_pojazd.najstarszy_pelny_miesiac(k, pojazd_id, date(2014, 4, 30)) == Okres(
        date(2014, 5, 1), date(2014, 5, 31)
    )


def test_najstarszy_pelny_miesiac_od_1_dnia_to_ten_miesiac(k: Kontekst) -> None:
    pojazd_id = _pojazd(k)
    kpir_pojazd.rozpocznij_ewidencje(
        k, RozpocznijEwidencje(pojazd_id=pojazd_id, od=date(2014, 4, 1), stan_km=10_000)
    )
    assert kpir_pojazd.najstarszy_pelny_miesiac(k, pojazd_id, date(2014, 4, 1)) == Okres(
        date(2014, 4, 1), date(2014, 4, 30)
    )


def test_najstarszy_pelny_miesiac_bez_ewidencji_dnia_to_brak(k: Kontekst) -> None:
    pojazd_id = _pojazd(k)
    assert kpir_pojazd.najstarszy_pelny_miesiac(k, pojazd_id, date(2014, 4, 30)) is None


def test_e18_pojazd_specjalny_od_1_06_2014_liczy() -> None:
    dostepnosc = WYBOR_POJAZD_SPECJALNY.dostepnosc(CZYNNA, date(2014, 6, 1))
    assert dostepnosc.stan is Stan.LICZY


def test_e19_pojazd_specjalny_31_05_2014_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        WYBOR_POJAZD_SPECJALNY.dostepnosc(CZYNNA, date(2014, 5, 31))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_e20_brak_numeru_rejestracyjnego_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _oblicz(_przebieg((_przejazd(),), nr=None))
    assert blad.value.kod == "kpir.brak_numeru_pojazdu"


def test_e21_numery_rosna_z_luka_po_cofnietym() -> None:
    obliczenie = _oblicz(_przebieg((_przejazd(nr=1, km=70), _przejazd(nr=3, km=50))))
    assert obliczenie.ustalenie("numery_rosnace").wartosc is True


def test_numery_w_dwoch_oknach_jednego_okresu_rosna_osobno() -> None:
    # Drugie okno zaczyna numerację od nowa, więc numery 1, 2 w obu oknach są poprawne. Suma 4 x 30 km daje 120.
    okno_a = date(2026, 5, 1)
    okno_b = date(2026, 5, 11)
    przejazdy = (
        _przejazd(nr=1, km=30, okno_od=okno_a),
        _przejazd(nr=2, km=30, okno_od=okno_a),
        _przejazd(nr=1, km=30, okno_od=okno_b),
        _przejazd(nr=2, km=30, okno_od=okno_b),
    )
    obliczenie = _oblicz(_przebieg(przejazdy))
    assert obliczenie.kwota("km_wpisy").wartosc == Decimal("120")
    assert obliczenie.ustalenie("numery_rosnace").wartosc is True
    assert _kompletna(obliczenie) is True


def test_numery_malejace_w_jednym_oknie_zle_nawet_gdy_drugie_okno_dobre() -> None:
    okno_a = date(2026, 5, 1)
    okno_b = date(2026, 5, 11)
    przejazdy = (
        _przejazd(nr=2, km=30, okno_od=okno_a),
        _przejazd(nr=1, km=30, okno_od=okno_a),
        _przejazd(nr=1, km=30, okno_od=okno_b),
        _przejazd(nr=2, km=30, okno_od=okno_b),
    )
    obliczenie = _oblicz(_przebieg(przejazdy))
    assert obliczenie.ustalenie("numery_rosnace").wartosc is False
    assert _kompletna(obliczenie) is False


# --- Kilometrówka: przykłady H-01 do H-05 ---


def test_h01_potwierdzona_31_05_koszt_dozwolony() -> None:
    assert _kilometrowka(date(2026, 5, 31)) is True


def test_h02_potwierdzona_30_05_koszt_niedozwolony() -> None:
    assert _kilometrowka(date(2026, 5, 30)) is False


def test_h03_potwierdzona_1_06_koszt_dozwolony() -> None:
    assert _kilometrowka(date(2026, 6, 1)) is True


def test_h04_brak_potwierdzenia_koszt_niedozwolony() -> None:
    assert _kilometrowka(None) is False


def test_h05_bez_ewidencji_koszt_niedozwolony() -> None:
    assert _kilometrowka(date(2026, 5, 31), ewidencja_jest=False) is False


# --- Usługa: U-35 i U-36 na bazie tymczasowej ---


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "pojazd.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


def _pojazd(k: Kontekst, nr: str = "WA00001") -> int:
    return vat_pojazd.zapisz_pojazd(
        k,
        ZapiszPojazd(
            nr_rejestracyjny=nr,
            nazwa="Skoda Octavia",
            prywatny=False,
            podstawa=PodstawaPelnego.BRAK,
            pierwszy_wydatek=None,
        ),
    )


def _rozpocznij(k: Kontekst, pojazd_id: int) -> None:
    kpir_pojazd.rozpocznij_ewidencje(
        k, RozpocznijEwidencje(pojazd_id=pojazd_id, od=date(2026, 1, 1), stan_km=10_000)
    )


def _dodaj(k: Kontekst, pojazd_id: int, dzien: date, km: int) -> int:
    return kpir_pojazd.dodaj_przejazd(
        k,
        DodajPrzejazd(
            pojazd_id=pojazd_id,
            dzien=dzien,
            cel="Dostawa",
            skad="Warszawa",
            dokad="Łódź",
            km=km,
            osoba="Jan Kowalski",
            podatnik=True,
            udostepnienie=False,
            licznik_wydania=None,
            licznik_zwrotu=None,
        ),
    )


def test_u35_przejazd_poza_oknem_ewidencji_odmawia(k: Kontekst) -> None:
    pojazd_id = _pojazd(k)
    _rozpocznij(k, pojazd_id)
    with pytest.raises(Odmowa) as blad:
        _dodaj(k, pojazd_id, date(2025, 12, 31), km=70)
    assert blad.value.kod == "kpir.przejazd_poza_ewidencja"
    assert blad.value.pole == "dzien"


def test_u36_przejazd_120_km_i_jego_cofniecie_zeruja_km_wpisow(k: Kontekst) -> None:
    pojazd_id = _pojazd(k)
    _rozpocznij(k, pojazd_id)
    przejazd_id = _dodaj(k, pojazd_id, date(2026, 5, 10), km=120)
    kpir_pojazd.zapisz_licznik(k, ZapiszLicznik(pojazd_id=pojazd_id, dzien=date(2026, 5, 31), stan_km=10_120))

    wynik = kpir_pojazd.pokaz_przebieg(k, pojazd_id, MAJ)
    assert wynik.obliczenie.kwota("km_wpisy").wartosc == Decimal("120")

    kpir_pojazd.cofnij_przejazd(k, CofnijPrzejazd(przejazd_id=przejazd_id, powod="Pomyłka"))
    wynik = kpir_pojazd.pokaz_przebieg(k, pojazd_id, MAJ)
    assert wynik.obliczenie.kwota("km_wpisy").wartosc == Decimal("0")


def test_przejazd_cofniety_dwa_razy_odmawia(k: Kontekst) -> None:
    pojazd_id = _pojazd(k)
    _rozpocznij(k, pojazd_id)
    przejazd_id = _dodaj(k, pojazd_id, date(2026, 5, 10), km=70)
    kpir_pojazd.cofnij_przejazd(k, CofnijPrzejazd(przejazd_id=przejazd_id, powod="Pomyłka"))
    with pytest.raises(Odmowa) as blad:
        kpir_pojazd.cofnij_przejazd(k, CofnijPrzejazd(przejazd_id=przejazd_id, powod="Znowu"))
    assert blad.value.kod == "kpir.przejazd_nie_czynny"


def test_dwa_okna_w_jednym_okresie_numeruja_sie_osobno(k: Kontekst) -> None:
    # Okno pierwsze 1.01 do 20.05, drugie od 21.05. Każde zaczyna numerację od 1. Licznik 10 000 do 10 120.
    pojazd_id = _pojazd(k)
    kpir_pojazd.rozpocznij_ewidencje(
        k, RozpocznijEwidencje(pojazd_id=pojazd_id, od=date(2026, 1, 1), stan_km=10_000)
    )
    _dodaj(k, pojazd_id, date(2026, 5, 10), km=70)
    kpir_pojazd.zakoncz_ewidencje(
        k, ZakonczEwidencje(pojazd_id=pojazd_id, dzien=date(2026, 5, 20), stan_km=10_070)
    )
    kpir_pojazd.rozpocznij_ewidencje(
        k, RozpocznijEwidencje(pojazd_id=pojazd_id, od=date(2026, 5, 21), stan_km=10_070)
    )
    _dodaj(k, pojazd_id, date(2026, 5, 25), km=50)
    kpir_pojazd.zapisz_licznik(k, ZapiszLicznik(pojazd_id=pojazd_id, dzien=date(2026, 5, 31), stan_km=10_120))

    wynik = kpir_pojazd.pokaz_przebieg(k, pojazd_id, MAJ)
    assert [przejazd.nr for przejazd in wynik.wiersze] == [1, 1]
    assert wynik.obliczenie.kwota("km_wpisy").wartosc == Decimal("120")
    assert wynik.obliczenie.ustalenie("numery_rosnace").wartosc is True


def test_rozpocznij_dla_nieistniejacego_pojazdu_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _rozpocznij(k, 999)
    assert blad.value.kod == "vat.pojazd_nie_istnieje"


def test_kazdy_pojazd_ewidencji_ma_wiersz_w_vat_pojazd(k: Kontekst) -> None:
    pojazd_id = _pojazd(k)
    _rozpocznij(k, pojazd_id)
    (bez_wiersza,) = k.conn.execute(
        "SELECT COUNT(*) FROM pojazd_ewidencja AS e WHERE NOT EXISTS "
        "(SELECT 1 FROM vat_pojazd AS v WHERE v.id = e.pojazd_id)"
    ).fetchone()
    assert bez_wiersza == 0


def test_dostepnosc_przebiegu_dla_firmy_zwolnionej_niedotyczy(k: Kontekst) -> None:
    dostepnosc = kpir_pojazd.dostepnosc_przebiegu(k, date(2026, 5, 31))
    assert dostepnosc.stan is Stan.NIE_DOTYCZY
    assert dostepnosc.odmowa is not None
    assert dostepnosc.odmowa.kod == "kpir.ewidencja_vat_niepotrzebna"


def test_operacje_pojazdu_maja_klucze_z_kroku() -> None:
    klucze = {operacja.klucz for operacja in operacje_pojazd.OPERACJE}
    assert klucze == {
        "kpir.pojazd_rozpocznij",
        "kpir.pojazd_zakoncz",
        "kpir.pojazd_licznik",
        "kpir.pojazd_przejazd",
        "kpir.pojazd_przejazd_cofnij",
        "kpir.pojazd_potwierdz",
        "kpir.pojazd_przebieg",
    }
