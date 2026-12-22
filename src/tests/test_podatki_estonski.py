"""Estoński CIT: reguły czyste (stawki, zaokrąglenia, terminy, warunki) i deklaracja CIT-8E zwalidowana schematem.

Wartości oczekiwane są policzone ręcznie z przepisu, nie z kodu:

* 125,05 zł × 10 % = 12,505 zł → 13 zł (połowa w górę), czyli 1300 gr;
* 12 345,67 zł × 20 % = 2 469,134 zł → 2 469 zł;
* 10 000 zł ryczałtu od zysku, udział 100 %, stawka 10 %: pomniejszenie PIT 90 % × 10 000 = 9 000 zł;
* udział 50 %, ryczałt 20 % od 10 000 zł: 70 % × 5 000 zł = 3 500 zł;
* ukryte zyski z 15.03.2027 (poniedziałek): 20. dnia następnego miesiąca to 20.04.2027 (wtorek);
* podział z uchwały 2027 płaci się do 31.03.2028 (piątek, nie dzień wolny);
* koniec pierwszego miesiąca 1.02.2027 to 28.02.2027.

MUTACJA-DOWOD: zmiana `podatek_okresu_grosze` na `ROUND_HALF_EVEN` czerwieni
`test_zaokraglenie_polowa_idzie_w_gore`; zmiana `pomniejszenie_pit_grosze` na 100 % czerwieni
`test_pomniejszenie_pit_90_i_70_procent`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import cit8e_xml
from eliczydlo.podatki import estonski as podatki_estonski
from eliczydlo.jpk.kr_pd import Podmiot, Siedziba

SCHEMATY = Path(__file__).resolve().parents[1] / "eliczydlo" / "core" / "schematy_xsd"


def test_stawki_zaleza_od_statusu_art_28o():
    assert podatki_estonski.stawka("maly", date(2027, 6, 1)) == Decimal("0.10")
    assert podatki_estonski.stawka("rozpoczynajacy", date(2027, 6, 1)) == Decimal("0.10")
    assert podatki_estonski.stawka("pozostaly", date(2027, 6, 1)) == Decimal("0.20")


def test_nieznany_status_stawki_to_odmowa():
    with pytest.raises(PodatkiError) as blad:
        podatki_estonski.stawka("zgadniete", date(2027, 6, 1))
    assert blad.value.kod == "podatki.estonski_status"


def test_zaokraglenie_polowa_idzie_w_gore():
    # Podstawa 125,05 zł zaokrąglona do pełnych złotych to 125 zł; 10 % to 12,50 zł, połówka w górę → 13 zł
    # (przy ROUND_HALF_EVEN wyszłoby 12 zł, więc test pilnuje trybu zaokrąglenia).
    assert podatki_estonski.podatek_okresu_grosze(12505, "maly", date(2027, 6, 1)) == 1300


def test_podatek_ryczaltu_20_procent_zaokragla_do_zlotych():
    # 12 345,67 zł × 20 % = 2 469,134 zł → 2 469 zł
    assert podatki_estonski.podatek_okresu_grosze(1234567, "pozostaly", date(2027, 6, 1)) == 246900
    # Ręcznie: 1 004,60 zł zaokrąglone do podstawy 1 005 zł, 10 % to 100,50 zł, w górę do 101 zł.
    assert podatki_estonski.podatek_okresu_grosze(100460, "maly", date(2027, 6, 1)) == 10100


def test_pomniejszenie_pit_90_i_70_procent():
    # ryczałt 10 000 zł, udział 100 %, stawka 10 %: 90 % × 10 000 = 9 000 zł
    assert podatki_estonski.pomniejszenie_pit_grosze(1000000, 10000, "maly", date(2027, 6, 1)) == 900000
    # ryczałt 10 000 zł, udział 50 %, stawka 20 %: 70 % × 5 000 zł = 3 500 zł
    assert podatki_estonski.pomniejszenie_pit_grosze(1000000, 5000, "pozostaly", date(2027, 6, 1)) == 350000


def test_koniec_pierwszego_miesiaca_lutego_2027():
    assert podatki_estonski.koniec_pierwszego_miesiaca(date(2027, 2, 1)) == date(2027, 2, 28)


def test_termin_zawiadomienia_z_niedzieli_przesuwa_sie_na_poniedzialek():
    # 31.01.2027 to niedziela: art. 12 § 5 OP przenosi termin na poniedziałek 1.02.2027.
    assert podatki_estonski.termin_zawiadomienia(date(2027, 1, 1)) == date(2027, 2, 1)


def test_zawiadomienie_z_pierwszego_dnia_roboczego_po_weekendzie_przechodzi():
    podatki_estonski.sprawdz_termin_zawiadomienia(date(2027, 1, 1), date(2027, 2, 1))


def test_zawiadomienie_po_przesunietym_terminie_odmawia():
    # Termin to 1.02.2027, więc 2.02.2027 (wtorek) jest po terminie.
    with pytest.raises(PodatkiError) as blad:
        podatki_estonski.sprawdz_termin_zawiadomienia(date(2027, 1, 1), date(2027, 2, 2))
    assert blad.value.kod == "podatki.estonski_zaw_po_terminie"


def test_zawiadomienie_w_ostatnim_dniu_miesiaca_przechodzi():
    podatki_estonski.sprawdz_termin_zawiadomienia(date(2027, 1, 1), date(2027, 1, 31))


def test_wybor_w_trakcie_roku_odmawia_bo_art_28j_ust_5_uchylony():
    with pytest.raises(PodatkiError) as blad:
        podatki_estonski.sprawdz_wybor_w_roku(date(2027, 6, 1), None)
    assert blad.value.kod == "podatki.estonski_wybor_w_roku"


def test_wybor_od_1_stycznia_i_od_dnia_rozpoczecia_przechodzi():
    podatki_estonski.sprawdz_wybor_w_roku(date(2027, 1, 1), None)
    podatki_estonski.sprawdz_wybor_w_roku(date(2027, 6, 1), date(2027, 6, 1))


def test_rozpoczynajacy_tylko_w_roku_rozpoczecia_dzialalnosci():
    with pytest.raises(PodatkiError) as blad:
        podatki_estonski.sprawdz_status_stawki("rozpoczynajacy", date(2027, 1, 1), date(2026, 3, 1))
    assert blad.value.kod == "podatki.estonski_rozpoczynajacy"


def test_warunek_niespelniony_jest_wskazany_po_kodzie():
    odpowiedzi = {o.kod: True for o in podatki_estonski.OSWIADCZENIA}
    odpowiedzi["zatrudnienie_lub_wydatki"] = False
    assert [
        o.kod
        for o in podatki_estonski.niespelnione(odpowiedzi, okres_od=date(2029, 1, 1), data_rozpoczecia=date(2026, 3, 15))
    ] == ["zatrudnienie_lub_wydatki"]


def test_brak_odpowiedzi_liczy_sie_jako_niespelniony_warunek():
    odpowiedzi = {o.kod: True for o in podatki_estonski.OSWIADCZENIA if o.kod != "brak_sprawozdan_msr"}
    assert [
        o.kod
        for o in podatki_estonski.niespelnione(odpowiedzi, okres_od=date(2029, 1, 1), data_rozpoczecia=date(2026, 3, 15))
    ] == ["brak_sprawozdan_msr"]


def test_zatrudnienie_nie_dotyczy_roku_rozpoczecia_i_dwoch_kolejnych_lat():
    # Art. 28j ust. 2 pkt 2: start 15.03.2026, warunek nie dotyczy 2026, 2027 i 2028, dotyczy od 2029. „Nie” w tych
    # latach go nie blokuje, bez względu na status stawki (także „maly” w roku startu).
    odpowiedzi = {o.kod: True for o in podatki_estonski.OSWIADCZENIA}
    odpowiedzi["zatrudnienie_lub_wydatki"] = False
    start = date(2026, 3, 15)
    assert podatki_estonski.niespelnione(odpowiedzi, okres_od=date(2026, 3, 15), data_rozpoczecia=start) == ()
    assert podatki_estonski.niespelnione(odpowiedzi, okres_od=date(2028, 1, 1), data_rozpoczecia=start) == ()
    assert [
        o.kod for o in podatki_estonski.niespelnione(odpowiedzi, okres_od=date(2029, 1, 1), data_rozpoczecia=start)
    ] == ["zatrudnienie_lub_wydatki"]


def test_zatrudnienie_bez_daty_rozpoczecia_wymaga_odpowiedzi():
    odpowiedzi = {o.kod: True for o in podatki_estonski.OSWIADCZENIA}
    odpowiedzi["zatrudnienie_lub_wydatki"] = False
    assert [
        o.kod
        for o in podatki_estonski.niespelnione(odpowiedzi, okres_od=date(2026, 3, 15), data_rozpoczecia=None)
    ] == ["zatrudnienie_lub_wydatki"]


def test_w_roku_rozpoczecia_inne_warunki_nadal_wymagane():
    odpowiedzi = {o.kod: True for o in podatki_estonski.OSWIADCZENIA if o.kod != "zatrudnienie_lub_wydatki"}
    start = date(2026, 3, 15)
    assert podatki_estonski.niespelnione(odpowiedzi, okres_od=start, data_rozpoczecia=start) == ()
    odpowiedzi["brak_sprawozdan_msr"] = False
    assert [
        o.kod for o in podatki_estonski.niespelnione(odpowiedzi, okres_od=start, data_rozpoczecia=start)
    ] == ["brak_sprawozdan_msr"]


def test_nieznany_warunek_to_odmowa():
    with pytest.raises(PodatkiError) as blad:
        podatki_estonski.oswiadczenie("zgadniety_warunek")
    assert blad.value.kod == "podatki.estonski_nieznany_warunek"


def test_termin_ukrytych_zyskow_20_dnia_nastepnego_miesiaca():
    assert podatki_estonski.termin_ukrytych_zyskow(date(2027, 3, 15)) == date(2027, 4, 20)


def test_termin_podzialu_do_konca_trzeciego_miesiaca_roku_po_uchwale():
    assert podatki_estonski.termin_podzialu(2027) == date(2028, 3, 31)


def _podmiot() -> Podmiot:
    siedziba = Siedziba(
        wojewodztwo="mazowieckie", powiat="Warszawa", gmina="Warszawa", miejscowosc="Warszawa",
        kod_pocztowy="00-001", nr_domu="1", ulica="Testowa", nr_lokalu=None,
    )
    return Podmiot(nip="1234567890", nazwa="Testowa Sp. z o.o.", regon=None, siedziba=siedziba,
                   osoba_odpowiedzialna="Jan Kowalski")


def _dane(**zmiany) -> cit8e_xml.DaneCit8E:
    dane = {
        "rok": 2027, "status_stawki": "maly", "podmiot": _podmiot(), "kod_urzedu": "0202",
        "imie": "Jan", "nazwisko": "Kowalski", "data_wypelnienia": date(2028, 1, 10),
        "podzial_grosze": 10000000, "podzial_ryczalt_grosze": 1000000, "podzial_zaplacono_grosze": 0,
        "miesiace": (cit8e_xml.MiesiacCit8E(numer=3, dochod_grosze=50000000, ryczalt_grosze=5000000,
                                            zaplacono_grosze=0),),
    }
    dane.update(zmiany)
    return cit8e_xml.DaneCit8E(**dane)


def test_cit8e_przechodzi_schemat_mf_i_niesie_kontakt_i_sumy():
    xml = cit8e_xml.buduj_xml(_dane(), data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
                              katalog_xsd=SCHEMATY)
    assert b"<P_22>1</P_22>" in xml          # mały podatnik
    assert b"<P_23>2</P_23>" in xml          # nie rozpoczynający
    assert b"<P_31>10000</P_31>" in xml      # należny ryczałt od podziału, zł
    assert b"<P_38>10000</P_38>" in xml      # do zapłaty
    assert b"<P_50>500000.00</P_50>" in xml  # III miesiąc: dochód z groszami
    assert b"<P_224>Jan</P_224>" in xml
    assert b"<P_225>Kowalski</P_225>" in xml
    assert b"<P_226>2028-01-10</P_226>" in xml


def test_cit8e_rozpoczynajacy_zaznacza_p_23():
    xml = cit8e_xml.buduj_xml(_dane(status_stawki="rozpoczynajacy"), data_od=date(2027, 1, 1),
                              data_do=date(2027, 12, 31), katalog_xsd=SCHEMATY)
    assert b"<P_23>1</P_23>" in xml


def test_cit8e_nadplata_idzie_do_p_39_nie_do_zaplaty():
    xml = cit8e_xml.buduj_xml(
        _dane(podzial_zaplacono_grosze=1500000, miesiace=()),
        data_od=date(2027, 1, 1), data_do=date(2027, 12, 31), katalog_xsd=SCHEMATY,
    )
    assert b"<P_39>5000</P_39>" in xml
    assert b"<P_38>" not in xml


def test_cit8e_kwota_z_groszami_w_polu_pelnych_zlotych_odmawia():
    with pytest.raises(PodatkiError) as blad:
        cit8e_xml.buduj_xml(_dane(podzial_ryczalt_grosze=1000050), data_od=date(2027, 1, 1),
                            data_do=date(2027, 12, 31), katalog_xsd=SCHEMATY)
    assert blad.value.kod == "podatki.cit8e_grosze"


def test_cit8e_miesiac_spoza_roku_odmawia():
    with pytest.raises(PodatkiError) as blad:
        cit8e_xml.buduj_xml(
            _dane(miesiace=(cit8e_xml.MiesiacCit8E(numer=13, dochod_grosze=1, ryczalt_grosze=0,
                                                   zaplacono_grosze=0),)),
            data_od=date(2027, 1, 1), data_do=date(2027, 12, 31), katalog_xsd=SCHEMATY,
        )
    assert blad.value.kod == "podatki.cit8e_miesiac"
