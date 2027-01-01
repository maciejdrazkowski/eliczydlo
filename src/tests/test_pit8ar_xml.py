"""PIT-8AR(14): roczna deklaracja płatnika z wierszy 6 (z zatwierdzonych list płac) i 14–17 (z wpisów).

Liczby oczekiwane policzone ręcznie z przepisów, nie z kodu usługi. Źródło: ustawa o PIT
t.j. Dz.U. 2026 poz. 592 (`art. 30a ust. 1 pkt 1–4`: 19% przychodu z odsetek od pożyczek,
odsetek i dyskonta od papierów wartościowych, odsetek od środków na rachunku i dywidend),
`art. 63 § 1 Ordynacji podatkowej` (zaokrąglenie do pełnego złotego) i `art. 28 § 1 Ordynacji
podatkowej` (wynagrodzenie płatnika: 0,3% pobranego podatku miesiąca, stawka z rejestru reguł).

Rok 2025, cztery wpisy:
- wiersz 14, marzec: 1 000,00 zł × 19% = 190,00 zł (wiersz 14 w groszach, bez zaokrąglenia do złotego);
- wiersz 17, marzec: 126,32 zł × 19% = 24,0008 zł → 24 zł;
  razem marzec: 214 zł podatku, wynagrodzenie 214 × 0,3% = 0,642 zł → 1 zł, do przekazania 213 zł;
- wiersz 17, lipiec: 5,27 zł × 19% = 1,0013 zł → 1 zł; wynagrodzenie 1 × 0,3% = 0,003 zł → 0 zł,
  do przekazania 1 zł;
- wiersz 15, grudzień: 10 000,00 zł × 19% = 1 900 zł; wynagrodzenie 1 900 × 0,3% = 5,70 zł → 6 zł,
  do przekazania 1 894 zł.
Razem: podatek 2 115 zł, wynagrodzenie 7 zł, do przekazania 2 108 zł.

Numery pól: wiersz k, miesiąc m to `P_(10 + 12·(k-1) + m-1)`, więc wiersz 14 marzec to P_168,
wiersz 17 marzec P_204, wiersz 36 (suma) marzec P_432, wiersz 37 (wynagrodzenie) P_444,
wiersz 38 (do przekazania) P_456, część E marzec P_481.

Dane fikcyjne: nazwa i NIP testowe z konftestu.
"""

from __future__ import annotations

import dataclasses
import hashlib
from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE, Konfiguracja
from eliczydlo.place import obliczenia
from eliczydlo.podatki import pit8ar as podatki_pit8ar
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.podatki.pit4r import PlatnikNiefizyczny
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.estonski_pomocnicze import ryczalt_z_podzialem_2027

NS = "{http://crd.gov.pl/wzor/2024/10/10/13525/}"
ROK = 2025

#: Odpowiedź „wpłacono w terminie” za każdy miesiąc. Testy, które terminowości nie badają, podają ją wprost:
#: program pyta o każdy miesiąc z podatkiem bez zapisanej wpłaty, nie zakłada odpowiedzi.
TERMINOWO = ",".join(f"{m:02d}:tak" for m in range(1, 13))


def _cfg(tmp_path) -> Konfiguracja:
    dane: dict[str, object] = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        "jpk": {"kod_urzedu_skarbowego": "1472"},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wpisz(conn, wiersz: int, miesiac: int, kwota: str, rok: int = ROK) -> None:
    uslugi_place.wpisz_przychod_pit8ar(
        conn,
        kontekst=kontekst_testowy(),
        rok=rok,
        wiersz=wiersz,
        miesiac=miesiac,
        kwota=Decimal(kwota),
    )


def _wpisz_rok(conn) -> None:
    _wpisz(conn, 14, 3, "1000.00")
    _wpisz(conn, 17, 3, "126.32")
    _wpisz(conn, 17, 7, "5.27")
    _wpisz(conn, 15, 12, "10000.00")


def _pola(xml: bytes) -> dict[int, str]:
    root = etree.fromstring(xml)
    szczegoly = root.find(f"{NS}PozycjeSzczegolowe")
    return {int(el.tag.removeprefix(NS).removeprefix("P_")): el.text for el in szczegoly}


def test_zbuduj_liczy_podatek_wynagrodzenie_i_pola_z_recznego_rachunku(tmp_path, conn):
    _wpisz_rok(conn)
    xml, wydruk = uslugi_place.zbuduj_pit8ar(_cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc=TERMINOWO)

    pola = _pola(xml)
    assert pola[168] == "190.00"  # wiersz 14, marzec
    assert pola[204] == "24"  # wiersz 17, marzec: 24,0008 → 24
    assert pola[208] == "1"  # wiersz 17, lipiec: 1,0013 → 1
    assert pola[189] == "1900.00"  # wiersz 15, grudzień
    assert pola[432] == "214.00"  # suma wierszy marca
    assert pola[436] == "1.00"  # suma lipca
    assert pola[441] == "1900.00"  # suma grudnia
    assert pola[444] == "1"  # wynagrodzenie marca: 0,642 → 1
    assert pola[448] == "0"  # wynagrodzenie lipca: 0,003 → 0
    assert pola[453] == "6"  # wynagrodzenie grudnia: 5,70 → 6
    assert pola[456] == "213.00"  # do przekazania marca
    assert pola[465] == "1894.00"  # do przekazania grudnia
    assert pola[481] == "213.00"  # część E, marzec
    assert pola[490] == "1894.00"  # część E, grudzień
    assert pola[466] == "2"  # brak pomniejszenia z art. 26eb
    assert "podatek 2115.00 zł, wynagrodzenie płatnika 7 zł, do przekazania 2108.00 zł" in wydruk


