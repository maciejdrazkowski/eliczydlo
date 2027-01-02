"""Kadry płac: zwolnienia z art. 21, regulaminy, badania wstępne i obowiązki z opisu kroku N06-place-3-2.

Oczekiwane wartości są przepisane z opisu kroku, a nie liczone usługą. Progi i terminy czytamy z danych, więc
test sprawdza też, że dane mają wartości z opisu. Osoby i firmy są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place.dane_kadry import (
    DaneBadan,
    DaneRegulaminow,
    DodajZwolnienie,
    ObowiazkiKadrowe,
    PunktArt21,
    ZwolnienieUmowy,
)
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, Kup, RodzajUmowy
from eliczydlo.moduly.place.reguly_kadry import WYBOR_BADAN, WYBOR_REGULAMINOW, sprawdz_zwolnienie
from eliczydlo.moduly.place.usluga_kadry import (
    dodaj_zwolnienie,
    obowiazki_kadrowe,
    wycofaj_zwolnienie,
    zwolnienia_umowy,
)
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "kadry.sqlite")
    yield replace(kontekst_testowy(polaczenie), przepisy=PRZEPISY)
    polaczenie.close()


def _osoba(k: Kontekst, imie: str) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowy",
            pesel=None,
            data_urodzenia=date(1980, 1, 1),
            kobieta=False,
            nip=None,
            rola=Rola.PRACOWNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _umowa_o_prace(k: Kontekst, osoba_id: int, od: date) -> int:
    """Umowa o pracę na cały etat, z wszystkimi składkami. Zwraca numer umowy."""
    return dodaj_umowe(
        k,
        DodajUmowe(
            osoba_id=osoba_id,
            rodzaj=RodzajUmowy.UMOWA_O_PRACE,
            kontrakt_menedzerski=False,
            od=od,
            do=None,
            wynagradzany=True,
            kup=Kup.PODSTAWOWE,
            pit2=False,
            pit2_platnikow=None,
            wniosek_31c=False,
            inny_tytul=None,
            inny_tytul_data=None,
            zarzad_inny_platnik=None,
            wymiar_licznik=1,
            wymiar_mianownik=1,
            norma_dobowa=None,
            dzielo_na_rzecz_pracodawcy=None,
            zwolnienie_fp=None,
            zwolnienie_fp_data=None,
            naleznosc_umowy=None,
            naleznosc_nieokreslona=False,
            dzialalnosc_oswiadczenie_data=None,
            skladki=WSZYSTKIE_SKLADKI,
        ),
    ).umowa_id


def _zwolnienie(
    umowa_id: int,
    punkt: PunktArt21,
    *,
    stosuj: bool | None = None,
    rok_od: int | None = None,
    rok_do: int | None = None,
    od: date = date(2026, 12, 1),
) -> DodajZwolnienie:
    # Domyślnie rezygnacja dla pkt 148, oświadczenie o stosowaniu dla pozostałych punktów.
    return DodajZwolnienie(
        umowa_id=umowa_id,
        punkt=punkt,
        stosuj=punkt is not PunktArt21.MLODZI_148 if stosuj is None else stosuj,
        rok_od=rok_od,
        rok_do=rok_do,
        od=od,
        do=None,
        data_oswiadczenia=date(2026, 11, 30),
    )


# Wartości z opisu kroku: progi, przerwa i lata ulgi.


@pytest.mark.parametrize(
    ("klucz", "oczekiwana"),
    [
        ("place.prog_regulamin_wynagradzania", Decimal(50)),
        ("place.prog_regulamin_mobbing", Decimal(10)),
        ("place.badania_przerwa", Decimal(30)),
        ("rdzen.ulga_powrot_lata", Decimal(4)),
    ],
)
def test_progi_i_przerwa_z_opisu(klucz: str, oczekiwana: Decimal) -> None:
    assert PRZEPISY.wartosc(klucz, date(2026, 11, 5)).wartosc == oczekiwana


@pytest.mark.parametrize(
    ("klucz", "zdarzenie", "oczekiwany"),
    [
        # 4.01.2027 plus 7 dni to 11.01.2027.
        ("place.termin_informacji_o_warunkach", date(2027, 1, 4), date(2027, 1, 11)),
        # Ustanie w 2027 roku plus 10 lat daje koniec roku 2037.
        ("place.termin_przechowania_akt", date(2027, 3, 15), date(2037, 12, 31)),
        # 5.11.2026 plus 6 miesięcy to 5.05.2027.
        ("place.termin_regulamin_mobbing", date(2026, 11, 5), date(2027, 5, 5)),
    ],
)
def test_terminy_kadrowe_z_opisu(klucz: str, zdarzenie: date, oczekiwany: date) -> None:
    assert PRZEPISY.termin(klucz, zdarzenie).dzien == oczekiwany


@pytest.mark.parametrize(
    ("zdarzenie", "oczekiwany"),
    [
        # Decyzja doręczona 10.07.2026 daje 10.08.2026.
        (date(2026, 7, 10), date(2026, 8, 10)),
        # Decyzja doręczona 15.07.2026 daje 15.08.2026, a to sobota i święto, więc 17.08.2026.
        (date(2026, 7, 15), date(2026, 8, 17)),
    ],
)
def test_miesiac_na_odwolanie_z_opisu(zdarzenie: date, oczekiwany: date) -> None:
    assert PRZEPISY.termin("place.zgloszenie_umowy_miesiac", zdarzenie).dzien == oczekiwany


# Regulaminy: progi 50 i 10, układ zbiorowy i reguły w regulaminie pracy.


@pytest.mark.parametrize(
    ("pracownicy", "uklad", "reguly", "wynagradzania", "mobbing", "termin_mobbing"),
    [
        pytest.param(9, False, False, False, False, None, id="ponizej-progow"),
        pytest.param(10, False, False, False, True, date(2027, 5, 5), id="prog-mobbingu"),
        pytest.param(49, False, False, False, True, date(2027, 5, 5), id="tuz-pod-progiem-50"),
        pytest.param(50, False, False, True, True, date(2027, 5, 5), id="prog-50-oba"),
        pytest.param(50, True, False, False, True, date(2027, 5, 5), id="uklad-zastepuje-wynagradzanie"),
        pytest.param(50, False, True, True, False, None, id="reguly-w-regulaminie-pracy"),
    ],
)
def test_regulaminy_z_progami(
    pracownicy: int,
    uklad: bool,
    reguly: bool,
    wynagradzania: bool,
    mobbing: bool,
    termin_mobbing: date | None,
) -> None:
    dzien = date(2026, 11, 5)
    obliczenie = policz(
        WYBOR_REGULAMINOW,
        DaneRegulaminow(pracownicy=pracownicy, uklad_zbiorowy=uklad, reguly_w_regulaminie_pracy=reguly),
        cechy=JDG,
        na_dzien=dzien,
        przepisy=PRZEPISY,
    )
    assert obliczenie.ustalenie("regulamin_wynagradzania").wartosc == wynagradzania
    assert obliczenie.ustalenie("regulamin_mobbing").wartosc == mobbing
    termin = obliczenie.termin("place.termin_regulamin_mobbing")
    assert (None if termin is None else termin.dzien) == termin_mobbing


# Badania wstępne: przerwa 30 dni liczona od ostatniego dnia poprzedniej umowy.


@pytest.mark.parametrize(
    ("dopuszczenie", "koniec", "to_samo", "orzeczenie", "wymagane", "wolno"),
    [
        pytest.param(date(2027, 1, 10), date(2026, 12, 20), True, None, False, True, id="w-przerwie"),
        pytest.param(date(2027, 1, 10), date(2026, 11, 1), True, None, True, False, id="po-przerwie"),
        pytest.param(date(2026, 12, 31), date(2026, 12, 1), True, None, False, True, id="ostatni-dzien-przerwy"),
        pytest.param(date(2027, 1, 1), date(2026, 12, 1), True, None, True, False, id="pierwszy-dzien-poza"),
        pytest.param(date(2027, 1, 10), date(2026, 12, 20), False, None, True, False, id="inne-stanowisko"),
        pytest.param(date(2027, 1, 10), None, False, None, True, False, id="brak-poprzedniej"),
        pytest.param(date(2027, 1, 10), date(2026, 11, 1), True, date(2027, 1, 9), True, True, id="orzeczenie-wczesniej"),
        pytest.param(date(2027, 1, 10), date(2026, 11, 1), True, date(2027, 1, 11), True, False, id="orzeczenie-pozniej"),
    ],
)
def test_badania_wstepne_z_przerwa_30_dni(
    dopuszczenie: date,
    koniec: date | None,
    to_samo: bool,
    orzeczenie: date | None,
    wymagane: bool,
    wolno: bool,
) -> None:
    dane = DaneBadan(
        dzien_dopuszczenia=dopuszczenie,
        koniec_poprzedniej=koniec,
        to_samo_stanowisko=to_samo,
        data_orzeczenia=orzeczenie,
    )
    obliczenie = policz(WYBOR_BADAN, dane, cechy=JDG, na_dzien=dopuszczenie, przepisy=PRZEPISY)
    assert obliczenie.ustalenie("badania_wymagane").wartosc == wymagane
    assert obliczenie.ustalenie("dopuszczenie").wartosc == wolno


# Zwolnienia z art. 21: odmowy reguły, zanim zapis trafi do bazy.


def test_mlodzi_bez_oswiadczenia_tylko_rezygnacja() -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_zwolnienie(_zwolnienie(1, PunktArt21.MLODZI_148, stosuj=True), 4)
    assert blad.value.kod == "place.zwolnienie_mlodzi"
    assert blad.value.pole == "punkt"


def test_powrot_wymaga_obu_lat() -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_zwolnienie(_zwolnienie(1, PunktArt21.POWROT_152, rok_od=None, rok_do=None), 4)
    assert blad.value.kod == "place.zwolnienie_rok_brak"


def test_pozostale_punkty_bez_lat() -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_zwolnienie(_zwolnienie(1, PunktArt21.RODZINA_153, rok_od=2027, rok_do=2028), 4)
    assert blad.value.kod == "place.zwolnienie_rok_brak"


def test_powrot_najwyzej_cztery_lata() -> None:
    # 2027 do 2030 to cztery kolejne lata, a 2027 do 2031 to pięć.
    sprawdz_zwolnienie(_zwolnienie(1, PunktArt21.POWROT_152, rok_od=2027, rok_do=2030), 4)
    with pytest.raises(Odmowa) as blad:
        sprawdz_zwolnienie(_zwolnienie(1, PunktArt21.POWROT_152, rok_od=2027, rok_do=2031), 4)
    assert blad.value.kod == "place.zwolnienie_rok"
    assert blad.value.pole == "rok_do"


# Usługa i baza: zapis, odczyt na dzień, wycofanie.


def test_zapis_odczyt_i_wycofanie(k: Kontekst) -> None:
    umowa_id = _umowa_o_prace(k, _osoba(k, "Anna"), date(2026, 11, 1))
    zwolnienie_id = dodaj_zwolnienie(
        k, _zwolnienie(umowa_id, PunktArt21.POWROT_152, rok_od=2027, rok_do=2030, od=date(2026, 12, 1))
    )
    oczekiwane = ZwolnienieUmowy(
        punkt=PunktArt21.POWROT_152,
        stosuj=True,
        rok_od=2027,
        rok_do=2030,
        data_oswiadczenia=date(2026, 11, 30),
    )
    assert zwolnienia_umowy(k, umowa_id, date(2027, 6, 1)) == (oczekiwane,)
    assert zwolnienia_umowy(k, umowa_id, date(2026, 11, 30)) == ()

    wycofaj_zwolnienie(k, zwolnienie_id)
    assert zwolnienia_umowy(k, umowa_id, date(2027, 6, 1)) == ()
    with pytest.raises(Odmowa) as blad:
        wycofaj_zwolnienie(k, zwolnienie_id)
    assert blad.value.kod == "place.brak_zwolnienia"


def test_rezygnacja_z_148_jest_czynna_bez_konca(k: Kontekst) -> None:
    umowa_id = _umowa_o_prace(k, _osoba(k, "Beata"), date(2026, 11, 1))
    dodaj_zwolnienie(k, _zwolnienie(umowa_id, PunktArt21.MLODZI_148, stosuj=False))
    wiersze = zwolnienia_umowy(k, umowa_id, date(2030, 1, 1))
    assert [(w.punkt, w.stosuj) for w in wiersze] == [(PunktArt21.MLODZI_148, False)]


def test_brak_umowy_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        dodaj_zwolnienie(k, _zwolnienie(999, PunktArt21.SENIOR_154))
    assert blad.value.kod == "place.brak_umowy"


def test_stosuj_niezgodne_z_punktem_to_odmowa_bazy(k: Kontekst) -> None:
    # Pkt 153 bez oświadczenia nie jest rezygnacją, więc baza odrzuca zapis, a usługa zwraca odmowę.
    umowa_id = _umowa_o_prace(k, _osoba(k, "Cezary"), date(2026, 11, 1))
    with pytest.raises(Odmowa) as blad:
        dodaj_zwolnienie(k, _zwolnienie(umowa_id, PunktArt21.RODZINA_153, stosuj=False))
    assert blad.value.kod == "place.zwolnienie_dane"


def test_obowiazki_na_dzien_dopuszczenia(k: Kontekst) -> None:
    dzien = date(2027, 1, 4)
    lista = obowiazki_kadrowe(
        k,
        ObowiazkiKadrowe(dzien=dzien, uklad_zbiorowy=False, reguly_w_regulaminie_pracy=False),
    )
    terminy = {w.obowiazek: w.termin for w in lista.wiersze}
    assert terminy["Informacja o warunkach zatrudnienia"] == date(2027, 1, 11)
    assert terminy["Przechowywanie akt osobowych"] == date(2037, 12, 31)
    # Bez pracowników na umowie o pracę nie ma regulaminów do pokazania.
    assert "Regulamin wynagradzania" not in {w.obowiazek for w in lista.wiersze}


def test_obowiazki_z_progiem_mobbingu(k: Kontekst) -> None:
    dzien = date(2027, 1, 4)
    for numer in range(10):
        _umowa_o_prace(k, _osoba(k, f"Osoba{numer}"), date(2026, 12, 1))
    lista = obowiazki_kadrowe(
        k,
        ObowiazkiKadrowe(dzien=dzien, uklad_zbiorowy=False, reguly_w_regulaminie_pracy=False),
    )
    terminy = {w.obowiazek: w.termin for w in lista.wiersze}
    assert terminy["Regulamin przeciwdziałania mobbingowi"] == date(2027, 5, 5)
    assert "Regulamin wynagradzania" not in terminy
