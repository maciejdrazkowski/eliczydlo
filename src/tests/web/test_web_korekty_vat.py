"""Korekty odliczenia VAT na stronie „VAT i JPK”: pojazd (art. 86a), zmiana przeznaczenia
środka (art. 91 ust. 7a) i ulga na złe długi (art. 89a).

Strona woła te same funkcje co CLI `korekty-vat` i okno (`klienci.polecenia`), więc wiersz
zapisany z formularza jest wierszem, który zapisałoby polecenie. Zwrot nadwyżki przy JPK_V7M
przechodzi przez tę samą walidację co CLI: nieznany kod to odmowa przed generacją.

MUTACJA-DOWOD: w `web/trasy/vat_jpk.py::korekty_pojazd` zamiana `ewidencja_przebiegu=bool(przebieg)` na `False`
czerwieni `test_pojazd_z_formularza_z_podstawami_zapisuje_kolumny_i_srodek` (formularz wysyła `przebieg`, a wiersz
`rejestr_vat_pojazd` ma `ewidencja_przebiegu = 1`). `test_pojazd_z_formularza_zapisuje_wiersz_rejestru` nie wysyła
`przebieg`, więc tej mutacji nie łapie: pilnuje udziału i samego zapisu wiersza.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.core import zegar
from eliczydlo.uslugi import korekty_vat
from tests.conftest import kontekst_testowy, oznacz_profil_vat
from tests.test_rejestr_vat_model import (
    _dodaj_fakture_sprzedazy,
    _dodaj_fakture_zakupu,
    plik_xml_zakupu,
    zasiej_obrot_roku_poprzedniego,
)
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import TOKEN


def _zakup_srodka(baza, netto: str, vat: str, data: str, prawo: str = "brak") -> int:
    faktura = _dodaj_fakture_zakupu(baza, netto=netto, vat=vat, data=data, przyjecie_ksef=data)
    rv.zasilanie_zakup(baza, faktura, prawo_do_odliczenia=prawo, srodek_trwaly=True)
    return faktura


def _zakup_bez_zrodla(baza, data: str) -> int:
    # Zakup częściowy sprzed migracji 0407: źródło puste, zapis bez źródła odmawia, więc pusty wiersz robi UPDATE.
    faktura = _dodaj_fakture_zakupu(baza, netto="1000.00", vat="230.00", data=data, przyjecie_ksef=data)
    rv.zasilanie_zakup(
        baza, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )
    baza.execute("UPDATE rejestr_vat_zakup SET podstawa_czesciowego = NULL WHERE faktura_zakupu_id = ?", (faktura,))
    baza.commit()
    return faktura


def test_lista_zrodla_na_stronie_pokazuje_zakup_bez_zrodla(klient, csrf_sesji, baza_ksiegowa):
    faktura = _zakup_bez_zrodla(baza_ksiegowa, "2027-01-04")

    odp = klient.get("/vat-jpk/korekty/zrodlo")

    assert odp.status_code == 200
    assert f"#{faktura}" in odp.text


@pokrywa_mutacje("uzupelnij_zrodlo_proporcji_vat")
def test_zrodlo_z_formularza_wpisuje_zrodlo_zakupu_bez_zrodla(klient, csrf_sesji, baza_ksiegowa):
    faktura = _zakup_bez_zrodla(baza_ksiegowa, "2027-01-04")

    odp = klient.post(
        "/vat-jpk/korekty/zrodlo",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "podstawa": "art90",
        },
    )

    assert odp.status_code == 200
    zrodla = baza_ksiegowa.execute(
        "SELECT podstawa_czesciowego FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchall()
    assert [tuple(z) for z in zrodla] == [("art90",)]


def _zakup_mk_sprzed_reguly(baza, data: str) -> int:
    """Wiersz zakupu od dostawcy na metodzie kasowej (P_16 = 1 w XML) zapisany przed regułą MK: `kasowa = 0`, bez
    DokumentZakupu. Ręcznie: 1000,00 zł netto i 230,00 zł VAT, pełne odliczenie."""
    faktura = _dodaj_fakture_zakupu(baza, netto="1000.00", vat="230.00", data=data, przyjecie_ksef=data)
    baza.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (plik_xml_zakupu(baza, f"mk-{faktura}", "1"), faktura)
    )
    baza.commit()
    rv.zasilanie_zakup(baza, faktura, prawo_do_odliczenia="pelne")
    baza.execute(
        "UPDATE rejestr_vat_zakup SET kasowa = 0, dokument_zakupu = NULL WHERE faktura_zakupu_id = ?", (faktura,)
    )
    baza.commit()
    return faktura


def test_lista_mk_na_stronie_pokazuje_zakup_bez_mk(klient, csrf_sesji, baza_ksiegowa):
    faktura = _zakup_mk_sprzed_reguly(baza_ksiegowa, "2027-01-04")

    odp = klient.get("/vat-jpk/korekty/mk")

    assert odp.status_code == 200
    assert f"--faktura-zakup {faktura}" in odp.text


@pokrywa_mutacje("uzupelnij_mk_zakupu_vat")
def test_mk_z_formularza_uzupelnia_wiersz_i_nie_przeladowuje_strony(klient, csrf_sesji, baza_ksiegowa):
    """POST uzupełnia MK i metodę kasową. Wynik ma ostrzeżenie o zapłacie, więc strona nie przeładowuje się sama
    (`HX-Refresh` zgubiłby zdanie), a kwoty i KPiR zostają."""
    faktura = _zakup_mk_sprzed_reguly(baza_ksiegowa, "2027-01-04")

    odp = klient.post(
        "/vat-jpk/korekty/mk",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "faktura_zakupu": str(faktura)},
    )

    assert odp.status_code == 200
    assert "Bez wpisanej zapłaty" in odp.text
    assert "HX-Refresh" not in odp.headers
    wiersze = baza_ksiegowa.execute(
        "SELECT kasowa, dokument_zakupu FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [(1, "MK")]


@pokrywa_mutacje("wpisz_pojazd_vat")
def test_pojazd_z_formularza_zapisuje_wiersz_rejestru(klient, csrf_sesji, baza_ksiegowa):
    zasiej_obrot_roku_poprzedniego(baza_ksiegowa, 2027)
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )

    odp = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "numer_pojazdu": "WA00001", "rodzaj_wiersza": "nabycie",
            "udzial": "50",
        },
    )

    assert odp.status_code == 200
    assert "Pojazd z faktury zakupu" in odp.text
    wiersze = baza_ksiegowa.execute(
        "SELECT udzial, przewoz_10_osob, ewidencja_przebiegu FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [("0.5", 0, 0)]


@pokrywa_mutacje("wpisz_pojazd_vat")
def test_pojazd_z_formularza_z_szacunkiem_zapisuje_zrodlo_szacunku(klient, csrf_sesji, baza_ksiegowa):
    # Bez obrotu 2026 szacunek 0,8 przy udziale 50 % odlicza 40 %: VAT 230 zł × 0,4 = 92 zł w K_43, źródło
    # szacunek_ust8. Pole `szacunek` idzie tą samą drogą co w oknie i w CLI.
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )

    odp = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "numer_pojazdu": "WA00001",
            "rodzaj_wiersza": "nabycie",
            "udzial": "50",
            "szacunek": "0,8",
        },
    )

    assert odp.status_code == 200
    assert "odliczenie 40 %" in odp.text
    assert "proporcja art. 90 80 %" in odp.text
    assert "szacunek z art. 90 ust. 8" in odp.text
    k_43, podstawa = baza_ksiegowa.execute(
        "SELECT k_43, podstawa_czesciowego FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()
    assert Decimal(str(k_43)) == Decimal("92.00")
    assert podstawa == "szacunek_ust8"


@pokrywa_mutacje("zapisz_dane_srodka_vat")
def test_dwa_kolejne_zapisy_danych_srodka_z_nowym_tokenem_oba_zapisane(klient, csrf_sesji, baza_ksiegowa):
    # Dwa środki z dwoma różnymi zestawami danych. Po pierwszym zapisie strona jest wczytywana ponownie i drugi
    # zapis idzie tokenem z tej strony, nie z odpowiedzi. Stary token został zużyty pierwszym zapisem.
    # Ręcznie: 100 000 zł netto i 23 000 zł VAT to nieruchomość (tak), a 5 000 zł netto i 1 150 zł VAT poniżej
    # progu 15 000 zł, bez rodzaju i z samym rokiem.
    pierwsza = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="100000.00", vat="23000.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    druga = _dodaj_fakture_zakupu(
        baza_ksiegowa, nr_ksef="KSEF-DRUGI-1", netto="5000.00", vat="1150.00", data="2027-01-05", przyjecie_ksef="2027-01-05"
    )
    for faktura in (pierwsza, druga):
        rv.zasilanie_zakup(
            baza_ksiegowa, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"),
            podstawa_czesciowego="art90", srodek_trwaly=True,
        )
    baza_ksiegowa.commit()

    pierwszy = klient.post(
        "/vat-jpk/korekty/dane-srodka",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "faktura_zakupu": str(pierwsza),
            "rok_oddania": "2027", "miesiac_oddania": "", "nieruchomosc": "tak",
        },
    )
    assert pierwszy.status_code == 200, pierwszy.text
    assert "Dane środka zapisane" in pierwszy.text
    strona = klient.get("/vat-jpk")
    assert strona.status_code == 200
    token = re.search(r'hx-post="/vat-jpk/korekty/dane-srodka".*?name="token_operacji" value="([^"]+)"', strona.text, re.DOTALL)
    # Środek do 15 000 zł zapisuje się bez rodzaju, więc przeglądarka nie może wymagać tego pola.
    rodzaj = re.search(r'<select id="korekty-dane-nieruchomosc"[^>]*>', strona.text)
    assert rodzaj is not None
    assert "required" not in rodzaj.group(0)
    assert token is not None
    nowy_token = token.group(1)
    assert nowy_token != TOKEN

    drugi = klient.post(
        "/vat-jpk/korekty/dane-srodka",
        data={
            "csrf": csrf_sesji, "token_operacji": nowy_token, "faktura_zakupu": str(druga),
            "rok_oddania": "2027", "miesiac_oddania": "", "nieruchomosc": "",
        },
    )
    assert drugi.status_code == 200, drugi.text
    assert "Dane środka zapisane" in drugi.text

    wiersze = baza_ksiegowa.execute(
        "SELECT faktura_zakupu_id, rok_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty ORDER BY faktura_zakupu_id"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [(pierwsza, 2027, 1), (druga, 2027, None)]


@pokrywa_mutacje("zapisz_dane_srodka_vat")
def test_dane_srodka_z_formularza_zapisuja_rok_i_rodzaj(klient, csrf_sesji, baza_ksiegowa):
    # Zakup 2027 za 100 000 zł netto i 23 000 zł VAT z częściowym odliczeniem: wartość powyżej 15 000 zł, więc
    # formularz podaje rok i rodzaj (tak). Ta sama usługa co CLI i okno.
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="100000.00", vat="23000.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    rv.zasilanie_zakup(
        baza_ksiegowa,
        faktura,
        prawo_do_odliczenia="czesciowe",
        proporcja=Decimal("0.5"),
        podstawa_czesciowego="art90",
        srodek_trwaly=True,
    )
    baza_ksiegowa.commit()

    odp = klient.post(
        "/vat-jpk/korekty/dane-srodka",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "rok_oddania": "2027",
            "miesiac_oddania": "",
            "nieruchomosc": "tak",
        },
    )

    assert odp.status_code == 200
    assert "Dane środka zapisane" in odp.text
    dane = baza_ksiegowa.execute(
        "SELECT rok_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchall()
    assert [tuple(w) for w in dane] == [(2027, 1)]


@pokrywa_mutacje("wpisz_pojazd_vat")
def test_pojazd_100_procent_z_konstrukcja_z_formularza_zapisuje_podstawe(klient, csrf_sesji, baza_ksiegowa):
    """Zaznaczona „konstrukcja” daje 100 % bez przewozu i ewidencji. Wiersz niesie flagę, a odmowy nie ma."""
    zasiej_obrot_roku_poprzedniego(baza_ksiegowa, 2027)
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )

    odp = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "numer_pojazdu": "WA00001", "rodzaj_wiersza": "nabycie",
            "udzial": "100",
            "konstrukcja": "1",
        },
    )

    assert odp.status_code == 200, odp.text[:300]
    wiersze = baza_ksiegowa.execute(
        "SELECT udzial, konstrukcja_wyklucza_prywatne, odprzedaz_najem_bez_ewidencji "
        "FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [("1", 1, 0)]


def test_pojazd_100_procent_bez_podstawy_to_odmowa_bez_wiersza(klient, csrf_sesji, baza_ksiegowa):
    zasiej_obrot_roku_poprzedniego(baza_ksiegowa, 2027)
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )

    odp = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "numer_pojazdu": "WA00001", "rodzaj_wiersza": "nabycie",
            "udzial": "100",
        },
    )

    assert "komunikat-blad" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


@pokrywa_mutacje("wpisz_pojazd_vat")
def test_pojazd_z_formularza_z_podstawami_zapisuje_kolumny_i_srodek(klient, csrf_sesji, baza_ksiegowa):
    # Zaznaczone przebieg, przewóz i środek trwały z formularza: każde pole trafia do wiersza pojazdu i do rejestru
    # zakupu. Rachunek ręczny: netto 1 000 zł, VAT 230 zł, udział 100 % i proporcja 100 % (obrót 2026 = 100 000 zł),
    # więc K_40 = 1 000 zł (netto środka), K_41 = 230 zł (cały VAT), prawo pełne.
    zasiej_obrot_roku_poprzedniego(baza_ksiegowa, 2027)
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )

    odp = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "numer_pojazdu": "WA00001", "rodzaj_wiersza": "nabycie",
            "udzial": "100",
            "przebieg": "1", "przewoz": "1", "srodek": "1",
        },
    )

    assert odp.status_code == 200, odp.text[:300]
    assert "Pojazd z faktury zakupu" in odp.text
    pojazd = baza_ksiegowa.execute(
        "SELECT udzial, przewoz_10_osob, ewidencja_przebiegu, konstrukcja_wyklucza_prywatne, "
        "odprzedaz_najem_bez_ewidencji FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchall()
    assert [tuple(w) for w in pojazd] == [("1", 1, 1, 0, 0)]
    zakup = baza_ksiegowa.execute(
        "SELECT srodek_trwaly, prawo_do_odliczenia, k_40, k_41 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchall()
    assert [(w[0], w[1], Decimal(w[2]), Decimal(w[3])) for w in zakup] == [
        (1, "pelne", Decimal("1000"), Decimal("230"))
    ]


def test_pojazd_z_formularza_bez_rodzaju_to_odmowa_bez_wiersza(klient, csrf_sesji, baza_ksiegowa):
    zasiej_obrot_roku_poprzedniego(baza_ksiegowa, 2027)
    # Formularz bez wybranego rodzaju wiersza (nabycie albo wydatek) trafia do tej samej usługi co CLI, która odmawia.
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    odp = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "numer_pojazdu": "WA00001",
            "udzial": "50",
        },
    )
    assert "komunikat-blad" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


def test_zapis_korekty_przeladowuje_widok(klient, csrf_sesji, baza_ksiegowa):
    """Po udanym zapisie odpowiedź niesie HX-Refresh: strona się przeładowuje. Formularz zostaje przy tym samym tokenie."""
    zasiej_obrot_roku_poprzedniego(baza_ksiegowa, 2027)
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )

    odp = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "faktura_zakupu": str(faktura), "numer_pojazdu": "WA00001", "rodzaj_wiersza": "nabycie",
            "udzial": "50",
        },
    )

    assert odp.status_code == 200
    assert odp.headers.get("HX-Refresh") == "true"


def test_odmowa_pojazdu_zwalnia_token_i_poprawione_dane_przechodza(klient, csrf_sesji, baza_ksiegowa):
    """Odmowa bez zapisu nie zużywa tokenu: 100 % bez podstawy jest odmawiane, a ten sam formularz z 50 % zapisuje
    pojazd (VAT 230 zł × 1/2 = 115 zł). Dawniej token zamknięty odmową dawał tę samą odmowę jako powtórkę."""
    zasiej_obrot_roku_poprzedniego(baza_ksiegowa, 2027)
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )

    odmowa = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "faktura_zakupu": str(faktura), "numer_pojazdu": "WA00001", "rodzaj_wiersza": "nabycie",
            "udzial": "100",
        },
    )
    assert "komunikat-blad" in odmowa.text

    poprawka = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "faktura_zakupu": str(faktura), "numer_pojazdu": "WA00001", "rodzaj_wiersza": "nabycie",
            "udzial": "50",
        },
    )

    assert "Pojazd z faktury zakupu" in poprawka.text
    assert "komunikat-blad" not in poprawka.text
    wiersze = baza_ksiegowa.execute(
        "SELECT udzial FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [("0.5",)]


@pokrywa_mutacje("odnotuj_vat26_pojazdu")
def test_odnotowanie_vat26_z_formularza_zapisuje_date_i_dziennik(klient, csrf_sesji, baza_ksiegowa):
    """Data złożenia VAT-26 z formularza trafia do tabeli pojazdu i do dziennika. Zakup 10.03.2026 (wtorek) daje termin
    27.04.2026, a 20.03.2026 jest przed nim, więc odpowiedź nie niesie zdania o skutku spóźnienia."""
    zasiej_obrot_roku_poprzedniego(baza_ksiegowa, 2026)
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, nr_ksef="9999999999-20260310-ABCDEF000201-A1", netto="1000.00", vat="230.00",
        data="2026-03-10", przyjecie_ksef="2026-03-10",
    )
    korekty_vat.wejscie_pojazdu(
        baza_ksiegowa, faktura_zakupu_id=faktura, numer_pojazdu="WA00001", rodzaj_wiersza="wydatek",
        udzial_procent=100, ewidencja_przebiegu=True, przewoz_10_osob=False, srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )

    odp = klient.post(
        "/vat-jpk/korekty/vat26",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "numer_pojazdu": "WA00001",
            "data_zlozenia": "2026-03-20",
        },
    )

    assert odp.status_code == 200
    assert "Odnotowano złożenie VAT-26 za pojazd WA00001" in odp.text
    wpisy = baza_ksiegowa.execute("SELECT numer_pojazdu, data_zlozenia FROM rejestr_vat_pojazd_vat26").fetchall()
    assert [tuple(w) for w in wpisy] == [("WA00001", "2026-03-20")]
    dziennik = baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_pojazd_vat26_odnotowany'"
    ).fetchone()[0]
    assert dziennik == 1


@pokrywa_mutacje("zmiana_przeznaczenia_vat")
def test_zmiana_przeznaczenia_z_formularza_zapisuje_wpis(klient, csrf_sesji, baza_ksiegowa):
    faktura = _zakup_srodka(baza_ksiegowa, netto="20000.00", vat="4600.00", data="2026-12-10")

    odp = klient.post(
        "/vat-jpk/korekty/zmiana",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "data_zmiany": "2027-01-01",
            "prawo": "pelne",
            "proporcja": "",
            "rok_oddania": "2026",
            "nieruchomosc": "nie",
        },
    )

    assert odp.status_code == 200
    assert "Zmiana przeznaczenia zapisana" in odp.text
    wpisy = baza_ksiegowa.execute(
        "SELECT data_zmiany, prawo_do_odliczenia FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchall()
    assert [tuple(w) for w in wpisy] == [("2027-01-01", "pelne")]
    dane = baza_ksiegowa.execute(
        "SELECT rok_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchall()
    assert [tuple(w) for w in dane] == [(2026, 0)]


@pokrywa_mutacje("zmiana_przeznaczenia_vat")
def test_odmowa_zmiany_zwalnia_token_i_poprawiona_data_zapisuje_sie_tym_samym_tokenem(klient, csrf_sesji, baza_ksiegowa):
    """Zła data zmiany to odmowa przed zapisem. Poprawiona data z tym samym tokenem zapisuje zmianę, a nie wraca
    stara odmowa. Odczyt harmonogramu idzie po zapisie i jego odmowa nie zwalnia tokenu."""
    faktura = _zakup_srodka(baza_ksiegowa, netto="20000.00", vat="4600.00", data="2026-12-10")
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "faktura_zakupu": str(faktura),
        "prawo": "pelne",
        "proporcja": "",
        "rok_oddania": "2026",
        "nieruchomosc": "nie",
    }

    zla = klient.post("/vat-jpk/korekty/zmiana", data={**dane, "data_zmiany": "2027-13-01"})
    assert "komunikat-blad" in zla.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0

    dobra = klient.post("/vat-jpk/korekty/zmiana", data={**dane, "data_zmiany": "2027-01-01"})
    assert dobra.status_code == 200 and "Zmiana przeznaczenia zapisana" in dobra.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 1


def test_zmiana_z_formularza_bez_roku_oddania_to_odmowa_bez_wpisu(klient, csrf_sesji, baza_ksiegowa):
    # Środka nie ma w ewidencji, więc rok oddania musi przyjść z formularza (art. 91 ust. 2).
    faktura = _zakup_srodka(baza_ksiegowa, netto="20000.00", vat="4600.00", data="2026-12-10")

    odp = klient.post(
        "/vat-jpk/korekty/zmiana",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "data_zmiany": "2027-01-01",
            "prawo": "pelne",
            "proporcja": "",
            "rok_oddania": "",
            "nieruchomosc": "nie",
        },
    )

    assert "komunikat-blad" in odp.text
    assert "roku oddania" in odp.text.lower()
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def test_po_odmowie_poprawiony_formularz_z_tym_samym_tokenem_zapisuje_zmiane(klient, csrf_sesji, baza_ksiegowa):
    # Zakup 20 000 zł + 4 600 zł VAT nieodliczony = 24 600 zł > 15 000 zł, korekta wieloletnia. Pierwsze wysłanie bez roku
    # oddania to odmowa przed zapisem i nie zużywa tokenu. Poprawiony formularz z tym samym tokenem ma zapisać zmianę,
    # a nie wrócić ze starą odmową. Bez `odmowa_zwalnia_token` ta druga wysyłka trafia w zamknięty token.
    faktura = _zakup_srodka(baza_ksiegowa, netto="20000.00", vat="4600.00", data="2026-12-10")
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN,
        "faktura_zakupu": str(faktura),
        "data_zmiany": "2027-01-01",
        "prawo": "pelne",
        "proporcja": "",
        "rok_oddania": "",
        "nieruchomosc": "nie",
    }

    odmowa = klient.post("/vat-jpk/korekty/zmiana", data=dane)
    assert "roku oddania" in odmowa.text.lower()

    poprawiony = klient.post("/vat-jpk/korekty/zmiana", data={**dane, "rok_oddania": "2026"})
    assert "komunikat-blad" not in poprawiony.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 1


def test_zmiana_z_zla_data_to_odmowa_bez_wpisu(klient, csrf_sesji, baza_ksiegowa):
    faktura = _zakup_srodka(baza_ksiegowa, netto="20000.00", vat="4600.00", data="2026-12-10")

    odp = klient.post(
        "/vat-jpk/korekty/zmiana",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "data_zmiany": "2027-13-01",
            "prawo": "pelne",
            "proporcja": "",
        },
    )

    assert "komunikat-blad" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0


def test_zmiana_do_15000_z_formularza_z_miesiacem_pokazuje_k44(klient, csrf_sesji, baza_ksiegowa):
    # Netto 12 000 zł, VAT 2 760 zł odliczony w całości, oddany w 03.2027 (miesiąc z formularza, bez
    # ewidencji). Zmiana w 10.2027 na czynności zwolnione: korekta -2 760 zł w deklaracji za 2027-10 (art. 91
    # ust. 7b i 7c), a odpowiedź pokazuje ten harmonogram.
    oznacz_profil_vat(baza_ksiegowa)
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="12000.00", vat="2760.00", data="2027-01-15", przyjecie_ksef="2027-01-15"
    )
    rv.zasilanie_zakup(baza_ksiegowa, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)

    odp = klient.post(
        "/vat-jpk/korekty/zmiana",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "data_zmiany": "2027-10-01",
            "prawo": "brak",
            "proporcja": "",
            "rok_oddania": "2027",
            "miesiac_oddania": "3",
            "nieruchomosc": "",
        },
    )

    assert odp.status_code == 200
    assert "Zmiana przeznaczenia zapisana" in odp.text
    assert "K_44 -2760.00 zł w deklaracji za 2027-10" in odp.text
    dane = baza_ksiegowa.execute(
        "SELECT rok_oddania, miesiac_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchall()
    assert [tuple(w) for w in dane] == [(2027, 3, None)]


@pokrywa_mutacje("zastosuj_ulge_zle_dlugi_vat")
def test_ulga_na_zle_dlugi_bez_terminu_nie_zapisuje_korekty(klient, csrf_sesji, baza_ksiegowa, monkeypatch):
    # Faktura sprzedaży bez terminu płatności w dokumencie: program nie zgaduje 90 dni (art. 89a ust. 1a),
    # więc odmawia i nie wpisuje ulgi. Stub zwraca brak terminu, więc odmowa idzie tą samą drogą co w dokumencie.
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", lambda _conn, _id: None)
    faktura = _dodaj_fakture_sprzedazy(baza_ksiegowa, data="2026-12-10")
    rv.zasilanie_sprzedaz(baza_ksiegowa, faktura)

    odp = klient.post(
        "/vat-jpk/korekty/ulga",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "faktura_sprzedazy": str(faktura)},
    )

    assert "komunikat-blad" in odp.text
    assert "nie ma terminu płatności w dokumencie" in odp.text
    assert "art. 89a ust. 1a" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_zle_dlugi").fetchone()[0] == 0


@pokrywa_mutacje("zastosuj_ulge_zle_dlugi_vat")
def test_ulga_w_zlozonym_okresie_jpk_pokazuje_zdanie_i_nie_przeladowuje_strony(klient, csrf_sesji, baza_ksiegowa, monkeypatch):
    """Ulga, której okres (2026-05) ma już złożony JPK, niesie zdanie o korekcie JPK. Strona ma je pokazać: odpowiedź
    z napisem nie może nieść `HX-Refresh`, bo przeładowanie zgubiłoby zdanie, zanim ktoś je przeczyta (przy ostrzeżeniu
    odpowiedź zostaje, jak w `Wynik.ostrzezenia`).

    Faktura z 29.01.2026, termin płatności 2.02.2026, okres ulgi 2026-05 (ta sama fixtura co test wyżej). JPK za 2026-05
    złożony 25.06.2026: wiersz `zlozenie` z rodzajem JPK_V7M i statusem przyjete. Przed poprawką zdanie nie wraca
    w odpowiedzi strony (napis bez zdania) i odpowiedź dostaje HX-Refresh."""
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", lambda _conn, _id: date(2026, 2, 2))
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2026, 7, 1, 10, 0).astimezone())
    faktura = _dodaj_fakture_sprzedazy(baza_ksiegowa, data="2026-01-29")
    rv.zasilanie_sprzedaz(baza_ksiegowa, faktura)
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', brutto = ?, "
        "weryfikacja_bialej_listy = ? WHERE id = ?",
        ("1230.00", '{"status_vat": "Czynny"}', faktura),
    )
    baza_ksiegowa.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-05', '2026-06-25', 'przyjete', 'recznie')"
    )
    baza_ksiegowa.commit()

    odp = klient.post(
        "/vat-jpk/korekty/ulga",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "faktura_sprzedazy": str(faktura)},
    )

    assert odp.status_code == 200
    assert "Korekta podatku należnego wejdzie do JPK za 2026-05." in odp.text
    assert "Za 2026-05 JPK jest już złożony, więc trzeba złożyć korektę tego okresu." in odp.text
    assert "HX-Refresh" not in odp.headers


def test_ulga_na_zle_dlugi_z_formularza_zapisuje_wiersz_w_okresie_z_terminu(klient, csrf_sesji, baza_ksiegowa, monkeypatch):
    # Faktura z 29.01.2026: netto 1 000,00 zł, VAT 230,00 zł (23 %), brutto 1 230,00 zł, nabywca NIP czynny na wykazie.
    # Termin płatności 2.02.2026 z XML. 90 dni od terminu: luty 26 dni (do 28.02), marzec 31, kwiecień 30, maj 3,
    # czyli koniec 3.05.2026, więc ulga wchodzi w deklaracji za 2026-05: netto 1 000,00 zł, VAT 230,00 zł w rejestrze
    # (minus nadaje dopiero deklaracja, `_sprzedaz_zle_dlugi`).
    # Test zakłada uruchomienie po 3.05.2026 (strona podaje dzień dzisiejszy).
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", lambda _conn, _id: date(2026, 2, 2))
    faktura = _dodaj_fakture_sprzedazy(baza_ksiegowa, data="2026-01-29")
    rv.zasilanie_sprzedaz(baza_ksiegowa, faktura)
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', brutto = ?, "
        "weryfikacja_bialej_listy = ? WHERE id = ?",
        ("1230.00", '{"status_vat": "Czynny"}', faktura),
    )
    baza_ksiegowa.commit()

    odp = klient.post(
        "/vat-jpk/korekty/ulga",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "faktura_sprzedazy": str(faktura)},
    )

    assert "komunikat-blad" not in odp.text
    assert "Korekta podatku należnego wejdzie do JPK za 2026-05." in odp.text
    wiersze = baza_ksiegowa.execute(
        "SELECT stawka, okres, netto, vat FROM rejestr_vat_zle_dlugi WHERE faktura_sprzedazy_id = ?", (faktura,)
    ).fetchall()
    # Tabela trzyma wartości bezwzględne ulgi; minus wchodzi do deklaracji przy odczycie (`_sprzedaz_zle_dlugi`).
    assert [(w[0], w[1], Decimal(w[2]), Decimal(w[3])) for w in wiersze] == [
        ("23", "2026-05", Decimal("1000.00"), Decimal("230.00")),
    ]


def test_nieznany_numer_faktury_to_odmowa_bez_zapisu(klient, csrf_sesji, baza_ksiegowa):
    odp = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "faktura_zakupu": "12a", "udzial": "50"},
    )

    assert "Nie ma faktury" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


def test_zwrot_nadwyzki_spoza_listy_to_400_przed_generacja(klient, csrf_sesji):
    odp = klient.post(
        "/vat-jpk/generuj-v7m",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres": "2027-01",
            "zwrot_termin": "rozliczeniowy-999",
        },
    )

    assert odp.status_code == 400
    assert "Wybierz zwrot" in odp.text


def test_proporcja_na_stronie_to_zdania_z_uslugi(klient, csrf_sesji):
    # Bez obrotu w 2026 proporcja jest szacunkowa (ust. 8): to samo zdanie co `korekty-vat proporcja`.
    odp = klient.get("/vat-jpk/korekty/proporcja", params={"rok": "2027"})

    assert odp.status_code == 200
    assert "Proporcja za 2027: szacunkowa (art. 90 ust. 8)" in odp.text


def test_terminy_vat26_na_stronie_bez_pojazdow_mowia_brak_terminow(klient, csrf_sesji):
    odp = klient.get("/vat-jpk/korekty/terminy-vat26")

    assert odp.status_code == 200
    assert "Nie ma terminów VAT-26." in odp.text
    assert "Brak wpisanych pojazdów" not in odp.text


def test_terminy_vat26_na_stronie_pokazuja_termin_wpisanego_pojazdu(klient, csrf_sesji, baza_ksiegowa, monkeypatch):
    # Zegar przed terminem 25.02.2027, więc wiersz nie ma znacznika po terminie, niezależnie od dnia uruchomienia.
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2027, 1, 20, 10, 0).astimezone())
    zasiej_obrot_roku_poprzedniego(baza_ksiegowa, 2027)
    # Ta sama usługa co CLI `korekty-vat vat26` i okno: termin z tej samej treści wiersza.
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    odp_zapisu = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "numer_pojazdu": "WA00001", "rodzaj_wiersza": "nabycie",
            "udzial": "100",
            "przebieg": "tak",
        },
    )
    assert odp_zapisu.status_code == 200

    odp = klient.get("/vat-jpk/korekty/terminy-vat26")

    assert odp.status_code == 200
    assert "2027-02-25  VAT-26 za zakup" in odp.text
    assert f"(faktura #{faktura})" in odp.text


def test_terminy_vat26_na_stronie_nie_pokazuja_pojazdu_z_udzialem_50_procent(klient, csrf_sesji, baza_ksiegowa):
    zasiej_obrot_roku_poprzedniego(baza_ksiegowa, 2027)
    # Auto w użytku mieszanym (50 %, bez ewidencji) nie ma obowiązku VAT-26 (art. 86a ust. 12): strona nie pokazuje terminu.
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    odp_zapisu = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "numer_pojazdu": "WA00001", "rodzaj_wiersza": "nabycie",
            "udzial": "50",
        },
    )
    assert odp_zapisu.status_code == 200
    # Sam status 200 nie dowodzi zapisu: odmowa trasy też daje 200. Skutek to wiersz pojazdu z udziałem 50 %.
    wiersze = baza_ksiegowa.execute("SELECT udzial FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?", (faktura,))
    assert [tuple(w) for w in wiersze.fetchall()] == [("0.5",)]

    odp = klient.get("/vat-jpk/korekty/terminy-vat26")

    assert odp.status_code == 200
    assert "VAT-26 za zakup" not in odp.text
    assert "Nie ma terminów VAT-26." in odp.text


def test_harmonogram_k44_na_stronie_po_zmianie_przeznaczenia(klient, csrf_sesji, baza_ksiegowa):
    faktura = _zakup_srodka(baza_ksiegowa, netto="20000.00", vat="4600.00", data="2026-12-10")
    korekty_vat.zmiana_przeznaczenia(
        baza_ksiegowa,
        faktura_zakupu_id=faktura,
        data_zmiany=date(2027, 1, 1),
        prawo_do_odliczenia="pelne",
        proporcja=None,
        rok_oddania=2027,
        nieruchomosc=False,
        kontekst=kontekst_testowy(),
    )

    odp = klient.get("/vat-jpk/korekty/harmonogram", params={"faktura_zakupu": str(faktura)})

    assert odp.status_code == 200
    assert "K_44 920.00 zł w deklaracji za 2028-01" in odp.text


def test_harmonogram_k44_nieznany_numer_to_odmowa_na_stronie(klient, csrf_sesji, baza_ksiegowa):
    """Literówka w numerze faktury to odmowa domeny w fragmencie wyniku, nie 500: wyjątek z `wskaz_fakture`
    nie był łapany na stronie."""
    odp = klient.get("/vat-jpk/korekty/harmonogram", params={"faktura_zakupu": "FV/12/2026"})

    assert odp.status_code == 200
    assert "Nie ma faktury" in odp.text
    assert "FV/12/2026" in odp.text


def test_harmonogram_k44_niejednoznaczny_numer_to_odmowa_z_lista_faktur(klient, csrf_sesji, baza_ksiegowa):
    """Numer „F/1” jest na dwóch fakturach zakupu (`numer_faktury` nie jest unikalny, `nr_ksef` tak): odmowa
    wymienia obie i nie wybiera jednej."""
    for nr_ksef in ("9999999999-20260905-ABCDEF123456-A1", "9999999999-20260905-ABCDEF123456-A2"):
        faktura = _dodaj_fakture_zakupu(
            baza_ksiegowa, nr_ksef=nr_ksef, netto="20000.00", vat="4600.00", data="2026-12-10", przyjecie_ksef="2026-12-10"
        )
        rv.zasilanie_zakup(baza_ksiegowa, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)

    odp = klient.get("/vat-jpk/korekty/harmonogram", params={"faktura_zakupu": "F/1"})

    assert odp.status_code == 200
    assert "pasuje do kilku faktur" in odp.text


def test_trzy_wpisy_korekt_maja_formularze_na_stronie_vat_i_jpk(klient, csrf_sesji):
    strona = klient.get("/vat-jpk").text

    for sekcja in ("korekty-pojazd", "korekty-zmiana", "korekty-ulga"):
        assert f'id="{sekcja}"' in strona
    assert 'action="/vat-jpk/korekty/pojazd"' in strona
    assert 'action="/vat-jpk/korekty/zmiana"' in strona
    assert 'action="/vat-jpk/korekty/ulga"' in strona
    assert 'action="/vat-jpk/korekty/proporcja"' in strona
    assert 'action="/vat-jpk/korekty/harmonogram"' in strona


@pokrywa_mutacje("popraw_oddanie_korekty_vat")
def test_oddanie_z_formularza_wyrownuje_zapis_korekty(klient, csrf_sesji, baza_ksiegowa):
    # Oddanie sprawdza, który okres K_44 jest już złożony, a ten okres bierze się z profilu (metoda JPK). Bez profilu
    # metoda jest nieznana i odmowa jest właściwa, więc scena zakłada profil jak inne testy tej strony.
    oznacz_profil_vat(baza_ksiegowa)
    faktura = _zakup_srodka(baza_ksiegowa, netto="20000.00", vat="4600.00", data="2026-12-10")
    klient.post(
        "/vat-jpk/korekty/zmiana",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "data_zmiany": "2027-01-01",
            "prawo": "pelne",
            "proporcja": "",
            "rok_oddania": "2026",
            "nieruchomosc": "nie",
        },
    )

    odp = klient.post(
        "/vat-jpk/korekty/oddanie",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "rok_oddania": "2027",
            "miesiac_oddania": "",
        },
    )

    assert odp.status_code == 200
    assert "Oddanie korekty faktury zakupu" in odp.text
    zapis = baza_ksiegowa.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchone()
    assert tuple(zapis) == (2027, None)


def test_wybory_zmiany_przeznaczenia_nie_maja_required_bo_dotycza_tylko_czesci_zmian(klient, csrf_sesji):
    """Nieruchomość i podstawa pełnego odliczenia są potrzebne tylko przy części zmian. Select z `required`
    nie wysłałby formularza z pustą opcją „wybierz”, a wtedy zmiana zwykłego środka z pełnego na brak
    odliczenia nie dałaby się zapisać. O wymaganiu rozstrzyga usługa po wysłaniu."""
    strona = klient.get("/vat-jpk").text

    for nazwa in ("nieruchomosc", "podstawa_pelnego"):
        znacznik = re.search(rf'<select id="korekty-zmiana-{nazwa}"[^>]*>', strona)
        assert znacznik is not None, nazwa
        assert "required" not in znacznik.group(0), nazwa


def test_pojazd_z_faktury_w_kwarantannie_xsd_odmawia_bez_wiersza(klient, csrf_sesji, baza_ksiegowa):
    """Faktura z KSeF ze statusem walidacji XSD 'blad' nie dostaje wpisu pojazdu: odliczenie z dokumentu
    o błędnej strukturze trafiłoby do JPK. Odmowa idzie przed zapisem, a komunikat wskazuje wpis dziennika."""
    zasiej_obrot_roku_poprzedniego(baza_ksiegowa, 2027)
    faktura = _dodaj_fakture_zakupu(
        baza_ksiegowa, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
    )
    baza_ksiegowa.execute("UPDATE faktura_zakupu SET status_walidacji_xsd = 'blad' WHERE id = ?", (faktura,))
    baza_ksiegowa.commit()

    odp = klient.post(
        "/vat-jpk/korekty/pojazd",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "faktura_zakupu": str(faktura),
            "numer_pojazdu": "WA00001",
            "rodzaj_wiersza": "nabycie",
            "udzial": "50",
        },
    )

    assert "komunikat-blad" in odp.text
    assert "kwarantannie" in odp.text
    assert "ksef_pull_kwarantanna" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()[0] == 0


@pokrywa_mutacje("zapisz_dane_srodka_nabycia_vat")
def test_dane_srodka_nabycia_z_formularza_zapisuja_rok_i_rodzaj(klient, csrf_sesji, baza_ksiegowa):
    # WNT 100 000 zł netto, VAT 23 000 zł (23 %), proporcja 0,5: częściowe odliczenie, środek trwały. Wartość
    # powyżej 15 000 zł, więc formularz podaje rok i rodzaj (tak). Nabycie nie ma ewidencji, więc rok podaje człowiek.
    # Ta sama usługa co CLI i okno (`korekty-vat dane-srodka-nabycia`).
    nabycie_id = rv_nabycie.zapisz_wnt(
        baza_ksiegowa,
        dowod="DE-SAMOCHOD/2027/1",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2027, 1, 4),
        data_wystawienia=date(2027, 1, 4),
        waluta="PLN",
        kwota=Decimal("100000"),
        stawka_vat="23",
        prawo_do_odliczenia="czesciowe",
        proporcja=Decimal("0.5"),
        srodek_trwaly=True,
    ).id
    baza_ksiegowa.commit()

    odp = klient.post(
        "/vat-jpk/korekty/dane-srodka-nabycia",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "nabycie": str(nabycie_id),
            "rok_oddania": "2027",
            "miesiac_oddania": "",
            "nieruchomosc": "tak",
        },
    )

    assert odp.status_code == 200
    assert "Dane środka z nabycia zapisane" in odp.text
    dane = baza_ksiegowa.execute(
        "SELECT rok_oddania, nieruchomosc FROM rejestr_vat_srodek_nabycia WHERE nabycie_id = ?", (nabycie_id,)
    ).fetchall()
    assert [tuple(w) for w in dane] == [(2027, 1)]


@pokrywa_mutacje("zapisz_dane_srodka_nabycia_vat")
def test_dane_srodka_nabycia_bez_roku_to_odmowa_bez_zapisu(klient, csrf_sesji, baza_ksiegowa):
    # Ten sam zakup bez roku oddania: program nie zgaduje, odmowa `korekty.brak_roku_oddania` i zero wierszy.
    nabycie_id = rv_nabycie.zapisz_wnt(
        baza_ksiegowa,
        dowod="DE-SAMOCHOD/2027/2",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2027, 1, 4),
        data_wystawienia=date(2027, 1, 4),
        waluta="PLN",
        kwota=Decimal("100000"),
        stawka_vat="23",
        prawo_do_odliczenia="czesciowe",
        proporcja=Decimal("0.5"),
        srodek_trwaly=True,
    ).id
    baza_ksiegowa.commit()

    odp = klient.post(
        "/vat-jpk/korekty/dane-srodka-nabycia",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "nabycie": str(nabycie_id),
            "rok_oddania": "",
            "miesiac_oddania": "",
            "nieruchomosc": "tak",
        },
    )

    assert odp.status_code == 200
    assert "Dane środka z nabycia zapisane" not in odp.text
    assert "Podaj rok oddania do użytkowania" in odp.text
    liczba = baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_srodek_nabycia").fetchone()[0]
    assert liczba == 0