def test_xml_ma_naglowek_wzoru_i_przechodzi_xsd(tmp_path, conn):
    _wpisz_rok(conn)
    xml, _wydruk = uslugi_place.zbuduj_pit8ar(_cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc=TERMINOWO)

    root = etree.fromstring(xml)
    naglowek = root.find(f"{NS}Naglowek")
    kod = naglowek.find(f"{NS}KodFormularza")
    assert kod.text == "PIT-8AR"
    assert kod.get("kodSystemowy") == "PT-8AR (14)"
    assert naglowek.find(f"{NS}Rok").text == str(ROK)
    assert root.find(f"{NS}Pouczenia").text == "1"


def test_zapisz_nazywa_plik_skrotem_tresci(tmp_path, conn):
    _wpisz_rok(conn)
    cfg = _cfg(tmp_path)
    plik = uslugi_place.zapisz_pit8ar(
        cfg, conn, kontekst=kontekst_testowy(), rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc=TERMINOWO
    )

    assert plik.sciezka.parent == cfg.sciezka("biezace") / str(ROK) / "pit8ar"
    assert plik.sciezka.name == f"{plik.sha256[:12]}-PIT-8AR_{ROK}.xml"
    assert hashlib.sha256(plik.sciezka.read_bytes()).hexdigest() == plik.sha256


def test_przed_koncem_roku_odmowa(tmp_path, conn):
    _wpisz_rok(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit8ar(_cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2025, 12, 31))
    assert blad.value.kod == "place.pit8ar"


def test_bez_wpisow_za_rok_odmowa(tmp_path, conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit8ar(_cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc=TERMINOWO)
    assert blad.value.kod == "place.pit8ar"


PESEL_NIEREZYDENTA = "03010100108"  # dane fikcyjne, suma kontrolna poprawna


def test_wpis_odmawia_wiersza_spoza_rejestru_i_wiersza_1(conn):
    # Wiersz 2 (art. 30 ust. 1 pkt 2) program nie wypełnia. Wiersz 1 (art. 29) ma kwotę z zatwierdzonej listy,
    # więc ręczny wpis byłby drugim źródłem.
    for wiersz in (1, 2):
        with pytest.raises(NieprawidloweDaneError) as blad:
            _wpisz(conn, wiersz, 3, "100.00")
        assert blad.value.kod == "place.pit8ar_wiersz"
    assert uslugi_place.przychody_pit8ar(conn, ROK) == {}


def _dzielo_nierezydenta(cfg, conn, kontekst, *, kraj: str) -> int:
    """Umowa o dzieło osoby z rezydencją `kraj` bez certyfikatu: lista potrąca ryczałt 20 %, nie zaliczkę."""
    umowa_id = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Ludmila",
        nazwisko="Testova",
        pesel=PESEL_NIEREZYDENTA,
        rodzaj="umowa_o_dzielo",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=None,
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        dzielo_na_rzecz_pracodawcy=False,
        naleznosc_umowy_tekst="3000,00",
    )
    osoba = int(conn.execute("SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone()[0])
    uslugi_rezydencja.ustaw(
        cfg,
        conn,
        kontekst=kontekst,
        odbiorca="Ludmila Testova",
        osoba="fizyczna",
        kraj=kraj,
        cert_data=None,
        cert_wazny_do=None,
        ubezpieczony_id=osoba,
    )
    return umowa_id


def test_dzielo_nierezydenta_daje_wiersz_1_600_zl_w_czerwcu(tmp_path, conn):
    # Ręcznie: dzieło 3 000 zł x 20 % = 600 zł (art. 29 ust. 1 pkt 1 PIT). Wypłata 10.06.2026, więc miesiąc wiersza 1
    # to czerwiec: P_15 (wiersz 1 to P_10–P_21, czerwiec to szósty miesiąc). Suma wiersza 36 za czerwiec to P_435.
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    umowa_id = _dzielo_nierezydenta(cfg, conn, kontekst, kraj="CZ")
    _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="3000,00", data_wyplaty="2026-06-10",
                        numer="6/2026", miesiac="2026-06", godziny=None)

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)

    pola = _pola(xml)
    assert pola[podatki_pit8ar.pole_wiersza(1, 6)] == "600"
    assert pola[podatki_pit8ar.pole_wiersza(1, 5)] == "0"
    assert pola[podatki_pit8ar.pole_wiersza(36, 6)] == "600.00"


