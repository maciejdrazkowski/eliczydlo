"""Import towarów w deklaracji (art. 33a ustawy o VAT): warunki, termin korekty, odmowy i operacja sprawdzenia.

Oczekiwane wartości są policzone ręcznie z tekstu art. 33a ustawy o VAT (DU/2004/535, t.j. DU/2026/1263)
oraz z brzmienia od 1.01.2027 według DU/2026/1270 art. 1 pkt 11.
Daty i wyniki zapisane w testach nie są wyliczone funkcją testowaną.
"""

from __future__ import annotations

from dataclasses import fields, replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.vat import usluga
from eliczydlo.moduly.vat.dane_import import DaneImportu33a
from eliczydlo.moduly.vat.operacje import OPERACJE
from eliczydlo.moduly.vat.reguly_import import WYBOR_IMPORT_W_DEKLARACJI
from eliczydlo.moduly.vat.usluga_import import czy_w_deklaracji
from eliczydlo.operacje.deklaracja import Skutek, WynikKarta
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
CZYNNY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
ZWOLNIONY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)


def _dane(
    dlug_celny: date,
    zaswiadczenia: date | None = None,
    *,
    oswiadczenie: bool = False,
    dokumenty_u_naczelnika: bool = False,
    przedstawiciel: bool = False,
    aeo_lub_uproszczenie: bool = False,
    przedstawiciel_uzupelnienie_lub_zamkniecie: bool = False,
) -> DaneImportu33a:
    return DaneImportu33a(
        dlug_celny=dlug_celny,
        zaswiadczenia=zaswiadczenia,
        oswiadczenie=oswiadczenie,
        dokumenty_u_naczelnika=dokumenty_u_naczelnika,
        przedstawiciel=przedstawiciel,
        aeo_lub_uproszczenie=aeo_lub_uproszczenie,
        przedstawiciel_uzupelnienie_lub_zamkniecie=przedstawiciel_uzupelnienie_lub_zamkniecie,
    )


def _licz(d: DaneImportu33a, cechy: Cechy = CZYNNY) -> Obliczenie:
    return policz(WYBOR_IMPORT_W_DEKLARACJI, d, cechy=cechy, na_dzien=d.dlug_celny, przepisy=PRZEPISY)


def _kontekst(tmp_path: Path, cechy: Cechy) -> Kontekst:
    k = kontekst_testowy(baza_testowa(tmp_path / "firma.sqlite"))
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma, przepisy=PRZEPISY)


# Zaświadczenie z 15.01.2027 jest dokładnie 6 miesięcy przed importem, więc jeszcze się liczy.
def test_zaswiadczenie_rowno_6_miesiecy_przed_importem_wystarcza() -> None:
    d = _dane(date(2027, 7, 15), date(2027, 1, 15), przedstawiciel=True)
    o = _licz(d)
    assert czy_w_deklaracji(o) is True
    # Lipiec plus 4 miesiące to listopad, który ma 30 dni, więc korekta do 30.11.2027.
    assert o.termin("vat.import_korekta").dzien == date(2027, 11, 30)


# Zaświadczenie z 14.01.2027 jest o dzień za stare przy imporcie z 15.07.2027.
def test_zaswiadczenie_o_dzien_za_stare_nie_wystarcza() -> None:
    d = _dane(date(2027, 7, 15), date(2027, 1, 14), przedstawiciel=True)
    assert czy_w_deklaracji(_licz(d)) is False


# Ten sam import nie wchodzi do deklaracji, więc korekty z ust. 6a nie ma i operacja mówi o urzędzie celnym.
def test_import_poza_deklaracja_nie_ma_terminu_i_zdanie_mowi_o_urzedzie() -> None:
    d = _dane(date(2027, 7, 15), date(2027, 1, 14), przedstawiciel=True)
    o = _licz(d)
    assert czy_w_deklaracji(o) is False
    assert o.termin("vat.import_korekta") is None
    operacja = next(x for x in OPERACJE if x.klucz == "vat.import_sprawdz")
    karta = operacja.wynik
    assert isinstance(karta, WynikKarta)
    assert karta.zdanie(o) == (
        "Import nie zostanie rozliczony w deklaracji. Zapłać VAT w urzędzie celnym albo uzupełnij dokumenty."
    )


