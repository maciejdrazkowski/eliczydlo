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
from eliczydlo.place import lista as place_lista
from eliczydlo.place import pit11 as place_pit11
from eliczydlo.place import zasilek_zus as place_zasilek_zus
from eliczydlo.podatki import pit11 as podatki_pit11
from eliczydlo.podatki import pit8ar
from eliczydlo.podatki import urzedy
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, oznacz_podmiot
from tests.test_place_lista import PESEL_PRACOWNIK, PESEL_STUDENTKA, PESEL_ZLECENIUSZ, _lista, _stopa, _umowa

NS = "{" + podatki_pit11.NS + "}"
KATALOG_XSD = Path(eliczydlo.__file__).resolve().parent / "core" / "schematy_xsd"

#: Dzień po końcu roku 2026: za rok, który trwa, PIT-11 wychodzi tylko na wniosek.
_PO_ROKU = date(2027, 1, 15)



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
        "platnik": podatki_pit11.PlatnikNiefizyczny(nip=NIP_TESTOWY, pelna_nazwa="Testowa Spółka"),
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


def test_przychod_zwolniony_z_pkt_152_154_idzie_do_p_114_i_wskaznika_podstawy():
    """Pkt 152–154 ma własną pozycję P_114 (suma) z P_115 i P_116 (części) oraz wskaźniki podstawy
    P_118 (pkt 152), P_119 (pkt 153), P_120 (pkt 154) z wartością „1”. Bez pkt 148 P_109 się nie wypisuje."""
    zwolnione = podatki_pit11.ZwolnieniePit11(
        razem=Decimal("0"),
        stosunek_pracy=Decimal("0"),
        zlecenie=Decimal("0"),
        razem_152_154=Decimal("4000"),
        stosunek_pracy_152_154=Decimal("3000"),
        zlecenie_152_154=Decimal("1000"),
        podstawy_152_154=frozenset({"powrot_152", "emeryt_154"}),
    )
    xml = podatki_pit11.buduj_xml(_informacja(zwolnione=zwolnione), katalog_xsd=KATALOG_XSD)
    assert _wartosc(xml, "P_109") is None
    assert _wartosc(xml, "P_114") == "4000.00"
    assert _wartosc(xml, "P_115") == "3000.00"
    assert _wartosc(xml, "P_116") == "1000.00"
    assert _wartosc(xml, "P_118") == "1"
    assert _wartosc(xml, "P_119") is None
    assert _wartosc(xml, "P_120") == "1"


def test_nip_platnika_spoza_wzoru_to_odmowa_bez_xml():
    platnik = podatki_pit11.PlatnikNiefizyczny(nip="123", pelna_nazwa="Testowa Spółka")
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_pit11.buduj_xml(_informacja(platnik=platnik), katalog_xsd=KATALOG_XSD)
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
        uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, dzis=_PO_ROKU)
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
    wyniki = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, dzis=_PO_ROKU).wyniki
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

    # Zbiorcze wystawienie pomija osobę z wydaną informacją i nie zapisuje jej drugi raz; odmowa „już wydany”
    # zostaje dla osoby wskazanej po PESEL-u.
    ponownie = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, dzis=_PO_ROKU)
    assert ponownie.wyniki == ()
    assert [w.nazwisko for w in ponownie.pominiete] == ["Testowa"]
    assert _liczba(conn, "SELECT COUNT(*) FROM informacja_pit11_wydana") == 1
    with pytest.raises(NieprawidloweDaneError, match="już wydany") as blad:
        uslugi_place.wystaw_pit11(
            cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, pesel=PESEL_PRACOWNIK, dzis=_PO_ROKU
        )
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
        imie="Jan", nazwisko="Przykladowy", naleznosc_umowy_tekst="3000,00",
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
        cfg, conn, kontekst=kontekst, lista_id=lista_xii, umowa_id=zleceniobiorca, brutto_tekst="3000,00", godziny_tekst="90"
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
    wyniki = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, dzis=_PO_ROKU).wyniki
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


def test_wplata_pracodawcy_ppk_nie_wchodzi_do_pit11_roku_wyplaty(tmp_path, conn, kontekst):
    """Wpłata pracodawcy PPK 1,5% × 6000 = 90,00 zł (art. 26 ust. 1 ustawy o PPK) z listy za listopad, wypłaconej
    10.12.2026, przypada na przekazanie w 2027 r., więc jest przychodem pracownika roku 2027 (art. 12 ust. 1 ustawy
    o PIT). Wiersz 1 PIT-11 za 2026 ma przychód 6000,00 zł i KUP 250 zł (art. 22 ust. 2 pkt 1). Podstawa zaliczki
    6000 − 822,60 − 250 = 4927,40 → 4927; 12% × 4927 = 591,24 − 300 = 291,24 → 291 zł (art. 27 ust. 1 PIT).
    Wpłata uczestnika 120,00 zł nie jest przychodem."""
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
    wyniki = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=tmp_path / "pit11", dzis=_PO_ROKU).wyniki
    xml = wyniki[0].sciezka.read_bytes()
    # Wpłata PPK 90 zł z listy za listopad (wypłata 10.12.2026) przychodzi w miesiącu przekazania, czyli w
    # 2027 (termin z ustawy o PPK), więc nie ma jej w PIT-11 za 2026. Podstawa 6000 − 822,60 − 250 = 4927,40 → 4927,
    # zaliczka 12 % × 4927 − 300 (pomniejszenie PIT-2) = 291,24 → 291 zł.
    assert _wartosc(xml, "P_29") == "6000.00"
    assert _wartosc(xml, "P_30") == "250.00"
    assert _wartosc(xml, "P_31") == "5750.00"
    assert _wartosc(xml, "P_33") == "291"


