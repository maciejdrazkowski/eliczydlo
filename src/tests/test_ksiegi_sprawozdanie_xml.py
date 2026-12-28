"""e-Sprawozdanie w XML (SFJMAZ(2) dla załącznika 5, SFJMIZ(2) dla załącznika 4).

Plik przechodzi schemat wzoru zanim trafi na dysk; odmowy wymieniają, czego brakuje
(teksty roku, adres siedziby, progi, podpis); wskazówka złożenia niesie KRS.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.bledy import KonfiguracjaError, KsiegiError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import wczytaj
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi.sprawozdanie import DaneProgow
from eliczydlo.ksiegi.sprawozdanie_xml import NS_MALA
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.test_ksiegi_sprawozdanie_zal5 import _dekret, _dekrety_wtym_2027, _ksieguj_2026, _ksieguj_2027

_START_2026 = date(2026, 1, 1)
_KONIEC_2026 = date(2026, 12, 31)
_START_2027 = date(2027, 1, 1)
_KONIEC_2027 = date(2027, 12, 31)

_SIEDZIBA = {
    "siedziba_wojewodztwo": "mazowieckie",
    "siedziba_powiat": "Warszawa",
    "siedziba_gmina": "Warszawa",
    "siedziba_miejscowosc": "Warszawa",
    "siedziba_kod_pocztowy": "00-001",
    "siedziba_nr_domu": "1",
}


def _wstaw(tekst: str, klucz: str, wartosc: str) -> str:
    nowy, licznik = re.subn(rf'^{klucz} = ""$', f'{klucz} = "{wartosc}"', tekst, flags=re.M)
    assert licznik == 1, klucz
    return nowy


def _uzupelnij_config(plik: Path, *, siedziba: bool) -> None:
    tekst = plik.read_text(encoding="utf-8")
    tekst = _wstaw(tekst, "krs", "0000123456")
    if siedziba:
        for klucz, wartosc in _SIEDZIBA.items():
            tekst = _wstaw(tekst, klucz, wartosc)
    plik.write_text(tekst, encoding="utf-8")


def _zaloz(
    tmp_path: Path,
    zalacznik: str,
    *,
    aktywa: Decimal = Decimal("5000.00"),
    zatrudnienie: Decimal = Decimal("3"),
    siedziba: bool = True,
    data_rozpoczecia: date = _START_2026,
):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=data_rozpoczecia,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    # Zapisy ksiąg i wydruk dziennika wymagają osoby odpowiedzialnej od dnia początku roku.
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START_2026)
    okres_2026 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START_2026, data_do=_KONIEC_2026
    )
    okres_2027 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START_2027, data_do=_KONIEC_2027
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START_2026)
    for analityka in ("405.EMER", "405.INNE"):
        uslugi_ksiegi.dodaj_konto(
            conn,
            kontekst=kontekst,
            numer=analityka,
            nazwa=f"Analityka {analityka}",
            rodzaj="wynikowe",
            typ_salda="Wn",
            obowiazuje_od=_START_2026,
        )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START_2026,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania=zalacznik,
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
        konto_emerytalne="405.EMER",
    )
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_2026,
        pozycje=[
            uslugi_ksiegi.PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=aktywa),
            uslugi_ksiegi.PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=aktywa),
        ],
    )
    for okres in (okres_2026, okres_2027):
        uslugi_ksiegi.zapisz_zatrudnienie(
            conn,
            kontekst=kontekst,
            okres_id=okres,
            zatrudnienie=zatrudnienie,
            oswiadczyl="Testowy Kierownik",
            dzien=date(2027, 1, 20),
        )
    _uzupelnij_config(wynik.plik_config, siedziba=siedziba)
    cfg = wczytaj(katalog_glowny=wynik.katalog)
    return conn, kontekst, okres_2026, okres_2027, cfg


def _rok_2027(conn, kontekst, okres_2026: int, okres_2027: int) -> None:
    _ksieguj_2026(conn, kontekst)
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
    _ksieguj_2027(conn, kontekst)


def _teksty(conn, kontekst, rok: int = 2027) -> None:
    uslugi_ksiegi.zapisz_teksty_sprawozdania(
        conn,
        kontekst=kontekst,
        rok=rok,
        uproszczenia="Nie stosowano uproszczeń wymagających opisu.",
        kontynuacja="tak",
        zagrozenie="nie",
        zagrozenie_opis="",
        informacja_dodatkowa="Brak zdarzeń po dniu bilansowym istotnych dla sprawozdania.",
    )


def _podpis(conn, kontekst, okres_id: int) -> None:
    uslugi_ksiegi.zapisz_podpis_i_badanie(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        podpisal="Testowy Prezes",
        data_podpisu=date(2099, 3, 15),
        zarzad_jednoosobowy=True,
    )


@pytest.fixture(autouse=True)
def _rok_2027_juz_po_dniu_bilansowym(monkeypatch: pytest.MonkeyPatch) -> None:
    """e-Sprawozdanie za 2027 powstaje po 31.12.2027. Zegar ustawiony na 10.01.2028, żeby odmowa za rok
    trwający (`ksiegi.xml_rok_niezakonczony`) nie zmieniała tych testów."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2028, 1, 10))


