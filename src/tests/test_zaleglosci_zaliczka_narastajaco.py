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

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import pit36l_roczny
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.podatki import zeznanie_plik
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import zasiej_koszt_kpir, zasiej_zbieg_tytulow

NIP = "1122003017"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2027, 1, 1)},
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
        conn, rodzaj="PIT-36L", rok=2027, cel_zlozenia=1, sha256="b" * 64, zobowiazanie=Decimal(podatek)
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
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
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
