"""PIT-8AR(14): roczna deklaracja płatnika z wpisanych przychodów wierszy 14–17.

Liczby oczekiwane policzone ręcznie z przepisów, nie z kodu usługi. Źródło: ustawa o PIT
t.j. Dz.U. 2026 poz. 592 (`art. 30a ust. 1 pkt 1–4`: 19% przychodu z odsetek od pożyczek,
odsetek i dyskonta od papierów wartościowych, odsetek od środków na rachunku i dywidend),
`art. 63 § 1 Ordynacji podatkowej` (zaokrąglenie do pełnego złotego) i `art. 28 § 1 Ordynacji
podatkowej` (wynagrodzenie płatnika: 0,3% pobranego podatku miesiąca, stawka z rejestru reguł).

Rok 2025, cztery wpisy:
- wiersz 14, marzec: 1 000,00 zł × 19% = 190,00 zł → 190 zł;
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

import hashlib
from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE, Konfiguracja
from eliczydlo.podatki import pit8ar as podatki_pit8ar
from eliczydlo.podatki.pit4r import PlatnikNiefizyczny
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

NS = "{http://crd.gov.pl/wzor/2024/10/10/13525/}"
ROK = 2025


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
    xml, wydruk = uslugi_place.zbuduj_pit8ar(_cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15))

    pola = _pola(xml)
    assert pola[168] == "190"  # wiersz 14, marzec
    assert pola[204] == "24"  # wiersz 17, marzec: 24,0008 → 24
    assert pola[208] == "1"  # wiersz 17, lipiec: 1,0013 → 1
    assert pola[189] == "1900"  # wiersz 15, grudzień
    assert pola[432] == "214"  # suma wierszy marca
    assert pola[436] == "1"  # suma lipca
    assert pola[441] == "1900"  # suma grudnia
    assert pola[444] == "1"  # wynagrodzenie marca: 0,642 → 1
    assert pola[448] == "0"  # wynagrodzenie lipca: 0,003 → 0
    assert pola[453] == "6"  # wynagrodzenie grudnia: 5,70 → 6
    assert pola[456] == "213"  # do przekazania marca
    assert pola[465] == "1894"  # do przekazania grudnia
    assert pola[481] == "213"  # część E, marzec
    assert pola[490] == "1894"  # część E, grudzień
    assert pola[466] == "2"  # brak pomniejszenia z art. 26eb
    assert "podatek 2115 zł, wynagrodzenie płatnika 7 zł, do przekazania 2108 zł" in wydruk


def test_xml_ma_naglowek_wzoru_i_przechodzi_xsd(tmp_path, conn):
    _wpisz_rok(conn)
    xml, _wydruk = uslugi_place.zbuduj_pit8ar(_cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15))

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
    plik = uslugi_place.zapisz_pit8ar(cfg, conn, rok=ROK, dzisiaj=date(2026, 1, 15))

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
        uslugi_place.zbuduj_pit8ar(_cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 1, 15))
    assert blad.value.kod == "place.pit8ar"


def test_wpis_odmawia_wiersz_spoza_rejestru(conn):
    # Wiersz 1 (art. 29) ma własną stawkę i podstawę, których rejestr reguł jeszcze nie ma.
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wpisz(conn, 1, 3, "100.00")
    assert blad.value.kod == "place.pit8ar_wiersz"
    assert uslugi_place.przychody_pit8ar(conn, ROK) == {}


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
    podatki[14][0] = 10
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