def _kwota(dokument: etree._Element, element: str, kolumna: str = "KwotaA") -> str:
    wynik = dokument.xpath(f"//*[local-name()='{element}']/*[local-name()='{kolumna}']/text()")
    assert wynik, element
    return wynik[0]


def test_mala_xml_przechodzi_schemat_i_aktywa_rowne_pasywom(tmp_path: Path) -> None:
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "5")
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)

    wynik = uslugi_ksiegi.sprawozdanie_xml(
        cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500")
    )

    assert wynik.rodzaj == "mala"
    assert wynik.wzor == "SFJMAZ(2)"
    assert wynik.sciezka.name == "e-sprawozdanie-SFJMAZ-2027.xml"
    dokument = etree.fromstring(wynik.sciezka.read_bytes())
    assert dokument.tag == f"{{{NS_MALA}}}Dokument"
    assert _kwota(dokument, "Aktywa") == _kwota(dokument, "Pasywa")
    # Kwoty policzone ręcznie z _ksieguj_2026 i _ksieguj_2027 wg sprawozdanie_zal5.csv. Rok 2027 (KwotaA):
    # przychodów 0; koszty 400 300 + 404 2000 + 405 500 (EMER 300 + INNE 200) + 403 150 + 409 80 + 730 500
    # = 3530, więc J = -3530. Rok 2026 (KwotaB): przychody 700 1000; koszty 402 400 + 404 2000 + 403 150
    # = 2550, więc J = -1550.
    assert _kwota(dokument, "J") == "-3530.00"
    assert _kwota(dokument, "J", "KwotaB") == "-1550.00"
    assert _kwota(dokument, "B_IV") == "2000.00"
    assert _kwota(dokument, "B_IV", "KwotaB") == "2000.00"
    assert _kwota(dokument, "B_V") == "500.00"
    assert _kwota(dokument, "B_V", "KwotaB") == "0.00"
    # Bilans 2027: aktywa 130 550 + 222 92 = 642; pasywa 5000 - 1550 - 3530 + 210 492 + 221 230 = 642.
    # Bilans 2026: aktywa 130 4080 + 222 92 = 4172; pasywa 5000 - 1550 + 492 + 230 = 4172.
    assert _kwota(dokument, "Aktywa") == "642.00"
    assert _kwota(dokument, "Aktywa", "KwotaB") == "4172.00"
    assert _kwota(dokument, "Pasywa", "KwotaB") == "4172.00"
    conn.close()