def test_wpis_odmawia_rok_przed_wzorem_14(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wpisz(conn, 14, 3, "100.00", rok=2023)
    assert blad.value.kod == "place.pit8ar_rok"


def test_wpis_odmawia_zly_miesiac_i_grosze_poza_dwoma_miejscami(conn):
    with pytest.raises(NieprawidloweDaneError) as miesiac:
        _wpisz(conn, 14, 13, "100.00")
    assert miesiac.value.kod == "place.pit8ar_miesiac"
    with pytest.raises(NieprawidloweDaneError) as grosze:
        _wpisz(conn, 14, 3, "1.001")
    assert grosze.value.kod == "place.pit8ar_kwota"
    with pytest.raises(NieprawidloweDaneError) as ujemna:
        _wpisz(conn, 14, 3, "-1.00")
    assert ujemna.value.kod == "place.pit8ar_kwota"


def test_ponowny_wpis_zastepuje_kwote(conn):
    _wpisz(conn, 14, 3, "1000.00")
    _wpisz(conn, 14, 3, "200")
    assert uslugi_place.przychody_pit8ar(conn, ROK) == {(14, 3): Decimal("200.00")}


def test_wynagrodzenie_wieksze_niz_podatek_miesiaca_to_odmowa():
    podatki = {w: [0] * 12 for w in podatki_pit8ar.WIERSZE}
    podatki[14][0] = 1000  # 10 zł w groszach
    wynagrodzenia = [11] + [0] * 11
    with pytest.raises(PodatkiError) as blad:
        podatki_pit8ar.wiersze_formularza(podatki, wynagrodzenia)
    assert blad.value.kod == "podatki.pit8ar_kwota"


def test_wiersze_formularza_wymagaja_wszystkich_wierszy_obslugiwanych():
    podatki = {14: [0] * 12}
    with pytest.raises(PodatkiError) as blad:
        podatki_pit8ar.wiersze_formularza(podatki, [0] * 12)
    assert blad.value.kod == "podatki.pit8ar_wiersze"


def test_rok_przed_wzorem_nie_buduje_xml(tmp_path):
    podatki = {w: [0] * 12 for w in podatki_pit8ar.WIERSZE}
    with pytest.raises(PodatkiError) as blad:
        podatki_pit8ar.buduj_xml(
            rok=2023,
            platnik=_platnik(),
            kod_urzedu="1472",
            podatki=podatki,
            wynagrodzenia=[0] * 12,
            katalog_xsd=SCHEMATY_XSD_DOMYSLNE,
        )
    assert blad.value.kod == "podatki.pit8ar_rok"


def _platnik() -> PlatnikNiefizyczny:
    return PlatnikNiefizyczny(nip=NIP_TESTOWY, pelna_nazwa="Testowa Spółka")


# --- wiersz 6: ryczałt 12 % z zatwierdzonych list płac (art. 30 ust. 1 pkt 5a ustawy o PIT) ---

ROK_LISTY = 2026
PESEL_ZLECENIUSZ = "85122000017"  # 1985-12-20, mężczyzna; dane fikcyjne, suma kontrolna poprawna


def _zlecenie(cfg, conn, kontekst, *, naleznosc_umowy_tekst: str) -> int:
    """Umowa zlecenia z KUP 20 % i stopą wypadkową, tak jak w testach listy płac. Kwota należności z umowy
    decyduje o ryczałcie, więc każdy test podaje ją jawnie."""
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2025-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Jan",
        nazwisko="Testowy",
        pesel=PESEL_ZLECENIUSZ,
        rodzaj="umowa_zlecenia",
        naleznosc_umowy_tekst=naleznosc_umowy_tekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="041100",
        kup="procent20",
        zarzad_inny_platnik=None,
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu=None,
    )


def _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, *, brutto: str, data_wyplaty: str,
                        numer: str, miesiac: str = "2026-11", godziny: str | None = "4") -> None:
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=data_wyplaty,
        numer_tekst=numer,
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst=brutto, godziny_tekst=godziny,
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def _podmien_regule(monkeypatch, klucz: str, wartosc: Decimal | None) -> None:
    """Na czas testu zastępuje wartość reguły; `None` usuwa klucz z rejestru."""
    nowe = []
    for regula in rejestr_regul.REGULY:
        if regula.klucz != klucz:
            nowe.append(regula)
        elif wartosc is not None:
            nowe.append(dataclasses.replace(regula, wartosc=wartosc))
    monkeypatch.setattr(rejestr_regul, "REGULY", tuple(nowe))


def test_zlecenie_200_zl_wyplacone_20_11_daje_wiersz_6_24_zl(tmp_path, conn):
    # Ręcznie: 200 zł × 12 % = 24 zł. Wypłata 20.11.2026, więc miesiąc wiersza 6 to listopad:
    # P_80, a suma wierszy 1–35 (wiersz 36) za listopad to P_440.
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    umowa_id = _zlecenie(cfg, conn, kontekst, naleznosc_umowy_tekst="200,00")
    _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="200,00", data_wyplaty="2026-11-20",
                        numer="11/2026")

    xml, wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)

    pola = _pola(xml)
    assert pola[podatki_pit8ar.pole_wiersza(6, 11)] == "24"
    assert pola[podatki_pit8ar.pole_wiersza(6, 10)] == "0"
    assert pola[podatki_pit8ar.pole_wiersza(36, 11)] == "24.00"
    assert "wiersz 6" in wydruk
    assert "razem: podatek 24.00 zł" in wydruk
    # Termin z art. 42 ust. 1a: 31.01.2027 to niedziela, więc termin przesuwa się na 1.02.2027.
    terminy = terminarz_model.najblizsze(
        date(2027, 1, 1), reguly_cykliczne=(), terminy_jednorazowe=terminarz_model.pit8ar_roczny([ROK_LISTY])
    )
    assert [(t.data, t.data_ustawowa) for t in terminy] == [(date(2027, 2, 1), date(2027, 1, 31))]


