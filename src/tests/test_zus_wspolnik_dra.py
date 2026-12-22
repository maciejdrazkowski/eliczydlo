"""Wspólnik w DRA właściciela: tytuł składek przy zbiegu z JDG, składka zdrowotna wspólnika w VI.02 i bloku XI,
płatności miesiąca równe sumie DRA.

Liczby policzone ręcznie (rok 2026, owner 05 10 00 od 14.07.2026, wrzesień 2026, bez dochodu z JDG):

* zdrowotna JDG: podstawa minimalna 4 806,00 zł × 9 % = 432,54 zł (wzorzec z test_zus_kedu);
* zdrowotna wspólnika: 100 % przeciętnego wynagrodzenia z fikstury 9 000,00 zł × 9 % = 810,00 zł (art. 81 ust. 2za);
* tytuł wspólnika (05 43 00): najniższa podstawa pełnego ZUS = 60 % prognozy 9 420,00 zł = 5 652,00 zł (art. 18 ust. 8);
  emerytalna 19,52 % = 1 103,27 zł, rentowa 8 % = 452,16 zł, chorobowa dobrowolna nie jest opłacana (0,00),
  FP/FS 0,00, bo właściciel z PESEL-em testowym ma 82 lata, powyżej progu 60 lat (art. 261).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.podatki import skladki_spoleczne as podatki_skladki_spoleczne
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from eliczydlo.podatki.wplaty import RODZAJ_SKLADKI_ZUS_PLATNIKA
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zus.kedu import PRZESTRZEN_NAZW
from tests.conftest import XSD_DIR
from tests.test_zus_kedu import DZIS, _baza, _pole, _sciezka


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


def test_wybor_wspolnika_skladki_z_kodem_0543_od_najnizszej_podstawy(tmp_path, przecietne_2026):
    """Tytuł wspólnika: DRA niesie kod 05 43 00 (X.p1 = 0543), podstawę 5 652,00 zł i składki 19,52 % + 8 %,
    bez preferencji i bez chorobowej. JDG płaci tylko zdrowotną, a VI.02 to jej składka plus 810,00 zł."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _wspolnik_od_wrzesnia(conn, "wspolnik")

    tryb = podatki_skladki_spoleczne.tryb_skladek_w_miesiacu(conn, "2026-09")
    assert tryb.kod_tytulu == "054300"
    assert tryb.podstawa == Decimal("5652.00")
    assert tryb.emerytalne == Decimal("1103.27")
    assert tryb.rentowe == Decimal("452.16")
    assert tryb.chorobowe == Decimal("0.00")
    assert tryb.fp_fs == Decimal("0.00")

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    conn.close()

    assert wynik.kod_tytulu == "054300"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:X/k:p1/k:p1") == "0543"
    assert Decimal(_pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:X/k:p2")) == Decimal("5652.00")
    assert Decimal(_pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IV/k:p37")) == tryb.suma
    assert wynik.skladka_wspolnika == Decimal("810.00")
    assert Decimal(_pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2")) == wynik.skladka + Decimal("810.00")
    # IX.02 = składki wspólnika i FP/FS z trybu + zdrowotna JDG + zdrowotna wspólnika.
    assert wynik.do_zaplaty == tryb.suma_do_zaplaty + wynik.skladka + Decimal("810.00")
    _sprawdz_xsd(wynik)


def test_pozycja_zus_platnosci_rowna_ix02_bez_zdrowotnej_jdg(tmp_path, przecietne_2026):
    """Płatności miesiąca: pozycja ZUS to IX.02 DRA bez zdrowotnej JDG, która ma własną pozycję. Ta sama
    kwota idzie do kodu QR (`przelew_qr` czyta pozycję po rodzaju). Liczy się bez PIT, więc fixture nie potrzebuje
    pełnego roku dochodu."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
    _wspolnik_od_wrzesnia(conn, "wspolnik")

    wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-09", dzis=DZIS)
    pozycja = uslugi_rozliczenie._zobowiazanie_skladek_wspolnika(cfg, conn, "2026-09", DZIS)
    conn.close()

    assert pozycja is not None and pozycja.rodzaj == RODZAJ_SKLADKI_ZUS_PLATNIKA
    assert pozycja.kwota == wynik.do_zaplaty - wynik.skladka
    # W składzie pozycji jest zdrowotna wspólnika 810,00 zł, a resztę dają składki z tytułu 05 43 00 i FP/FS.
    assert pozycja.kwota > Decimal("810.00")


def test_wspolnik_bez_odpowiedzi_o_chorobowa_odmawia_a_zgloszona_liczy_2_45(tmp_path, przecietne_2026):
    """C065#10: wspólnik bez odpowiedzi o dobrowolną chorobową odmawia składek, bo program nie zgaduje.
    Po „tak” podstawa 5 652,00 zł (60% prognozy 9 420,00 zł), chorobowa 2,45% = 138,474 → 138,47 zł.
    Po „nie” chorobowa 0,00 zł."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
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


def test_niezaplacone_skladki_wspolnika_sa_zalegloscia(tmp_path, przecietne_2026):
    """Termin wpłaty za wrzesień 2026 to 20.10.2026. Dzień później brakuje całej kwoty z płatności miesiąca."""
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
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
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00", forma_profilu="ryczalt")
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
    _plik, cfg, conn = _baza(tmp_path, zakres=("zdrowotne",), podstawa_er_z_etatu="5000.00")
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
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:X/k:p1") == "0543"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:VI/k:p2") == "810.00"
    _sprawdz_xsd(wynik)