def test_mikro_xml_przechodzi_schemat_i_aktywa_rowne_pasywom(tmp_path: Path) -> None:
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "4")
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)

    wynik = uslugi_ksiegi.sprawozdanie_xml(
        cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500")
    )

    assert wynik.rodzaj == "mikro"
    assert wynik.wzor == "SFJMIZ(2)"
    assert wynik.sciezka.name == "e-sprawozdanie-SFJMIZ-2027.xml"
    dokument = etree.fromstring(wynik.sciezka.read_bytes())
    assert _kwota(dokument, "Aktywa") == _kwota(dokument, "Pasywa")
    # Te same dane co w zał. 5 (ręczne liczenie w teście mała). Zał. 4 sumuje: B_III = wynagrodzenia
    # 404 + ZUS 405 = 2000 + 500 = 2500 (2026: 2000); B_IV = usługi 402 + pozostałe 403, 409, 730
    # = 730 (2026: 400 + 150 = 550); F = wynik netto -3530 (2026: -1550).
    assert _kwota(dokument, "F") == "-3530.00"
    assert _kwota(dokument, "F", "KwotaB") == "-1550.00"
    assert _kwota(dokument, "B_III") == "2500.00"
    assert _kwota(dokument, "B_III", "KwotaB") == "2000.00"
    assert _kwota(dokument, "B_IV") == "730.00"
    assert _kwota(dokument, "B_IV", "KwotaB") == "550.00"
    assert _kwota(dokument, "Aktywa") == "642.00"
    assert _kwota(dokument, "Aktywa", "KwotaB") == "4172.00"
    assert _kwota(dokument, "Pasywa", "KwotaB") == "4172.00"
    conn.close()


def _wstrzyknij_rozmiary(monkeypatch: pytest.MonkeyPatch, dane_biezacy: DaneProgow, dane_poprzedni: DaneProgow) -> None:
    """Wielkości jednostki (aktywa, przychody, etaty) dla roku 2027 i 2026 jako dane fikcyjne.

    Sumy 2,5 mln zł wymagałyby dziesiątek dekretów, a te testy sprawdzają odmowę i wybór załącznika,
    nie księgowanie. Reszta ścieżki (sprawozdanie, schemat, zapis pliku) pozostaje prawdziwa."""
    rozmiary = {False: dane_biezacy, True: dane_poprzedni}

    def dane_roku(conn, okres, sprawozdanie, *, poprzedni):
        return rozmiary[poprzedni], "oswiadczenie"

    monkeypatch.setattr(uslugi_ksiegi, "_dane_roku", dane_roku)


#: Rozmiary z uwagi E089 (sumy 1,5 i 2,5 mln zł, przychody 3 i 5 mln zł, 8 etatów). Ręcznie względem
#: progów mikro 2 mln / 4 mln / 10 i małej 33 mln / 66 mln / 50: rok 2027 przekracza dwa progi mikro (aktywa,
#: przychody), a rok 2026 żadnego. Utrata mikro wymaga dwóch kolejnych lat, więc mikro zostaje; mała nie
#: przekracza żadnego progu w żadnym roku. Testy nieznanego statusu zakładają spółkę z 2025 r. bez ksiąg za 2025:
#: wtedy status roku 2026 trzeba podać (`ksiegi status-roku`), a bez niego program go nie zgaduje.
_E089_BIEZACY = DaneProgow(Decimal("2500000"), Decimal("5000000"), Decimal("8"))
_E089_POPRZEDNI = DaneProgow(Decimal("1500000"), Decimal("3000000"), Decimal("8"))


def test_e089_zal5_daje_xml_bo_mikro_sie_trzyma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "5")
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    _wstrzyknij_rozmiary(monkeypatch, _E089_BIEZACY, _E089_POPRZEDNI)

    wynik = uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))

    assert wynik.rodzaj == "mala"
    assert wynik.sciezka.name == "e-sprawozdanie-SFJMAZ-2027.xml"
    assert wynik.sciezka.exists()
    conn.close()


def test_e089_zal4_daje_xml_mikro(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "4")
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    _wstrzyknij_rozmiary(monkeypatch, _E089_BIEZACY, _E089_POPRZEDNI)

    wynik = uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))

    assert wynik.rodzaj == "mikro"
    assert wynik.wzor == "SFJMIZ(2)"
    assert wynik.sciezka.exists()
    conn.close()