def test_powolanie_z_kwota_200_zl_daje_wiersz_6_24_zl(tmp_path, conn):
    # Art. 13 pkt 7 i art. 30 ust. 1 pkt 5a PIT: powołanie z kwotą 200 zł idzie ryczałtem. Ręcznie: 200 zł × 12 % = 24 zł.
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2025-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    umowa_id = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Jan",
        nazwisko="Testowy",
        pesel=PESEL_ZLECENIUSZ,
        rodzaj="powolanie",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="225000",
        kup="podstawowe",
        zarzad_inny_platnik=False,
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu=None,
        naleznosc_umowy_tekst="200,00",
    )
    _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="200,00", data_wyplaty="2026-11-20",
                        numer="11/2026", godziny=None)

    xml, wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)

    assert _pola(xml)[podatki_pit8ar.pole_wiersza(6, 11)] == "24"
    assert "razem: podatek 24.00 zł" in wydruk


def test_dywidenda_10000_i_zlecenie_w_tym_samym_miesiacu_daja_razem_1924(tmp_path, conn):
    # Wiersz 17: 10 000 zł × 19 % = 1 900 zł (P_212). Wiersz 6: 24 zł. Suma wiersza 36: 1 924 zł.
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    _wpisz(conn, 17, 11, "10000.00", rok=ROK_LISTY)
    umowa_id = _zlecenie(cfg, conn, kontekst, naleznosc_umowy_tekst="200,00")
    _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="200,00", data_wyplaty="2026-11-20",
                        numer="11/2026")

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)

    pola = _pola(xml)
    assert pola[podatki_pit8ar.pole_wiersza(17, 11)] == "1900"
    assert pola[podatki_pit8ar.pole_wiersza(6, 11)] == "24"
    assert pola[podatki_pit8ar.pole_wiersza(36, 11)] == "1924.00"


def test_zmiana_stawki_po_zatwierdzeniu_nie_zmienia_wiersza_6_bo_podatek_juz_pobrano(tmp_path, conn, monkeypatch):
    # Lista pobrała 24 zł (200 zł × 12 %) przy wypłacie. Stawka 13 % w rejestrze później nie zmienia
    # tego, co płatnik pobrał, więc wiersz 6 zostaje 24 zł (art. 42 ust. 1 ustawy o PIT: kwoty pobranych zaliczek).
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    umowa_id = _zlecenie(cfg, conn, kontekst, naleznosc_umowy_tekst="200,00")
    _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="200,00", data_wyplaty="2026-11-20",
                        numer="11/2026")
    _podmien_regule(monkeypatch, rejestr_regul.RYCZALT_ZLECENIA_STAWKA, Decimal("0.13"))

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)

    assert _pola(xml)[podatki_pit8ar.pole_wiersza(6, 11)] == "24"


def test_brak_stawki_ryczaltu_nie_blokuje_wiersza_6_gdy_lista_ma_pobrany_podatek(tmp_path, conn, monkeypatch):
    # Wiersz 6 bierze podatek zapisany na zatwierdzonej liście, więc nie potrzebuje stawki w chwili budowy.
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    umowa_id = _zlecenie(cfg, conn, kontekst, naleznosc_umowy_tekst="200,00")
    _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="200,00", data_wyplaty="2026-11-20",
                        numer="11/2026")
    _podmien_regule(monkeypatch, rejestr_regul.RYCZALT_ZLECENIA_STAWKA, None)

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)

    assert _pola(xml)[podatki_pit8ar.pole_wiersza(6, 11)] == "24"


def test_brak_stawki_ryczaltu_nie_blokuje_bazy_bez_list(tmp_path, conn, monkeypatch):
    # Baza bez zleceń nie czyta stawki ryczałtu, więc brak tej reguły nie odbiera jej deklaracji.
    _wpisz(conn, 14, 3, "1000.00", rok=ROK_LISTY)
    _podmien_regule(monkeypatch, rejestr_regul.RYCZALT_ZLECENIA_STAWKA, None)

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(_cfg(tmp_path), conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)

    assert _pola(xml)[podatki_pit8ar.pole_wiersza(14, 3)] == "190.00"


def test_reczny_wpis_wiersza_6_przy_liscie_z_ryczaltem_odmawia(tmp_path, conn):
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    umowa_id = _zlecenie(cfg, conn, kontekst, naleznosc_umowy_tekst="200,00")
    _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="200,00", data_wyplaty="2026-11-20",
                        numer="11/2026")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wpisz(conn, 6, 11, "24", rok=ROK_LISTY)
    assert blad.value.kod == "place.pit8ar_podwojne_zrodlo"
    assert uslugi_place.przychody_pit8ar(conn, ROK_LISTY) == {}


def test_reczny_wpis_wiersza_6_bez_listy_przechodzi(tmp_path, conn):
    # Ręcznie: 100 zł × 12 % = 12 zł, bo bez listy kwota wiersza 6 to wpis płatnika.
    _wpisz(conn, 6, 3, "100.00", rok=ROK_LISTY)

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(_cfg(tmp_path), conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)

    assert _pola(xml)[podatki_pit8ar.pole_wiersza(6, 3)] == "12"