def test_wplata_ppk_przekazana_w_roku_wchodzi_do_p29_pit11(tmp_path, conn, kontekst):
    """Wpłata PPK pracodawcy przekazana w tym samym roku wchodzi do PIT-11 tego roku jako przychód
    (art. 12 ust. 1 ustawy o PIT, art. 28 ust. 4 ustawy o PPK): przychód przypada na listę miesiąca
    przekazania. Liczby policzone ręcznie, stawki 2026, KUP podstawowe 250 zł miesięcznie, bez PIT-2.
    - lista 09/2026, wypłata 10.10.2026, brutto 6000,00: wpłata pracodawcy 1,5% × 6000 = 90,00 zł.
      Podstawa zaliczki 6000 − 822,60 (9,76% + 1,5% + 2,45%) − 250 = 4927,40 → 4927; zaliczka
      12% × 4927 = 591,24 → 591 zł.
    - przekazanie 05.11.2026: przychód 90,00 zł wchodzi do listy 10/2026 (wypłata 10.11.2026).
    - lista 10/2026, brutto 1000,00: składki 13,71% × 1000 = 137,10. Podstawa 1000 + 90 − 137,10 − 250
      = 702,90 → 703; zaliczka 12% × 703 = 84,36 → 84 zł.
    - wpłata PPK z listy 10/2026 nie ma dnia przekazania, więc przychód przypada na termin z ustawy o PPK
      (15.12.2026, art. 28 ust. 4): 1,5% × 1000 = 15,00 zł wchodzi do listy z wypłatą w grudniu. Bez takiej
      listy program odmawia PIT-11, więc lista 12/2026 jest w scenie (brutto 0, Anna nie pracowała).
      Podstawa 0 + 15 − 250 < 0, zaliczka 0.
    PIT-11 za 2026, wiersz 1: P_29 przychód 6000 + 1000 + 90 + 15 = 7105,00; P_30 KUP 3 × 250 = 750,00
    (KUP idzie też od wpłaty PPK, także bez wynagrodzenia w pozycji); P_31 = 7105 − 750 = 6355,00;
    P_33 zaliczka 591 + 84 + 0 = 675 zł.
    """
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, pit2=False, ppk="uczestniczy")
    wrzesien = _lista(cfg, conn, kontekst, miesiac="2026-09", data_wyplaty="2026-10-10", numer="09/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=wrzesien, umowa_id=umowa, brutto_tekst="6000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=wrzesien)
    uslugi_place.ustaw_przekazanie_ppk_listy(
        cfg, conn, kontekst=kontekst, lista_id=wrzesien, data_tekst="2026-11-05"
    )
    pazdziernik = _lista(cfg, conn, kontekst, miesiac="2026-10", data_wyplaty="2026-11-10", numer="10/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=pazdziernik, umowa_id=umowa, brutto_tekst="1000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=pazdziernik)
    grudzien = _lista(cfg, conn, kontekst, miesiac="2026-12", data_wyplaty="2026-12-10", numer="12/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=grudzien, umowa_id=umowa, brutto_tekst="0"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=grudzien)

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
    wyniki = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=tmp_path / "pit11", dzis=_PO_ROKU).wyniki
    xml = wyniki[0].sciezka.read_bytes()
    assert _wartosc(xml, "P_29") == "7105.00"
    assert _wartosc(xml, "P_30") == "750.00"
    assert _wartosc(xml, "P_31") == "6355.00"
    assert _wartosc(xml, "P_33") == "675"


def test_wplata_ppk_i_przychod_zwolniony_w_tym_samym_roku_pit11(tmp_path, conn, kontekst):
    """Wpłata PPK pracodawcy i przychód zwolniony z art. 21 ust. 1 pkt 148 w jednym roku naraz. Każda
    kolumna pozycji ma tu inną wartość, więc przesunięcie kolumny przy odczycie zmieniłoby wynik.

    Liczby policzone ręcznie, stawki 2026: pracownik w wieku 21 lat (urodzony 15.06.2005, do 26. roku
    życia, art. 21 ust. 1 pkt 148), brutto 90000,00 zł w jednej wypłacie 10.12.2026, KUP podstawowe 250 zł,
    bez PIT-2, PPK uczestniczy.
    - Zwolnienie: limit 85 528 zł rocznie (art. 21 ust. 44), nic wcześniej nie wykorzystano:
      zwolnione 85528,00 zł, opodatkowane 90000 − 85528 = 4472,00 zł.
    - Składki E 9,76% × 90000 = 8784,00; R 1,5% × 90000 = 1350,00; C 2,45% × 90000 = 2205,00;
      razem 12339,00. Zwolnienie nie zmniejsza składek, więc liczą się od całego brutto.
    - Zdrowotna 9% × (90000 − 12339) = 9% × 77661 = 6989,49.
    - Wpłata PPK pracodawcy 1,5% × 90000 = 1350,00: przychód pracownika (art. 12 ust. 1 ustawy o PIT).
      Wpłata uczestnika 2% × 90000 = 1800,00: potrącana z wynagrodzenia po opodatkowaniu.
    - Składki od części opodatkowanej (art. 26 ust. 1 pkt 2 ustawy o PIT, zdanie końcowe: odliczenie
      nie dotyczy składek, których podstawę stanowi przychód zwolniony): 12339 × 4472 / 90000 = 613,11.
    - KUP: pełne 250,00, bo przychód opodatkowany 4472 zł jest wyższy (art. 22 ust. 3b ustawy o PIT).
    - Podstawa zaliczki: 4472 − 613,11 − 250 = 3608,89 → 3609 zł (art. 63 § 1 Ordynacji). Wpłata PPK
      pracodawcy (1350 zł) jest przychodem miesiąca przekazania, czyli 2027.
    - Zaliczka: 12% × 3609 = 433,08 → 433 zł; bez kwoty zmniejszającej, bo PIT-2 nie ma.
    PIT-11, wiersz 1: P_29 przychód 4472,00; P_30 KUP 250,00; P_31 dochód 4222,00;
    P_33 zaliczka 433; P_95 składki od części opodatkowanej 613,11; P_109 zwolnione 85528,00.
    """
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, pesel=PESEL_STUDENTKA, ppk="uczestniczy")
    lista = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10", numer="11/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="90000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    wiersz = conn.execute(
        "SELECT kup, ppk_pracodawcy, ppk_uczestnika, zwolniony_art21, zdrowotna, zaliczka "
        "FROM pozycja_listy_plac"
    ).fetchone()
    assert tuple(Decimal(str(v)) for v in wiersz) == (
        Decimal("250.00"), Decimal("1350.00"), Decimal("1800.00"),
        Decimal("85528"), Decimal("6989.49"), Decimal("433"),
    )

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
        pesel=PESEL_STUDENTKA,
        miejscowosc="Warszawa",
        kod_pocztowy="00-950",
        kod_urzedu=kod,
        ulica="Testowa",
        nr_domu="1",
    )
    wyniki = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=tmp_path / "pit11", dzis=_PO_ROKU).wyniki
    xml = wyniki[0].sciezka.read_bytes()
    # Wpłata PPK 1350 zł z tej listy przychodzi w 2027 (miesiąc przekazania), więc P_29 to tylko
    # przychód opodatkowany 90000 − 85528 = 4472 zł; zaliczka 12 % × (4472 − 250 − składki) → 433 zł.
    assert _wartosc(xml, "P_29") == "4472.00"
    assert _wartosc(xml, "P_30") == "250.00"
    assert _wartosc(xml, "P_31") == "4222.00"
    assert _wartosc(xml, "P_33") == "433"
    assert _wartosc(xml, "P_95") == "613.11"
    assert _wartosc(xml, "P_109") == "85528.00"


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


