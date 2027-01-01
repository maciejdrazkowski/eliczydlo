"""Wspólnik w DRA właściciela: tytuł składek przy zbiegu z JDG, składka zdrowotna wspólnika w VI.02 i bloku XI,
płatności miesiąca równe sumie DRA.

Liczby policzone ręcznie (rok 2026, owner 05 10 00 od 14.07.2026, wrzesień 2026, bez dochodu z JDG):

* zdrowotna JDG: podstawa minimalna 4 806,00 zł × 9 % = 432,54 zł (wzorzec z test_zus_kedu);
* zdrowotna wspólnika: 100 % przeciętnego wynagrodzenia z fikstury 9 000,00 zł × 9 % = 810,00 zł (art. 81 ust. 2za);
* tytuł wspólnika (05 43 00): najniższa podstawa pełnego ZUS = 60 % prognozy 9 420,00 zł = 5 652,00 zł (art. 18 ust. 8);
  emerytalna 19,52 % = 1 103,27 zł, rentowa 8 % = 452,16 zł, wypadkowa 1,67 % = 94,39 zł (stopa do dziewięciu
  ubezpieczonych, 50 % najwyższej stopy 3,33 %), chorobowa dobrowolna nie jest opłacana (0,00).
  IV.p37 = 1 103,27 + 452,16 + 94,39 = 1 649,82 zł. Pozycja ZUS = 1 649,82 + zdrowotna wspólnika 810,00 = 2 459,82 zł.
* właściciel z PESEL-em testowym 44051401458 ma 82 lata, powyżej progu 60 lat (art. 261): FP i FS są zerem.
* właściciel urodzony 1990-01-01 (PESEL 90010112349) ma 36 lat: FP 1,00 % + FS 1,45 % = 2,45 % × 5 652,00 zł
  = 138,474 zł, czyli 138,47 zł (ustawa budżetowa 2026, art. 259-261 ustawy o rynku pracy).
* etat: fikstury bez etatu albo z 4 000,00 zł (poniżej minimum, art. 9 ust. 1a); przy etacie 5 000,00 zł
  składki społeczne wspólnika są dobrowolne i program liczy zero.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.podatki import skladki_spoleczne as podatki_skladki_spoleczne
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from eliczydlo.podatki.wplaty import RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA, RODZAJ_SKLADKI_ZUS_PLATNIKA
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zus.kedu import PRZESTRZEN_NAZW
from tests.stare_fikstury import XSD_DIR, kontekst_testowy, oznacz_podmiot
from tests.dane_zgloszenia import DANE_OSOBY
from tests.test_zus_kedu import DZIS, PESEL_TESTOWY, _pole, _sciezka
from tests.test_zus_kedu import _baza as _baza_kedu


def _baza(tmp_path, **dane):
    """Baza z `test_zus_kedu` z zapisanym podmiotem: usługi zmieniające dane odmawiają pracy na bazie bez właściciela."""
    plik, cfg, conn = _baza_kedu(tmp_path, **dane)
    oznacz_podmiot(conn)
    return plik, cfg, conn


def _etat_przed_wspolnikiem(conn, od_wrzesnia: str | None = None) -> None:
    """Etat 5 000,00 zł w lipcu i sierpniu 2026, czyli w miesiącach JDG z samą zdrowotną sprzed okresu wspólnika. Bez
    niego zbieg tytułów nie jest potwierdzony (art. 9 ust. 1a u.s.u.s.) i dochód do składki zdrowotnej się nie liczy.
    `od_wrzesnia` to podstawa z etatu od września, `None` to brak etatu."""
    (wlasciciel,) = podatki_ubezpieczenie.lista_ubezpieczonych(conn, tylko_aktywni=True)
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=wlasciciel.id, miesiac_od="2026-07", miesiac_do="2026-08", kwota=Decimal("5000.00")
    )
    if od_wrzesnia is not None:
        podatki_ubezpieczenie.zapisz_podstawe_etatu(
            conn, ubezpieczony_id=wlasciciel.id, miesiac_od="2026-09", miesiac_do=None, kwota=Decimal(od_wrzesnia)
        )
    conn.commit()


def _wspolnik_od_wrzesnia(conn, tytul: str | None) -> None:
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None, tytul_skladek=tytul
    )
    # Bez odpowiedzi o dobrowolną chorobową składki wspólnika odmawiają; te testy badają składki bez chorobowej.
    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=False)
    conn.commit()


@pytest.fixture
def przecietne_2026(przecietne_iv_kw):
    przecietne_iv_kw(2026, Decimal("9000"))


def _sprawdz_xsd(wynik) -> None:
    wyniki = WalidatorXSD(XSD_DIR / "kedu_5_7.xsd").waliduj(wynik.xml)
    assert wyniki.ok, wyniki.bledy


@pytest.mark.parametrize("tytul", ["jdg", None, "wspolnik"])
def test_po_zakonczeniu_jdg_skladki_wspolnika_nie_zaleza_od_tytulu(tmp_path, przecietne_2026, tytul):
    """JDG zakończona 30.06.2026, okres wspólnika od stycznia. W lipcu zbiegu już nie ma, więc tytuł składek nie
    rozstrzyga: `jdg` nie daje zera, a brak tytułu nie daje odmowy. Składki liczą się jak przy `wspolnik`:
    podstawa 5 652,00 zł, emerytalna 19,52 % = 1 103,27 zł, rentowa 8 % = 452,16 zł. Te składki wchodzą do
    odliczenia za lipiec."""
    _plik, _cfg, conn = _baza(tmp_path, od=date(2026, 1, 1), podstawa_er_z_etatu=None)
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None, tytul_skladek=tytul)
    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=False)
    conn.commit()

    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-07", data_zakonczenia=date(2026, 6, 30))
    conn.close()

    assert tryb.kod_tytulu == "054300"
    assert tryb.podstawa == Decimal("5652.00")
    assert tryb.emerytalne == Decimal("1103.27")
    assert tryb.rentowe == Decimal("452.16")


def test_zbieg_bez_wyboru_tytulu_odmawia_skladek_i_dra(tmp_path, przecietne_2026):
    """JDG i wspólnik nakładają się we wrześniu, a tytułu nie wybrano: składki miesiąca i DRA odmawiają z poleceniem."""
    _plik, cfg, conn = _baza(tmp_path)
    _wspolnik_od_wrzesnia(conn, None)

    with pytest.raises(PodatkiError) as odmowa:
        podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    assert odmowa.value.kod == podatki_wspolnik.KOD_TYTUL_NIEUSTALONY
    assert "--tytul-skladek" in str(odmowa.value)

    with pytest.raises(PodatkiError) as dra:
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    assert dra.value.kod == podatki_wspolnik.KOD_TYTUL_NIEUSTALONY
    assert not _sciezka(cfg, "2026-09").exists()
    conn.close()


def test_wybor_jdg_dodaje_zdrowotna_wspolnika_do_vi02_i_xi_bez_formy(tmp_path, przecietne_2026):
    """Tytuł JDG: składki społeczne zostają jak były (zero w IV, bo to zbieg 05 10 bez składek z zakresu),
    a zdrowotna wspólnika idzie do VI.02 i do XI jako forma „bez formy opodatkowania”: p18 true, p19 podstawa,
    p20 kwota. VI.02 = 432,54 + 810,00 = 1 242,54 zł."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _wspolnik_od_wrzesnia(conn, "jdg")

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    assert wynik.kod_tytulu == "051000"
    assert wynik.skladka == Decimal("432.54")
    assert wynik.skladka_wspolnika == Decimal("810.00")
    assert wynik.do_zaplaty == Decimal("1242.54")
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "1242.54"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "1242.54"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p5") == "true"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p8") == "432.54"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p18") == "true"
    assert Decimal(_pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p19")) == Decimal("9000.00")
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p20") == "810.00"
    _sprawdz_xsd(wynik)


@pytest.mark.parametrize("etat", [None, "4000.00"])
def test_wybor_wspolnika_skladki_z_kodem_0543_od_najnizszej_podstawy(tmp_path, przecietne_2026, etat):
    """Tytuł wspólnika: DRA niesie kod 05 43 00 (X.p1 = 0543), podstawę 5 652,00 zł i składki 19,52 % + 8 %,
    bez preferencji i bez chorobowej. JDG płaci tylko zdrowotną, a VI.02 to jej składka plus 810,00 zł.
    Bez etatu albo z etatem poniżej minimalnej (4 000,00 zł < 4 806,00 zł, art. 9 ust. 1a) składki wspólnika są obowiązkowe.
    Z etatem co najmniej minimalnym składki są zerem, `test_wspolnik_z_etatem_od_minimalnej_zeruje_skladki_i_daje_dra_z_kodem_0543`."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu=None)
    _etat_przed_wspolnikiem(conn, etat)
    _wspolnik_od_wrzesnia(conn, "wspolnik")

    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    assert tryb.kod_tytulu == "054300"
    assert tryb.podstawa == Decimal("5652.00")
    assert tryb.emerytalne == Decimal("1103.27")
    assert tryb.rentowe == Decimal("452.16")
    assert tryb.chorobowe == Decimal("0.00")
    assert tryb.fp_fs == Decimal("0.00")
    assert tryb.wypadkowe == Decimal("94.39")
    assert tryb.suma == Decimal("1649.82")

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    assert wynik.kod_tytulu == "054300"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:X/k:p1/k:p1") == "0543"
    assert Decimal(_pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:X/k:p2")) == Decimal("5652.00")
    assert Decimal(_pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37")) == tryb.suma == Decimal("1649.82")
    assert wynik.skladka_wspolnika == Decimal("810.00")
    assert Decimal(_pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2")) == wynik.skladka + Decimal("810.00")
    # IX.02 = składki wspólnika i FP/FS z trybu + zdrowotna JDG + zdrowotna wspólnika.
    assert wynik.do_zaplaty == tryb.suma_do_zaplaty + wynik.skladka + Decimal("810.00")
    assert wynik.do_zaplaty == Decimal("2892.36")
    _sprawdz_xsd(wynik)


def test_pozycja_zus_platnosci_rowna_ix02_bez_zdrowotnej_jdg(tmp_path, przecietne_2026):
    """Płatności miesiąca: pozycja ZUS to IX.02 DRA bez zdrowotnej JDG, która ma własną pozycję. Ta sama
    kwota idzie do kodu QR (`przelew_qr` czyta pozycję po rodzaju). Liczy się bez PIT, więc fixture nie potrzebuje
    pełnego roku dochodu."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu=None)
    _etat_przed_wspolnikiem(conn)
    _wspolnik_od_wrzesnia(conn, "wspolnik")

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    pozycja = uslugi_rozliczenie._zobowiazanie_skladek_wspolnika(cfg, conn, "2026-09", DZIS)
    conn.close()

    assert pozycja is not None and pozycja.rodzaj == RODZAJ_SKLADKI_ZUS_PLATNIKA
    assert pozycja.kwota == wynik.do_zaplaty - wynik.skladka
    # 1 649,82 zł składek z tytułu 05 43 00 i 810,00 zł zdrowotnej wspólnika; FP/FS zerem (wiek 82 lata).
    assert pozycja.kwota == Decimal("2459.82")


def test_wspolnik_bez_odpowiedzi_o_chorobowa_odmawia_a_zgloszona_liczy_2_45(tmp_path, przecietne_2026):
    """C065#10: wspólnik bez odpowiedzi o dobrowolną chorobową odmawia składek, bo program nie zgaduje.
    Po „tak” podstawa 5 652,00 zł (60% prognozy 9 420,00 zł), chorobowa 2,45% = 138,474 → 138,47 zł.
    Po „nie” chorobowa 0,00 zł."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu=None)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None, tytul_skladek="wspolnik"
    )
    conn.commit()

    with pytest.raises(PodatkiError) as bez_odpowiedzi:
        podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    assert bez_odpowiedzi.value.kod == podatki_wspolnik.KOD_CHOROBOWA_NIEUSTALONA

    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=True)
    conn.commit()
    tak = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=False)
    conn.commit()
    nie = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    conn.close()
    assert (tak.podstawa, tak.chorobowe) == (Decimal("5652.00"), Decimal("138.47"))
    assert nie.chorobowe == Decimal("0.00")


def test_zmiana_chorobowej_w_okresie_zua_i_dra_czytaja_ta_sama_odpowiedz(tmp_path, przecietne_2026):
    """Okres wspólnika od 1.09.2026 z odpowiedzią „tak”, od 1.11 zmiana na „nie” (bez potwierdzenia, bo żaden
    miesiąc nie jest rozliczony). ZUA z 1.09 niesie wniosek o chorobowe (VIII p5, p6 = 1.09), bo odpowiedź obowiązująca
    od 1.09 to „tak”. Składka DRA za wrzesień i październik zawiera chorobową 2,45 % z 5652,00 = 138,47 zł, za
    listopad 0,00 zł. Ta sama funkcja `chorobowa_w_miesiacu` daje wniosek i składkę, więc rozjazdu nie ma."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu=None)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None, tytul_skladek="wspolnik"
    )
    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=True)
    conn.commit()
    uslugi_place.zapisz_dane_zgloszenia_osoby(
        cfg, conn, kontekst=kontekst_testowy("zgloszenie"), pesel_tekst=PESEL_TESTOWY, **DANE_OSOBY
    )

    uslugi_podatki.ustaw_chorobowa_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("chorobowa"),
        chorobowa_tekst="nie",
        od_miesiaca_tekst="2026-11-01",
        dzisiaj=date(2026, 10, 20),
    )
    assert podatki_wspolnik.zmiany_chorobowej(conn, podatki_wspolnik.okres_do_zgloszenia(conn).id) == (
        (date(2026, 11, 1), False),
    )

    chorobowa_wrzesien = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09").chorobowe
    chorobowa_pazdziernik = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-10").chorobowe
    chorobowa_listopad = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11").chorobowe
    assert (chorobowa_wrzesien, chorobowa_pazdziernik, chorobowa_listopad) == (
        Decimal("138.47"), Decimal("138.47"), Decimal("0.00"),
    )

    wynik = uslugi_zus.zgloszenie_wspolnika(cfg, conn, rodzaj="ZUA", kod_przyczyny="", dzis=date(2026, 9, 3))
    conn.close()

    _sprawdz_xsd(wynik)
    root = etree.fromstring(wynik.xml)
    assert root.findtext("k:ZUSZUA/k:VIII/k:p5", namespaces={"k": PRZESTRZEN_NAZW}) == "true"
    assert root.findtext("k:ZUSZUA/k:VIII/k:p6", namespaces={"k": PRZESTRZEN_NAZW}) == "2026-09-01"
    assert wynik.termin == date(2026, 9, 8)
    assert wynik.po_terminie is False