def test_e089_status_nieznany_mala_pewna_zal5_daje_xml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Spółka od 1.01.2025, księgi od 2026 i statusu nie podano: status 2027 jest nieznany, ale progi małej nie są
    # przekroczone w żadnym z dwóch lat, więc zał. 5 (dla mikro i małej) ma pewną podstawę.
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "5", data_rozpoczecia=date(2025, 1, 1))
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    _wstrzyknij_rozmiary(monkeypatch, _E089_BIEZACY, _E089_POPRZEDNI)

    wynik = uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))

    assert wynik.rodzaj == "mala"
    assert wynik.sciezka.name == "e-sprawozdanie-SFJMAZ-2027.xml"
    assert wynik.sciezka.exists()
    conn.close()


def test_e089_status_nieznany_zal4_odmawia_bez_pliku(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Te same dane przy zał. 4 (dla mikro): status 2027 nieznany, mikro niepewne, więc odmowa bez pliku.
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "4", data_rozpoczecia=date(2025, 1, 1))
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    _wstrzyknij_rozmiary(monkeypatch, _E089_BIEZACY, _E089_POPRZEDNI)

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))

    assert blad.value.kod == "ksiegi.xml_status_nieustalony"
    assert "mała jest pewna, mikro nie" in str(blad.value)
    assert not list(cfg.sciezka("eksport").glob("e-sprawozdanie-*"))
    conn.close()


