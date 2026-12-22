"""Odsetki za zwłokę w `uslugi.zaleglosci` (`Zaleglosc.odsetki`).

Ręcznie: kwota × stawka × dni / 365, dni od dnia po terminie do dnia obliczenia
(art. 53 § 4 OP), do pełnych złotych (art. 63 § 1 OP). Stawka 10,50 % z obwieszczenia
MF (M.P. 2026 poz. 269, pkt 1). Podatki: odsetek nie nalicza się, gdy nie
przekraczają trzykrotności opłaty za polecenie 2,90 zł, czyli 8,70 zł (art. 54 § 1 pkt 5
OP). Składki: próg 1% minimalnego wynagrodzenia (art. 23 ust. 1a ustawy o SUS);
w 2027 r. to 49,50 zł.

Brak stawki albo progu to odmowa w `odsetki_odmowa` przy pozycji. Zaległość
zostaje, a `nie_sprawdzono` jest tylko dla tego, czego nie wiadomo, czy istnieje.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi.zaleglosci import Zaleglosc
from tests.conftest import zasiej_koszt_kpir, zasiej_zbieg_tytulow

NIP = "1122003017"
@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zaleglosc(obowiazek: str, brakuje: str | None, termin: date) -> Zaleglosc:
    return Zaleglosc(
        obowiazek=obowiazek,
        czego_brak="wpłata",
        okres="2026-10",
        termin=termin,
        termin_ustawowy=termin,
        dni_po_terminie=0,
        brakuje=None if brakuje is None else Decimal(brakuje),
        zdanie="Zaległość.",
        naprawa="",
    )


def _odsetki(zaleglosc: Zaleglosc, dzisiaj: date) -> Zaleglosc:
    return uslugi_zaleglosci._z_odsetkami(zaleglosc, dzisiaj)


def test_podatek_10000_zl_przez_31_dni_daje_89_zl():
    # 10 000 × 10,50 % × 31 / 365 = 89,18 zł, po zaokrągleniu 89 zł (art. 63 § 1).
    termin = date(2026, 11, 20)
    wynik = _odsetki(_zaleglosc("Zaliczka PIT-36L", "10000", termin), date(2026, 12, 21))

    assert wynik.odsetki == Decimal("89")
    assert wynik.odsetki_odmowa is None
    assert wynik.zdanie.endswith("Odsetki za zwłokę do 21.12.2026: 89,00 zł.")


def test_odsetki_ponizej_progu_trzykrotnosci_oplaty_sa_zero():
    # 1000 × 10,50 % × 7 / 365 = 2,01 zł, poniżej 3 × 2,90 = 8,70 zł (art. 54 § 1 pkt 5).
    termin = date(2026, 11, 20)
    wynik = _odsetki(_zaleglosc("VAT", "1000", termin), date(2026, 11, 27))

    assert wynik.odsetki == Decimal("0")
    assert wynik.zdanie == "Zaległość."


def test_odsetki_9_zl_przekraczaja_prog_8_70_zl():
    # 3000 × 10,50 % × 10 / 365 = 8,63 zł, po zaokrągleniu 9 zł > 8,70 zł: naliczone.
    termin = date(2026, 11, 20)
    wynik = _odsetki(_zaleglosc("VAT", "3000", termin), date(2026, 11, 30))

    assert wynik.odsetki == Decimal("9")


def test_brak_kwoty_nie_ma_odsetek_ani_odmowy():
    termin = date(2026, 11, 20)
    wynik = _odsetki(_zaleglosc("JPK_V7M", None, termin), date(2026, 12, 20))

    assert wynik.odsetki is None
    assert wynik.odsetki_odmowa is None


@pytest.mark.parametrize(
    ("kwota", "oczekiwane"),
    [("467", "0"), ("472", "50")],
)
def test_skladka_zus_prog_49_50_zl_w_2027(kwota: str, oczekiwane: str):
    # 2027: 1% minimalnego wynagrodzenia 4950 zł to 49,50 zł. Przez 365 dni stawka
    # 10,50 % daje odsetki = kwota × 10,50 %: 467 zł → 49,035 zł → 49 zł (nie
    # przekracza progu), 472 zł → 49,56 zł → 50 zł (przekracza).
    termin = date(2026, 12, 31)
    wynik = _odsetki(_zaleglosc("ZUS DRA", kwota, termin), date(2027, 12, 31))

    assert wynik.odsetki == Decimal(oczekiwane)


def test_skladka_1000_zl_10_dni_w_2027_bez_odsetek():
    # 1000 × 10,50 % × 10 / 365 = 2,88 zł, poniżej 49,50 zł.
    termin = date(2027, 1, 20)
    wynik = _odsetki(_zaleglosc("Składka zdrowotna", "1000", termin), date(2027, 1, 30))

    assert wynik.odsetki == Decimal("0")


def test_stawka_przed_obwieszczeniem_z_2026_to_odmowa():
    # Stawka 10,50 % działa od 5.03.2026 (art. 56c OP); wcześniejszej stawki program nie zna, więc
    # pierwszy dzień bez stawki to 21.02.2026 i odsetki to odmowa, a nie zero. Zaległość zostaje.
    termin = date(2026, 2, 20)
    wynik = _odsetki(_zaleglosc("VAT", "500", termin), date(2026, 3, 20))

    assert wynik.odsetki is None
    assert wynik.brakuje == Decimal("500")
    assert "odsetki_za_zwloke_stawka" in wynik.odsetki_odmowa
    assert "2026-02-21" in wynik.odsetki_odmowa
    # C059#3: komunikat mówi, czego brakuje: data wejścia poprzedniej stawki 11 % (MP 2025 poz. 1252 jej nie podaje).
    assert "M.P. 2025 poz. 1252" in wynik.odsetki_odmowa
    assert "Odsetek za zwłokę program nie liczy" in wynik.zdanie


def test_kwota_odsetek_podaje_stawke_i_date_obwieszczenia():
    # C055#4: przy kwocie program mówi, jaką stawką policzył i od kiedy ona obowiązuje (10,50 % od 05.03.2026),
    # oraz że stopa NBP zmienia stawkę od dnia zmiany. Kwota bez zmian: 10 000 zł × 10,50 % × 31 / 365 = 89 zł.
    termin = date(2026, 11, 20)
    wynik = _odsetki(_zaleglosc("Zaliczka PIT-36L", "10000", termin), date(2026, 12, 21))

    assert wynik.odsetki == Decimal("89")
    assert "Stawka 10,50 % od 05.03.2026 (obwieszczenie MF)." in wynik.zdanie
    assert "Stopa lombardowa NBP zmienia stawkę od dnia swojej zmiany" in wynik.zdanie


def test_okno_10_50_zaczyna_sie_5_03_2026_i_liczy_od_pierwszego_dnia():
    # C059#3: stopa lombardowa NBP 4,25 % obowiązuje od 5.03.2026 (art. 56c OP), więc 10,50 % liczy się od tego dnia.
    # Termin 4.03.2026: pierwszy dzień naliczania to 5.03, a dzisiaj 14.03, czyli 10 dni (5-14.03).
    # 10 000 zł × 10,50 % × 10 / 365 = 28,77 zł, po zaokrągleniu 29 zł (art. 63 § 1 OP) > 8,70 zł progu.
    termin = date(2026, 3, 4)
    wynik = _odsetki(_zaleglosc("VAT", "10000", termin), date(2026, 3, 14))

    assert wynik.odsetki == Decimal("29")
    assert wynik.odsetki_odmowa is None
    assert "Stawka 10,50 % od 05.03.2026" in wynik.zdanie


def test_dzien_przed_5_03_2026_nadal_odmowa():
    # Termin 3.03.2026: pierwszy dzień naliczania to 4.03, dla którego program nie ma stawki (11 % bez daty wejścia).
    termin = date(2026, 3, 3)
    wynik = _odsetki(_zaleglosc("VAT", "10000", termin), date(2026, 3, 14))

    assert wynik.odsetki is None
    assert "2026-03-04" in wynik.odsetki_odmowa


def test_brak_oplaty_za_polecenie_to_odmowa(monkeypatch):
    bez_oplaty = tuple(
        r for r in rejestr_regul.REGULY if r.klucz != rejestr_regul.OPLATA_ZA_POLECENIE
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", bez_oplaty)
    termin = date(2026, 11, 20)
    wynik = _odsetki(_zaleglosc("VAT", "10000", termin), date(2026, 12, 21))

    assert wynik.odsetki is None
    assert rejestr_regul.OPLATA_ZA_POLECENIE in wynik.odsetki_odmowa


def _zaliczka_liniowca(conn: sqlite3.Connection, rok: int, przychod_stycznia: str) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(rok, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=rok,
        miesiac=f"{rok}-01",
        data_zdarzenia=date(rok, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal(przychod_stycznia),
        nip_pracodawcow=[],
    )


def _cfg(tmp_path, rok: int) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(rok, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def test_zaliczka_w_zaleglosciach_ma_okres_pierwszego_miesiaca_i_odmowe_przed_stawka(
    tmp_path, conn
):
    # Dochód stycznia 50 000 zł: podatek narastająco 19 % = 9 500 zł, każdy kolejny
    # miesiąc ma ten sam podatek. Próg przekroczony od stycznia, więc okres i termin
    # to styczeń (termin 20.02.2026). Odsetki od 21.02.2026 mają stawkę dopiero od
    # 10.03.2026, więc program odmawia zamiast liczyć stawkę z niewiadomego okresu.
    _zaliczka_liniowca(conn, 2026, "50000")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path, 2026), conn, dzisiaj=date(2026, 4, 30))

    zaliczki = [p for p in wynik.pozycje if p.obowiazek.startswith("Zaliczka PIT")]
    assert [(p.okres, p.termin, p.brakuje) for p in zaliczki] == [
        ("2026-01", date(2026, 2, 20), Decimal("9500"))
    ]
    assert zaliczki[0].odsetki is None
    assert "2026-02-21" in zaliczki[0].odsetki_odmowa
    assert not [n for n in wynik.nie_sprawdzono if n.obowiazek.startswith("odsetki")]


def test_zaliczka_2027_ma_odsetki_z_rejestru_stawek(tmp_path, conn):
    # Styczeń 2027: strata w lutym obniża podatek narastająco do 1 520 zł; termin
    # zaliczki za styczeń to 22.02.2027 (20.02 wypada w sobotę). Od 23.02 do 23.03 to
    # 29 dni: 1 520 × 10,50 % × 29 / 365 = 12,68 zł, po zaokrągleniu 13 zł > 8,70 zł.
    _zaliczka_liniowca(conn, 2027, "10000")
    zasiej_koszt_kpir(conn, "2027-02", 2000)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path, 2027), conn, dzisiaj=date(2027, 3, 23))

    zaliczki = [p for p in wynik.pozycje if p.obowiazek.startswith("Zaliczka PIT")]
    assert [(p.okres, p.brakuje, p.odsetki, p.odsetki_odmowa) for p in zaliczki] == [
        ("2027-01", Decimal("1520"), Decimal("13"), None)
    ]
    assert "Odsetki za zwłokę do 23.03.2027: 13,00 zł." in zaliczki[0].zdanie
    assert not [n for n in wynik.nie_sprawdzono if n.obowiazek.startswith("odsetki")]