def _zmiana_chorobowej_z_oplata_grudnia(conn):
    """Okres wspólnika od września z odpowiedzią „tak” i wpłatą składki za grudzień 2026 zapłaconą z góry."""
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None, tytul_skladek="wspolnik"
    )
    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=True)
    podatki_wplaty.zapisz(
        conn,
        rodzaj=RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 11, 10),
        okres="2026-12",
        kwota=Decimal("1000.00"),
    )
    conn.commit()


def test_zmiana_chorobowej_od_oplaconego_miesiaca_odmawia_bez_potwierdzenia(tmp_path, przecietne_2026):
    """Grudzień wspólnika jest już opłacony. Zmiana na „nie” od 1.12 przeliczyłaby go bez korekty DRA,
    więc bez potwierdzenia usługa odmawia, wymienia miesiąc i nie zapisuje niczego, ani do okresu, ani do dziennika."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _zmiana_chorobowej_z_oplata_grudnia(conn)
    okres_id = podatki_wspolnik.okres_do_zgloszenia(conn).id

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.ustaw_chorobowa_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("chorobowa"),
            chorobowa_tekst="nie",
            od_miesiaca_tekst="2026-12-01",
            dzisiaj=date(2026, 11, 20),
        )
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert "2026-12" in str(blad.value)
    assert podatki_wspolnik.okres_do_zgloszenia(conn).chorobowa is True
    assert podatki_wspolnik.zmiany_chorobowej(conn, okres_id) == ()
    conn.close()


def test_zmiana_chorobowej_od_oplaconego_miesiaca_z_potwierdzeniem_zapisuje_i_wymienia_miesiac(tmp_path, przecietne_2026):
    """Z potwierdzeniem zmiana idzie: listopad zostaje przy 2,45 %, grudzień wypada bez chorobowej, a komunikat
    i dziennik podają miesiąc do korekty DRA."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu=None)
    _zmiana_chorobowej_z_oplata_grudnia(conn)
    okres_id = podatki_wspolnik.okres_do_zgloszenia(conn).id

    komunikat = uslugi_podatki.ustaw_chorobowa_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("chorobowa"),
        chorobowa_tekst="nie",
        od_miesiaca_tekst="2026-12-01",
        potwierdzam_korekte_dra=True,
        dzisiaj=date(2026, 11, 20),
    )
    assert "2026-12" in komunikat
    assert "korektę DRA" in komunikat
    assert podatki_wspolnik.zmiany_chorobowej(conn, okres_id) == ((date(2026, 12, 1), False),)
    assert podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11").chorobowe == Decimal("138.47")
    assert podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12").chorobowe == Decimal("0.00")
    dane_po = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'okres_wspolnika_chorobowa' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert "2026-12" in dane_po
    conn.close()


