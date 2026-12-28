"""Usługa `uslugi.ryczalt.zeznanie_pit28_xml`: zapis zeznania PIT-28(28) do `eksport`, odmowy i
nazwa `.nieaktualny`. Pozycje rachunku są w `test_podatki_pit28_xml.py`; tu sprawdzamy drogę z bazy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.podatki import pit28_xml
from eliczydlo.podatki import pit36_ulgi
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import skladki_spoleczne
from eliczydlo.podatki import wplaty
from eliczydlo.podatki.pit36_xml import AdresPolski
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from tests.conftest import XSD_DIR, kontekst_testowy, oznacz_podmiot, zasiej_zus_wlasciciela
from tests.test_uslugi_ryczalt import _cfg, _dodaj, _przychod_2026, _skladki_2026

ROK = 2026
_NS = {"p": pit28_xml.NAMESPACE_PIT28}
_ADRES = AdresPolski(
    wojewodztwo="mazowieckie",
    powiat="Testowy",
    gmina="Testowo",
    miejscowosc="Testowo",
    kod_pocztowy="00-001",
    nr_domu="1",
    ulica="Testowa",
)


def _profil(conn, *, od: date, do: date | None, wplaty: str) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        obowiazuje_do=do,
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu=wplaty,
    )


def _baza(tmp_path, *, wplaty: str = "miesieczna", pominiete_miesiace: tuple[int, ...] = ()):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    _profil(conn, od=date(2025, 1, 1), do=None, wplaty=wplaty)
    zasiej_zus_wlasciciela(conn, rok=ROK, pominiete_miesiace=pominiete_miesiace)
    return cfg, conn


def _pozycje(sciezka) -> dict[str, str]:
    korzen = etree.fromstring(sciezka.read_bytes())
    return {el.tag.rsplit("}", 1)[-1]: el.text or "" for el in korzen.xpath("//p:PozycjeSzczegolowe/*", namespaces=_NS)}


def _plik(cfg) -> object:
    return cfg.sciezka("eksport") / f"{ROK}-pit28.xml"


def test_zeznanie_zapisuje_plik_przechodzacy_xsd_wzoru_14369(tmp_path):
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="100000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        wynik = uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()

    assert wynik.sciezka == _plik(cfg)
    bajty = wynik.sciezka.read_bytes()
    assert WalidatorXSD(XSD_DIR / pit28_xml.PLIK_XSD).waliduj(bajty).ok
    pozycje = _pozycje(wynik.sciezka)
    # Przychód 100 000 zł; składki społeczne 12 × 1 788,29 zł = 21 459,48 zł (art. 11 ust. 1) są odliczone.
    # Ręcznie: 100 000 − 21 459,48 = 78 540,52, podstawa w pełnych złotych 78 541, ryczałt 12 % = 9 424,92,
    # czyli poz. 232 = 9 425 zł. Przy przychodzie 10 000 zł składki zjadają całość i test porównywałby 0 z 0.
    assert pozycje["P_30"] == "100000.00"
    assert wynik.ryczalt_nalezny == Decimal("9425")
    assert Decimal(pozycje["P_232"]) == Decimal("9425")
    assert not (cfg.sciezka("eksport") / f"{ROK}-pit28.xml.tmp").exists()


def test_wycofany_zapis_nie_zostawia_pliku_pit28(tmp_path):
    # Plik powstaje dopiero po commicie: przerwany blok transakcji nie zostawia XML w `eksport`.
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="100000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        with pytest.raises(RuntimeError):
            with transakcja(conn):
                uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
                raise RuntimeError("przerwanie po zapisie")
    finally:
        conn.close()

    assert not _plik(cfg).exists()


def test_bez_adresu_odmawia_i_nie_zapisuje_pliku(tmp_path):
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    assert blad.value.kod == uslugi_ryczalt.KOD_PIT28_XML_ADRES
    assert not _plik(cfg).exists()


def test_przychod_punktu_4_odmawia_zeznaniem_xml(tmp_path):
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(
            cfg, conn, kwota="1000", punkt="4", dowod="FV/n", data_uzyskania=date(2026, 3, 1), najem_prywatny=True
        )
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    assert blad.value.kod == uslugi_ryczalt.KOD_PIT28_XML_NAJEM
    assert not _plik(cfg).exists()


def test_wplata_ikze_w_roku_odmawia_zeznania_xml(tmp_path):
    # Wpłata 2000,00 zł na IKZE: PIT-28 nie wpisuje jej do poz. 99 i nie odlicza od ryczałtu. Ryczałt 12 %
    # zawyżyłby podatek o 2000 × 12 % = 240 zł, więc XML nie powstaje, a nie zapisuje się zawyżony plik.
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        pit36_ulgi.dodaj_wplate_ikze(conn, ROK, data_wplaty="2026-03-10", kwota=Decimal("2000"))
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    assert blad.value.kod == uslugi_ryczalt.KOD_PIT28_XML_ULGI
    assert not _plik(cfg).exists()


def test_rok_bez_wzoru_odmawia_bez_pliku(tmp_path):
    cfg, conn = _baza(tmp_path)
    try:
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=2027, dzis=date(2028, 1, 20))
    finally:
        conn.close()
    assert blad.value.kod == pit28_xml.KOD_BRAK_WZORU
    assert not (cfg.sciezka("eksport") / "2027-pit28.xml").exists()


def test_zmiana_wplat_w_roku_odmawia(tmp_path):
    # Miesięczne do czerwca, kwartalne od lipca: zeznanie XML wpisuje jeden sposób dla całego roku.
    cfg, conn = _baza(tmp_path)
    try:
        conn.execute("UPDATE profil_podatkowy SET obowiazuje_do = ? WHERE obowiazuje_do IS NULL", (date(2026, 6, 30).isoformat(),))
        _profil(conn, od=date(2026, 7, 1), do=None, wplaty="kwartalna")
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    assert blad.value.kod == uslugi_ryczalt.KOD_PIT28_XML_SPOSOB


def test_zeznanie_xml_za_rok_rozpoczecia_dzialalnosci_w_trakcie_roku(tmp_path):
    # Profil od 1.03.2026: styczeń i luty nie mają profilu i nie wchodzą do sposobu wpłat. Przed poprawką
    # zeznanie odmawiało "Żaden profil podatkowy nie obejmuje dnia 2026-01-01". Przychód 10 000 zł po 12 % (poz. 30).
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    try:
        oznacz_podmiot(conn)
        _profil(conn, od=date(2026, 3, 1), do=None, wplaty="miesieczna")
        # Składka właściciela zaczyna się z działalnością: styczeń i luty nie mają wpłat ani profilu.
        zasiej_zus_wlasciciela(conn, rok=ROK, pominiete_miesiace=(1, 2))
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        wynik = uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    assert _pozycje(wynik.sciezka)["P_30"] == "10000.00"
    # Zeznanie się udało, więc plik jest zapisany (odmowa zostawiałaby go bez zmian).
    assert _plik(cfg).exists()


def test_wplaty_kwartalne_ustawiaja_p_267_i_kwartaly(tmp_path):
    cfg, conn = _baza(tmp_path, wplaty="kwartalna")
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        # Zaliczka za I kwartał wpłacona za marzec: 1 000 zł. Ma wejść do poz. 241 co do grosza, a nie tylko być pozycją.
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
            data_wplaty=date(2026, 4, 20),
            okres="2026-03",
            kwota=Decimal("1000"),
        )
        wynik = uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    pozycje = _pozycje(wynik.sciezka)
    assert pozycje["P_267"] == "1"
    assert "P_239" not in pozycje
    assert Decimal(pozycje["P_241"]) == Decimal("1000")
    assert Decimal(pozycje["P_244"]) == Decimal("0")
    assert Decimal(pozycje["P_250"]) == Decimal("0")
    assert Decimal(pozycje["P_236"]) == Decimal("1000")


def test_odmowa_po_zapisanym_pliku_zmienia_go_na_nieaktualny(tmp_path):
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
        conn.execute("DELETE FROM zeznanie_pit36_dane WHERE rok = ?", (ROK,))
        conn.commit()
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    assert not _plik(cfg).exists()
    assert _plik(cfg).with_name(f"{ROK}-pit28.xml.nieaktualny").exists()
    assert any("nieaktualny" in n for n in blad.value.__notes__)


def test_tekst_zeznania_ma_pozycje_232_do_238(tmp_path):
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="100000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        wynik = uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    tekst = uslugi_ryczalt.tekst_zeznania_pit28(wynik, miejsce=str(wynik.sciezka))
    # Ryczałt 9 425 zł bez wpłat: do zapłaty to cała kwota, nadpłaty nie ma. Porównujemy całe linie, bo
    # zamienione miejscami do_zaplaty i nadplata dają inne napisy w tych samych liniach.
    linie = tekst.splitlines()
    assert "Ryczałt należny (poz. 232): 9425 zł" in linie
    assert "Zaliczki zapłacone (poz. 236): 0 zł" in linie
    assert "Do zapłaty (poz. 237): 9425 zł" in linie
    assert "Nadpłata (poz. 238): 0 zł" in linie
    assert str(wynik.sciezka) in tekst


def test_zeznanie_bez_wplaty_skladki_odmawia_bez_pliku(tmp_path):
    cfg, conn = _baza(tmp_path, pominiete_miesiace=(3,))
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    assert blad.value.kod == skladki_spoleczne.KOD_SKLADKA_NIEOPLACONA
    assert "2026-03" in str(blad.value)
    assert not _plik(cfg).exists()


def test_poz_236_z_pliku_to_wplaty_ryczaltu_a_nie_wyliczone_zaliczki(tmp_path):
    # Przychód 100 000 zł na 12 %, składki społeczne z kartoteki 12 × 1 788,29 zł = 21 459,48 zł: P_232 = 9 425 zł.
    # Bez wpłat P_236 = 0 i P_237 = 9 425 zł. Po wpłacie 10 000 zł za marzec P_236 = 10 000 zł i P_238 (nadpłata)
    # 575 zł. Kwoty czytane z zapisanego pliku: tak wpłata idzie do zeznania, a nie przez pomocnika budującego DanePit28.
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="100000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
        poz = _pozycje(_plik(cfg))
        assert Decimal(poz["P_232"]) == Decimal("9425")
        assert Decimal(poz["P_236"]) == Decimal("0")
        assert Decimal(poz["P_237"]) == Decimal("9425")
        assert "P_238" not in poz

        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
            data_wplaty=date(2026, 4, 20),
            okres="2026-03",
            kwota=Decimal("10000"),
        )
        uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
        poz = _pozycje(_plik(cfg))
        assert Decimal(poz["P_236"]) == Decimal("10000")
        assert Decimal(poz["P_238"]) == Decimal("575")
        assert "P_237" not in poz
    finally:
        conn.close()


def test_zaliczka_pit_na_ryczalcie_przeklasyfikowana_wchodzi_do_poz_236(tmp_path):
    # Zaliczka wpisana jako PIT-36L za marzec (miesiąc na ryczałcie) blokuje PIT-28, a odmowa podaje polecenie.
    # Bez potwierdzenia zmiana nie idzie. Po potwierdzeniu rodzaj to zaliczka ryczałtu, a kwota 1 000 zł, data
    # 20.04 i okres 2026-03 zostają. Poz. 236 pokazuje tę wpłatę, a dziennik ma stary i nowy rodzaj.
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        id_wplaty = wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
            data_wplaty=date(2026, 4, 20),
            okres="2026-03",
            kwota=Decimal("1000"),
        )
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
        assert f"--id {id_wplaty} --potwierdzam" in str(blad.value)

        with pytest.raises(NieprawidloweDaneError) as bez_potwierdzenia:
            uslugi_podatki.przeklasyfikuj_zaliczke_na_ryczalt(
                cfg, conn, id_wplaty, kontekst=kontekst_testowy("przeklasyfikowanie"), potwierdzono=False
            )
        assert bez_potwierdzenia.value.kod == "podatki.przeklasyfikowanie_bez_potwierdzenia"
        assert [w.rodzaj for w in wplaty.lista(conn) if w.id == id_wplaty] == [wplaty.RODZAJ_ZALICZKA_PIT]

        wynik = uslugi_podatki.przeklasyfikuj_zaliczke_na_ryczalt(
            cfg, conn, id_wplaty, kontekst=kontekst_testowy("przeklasyfikowanie"), potwierdzono=True
        )
        assert "urzędzie" in wynik.zdanie
        (wiersz,) = [w for w in wplaty.lista(conn) if w.id == id_wplaty]
        assert (wiersz.id, wiersz.rodzaj, wiersz.kwota, wiersz.data_wplaty, wiersz.okres) == (
            id_wplaty,
            wplaty.RODZAJ_ZALICZKA_RYCZALTU,
            Decimal("1000"),
            date(2026, 4, 20),
            "2026-03",
        )
        przed, po = conn.execute(
            "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
            "WHERE operacja = 'wplata_przeklasyfikowana' AND encja_id = ?",
            (id_wplaty,),
        ).fetchone()
        assert '"zaliczka_pit"' in przed and '"zaliczka_ryczaltu"' in po

        uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
        poz = _pozycje(_plik(cfg))
        assert Decimal(poz["P_236"]) == Decimal("1000")
    finally:
        conn.close()


def test_bez_wplat_ryczaltu_caly_ryczalt_idzie_do_zaplaty_w_pliku(tmp_path):
    # Przychód 110 000 zł (grudzień bez przychodu), składki zdrowotne 600 + 11 × 400 zł (odliczenie 2 500 zł),
    # podstawa 86 041 zł, ryczałt 10 325 zł. Zaliczki wyliczone 12 924 zł nie są wpłacone, więc P_236 = 0,
    # P_237 = 10 325 zł i nadpłaty nie ma (P_238 brak).
    cfg, conn = _baza(tmp_path)
    try:
        _przychod_2026(cfg, conn, grudzien=None)
        _skladki_2026(conn)
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    poz = _pozycje(_plik(cfg))
    assert Decimal(poz["P_105"]) == Decimal("2500")
    assert Decimal(poz["P_202"]) == Decimal("86041")
    assert Decimal(poz["P_236"]) == Decimal("0")
    assert Decimal(poz["P_237"]) == Decimal("10325")
    assert "P_238" not in poz


def test_wplata_zaliczki_pit36l_za_miesiac_na_ryczalcie_odmawia_bez_pliku(tmp_path):
    # Zaliczka PIT-36L za marzec, miesiąc na ryczałcie, nie wchodzi do poz. 236 PIT-28. Zamiast cichego pominięcia
    # program odmawia, a plik nie powstaje.
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
            data_wplaty=date(2026, 4, 20),
            okres="2026-03",
            kwota=Decimal("1000"),
        )
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    assert blad.value.kod == "ryczalt.wplata_pit_na_ryczalcie"
    assert "2026-03" in str(blad.value)
    assert not _plik(cfg).exists()


def test_po_zlozeniu_pit28_zmiana_kwot_odmawia_i_nie_rusza_pliku(tmp_path):
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="100000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        zlozony = uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
        bajty = zlozony.sciezka.read_bytes()
        uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst_testowy("test PIT-28 po złożeniu"),
            kanal="inny",
            rodzaj="PIT-28",
            zlozono="2027-01-25",
            okres=str(ROK),
            plik_zlozony=zlozony.sciezka,
        )
        _dodaj(cfg, conn, kwota="5000", punkt="2b", dowod="FV/2", data_uzyskania=date(2026, 4, 1))
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    assert blad.value.kod == "podatki.zeznanie_zlozone"
    assert _plik(cfg).read_bytes() == bajty
    assert not (cfg.sciezka("eksport") / f"{ROK}-pit28.xml.nieaktualny").exists()
    assert not (cfg.sciezka("eksport") / f"{ROK}-pit28.xml.tmp").exists()


def test_zlozenie_bez_skrotu_odmawia_takze_tego_samego_pliku(tmp_path):
    cfg, conn = _baza(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="100000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, ROK, adres=_ADRES, malzonek=None)
        zlozony = uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
        bajty = zlozony.sciezka.read_bytes()
        uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst_testowy("test PIT-28 bez skrótu"),
            kanal="inny",
            rodzaj="PIT-28",
            zlozono="2027-01-25",
            okres=str(ROK),
        )
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zeznanie_pit28_xml(cfg, conn, rok=ROK, dzis=date(2027, 1, 20))
    finally:
        conn.close()
    assert blad.value.kod == "podatki.zeznanie_zlozone"
    assert "bez skrótu pliku" in str(blad.value)
    assert _plik(cfg).read_bytes() == bajty
    assert not (cfg.sciezka("eksport") / f"{ROK}-pit28.xml.nieaktualny").exists()