# --- zasiłki płatnika w PIT-11 (wiersze 12 i 15) i JDG jako płatnik -------------------
#
# Liczby z przepisów: wynagrodzenie 60 000 zł w wierszu 1 (przychód brutto, bez zasiłku);
# zasiłek chorobowy 313 albo opiekuńczy 312 to przychód z innych źródeł (art. 20 ust. 1 i 2
# ustawy o PIT), więc idzie do wiersza 15 jako P_90 (przychód) i P_92 (dochód, bez KUP).
# Zasiłek macierzyński 311 idzie do wiersza 12 (P_81, P_82). Zaliczka od obu źródeł
# płatnik wykazuje raz, w wierszu wynagrodzenia (uwaga przy wierszu 1 w XSD), więc P_94 i P_83 to 0.


def _cfg_jdg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa JDG", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "podatnik": {
                "imie": "Anna",
                "nazwisko": "Testowa",
                "data_urodzenia": date(1980, 5, 5),
            },
            "sciezki": {
                "eksport": "eksport",
                "biezace": "biezace",
                "xsd": str(KATALOG_XSD),
            },
        },
    )


def _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, *, kod: str, kwota: str = "3000") -> None:
    """Umowa o pracę, zasiłek `kod` za 11.2026 (wpisany jak z ZUS-owej kartoteki) i lista z
    wynagrodzeniem 60 000 zł. Zasiłek musi istnieć przed pozycją: lista bierze go przy zapisie."""
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, pit2=True)
    place_zasilek_zus.wstaw(
        conn,
        umowa_id=umowa,
        miesiac_naleznosci="2026-11",
        kod_swiadczenia=kod,
        okres_od=date(2026, 11, 1),
        okres_do=date(2026, 11, 30),
        liczba_dni=30,
        kwota=Decimal(kwota),
        pobiera_wynagrodzenie=False,
        rodzaj_opieki=None,
        wariant_wniosku="standard" if kod in ("311", "319") else None,
        dziecko_do_2_lat=None,
        wniosek_30a_data=None,
        data_porodu=None,
        pobiera_zasilek_dla_bezrobotnych=None,
        kwota_zasilku_bezrobotnego=None,
        przyczyna_100="brak" if kod == "313" else None,
        dni_czesci_drugiego_rodzica=None,
        wymiar_pracy=None,
        nie_wykorzystano_urlopu_rodzicielskiego=None,
        wyrownanie_do_100=None,
        wyrownanie_macierzynskiego=None,
        podstawa_wymiaru=None,
    )
    lista = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="60000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)


def _adres_pracownika(cfg, conn, kontekst, pesel: str = PESEL_PRACOWNIK) -> None:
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
        pesel=pesel,
        miejscowosc="Warszawa",
        kod_pocztowy="00-950",
        kod_urzedu=kod,
        ulica="Testowa",
        nr_domu="1",
    )


def _xml_pracownika(tmp_path, conn, kontekst, cfg) -> bytes:
    _adres_pracownika(cfg, conn, kontekst)
    wyniki = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=tmp_path / "pit11", dzis=_PO_ROKU).wyniki
    assert len(wyniki) == 1
    return wyniki[0].sciezka.read_bytes()


def test_zasilek_chorobowy_313_idzie_do_wiersza_15_a_wynagrodzenie_do_wiersza_1(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
    zaliczka = conn.execute("SELECT zaliczka FROM pozycja_listy_plac").fetchone()[0]
    xml = _xml_pracownika(tmp_path, conn, kontekst, cfg)
    assert _wartosc(xml, "P_29") == "60000.00"
    assert _wartosc(xml, "P_33") == str(int(Decimal(zaliczka)))  # zaliczka łączna w wierszu 1
    assert _wartosc(xml, "P_90") == "3000.00"
    assert _wartosc(xml, "P_92") == "3000.00"
    assert _wartosc(xml, "P_91") is None  # zasiłek bez KUP
    assert _wartosc(xml, "P_94") == "0"
    assert _wartosc(xml, "P_81") is None  # wiersz 12 nie wystąpił


def test_zasilek_macierzynski_311_idzie_do_wiersza_12_nie_15(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="311")
    xml = _xml_pracownika(tmp_path, conn, kontekst, cfg)
    assert _wartosc(xml, "P_81") == "3000.00"
    assert _wartosc(xml, "P_82") == "3000.00"
    assert _wartosc(xml, "P_83") == "0"
    assert _wartosc(xml, "P_90") is None  # wiersz 15 nie wystąpił
    assert _wartosc(xml, "P_29") == "60000.00"


def _mloda_zasilek_311_bez_wynagrodzenia(cfg, conn, kontekst, *, brutto: str = "0,00", kwota: str = "3000") -> None:
    """Pracownica poniżej 26 lat (PESEL z 2005 r.), zasiłek 311 za 11.2026 na `kwota` wpisany przed listą, lista z brutto
    `brutto`. Domyślnie brutto 0,00: zwolnienie z pkt 148 idzie w całości na zasiłek, bo wynagrodzenia nie ma (art. 21 ust. 1 pkt 148 lit. e)."""
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, pesel=PESEL_STUDENTKA, pit2=True)
    place_zasilek_zus.wstaw(
        conn,
        umowa_id=umowa,
        miesiac_naleznosci="2026-11",
        kod_swiadczenia="311",
        okres_od=date(2026, 11, 1),
        okres_do=date(2026, 11, 30),
        liczba_dni=30,
        kwota=Decimal(kwota),
        pobiera_wynagrodzenie=False,
        rodzaj_opieki=None,
        wariant_wniosku="standard",
        dziecko_do_2_lat=None,
        wniosek_30a_data=None,
        data_porodu=None,
        pobiera_zasilek_dla_bezrobotnych=None,
        kwota_zasilku_bezrobotnego=None,
        przyczyna_100=None,
        dni_czesci_drugiego_rodzica=None,
        wymiar_pracy=None,
        nie_wykorzystano_urlopu_rodzicielskiego=None,
        wyrownanie_do_100=None,
        wyrownanie_macierzynskiego=None,
        podstawa_wymiaru=None,
    )
    lista = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst=brutto
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)


