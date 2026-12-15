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
from eliczydlo.place import kartoteka
from eliczydlo.podatki import pit11 as podatki_pit11
from eliczydlo.podatki import urzedy
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, oznacz_podmiot
from tests.test_place_lista import PESEL_PRACOWNIK, PESEL_ZLECENIUSZ, _lista, _stopa, _umowa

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


def test_dwa_miesiace_pracownika_i_zleceniobiorca_przez_usluge(tmp_path, conn, kontekst):
    # Liczby z planu E4c, policzone ręcznie (stopa wypadkowa 1,67%, rok 2026).
    # Pracownik z PIT-2, brutto 6000,00 w każdej z dwóch list (wypłaty 2026-11-10 i 2026-12-10):
    #   KUP 250 miesięcznie: „wynoszą 250 zł miesięcznie” (u.p.d.o.f. art. 22 ust. 2 pkt 1,
    #   Dz.U. 2026 poz. 592, PDF s. 127);
    #   składki E 585,60 + R 90,00 + C 147,00 = 822,60;
    #   zdrowotna 9% × (6000 − 822,60) = 9% × 5177,40 = 465,966 → 465,97;
    #   podstawa PIT 6000 − 822,60 − 250 = 4927,40 → 4927 (Ordynacja podatkowa art. 63 § 1,
    #   Dz.U. 2026 poz. 622: „końcówki kwot wynoszące mniej niż 50 groszy pomija się”);
    #   zaliczka 12% × 4927 = 591,24, minus 1/12 kwoty zmniejszającej 3600 zł (art. 27 ust. 1,
    #   „12 % minus kwota zmniejszająca podatek 3600 zł”) = 300 → 291,24 → 291.
    #   Dwa miesiące: przychód 12000,00, KUP 500,00, składki 1645,20, zdrowotna 931,94, zaliczka 582.
    # Zleceniobiorca, brutto 3000,00 w liście XII (wypłata 2026-12-10), bez chorobowego:
    #   składki E 292,80 + R 45,00 = 337,80; KUP 20% × (3000 − 337,80) = 532,44 (art. 22 ust. 9 pkt 4);
    #   zdrowotna 9% × 2662,20 = 239,598 → 239,60; podstawa PIT 2662,20 − 532,44 = 2129,76 → 2130;
    #   zaliczka 12% × 2130 = 255,60 → 256, bez kwoty zmniejszającej (zlecenie, PIT-2 nie).
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    pracownik = _umowa(cfg, conn, kontekst, pit2=True)
    zleceniobiorca = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia",
        imie="Jan", nazwisko="Przykladowy",
    )
    lista_xi = _lista(cfg, conn, kontekst, miesiac="2026-10", data_wyplaty="2026-11-10",
                      numer="10/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_xi, umowa_id=pracownik, brutto_tekst="6000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_xi)
    lista_xii = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10",
                       numer="11/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_xii, umowa_id=pracownik, brutto_tekst="6000,00"
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_xii, umowa_id=zleceniobiorca, brutto_tekst="3000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_xii)

    # Pozycje list z kolumnami KUP, zdrowotna i zaliczka: te same liczby, które idą do PIT-11.
    pozycje = conn.execute(
        "SELECT kup, zdrowotna, zaliczka FROM pozycja_listy_plac ORDER BY id"
    ).fetchall()
    assert [tuple(Decimal(str(v)) for v in w) for w in pozycje] == [
        (Decimal("250"), Decimal("465.97"), Decimal("291")),
        (Decimal("250"), Decimal("465.97"), Decimal("291")),
        (Decimal("532.44"), Decimal("239.60"), Decimal("256")),
    ]

    dzis = date.today()
    przyjmowane = podatki_pit11.kody_urzedow(KATALOG_XSD)
    kod = next(
        w.kod
        for w in urzedy.wczytaj_wykaz(KATALOG_XSD)
        if w.obowiazuje(dzis) and w.kod in przyjmowane
    )
    for pesel, imie in ((PESEL_PRACOWNIK, "Anna"), (PESEL_ZLECENIUSZ, "Jan")):
        uslugi_place.ustaw_adres_podatnika(
            cfg,
            conn,
            kontekst=kontekst,
            pesel=pesel,
            miejscowosc="Warszawa",
            kod_pocztowy="00-950",
            kod_urzedu=kod,
            ulica="Testowa",
            nr_domu="1",
        )
    katalog = tmp_path / "pit11"
    wyniki = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog)
    assert len(wyniki) == 2
    id_pracownika = kartoteka.znajdz_osobe(conn, PESEL_PRACOWNIK)[0]
    id_zlecenia = kartoteka.znajdz_osobe(conn, PESEL_ZLECENIUSZ)[0]
    po_osobie = {w.ubezpieczony_id: w.sciezka.read_bytes() for w in wyniki}

    xml_pracownika = po_osobie[id_pracownika]
    assert _wartosc(xml_pracownika, "P_29") == "12000.00"
    assert _wartosc(xml_pracownika, "P_30") == "500.00"
    assert _wartosc(xml_pracownika, "P_31") == "11500.00"
    assert _wartosc(xml_pracownika, "P_33") == "582"
    assert _wartosc(xml_pracownika, "P_95") == "1645.20"
    assert _wartosc(xml_pracownika, "P_122") == "931.94"
    assert _wartosc(xml_pracownika, "P_58") is None  # zleceniobiorcy wiersz 6 tu nie wystąpił

    xml_zlecenia = po_osobie[id_zlecenia]
    assert _wartosc(xml_zlecenia, "P_58") == "3000.00"
    assert _wartosc(xml_zlecenia, "P_59") == "532.44"
    assert _wartosc(xml_zlecenia, "P_60") == "2467.56"
    assert _wartosc(xml_zlecenia, "P_61") == "256"
    assert _wartosc(xml_zlecenia, "P_95") == "337.80"
    assert _wartosc(xml_zlecenia, "P_122") == "239.60"
    assert _wartosc(xml_zlecenia, "P_29") is None  # wiersz 1 nie wystąpił

    rejestr = conn.execute(
        "SELECT rok, ubezpieczony_id FROM informacja_pit11_wydana ORDER BY ubezpieczony_id"
    ).fetchall()
    assert sorted(rejestr) == sorted([(2026, id_pracownika), (2026, id_zlecenia)])
    zapis = " ".join(str(v) for w in rejestr for v in w)
    assert PESEL_PRACOWNIK not in zapis and PESEL_ZLECENIUSZ not in zapis


def test_wplata_pracodawcy_ppk_w_przychodzie_pit11(tmp_path, conn, kontekst):
    """Wpłata pracodawcy PPK 1,5% × 6000 = 90,00 zł (art. 26 ust. 1 ustawy o PPK) jest przychodem
    pracownika (art. 12 ust. 1 ustawy o PIT): wiersz 1 ma przychód 6000 + 90 = 6090,00 zł i KUP 250 zł
    (art. 22 ust. 2 pkt 1). Podstawa zaliczki to 6090 − 822,60 − 250 = 5017,40 → 5017; 12% = 602,04
    − 300 = 302,04 → 302 zł (art. 27 ust. 1 PIT). Wpłata uczestnika 120,00 zł nie jest przychodem."""
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, pit2=True, ppk="uczestniczy")
    lista = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10", numer="11/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="6000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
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
    wyniki = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=tmp_path / "pit11")
    xml = wyniki[0].sciezka.read_bytes()
    assert _wartosc(xml, "P_29") == "6090.00"
    assert _wartosc(xml, "P_30") == "250.00"
    assert _wartosc(xml, "P_31") == "5840.00"
    assert _wartosc(xml, "P_33") == "302"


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