def test_zmiana_chorobowej_od_dnia_zostawia_skladke_wczesniejszych_miesiecy(tmp_path, przecietne_2026):
    """Zmiana od 1.12 nie rusza listopada: jego składka zostaje taka, jaką liczyła odpowiedź „tak”."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu=None)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None, tytul_skladek="wspolnik"
    )
    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=True)
    conn.commit()
    przed = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11").chorobowe

    uslugi_podatki.ustaw_chorobowa_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("chorobowa"),
        chorobowa_tekst="nie",
        od_miesiaca_tekst="2026-12-01",
        dzisiaj=date(2026, 11, 20),
    )

    assert przed == podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11").chorobowe == Decimal("138.47")
    assert podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-12").chorobowe == Decimal("0.00")
    conn.close()


def test_zmiana_chorobowej_odmawia_bez_dnia_zlego_miesiaca_i_daty_bez_potwierdzenia(tmp_path, przecietne_2026):
    """Zmiana, która już działa, wymaga pierwszego dnia miesiąca z wniosku. Data w środku miesiąca i data
    spoza okresu odmawiają kodem okresu. Data przeszła bez potwierdzenia, że to dzień z wniosku, odmawia kodem daty.
    Poprawka od początku okresu bez dnia idzie przez kontrolę korekty DRA."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _zmiana_chorobowej_z_oplata_grudnia(conn)

    def odmowa(od: str | None) -> str:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_podatki.ustaw_chorobowa_wspolnika(
                cfg,
                conn,
                kontekst=kontekst_testowy("chorobowa"),
                chorobowa_tekst="nie",
                od_miesiaca_tekst=od,
                dzisiaj=date(2026, 11, 20),
            )
        return blad.value.kod

    # Bez dnia poprawka od początku okresu idzie przez kontrolę korekty DRA, bo grudzień jest opłacony.
    assert odmowa(None) == "podatki.korekta_dra_bez_potwierdzenia"
    assert odmowa("2026-09-01") == "podatki.korekta_dra_bez_potwierdzenia"
    assert odmowa("2026-11-01") == podatki_wspolnik.KOD_CHOROBOWA_DATA_PRZESZLA
    assert odmowa("2026-12-15") == podatki_wspolnik.KOD_CHOROBOWA_OD
    conn.close()