def test_zasilek_311_mlodej_bez_wynagrodzenia_zwolniony_idzie_do_p_113_nie_do_wiersza_12(tmp_path, conn, kontekst):
    # W-K3 C051#5: pracownica do 26 lat, brutto 0, zasiłek 311 3000: plik powstaje, P_109 = P_113 = 3000,00,
    # wiersz 1 nie jest ujemny (P_29 = 0), a wiersz 12 nie wykazuje 3000,00 jako opodatkowanego (P_81 = 0).
    cfg = _cfg(tmp_path)
    _mloda_zasilek_311_bez_wynagrodzenia(cfg, conn, kontekst)
    _adres_pracownika(cfg, conn, kontekst, pesel=PESEL_STUDENTKA)
    wyniki = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=tmp_path / "pit11", dzis=_PO_ROKU).wyniki
    assert len(wyniki) == 1
    xml = wyniki[0].sciezka.read_bytes()
    assert _wartosc(xml, "P_109") == "3000.00"
    assert _wartosc(xml, "P_113") == "3000.00"
    assert _wartosc(xml, "P_110") is None
    assert Decimal(_wartosc(xml, "P_29") or "0") == 0
    assert Decimal(_wartosc(xml, "P_81") or "0") == 0


def test_pozycja_bez_podzialu_zasilku_odmawia_pit11_zamiast_zera(tmp_path, conn, kontekst):
    # Wpis sprzed 0267 ze zwolnieniem i zasiłkiem 311 ma NULL w części zasiłkowej (brak podziału). PIT-11 nie
    # wpisuje wtedy zera jako faktu: odmawia, a plik nie powstaje.
    cfg = _cfg(tmp_path)
    _mloda_zasilek_311_bez_wynagrodzenia(cfg, conn, kontekst)
    _adres_pracownika(cfg, conn, kontekst, pesel=PESEL_STUDENTKA)
    conn.execute("UPDATE pozycja_listy_plac SET zwolniony_zasilek_148 = NULL, zwolniony_zasilek_152_154 = NULL")
    with pytest.raises(NieprawidloweDaneError, match="podziału") as blad:
        uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=tmp_path / "pit11", dzis=_PO_ROKU)
    assert blad.value.kod == "place.pit11"
    # Komunikat wymienia pozycję, żeby było wiadomo, którą listę sprawdzić.
    assert "lista za 2026-" in str(blad.value) and "(pozycja nr" in str(blad.value)
    assert not any((tmp_path / "pit11").glob("*.xml"))


def test_zwolnienie_zasilku_w_xml_p_113_i_p_117_poza_pracowymi():
    zwolnione = podatki_pit11.ZwolnieniePit11(
        razem=Decimal("3000"),
        stosunek_pracy=Decimal("0"),
        zlecenie=Decimal("0"),
        razem_152_154=Decimal("1000"),
        stosunek_pracy_152_154=Decimal("0"),
        zlecenie_152_154=Decimal("0"),
        zasilek_148=Decimal("3000"),
        zasilek_152_154=Decimal("1000"),
        podstawy_152_154=frozenset({"powrot_152"}),
    )
    xml = podatki_pit11.buduj_xml(_informacja(zwolnione=zwolnione), katalog_xsd=KATALOG_XSD)
    assert _wartosc(xml, "P_109") == "3000.00"
    assert _wartosc(xml, "P_113") == "3000.00"
    assert _wartosc(xml, "P_110") is None
    assert _wartosc(xml, "P_114") == "1000.00"
    assert _wartosc(xml, "P_117") == "1000.00"
    assert _wartosc(xml, "P_115") is None


def test_jdg_platnik_idzie_jako_osoba_fizyczna_z_nip(tmp_path, conn, kontekst):
    cfg = _cfg_jdg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
    xml = _xml_pracownika(tmp_path, conn, kontekst, cfg)
    korzen = etree.fromstring(xml)
    platnik = korzen.find(f"{NS}Podmiot1")
    assert platnik.find(f"{NS}OsobaNiefizyczna") is None
    osoba = platnik.find(f"{NS}OsobaFizyczna")
    etd = "{" + podatki_pit11.NS_ETD + "}"
    assert osoba.find(f"{etd}NIP").text == NIP_TESTOWY
    assert osoba.find(f"{etd}ImiePierwsze").text == "Anna"
    assert osoba.find(f"{etd}Nazwisko").text == "Testowa"
    assert osoba.find(f"{etd}DataUrodzenia").text == "1980-05-05"