def test_zapis_bez_warunkow_odmawia_na_polu_import_33a(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, CZYNNY)
    d = _dane(date(2027, 7, 15), date(2027, 1, 14), przedstawiciel=True)
    with pytest.raises(Odmowa) as info:
        usluga.wymagaj_importu(k, d)
    assert info.value.kod == "vat.import_bez_warunkow"
    assert info.value.pole == "import_33a"
    assert info.value.komunikat == "Nie spełniono warunków rozliczenia importu w deklaracji."


# Samo oświadczenie z art. 33a ust. 2a zastępuje zaświadczenie.
def test_samo_oswiadczenie_wystarcza() -> None:
    d = _dane(date(2027, 7, 15), date(2027, 1, 14), oswiadczenie=True, przedstawiciel=True)
    assert czy_w_deklaracji(_licz(d)) is True


# Bez przedstawiciela wystarcza status AEO (art. 33a ust. 2d).
def test_aeo_zastepuje_przedstawiciela() -> None:
    d = _dane(date(2027, 7, 15), date(2027, 1, 14), oswiadczenie=True, aeo_lub_uproszczenie=True)
    assert czy_w_deklaracji(_licz(d)) is True


# Dług celny 15.01.2027: korekta przypada na koniec maja, po miesiącach luty, marzec, kwiecień i maj.
def test_korekta_do_konca_maja_przy_dlugu_w_styczniu() -> None:
    d = _dane(date(2027, 1, 15), oswiadczenie=True, przedstawiciel=True)
    # Styczeń plus 4 miesiące to maj, który ma 31 dni, więc korekta do 31.05.2027.
    assert _licz(d).termin("vat.import_korekta").dzien == date(2027, 5, 31)


# Firma zwolniona z VAT nie rozlicza importu w deklaracji.
def test_firma_zwolniona_nie_rozlicza_importu() -> None:
    d = _dane(date(2027, 7, 15), oswiadczenie=True, przedstawiciel=True)
    with pytest.raises(Odmowa) as info:
        _licz(d, ZWOLNIONY)
    assert info.value.kod == "vat.import_zwolniony"
    assert info.value.komunikat == "Firma zwolniona z VAT nie rozlicza importu w deklaracji."
    assert info.value.co_dalej == "Zapłać VAT w urzędzie celnym."


def test_usluga_zwolniona_firma_dostaje_odmowe_import_zwolniony(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, ZWOLNIONY)
    d = _dane(date(2027, 7, 15), oswiadczenie=True, przedstawiciel=True)
    with pytest.raises(Odmowa) as info:
        usluga.sprawdz_import(k, d)
    assert info.value.kod == "vat.import_zwolniony"


# Dokumenty u naczelnika bez przedstawiciela i bez AEO nie wystarczają.
def test_dokumenty_u_naczelnika_bez_przedstawiciela_i_aeo_nie_wystarcza() -> None:
    d = _dane(date(2027, 7, 15), dokumenty_u_naczelnika=True)
    assert czy_w_deklaracji(_licz(d)) is False


# Najstarszy dzień tabeli to 1.02.2026, a korekta przypada na koniec czerwca.
def test_najstarszy_dzien_tabeli_1_02_2026() -> None:
    d = _dane(date(2026, 2, 1), oswiadczenie=True, przedstawiciel=True)
    o = _licz(d)
    assert czy_w_deklaracji(o) is True
    # Luty plus 4 miesiące to czerwiec, który ma 30 dni, więc korekta do 30.06.2026.
    assert o.termin("vat.import_korekta").dzien == date(2026, 6, 30)