def test_brak_statusu_roku_poprzedniego_odmawia_xml_bez_pliku(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Księgi nie mają roku, w którym spółka zaczęła działać (poczatek 1.03.2025, a księgi od 1.01.2026), więc status
    roku 2026 trzeba podać (`ksiegi status-roku`). Bez niego program nie zgaduje: zal. 5 odmawia.
    Rok 2027: aktywa 40 mln zł (ponad 33 mln) i przychody 70 mln zł (ponad 66 mln), czyli dwa progi małej.
    Rok 2026: 1 mln, 1 mln, 8 etatów, bez przekroczeń. Mała przekroczona w roku bieżącym, więc jej pewność to `False`."""
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "5")
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    monkeypatch.setattr(uslugi_ksiegi, "_poczatek_dzialalnosci", lambda cfg, conn: date(2025, 3, 1))
    _wstrzyknij_rozmiary(
        monkeypatch,
        DaneProgow(Decimal("40000000"), Decimal("70000000"), Decimal("10")),
        DaneProgow(Decimal("1000000"), Decimal("1000000"), Decimal("8")),
    )

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))

    assert blad.value.kod == "ksiegi.xml_status_nieustalony"
    assert not list(cfg.sciezka("eksport").glob("e-sprawozdanie-*"))
    conn.close()


def test_brak_tekstow_roku_to_odmowa_z_lista_pol(tmp_path: Path) -> None:
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "5")
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _podpis(conn, kontekst, okres_2027)

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.25"))

    assert blad.value.kod == "ksiegi.xml_brak_tekstow"
    assert "uproszczenia (P_4)" in str(blad.value)
    assert "informacja dodatkowa" in str(blad.value)
    conn.close()


def test_brak_adresu_siedziby_to_odmowa_z_lista_kluczy(tmp_path: Path) -> None:
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "5", siedziba=False)
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)

    with pytest.raises(KonfiguracjaError) as blad:
        uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.25"))

    assert "siedziba_nr_domu" in str(blad.value)
    assert "siedziba_wojewodztwo" in str(blad.value)
    conn.close()


def test_spolka_ponad_progi_malej_nie_ma_xml(tmp_path: Path) -> None:
    # 200 mln zł aktywów i 300 etatów przekracza próg jednostki małej w dwóch z trzech
    # wielkości w obu latach, więc status to „inna” i zał. 5 nie wchodzi w grę.
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(
        tmp_path, "5", aktywa=Decimal("200000000.00"), zatrudnienie=Decimal("300")
    )
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.25"))

    assert blad.value.kod == "ksiegi.xml_ponad_progi"
    assert not (cfg.sciezka("eksport") / "e-sprawozdanie-SFJMAZ-2027.xml").exists()
    conn.close()


def test_zagrozenie_tak_wymaga_opisu(tmp_path: Path) -> None:
    conn, kontekst, _okres_2026, _okres_2027, _cfg = _zaloz(tmp_path, "5")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.zapisz_teksty_sprawozdania(
            conn,
            kontekst=kontekst,
            rok=2027,
            uproszczenia="Brak.",
            kontynuacja="tak",
            zagrozenie="tak",
            zagrozenie_opis="",
            informacja_dodatkowa="Brak.",
        )
    assert blad.value.kod == "ksiegi.teksty_zagrozenie_bez_opisu"
    conn.close()


def test_pusty_tekst_nie_jest_zapisem(tmp_path: Path) -> None:
    conn, kontekst, _okres_2026, _okres_2027, _cfg = _zaloz(tmp_path, "5")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.zapisz_teksty_sprawozdania(
            conn,
            kontekst=kontekst,
            rok=2027,
            uproszczenia="   ",
            kontynuacja="nie",
            zagrozenie="nie",
            zagrozenie_opis="",
            informacja_dodatkowa="Brak.",
        )
    assert blad.value.kod == "ksiegi.teksty_puste"
    conn.close()


def test_wskazowka_zlozenia_niesie_kanal_inny_rok_i_krs() -> None:
    wynik = uslugi_ksiegi.WynikSprawozdaniaXml(
        rodzaj="mala", rok=2027, wzor="SFJMAZ(2)", sciezka=Path("e.xml")
    )
    tekst = uslugi_ksiegi.wskazowka_zlozenia(wynik, "0000123456")
    assert "zlozenia dodaj --kanal inny" in tekst
    assert "--okres 2027" in tekst
    assert "--uwagi 'KRS 0000123456'" in tekst


def test_okres_konczacy_sie_w_polowie_roku_nie_daje_sprawozdania_za_rok():
    """Dwa okresy w 2027 roku: 1.01-30.06 i 1.07-31.12. Sprawozdanie XML i teksty idą za okresem kończącym się
    31 grudnia, więc wybrany pierwszy okres to odmowa z kodem, a nie sprawozdanie za drugą połowę roku.
    Bez poprawki adapter przekazywał sam rok i pierwszy okres dostawał sprawozdanie za zły okres."""
    from types import SimpleNamespace

    from eliczydlo.klienci import polecenia

    drugi = SimpleNamespace(nazwa="II półrocze 2027", data_do=date(2027, 12, 31))
    assert polecenia._rok_sprawozdania_xml(drugi) == 2027
    pierwszy = SimpleNamespace(nazwa="I półrocze 2027", data_do=date(2027, 6, 30))
    with pytest.raises(KsiegiError) as blad:
        polecenia._rok_sprawozdania_xml(pierwszy)
    assert blad.value.kod == "ksiegi.okres_nie_kalendarzowy"
    assert "2027-06-30" in str(blad.value)


@pytest.mark.parametrize("zalacznik", ["5", "4"])
def test_p5b_brak_okolicznosci_zagrozenia_to_kod_1(tmp_path: Path, zalacznik: str) -> None:
    # P_5B pyta, czy NIE istnieją okoliczności zagrożenia: brak okoliczności to 1 (XSD, obie wzory).
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, zalacznik)
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)

    wynik = uslugi_ksiegi.sprawozdanie_xml(
        cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500")
    )

    dokument = etree.fromstring(wynik.sciezka.read_bytes())
    assert dokument.xpath("string(//*[local-name()='P_5B'])") == "1"
    assert dokument.xpath("//*[local-name()='P_5C']") == []
    conn.close()


@pytest.mark.parametrize("zalacznik", ["5", "4"])
def test_p5b_okolicznosci_zagrozenia_to_kod_2_i_opis_w_p5c(tmp_path: Path, zalacznik: str) -> None:
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, zalacznik)
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    uslugi_ksiegi.zapisz_teksty_sprawozdania(
        conn,
        kontekst=kontekst,
        rok=2027,
        uproszczenia="Nie stosowano uproszczeń wymagających opisu.",
        kontynuacja="tak",
        zagrozenie="tak",
        zagrozenie_opis="Utrata głównego odbiorcy w 2028 r.",
        informacja_dodatkowa="Brak zdarzeń po dniu bilansowym istotnych dla sprawozdania.",
    )
    _podpis(conn, kontekst, okres_2027)

    wynik = uslugi_ksiegi.sprawozdanie_xml(
        cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500")
    )

    dokument = etree.fromstring(wynik.sciezka.read_bytes())
    assert dokument.xpath("string(//*[local-name()='P_5B'])") == "2"
    assert dokument.xpath("string(//*[local-name()='P_5C'])") == "Utrata głównego odbiorcy w 2028 r."
    conn.close()


@pytest.mark.parametrize("zalacznik", ["4", "5"])
def test_kredyt_krotkoterminowy_i_kapital_rezerwowy_maja_swoje_pozycje(tmp_path: Path, zalacznik: str) -> None:
    # Kredyt obrotowy 300 zł na 138, inwestycyjny 200 zł na 139, przeniesienie 100 zł z kapitału podstawowego na
    # rezerwowy. B.III rośnie o 300, B.II to 200, a mikro sumuje kredyty: 500 zł.
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, zalacznik)
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    przed = uslugi_ksiegi.sprawozdanie(cfg, conn, okres_id=okres_2027)
    krotkie_przed = sum(w.kwota for w in przed.pasywa if w.pozycja == "B.III")
    for konto_wn, konto_ma, kwota in (("130", "138", "300.00"), ("130", "139", "200.00"), ("800", "802", "100.00")):
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst,
            data_operacji=date(2027, 11, 5),
            data_zaksiegowania=date(2027, 11, 5),
            opis=f"Konto {konto_ma}",
            pozycje=[
                uslugi_ksiegi.PozycjaDekretu(konto_numer=konto_wn, strona="Wn", kwota=Decimal(kwota)),
                uslugi_ksiegi.PozycjaDekretu(konto_numer=konto_ma, strona="Ma", kwota=Decimal(kwota)),
            ],
        )
    spr = uslugi_ksiegi.sprawozdanie(cfg, conn, okres_id=okres_2027)
    pozycje = {w.pozycja: w.kwota for w in spr.pasywa}
    assert pozycje["A.IV"] == Decimal("100.00")
    assert pozycje["B.II"] == Decimal("200.00")
    assert pozycje["B.III"] == krotkie_przed + Decimal("300.00")
    assert pozycje["B.III w tym"] == Decimal("300.00")
    assert spr.zgadza_sie
    assert any("138" in uwaga for uwaga in spr.uwagi)

    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    wynik = uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))
    dokument = etree.fromstring(wynik.sciezka.read_bytes())
    if zalacznik == "4":
        assert _kwota(dokument, "Pasywa_B_2") == "500.00"
    else:
        assert _kwota(dokument, "Pasywa_A_IV") == "100.00"
        assert _kwota(dokument, "Pasywa_B_III_A") == "300.00"
    assert _kwota(dokument, "Aktywa") == _kwota(dokument, "Pasywa")
    conn.close()


def test_pozycja_spoza_wzoru_to_odmowa_a_nie_plik_bez_niej(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Pasywa A.III nie ma w wzorze, więc builder by ją po cichu zgubił. Bilans w programie się zgadza (aktywa +100,
    # pasywa +100 jako A.III), a suma pasywów w pliku wyszłaby 100 zł za mała. Ręcznie: plik ma 100 zł różnicy.
    from dataclasses import replace

    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "5")
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    oryginalne = uslugi_ksiegi.ksiegi_sprawozdanie.sporzadz

    def z_pozycja_spoza_wzoru(*args: object, **kwargs: object) -> object:
        spr = oryginalne(*args, **kwargs)
        pierwsza = next(w for w in spr.aktywa if " w tym" not in w.pozycja)
        aktywa = tuple(replace(w, kwota=w.kwota + Decimal("100.00")) if w is pierwsza else w for w in spr.aktywa)
        dodatkowa = uslugi_ksiegi.ksiegi_sprawozdanie.WierszSprawozdania(
            "A.III", "Kapitał z aktualizacji wyceny", Decimal("100.00"), None
        )
        return replace(spr, aktywa=aktywa, pasywa=spr.pasywa + (dodatkowa,))

    monkeypatch.setattr(uslugi_ksiegi.ksiegi_sprawozdanie, "sporzadz", z_pozycja_spoza_wzoru)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))
    assert blad.value.kod == "ksiegi.xml_pozycja_poza_wzorem"
    conn.close()


def test_kurs_eur_zerowy_albo_ujemny_odmawia_xml_bez_pliku(tmp_path: Path) -> None:
    """Kurs 0 albo -4,30 wyzerowałby albo odwróciłby progi badania w złotych, więc e-Sprawozdanie odmawia przed zapisem
    pliku. Kurs wchodzi do progów dopiero przy roku poprzednim, więc spółka z dwoma okresami ma go tu potrzebny."""
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "5")
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    for kurs in (Decimal("0"), Decimal("-4.3")):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=kurs)
        assert blad.value.kod == "ksiegi.kurs_nieprawidlowy"
    assert not (cfg.sciezka("eksport") / "e-sprawozdanie-SFJMAZ-2027.xml").exists()
    conn.close()


def test_xml_za_rok_ktory_sie_nie_skonczyl_to_odmowa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "5")
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 6, 1))
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))
    assert blad.value.kod == "ksiegi.xml_rok_niezakonczony"
    assert "31.12.2027" in str(blad.value)
    conn.close()


def test_mala_xml_niesie_wiersze_wtym_bilansu(tmp_path: Path) -> None:
    # Ręcznie (dekrety z test_ksiegi_sprawozdanie_zal5): 010 1 000 − 070 200 + 080 400 → A.II.1 w tym 800,
    # A.II.2 w tym 400; 200 600 → B.II.A w tym 600; kasa i rachunki 1 450 → B.III.A.1 1 450; 139 1 500 →
    # Pasywa_B_II_1 1 500; 210 792 → Pasywa_B_III_B 792.
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "5")
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _dekrety_wtym_2027(conn, kontekst)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    wynik = uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))
    dokument = etree.fromstring(wynik.sciezka.read_bytes())
    assert _kwota(dokument, "Aktywa_A_II_1") == "800.00"
    assert _kwota(dokument, "Aktywa_A_II_2") == "400.00"
    assert _kwota(dokument, "Aktywa_B_II_A") == "600.00"
    assert _kwota(dokument, "Aktywa_B_III_A_1") == "1450.00"
    assert _kwota(dokument, "Pasywa_B_II_1") == "1500.00"
    assert _kwota(dokument, "Pasywa_B_III_B") == "792.00"
    assert _kwota(dokument, "Aktywa") == _kwota(dokument, "Pasywa")
    conn.close()


@pytest.mark.parametrize("zalacznik", ["5", "4"])
def test_naleznosc_kapitalu_i_odpis_sa_w_obu_wzorach(tmp_path: Path, zalacznik: str) -> None:
    # Ręcznie (rok 2027, po zamknięciu 2026): należna wpłata 1 000 (Wn 246, Ma 800) to Aktywa_C 1 000;
    # odpis 500 (Wn 821, Ma 130) to A.VII −500. Mikro nie ma osobnego elementu A.VII, więc −500 wchodzi
    # do sumy Pasywa_A: bez tego suma pasywów pliku byłaby o 500 zł większa niż aktywa.
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, zalacznik)
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _dekret(conn, kontekst, date(2027, 6, 1), "Należna wpłata na kapitał", [
        ("246", "Wn", "1000.00"), ("800", "Ma", "1000.00"),
    ])
    _dekret(conn, kontekst, date(2027, 6, 2), "Zaliczka na dywidendę", [
        ("821", "Wn", "500.00"), ("130", "Ma", "500.00"),
    ])
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    wynik = uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))
    dokument = etree.fromstring(wynik.sciezka.read_bytes())
    assert _kwota(dokument, "Aktywa_C") == "1000.00"
    assert _kwota(dokument, "Aktywa") == _kwota(dokument, "Pasywa")
    if zalacznik == "5":
        assert _kwota(dokument, "Pasywa_A_VII") == "-500.00"
    conn.close()


def test_xml_p8_tak_gdy_rok_poprzedni_ponad_dwa_progi_badania(tmp_path: Path) -> None:
    # Obowiązek badania (art. 64 ust. 1 pkt 4) liczy się z roku poprzedniego (2026) przy kursie 4,2500:
    # aktywa 2026 = 13 999 172 zł ≥ 3 125 000 euro × 4,25 = 13 281 250 zł (tak); przychody 2026 = 1 700 zł
    # < 6 250 000 euro × 4,25 = 26 562 500 zł (nie); zatrudnienie 2026 = 50 ≥ 50 (tak). Dwa z trzech: P_8 = 1.
    # Aktywa 2026 ręcznie: bilans 2026 z testu zał. 5 daje 4172 przy A = 5000, czyli A − 828 = 13 999 172 przy A = 14 000 000.
    # Zatrudnienie 50 w obu latach: mikro traci status (aktywa i zatrudnienie ponad progiem w obu latach),
    # mała trwa (w każdym roku przekroczony najwyżej jeden próg małej: zatrudnienie 50 równe progowi), więc
    # kategoria to „mala” i sprawozdanie przechodzi.
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(
        tmp_path, "5", aktywa=Decimal("14000000.00"), zatrudnienie=Decimal("50")
    )
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    wynik = uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))
    dokument = etree.fromstring(wynik.sciezka.read_bytes())
    assert wynik.rodzaj == "mala"
    assert _kwota(dokument, "Aktywa", "KwotaB") == "13999172.00"
    assert dokument.xpath("//*[local-name()='P_8']/text()") == ["1"]
    conn.close()


def test_dekret_zatwierdzony_po_podpisie_odmawia_xml_az_do_ponownego_podpisu(tmp_path: Path) -> None:
    # Podpis z 2099-03-15. Dekret roboczy nie blokuje, bo szkic nie wchodzi do sprawozdania. Po zatwierdzeniu
    # 2099-04-01 (późniejszym niż podpis) XML odmawia, a po ponownym podpisie z 2099-04-02 plik powstaje.
    # Data 2099 jest poza zegarem testów: zatwierdzenia dostają prawdziwy czas, więc daty podpisu muszą być późniejsze.
    conn, kontekst, okres_2026, okres_2027, cfg = _zaloz(tmp_path, "5")
    _rok_2027(conn, kontekst, okres_2026, okres_2027)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)
    dekret_id = ksiegi_dziennik.utworz_dekret_roboczy(
        conn,
        data_operacji=date(2027, 6, 1),
        data_zaksiegowania=date(2027, 6, 1),
        opis="Szkic po podpisie",
        pozycje=[
            uslugi_ksiegi.PozycjaDekretu(konto_numer="246", strona="Wn", kwota=Decimal("1000.00")),
            uslugi_ksiegi.PozycjaDekretu(konto_numer="800", strona="Ma", kwota=Decimal("1000.00")),
        ],
    )
    wynik = uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))
    assert wynik.sciezka.exists()

    conn.execute(
        "UPDATE dekret SET status = 'zatwierdzony', zatwierdzono_ts = '2099-04-01T10:00:00.000Z' WHERE id = ?",
        (dekret_id,),
    )
    nr = conn.execute(
        f"SELECT nr_d.nr FROM dekret AS d {ksiegi_model.nr_w_dzienniku_join('d')} WHERE d.id = ?", (dekret_id,)
    ).fetchone()[0]
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))
    assert blad.value.kod == "ksiegi.xml_podpis_nieaktualny"
    assert f"Dekret nr {nr} (ID {dekret_id})" in str(blad.value)

    uslugi_ksiegi.zapisz_podpis_i_badanie(
        conn,
        kontekst=kontekst,
        okres_id=okres_2027,
        podpisal="Testowy Prezes",
        data_podpisu=date(2099, 4, 2),
        zarzad_jednoosobowy=True,
    )
    wynik = uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.2500"))
    assert wynik.sciezka.exists()
    conn.close()