def test_poprawka_pierwszej_odpowiedzi_z_oplacona_skladka_odmawia_bez_korekty_dra(tmp_path, przecietne_2026):
    """Pierwsza odpowiedź „tak” od 1.09 i wpłacona składka za grudzień. Poprawka na „nie” bez dnia zmienia składkę
    grudnia (chorobowa 0,00 zł zamiast liczonej), więc bez potwierdzenia odmawia kodem korekty DRA i wymienia grudzień.
    Nic nie zapisuje do okresu ani dziennika. Ręcznie: poprawka zmienia tylko grudzień, bo wrzesień bez wpłaty nie jest rozliczony."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _zmiana_chorobowej_z_oplata_grudnia(conn)
    okres_id = podatki_wspolnik.okres_do_zgloszenia(conn).id
    # Poprawka od początku okresu: `_zmiana_chorobowej_z_oplata_grudnia` ustawia odpowiedź „tak” od razu, bez zmian
    # z dniem, więc poprawka idzie bez `od_miesiaca_tekst` i liczy rozliczone miesiące okresu.

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.ustaw_chorobowa_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("chorobowa"),
            chorobowa_tekst="nie",
            dzisiaj=date(2026, 11, 20),
        )
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert "2026-12" in str(blad.value)
    assert podatki_wspolnik.okres_do_zgloszenia(conn).chorobowa is True
    assert podatki_wspolnik.zmiany_chorobowej(conn, okres_id) == ()
    conn.close()


def test_zmiana_chorobowej_z_data_przeszla_bez_potwierdzenia_odmawia_i_nic_nie_zapisuje(tmp_path, przecietne_2026):
    """Wrzesień bez wpłat i odpowiedź „tak”. Zmiana na „nie” od 1.10.2026, zapisywana 22.12.2026, to data przeszła.
    Bez potwierdzenia, że to dzień z wniosku, usługa odmawia i nie zapisuje niczego, ani do okresu, ani do dziennika."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None, tytul_skladek="wspolnik"
    )
    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=True)
    conn.commit()
    okres_id = podatki_wspolnik.okres_do_zgloszenia(conn).id

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.ustaw_chorobowa_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("chorobowa"),
            chorobowa_tekst="nie",
            od_miesiaca_tekst="2026-10-01",
            dzisiaj=date(2026, 12, 22),
        )
    assert blad.value.kod == podatki_wspolnik.KOD_CHOROBOWA_DATA_PRZESZLA
    assert "2026-10-01" in str(blad.value)
    assert podatki_wspolnik.okres_do_zgloszenia(conn).chorobowa is True
    assert podatki_wspolnik.zmiany_chorobowej(conn, okres_id) == ()
    conn.close()