def test_zasilek_dopisany_po_zatwierdzeniu_rozjezdza_liste_i_to_odmowa(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
    umowa = conn.execute("SELECT umowa_placowa_id FROM pozycja_listy_plac").fetchone()[0]
    place_zasilek_zus.wstaw(
        conn,
        umowa_id=umowa,
        miesiac_naleznosci="2026-11",
        kod_swiadczenia="312",
        okres_od=date(2026, 11, 1),
        okres_do=date(2026, 11, 3),
        liczba_dni=3,
        kwota=Decimal("100"),
        pobiera_wynagrodzenie=False,
        rodzaj_opieki="dziecko_do_8",
        wariant_wniosku=None,
        dziecko_do_2_lat=None,
        wniosek_30a_data=None,
        data_porodu=None,
        pobiera_zasilek_dla_bezrobotnych=None,
        kwota_zasilku_bezrobotnego=None,
        przyczyna_100=None,
        dni_czesci_drugiego_rodzica=None,
        wymiar_pracy=None,
        nie_wykorzystano_urlopu_rodzicielskiego=None,
        wyrownanie_do_100=None,
        wyrownanie_macierzynskiego=None,
        podstawa_wymiaru=None,
    )
    _adres_pracownika(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=tmp_path / "pit11", dzis=_PO_ROKU)
    assert blad.value.kod == "place.pit11"
    assert not any((tmp_path / "pit11").glob("*.xml"))


def test_terminy_pit11_za_2026_urzad_i_podatnik_po_przesunieciu(tmp_path, conn, kontekst):
    # 31.01.2027 to niedziela (urząd 1.02.2027), 28.02.2027 to niedziela (podatnik 1.03.2027).
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
    terminy = skrzynka.terminy_podmiotu(cfg, conn, date(2026, 12, 9))
    pit11 = sorted((t for t in terminy if t.opis.startswith("PIT-11 za 2026")), key=lambda t: t.data)
    assert [(t.data, t.data_ustawowa) for t in pit11] == [
        (date(2027, 2, 1), date(2027, 1, 31)),
        (date(2027, 3, 1), date(2027, 2, 28)),
    ]


def test_terminy_informacji_i_wniosku_bez_zatwierdzonej_wyplaty_nie_ma_pit11(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    terminy = skrzynka.terminy_podmiotu(cfg, conn, date(2026, 12, 9))
    assert not [t for t in terminy if "PIT-11" in t.opis]
    assert terminarz_model.pit11_roczny([]) == []


def test_terminy_pit8ar_i_pit8c_za_2026_z_art_42a_i_42g():
    # PIT-8AR: art. 42 ust. 1a, do końca stycznia. PIT-8C: art. 42a ust. 1 w zw. z art. 42g ust. 1:
    # urząd do końca stycznia, podatnik do końca lutego.
    pit8ar = terminarz_model.najblizsze(
        date(2027, 1, 1), reguly_cykliczne=(), terminy_jednorazowe=terminarz_model.pit8ar_roczny([2026])
    )
    assert [(t.data, t.data_ustawowa) for t in pit8ar] == [(date(2027, 2, 1), date(2027, 1, 31))]
    pit8c = terminarz_model.najblizsze(
        date(2027, 1, 1), reguly_cykliczne=(), terminy_jednorazowe=terminarz_model.pit8c_roczny([2026])
    )
    assert [(t.data, t.data_ustawowa) for t in pit8c] == [
        (date(2027, 2, 1), date(2027, 1, 31)),
        (date(2027, 3, 1), date(2027, 2, 28)),
    ]


def test_pit11_po_wniosku_wypada_w_14_dni_od_zlozenia():
    # Wniosek z 3.03.2027 (środa): 14 dni to 17.03.2027, dzień roboczy, bez przesunięcia.
    termin = terminarz_model.najblizsze(
        date(2027, 3, 1), reguly_cykliczne=(), terminy_jednorazowe=[terminarz_model.pit11_na_wniosek(date(2027, 3, 3))]
    )
    assert [(t.data, t.data_ustawowa) for t in termin] == [(date(2027, 3, 17), date(2027, 3, 17))]
    assert "03.03.2027" in termin[0].opis


def test_wiersz_pit8ar_zaokragla_podatek_do_zlotych():
    # 126,32 zł × 19 % = 24,0008 zł → 24 zł (art. 63 § 1 OP). Połówka w górę: 2,5 × 20 % = 0,5 → 1.
    assert pit8ar.wiersz_pit8ar(Decimal("126.32"), Decimal("0.19")).podatek == Decimal("24")
    assert pit8ar.wiersz_pit8ar(Decimal("2.5"), Decimal("0.2")).podatek == Decimal("1")


def test_wiersz_pit8ar_ujemny_przychod_i_stawka_spoza_zakresu_to_odmowa():
    with pytest.raises(NieprawidloweDaneError) as ujemny:
        pit8ar.wiersz_pit8ar(Decimal("-1"), Decimal("0.19"))
    assert ujemny.value.kod == "pit8ar.przychod"
    with pytest.raises(NieprawidloweDaneError) as stawka:
        pit8ar.wiersz_pit8ar(Decimal("10"), Decimal("19"))
    assert stawka.value.kod == "pit8ar.stawka"


def test_pit11_pomija_zlecenie_ryczaltowe_bo_idzie_do_pit8ar(tmp_path, conn, kontekst):
    # Art. 30 ust. 1 pkt 5a i ust. 8 PIT: zlecenie 200 zł (na progu, osoba bez etatu) idzie ryczałtem 12 % do PIT-8AR,
    # więc PIT-11 go nie wykazuje. Zlecenie 3000 zł tej samej osoby idzie skalą i zostaje w PIT-11 jako jedyna pozycja.
    # Zlecenie wymaga godzin (art. 8a ust. 1 ustawy o minimalnym wynagrodzeniu): 4 godziny daje 50 zł za godzinę,
    # 40 godzin daje 75 zł za godzinę, oba powyżej minimalnej stawki 31,40 zł na 2026 r.
    cfg = _cfg(tmp_path)
    # Dwa zlecenia, każde z własną kwotą należności i rozłącznym okresem: próg liczy się z umowy, nie z raty.
    umowa_ryczalt = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", kup="procent20",
        od="2026-01-01", do="2026-10-31", naleznosc_umowy_tekst="200,00",
    )
    umowa_skala = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", kup="procent20",
        od="2026-11-01", do=None, naleznosc_umowy_tekst="3000,00",
    )
    _stopa(cfg, conn, kontekst)
    lista_ryczalt = _lista(cfg, conn, kontekst, miesiac="2026-10", data_wyplaty="2026-11-10", numer="10/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_ryczalt, umowa_id=umowa_ryczalt, brutto_tekst="200",
        godziny_tekst="4",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_ryczalt)
    lista_skala = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10", numer="11/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_skala, umowa_id=umowa_skala, brutto_tekst="3000",
        godziny_tekst="40",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_skala)
    wiersze = place_pit11.pozycje_zatwierdzone_roku(conn, 2026)
    assert [w.brutto for w in wiersze] == [Decimal("3000")]


def _liczba(conn, zapytanie: str) -> int:
    return conn.execute(zapytanie).fetchone()[0]


def test_wniosek_pit11_zapisuje_date_i_termin_14_dni_w_skrzynce(tmp_path, conn, kontekst):
    # Art. 39 ust. 2 ustawy o PIT: wniosek z 20.11.2026 za 2026 daje informację w 14 dni, czyli do 04.12.2026.
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
    termin = uslugi_place.zapisz_wniosek_pit11(
        conn, kontekst=kontekst, rok=2026, pesel=PESEL_PRACOWNIK, data_wniosku=date(2026, 11, 20)
    )
    assert termin == date(2026, 12, 4)
    terminy = skrzynka.terminy_podmiotu(cfg, conn, date(2026, 11, 21))
    na_wniosek = [t for t in terminy if t.opis.startswith("PIT-11 po wniosku z 20.11.2026")]
    assert [(t.data, t.data_ustawowa) for t in na_wniosek] == [(date(2026, 12, 4), date(2026, 12, 4))]


def test_wniosek_pit11_po_koncu_roku_liczy_14_dni_od_wniosku(tmp_path, conn, kontekst):
    # Art. 39 ust. 2 wiąże 14 dni z datą złożenia wniosku, a nie z rokiem. Wniosek z 8.01.2027 za 2026 daje 22.01.2027.
    # Terminy z art. 42g ust. 1 (31.01 i koniec lutego) są osobno w skrzynce, nie w tej funkcji.
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
    termin = uslugi_place.zapisz_wniosek_pit11(
        conn, kontekst=kontekst, rok=2026, pesel=PESEL_PRACOWNIK,
        data_wniosku=date(2027, 1, 8), dzisiaj=date(2027, 1, 10),
    )
    assert termin == date(2027, 1, 22)
    assert _liczba(conn, "SELECT COUNT(*) FROM wniosek_pit11") == 1