def test_lista_zatwierdzona_po_recznym_wpisie_odmawia_budowy(tmp_path, conn):
    # Wpis wiersza 6 sprzed listy nie może zostać drugim źródłem, gdy lista z ryczałtem zatwierdzi się później.
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    _wpisz(conn, 6, 12, "100.00", rok=ROK_LISTY)
    umowa_id = _zlecenie(cfg, conn, kontekst, naleznosc_umowy_tekst="200,00")
    _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="200,00", data_wyplaty="2026-12-10",
                        numer="12/2026", miesiac="2026-12")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)
    assert blad.value.kod == "place.pit8ar_podwojne_zrodlo"


def test_zlecenie_powyzej_200_zl_nie_idzie_do_wiersza_6(tmp_path, conn):
    # Umowa na 200,01 zł przekracza próg, więc pozycja idzie zwykłą skalą i nie jest przychodem PIT-8AR.
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    umowa_id = _zlecenie(cfg, conn, kontekst, naleznosc_umowy_tekst="200,01")
    _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="200,01", data_wyplaty="2026-11-20",
                        numer="11/2026")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)
    assert blad.value.kod == "place.pit8ar"


def test_raty_po_200_zl_z_umowy_na_1200_zl_nie_daja_wiersza_6(tmp_path, conn):
    # Art. 30 ust. 1 pkt 5a PIT: o ryczałcie decyduje kwota należności z umowy (1200 zł), a nie kwota raty. Sześć
    # zatwierdzonych list po 200 zł nie daje przychodu do wiersza 6, więc PIT-8AR za rok nie ma czego wykazać i odmawia.
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    umowa_id = _zlecenie(cfg, conn, kontekst, naleznosc_umowy_tekst="1200,00")
    for miesiac in range(1, 7):
        _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="200,00", data_wyplaty=f"2026-{miesiac + 1:02d}-10",
                            numer=f"{miesiac}/2026", miesiac=f"2026-{miesiac:02d}")

    with pytest.raises(NieprawidloweDaneError, match="nie ma czego wykazać") as blad:
        uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15))
    assert blad.value.kod == "place.pit8ar"


def test_czy_ryczalt_zlecenia_granica_progu_po_naleznosci_umowy():
    # Próg z art. 30 ust. 1 pkt 5a PIT dotyczy kwoty należności z umowy, nie brutto pozycji (raty).
    # Umowa na 200 zł idzie ryczałtem, umowa na 200,01 zł nie; rata 150 zł z umowy na 200 zł idzie ryczałtem.
    prog = Decimal("200.00")
    assert obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("200.00"), Decimal("200.00"), prog, pracownik_platnika=False)
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("200.00"), Decimal("200.01"), prog, pracownik_platnika=False)
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("200.01"), Decimal("200.01"), prog, pracownik_platnika=False)
    assert obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("150"), Decimal("200"), prog, pracownik_platnika=False)
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("200"), Decimal("600"), prog, pracownik_platnika=False)
    assert obliczenia.czy_ryczalt_zlecenia("umowa_o_dzielo", Decimal("150"), Decimal("150"), prog, pracownik_platnika=False)
    assert obliczenia.czy_ryczalt_zlecenia("powolanie", Decimal("200"), Decimal("200"), prog, pracownik_platnika=False)
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_o_prace", Decimal("150"), Decimal("150"), prog, pracownik_platnika=False)
    # Brak kwoty z umowy (odpowiedź „nieokreślona”) nie wybiera ryczałtu: warunku nie da się stwierdzić.
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("150"), None, prog, pracownik_platnika=False)
    # Zero to pozycja bez wynagrodzenia (sam zasiłek płatnika albo sam przychód PPK): nie idzie ryczałtem.
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("0"), Decimal("200"), prog, pracownik_platnika=False)
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_o_dzielo", Decimal("0.00"), Decimal("200"), prog, pracownik_platnika=False)
    assert obliczenia.czy_ryczalt_zlecenia("powolanie", Decimal("200"), Decimal("200"), prog, pracownik_platnika=False)


def test_czy_ryczalt_zlecenia_pracownik_platnika_dostaje_skale():
    # Art. 30 ust. 1 pkt 5a PIT: ryczałt tylko dla osoby niebdącej pracownikiem płatnika. Zlecenie 200 zł
    # pracownika (na progu) idzie skalą, a to samo zlecenie osoby spoza etatu idzie ryczałtem 12 %.
    prog = Decimal("200.00")
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("200.00"), Decimal("200.00"), prog, pracownik_platnika=True)
    assert obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("200.00"), Decimal("200.00"), prog, pracownik_platnika=False)


# --- wiersze 14 i 17 z zapisanych odsetek i dywidend (art. 30a ust. 1 pkt 1 i 4 ustawy o PIT) ---


def _odsetki(cfg, conn, *, kwota: str, data_wyplaty: date) -> None:
    uslugi_dywidenda.zapisz_odsetki_wspolnika(
        cfg, conn, kontekst=kontekst_testowy("odsetki"), wspolnik="Wspólnik Pierwszy",
        kwota=Decimal(kwota), data_wyplaty=data_wyplaty,
    )


