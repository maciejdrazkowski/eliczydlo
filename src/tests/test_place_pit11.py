"""PIT-11 płatnika (etap E4c): migracja 0076, `podatki.pit11`, usługa `uslugi.place`.

Liczby oczekiwane z planu E4c (PLAN-place.md, kryteria akceptacji), policzone
ręcznie z przepisu: pracownik w XI i XII (dwa miesiące po 6000,00 brutto,
KUP 250 miesięcznie), zleceniobiorca w XII (3000,00, KUP 20%). Dochód
wiersza to przychód minus KUP; składki społeczne idą osobno (P_95) i
odejmują się od dochodu dopiero w podstawie PIT (art. 26 ust. 1 pkt 2 lit. b).

Dane fikcyjne: PESEL-e mają poprawną cyfrę kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

import eliczydlo
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import pit11 as podatki_pit11
from eliczydlo.podatki import urzedy
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, oznacz_podmiot
from tests.test_place_lista import PESEL_PRACOWNIK, _lista, _stopa, _umowa

NS = "{" + podatki_pit11.NS + "}"
KATALOG_XSD = Path(eliczydlo.__file__).resolve().parent / "core" / "schematy_xsd"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {
                "eksport": "eksport",
                "biezace": "biezace",
                "xsd": str(KATALOG_XSD),
            },
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wartosc(xml: bytes, pole: str) -> str | None:
    korzen = etree.fromstring(xml)
    element = korzen.find(f".//{NS}{pole}")
    return None if element is None else element.text


def _informacja(**zmiany) -> podatki_pit11.InformacjaPit11:
    dane = {
        "rok": 2026,
        "kod_urzedu": "0202",
        "platnik_nip": NIP_TESTOWY,
        "platnik_nazwa": "Testowa Spółka",
        "podatnik": podatki_pit11.OsobaFizyczna(
            imie="Anna",
            nazwisko="Testowa",
            data_urodzenia=date(1990, 1, 1),
            identyfikator=PESEL_PRACOWNIK,
        ),
        "adres": podatki_pit11.Adres(
            miejscowosc="Warszawa",
            kod_pocztowy="00-950",
            wojewodztwo=None,
            powiat=None,
            gmina=None,
            ulica="Testowa",
            nr_domu="1",
            nr_lokalu=None,
        ),
        "wiersze": {1: podatki_pit11.Wiersz(Decimal("12000"), Decimal("500"), 582)},
        "skladki_spoleczne": Decimal("1645.20"),
        "zdrowotna": Decimal("931.94"),
    }
    dane.update(zmiany)
    return podatki_pit11.InformacjaPit11(**dane)


def test_pracownik_wiersz_1_ma_sumy_z_planu():
    xml = podatki_pit11.buduj_xml(_informacja(), katalog_xsd=KATALOG_XSD)
    assert _wartosc(xml, "P_29") == "12000.00"
    assert _wartosc(xml, "P_30") == "500.00"
    assert _wartosc(xml, "P_31") == "11500.00"
    assert _wartosc(xml, "P_33") == "582"
    assert _wartosc(xml, "P_95") == "1645.20"
    assert _wartosc(xml, "P_122") == "931.94"


def test_zleceniobiorca_wiersz_6_ma_sumy_z_planu():
    wiersz = podatki_pit11.Wiersz(Decimal("3000"), Decimal("532.44"), 256)
    xml = podatki_pit11.buduj_xml(
        _informacja(rok=2026, wiersze={6: wiersz}, skladki_spoleczne=Decimal("337.80"),
                    zdrowotna=Decimal("239.60")),
        katalog_xsd=KATALOG_XSD,
    )
    assert _wartosc(xml, "P_58") == "3000.00"
    assert _wartosc(xml, "P_59") == "532.44"
    assert _wartosc(xml, "P_60") == "2467.56"
    assert _wartosc(xml, "P_61") == "256"
    assert _wartosc(xml, "P_95") == "337.80"
    assert _wartosc(xml, "P_122") == "239.60"
    assert _wartosc(xml, "P_29") is None  # wiersz 1 nie wystąpił


def test_nip_platnika_spoza_wzoru_to_odmowa_bez_xml():
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_pit11.buduj_xml(_informacja(platnik_nip="123"), katalog_xsd=KATALOG_XSD)
    assert blad.value.kod == "pit11.niezgodne_z_schematem"


def test_wiersz_spoza_1_5_6_to_odmowa():
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_pit11.buduj_xml(
            _informacja(wiersze={2: podatki_pit11.Wiersz(Decimal("1"), Decimal("0"), 0)}),
            katalog_xsd=KATALOG_XSD,
        )
    assert blad.value.kod == "pit11.wiersz"


def test_kup_wiekszy_od_przychodu_to_odmowa():
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_pit11.buduj_xml(
            _informacja(wiersze={1: podatki_pit11.Wiersz(Decimal("100"), Decimal("500"), 0)}),
            katalog_xsd=KATALOG_XSD,
        )
    assert blad.value.kod == "pit11.dochod"


def _zatwierdzona_lista_pracownika(cfg, conn, kontekst) -> None:
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="6000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)


def test_brak_adresu_to_odmowa_bez_pliku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _zatwierdzona_lista_pracownika(cfg, conn, kontekst)
    katalog = tmp_path / "pit11"
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog)
    assert blad.value.kod == "place.adres"
    assert not katalog.exists() or not any(katalog.iterdir())


def test_wystaw_z_adresem_zapisuje_plik_i_rejestr_bez_pesel(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _zatwierdzona_lista_pracownika(cfg, conn, kontekst)
    dzis = date.today()
    przyjmowane = podatki_pit11.kody_urzedow(KATALOG_XSD)
    kod = next(
        w.kod
        for w in urzedy.wczytaj_wykaz(KATALOG_XSD)
        if w.obowiazuje(dzis) and w.kod in przyjmowane
    )
    uslugi_place.ustaw_adres_podatnika(
        cfg,
        conn,
        kontekst=kontekst,
        pesel=PESEL_PRACOWNIK,
        miejscowosc="Warszawa",
        kod_pocztowy="00-950",
        kod_urzedu=kod,
        ulica="Testowa",
        nr_domu="1",
    )
    katalog = tmp_path / "pit11"
    wyniki = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog)
    assert len(wyniki) == 1
    xml = wyniki[0].sciezka.read_bytes()
    assert _wartosc(xml, "P_29") == "6000.00"
    assert _wartosc(xml, "P_30") == "250.00"
    assert _wartosc(xml, "P_31") == "5750.00"
    assert _wartosc(xml, "KodUrzedu") == kod

    wiersz = conn.execute(
        "SELECT rok, sha256 FROM informacja_pit11_wydana WHERE rok = 2026"
    ).fetchone()
    assert wiersz == (2026, wyniki[0].sha256)
    zapis = " ".join(str(v) for v in conn.execute("SELECT * FROM informacja_pit11_wydana").fetchone())
    assert PESEL_PRACOWNIK not in zapis

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog)
    assert blad.value.kod == "place.pit11"


def test_kod_z_wykazu_spoza_wyliczenia_pit11_to_odmowa():
    # Wykaz ma kody, których wyliczenie `TKodUS1` schematu PIT-11 nie przyjmuje.
    assert "3271" in {w.kod for w in urzedy.wczytaj_wykaz(KATALOG_XSD)}
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_pit11.sprawdz_kod_urzedu("3271", KATALOG_XSD)
    assert blad.value.kod == "pit11.urzad"


def test_kod_urzedu_spoza_wykazu_to_odmowa(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.ustaw_adres_podatnika(
            cfg,
            conn,
            kontekst=kontekst,
            pesel=PESEL_PRACOWNIK,
            miejscowosc="Warszawa",
            kod_pocztowy="00-950",
            kod_urzedu="0000",
        )
    assert blad.value.kod == "place.urzad"
