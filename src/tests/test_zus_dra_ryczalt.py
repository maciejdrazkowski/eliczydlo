"""Składka zdrowotna ryczałtu w DRA płatnika (`uslugi.zus._zdrowotna_wlasciciela`): kwota
z ewidencji przychodów (art. 81 ust. 2f ustawy o świadczeniach), nie z dochodu.

Ręcznie: przychód narastająco 10 000 zł do progu niskiego, czyli 60 % przeciętnego
wynagrodzenia z IV kwartału 2025 r. 9 228,64 zł (obwieszczenie GUS, M.P. 2026 poz. 117):
podstawa 9 228,64 × 60 % = 5 537,184, po zaokrągleniu 5 537,18 zł; składka 5 537,18 × 9 % =
498,3462, po zaokrągleniu 498,35 zł (art. 79 ust. 1). Ta sama kwota jest w planie kroku K2.18.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zus import kedu
from tests.conftest import XSD_DIR, oznacz_podmiot
from tests.test_uslugi_ryczalt import _dodaj, _zbuduj_baze
from tests.test_zus_kedu import DZIS, _baza, _dane_dra, _pole, _profil
from tests.test_zus_kedu_platnika import _cfg, _godziny_zlecenia, _profil_ryczalt, _stopa, _umowa, _wlasciciel_jdg


def test_skladka_ryczaltu_w_dra_liczy_sie_z_ewidencji(tmp_path):
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        wynik, podstawa, przychod = uslugi_zus._zdrowotna_wlasciciela(
            conn, "2026-03", Decimal("3499.50"), cfg.data_rozpoczecia
        )
    finally:
        conn.close()
    assert wynik.forma == "ryczalt"
    assert podstawa == Decimal("5537.18")
    # Ryczałt nie ma dochodu: podstawa idzie do XI p16, przychód narastająco do p13.
    assert wynik.dochod_podstawy == Decimal("0")
    assert przychod == Decimal("10000")
    assert wynik.stopa == Decimal("0.09")
    assert wynik.skladka == Decimal("498.35")


def test_dra_ryczaltu_niesie_przychod_w_xi_p13_i_podstawe_w_p16(tmp_path):
    # Blok XI przy ryczałcie to p12–p17 wg EWD 2.27 (III.E): p12 forma ryczałt, p13 suma przychodów
    # w bieżącym roku, p14 „false” (składka od przychodów bieżącego roku, nie poprzedniego), p16 podstawa
    # wymiaru, p17 należna składka. Podstawa 5 537,18 zł i składka 498,35 zł jak wyżej.
    dane = _dane_dra(
        okres="2026-03",
        forma="ryczalt",
        dochod_podstawy=Decimal("0"),
        przychod_roku=Decimal("10000"),
        podstawa=Decimal("5537.18"),
        skladka=Decimal("498.35"),
    )
    xml = kedu.buduj_xml(dane, katalog_xsd=XSD_DIR)
    xi = {el.tag.rsplit("}", 1)[-1]: el.text for el in etree.fromstring(xml).xpath("//*[local-name()='XI']/*")}
    assert xi == {
        "p12": "true",
        "p13": "10000.00",
        "p14": "false",
        "p16": "5537.18",
        "p17": "498.35",
    }


def test_dra_ryczaltu_bez_przychodu_odmawia():
    with pytest.raises(NieprawidloweDaneError):
        kedu.buduj_xml(_dane_dra(okres="2026-03", forma="ryczalt"), katalog_xsd=XSD_DIR)


def test_dra_ryczaltu_odejmuje_skladki_spoleczne_od_przychodu_do_progu(tmp_path):
    # Art. 81 ust. 2g: przychód 65 000 zł minus składki społeczne 10 000 zł zapłacone do czerwca to próg 55 000 zł.
    # Składka z 60 % przeciętnego wynagrodzenia: 5 537,18 zł × 9 % = 498,35 zł. DRA niesie w p13 właśnie 55 000 zł.
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="65000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 1, 15))
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
            data_wplaty=date(2026, 6, 20),
            okres="2026-01",
            kwota=Decimal("10000"),
        )
        wynik, podstawa, przychod = uslugi_zus._zdrowotna_wlasciciela(
            conn, "2026-06", Decimal("3499.50"), cfg.data_rozpoczecia
        )
    finally:
        conn.close()
    assert przychod == Decimal("55000")
    assert podstawa == Decimal("5537.18")
    assert wynik.skladka == Decimal("498.35")


def test_dra_ryczaltu_przy_skladkach_wyzszych_od_przychodu_niesie_zero(tmp_path):
    # Przychód stycznia 1 000 zł, składki społeczne za styczeń 1 926 zł: wynik minus 926 zł. Ujemnej kwoty KEDU nie
    # przyjmuje, więc p13 to 0 zł (jak przy stracie w bloku XI). Próg 60 % daje podstawę 5 537,18 zł i składkę
    # 498,35 zł, jak przy zerowym przychodzie.
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="1000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 1, 15))
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
            data_wplaty=date(2026, 1, 25),
            okres="2026-01",
            kwota=Decimal("1926"),
        )
        wynik, podstawa, przychod = uslugi_zus._zdrowotna_wlasciciela(
            conn, "2026-01", Decimal("3499.50"), cfg.data_rozpoczecia
        )
    finally:
        conn.close()
    assert przychod == Decimal("0")
    assert podstawa == Decimal("5537.18")
    assert wynik.skladka == Decimal("498.35")


def test_skladka_ryczaltu_w_dra_przy_braku_przychodu_jest_minimalna_podstawa_zero(tmp_path):
    # Próg niski (60 %) obejmuje także zero przychodów narastająco, więc bez wpisów podstawa
    # to te same 60 % przeciętnego wynagrodzenia.
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        wynik, podstawa, _przychod = uslugi_zus._zdrowotna_wlasciciela(
            conn, "2026-03", Decimal("3499.50"), cfg.data_rozpoczecia
        )
    finally:
        conn.close()
    assert wynik.forma == "ryczalt"
    assert podstawa == Decimal("5537.18")
    assert wynik.skladka == Decimal("498.35")


def test_kwiecien_ryczaltu_bez_rocznego_rozliczenia_odmawia(tmp_path):
    # Ryczałt ma roczne rozliczenie składki zdrowotnej (art. 81 ust. 2e, 2j i 2ka ustawy o świadczeniach), a program
    # go jeszcze nie liczy. Profil ryczałtu od 1.01.2025 daje rok składkowy 2025/2026 na ryczałcie, więc DRA za
    # kwiecień 2026 odmawia i nie zbiera pliku bez bloku XII, który zaniżałby dopłatę. Bez poprawki zwracało None.
    # Start działalności w configu musi być tym samym dniem co profil, bo rok 2025 liczy się tylko od startu.
    cfg, conn = _zbuduj_baze(tmp_path, data_rozpoczecia=date(2025, 1, 1))
    try:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_zus._roczne_rozliczenie_wlasciciela(cfg, conn, "2026-04", date(2026, 5, 10))
    finally:
        conn.close()
    assert blad.value.kod == "zus.dra_roczne_ryczalt"
    # Komunikat mówi o roku kalendarzowym na ryczałcie, podaje polecenie z kwotami i miejsce złożenia DRA.
    assert "rok kalendarzowy 2025 był na ryczałcie" in str(blad.value)
    assert "ryczalt zdrowotna-roczna --rok 2025 --miesiace N" in str(blad.value)
    assert "w ePłatniku albo PUE ZUS" in str(blad.value)


def test_kwiecien_po_zmianie_na_ryczalt_od_stycznia_ma_wlasna_odmowe(tmp_path, monkeypatch):
    """Liniowy od 14.07.2026 do 31.12.2026, ryczałt od 1.01.2027. Rok składkowy 2026/2027 nie był na ryczałcie, na
    ryczałcie jest tylko jego ostatni miesiąc, styczeń 2027. DRA za kwiecień 2027 odmawia, ale z powodem o styczniu,
    a nie o całym roku na ryczałcie. Rozliczenie jest podstawione, bo jego kwoty sprawdza test_podatki_skladka_roczna."""
    _plik_config, cfg, conn = _baza(tmp_path, forma_profilu=None)
    for od, do, forma in (
        (date(2026, 7, 14), date(2026, 12, 31), "liniowy"),
        (date(2027, 1, 1), None, "ryczalt"),
    ):
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=od,
            obowiazuje_do=do,
            forma_opodatkowania=forma,
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="US Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
        )
    monkeypatch.setattr(
        uslugi_podatki,
        "rozliczenie_roczne_skladki",
        lambda *_a, **_k: SimpleNamespace(styczen_na_ryczalcie=True, rok_skladkowy=2026),
    )
    try:
        # Start 14.07 w środku miesiąca: profil każdego miesiąca bierze się od dnia startu, więc styczeń 2027 jest
        # jedynym miesiącem na ryczałcie, a lipiec-grudzień 2026 są liniowe. Dzień sprzed startu dałby brak profilu i zwrócone None.
        assert uslugi_zus._formy_roku_skladkowego(cfg, conn, 2026) == {
            "2026-07": "liniowy",
            "2026-08": "liniowy",
            "2026-09": "liniowy",
            "2026-10": "liniowy",
            "2026-11": "liniowy",
            "2026-12": "liniowy",
            "2027-01": "ryczalt",
        }
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_zus._roczne_rozliczenie_wlasciciela(cfg, conn, "2027-04", date(2027, 5, 10))
    finally:
        conn.close()
    assert blad.value.kod == "zus.dra_roczne_zmiana_na_ryczalt"


def test_ryczalt_od_1_stycznia_nie_ma_rocznego_i_dra_za_kwiecien_powstaje(tmp_path, przecietne_iv_kw):
    # Ryczałt od 1.01.2027. Rok składkowy 2026/2027 ma tylko styczeń 2027, a rok kalendarzowy 2026 był poza działalnością,
    # więc nie ma rocznego rozliczenia (art. 81 ust. 2e ustawy o świadczeniach). DRA za kwiecień 2027 powstaje bez bloku XII,
    # z dopłatą roczną 0,00 zł.
    _plik_config, cfg, conn = _baza(tmp_path, forma_profilu=None, od=date(2027, 1, 1))
    # Kwota przeciętnego wynagrodzenia za 2027 r. nie jest w rejestrze (obwieszczenie GUS), więc scena ją podstawia.
    # Asercje tego testu (dopłata 0,00 i brak bloku XII) jej nie zależą.
    przecietne_iv_kw(2027, Decimal("9228.64"))
    try:
        _profil(conn, "ryczalt", od=date(2027, 1, 1))
        assert uslugi_zus._formy_roku_skladkowego(cfg, conn, 2026) == {"2027-01": "ryczalt"}
        assert uslugi_zus._roczne_rozliczenie_wlasciciela(cfg, conn, "2027-04", date(2027, 5, 10)) is None
        wynik = uslugi_zus.dra_kedu(cfg, conn, "2027-04", dzis=date(2027, 5, 10))
    finally:
        conn.close()
    assert wynik.forma == "ryczalt"
    assert wynik.doplata_roczna == Decimal("0.00")
    assert wynik.zwrot_roczny == Decimal("0.00")


def test_ryczalt_od_polowy_stycznia_nie_ma_rocznego(tmp_path):
    # Ta sama reguła przy starcie 14.01.2027: dzień profilu w miesiącu startu to dzień startu, więc styczeń jest na ryczałcie,
    # a rok składkowy nie ma innego miesiąca.
    _plik_config, cfg, conn = _baza(tmp_path, forma_profilu=None, od=date(2027, 1, 14))
    try:
        _profil(conn, "ryczalt", od=date(2027, 1, 14))
        assert uslugi_zus._formy_roku_skladkowego(cfg, conn, 2026) == {"2027-01": "ryczalt"}
        assert uslugi_zus._roczne_rozliczenie_wlasciciela(cfg, conn, "2027-04", date(2027, 5, 10)) is None
    finally:
        conn.close()


def test_roczna_na_ryczalcie_zatrzymuje_plik_a_kwota_zostaje_miesieczna(tmp_path, przecietne_iv_kw):
    # Ryczałt od 14.07.2026: rok kalendarzowy 2026 był na ryczałcie, więc DRA za kwiecień 2027 nie powstaje (odmowa pliku).
    # Kwota złożenia zostaje miesięczna i niesie zdanie, że dopłaty rocznej w niej nie ma, z tą samą drogą co odmowa.
    _plik_config, cfg, conn = _baza(tmp_path, forma_profilu=None)
    # Kwota przeciętnego wynagrodzenia za 2027 r. nie jest w rejestrze, a kwietniowa DRA 2027 liczy z niej składkę
    # miesięczną. Scena podstawia kwotę; asercje tego testu jej nie zależą.
    przecietne_iv_kw(2027, Decimal("9228.64"))
    try:
        _profil(conn, "ryczalt", od=date(2026, 7, 14))
        assert uslugi_zus._formy_roku_skladkowego(cfg, conn, 2026) == {
            "2026-07": "ryczalt",
            "2026-08": "ryczalt",
            "2026-09": "ryczalt",
            "2026-10": "ryczalt",
            "2026-11": "ryczalt",
            "2026-12": "ryczalt",
            "2027-01": "ryczalt",
        }
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_zus.dra_kedu(cfg, conn, "2027-04", dzis=date(2027, 5, 10))
        assert blad.value.kod == "zus.dra_roczne_ryczalt"
        assert "ryczalt zdrowotna-roczna --rok 2026 --miesiace N" in str(blad.value)
        naleznosc = uslugi_zus.naleznosc_skladek_wlasciciela(cfg, conn, "2027-04", date(2027, 5, 10))
    finally:
        conn.close()
    # Scena to zbieg z etatem (`_baza`: zakres zdrowotny, etat 5000 zł), więc JDG nie ma składek społecznych, a jej
    # składka zdrowotna ma własną pozycję płatności (`naleznosc_skladek_wlasciciela` odejmuje ją od IX.02). Kwota bez
    # zdrowotnej to 0,00; dopłaty rocznej nie ma, bo rok na ryczałcie zatrzymuje plik i zostawia zdanie w uwadze.
    assert naleznosc.kwota == Decimal("0.00")
    assert naleznosc.uwaga.startswith(
        "Dopłata roczna za rok składkowy 2026/2027 nie jest ujęta w tej kwocie: rok kalendarzowy 2026 był na ryczałcie"
    )
    assert "ryczalt zdrowotna-roczna --rok 2026 --miesiace N" in naleznosc.uwaga
    assert "w ePłatniku albo PUE ZUS" in naleznosc.uwaga


def test_dra_kedu_wlasciciela_na_ryczalcie_powyzej_60_tys_niesie_plik_z_kwotami(tmp_path):
    # Przez publiczną ścieżkę `dra_kedu` (JDG bez płatnika, bez osób), nie przez prywatne funkcje.
    # Ręcznie (art. 81 ust. 2f ustawy o świadczeniach): przychód narastająco 65 000 zł jest powyżej progu
    # 60 000 zł, więc 100 % przeciętnego wynagrodzenia: 9 228,64 zł. Składka 9 228,64 × 9 % = 830,5776,
    # po zaokrągleniu 830,58 zł. Plik niesie XI p13 = 65 000,00, p16 = 9228.64, p17 = 830.58 i IX.02 = 830.58
    # (sama zdrowotna, zakres bez składek społecznych).
    # Zbieg z etatem (art. 9 ust. 1a): przy zakresie tylko zdrowotnym bez etatu program odmawia, więc scena ma etat
    # z `_baza` (5 000 zł od startu, ponad minimum 4 806 zł).
    _plik_config, cfg, conn = _baza(tmp_path, forma_profilu="ryczalt", od=date(2026, 1, 1))
    # Każda operacja usługi wymaga zapisanego właściciela bazy (jak po pierwszym otwarciu programu).
    oznacz_podmiot(conn)
    try:
        _dodaj(cfg, conn, kwota="65000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 1, 15))
        wynik = uslugi_zus.dra_kedu(cfg, conn, "2026-03", dzis=DZIS)
    finally:
        conn.close()
    assert wynik.forma == "ryczalt"
    assert wynik.przychod_roku == Decimal("65000")
    assert wynik.podstawa == Decimal("9228.64")
    assert wynik.skladka == Decimal("830.58")
    assert wynik.do_zaplaty == Decimal("830.58")
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p13") == "65000.00"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p16") == "9228.64"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:XI/k:p17") == "830.58"
    assert _pole(wynik.xml, "/k:KEDU/k:ZUSDRA/k:IX/k:p2") == "830.58"


def test_reczny_wpis_dra_platnika_na_ryczalcie_za_kwiecien_przechodzi(tmp_path, kontekst, przecietne_iv_kw):
    # JDG na ryczałcie od 2025 z pracownicą. Lista za grudzień 2026 wypłacona w kwietniu 2027. DRA za kwiecień 2027 zatrzymuje
    # roczne rozliczenie ryczałtu (`zus.dra_roczne_ryczalt`), więc plik nie powstaje, a płatnik składa ją w ePłatniku.
    # Ręczny wpis za ten miesiąc przechodzi zamiast odmowy `zus.dra_platnika_inna_droga` i niesie zdanie o V.02.
    przecietne_iv_kw(2027, Decimal("9228.64"))
    cfg = _cfg(tmp_path, forma="jdg")
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        _profil_ryczalt(conn)
        # DRA za kwiecień 2027 wymaga podstawy co najmniej 6019,80 zł (60 % 10033,00 zł, art. 18 ust. 8 u.s.u.s.).
        _wlasciciel_jdg(conn, podstawa="6019.80")
        _stopa(cfg, conn, kontekst)
        lista_id = uslugi_place.utworz_liste_plac(
            cfg, conn, kontekst=kontekst, miesiac_tekst="2026-12", data_wyplaty_tekst="2027-04-10", numer_tekst="12/2026",
        )
        umowa_id = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa")
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="6000.00", godziny_tekst=_godziny_zlecenia(conn, umowa_id, "6000.00"),
        )
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)

        assert uslugi_zus.dra_poza_programem(cfg, conn, "2027-04") == "zus.dra_roczne_ryczalt"
        wynik = polecenia.odnotuj_zlozenie(
            cfg,
            conn,
            kontekst=kontekst,
            kanal=uslugi_zus.KANAL_ZLOZENIA,
            rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
            zlozono="2027-05-20",
            status="wyslane",
            okres="2027-04",
            identyfikator=None,
            kwota=None,
            sciezka_potwierdzenia=None,
            uwagi=None,
        )
        assert "V.02" in wynik.uwaga
        assert conn.execute(
            "SELECT COUNT(*) FROM zlozenie WHERE kanal = 'zus_dra' AND okres = '2027-04'"
        ).fetchone()[0] == 1
    finally:
        conn.close()