def test_odsetki_od_pozyczki_ida_do_wiersza_14_w_groszach(tmp_path, conn):
    # Ręcznie: 1 234,56 zł × 19 % = 234,5664 zł, w górę do grosza: 234,57 zł (art. 63 § 1a OP). Marzec: P_168.
    cfg = _cfg(tmp_path)
    _odsetki(cfg, conn, kwota="1234.56", data_wyplaty=date(2026, 3, 10))

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)

    pola = _pola(xml)
    assert pola[168] == "234.57"
    assert pola[432] == "234.57"  # suma wierszy marca


def test_dwie_wyplaty_odsetek_w_miesiacu_sumuja_grosze(tmp_path, conn):
    # Ręcznie: 123,45 zł × 19 % = 23,4555 zł, w górę do grosza: 23,46 zł; dwie wypłaty w marcu: 46,92 zł.
    cfg = _cfg(tmp_path)
    _odsetki(cfg, conn, kwota="123.45", data_wyplaty=date(2026, 3, 10))
    _odsetki(cfg, conn, kwota="123.45", data_wyplaty=date(2026, 3, 20))

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)

    assert _pola(xml)[168] == "46.92"


def test_reczny_wpis_wiersza_14_w_miesiacu_z_odsetkami_odmawia(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _odsetki(cfg, conn, kwota="1234.56", data_wyplaty=date(2026, 3, 10))

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wpisz(conn, 14, 3, "100.00", rok=ROK_LISTY)
    assert blad.value.kod == "place.pit8ar_podwojne_zrodlo"
    assert uslugi_place.przychody_pit8ar(conn, ROK_LISTY) == {}


def _dywidenda_z_ryczaltu(cfg, conn, kwota: str) -> None:
    """Podział 100 000 zł z ryczałtu 10 000 zł (ZAW 2026, uchwała 30.06.2027), wypłata 15.07.2027, udział 100 %."""
    podzial_id = ryczalt_z_podzialem_2027(conn)
    uslugi_dywidenda.zapisz_dywidende(
        cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik Pierwszy",
        rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
        kwota=Decimal(kwota), data_wyplaty=date(2027, 7, 15), podzial_id=podzial_id, udzial=Decimal("100"),
    )


def test_dywidenda_z_ryczaltu_wchodzi_do_wiersza_17_po_pomniejszeniu(tmp_path, conn):
    # Ręcznie: PIT 19 % z 100 000 zł = 19 000 zł, pomniejszenie 90 % × 10 000 zł = 9 000 zł, zostaje 10 000 zł.
    cfg = _cfg(tmp_path)
    _dywidenda_z_ryczaltu(cfg, conn, "100000")

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=2027, dzisiaj=date(2028, 1, 15), terminowosc=TERMINOWO)

    pola = _pola(xml)
    assert pola[podatki_pit8ar.pole_wiersza(17, 7)] == "10000"
    assert pola[podatki_pit8ar.pole_wiersza(36, 7)] == "10000.00"


def test_reczny_wpis_wiersza_17_w_miesiacu_z_dywidenda_odmawia(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _dywidenda_z_ryczaltu(cfg, conn, "100000")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wpisz(conn, 17, 7, "5.00", rok=2027)
    assert blad.value.kod == "place.pit8ar_podwojne_zrodlo"


def test_reczny_wpis_przed_odsetkami_blokuje_budowe_a_usuniecie_go_odblokowuje(tmp_path, conn):
    # Wpis ręczny 100 zł w wierszu 14 w marcu, potem zapis odsetek 1 234,56 zł za ten sam miesiąc. Ręcznie:
    # 1 234,56 zł × 19 % = 234,5664 zł, w górę do grosza: 234,57 zł (art. 63 § 1a OP).
    cfg = _cfg(tmp_path)
    _wpisz(conn, 14, 3, "100.00", rok=ROK_LISTY)
    _odsetki(cfg, conn, kwota="1234.56", data_wyplaty=date(2026, 3, 10))

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)
    assert blad.value.kod == "place.pit8ar_podwojne_zrodlo"
    assert f"place pit8ar usun --rok {ROK_LISTY} --wiersz 14 --miesiac 3" in str(blad.value)

    uslugi_place.usun_przychod_pit8ar(
        conn, kontekst=kontekst_testowy("usuniecie"), rok=ROK_LISTY, wiersz=14, miesiac=3
    )
    assert uslugi_place.przychody_pit8ar(conn, ROK_LISTY) == {}
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'pit8ar_przychod_usuniecie'"
    ).fetchone()[0] == 1

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)
    assert _pola(xml)[168] == "234.57"


def test_usuniecie_bez_recznego_wpisu_odmawia_i_nic_nie_zapisuje(tmp_path, conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.usun_przychod_pit8ar(
            conn, kontekst=kontekst_testowy("usuniecie"), rok=ROK_LISTY, wiersz=14, miesiac=3
        )
    assert blad.value.kod == "place.pit8ar_brak_wpisu"
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'pit8ar_przychod_usuniecie'"
    ).fetchone()[0] == 0