def test_zmiana_chorobowej_z_data_przeszla_z_potwierdzeniem_liczy_skladki_reczne(tmp_path, przecietne_2026):
    """Z potwierdzeniem, że 1.10.2026 to dzień z wniosku złożonego w ZUS, zmiana idzie i nie wymaga korekty DRA,
    bo nic za te miesiące nie jest zapłacone ani złożone. Wrzesień zostaje przy 2,45 %: 5 652,00 × 2,45 % = 138,474,
    czyli 138,47 zł. Październik i listopad wypadają bez chorobowej, więc 0,00 zł. Dziennik ma datę i odpowiedź."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu=None)
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None, tytul_skladek="wspolnik"
    )
    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=True)
    conn.commit()

    komunikat = uslugi_podatki.ustaw_chorobowa_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("chorobowa"),
        chorobowa_tekst="nie",
        od_miesiaca_tekst="2026-10-01",
        potwierdzam_date_z_wniosku=True,
        dzisiaj=date(2026, 12, 22),
    )

    assert "2026-10-01" in komunikat
    assert "korektę DRA" not in komunikat
    assert podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09").chorobowe == Decimal("138.47")
    assert podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-10").chorobowe == Decimal("0.00")
    assert podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-11").chorobowe == Decimal("0.00")
    dane_po = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'okres_wspolnika_chorobowa' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert "2026-10-01" in dane_po
    conn.close()


def test_pierwsza_odpowiedz_w_okresie_nie_przyjmuje_dnia(tmp_path, przecietne_2026):
    """Pierwsza odpowiedź obowiązuje od początku okresu, więc podanie dnia to odmowa, a nie cicha zmiana."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    podatki_wspolnik.zapisz_okres(
        conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None, tytul_skladek="wspolnik"
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.ustaw_chorobowa_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("chorobowa"),
            chorobowa_tekst="tak",
            od_miesiaca_tekst="2026-12-01",
            dzisiaj=date(2026, 11, 20),
        )
    assert blad.value.kod == podatki_wspolnik.KOD_CHOROBOWA_OD
    assert podatki_wspolnik.okres_do_zgloszenia(conn).chorobowa is None
    conn.close()


def test_poprawka_pierwszej_odpowiedzi_bez_rozliczen_przechodzi_bez_dnia(tmp_path, przecietne_2026):
    """Pomyłkę przy pierwszym wpisie wolno poprawić bez dnia, dopóki w okresie nic nie jest rozliczone ani
    zmienione: nic nie zaczynało działać, więc nie ma korekty do złożenia."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _wspolnik_od_wrzesnia(conn, "wspolnik")

    komunikat = uslugi_podatki.ustaw_chorobowa_wspolnika(
        cfg, conn, kontekst=kontekst_testowy("chorobowa"), chorobowa_tekst="tak"
    )

    assert "Poprawiono" in komunikat
    assert podatki_wspolnik.okres_do_zgloszenia(conn).chorobowa is True
    conn.close()


def test_poprawka_pierwszej_odpowiedzi_z_oplaconym_miesiacem_wymaga_korekty_dra(tmp_path, przecietne_2026):
    """Pierwsza odpowiedź „tak” poprawiona na „nie” bez dnia zmienia składkę grudnia 2026, który jest już opłacony.
    Bez potwierdzenia usługa odmawia, wymienia grudzień i nic nie zapisuje. Z `potwierdzam_korekte_dra` poprawka idzie,
    a grudzień trafia do komunikatu i do dziennika jako miesiąc do korekty DRA."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _zmiana_chorobowej_z_oplata_grudnia(conn)
    okres_id = podatki_wspolnik.okres_do_zgloszenia(conn).id

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.ustaw_chorobowa_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("chorobowa"),
            chorobowa_tekst="nie",
            dzisiaj=date(2026, 11, 20),
        )
    assert blad.value.kod == "podatki.korekta_dra_bez_potwierdzenia"
    assert "2026-12" in str(blad.value)
    assert podatki_wspolnik.okres_do_zgloszenia(conn).chorobowa is True
    assert podatki_wspolnik.zmiany_chorobowej(conn, okres_id) == ()

    komunikat = uslugi_podatki.ustaw_chorobowa_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("chorobowa"),
        chorobowa_tekst="nie",
        potwierdzam_korekte_dra=True,
        dzisiaj=date(2026, 11, 20),
    )
    assert "Poprawiono" in komunikat
    assert "2026-12" in komunikat
    assert "korektę DRA" in komunikat
    assert podatki_wspolnik.okres_do_zgloszenia(conn).chorobowa is False
    dane_po = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'okres_wspolnika_chorobowa' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert "2026-12" in dane_po
    conn.close()


