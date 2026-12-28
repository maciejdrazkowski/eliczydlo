"""Zaległość zaliczki PIT w `uslugi.zaleglosci` to podatek należny od dochodu od
początku roku na termin miesiąca, który przekroczył próg (art. 44 ust. 15
ustawy o PIT, t.j. Dz.U. 2026 poz. 592), pomniejszony o zaliczki wpłacone.

Ręcznie, liniowy 19 % (art. 30c ust. 1), bez wpłat:
- styczeń 2027: dochód 10 000 zł, podatek narastająco 1 900,00 zł, termin
  20.02.2027 (sobota) przesunięty na 22.02.2027;
- luty 2027: strata 2 000 zł, dochód narastająco 8 000 zł, podatek narastająco
  8 000 × 19 % = 1 520,00 zł, termin 20.03.2027 (sobota) przesunięty na 22.03.2027.
Suma zaliczek należnych za oba miesiące (1 900 zł) nie jest tu kwotą do zapłaty:
wpłacie podlega różnica między podatkiem od dochodu od początku roku a sumą
zaliczek wpłaconych.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import deklaracja, pit36l_roczny, pit37
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty, zeznanie_plik
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import decyzje_organu
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import kontekst_testowy, oznacz_podmiot, zasiej_koszt_kpir, zasiej_zbieg_tytulow
from tests.test_cit_podstawa import _sprzedaz, _zaloz

NIP = "1122003017"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path, koniec: date | None = None, rok: int = 2027) -> Konfiguracja:
    dzialalnosc = {"data_rozpoczecia": date(rok, 1, 1)}
    if koniec is not None:
        dzialalnosc["data_zakonczenia"] = koniec
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP, "forma_prawna": "jdg"},
            "dzialalnosc": dzialalnosc,
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _cfg_z_zakonczeniem(tmp_path, koniec: date) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2027, 1, 1), "data_zakonczenia": koniec},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _zeznanie_zlozone(conn: sqlite3.Connection, podatek: str, zlozono: str) -> None:
    # Plik PIT-36L zapisuje program z podatkiem należnym (migracja 0305), a złożenie niesie jego skrót.
    zeznanie_plik.zapisz(
        conn, rodzaj="PIT-36L", rok=2027, cel_zlozenia=1, sha256="b" * 64, zobowiazanie=Decimal(podatek),
        zaliczki_nie_przez_podatnika=Decimal("0"),
    )
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono=zlozono,
        status="przyjete",
        zrodlo="recznie",
        okres="2027",
        sha256_pliku="b" * 64,
    )


def _przygotuj_rok(
    conn: sqlite3.Connection,
    koszt_lutego: int | None = 2000,
    zaliczki_sposob: str | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
    przychod_stycznia: str = "10000",
) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
    )
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        zaliczki_sposob=zaliczki_sposob,
        wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2027,
        miesiac="2027-01",
        data_zdarzenia=date(2027, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal(przychod_stycznia),
        nip_pracodawcow=[],
    )
    if koszt_lutego is not None:
        zasiej_koszt_kpir(conn, "2027-02", koszt_lutego)


def _zaliczki(wynik: uslugi_zaleglosci.Zaleglosci) -> list[uslugi_zaleglosci.Zaleglosc]:
    # Zaliczka PIT (w tym odsetki od niej) i należność z zeznania, która jest dopłatą.
    return [
        p
        for p in wynik.pozycje
        if p.obowiazek.startswith("Zaliczka PIT") or p.obowiazek == "Dopłata z zeznania"
    ]


def test_zaliczka_po_stracie_w_lutym_zostaje_wymagalna(tmp_path, conn):
    _przygotuj_rok(conn, koszt_lutego=2000)
    cfg = _cfg(tmp_path)

    przed_terminem_lutowym = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 2, 23))
    assert [
        (p.okres, p.termin, p.brakuje) for p in _zaliczki(przed_terminem_lutowym)
    ] == [("2027-01", date(2027, 2, 22), Decimal("1900"))]

    po_terminie_lutowym = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 23))
    # Okres i termin pozycji to pierwszy miesiąc z przekroczonym progiem (styczeń). Kwota to zaliczka
    # styczniowa, która minęła niezapłacona: strata w lutym jej nie zdejmuje (art. 51 § 2 OP).
    assert [
        (p.okres, p.termin, p.brakuje, p.dni_po_terminie)
        for p in _zaliczki(po_terminie_lutowym)
    ] == [("2027-01", date(2027, 2, 22), Decimal("1900"), 29)]


def test_strata_ponizej_progu_nie_kasuje_wymagalnej_zaliczki_stycznia(tmp_path, conn):
    # Strata 9 000 zł w lutym: dochód narastająco 1 000 zł, podatek 190 zł, pod progiem.
    # Styczniowa zaliczka 1 900 zł minęła niezapłacona 22.02 i zostaje wymagalna (art. 51 § 2 OP);
    # luty nic nie dokłada.
    _przygotuj_rok(conn, koszt_lutego=9000)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 3, 23))

    assert [(p.okres, p.termin, p.brakuje) for p in _zaliczki(wynik)] == [
        ("2027-01", date(2027, 2, 22), Decimal("1900"))
    ]


def _zaksieguj_listopad(conn: sqlite3.Connection, kwota: str) -> None:
    # Dochód listopada doprowadza dochód narastająco do 100 000 zł (10 000 − 0 w styczniu + 90 000).
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2027,
        miesiac="2027-11",
        data_zdarzenia=date(2027, 11, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def test_zaliczka_kwartalna_w_srodku_kwartalu_nie_rzuca_keyerror(tmp_path, conn):
    # Kwartalne zaliczki (art. 44 ust. 3g-3h ustawy o PIT) są płatne tylko za marzec, termin 20.04.2027.
    # Ręcznie: dochód narastająco 10 000 − 2 000 = 8 000 zł, podatek 8 000 × 19 % = 1 520 zł, bez wpłat.
    # Styczeń i luty nie mają zaliczki w terminarzu, więc ich terminu program nie czyta (wcześniej KeyError).
    _przygotuj_rok(conn, koszt_lutego=2000, zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 4, 21))

    assert [(p.okres, p.termin, p.brakuje) for p in _zaliczki(wynik)] == [
        ("2027-03", date(2027, 4, 20), Decimal("1520"))
    ]


def test_odsetki_zaliczki_licza_sie_od_terminu_kazdej_transzy(tmp_path, conn):
    # Styczeń: podatek 10 000 × 19 % = 1 900 zł, termin 22.02.2027 (sobota 20.02 przesunięta). Od lutego do
    # października bez zmian. Listopad: dochód narastająco 100 000 zł, podatek 19 000 zł, termin 20.12.2027. Transze:
    # 1 900 zł od 22.02.2027 i 17 100 zł od 20.12.2027. Dzisiaj 21.12.2027: 302 dni od 22.02 i 1 dzień od 20.12.
    # Odsetki: (1 900 × 302 + 17 100 × 1) × 10,50 % / 365 = 590 900 × 0,105 / 365 = 169,98 zł, czyli 170 zł.
    # Jeden termin (22.02) dałby 19 000 × 10,50 % × 302 / 365 = 1 650,66 zł, czyli 1 651 zł.
    _przygotuj_rok(conn, koszt_lutego=None)
    _zaksieguj_listopad(conn, "90000")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 12, 21))

    assert [(p.okres, p.brakuje, p.odsetki) for p in _zaliczki(wynik)] == [
        ("2027-01", Decimal("19000"), Decimal("170"))
    ]


def test_odsetki_zaliczki_stoja_do_zlozenia_zeznania_a_doplata_zdejmuje_najstarsze(tmp_path, conn):
    # Zaliczki jak wyżej (transze 1 900 zł od 22.02.2027 i 17 100 zł od 20.12.2027), bez wpłat zaliczek. Zeznanie
    # PIT-36L za 2027 złożone 10.04.2028. Podatek roczny 19 000 zł (100 000 zł × 19 %), dopłata 5 000 zł nie zdejmuje
    # odsetek od zaliczek: art. 53a § 1 OP liczy je od pełnych niezapłaconych transz do dnia złożenia.
    # Pozycja odsetek: 1 900 × 413 dni (22.02.2027 do 10.04.2028) + 17 100 × 112 dni (20.12.2027 do 10.04.2028),
    # (784 700 + 1 915 200) × 10,50 % / 365 = 776,67 zł, czyli 777 zł.
    # Należność: 19 000 − 5 000 = 14 000 zł, termin 02.05.2028 (30.04 to niedziela, 1.05 to święto). Od 02.05.2028
    # do 01.06.2028: 30 dni, 14 000 × 10,50 % × 30 / 365 = 120,82 zł, czyli 121 zł.
    _przygotuj_rok(conn, koszt_lutego=None)
    _zaksieguj_listopad(conn, "90000")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="PIT-36L", zlozono="2028-04-10", okres="2027"
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA,
        data_wplaty=date(2028, 4, 10),
        okres="2027-12",
        kwota=Decimal("5000"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    assert [(p.okres, p.brakuje, p.odsetki) for p in _zaliczki(wynik)] == [
        ("2027-01", Decimal("0"), Decimal("777")),
        ("2027-12", Decimal("14000"), Decimal("121")),
    ]
    # Złożenie bez pliku: podatku z zeznania program nie zna, więc kwota zostaje, a zdanie to mówi.
    assert "Program nie zna podatku z tego zeznania" in _zaliczki(wynik)[0].zdanie


def _zeznanie_z_podatkiem(conn, *, podatek: str, doplata: str, zaliczki_platnikow: str = "0") -> None:
    # Zeznanie PIT-36L za 2027 z zapisanym podatkiem, złożone 10.04.2028 tym samym plikiem, i dopłata z tego dnia.
    # `zaliczki_platnikow` to suma zaliczek PIT-11 i małżonka, których podatnik nie wpłacał (migracja 0483).
    sha256 = "a" * 64
    zeznanie_plik.zapisz(
        conn, rodzaj="PIT-36L", rok=2027, cel_zlozenia=1, sha256=sha256, zobowiazanie=Decimal(podatek),
        zaliczki_nie_przez_podatnika=Decimal(zaliczki_platnikow),
    )
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="PIT-36L", zlozono="2028-04-10", okres="2027", sha256_pliku=sha256
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_DOPLATA_Z_ZEZNANIA,
        data_wplaty=date(2028, 4, 10),
        okres="2027-12",
        kwota=Decimal(doplata),
    )


def test_zaplacony_nizszy_podatek_z_zeznania_zostawia_same_odsetki_od_zaliczek(tmp_path, conn):
    # Zaliczki 19 000 zł bez wpłat. Podatek w zeznaniu 15 000 zł (np. po IKZE), zapłacony w całości dopłatą.
    # Ponad 15 000 zł nic się nie należy, więc należności z zeznania nie ma. Zostają odsetki od zaliczek w prawidłowej
    # wysokości do dnia złożenia zeznania (art. 53a § 1 OP): 1 900 zł od 22.02.2027 (413 dni) i 17 100 zł od 20.12.2027
    # (112 dni) do 10.04.2028. (1 900 × 413 + 17 100 × 112) × 10,50 % / 365 = 2 699 900 × 0,105 / 365 = 776,68, czyli 777 zł.
    _przygotuj_rok(conn, koszt_lutego=None)
    _zaksieguj_listopad(conn, "90000")
    _zeznanie_z_podatkiem(conn, podatek="15000", doplata="15000")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    assert [(p.czego_brak, p.okres, p.brakuje, p.odsetki) for p in _zaliczki(wynik)] == [
        ("odsetki", "2027-01", Decimal("0"), Decimal("777"))
    ]


def test_czesciowa_doplata_nizszego_podatku_zostawia_reszte_podatku_z_zeznania(tmp_path, conn):
    # Podatek z zeznania 15 000 zł, dopłata 5 000 zł: brakuje 10 000 zł. Odsetki od zaliczek do dnia złożenia zeznania
    # to 777 zł, jak w teście wyżej. Odsetki od należności biegną od terminu zeznania 02.05.2028 do 01.06.2028, 30 dni:
    # 10 000 × 10,50 % × 30 / 365 = 86,30 zł, czyli 86 zł.
    _przygotuj_rok(conn, koszt_lutego=None)
    _zaksieguj_listopad(conn, "90000")
    _zeznanie_z_podatkiem(conn, podatek="15000", doplata="5000")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    assert [(p.czego_brak, p.okres, p.brakuje, p.odsetki) for p in _zaliczki(wynik)] == [
        ("odsetki", "2027-01", Decimal("0"), Decimal("777")),
        ("wpłata", "2027-12", Decimal("10000"), Decimal("86")),
    ]


def test_odsetki_zaliczki_bez_zeznania_stoja_na_ostatnim_dniu_terminu_zeznania(tmp_path, conn):
    # Bez zeznania za 2027 odsetki od zaliczek liczą się do ostatniego dnia terminu zeznania (art. 53a § 1 OP).
    # Termin 30.04.2028 to niedziela, 1.05 to święto, więc dzień roboczy to 2.05.2028.
    # Dni od 22.02.2027 do 2.05.2028: 435 (365 do 22.02.2028, potem 70). Od 20.12.2027: 134 dni.
    # Odsetki: (1 900 × 435 + 17 100 × 134) × 10,50 % / 365 = 3 117 900 × 0,105 / 365 = 896,93 zł, czyli 897 zł.
    _przygotuj_rok(conn, koszt_lutego=None)
    _zaksieguj_listopad(conn, "90000")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    assert [(p.okres, p.brakuje, p.odsetki) for p in _zaliczki(wynik)] == [
        ("2027-01", Decimal("19000"), Decimal("897"))
    ]


def test_naleznosc_po_zeznaniu_to_podatek_z_pliku_minus_wplaty_a_odsetki_stoja_do_zlozenia(tmp_path, conn):
    # Art. 53a § 1 OP, art. 45 ust. 4 pkt 1 ustawy o PIT. Przychód stycznia 100 000 zł, liniowy 19 %: zaliczka 19 000 zł,
    # termin 22.02.2027. Wpłacone 1 000 zł na 10.02.2027 (w terminie). Zeznanie złożone 02.05.2028 (30.04 to niedziela,
    # 1.05 święto) z podatkiem należnym 25 000 zł z zapisanego pliku.
    # Odsetki od niezapłaconej zaliczki (18 000 zł od 22.02.2027, bez wpłaty z 10.02) do 02.05.2028: 435 dni,
    # 18 000 × 10,50 % × 435 / 365 = 2 252,47 zł, czyli 2 252 zł.
    # Należność: 25 000 − 1 000 = 24 000 zł, termin 02.05.2028, odsetki od 02.05.2028 do 01.06.2028 (30 dni):
    # 24 000 × 10,50 % × 30 / 365 = 207,12 zł, czyli 207 zł. Ta sama zaliczka nie jest liczona w należności dwa razy.
    _przygotuj_rok(conn, koszt_lutego=None, przychod_stycznia="100000")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2027, 2, 10),
        okres="2027-01",
        kwota=Decimal("1000"),
    )
    _zeznanie_zlozone(conn, "25000", "2028-05-02 10:00")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    assert [(p.czego_brak, p.brakuje, p.odsetki) for p in _zaliczki(wynik)] == [
        ("odsetki", Decimal("0"), Decimal("2252")),
        ("wpłata", Decimal("24000"), Decimal("207")),
    ]
    naleznosc = _zaliczki(wynik)[1]
    assert naleznosc.termin == date(2028, 5, 2)
    # Zaliczkowa część (18 000 zł) ma odsetki do dnia złożenia w pozycji odsetek, a tu liczy się od 02.05.2028, nie od
    # 22.02.2027. Transze: 6 000 zł (reszta podatku) i 18 000 zł (zaliczkowa), obie od 02.05.2028, razem 24 000 zł.
    assert {termin for termin, _ in naleznosc.transze} == {date(2028, 5, 2)}
    assert sum((kwota for _, kwota in naleznosc.transze), Decimal("0")) == Decimal("24000")


def test_zawieszony_miesiac_bez_zaliczki_a_przychod_wchodzi_po_wznowieniu(tmp_path, conn):
    # Art. 44 ust. 10 i 13 ustawy o PIT. Styczeń: przychód 10 000 zł, zaliczka 1 900 zł, termin 22.02.2027.
    # Luty w całości zawieszony, przychód 30 000 zł w lutym (wchodzi do podstawy narastająco). Podatek narastająco
    # na koniec lutego 40 000 × 19 % = 7 600 zł, ale za luty zaliczki nie ma: termin 22.03.2027 nie daje pozycji.
    # Marzec bez przychodu: zaliczka 7 600 − 1 900 = 5 700 zł, termin 20.04.2027. Dzisiaj 23.03.2027 zostaje styczeń
    # na 1 900 zł (luty nie jest zaległy), a dzisiaj 23.04.2027 jedna pozycja stycznia na 7 600 zł.
    _przygotuj_rok(conn, koszt_lutego=None)
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2027,
        miesiac="2027-02",
        data_zdarzenia=date(2027, 2, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal("30000"),
        nip_pracodawcow=[],
    )
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2027-02-01", "2027-02-28", "wniosek testowy"),
    )
    cfg = _cfg(tmp_path)

    przed = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 23))
    assert [(p.okres, p.brakuje) for p in _zaliczki(przed)] == [("2027-01", Decimal("1900"))]

    po = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 4, 23))
    assert [(p.okres, p.brakuje) for p in _zaliczki(po)] == [("2027-01", Decimal("7600"))]
    assert [termin for termin, _ in _zaliczki(po)[0].transze] == [date(2027, 2, 22), date(2027, 4, 20)]


def test_okres_po_zakonczeniu_nie_zdejmuje_zaliczki_roku(tmp_path, conn):
    # Art. 51 § 2 OP. Działalność od 01.01.2027 do 30.09.2027. Przychód stycznia 10 000 zł: zaliczka 1 900 zł, termin
    # 22.02.2027, niezapłacona. Dzisiaj 25.11.2027: miesiące po 30.09 nie wchodzą do wyliczeń, więc żadna odmowa za nie
    # nie zdejmuje zaliczki za styczeń (wcześniej odmowa za jeden miesiąc po końcu wyrzucała cały rok).
    _przygotuj_rok(conn, koszt_lutego=None)
    cfg = _cfg_z_zakonczeniem(tmp_path, date(2027, 9, 30))

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 11, 25))

    assert [(p.okres, p.brakuje) for p in _zaliczki(wynik)] == [("2027-01", Decimal("1900"))]
    assert [n for n in wynik.nie_sprawdzono if n.okres > "2027-09"] == []


def test_kwartalna_zaliczka_z_zawieszonym_marcem_zostaje_w_calosci(tmp_path, conn):
    # Art. 44 ust. 10 ustawy o PIT: zawieszony jest tylko marzec, a kwartał nie jest zawieszony w całości, więc zaliczka
    # kwartalna za I kwartał zostaje. Dochód stycznia 10 000 zł, podatek narastająco 10 000 × 19 % = 1 900 zł, bez wpłat,
    # termin 20.04.2027 (wtorek). Wcześniej `if zawieszony: continue` na miesiącu gubiło całą zaliczkę kwartału.
    _przygotuj_rok(conn, koszt_lutego=None, zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2027-03-01", "2027-03-31", "wniosek testowy"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 4, 21))

    assert [(p.okres, p.termin, p.brakuje) for p in _zaliczki(wynik)] == [
        ("2027-03", date(2027, 4, 20), Decimal("1900"))
    ]


def test_ekrany_i_wydruk_zawieszonego_miesiaca_powstaja_bez_kodu_tytulu(tmp_path, conn):
    # Miesiąc zawieszony w całości nie ma tytułu do składek z działalności (art. 36a ust. 2 u.s.u.s.), więc kodu tytułu nie ma.
    # Marzec jest miesiącem płatności zaliczki kwartalnej: podatek narastająco 10 000 × 19 % = 1 900 zł, składki marca 0 zł.
    _przygotuj_rok(conn, koszt_lutego=None, zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2027-03-01", "2027-03-31", "wniosek testowy"),
    )
    cfg = _cfg(tmp_path)

    zaliczka = uslugi_podatki.dane_zaliczki(cfg, conn, "2027-03")
    assert zaliczka.wynik.zaliczka_biezaca == Decimal("1900")
    assert zaliczka.kod_tytulu_ubezpieczenia_dra == "—"
    assert "zawieszona" in zaliczka.skladki_spoleczne_wyjasnienie

    karta = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2027-03", dzisiaj=date(2027, 4, 21))
    assert karta.kod_tytulu_ubezpieczenia_dra == "—"
    assert "zawieszona" in karta.wyjasnienie_skladek_spolecznych

    wydruk = deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy="2027-01",
        miesiac_docelowy="2027-03",
        dzisiaj=date(2027, 3, 28),
        nip_firmy=NIP,
        od_dzialalnosci=date(2027, 1, 1),
        koniec_dzialalnosci=None,
    )
    assert "| **Zaliczka do zapłaty za 2027-03** | **1900 zł** |" in wydruk
    assert "nie składasz za siebie DRA" in wydruk


def test_zaliczki_zaplacone_a_podatek_z_zeznania_wyzszy_daja_doplate(tmp_path, conn):
    # Art. 45 ust. 4 pkt 1 ustawy o PIT. Dochód stycznia 100 000 zł: zaliczka 19 000 zł, termin 22.02.2027, zapłacona
    # w terminie (10.02.2027). Zeznanie złożone 02.05.2028 (30.04 to niedziela, 1.05 święto) z podatkiem 25 000 zł.
    # Dopłata 25 000 − 19 000 = 6 000 zł, termin 02.05.2028. Nie ma przekroczonego progu, więc odsetek od zaliczki nie ma.
    # Wcześniej rok bez przekroczonego progu nie dawał należności wcale.
    _przygotuj_rok(conn, koszt_lutego=None, przychod_stycznia="100000")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2027, 2, 10),
        okres="2027-01",
        kwota=Decimal("19000"),
    )
    _zeznanie_zlozone(conn, "25000", "2028-05-02 10:00")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 5, 3))

    doplaty = [p for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"]
    assert [(p.okres, p.brakuje, p.termin) for p in doplaty] == [("2027-12", Decimal("6000"), date(2028, 5, 2))]
    # Wpłata dopłaty zapisywana jest jako dopłata z zeznania (RODZAJ_DOPLATA_Z_ZEZNANIA), a nie jako zaliczka.
    assert doplaty[0].naprawa == (
        "python -m eliczydlo podatki wplata dodaj --rodzaj doplata_z_zeznania --okres 2027-12 "
        "--data <dzień obciążenia rachunku> --kwota <kwota>"
    )
    assert [p for p in wynik.pozycje if p.czego_brak == "odsetki"] == []


def test_uklad_ratalny_doplaty_zdejmuje_kwote_z_pozycji_z_zeznania(tmp_path, conn):
    # Rok jak wyżej: zaliczka 19 000 zł zapłacona w terminie, podatek z zeznania 25 000 zł, dopłata
    # 25 000 − 19 000 = 6 000 zł, termin 02.05.2028. Decyzja z 20.04.2028 rozłożyła 4 000 zł z dopłaty za 2027 na
    # ratę z terminem 01.06.2028. Na 03.05.2028 rata nie jest po terminie, więc zaległa jest tylko reszta:
    # 6 000 − 4 000 = 2 000 zł. Gdyby decyzja nie pasowała do pozycji z zeznania, lista żądałaby 6 000 zł.
    oznacz_podmiot(conn)
    _przygotuj_rok(conn, koszt_lutego=None, przychod_stycznia="100000")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2027, 2, 10),
        okres="2027-01",
        kwota=Decimal("19000"),
    )
    _zeznanie_zlozone(conn, "25000", "2028-05-02 10:00")
    cfg = _cfg(tmp_path)
    decyzje_organu.dodaj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        zobowiazanie="doplata-zeznania",
        okres="2027",
        rodzaj="podatek",
        data_decyzji="2028-04-20",
        doreczono=None,
        kwota="4000",
        raty=[("2028-06-01", "4000")],
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2028, 5, 3))

    assert [(p.czego_brak, p.okres, p.brakuje) for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"] == [
        ("wpłata", "2027-12", Decimal("2000"))
    ]


def test_uklad_zaliczka_pit_po_zlozeniu_zeznania_zdejmuje_zaliczke_z_doplaty(tmp_path, conn):
    # Zaliczka za styczeń 19 000 zł (dochód 100 000 zł × 19 %), niezapłacona, termin 22.02.2027. Zeznanie złożone 02.05.2028
    # z podatkiem 25 000 zł: należność z zeznania 25 000 − 0 zł wpłat = 25 000 zł, z czego 19 000 zł to zaliczka. Układ
    # ratalny na zaliczkę 19 000 zł (rata 01.06.2028) zdejmuje tę zaliczkową część: 25 000 − 19 000 = 6 000 zł. Na 03.05.2028
    # rata nie jest po terminie, więc pozycji układu nie ma; należność z zeznania to 6 000 zł.
    oznacz_podmiot(conn)
    _przygotuj_rok(conn, koszt_lutego=None, przychod_stycznia="100000")
    _zeznanie_zlozone(conn, "25000", "2028-05-02 10:00")
    cfg = _cfg(tmp_path)
    decyzje_organu.dodaj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        zobowiazanie="zaliczka-pit",
        okres="2027-01",
        rodzaj="podatek",
        data_decyzji="2028-04-20",
        doreczono=None,
        kwota="19000",
        raty=[("2028-06-01", "19000")],
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2028, 5, 3))

    assert [(p.okres, p.brakuje) for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"] == [
        ("2027-12", Decimal("6000"))
    ]


def test_uklad_zaliczkowy_i_uklad_doplaty_nie_zdejmuja_tej_samej_kwoty_dwa_razy(tmp_path, conn):
    # Jak wyżej: należność z zeznania 25 000 zł, w tym zaliczka 19 000 zł. Układ zaliczkowy 19 000 zł i układ dopłaty
    # 4 000 zł (obie raty 01.06.2028) zdejmują razem 23 000 zł. Zostaje 25 000 − 19 000 − 4 000 = 2 000 zł. Zaliczkowa
    # część schodzi tylko raz, przez układ zaliczkowy, a układ dopłaty bierze resztę należności.
    oznacz_podmiot(conn)
    _przygotuj_rok(conn, koszt_lutego=None, przychod_stycznia="100000")
    _zeznanie_zlozone(conn, "25000", "2028-05-02 10:00")
    cfg = _cfg(tmp_path)
    decyzje_organu.dodaj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        zobowiazanie="zaliczka-pit",
        okres="2027-01",
        rodzaj="podatek",
        data_decyzji="2028-04-20",
        doreczono=None,
        kwota="19000",
        raty=[("2028-06-01", "19000")],
    )
    decyzje_organu.dodaj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        zobowiazanie="doplata-zeznania",
        okres="2027",
        rodzaj="podatek",
        data_decyzji="2028-04-20",
        doreczono=None,
        kwota="4000",
        raty=[("2028-06-01", "4000")],
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2028, 5, 3))

    assert [(p.okres, p.brakuje) for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"] == [
        ("2027-12", Decimal("2000"))
    ]


def test_wplata_zaliczki_po_zeznaniu_dzieli_sie_na_odsetki_i_zaleglosc(tmp_path, conn):
    # Zaliczki jak w teście odsetek do złożenia zeznania: 1 900 zł od 22.02.2027 i 17 100 zł od 20.12.2027, zeznanie złożone
    # 10.04.2028, podatek 19 000 zł. Niezapłacona zaliczka to zaległość 19 000 zł, odsetki do 10.04.2028 to 777 zł (art. 53a § 1 OP).
    # Wpłata 777 zł z 11.04.2028 nie pokrywa zaległości z odsetkami (19 777 zł), więc dzieli się proporcjonalnie (art. 55 § 2 OP):
    # na odsetki 777 × 777 / 19 777 = 30,53 zł, na zaległość 777 − 30,53 = 746,47 zł. Odsetek zostaje 777 − 30,53 = 746,47 zł.
    # Należność z zeznania zmniejsza tylko część zaliczona na zaległość: 19 000 − 746,47 = 18 253,53 zł.
    # Dzisiaj 03.05.2028: termin zeznania 02.05.2028 minął, więc należność jest już pozycją.
    _przygotuj_rok(conn, koszt_lutego=None)
    _zaksieguj_listopad(conn, "90000")
    _zeznanie_zlozone(conn, "19000", "2028-04-10 10:00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2028, 4, 11),
        okres="2027-11",
        kwota=Decimal("777"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 5, 3))

    assert [(p.okres, p.odsetki, p.odsetki_zaplacone) for p in wynik.pozycje if p.czego_brak == "odsetki"] == [
        ("2027-01", Decimal("746.47"), Decimal("30.53"))
    ]
    assert [(p.okres, p.brakuje) for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"] == [
        ("2027-12", Decimal("18253.53"))
    ]


def test_zeznanie_po_terminie_tnie_odsetki_od_zaliczek_w_terminie_zeznania(tmp_path, conn):
    # Art. 53a § 1 OP: odsetki od zaliczek liczą się do wcześniejszego z dni, złożenia zeznania (10.05.2028) albo jego terminu
    # (30.04.2028 to niedziela, 1.05 święto, więc 02.05.2028). Odcięcie to 02.05.2028, nie 10.05.2028.
    # Zaliczki bez wpłat: 1 900 zł od 22.02.2027 (435 dni do 02.05.2028) i 17 100 zł od 20.12.2027 (134 dni).
    # Odsetki: (1 900 × 435 + 17 100 × 134) × 10,50 % / 365 = 3 117 900 × 0,105 / 365 = 896,93 zł, czyli 897 zł.
    # Należność 19 000 zł ma termin 02.05.2028 i jest po terminie 11.05.2028.
    _przygotuj_rok(conn, koszt_lutego=None)
    _zaksieguj_listopad(conn, "90000")
    _zeznanie_zlozone(conn, "19000", "2028-05-10 10:00")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 5, 11))

    odsetki = [p for p in wynik.pozycje if p.czego_brak == "odsetki"]
    assert [(p.okres, p.odsetki) for p in odsetki] == [("2027-01", Decimal("897"))]
    doplaty = [p for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"]
    assert [(p.okres, p.brakuje, p.termin) for p in doplaty] == [
        ("2027-12", Decimal("19000"), date(2028, 5, 2))
    ]


def test_odsetki_od_dwoch_transz_po_wplacie_czesciowej_wynosza_658_zl(tmp_path, conn):
    # Zaliczka 1 900 zł za styczeń (termin 22.02.2027). Wpłata 1 000 zł 10.03.2027 jest po terminie, więc nie zmniejsza
    # wymagalności; przy zeznaniu zdejmuje najstarszą transzę: zostaje 900 zł od 22.02.2027. Listopad: dochód narastająco
    # 100 000 zł, podatek 19 000 zł, transza 17 100 zł od 20.12.2027. Zeznanie złożone 10.04.2028 (podatek 19 000 zł).
    # Dni do 10.04.2028: 413 od 22.02.2027 i 112 od 20.12.2027. Odsetki: (900 × 413 + 17 100 × 112) × 10,50 % / 365
    # = 2 286 900 × 0,105 / 365 = 657,87 zł, czyli 658 zł. Należność 18 000 zł ma termin 02.05.2028, jeszcze nieminiony.
    _przygotuj_rok(conn, koszt_lutego=None)
    _zaksieguj_listopad(conn, "90000")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2027, 3, 10),
        okres="2027-01",
        kwota=Decimal("1000"),
    )
    _zeznanie_zlozone(conn, "19000", "2028-04-10 10:00")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 4, 11))

    odsetki = [p for p in wynik.pozycje if p.czego_brak == "odsetki"]
    assert [(p.okres, p.odsetki) for p in odsetki] == [("2027-01", Decimal("658"))]


def test_remanent_koncowy_zmniejsza_dochod_roku_do_zera_bez_doplaty(tmp_path, conn):
    # Art. 24 ust. 2 ustawy o PIT: dochód = przychód − koszty + (remanent końcowy − początkowy). Przychód stycznia 10 000 zł,
    # remanent początkowy 10 000 zł, końcowy 0 zł: dochód roku 10 000 − 10 000 = 0 zł, podatek 0 zł. Zeznanie złożone
    # 28.04.2028 bez pliku, więc podatek liczy `pit36l_roczny`. Należność z zeznania to max(0 − wpłaty, 0) = 0, dopłaty nie ma.
    # Ostatnia asercja pilnuje, żeby wyliczenie za 2027 nie wpadło w „nie sprawdzono” (wtedy brak dopłaty byłby pusty).
    # Scena bez VAT: u podatnika czynnego grudzień stałby w „nie sprawdzono” z braku nadwyżki z poprzedniej deklaracji.
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        zaliczki_sposob=None,
        wczesniejsza_dzialalnosc=None,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("10000"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2027,
        miesiac="2027-01",
        data_zdarzenia=date(2027, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal("10000"),
        nip_pracodawcow=[],
    )
    for miesiac in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2027-{miesiac:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2027, data_spisu=date(2027, 12, 31), wartosc=Decimal("0")
    )
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2028-04-28 10:00",
        status="przyjete",
        zrodlo="recznie",
        okres="2027",
        sha256_pliku="d" * 64,
    )

    assert pit36l_roczny.wylicz(conn, 2027, od_dzialalnosci=date(2027, 1, 1)).podatek_nalezny_roczny == Decimal("0")
    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 5, 3))
    assert [p for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"] == []
    assert [n for n in wynik.nie_sprawdzono if n.okres == "2027-12"] == []


def test_zaliczka_sprzed_zakonczenia_zostaje_gdy_miesiac_po_koncu_jest_w_terminarzu(tmp_path, conn):
    # Działalność kończy się 28.02.2027. Dzisiaj 10.05.2027: termin zaliczki za marzec (20.04.2027) już minął,
    # a marzec jest miesiącem po zakończeniu, więc nie ma dla niego zaliczki do policzenia. Odmowa za marzec
    # nie może zerować stanu roku. Ręcznie: styczeń dochód 10 000 zł, podatek 10 000 × 19 % = 1 900 zł, termin
    # 22.02.2027, bez wpłat. Luty: koszt 2 000 zł, dochód narastająco 8 000 zł, podatek 1 520 zł. Zaliczka, która
    # minęła niezapłacona, nie maleje przez późniejszą stratę (art. 51 § 2 OP), więc pozycja niesie termin styczniowej
    # zaliczki i 1 900 zł. Od 22.02.2027 do 10.05.2027 to 77 dni po terminie.
    _przygotuj_rok(conn, koszt_lutego=2000)

    wynik = uslugi_zaleglosci.zaleglosci(
        _cfg(tmp_path, koniec=date(2027, 2, 28)), conn, dzisiaj=date(2027, 5, 10)
    )

    assert [(p.okres, p.termin, p.brakuje, p.dni_po_terminie) for p in _zaliczki(wynik)] == [
        ("2027-01", date(2027, 2, 22), Decimal("1900"), 77)
    ]


def test_zdanie_zaliczki_pit_pisze_minal_poprawnie(tmp_path, conn):
    # Ręcznie: termin styczniowej zaliczki 22.02.2027 (sobota 20.02 przesunięta), dzisiaj 23.03.2027, czyli 29 dni po terminie.
    # Zdanie dla użytkownika w Skrzynce, Pulpicie i CLI musi mieć słowo „minął”, nie „minał”.
    _przygotuj_rok(conn, koszt_lutego=2000)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 3, 23))

    zdanie = _zaliczki(wynik)[0].zdanie
    assert "termin minął 29 dni temu" in zdanie
    assert "minał" not in zdanie


def _profil_liniowy_2026(conn: sqlite3.Connection) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        zaliczki_sposob=None,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )


def test_spozniona_wplata_zdejmuje_najstarsza_transze_a_nowy_miesiac_ma_wlasny_termin(
    tmp_path, conn, monkeypatch
):
    # Liniowy 2026, bez wpłat kwartalnych. Ręcznie: styczeń podatek narastająco 5 000 zł, termin 20.02.2026 (piątek).
    # Luty narastająco 10 000 zł, termin 20.03.2026 (piątek). Styczeń wpłacony dopiero 01.03.2026, 5 000 zł.
    # Wpłata stycznia zdejmuje transzę z 20.02, więc luty ma własną transzę 5 000 zł od 20.03.2026.
    # Bez poprawki transza z 20.02 zostaje, a przyrost lutowy wychodzi zero.
    _profil_liniowy_2026(conn)
    monkeypatch.setattr(
        uslugi_podatki,
        "dane_zaliczki",
        lambda _cfg, _conn, miesiac: SimpleNamespace(
            wynik=SimpleNamespace(
                zaliczka_narastajaco=Decimal("5000") if miesiac == "2026-01" else Decimal("10000"),
                skladka_zdrowotna=Decimal("0"),
            )
        ),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 3, 1),
        okres="2026-01",
        kwota=Decimal("5000"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path, rok=2026), conn, dzisiaj=date(2026, 3, 25))

    (pozycja,) = _zaliczki(wynik)
    assert pozycja.brakuje == Decimal("5000")
    assert pozycja.transze == ((date(2026, 3, 20), Decimal("5000")),)


def _spolka_zaliczki_cit_2026_bez_wplat(monkeypatch) -> None:
    # Zaliczki miesięczne 2026 po 10 000 zł: podatek narastająco 10 000 zł × numer miesiąca, bez wpłat.
    okres = SimpleNamespace(id=1, data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    monkeypatch.setattr(uslugi_zaleglosci.ksiegi_model, "okresy", lambda _conn: [okres])
    monkeypatch.setattr(
        uslugi_cit,
        "miesiace_zaliczek",
        lambda _cfg, _conn, *, okres_id: ("2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"),
    )
    monkeypatch.setattr(
        uslugi_cit,
        "zaliczka",
        lambda _cfg, _conn, *, okres_id, miesiac: SimpleNamespace(
            podatek_narastajaco=Decimal("10000") * int(miesiac[5:7]),
            zaplacono=Decimal("0"),
            prog_nie_wplacania=None,
            zwolniona_z_zaliczek=False,
        ),
    )


def _cfg_spolki(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nazwa": "Testowa Sp. z o.o.", "nip": NIP, "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
        },
    )


def test_zaliczki_cit_bez_wplat_daja_transze_z_wlasnymi_terminami(tmp_path, conn, monkeypatch):
    # Spółka, dziś 25.07.2026. Termin zaliczki to 20. dzień następnego miesiąca (art. 25 ust. 1a ustawy o CIT):
    # 20.02, 20.03, 20.04, 20.05, 20.06 (sobota, więc 22.06) i 20.07. Każda transza 10 000 zł ma swój termin.
    _spolka_zaliczki_cit_2026_bez_wplat(monkeypatch)

    pozycje, _nie_sprawdzono = uslugi_zaleglosci._zalegle_zaliczki_cit(_cfg_spolki(tmp_path), conn, date(2026, 7, 25))

    (pozycja,) = pozycje
    assert (pozycja.okres, pozycja.brakuje) == ("2026-01", Decimal("60000"))
    assert pozycja.transze == (
        (date(2026, 2, 20), Decimal("10000")),
        (date(2026, 3, 20), Decimal("10000")),
        (date(2026, 4, 20), Decimal("10000")),
        (date(2026, 5, 20), Decimal("10000")),
        (date(2026, 6, 22), Decimal("10000")),
        (date(2026, 7, 20), Decimal("10000")),
    )


def _ewidencja_cit_stub(monkeypatch, *, podatek: str) -> None:
    """Zestawienie CIT-8 z podatkiem narastająco i zaliczkami z wpłat `zaliczka_cit` zapisanych w bazie.
    `do_zaplaty` liczy się jak w `uslugi.cit`: podatek minus zaliczki, bez odjęcia dopłat."""

    def ewidencja(_cfg, conn, *, okres_id):
        zaplacone = sum(
            (Decimal(r[0]) for r in conn.execute("SELECT kwota FROM wplata WHERE rodzaj = 'zaliczka_cit'")),
            Decimal("0"),
        )
        return SimpleNamespace(
            podatek_nalezny=Decimal(podatek), zaliczki_zaplacone=zaplacone, do_zaplaty=Decimal(podatek) - zaplacone
        )

    monkeypatch.setattr(uslugi_cit, "ewidencja_roczna", ewidencja)


def _odsetki_pozycji(pozycja: uslugi_zaleglosci.Zaleglosc, dzisiaj: date) -> Decimal:
    # Odsetki pozycji tak, jak dopisuje je `zaleglosci`. Pozycja odsetek ma `brakuje` 0, więc kwotę niesie `odsetki`.
    return uslugi_zaleglosci._z_odsetkami(pozycja, dzisiaj).odsetki or Decimal("0")


def test_zaliczki_cit_po_cit8_niosa_odsetki_a_doplata_jest_osobna_pozycja(tmp_path, conn, monkeypatch):
    # Te same zaliczki co wyżej, bez wpłat, dziś 10.05.2027. Podatek z CIT-8 100 000 zł, zaliczki nie wpłacone, więc
    # dopłata to 100 000 zł z terminem 31.03.2027 i osobną pozycją „Dopłata CIT-8”. Po odnotowaniu CIT-8 15.04.2027
    # pozycja zaliczek niesie już tylko odsetki (`czego_brak="odsetki"`, kwota 0), a odsetki liczą się do 31.03.2027,
    # bo to wcześniejsza z dat: złożenie 15.04 albo koniec terminu CIT-8. Bez złożenia zaliczki zostają jak dziś.
    _spolka_zaliczki_cit_2026_bez_wplat(monkeypatch)
    _ewidencja_cit_stub(monkeypatch, podatek="100000.00")
    dzisiaj = date(2027, 5, 10)
    cfg = _cfg_spolki(tmp_path)

    pozycje, _nie_sprawdzono = uslugi_zaleglosci._zalegle_zaliczki_cit(cfg, conn, dzisiaj)
    (bez_zlozenia,) = pozycje
    assert (bez_zlozenia.obowiazek, bez_zlozenia.czego_brak) == ("Zaliczka CIT", "wpłata")
    assert bez_zlozenia.brakuje == Decimal("60000")
    assert bez_zlozenia.odsetki_do == date(2027, 3, 31)

    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-04-15", okres="2026")
    pozycje, _nie_sprawdzono = uslugi_zaleglosci._zalegle_zaliczki_cit(cfg, conn, dzisiaj)
    zaliczka, doplata = sorted(pozycje, key=lambda z: z.obowiazek != "Zaliczka CIT")
    assert (zaliczka.obowiazek, zaliczka.czego_brak, zaliczka.brakuje) == ("Zaliczka CIT", "odsetki", Decimal("0"))
    assert zaliczka.odsetki_do == date(2027, 3, 31)
    assert zaliczka.transze == bez_zlozenia.transze
    assert (doplata.obowiazek, doplata.okres, doplata.termin) == ("Dopłata CIT-8", "2026-12", date(2027, 3, 31))
    assert doplata.brakuje == Decimal("100000.00")


def test_doplata_cit8_po_terminie_z_zlozeniem_w_trakcie_roku_obrotowego_jest_za_miesiac_konca_okresu(
    tmp_path, conn, monkeypatch
):
    # Okres 01.07.2025-30.06.2026, zaliczki niezapłacone, CIT-8 za '2025' złożony 10.08.2026, dziś 15.10.2026. Termin
    # CIT-8 to 30.09.2026 (koniec trzeciego miesiąca po 30.06.2026). Dopłata 60 000 zł ma okres 2026-06, a więc miesiąc
    # końca okresu, nie rok kalendarzowy. Bez poprawki pozycji dopłaty w ogóle nie ma.
    _spolka_zaliczki_cit_okres(
        monkeypatch, data_od=date(2025, 7, 1), data_do=date(2026, 6, 30), miesiace=_MIESIACE_2025_2026
    )
    _ewidencja_cit_stub(monkeypatch, podatek="60000.00")
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2026-08-10", okres="2025")

    pozycje, _nie_sprawdzono = uslugi_zaleglosci._zalegle_zaliczki_cit(_cfg_spolki(tmp_path), conn, date(2026, 10, 15))

    doplata = next(z for z in pozycje if z.obowiazek == "Dopłata CIT-8")
    assert (doplata.okres, doplata.termin) == ("2026-06", date(2026, 9, 30))
    assert doplata.brakuje == Decimal("60000.00")


def test_zaliczka_ryczaltu_za_kwartal_jest_na_liscie_po_terminie(tmp_path, conn, monkeypatch):
    # Ryczałt z wpłatami kwartalnymi od 01.01.2026. Zaliczka za I kwartał z ewidencji (uslugi.ryczalt) 4 000 zł, termin
    # 20.04.2026 (poniedziałek), bez wpłat. Dziś 10.05.2026: zaliczka jest na liście jako zaległa z kwotą z uslugi.ryczalt.
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="ryczalt",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        wplaty_ryczaltu="kwartalna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    monkeypatch.setattr(
        uslugi_ryczalt,
        "zaliczka_kwartalna",
        lambda _cfg, _conn, *, rok, kwartal, kurs_euro: SimpleNamespace(
            zaliczka=Decimal("4000"),
            miesiace=tuple(SimpleNamespace(miesiac=f"2026-{numer:02d}") for numer in (1, 2, 3)),
        ),
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path, rok=2026), conn, dzisiaj=date(2026, 5, 10))

    ryczalt = [p for p in wynik.pozycje if p.obowiazek.startswith("Ryczałt")]
    assert [(p.okres, p.termin, p.brakuje) for p in ryczalt] == [
        ("2026-03", date(2026, 4, 20), Decimal("4000"))
    ]


def test_dra_wlasciciela_nie_zada_sie_za_miesiac_po_koncu_dzialalnosci(tmp_path, conn):
    # JDG od 01.01.2026 do 28.02.2026, bez osób zgłoszonych. Za styczeń i luty DRA za siebie się należy. Za marzec,
    # który jest po zakończeniu, termin 20.04.2026 minął, ale DRA nie ma: po końcu nie ma składek za ten miesiąc.
    wynik = uslugi_zaleglosci.zaleglosci(
        _cfg(tmp_path, koniec=date(2026, 2, 28), rok=2026), conn, dzisiaj=date(2026, 5, 10)
    )

    dra = {z.okres for z in wynik.pozycje if z.obowiazek == "ZUS DRA" and z.czego_brak == "złożenie"}
    assert dra == {"2026-01", "2026-02"}


def _zeznanie_bez_pliku(conn: sqlite3.Connection) -> None:
    # Złożenie PIT-36L za 2027 bez pliku w rejestrze: program nie zna podatku z zeznania i liczy go wyliczeniem.
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="PIT-36L", zlozono="2028-04-10", okres="2027")


def test_naleznosc_z_zeznania_odejmuje_zaliczki_platnikow_i_malzonka(tmp_path, conn):
    # Uwaga 1, przykład z zapisu: podatek z zeznania 17 200 zł, własne zaliczki 3 600 zł (1 900 zł za styczeń w terminie,
    # 1 700 zł na 10.03.2027 za luty, bez zaliczki za luty), zaliczki płatników (PIT-11) 6 000 zł, dopłata 7 600 zł.
    # Należność: 17 200 − 3 600 − 6 000 − 7 600 = 0. Zaliczka za styczeń zapłacona w terminie, więc odsetek nie ma.
    _przygotuj_rok(conn, koszt_lutego=None, przychod_stycznia="10000")
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2027, 2, 10), okres="2027-01", kwota=Decimal("1900")
    )
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2027, 3, 10), okres="2027-02", kwota=Decimal("1700")
    )
    _zeznanie_z_podatkiem(conn, podatek="17200", doplata="7600", zaliczki_platnikow="6000")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    assert _zaliczki(wynik) == []


def test_bez_zaliczek_platnikow_naleznosc_z_zeznania_zostaje_w_calosci(tmp_path, conn):
    # Ta sama sytuacja co wyżej, ale bez zaliczek płatników w pliku: 17 200 − 3 600 − 0 − 7 600 = 6 000 zł do zapłaty.
    # Termin 02.05.2028 (30.04 niedziela, 1.05 święto). Pokazuje, że zaliczki płatników są w należności, a nie w tle.
    _przygotuj_rok(conn, koszt_lutego=None, przychod_stycznia="10000")
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2027, 2, 10), okres="2027-01", kwota=Decimal("1900")
    )
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2027, 3, 10), okres="2027-02", kwota=Decimal("1700")
    )
    _zeznanie_z_podatkiem(conn, podatek="17200", doplata="7600", zaliczki_platnikow="0")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    doplaty = [p for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"]
    assert [(p.okres, p.brakuje, p.termin) for p in doplaty] == [("2027-12", Decimal("6000"), date(2028, 5, 2))]


def test_wyliczenie_bez_pliku_zeznania_mowi_ze_liczy_sie_bez_ulg_i_malzonka(tmp_path, conn):
    # Uwaga 2. Liniowy, dochód 100 000 zł, zeznanie złożone bez pliku w rejestrze. Wyliczenie programu: 100 000 × 19 % =
    # 19 000 zł. Zaliczka 19 000 zł niezapłacona, więc dopłata z wyliczenia to 19 000 zł. Zdanie mówi, że to wyliczenie
    # bez ulg i małżonka, a nie kwota z zeznania. Bez ulg i małżonka w programie wyliczenie nie odmawia.
    # Wyliczenie roczne wymaga zamkniętych miesięcy i remanentu końcowego (0 zł, jak początkowy).
    _przygotuj_rok(conn, koszt_lutego=None, przychod_stycznia="100000")
    for miesiac in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2027-{miesiac:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=2027, data_spisu=date(2027, 12, 31), wartosc=Decimal("0"))
    _zeznanie_bez_pliku(conn)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    doplaty = [p for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"]
    assert [(p.okres, p.brakuje) for p in doplaty] == [("2027-12", Decimal("19000"))]
    assert "wyliczenie programu bez ulg i małżonka" in doplaty[0].zdanie
    assert [n for n in wynik.nie_sprawdzono if n.obowiazek == "Dopłata z zeznania"] == []


def test_odmowa_wyliczenia_zostawia_zaliczki_na_liscie_z_zastrzezeniem(tmp_path, conn):
    # Uwaga 3 i 2. Liniowy, dochód 100 000 zł, zaliczka 19 000 zł niezapłacona, termin 22.02.2027. W programie jest PIT-11
    # z dochodem 50 000 zł: liniowe wyliczenie go nie obejmuje, więc odmawia. Zaliczki nie znikają z listy: zostają jako
    # dopłata z zastrzeżeniem (podatku z zeznania program nie zna), a odmowa idzie do nie_sprawdzono z powodem.
    _przygotuj_rok(conn, koszt_lutego=None, przychod_stycznia="100000")
    pit37.zapisz(
        conn,
        rok=2027,
        rodzaj_informacji="PIT-11",
        platnik_nazwa="Pracodawca testowy",
        platnik_nip="5252248481",
        zrodlo=pit37.ZRODLO_STOSUNEK_PRACY,
        przychod=Decimal("50000"),
        koszty_uzyskania=Decimal("0"),
        dochod=Decimal("50000"),
        zaliczka=Decimal("9500"),
        skladki_spoleczne=Decimal("0"),
        dzisiaj=date(2028, 1, 31),
    )
    _zeznanie_bez_pliku(conn)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    doplaty = [p for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"]
    assert [(p.okres, p.brakuje) for p in doplaty] == [("2027-12", Decimal("19000"))]
    assert "nieznany, więc program nie zna należności z zeznania" in doplaty[0].zdanie
    assert any(n.obowiazek == "Dopłata z zeznania" and "PIT-11" in n.powod for n in wynik.nie_sprawdzono)


def test_wplata_odsetek_po_zeznaniu_zdejmuje_odsetki_a_nie_naleznosc(tmp_path, conn):
    # Uwaga 4. Zaliczka 19 000 zł (dochód 100 000 zł × 19 %), termin 22.02.2027, bez wpłat. Zeznanie 10.04.2028 z podatkiem
    # 19 000 zł z pliku, bez zaliczek płatników, więc dopłata 19 000 zł. Odsetki od zaliczki do 10.04.2028: 413 dni,
    # 19 000 × 10,50 % × 413 / 365 = 2 257,36 zł, czyli 2 257 zł. Wpłata 100 zł na odsetki (20.04.2028, rodzaj
    # odsetki_zaliczek_pit) zdejmuje je: 2 257 − 100 = 2 157 zł. Dopłata 19 000 zł zostaje: wpłata na odsetki nie wchodzi
    # do zeznania ani do zaliczek.
    _przygotuj_rok(conn, koszt_lutego=None, przychod_stycznia="100000")
    _zeznanie_zlozone(conn, "19000", "2028-04-10")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ODSETKI_ZALICZEK_PIT,
        data_wplaty=date(2028, 4, 20),
        okres="2027-12",
        kwota=Decimal("100"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    odsetki = [p for p in _zaliczki(wynik) if p.czego_brak == "odsetki"]
    assert [(p.okres, p.odsetki) for p in odsetki] == [("2027-01", Decimal("2157"))]
    assert "odsetki_zaliczek_pit" in odsetki[0].naprawa and "2027-12" in odsetki[0].naprawa
    doplaty = [p for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"]
    assert [p.brakuje for p in doplaty] == [Decimal("19000")]


def test_podzial_wplaty_po_zeznaniu_proporcjonalnie_na_zaleglosc_i_odsetki(conn):
    # Uwaga 5, art. 55 § 2 OP. Zaległość 10 000 zł, odsetki 1 000 zł, wpłata 5 000 zł: na odsetki 5 000 × 1 000 / 11 000 =
    # 454,55 zł, na zaległość 4 545,45 zł. Zostaje zaległość 5 454,55 zł i odsetki 545,45 zł.
    pokryte, zostalo = uslugi_zaleglosci._podzial_wplat_po_zeznaniu(
        [(date(2028, 5, 3), Decimal("5000"))], Decimal("10000"), Decimal("1000")
    )
    assert (pokryte, zostalo) == (Decimal("454.55"), Decimal("5454.55"))

    # Wpłata 15 000 zł zamyka i zaległość, i odsetki; nadwyżka (4 000 zł) nie wchodzi do podziału, tylko do należności.
    pokryte, zostalo = uslugi_zaleglosci._podzial_wplat_po_zeznaniu(
        [(date(2028, 5, 3), Decimal("15000"))], Decimal("10000"), Decimal("1000")
    )
    assert (pokryte, zostalo) == (Decimal("1000"), Decimal("0"))

    pokryte, zostalo = uslugi_zaleglosci._podzial_wplat_po_zeznaniu([], Decimal("10000"), Decimal("1000"))
    assert (pokryte, zostalo) == (Decimal("0"), Decimal("10000"))


def test_plik_zeznania_sprzed_migracji_0483_bez_sumy_zaliczek_idzie_do_nie_sprawdzono(tmp_path, conn):
    # Uwaga 1. Plik zapisany przed migracją 0483 nie ma sumy zaliczek płatników i małżonka (NULL). Zaliczka 19 000 zł
    # niezapłacona, plik z podatkiem 19 000 zł. Bez sumy program nie podaje należności: zero by ją zaniżyło. Odmowa idzie do
    # nie_sprawdzono z powodem, a zaliczka zostaje na liście jako dopłata z zastrzeżeniem (uwaga 3), bez kwoty z zeznania.
    _przygotuj_rok(conn, koszt_lutego=None, przychod_stycznia="100000")
    _zeznanie_zlozone(conn, "19000", "2028-04-10")
    conn.execute("UPDATE zeznanie_pit_plik SET zaliczki_nie_przez_podatnika = NULL")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    doplaty = [p for p in wynik.pozycje if p.obowiazek == "Dopłata z zeznania"]
    assert [(p.okres, p.brakuje) for p in doplaty] == [("2027-12", Decimal("19000"))]
    assert "nieznany, więc program nie zna należności z zeznania" in doplaty[0].zdanie
    assert any("przed sumą zaliczek" in n.powod for n in wynik.nie_sprawdzono)

    # Ponowne wygenerowanie tego samego pliku dopisuje brakującą sumę do tego samego wiersza: należność jest już znana.
    zeznanie_plik.zapisz(
        conn, rodzaj="PIT-36L", rok=2027, cel_zlozenia=1, sha256="b" * 64, zobowiazanie=Decimal("19000"),
        zaliczki_nie_przez_podatnika=Decimal("0"),
    )
    wiersz = conn.execute("SELECT COUNT(*), MAX(zaliczki_nie_przez_podatnika) FROM zeznanie_pit_plik").fetchone()
    assert tuple(wiersz) == (1, "0")
    po = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))
    assert not any("przed sumą zaliczek" in n.powod for n in po.nie_sprawdzono)


def _spolka_zaliczki_cit_okres(monkeypatch, *, data_od: date, data_do: date, miesiace: tuple[str, ...]) -> None:
    """Jeden okres obrotowy z zaliczkami bez wpłat; narastająco rośnie o 10 000 zł na każdy miesiąc."""
    okres = SimpleNamespace(id=1, data_od=data_od, data_do=data_do)
    monkeypatch.setattr(uslugi_zaleglosci.ksiegi_model, "okresy", lambda _conn: [okres])
    monkeypatch.setattr(uslugi_cit, "miesiace_zaliczek", lambda _cfg, _conn, *, okres_id: miesiace)
    monkeypatch.setattr(
        uslugi_cit,
        "zaliczka",
        lambda _cfg, _conn, *, okres_id, miesiac: SimpleNamespace(
            podatek_narastajaco=Decimal("10000") * (miesiace.index(miesiac) + 1),
            zaplacono=Decimal("0"),
            prog_nie_wplacania=None,
            zwolniona_z_zaliczek=False,
        ),
    )


_MIESIACE_2025_2026 = (
    "2025-07", "2025-08", "2025-09", "2025-10", "2025-11", "2025-12",
    "2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06",
)


def test_odsetki_zaliczek_bez_cit8_do_konca_terminu_roku_obrotowego_nie_do_konca_roku_kalendarzowego(
    tmp_path, conn, monkeypatch
):
    # Okres 01.07.2025-30.06.2026, zaliczki niezapłacone, bez CIT-8, dziś 01.12.2026. Termin CIT-8 to koniec trzeciego
    # miesiąca po dniu bilansowym (art. 27 ust. 1 ustawy o CIT): 30.06.2026 + 3 miesiące = 30.09.2026 (środa).
    # Bez poprawki termin liczy się od 31.03 roku po końcu okresu, czyli 31.03.2027, więc odsetki nie są jeszcze
    # policzone i `odsetki_do` wychodzi None.
    _spolka_zaliczki_cit_okres(
        monkeypatch, data_od=date(2025, 7, 1), data_do=date(2026, 6, 30), miesiace=_MIESIACE_2025_2026
    )

    pozycje, _nie_sprawdzono = uslugi_zaleglosci._zalegle_zaliczki_cit(_cfg_spolki(tmp_path), conn, date(2026, 12, 1))

    (pozycja,) = pozycje
    assert pozycja.odsetki_do == date(2026, 9, 30)


def test_cit8_zlozony_po_terminie_nie_przesuwa_odsetek_poza_termin_zeznania(tmp_path, conn, monkeypatch):
    # Ten sam okres 01.07.2025-30.06.2026, CIT-8 z okresem '2025' złożony 10.08.2026, dziś 15.10.2026. Złożenie jest
    # przed terminem 30.09.2026 (środa), więc odsetki kończą się w dniu złożenia: 10.08.2026. Podatek z CIT-8 100 000 zł,
    # bez wpłat, więc dopłata 100 000 zł z terminem 30.09.2026 jest drugą pozycją. Bez poprawki złożenia nie widać, bo
    # szuka się go po roku końca okresu, a odsetki wychodzą None.
    _spolka_zaliczki_cit_okres(
        monkeypatch, data_od=date(2025, 7, 1), data_do=date(2026, 6, 30), miesiace=_MIESIACE_2025_2026
    )
    _ewidencja_cit_stub(monkeypatch, podatek="100000.00")
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2026-08-10", okres="2025")

    pozycje, _nie_sprawdzono = uslugi_zaleglosci._zalegle_zaliczki_cit(_cfg_spolki(tmp_path), conn, date(2026, 10, 15))

    odsetki = next(z for z in pozycje if z.czego_brak == "odsetki")
    assert odsetki.odsetki_do == date(2026, 8, 10)
    assert odsetki.brakuje == Decimal("0")
    doplata = next(z for z in pozycje if z.obowiazek == "Dopłata CIT-8")
    assert (doplata.okres, doplata.termin, doplata.brakuje) == ("2026-06", date(2026, 9, 30), Decimal("100000.00"))


def test_daty_zlozen_okresow_parują_złożenia_z_okresami_tego_samego_roku(conn, monkeypatch):
    # Dwa okresy w 2026 (przed i po likwidacji): 01.01-30.06 i 01.07-31.12. Złożenie 01.03.2026 jest przed końcem
    # pierwszego okresu, więc go nie zamyka; pierwszy zamyka 10.08.2026, drugi 20.03.2027. Bez importu
    # `daty_zlozen_warunkiem` funkcja pada na NameError przy pierwszym wywołaniu.
    okresy = [
        SimpleNamespace(id=1, data_od=date(2026, 1, 1), data_do=date(2026, 6, 30)),
        SimpleNamespace(id=2, data_od=date(2026, 7, 1), data_do=date(2026, 12, 31)),
    ]
    monkeypatch.setattr(uslugi_zaleglosci.ksiegi_model, "okresy", lambda _conn: okresy)
    for zlozono in ("2026-03-01", "2026-08-10", "2027-03-20"):
        zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono=zlozono, okres="2026")

    wynik = uslugi_zaleglosci.daty_zlozen_okresow(conn, zlozenia_model.WARUNEK_CIT8)

    assert wynik == {1: date(2026, 8, 10), 2: date(2027, 3, 20)}


def test_wplata_zaliczki_po_odsetki_do_zdejmuje_dopłatę_i_odsetki_do_grosza(tmp_path, conn, monkeypatch):
    # Spółka z zapisami za 2026 bez wpłat, CIT-8 odnotowany 15.04.2027, dziś 10.05.2027. Podatek z CIT-8 100 000 zł,
    # zaliczki niewpłacone 60 000 zł, termin i `odsetki_do` 31.03.2027. Potem wpłata `zaliczka_cit` 10 000 zł z datą
    # 05.05.2027, czyli po `odsetki_do`. Wpłata dzieli się przez `_podzial_wplat_po_zeznaniu` na odsetki i zaległość,
    # więc część idzie na odsetki z zaliczek. Oczekiwane, do grosza: spadek dopłaty (z tytułu odsetek z zaliczek)
    # i spadek kwoty odsetek w pozycji zaliczek razem równają się 10 000 zł. Wartości odsetek nie liczę ręcznie, bo
    # zależą od stawki z configu, więc test sprawdza zachowanie względne, a nie stałą kwotę.
    _spolka_zaliczki_cit_2026_bez_wplat(monkeypatch)
    _ewidencja_cit_stub(monkeypatch, podatek="100000.00")
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-04-15", okres="2026")
    cfg = _cfg_spolki(tmp_path)
    dzisiaj = date(2027, 5, 10)

    przed, _ = uslugi_zaleglosci._zalegle_zaliczki_cit(cfg, conn, dzisiaj)
    odsetki_przed = next(z for z in przed if z.czego_brak == "odsetki")
    doplata_przed = next(z for z in przed if z.obowiazek == "Dopłata CIT-8")

    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) VALUES ('zaliczka_cit', '2027-05-05', '2026-12', '10000.00')"
    )
    conn.commit()

    po, _ = uslugi_zaleglosci._zalegle_zaliczki_cit(cfg, conn, dzisiaj)
    odsetki_po = next(z for z in po if z.czego_brak == "odsetki")
    doplata_po = next(z for z in po if z.obowiazek == "Dopłata CIT-8")

    spadek_dopłaty = doplata_przed.brakuje - doplata_po.brakuje
    spadek_odsetek = _odsetki_pozycji(odsetki_przed, dzisiaj) - _odsetki_pozycji(odsetki_po, dzisiaj)
    assert spadek_dopłaty + spadek_odsetek == Decimal("10000.00")


def test_wplata_odsetek_zaliczek_cit_zmniejsza_tylko_pozycje_odsetek(tmp_path, conn, monkeypatch):
    # Te same dane co wyżej, potem wpłata `odsetki_zaliczek_cit` 2 000 zł z okresem 2026-12. Dopłata CIT-8 się nie
    # zmienia, bo odsetki nie są podatkiem, a pozycja odsetek maleje o 2 000 zł. Bez poprawki wpłata tego rodzaju
    # nie jest brana pod uwagę i pozycja odsetek nie maleje.
    _spolka_zaliczki_cit_2026_bez_wplat(monkeypatch)
    _ewidencja_cit_stub(monkeypatch, podatek="100000.00")
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-04-15", okres="2026")
    cfg = _cfg_spolki(tmp_path)
    dzisiaj = date(2027, 5, 10)

    przed, _ = uslugi_zaleglosci._zalegle_zaliczki_cit(cfg, conn, dzisiaj)
    doplata_przed = next(z for z in przed if z.obowiazek == "Dopłata CIT-8")
    odsetki_przed = next(z for z in przed if z.czego_brak == "odsetki")

    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) "
        "VALUES ('odsetki_zaliczek_cit', '2027-05-05', '2026-12', '2000.00')"
    )
    conn.commit()

    po, _ = uslugi_zaleglosci._zalegle_zaliczki_cit(cfg, conn, dzisiaj)
    doplata_po = next(z for z in po if z.obowiazek == "Dopłata CIT-8")
    odsetki_po = next(z for z in po if z.czego_brak == "odsetki")

    assert doplata_po.brakuje == doplata_przed.brakuje
    assert _odsetki_pozycji(odsetki_przed, dzisiaj) - _odsetki_pozycji(odsetki_po, dzisiaj) == Decimal("2000.00")


def test_wplata_zaliczki_po_odsetki_do_pokrywajaca_zaliczki_zostawia_pozycje_odsetek(tmp_path, conn, monkeypatch):
    # Te same dane co w teście wpłaty po odsetkach, ale wpłata zaliczki 60 000 zł z 05.05.2027 pokrywa całą zaległość
    # zaliczek (60 000 zł) i część odsetek. Pozycja odsetek i tak zostaje, bo na 31.03.2027 zaliczki były niezapłacone.
    # Wpłata dzieli się na odsetki (`na_odsetki`) i zaległość (art. 55 § 2 OP): odsetki pozycji spadają o `na_odsetki`,
    # a dopłata wynosi 100 000 zł minus to, co weszło w zaliczki, czyli 60 000 zł minus `na_odsetki`.
    _spolka_zaliczki_cit_2026_bez_wplat(monkeypatch)
    _ewidencja_cit_stub(monkeypatch, podatek="100000.00")
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-04-15", okres="2026")
    cfg = _cfg_spolki(tmp_path)
    dzisiaj = date(2027, 5, 10)

    przed, _ = uslugi_zaleglosci._zalegle_zaliczki_cit(cfg, conn, dzisiaj)
    naliczone = _odsetki_pozycji(next(z for z in przed if z.czego_brak == "odsetki"), dzisiaj)

    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) VALUES ('zaliczka_cit', '2027-05-05', '2026-12', '60000.00')"
    )
    conn.commit()

    po, _ = uslugi_zaleglosci._zalegle_zaliczki_cit(cfg, conn, dzisiaj)
    odsetki_po = next(z for z in po if z.czego_brak == "odsetki")
    doplata_po = next(z for z in po if z.obowiazek == "Dopłata CIT-8")

    na_odsetki = naliczone - _odsetki_pozycji(odsetki_po, dzisiaj)
    assert na_odsetki > 0
    assert doplata_po.brakuje == Decimal("100000.00") - (Decimal("60000.00") - na_odsetki)


def test_daty_zlozen_okresow_jeden_okres_w_roku_bierze_najwczesniejsze_zlozenie(conn, monkeypatch):
    # Jeden okres 01.01-31.12.2026. Dwa złożenia CIT-8 za rok 2026: 15.04.2027 i 20.03.2027. Gdy okres jest jeden, data
    # dotyczy jego, a z kilku złożeń liczy się najwcześniejsze: 20.03.2027. Ścieżka bez parowania z końcami okresów.
    okresy = [SimpleNamespace(id=1, data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))]
    monkeypatch.setattr(uslugi_zaleglosci.ksiegi_model, "okresy", lambda _conn: okresy)
    for zlozono in ("2027-04-15", "2027-03-20"):
        zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono=zlozono, okres="2026")

    wynik = uslugi_zaleglosci.daty_zlozen_okresow(conn, zlozenia_model.WARUNEK_CIT8)

    assert wynik == {1: date(2027, 3, 20)}


def test_cit8_w_ksiedze_daje_doplate_z_ewidencji_i_odsetki_bez_podmiany_danych(tmp_path):
    # Spółka z przychodem 100 000 zł w marcu 2026 (`_sprzedaz`) i bez wpłat zaliczek. Stawka CIT 9 % (potwierdzona w
    # `_zaloz`): podatek 100 000 × 9 % = 9 000 zł, zaliczka za marzec 9 000 zł, termin 20.04.2026, od tego dnia transza.
    # CIT-8 odnotowany 15.04.2027, dziś 10.05.2027. Termin CIT-8: koniec trzeciego miesiąca po 31.12.2026, czyli
    # 31.03.2027. Dopłata = podatek − zaliczki zapłacone 0 = 9 000 zł, okres 2026-12. Pozycja zaliczek niesie tylko
    # odsetki (brakuje 0), liczone do 31.03.2027. Kwota dopłaty bierze się z `ewidencja_roczna`, nie z atrapy.
    cfg, conn, ids = _zaloz(
        tmp_path, start=date(2026, 1, 1), okresy=(("2026", date(2026, 1, 1), date(2026, 12, 31)),)
    )
    _sprzedaz(conn, date(2026, 3, 15), Decimal("100000"))
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-04-15", okres="2026")
    dzisiaj = date(2027, 5, 10)

    pozycje, _nie_sprawdzono = uslugi_zaleglosci._zalegle_zaliczki_cit(cfg, conn, dzisiaj)

    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=ids["2026"])
    assert ewidencja.podatek_nalezny == Decimal("9000")
    (doplata,) = [z for z in pozycje if z.obowiazek == "Dopłata CIT-8"]
    assert doplata.brakuje == ewidencja.do_zaplaty == Decimal("9000")
    assert (doplata.okres, doplata.termin) == ("2026-12", date(2027, 3, 31))
    (odsetki,) = [z for z in pozycje if z.czego_brak == "odsetki"]
    assert (odsetki.obowiazek, odsetki.brakuje, odsetki.odsetki_do) == ("Zaliczka CIT", Decimal("0"), date(2027, 3, 31))
    assert uslugi_zaleglosci._z_odsetkami(odsetki, dzisiaj).odsetki > 0