def test_robocza_lista_roku_odmawia_pit8ar_zamiast_pominac_zlecenie(tmp_path, conn):
    # Zlecenie 200 zł zatwierdzone 20.11.2026; lista z wypłatą 31.12.2026 zostaje robocza. Bez odmowy PIT-8AR
    # wykazałby tylko zatwierdzone wypłaty, a deklaracji nie da się potem poprawić. Odmowa, bez pliku.
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    umowa_id = _zlecenie(cfg, conn, kontekst, naleznosc_umowy_tekst="200,00")
    _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="200,00", data_wyplaty="2026-11-20",
                        numer="11/2026")
    uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-12",
        data_wyplaty_tekst="2026-12-31",
        numer_tekst="12/2026",
    )

    with pytest.raises(NieprawidloweDaneError, match="jest robocza") as blad:
        uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)
    assert blad.value.kod == "place.pit8ar"


def test_wiersz_6_to_suma_pobranego_podatku_z_trzech_zlecen_nie_12_proc_z_sumy(tmp_path, conn):
    # Trzy zlecenia po 45,00 zł w listopadzie, każde na osobnej zatwierdzonej liście. Podatek pobrany z każdej:
    # 45 × 12 % = 5,40 → 5 zł, razem 15 zł. 12 % od sumy 135 zł dałoby 16,20 → 16 zł, czego nikt nie pobrał.
    # Wiersz 6 ma być 15, czyli suma zaliczek z list (art. 63 § 1 OP zaokrągla każdy pobrany podatek).
    cfg = _cfg(tmp_path)
    kontekst = kontekst_testowy()
    umowa_id = _zlecenie(cfg, conn, kontekst, naleznosc_umowy_tekst="135,00")
    for litera in ("a", "b", "c"):
        _zatwierdzona_lista(cfg, conn, kontekst, umowa_id, brutto="45,00", data_wyplaty="2026-11-20",
                            numer=f"11/2026-{litera}", godziny="1")

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=ROK_LISTY, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)

    assert _pola(xml)[podatki_pit8ar.pole_wiersza(6, 11)] == "15"


# --- wynagrodzenie płatnika tylko za wpłatę w terminie (art. 28 § 1 Ordynacji podatkowej) ---


def _wplata_pit8ar(conn, okres: str, data_wplaty: date, kwota: str) -> None:
    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR,
        data_wplaty=data_wplaty,
        okres=okres,
        kwota=Decimal(kwota),
    )


def test_wynagrodzenie_nie_przysluguje_za_wplate_po_terminie(tmp_path, conn):
    # Marzec 2025: podatek 214 zł (190 + 24), odpowiedź „nie”, więc wynagrodzenie 0 zamiast 1 (0,642 → 1).
    # Lipiec: 1 zł, 0,003 → 0. Grudzień: 1 900 zł, 5,70 → 6. Ręcznie: wynagrodzenie 0 + 0 + 6 = 6 zł,
    # do przekazania 2 115 − 6 = 2 109 zł, a w marcu cały podatek 214 zł.
    _wpisz_rok(conn)
    xml, wydruk = uslugi_place.zbuduj_pit8ar(
        _cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc="03:nie,07:tak,12:tak"
    )

    pola = _pola(xml)
    assert pola[444] == "0"  # wynagrodzenie marca: po terminie
    assert pola[453] == "6"  # wynagrodzenie grudnia bez zmian
    assert pola[456] == "214.00"  # do przekazania marca: cały podatek
    assert pola[465] == "1894.00"  # do przekazania grudnia bez zmian
    assert "podatek 2115.00 zł, wynagrodzenie płatnika 6 zł, do przekazania 2109.00 zł" in wydruk


def test_zapisana_wplata_w_terminie_rozstrzyga_bez_odpowiedzi(tmp_path, conn):
    # Wpłata za marzec 2025 (214 zł) z 10.04.2025 jest przed terminem, który wypada 22.04.2025 (20.04 to
    # niedziela, 21.04 poniedziałek wielkanocny). Odpowiedzi dla marca nie trzeba: wynagrodzenie 1 zł jak dotychczas.
    _wpisz_rok(conn)
    _wplata_pit8ar(conn, "2025-03", date(2025, 4, 10), "214.00")
    xml, _wydruk = uslugi_place.zbuduj_pit8ar(
        _cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc="07:tak,12:tak"
    )

    assert _pola(xml)[444] == "1"  # wynagrodzenie marca: wpłacono w terminie


def test_zapisana_wplata_po_terminie_rozstrzyga_bez_odpowiedzi(tmp_path, conn):
    # Ta sama wpłata 214 zł, ale z 02.05.2025: po terminie, więc wynagrodzenie marca 0 bez odpowiedzi.
    _wpisz_rok(conn)
    _wplata_pit8ar(conn, "2025-03", date(2025, 5, 2), "214.00")
    xml, _wydruk = uslugi_place.zbuduj_pit8ar(
        _cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc="07:tak,12:tak"
    )

    assert _pola(xml)[444] == "0"  # wynagrodzenie marca: po terminie


def test_odpowiedz_sprzeczna_z_zapisana_wplata_to_odmowa(tmp_path, conn):
    _wpisz_rok(conn)
    _wplata_pit8ar(conn, "2025-03", date(2025, 5, 2), "214.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit8ar(
            _cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc="03:tak,07:tak,12:tak"
        )
    assert blad.value.kod == "place.pit8ar_terminowosc"
    assert "nie wpłynęła w całości do terminu" in str(blad.value)