def test_niezaplacone_skladki_wspolnika_sa_zalegloscia(tmp_path, przecietne_2026):
    """Termin wpłaty za wrzesień 2026 to 20.10.2026. Dzień później brakuje całej kwoty z płatności miesiąca."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu=None)
    _etat_przed_wspolnikiem(conn)
    _wspolnik_od_wrzesnia(conn, "wspolnik")
    dzien = date(2026, 10, 21)

    pozycja = uslugi_rozliczenie._zobowiazanie_skladek_wspolnika(cfg, conn, "2026-09", dzien)
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzien)
    conn.close()

    assert pozycja is not None and pozycja.kwota is not None
    wplaty_zus = [(z.okres, z.termin, z.brakuje) for z in wynik.pozycje if (z.obowiazek, z.czego_brak) == ("ZUS DRA", "wpłata")]
    assert wplaty_zus == [("2026-09", date(2026, 10, 20), pozycja.kwota)]


def test_bez_okresu_wspolnika_brak_pozycji_zus(tmp_path, przecietne_2026):
    """Bez okresu wspólnika w miesiącu pozycja ZUS nie powstaje: płatności JDG zostają jak były."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    pozycja = uslugi_rozliczenie._zobowiazanie_skladek_wspolnika(cfg, conn, "2026-09", DZIS)
    conn.close()
    assert pozycja is None


def test_platnik_jdg_z_okresem_wspolnika_odmawia(tmp_path, przecietne_2026):
    # Zdrowotna wspólnika za wrzesień 2026 to 810,00 zł (jak w teście DRA właściciela wyżej). RCA płatnika jej nie niesie,
    # więc bez odmowy DRA płatnika zaniżałaby IX.02 o 810,00 zł. Bez poprawki `_platnik_jdg` zwraca blok bez tej składki.
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _wspolnik_od_wrzesnia(conn, "jdg")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus._platnik_jdg(cfg, conn, "2026-09", DZIS)
    conn.close()
    assert blad.value.kod == "zus.dra_rca_wspolnik"


def _zawieszenie_wrzesnia(conn) -> None:
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2026-09-01', '2026-09-30', 'wniosek testowy')"
    )
    conn.commit()