def test_dzien_przed_1_02_2026_nie_ma_reguly() -> None:
    d = _dane(date(2026, 1, 31), oswiadczenie=True, przedstawiciel=True)
    with pytest.raises(Odmowa) as info:
        _licz(d)
    assert info.value.kod == "przepisy.brak_reguly"


# Ostatni dzień przed zmianą: zgłoszenie celne przedstawiciela nadal wystarcza, korekta do 30.04.2027.
def test_zgloszenie_celne_przedstawiciela_do_31_12_2026() -> None:
    d = _dane(date(2026, 12, 31), oswiadczenie=True, przedstawiciel=True)
    o = _licz(d)
    assert czy_w_deklaracji(o) is True
    # Grudzień plus 4 miesiące to kwiecień, więc korekta do 30.04.2027.
    assert o.termin("vat.import_korekta").dzien == date(2027, 4, 30)


# Ten sam stan faktyczny co wyżej: zgłoszenie uzupełniające albo rozliczenie zamknięcia przez przedstawiciela
# nie liczą się przy imporcie 31.12.2026, bo art. 33a ust. 2 pkt 3 mówił wtedy tylko o zgłoszeniach celnych.
def test_zgloszenie_uzupelniajace_albo_rozliczenie_zamkniecia_do_31_12_2026_nie_wystarcza() -> None:
    d = _dane(
        date(2026, 12, 31),
        oswiadczenie=True,
        przedstawiciel_uzupelnienie_lub_zamkniecie=True,
    )
    assert czy_w_deklaracji(_licz(d)) is False


# Ten sam stan faktyczny dzień później: od 1.01.2027 zgłoszenie uzupełniające albo rozliczenie zamknięcia liczą się.
def test_zgloszenie_uzupelniajace_albo_rozliczenie_zamkniecia_od_1_01_2027_wystarcza() -> None:
    d = _dane(
        date(2027, 1, 1),
        oswiadczenie=True,
        przedstawiciel_uzupelnienie_lub_zamkniecie=True,
    )
    assert czy_w_deklaracji(_licz(d)) is True


# Warunek przedstawiciela od 1.01.2027: bez przedstawiciela, AEO i uproszczenia import nie wchodzi do deklaracji.
def test_bez_przedstawiciela_i_aeo_od_1_01_2027_nie_wystarcza() -> None:
    d = _dane(date(2027, 1, 1), oswiadczenie=True)
    assert czy_w_deklaracji(_licz(d)) is False


# Zaświadczenie z 1.07.2026 jest dokładnie 6 miesięcy przed importem z 1.01.2027, więc się liczy.
def test_zaswiadczenie_rowno_6_miesiecy_przed_1_01_2027() -> None:
    d = _dane(date(2027, 1, 1), date(2026, 7, 1), przedstawiciel=True)
    assert czy_w_deklaracji(_licz(d)) is True


# Zaświadczenie z 30.06.2026 jest o dzień za stare przy imporcie z 1.01.2027.
def test_zaswiadczenie_o_dzien_za_stare_przed_1_01_2027() -> None:
    d = _dane(date(2027, 1, 1), date(2026, 6, 30), przedstawiciel=True)
    assert czy_w_deklaracji(_licz(d)) is False


# Dług celny 1.01.2027: korekta do 31.05.2027, po lutym, marcu, kwietniu i maju.
def test_korekta_przy_dlugu_1_01_2027_do_31_05_2027() -> None:
    d = _dane(date(2027, 1, 1), oswiadczenie=True, przedstawiciel=True)
    assert _licz(d).termin("vat.import_korekta").dzien == date(2027, 5, 31)


def test_operacja_sprawdz_jest_odczytem_z_polami_danych_importu() -> None:
    operacja = next(o for o in OPERACJE if o.klucz == "vat.import_sprawdz")
    assert operacja.skutek is Skutek.ODCZYT
    assert operacja.polecenie is DaneImportu33a
    assert tuple(p.nazwa for p in operacja.pola) == tuple(f.name for f in fields(DaneImportu33a))