def test_wniosek_pit11_z_przyszlosci_to_odmowa(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zapisz_wniosek_pit11(
            conn, kontekst=kontekst, rok=2026, pesel=PESEL_PRACOWNIK,
            data_wniosku=date(2026, 12, 23), dzisiaj=date(2026, 12, 22),
        )
    assert blad.value.kod == "place.pit11_data"
    assert _liczba(conn, "SELECT COUNT(*) FROM wniosek_pit11") == 0


def test_wniosek_pit11_bez_wyplaty_w_roku_i_nieznana_osoba_to_odmowa(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
    with pytest.raises(NieprawidloweDaneError) as bez_wyplaty:
        uslugi_place.zapisz_wniosek_pit11(
            conn, kontekst=kontekst, rok=2025, pesel=PESEL_PRACOWNIK, data_wniosku=date(2027, 3, 3)
        )
    assert bez_wyplaty.value.kod == "place.pit11"
    with pytest.raises(NieprawidloweDaneError) as nieznana:
        uslugi_place.zapisz_wniosek_pit11(
            conn, kontekst=kontekst, rok=2026, pesel=PESEL_ZLECENIUSZ, data_wniosku=date(2027, 3, 3)
        )
    assert nieznana.value.kod == "place.osoba"
    assert _liczba(conn, "SELECT COUNT(*) FROM wniosek_pit11") == 0


def test_drugi_wniosek_za_ten_sam_rok_to_odmowa(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
    uslugi_place.zapisz_wniosek_pit11(
        conn, kontekst=kontekst, rok=2026, pesel=PESEL_PRACOWNIK, data_wniosku=date(2026, 11, 20)
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zapisz_wniosek_pit11(
            conn, kontekst=kontekst, rok=2026, pesel=PESEL_PRACOWNIK, data_wniosku=date(2026, 11, 25)
        )
    assert blad.value.kod == "place.pit11"
    assert _liczba(conn, "SELECT COUNT(*) FROM wniosek_pit11") == 1


def test_wydana_informacja_gasi_termin_wniosku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
    uslugi_place.zapisz_wniosek_pit11(
        conn, kontekst=kontekst, rok=2026, pesel=PESEL_PRACOWNIK, data_wniosku=date(2026, 11, 20)
    )
    _adres_pracownika(cfg, conn, kontekst)
    uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=tmp_path / "pit11", dzis=_PO_ROKU)
    terminy = skrzynka.terminy_podmiotu(cfg, conn, date(2026, 11, 21))
    assert not [t for t in terminy if "PIT-11 po wniosku" in t.opis]


def test_pit4r_przy_zaprzestaniu_wypada_w_dniu_zaprzestania():
    # Art. 38 ust. 1b: zaprzestanie 15.01.2027 (piątek) to termin 15.01.2027 za 2026, bez przesunięcia.
    termin, opis = terminarz_model.pit4r_przy_zaprzestaniu(2026, date(2027, 1, 15))
    assert termin == date(2027, 1, 15)
    assert "art. 38 ust. 1b" in opis
    # Zaprzestanie w sobotę (12.12.2026) też wypada tego dnia: termin to dzień zaprzestania.
    assert terminarz_model.pit4r_przy_zaprzestaniu(2026, date(2026, 12, 12))[0] == date(2026, 12, 12)


def test_pit4r_przy_zaprzestaniu_spoza_okna_to_odmowa():
    # Po 31 stycznia roku następnego obowiązuje zwykły termin z pit4r_roczny, nie ten tryb.
    with pytest.raises(NieprawidloweDaneError) as po_terminie:
        terminarz_model.pit4r_przy_zaprzestaniu(2026, date(2027, 2, 1))
    assert po_terminie.value.kod == "terminarz.pit4r_zaprzestanie"
    with pytest.raises(NieprawidloweDaneError):
        terminarz_model.pit4r_przy_zaprzestaniu(2026, date(2025, 12, 31))


def test_pit11_w_trakcie_roku_tylko_na_wniosek(tmp_path, conn, kontekst):
    """Rok 2026 trwa 22.12.2026: bez wniosku odmowa bez pliku, po wniosku informacja wychodzi (art. 39 ust. 2 PIT)."""
    cfg = _cfg(tmp_path)
    _zatwierdzona_lista_pracownika(cfg, conn, kontekst)
    _adres_pracownika(cfg, conn, kontekst)
    katalog, dzis = tmp_path / "pit11", date(2026, 12, 22)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, dzis=dzis)
    assert blad.value.kod == "place.pit11_rok_trwa"
    assert not list(tmp_path.rglob("*.xml"))

    uslugi_place.zapisz_wniosek_pit11(
        conn, kontekst=kontekst, rok=2026, pesel=PESEL_PRACOWNIK, data_wniosku=date(2026, 12, 20)
    )
    assert len(uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, dzis=dzis).wyniki) == 1


def test_korekta_pit11_po_zmianie_adresu_ma_osobny_plik(tmp_path, conn, kontekst):
    """Korekta bez zmiany danych to odmowa. Po zmianie miejscowości powstaje drugi plik z celem złożenia 2,
    pierwszy zostaje, a do pobrania idzie korekta."""
    cfg = _cfg(tmp_path)
    _zatwierdzona_lista_pracownika(cfg, conn, kontekst)
    _adres_pracownika(cfg, conn, kontekst)
    katalog = tmp_path / "pit11"
    dane = dict(kontekst=kontekst, rok=2026, katalog=katalog, pesel=PESEL_PRACOWNIK, dzis=_PO_ROKU)
    with pytest.raises(NieprawidloweDaneError, match="nie był wystawiony"):
        uslugi_place.wystaw_pit11(cfg, conn, korekta=True, **dane)
    pierwszy = uslugi_place.wystaw_pit11(cfg, conn, **dane).wyniki[0]
    bajty = pierwszy.sciezka.read_bytes()
    with pytest.raises(NieprawidloweDaneError, match="nie zmieniły się"):
        uslugi_place.wystaw_pit11(cfg, conn, korekta=True, **dane)

    conn.execute("UPDATE ubezpieczony SET adres_miejscowosc = 'Kraków'")
    conn.commit()
    korekta = uslugi_place.wystaw_pit11(cfg, conn, korekta=True, **dane).wyniki[0]

    assert korekta.sciezka.name == pierwszy.sciezka.name.replace(".xml", "_korekta1.xml")
    assert _wartosc(korekta.sciezka.read_bytes(), "CelZlozenia") == "2"
    assert pierwszy.sciezka.read_bytes() == bajty and _wartosc(bajty, "CelZlozenia") == "1"
    assert conn.execute("SELECT numer, sha256 FROM korekta_pit11_wydana").fetchall() == [(1, korekta.sha256)]
    osoba = conn.execute("SELECT ubezpieczony_id FROM informacja_pit11_wydana").fetchone()[0]
    assert uslugi_place.plik_pit11(conn, rok=2026, ubezpieczony_id=osoba, katalog=katalog) == korekta.sciezka
    korekta.sciezka.write_bytes(b"zmieniony")
    with pytest.raises(NieprawidloweDaneError, match="zmienił"):
        uslugi_place.plik_pit11(conn, rok=2026, ubezpieczony_id=osoba, katalog=katalog)


def test_druga_lista_za_miesiac_nie_wyplaca_zasilku_drugi_raz(tmp_path, conn, kontekst):
    """Zasiłek 3000 zł za 11.2026 niesie pierwsza lista. Druga lista za ten miesiąc ma zasiłek 0, a PIT-11
    wykazuje 3000 zł raz."""
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313")
    umowa = conn.execute("SELECT id FROM umowa_placowa").fetchone()[0]
    druga = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-18")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=druga, umowa_id=umowa, brutto_tekst="1000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=druga)

    zasilki = conn.execute("SELECT zasilek_platnika FROM pozycja_listy_plac ORDER BY id").fetchall()
    assert [Decimal(z[0]) for z in zasilki] == [Decimal("3000"), Decimal("0")]
    xml = _xml_pracownika(tmp_path, conn, kontekst, cfg)
    assert _wartosc(xml, "P_90") == "3000.00"
    assert _wartosc(xml, "P_29") == "61000.00"