def test_zawieszona_jdg_ryczaltu_z_tytulem_wspolnika_bez_bloku_xi_jdg(tmp_path, przecietne_2026):
    """Ryczałt zawieszony w całym wrześniu 2026 z tytułem wspólnika: JDG nie płaci za siebie, więc zdrowotna JDG jest 0 zł
    i blok XI nie niesie ryczałtu (p12–p17). Zostaje składka wspólnika 810,00 zł w VI.02 i XI p18–p20.
    Bez poprawki `_zbuduj_dra` liczył zdrowotną JDG z przychodu i blok XI z ryczałtu."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu=None, forma_profilu="ryczalt")
    _wspolnik_od_wrzesnia(conn, "wspolnik")
    _zawieszenie_wrzesnia(conn)

    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    assert wynik.forma == "ryczalt"
    assert wynik.skladka == Decimal("0.00")
    assert wynik.skladka_wspolnika == Decimal("810.00")
    # IX.02 = składki wspólnika i FP/FS z trybu + składka wspólnika, bez zdrowotnej JDG.
    assert wynik.do_zaplaty == tryb.suma_do_zaplaty + Decimal("810.00")
    xi = etree.fromstring(wynik.xml).xpath("/k:KEDU/k:ZUSDRA/k:XI", namespaces={"k": PRZESTRZEN_NAZW})[0]
    assert [el.tag.rsplit("}", 1)[-1] for el in xi] == ["p18", "p19", "p20"]
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "810.00"
    _sprawdz_xsd(wynik)


def test_zawieszona_jdg_z_tytulem_jdg_odmawia_kodu_zamiast_zgadywac(tmp_path, przecietne_2026):
    """Tytuł jdg przy zawieszeniu w całym miesiącu: składka zdrowotna wspólnika zostaje w DRA, ale tryb składek nie podaje
    kodu tytułu dla zawieszonego miesiąca, więc program odmawia kodem `zus.zawieszenie_jdg_tytul`. Bez poprawki odmowa
    miała kod `zus.zawieszenie`, bo sprawdzano tytuł wspólnika."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _wspolnik_od_wrzesnia(conn, "jdg")
    _zawieszenie_wrzesnia(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()
    assert blad.value.kod == "zus.zawieszenie_jdg_tytul"


def test_zawieszona_jdg_z_tytulem_wspolnika_buduje_dra_ze_skladkami_wspolnika(tmp_path, przecietne_2026):
    """JDG zawieszona w calym wrzesniu 2026, a tytul skladek to wspolnik (05 43 00). Zawieszenie zwalnia z DRA tylko
    platnika skladek wylacznie za siebie (art. 36a ust. 3 u.s.u.s.), wiec DRA powstaje. Podstawa wspolnika 5 652,00 zl,
    emerytalna 1 103,27 zl i rentowa 452,16 zl z trybu wspolnika, zdrowotna wspolnika 810,00 zl. Zdrowotna JDG w
    zawieszonym miesiacu to 0,00 zl. Przed poprawka odmowa `zus.zawieszenie`."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu=None)
    _wspolnik_od_wrzesnia(conn, "wspolnik")
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2026-09-01', '2026-09-30', 'wniosek testowy')"
    )
    conn.commit()

    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    assert tryb.kod_tytulu == "054300"
    assert tryb.emerytalne == Decimal("1103.27")
    assert tryb.rentowe == Decimal("452.16")

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    assert wynik.kod_tytulu == "054300"
    assert wynik.skladka == Decimal("0.00")
    assert wynik.skladka_wspolnika == Decimal("810.00")
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:X/k:p1/k:p1") == "0543"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "810.00"
    _sprawdz_xsd(wynik)


def test_wspolnik_z_etatem_od_minimalnej_zeruje_skladki_i_daje_dra_z_kodem_0543(tmp_path, przecietne_2026):
    """Właściciel z etatem 5 000,00 zł (ponad minimalne 4 806,00 zł z 2026 r.) i tytułem wspólnika we wrześniu 2026 r.
    Składki społeczne z tytułu wspólnika są dobrowolne, na wniosek (art. 9 ust. 1 u.s.u.s.), więc tryb ma kod 05 43 00 i zero
    w każdej pozycji społecznej, a DRA z tym kodem powstaje. JDG trwa, więc płaci swój zdrowotną 432,54 zł (9 % z 4 806,00 zł);
    zdrowotna wspólnika 810,00 zł zostaje. IX.02 = 432,54 + 810,00 = 1 242,54 zł. Przed poprawką tryb odmawiał kodem
    `podatki.wspolnik_dobrowolny_przy_etacie`."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _wspolnik_od_wrzesnia(conn, "wspolnik")

    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    assert tryb.kod_tytulu == "054300"
    assert tryb.podstawa == Decimal("0.00")
    assert tryb.suma == Decimal("0.00")
    assert tryb.fp_fs == Decimal("0.00")
    assert tryb.suma_do_zaplaty == Decimal("0.00")

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    assert wynik.kod_tytulu == "054300"
    assert wynik.skladka == Decimal("432.54")
    assert wynik.skladka_wspolnika == Decimal("810.00")
    assert wynik.do_zaplaty == Decimal("1242.54")
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:X/k:p1/k:p1") == "0543"
    _sprawdz_xsd(wynik)


def test_wspolnik_z_etatem_od_minimalnej_wyjasnia_dobrowolnosc_na_ekranie_zaliczki(tmp_path, przecietne_2026):
    """Zaliczka za wrzesień 2026 r. przy etacie 5 000,00 zł: składki społeczne odliczone z działalności to 0,00 zł, a wyjaśnienie
    na ekranie podaje obie kwoty (etat i minimalne wynagrodzenie) oraz to, że dobrowolne składki rozlicza się w e-Płatniku
    albo PUE ZUS, bo program ich nie liczy."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _wspolnik_od_wrzesnia(conn, "wspolnik")

    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-09")
    conn.close()

    assert dane.skladki_spoleczne_miesiac == Decimal("0.00")
    assert "dobrowolne" in dane.skladki_spoleczne_wyjasnienie
    assert "podstawa z etatu 5000.00 zł" in dane.skladki_spoleczne_wyjasnienie
    assert "minimalne wynagrodzenie 4806.00 zł" in dane.skladki_spoleczne_wyjasnienie
    assert "PUE ZUS" in dane.skladki_spoleczne_wyjasnienie


@pytest.mark.parametrize("tytul", ["jdg", "wspolnik", None])
def test_po_zakonczeniu_jdg_etat_od_minimalnej_zeruje_skladki_niezaleznie_od_tytulu(tmp_path, przecietne_2026, tytul):
    """JDG zakończona 30.06.2026, okres wspólnika trwa od 1.09.2026, etat 5 000,00 zł. Po zakończeniu JDG tytuł nie
    rozstrzyga, a składki społeczne są dobrowolne: tryb ma kod 05 43 00 i zero przy każdym wyborze, także bez wyboru
    (brak tytułu nie daje odmowy). Wyjaśnienie podaje etat i minimalne wynagrodzenie."""
    _plik, _cfg, conn = _baza(tmp_path, od=date(2026, 1, 1), podstawa_er_z_etatu="5000.00")
    _wspolnik_od_wrzesnia(conn, tytul)

    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09", data_zakonczenia=date(2026, 6, 30))
    wyjasnienie = podatki_skladki_spoleczne.zdanie_o_dobrowolnych_skladkach_wspolnika(conn, "2026-09", tryb.kod_tytulu)
    conn.close()

    assert tryb.kod_tytulu == "054300"
    assert tryb.podstawa == Decimal("0.00")
    assert tryb.suma == Decimal("0.00")
    assert "podstawa z etatu 5000.00 zł" in wyjasnienie
    assert "minimalne wynagrodzenie 4806.00 zł" in wyjasnienie


@pytest.mark.parametrize(("etat", "dobrowolne"), [("4806.00", True), ("4805.99", False)])
def test_etat_rowny_minimalnemu_zeruje_a_o_grosz_nizszy_zostawia_skladki(tmp_path, przecietne_2026, etat, dobrowolne):
    """Minimalne wynagrodzenie 2026 r. to 4 806,00 zł. Podstawa równa minimalnej czyni składki dobrowolnymi (zero, DRA
    z 05 43 00 i zdrowotną wspólnika: IX.02 = 432,54 + 810,00). Podstawa o grosz niższa ma skutek braku etatu: składki
    obowiązkowe z pełnymi kwotami (5 652,00 zł, emerytalna 1 103,27 zł, rentowa 452,16 zł, wypadkowa 94,39 zł, suma
    1 649,82 zł), IX.02 = 1 649,82 + 432,54 + 810,00 = 2 892,36 zł."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu=None)
    _etat_przed_wspolnikiem(conn, etat)
    _wspolnik_od_wrzesnia(conn, "wspolnik")

    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    if dobrowolne:
        assert tryb.podstawa == Decimal("0.00")
        assert tryb.suma == Decimal("0.00")
    else:
        assert tryb.podstawa == Decimal("5652.00")
        assert tryb.emerytalne == Decimal("1103.27")
        assert tryb.rentowe == Decimal("452.16")
        assert tryb.wypadkowe == Decimal("94.39")
        assert tryb.suma == Decimal("1649.82")

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    assert wynik.do_zaplaty == (Decimal("1242.54") if dobrowolne else Decimal("2892.36"))


def test_wspolnik_z_etatem_od_minimalnej_bez_odpowiedzi_o_chorobowa_nie_odmawia(tmp_path, przecietne_2026):
    """Przy dobrowolnych składkach brak odpowiedzi o chorobową nie daje odmowy: chorobowa wymaga obowiązkowych
    emerytalnego i rentowych (art. 11 ust. 2 u.s.u.s.). Odpowiedź „tak” też nie dolicza 2,45 %, bo składek społecznych nie ma."""
    _plik, _cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    podatki_wspolnik.zapisz_okres(conn, obowiazuje_od=date(2026, 9, 1), obowiazuje_do=None, tytul_skladek="wspolnik")
    conn.commit()

    bez_odpowiedzi = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    podatki_wspolnik.ustaw_chorobowa(conn, chorobowa=True)
    conn.commit()
    z_odpowiedzia_tak = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    conn.close()

    assert bez_odpowiedzi.kod_tytulu == "054300"
    assert bez_odpowiedzi.chorobowe == Decimal("0.00")
    assert z_odpowiedzia_tak.chorobowe == Decimal("0.00")
    assert z_odpowiedzia_tak.suma == Decimal("0.00")


def test_wspolnik_ponizej_progu_wieku_placi_fp_i_fs(tmp_path, przecietne_2026):
    """Właściciel urodzony 1990-01-01 (PESEL 90010112349, suma kontrolna zgodna) ma 36 lat w 2026 r., czyli poniżej
    progu z art. 261 ustawy o rynku pracy. FP 1,00 % + FS 1,45 % = 2,45 % od 5 652,00 zł = 138,474 zł → 138,47 zł.
    IX.02 = 1 649,82 + 138,47 + 432,54 (zdrowotna JDG) + 810,00 = 3 030,83 zł; pozycja ZUS = 3 030,83 − 432,54 = 2 598,29 zł.
    Bez FP w programie IX.02 wynosiłby 2 892,36 zł, a tryb składek nie miałby `fp_fs`."""
    _plik, cfg, conn = _baza(
        tmp_path,
        zakres=("zdrowotne",),
        pesel="90010112349",
        data_urodzenia="1990-01-01",
        podstawa_er_z_etatu=None,
    )
    _etat_przed_wspolnikiem(conn)
    _wspolnik_od_wrzesnia(conn, "wspolnik")

    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    assert tryb.fp_fs == Decimal("138.47")
    assert tryb.suma_do_zaplaty == Decimal("1788.29")

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    pozycja = uslugi_rozliczenie._zobowiazanie_skladek_wspolnika(cfg, conn, "2026-09", DZIS)
    conn.close()

    assert wynik.do_zaplaty == Decimal("3030.83")
    assert pozycja is not None and pozycja.kwota == Decimal("2598.29")
    _sprawdz_xsd(wynik)