def test_brak_wplaty_i_odpowiedzi_to_odmowa_z_lista_miesiecy(tmp_path, conn):
    # Marzec, lipiec i grudzień mają podatek, a nie mają ani wpłat, ani odpowiedzi: program nie zgaduje.
    _wpisz_rok(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit8ar(_cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15))

    assert blad.value.kod == "place.pit8ar_terminowosc"
    assert "03, 07, 12" in str(blad.value)


@pytest.mark.parametrize("kwota", ["213.00", "214.00"])
def test_wplata_w_terminie_rowna_sie_podatkowi_pomniejszonemu_o_wynagrodzenie_albo_wieksza(tmp_path, conn, kwota):
    # Marzec 2025: podatek 214 zł, wynagrodzenie 214 × 0,3 % = 0,642 → 1 zł, więc do wpłaty w terminie 214 − 1 = 213 zł.
    # Wpłata 213 zł albo 214 zł z 10.04.2025 (termin 22.04.2025) jest terminowa: wynagrodzenie 1 zł, bez odpowiedzi.
    _wpisz_rok(conn)
    _wplata_pit8ar(conn, "2025-03", date(2025, 4, 10), kwota)
    xml, _wydruk = uslugi_place.zbuduj_pit8ar(
        _cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc="07:tak,12:tak"
    )

    pola = _pola(xml)
    assert pola[444] == "1"  # wynagrodzenie marca: wpłacono w terminie
    assert pola[456] == "213.00"  # do przekazania marca: 214 − 1


def test_wplata_212_w_terminie_bez_odpowiedzi_to_odmowa_z_miesiacem(tmp_path, conn):
    # Marzec 2025: podatek 214 zł, wynagrodzenie 1 zł, do terminu potrzeba 213 zł. Wpłacono 212 zł w terminie,
    # a reszty program nie zna. Bez odpowiedzi nie wolno przyjąć wynagrodzenia 0 po cichu: odmowa z kodem i miesiącem.
    _wpisz_rok(conn)
    _wplata_pit8ar(conn, "2025-03", date(2025, 4, 10), "212.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit8ar(
            _cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc="07:tak,12:tak"
        )
    assert blad.value.kod == "place.pit8ar_terminowosc"
    assert "03 (zapisano 212.00 zł, do terminu potrzeba 213.00 zł)" in str(blad.value)
    # Odpowiedź „tak” przy niepełnej wpłacie zawsze kończy się odmową, więc komunikat jej nie proponuje: mówi o dopisaniu wpłaty albo o „nie”.
    assert "MM:nie" in str(blad.value)
    assert "MM:tak" not in str(blad.value)


def test_wplata_212_w_terminie_z_odpowiedzia_nie_daje_wynagrodzenie_0(tmp_path, conn):
    # Ta sama wpłata 212 zł. Jawna odpowiedź „nie” jest decyzją użytkownika, więc wynagrodzenie marca 0, a do
    # przekazania cały podatek 214 zł. Odpowiedź „tak” przy tej wpłacie jest sprzeczna i daje odmowę.
    _wpisz_rok(conn)
    _wplata_pit8ar(conn, "2025-03", date(2025, 4, 10), "212.00")

    xml, _wydruk = uslugi_place.zbuduj_pit8ar(
        _cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc="03:nie,07:tak,12:tak"
    )
    pola = _pola(xml)
    assert pola[444] == "0"  # wynagrodzenie marca: odpowiedź „nie”
    assert pola[456] == "214.00"  # do przekazania marca: cały podatek

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit8ar(
            _cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc="03:tak,07:tak,12:tak"
        )
    assert blad.value.kod == "place.pit8ar_terminowosc"
    assert "nie wpłynęła w całości do terminu" in str(blad.value)


def test_miesiac_z_dywidenda_wplacony_innym_rodzajem_to_odmowa_bez_odpowiedzi(tmp_path, conn):
    # Marzec 2025 ma wiersze 14 i 17 (190 zł i 24 zł, razem 214 zł). Wpłatę 214 zł zapisano jako zaliczkę PIT-4,
    # nie jako zaliczkę PIT-8AR. Za PIT-8AR program nie widzi tej wpłaty, więc bez odpowiedzi odmawia z miesiącem 03
    # i nie daje wynagrodzenia 0.
    _wpisz_rok(conn)
    podatki_wplaty.zapisz(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        data_wplaty=date(2025, 4, 10),
        okres="2025-03",
        kwota=Decimal("214.00"),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit8ar(
            _cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15), terminowosc="07:tak,12:tak"
        )
    assert blad.value.kod == "place.pit8ar_terminowosc"
    assert "Za miesiące 03 (2025 r.) nie ma zapisanej wpłaty PIT-8AR" in str(blad.value)


def test_odpowiedz_o_terminowosci_ma_postac_mm_tak_albo_nie():
    assert uslugi_place.odczytaj_terminowosc_pit8ar("03:tak, 04:NIE") == {3: True, 4: False}
    assert uslugi_place.odczytaj_terminowosc_pit8ar("") == {}
    for zle in ("3", "13:tak", "03:moze", "03:tak,03:nie", "03:tak,"):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_place.odczytaj_terminowosc_pit8ar(zle)
        assert blad.value.kod == "place.pit8ar_terminowosc"