def test_podstawa_zasilku_bierze_umowe_przed_obecna_bez_przerwy(tmp_path, conn, kontekst):
    """Umowa do piątku 30.10.2026 i nowa od poniedziałku 2.11.2026 to jedno ubezpieczenie. Umowa, która
    skończyła się 31.08.2026, ma przerwę i do podstawy nie wchodzi."""
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    nowa = _umowa(cfg, conn, kontekst, pit2=True)
    conn.execute("UPDATE umowa_placowa SET obowiazuje_od = '2026-11-02' WHERE id = ?", (nowa,))
    kolumny = [k[1] for k in conn.execute("PRAGMA table_info(umowa_placowa)") if k[1] != "id"]
    spis = ", ".join(kolumny)
    for od, do in (("2026-09-15", "2026-10-30"), ("2026-06-01", "2026-08-31")):
        wartosci = ", ".join({"obowiazuje_od": f"'{od}'", "obowiazuje_do": f"'{do}'"}.get(k, k) for k in kolumny)
        conn.execute(f"INSERT INTO umowa_placowa ({spis}) SELECT {wartosci} FROM umowa_placowa WHERE id = ?", (nowa,))
    zakresy = dict(conn.execute("SELECT id, obowiazuje_od FROM umowa_placowa").fetchall())

    lancuch = uslugi_place._umowy_bez_przerwy(conn, nowa)

    assert sorted(zakresy[i] for i in lancuch) == ["2026-09-15", "2026-11-02"]


def test_robocza_lista_roku_odmawia_pit11_zamiast_pominac_wyplate(tmp_path, conn, kontekst):
    # Lista za 12.2026 z wypłatą 31.12.2026 jest robocza. PIT-11 bez niej powstałby jako wydany, a po
    # zatwierdzeniu listy nie dałoby się go wystawić ponownie. Odmowa: bez pliku i bez wpisu w rejestrze.
    cfg = _cfg(tmp_path)
    _zatwierdzona_lista_pracownika(cfg, conn, kontekst)
    _lista(cfg, conn, kontekst, miesiac="2026-12", data_wyplaty="2026-12-31", numer="12/2026")
    _adres_pracownika(cfg, conn, kontekst)
    katalog = tmp_path / "pit11"
    with pytest.raises(NieprawidloweDaneError, match="jest robocza") as blad:
        uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, dzis=_PO_ROKU)
    assert blad.value.kod == "place.pit11"
    assert not katalog.exists()
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit11_wydana").fetchone()[0] == 0


def test_zasilek_311_mlodej_z_pensja_zwolniona_odejmuje_sie_od_wiersza_12(tmp_path, conn, kontekst):
    # Pracownica do 26 lat (PESEL z 2005 r.), pensja 60 000,00 i zasiłek 311 4 000,00, oba w limicie rocznym
    # 85 528 zł (art. 21 ust. 44). Ręcznie: pensja zwolniona 60 000 (w limicie zostaje 25 528), zasiłek zwolniony
    # 4 000 z tego, co zostało. Wiersz 1 = 60 000 − 60 000 = 0, wiersz 12 = 4 000 − 4 000 = 0, P_109 = 64 000,
    # P_110 = 60 000 (stosunek pracy), P_113 = 4 000 (zasiłek). Zwolniony zasiłek nie zostaje przychodem wiersza 12.
    cfg = _cfg(tmp_path)
    _mloda_zasilek_311_bez_wynagrodzenia(cfg, conn, kontekst, brutto="60000,00", kwota="4000")
    _adres_pracownika(cfg, conn, kontekst, pesel=PESEL_STUDENTKA)
    wyniki = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=tmp_path / "pit11", dzis=_PO_ROKU).wyniki
    assert len(wyniki) == 1
    xml = wyniki[0].sciezka.read_bytes()
    assert _wartosc(xml, "P_109") == "64000.00"
    assert _wartosc(xml, "P_110") == "60000.00"
    assert _wartosc(xml, "P_113") == "4000.00"
    assert _wartosc(xml, "P_114") is None
    assert Decimal(_wartosc(xml, "P_29") or "0") == 0
    assert Decimal(_wartosc(xml, "P_81") or "0") == 0


def test_wydruk_pokazuje_zasilek_platnika_w_wierszu_i_w_sumie(tmp_path, conn, kontekst):
    """C179#14: zasiłek płatnika 800 zł za 11.2026 na pozycji umowy o pracę idzie na wydruk listy: wiersz
    „zasiłek płatnika 800,00” i ta sama kwota w SUMIE. Przed poprawką wydruk tego składnika nie niósł."""
    cfg = _cfg(tmp_path)
    _wyplata_60000_z_zasilkiem(cfg, conn, kontekst, kod="313", kwota="800")
    lista = conn.execute("SELECT id FROM lista_plac").fetchone()[0]
    wydruk = uslugi_place.wydruk_listy_plac(cfg, conn, lista)
    assert "\n  zasiłek płatnika 800,00\n" in wydruk
    assert ", zasiłek płatnika 800,00" in wydruk.split("SUMA")[1]


