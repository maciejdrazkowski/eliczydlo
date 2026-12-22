"""Zaległość zaliczki PIT w `uslugi.zaleglosci` to podatek należny od dochodu od
początku roku z ostatniego miesiąca, którego termin minął (art. 44 ust. 15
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
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty, zeznanie_plik
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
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


def _przygotuj_rok(
    conn: sqlite3.Connection, koszt_lutego: int | None = 2000, zaliczki_sposob: str | None = None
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
        kwota_netto=Decimal("10000"),
        nip_pracodawcow=[],
    )
    if koszt_lutego is not None:
        zasiej_koszt_kpir(conn, "2027-02", koszt_lutego)


def _zaliczki(wynik: uslugi_zaleglosci.Zaleglosci) -> list[uslugi_zaleglosci.Zaleglosc]:
    return [p for p in wynik.pozycje if p.obowiazek.startswith("Zaliczka PIT")]


def test_zaliczka_po_stracie_w_lutym_spada_do_podatku_narastajaco(tmp_path, conn):
    _przygotuj_rok(conn, koszt_lutego=2000)
    cfg = _cfg(tmp_path)

    przed_terminem_lutowym = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 2, 23))
    assert [
        (p.okres, p.termin, p.brakuje) for p in _zaliczki(przed_terminem_lutowym)
    ] == [("2027-01", date(2027, 2, 22), Decimal("1900"))]

    po_terminie_lutowym = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 23))
    # Okres i termin pozycji to pierwszy miesiąc z przekroczonym progiem (styczeń),
    # kwota to podatek narastająco z ostatniego miesiąca z minionym terminem (luty).
    assert [
        (p.okres, p.termin, p.brakuje, p.dni_po_terminie)
        for p in _zaliczki(po_terminie_lutowym)
    ] == [("2027-01", date(2027, 2, 22), Decimal("1520"), 29)]


def test_zaliczka_ponizej_progu_w_ostatnim_terminie_nie_jest_zaleglosc(tmp_path, conn):
    # Strata 9 000 zł w lutym: dochód narastająco 1 000 zł, podatek 190 zł.
    # Zaległość to podatek narastająco na termin minus wpłaty (nie suma zaliczek
    # miesięcznych), więc 190 zł nie przekracza 1 000 zł: wpłacie nic nie podlega.
    _przygotuj_rok(conn, koszt_lutego=9000)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 3, 23))

    assert _zaliczki(wynik) == []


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
    _przygotuj_rok(conn, koszt_lutego=2000, zaliczki_sposob="kwartalne")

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
    # Zaliczki jak wyżej (transze 1 900 zł od 22.02.2027 i 17 100 zł od 20.12.2027). Zeznanie PIT-36L za 2027
    # złożone 10.04.2028, dopłata z zeznania 5 000 zł. Dopłata zdejmuje najstarszą transzę (1 900 zł) i 3 100 zł
    # z późniejszej: zostaje 14 000 zł od 20.12.2027. Odsetki od 20.12.2027 do 10.04.2028 włącznie: 112 dni
    # (11 + 31 + 29 + 31 + 10). Odsetki: 14 000 × 10,50 % × 112 / 365 = 451,07 zł, czyli 451 zł.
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
        ("2027-01", Decimal("14000"), Decimal("451"))
    ]
    # Złożenie bez pliku: podatku z zeznania program nie zna, więc kwota zostaje, a zdanie to mówi.
    assert "Program nie zna podatku z tego zeznania" in _zaliczki(wynik)[0].zdanie


def _zeznanie_z_podatkiem(conn, *, podatek: str, doplata: str) -> None:
    # Zeznanie PIT-36L za 2027 z zapisanym podatkiem, złożone 10.04.2028 tym samym plikiem, i dopłata z tego dnia.
    sha256 = "a" * 64
    zeznanie_plik.zapisz(
        conn, rodzaj="PIT-36L", rok=2027, cel_zlozenia=1, sha256=sha256, zobowiazanie=Decimal(podatek)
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


def test_zaplacony_nizszy_podatek_z_zeznania_zamyka_zaleglosc_zaliczek(tmp_path, conn):
    # Zaliczki 19 000 zł bez wpłat. Podatek w zeznaniu 15 000 zł (np. po IKZE), zapłacony w całości dopłatą.
    # Ponad 15 000 zł nic się nie należy, więc zaległości nie ma. Sama dopłata zostawiała 4 000 zł.
    _przygotuj_rok(conn, koszt_lutego=None)
    _zaksieguj_listopad(conn, "90000")
    _zeznanie_z_podatkiem(conn, podatek="15000", doplata="15000")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    assert _zaliczki(wynik) == []


def test_czesciowa_doplata_nizszego_podatku_zostawia_reszte_podatku_z_zeznania(tmp_path, conn):
    # Podatek z zeznania 15 000 zł, dopłata 5 000 zł: brakuje 10 000 zł. Dopłata zdejmuje transzę 1 900 zł
    # z 22.02.2027 i 3 100 zł z transzy z 20.12.2027, a niższy podatek kolejne 4 000 zł z tej drugiej.
    # Odsetki od 20.12.2027 do 10.04.2028, 112 dni: 10 000 × 10,50 % × 112 / 365 = 322,19 zł, czyli 322 zł.
    _przygotuj_rok(conn, koszt_lutego=None)
    _zaksieguj_listopad(conn, "90000")
    _zeznanie_z_podatkiem(conn, podatek="15000", doplata="5000")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2028, 6, 1))

    assert [(p.okres, p.brakuje, p.odsetki) for p in _zaliczki(wynik)] == [
        ("2027-01", Decimal("10000"), Decimal("322"))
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


def test_zaliczka_sprzed_zakonczenia_zostaje_gdy_miesiac_po_koncu_jest_w_terminarzu(tmp_path, conn):
    # Działalność kończy się 28.02.2027. Dzisiaj 10.05.2027: termin zaliczki za marzec (20.04.2027) już minął,
    # a marzec jest miesiącem po zakończeniu, więc nie ma dla niego zaliczki do policzenia. Odmowa za marzec
    # nie może zerować stanu roku. Ręcznie: styczeń dochód 10 000 zł, luty koszt 2 000 zł, dochód narastająco
    # 8 000 zł, podatek 8 000 × 19 % = 1 520 zł, bez wpłat. Pozycja niesie termin styczniowej zaliczki
    # (22.02.2027) i kwotę 1 520 zł. Od 22.02.2027 do 10.05.2027 to 77 dni po terminie.
    _przygotuj_rok(conn, koszt_lutego=2000)

    wynik = uslugi_zaleglosci.zaleglosci(
        _cfg(tmp_path, koniec=date(2027, 2, 28)), conn, dzisiaj=date(2027, 5, 10)
    )

    assert [(p.okres, p.termin, p.brakuje, p.dni_po_terminie) for p in _zaliczki(wynik)] == [
        ("2027-01", date(2027, 2, 22), Decimal("1520"), 77)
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


def test_zaliczki_cit_bez_wplat_daja_transze_z_wlasnymi_terminami(conn, monkeypatch):
    # Społka, dziś 25.07.2026. Termin zaliczki to 20. dzień następnego miesiąca (art. 25 ust. 1a ustawy o CIT):
    # 20.02, 20.03, 20.04, 20.05, 20.06 (sobota, więc 22.06) i 20.07. Każda transza 10 000 zł ma swój termin.
    _spolka_zaliczki_cit_2026_bez_wplat(monkeypatch)

    pozycje, _nie_sprawdzono = uslugi_zaleglosci._zalegle_zaliczki_cit(None, conn, date(2026, 7, 25))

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


def test_zaliczki_cit_po_cit8_zostaja_a_odsetki_licza_sie_do_zlozenia_albo_konca_terminu(conn, monkeypatch):
    # Te same zaliczki co wyżej, bez wpłat, dziś 10.05.2027. Bez złożenia CIT-8 za 2026 odsetki liczą się do końca
    # jego terminu: 31.03.2027 (środa). Po odnotowaniu CIT-8 15.04.2027 odsetki liczą się do 15.04.2027, a zaległość
    # zostaje w całości, 60 000 zł, bo wpłaty CIT za rok jej nie pokrywają (art. 53a OP).
    _spolka_zaliczki_cit_2026_bez_wplat(monkeypatch)
    dzisiaj = date(2027, 5, 10)

    pozycje, _nie_sprawdzono = uslugi_zaleglosci._zalegle_zaliczki_cit(None, conn, dzisiaj)
    (bez_zlozenia,) = pozycje
    assert bez_zlozenia.odsetki_do == date(2027, 3, 31)

    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-04-15", okres="2026")
    pozycje, _nie_sprawdzono = uslugi_zaleglosci._zalegle_zaliczki_cit(None, conn, dzisiaj)
    (po_zlozeniu,) = pozycje
    assert po_zlozeniu.odsetki_do == date(2027, 4, 15)
    assert po_zlozeniu.brakuje == Decimal("60000")
    assert po_zlozeniu.transze == bez_zlozenia.transze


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
        zaliczki_sposob="kwartalne",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    monkeypatch.setattr(
        uslugi_ryczalt,
        "zaliczka_kwartalna",
        lambda _cfg, _conn, *, rok, kwartal, kurs_euro: SimpleNamespace(
            zaliczka=Decimal("4000"), termin=date(2026, 4, 20)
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