def test_zbiorcze_wystawienie_pomija_wydana_informacje_i_wymienia_ja(tmp_path, conn, kontekst):
    """C179#13: informacja za 2026 wydana jednej osobie (np. na wniosek w roku) nie blokuje zbiorczego wystawienia
    reszty. Zbiorcze wystawienie wystawia PIT-11 drugiej osobie, a pierwsza (Testowa) wraca w wyniku jako pominięta.
    Odmowa zostaje dla osoby wskazanej po PESEL-u. Przed poprawką zbiorcze wystawienie odmawiało całej partii."""
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    pesel_drugi = "85020212343"  # 1985-02-02, poprawna suma kontrolna
    anna = _umowa(cfg, conn, kontekst)
    jan = _umowa(cfg, conn, kontekst, imie="Jan", nazwisko="Drugi", pesel=pesel_drugi)
    lista = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10")
    for umowa in (anna, jan):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="6000,00"
        )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    _adres_pracownika(cfg, conn, kontekst)
    _adres_pracownika(cfg, conn, kontekst, pesel=pesel_drugi)
    katalog = tmp_path / "pit11"
    uslugi_place.wystaw_pit11(
        cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, pesel=PESEL_PRACOWNIK, dzis=_PO_ROKU
    )

    zbiorcze = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, dzis=_PO_ROKU)

    assert len(zbiorcze.wyniki) == 1
    assert [w.nazwisko for w in zbiorcze.pominiete] == ["Testowa"]
    assert _liczba(conn, "SELECT COUNT(*) FROM informacja_pit11_wydana") == 2
    with pytest.raises(NieprawidloweDaneError, match="już wydany") as blad:
        uslugi_place.wystaw_pit11(
            cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, pesel=PESEL_PRACOWNIK, dzis=_PO_ROKU
        )
    assert blad.value.kod == "place.pit11"


PESEL_BLOKOWANY = "85020212343"  # 1985-02-02, poprawna suma kontrolna


def zasiej_osobe_blokowana_ppk(cfg, conn, kontekst, *, z_pracownikiem: bool = True) -> None:
    """Rok 2026. Jan Drugi (`PESEL_BLOKOWANY`) uczestniczy w PPK: jego wpłata z listy z wypłatą 30.11 przekazana
    10.12 wchodzi w przychód grudnia, a na liście z wypłatą w grudniu go nie ma, więc PIT-11 za 2026 dla niego
    się blokuje (`place.ppk`). Anna (`PESEL_PRACOWNIK`) ma zwykłą wypłatę na tej samej liście. Bez Anny lista niesie
    tylko Jana, więc nikt nie zostaje do wystawienia."""
    _stopa(cfg, conn, kontekst)
    umowy = [_umowa(cfg, conn, kontekst, imie="Jan", nazwisko="Drugi", pesel=PESEL_BLOKOWANY, ppk="uczestniczy")]
    if z_pracownikiem:
        umowy.insert(0, _umowa(cfg, conn, kontekst))
    lista = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-11-30", numer="11/2026")
    for umowa in umowy:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="6000,00"
        )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    uslugi_place.ustaw_przekazanie_ppk_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista, data_tekst="2026-12-10"
    )
    if z_pracownikiem:
        _adres_pracownika(cfg, conn, kontekst)


def test_zbiorcze_wystawienie_blokuje_tylko_osobe_bez_listy_ppk(tmp_path, conn, kontekst):
    """Przychód PPK bez listy w swoim miesiącu blokuje PIT-11 tylko tej osoby. Anna dostaje informację,
    Jan Drugi wraca w wyniku jako zablokowany z powodem i zamaskowanym PESEL-em."""
    cfg = _cfg(tmp_path)
    zasiej_osobe_blokowana_ppk(cfg, conn, kontekst)
    katalog = tmp_path / "pit11"

    wynik = uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, dzis=_PO_ROKU)

    assert [w.ubezpieczony_id for w in wynik.wyniki] == [kartoteka.znajdz_osobe(conn, PESEL_PRACOWNIK)[0]]
    assert len(list(katalog.glob("*.xml"))) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM informacja_pit11_wydana") == 1
    assert len(wynik.zablokowane) == 1
    zablokowana = wynik.zablokowane[0]
    assert zablokowana.ubezpieczony_id == kartoteka.znajdz_osobe(conn, PESEL_BLOKOWANY)[0]
    assert (zablokowana.imie, zablokowana.nazwisko) == ("Jan", "Drugi")
    assert zablokowana.pesel_zamaskowany == "850202" + "•" * 5
    assert "2026-12" in zablokowana.powod
    assert "dla tej osoby nie powstaje" in zablokowana.powod


def test_zbiorcze_wystawienie_bez_nikogo_do_wystawienia_to_odmowa_z_nazwiskiem(tmp_path, conn, kontekst):
    """Gdy wszystkie osoby z wypłatami są zablokowane, wystawienie nie wychodzi jak sukces z zerem plików.
    Odmowa wymienia osobę, zamaskowany PESEL i powód, a pliku nie ma."""
    cfg = _cfg(tmp_path)
    zasiej_osobe_blokowana_ppk(cfg, conn, kontekst, z_pracownikiem=False)
    katalog = tmp_path / "pit11"

    with pytest.raises(NieprawidloweDaneError, match="żadnej osobie") as blad:
        uslugi_place.wystaw_pit11(cfg, conn, kontekst=kontekst, rok=2026, katalog=katalog, dzis=_PO_ROKU)
    assert blad.value.kod == "place.ppk"
    assert "Jan Drugi (PESEL 850202" + "•" * 5 + "): " in str(blad.value)
    assert "2026-12" in str(blad.value)
    assert not katalog.exists()


def test_zbiorcze_wystawienie_blokuje_osobe_ze_starym_ekwiwalentem_tylko_jej(tmp_path, conn, kontekst):
    """Ekwiwalent sprzed poprawki (bez miesięcznej podstawy) blokuje PIT-11 tylko osoby, której dotyczy.
    Wiersz wstawiony przed migracją 0267 ma podstawę NULL, więc taki też wstawiamy."""
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    anna = _umowa(cfg, conn, kontekst)
    jan = _umowa(cfg, conn, kontekst, imie="Jan", nazwisko="Drugi", pesel=PESEL_BLOKOWANY)
    lista = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-11-30", numer="11/2026")
    for umowa in (anna, jan):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="6000,00"
        )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    place_lista.wstaw_ekwiwalent(
        conn,
        lista_plac_id=lista,
        umowa_id=jan,
        dni=5,
        podstawa_miesieczna=Decimal("6000.00"),
        wspolczynnik=Decimal("20.92"),
        kwota=Decimal("1434.00"),
    )
    conn.execute("UPDATE ekwiwalent_urlopu_listy SET podstawa_miesieczna = NULL WHERE lista_plac_id = ?", (lista,))
    _adres_pracownika(cfg, conn, kontekst)

    wynik = uslugi_place.wystaw_pit11(
        cfg, conn, kontekst=kontekst, rok=2026, katalog=tmp_path / "pit11", dzis=_PO_ROKU
    )

    assert [w.ubezpieczony_id for w in wynik.wyniki] == [kartoteka.znajdz_osobe(conn, PESEL_PRACOWNIK)[0]]
    assert [z.nazwisko for z in wynik.zablokowane] == ["Drugi"]
    assert f"lista nr {lista}, umowa nr {jan}" in wynik.zablokowane[0].powod
