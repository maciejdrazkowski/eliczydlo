"""Odsetki za zwłokę w `uslugi.zaleglosci` (`Zaleglosc.odsetki`).

Ręcznie: kwota × stawka × dni / 365, dni od dnia po terminie do dnia obliczenia
(art. 53 § 4 OP), do pełnych złotych (art. 63 § 1 OP). Stawka 10,50 % z obwieszczenia
MF (M.P. 2026 poz. 269, pkt 1). Podatki: odsetek nie nalicza się, gdy nie
przekraczają trzykrotności opłaty za polecenie 2,90 zł, czyli 8,70 zł (art. 54 § 1 pkt 5
OP). Składki: próg 1% minimalnego wynagrodzenia (art. 23 ust. 1a ustawy o SUS);
w 2027 r. to 49,50 zł.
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
ZUS_2027 = rejestr_regul.Regula(
    klucz=rejestr_regul.ODSETKI_ZA_ZWLOKE_STAWKA,
    wartosc=Decimal("0.105"),
    obowiazuje_od=date(2027, 1, 1),
    obowiazuje_do=date(2027, 12, 31),
    zrodlo="test: stawka 2027 podstawiona, bo obwieszczenia na 2027 nie ma w ELI (rok 2026)",
    zakres=rejestr_regul.ZAKRES_WEZWANIA,
    podstawy=(rejestr_regul.Podstawa("DU/1997/926", "art. 56 § 1"),),
)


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


def _odsetki(zaleglosc: Zaleglosc, dzisiaj: date) -> tuple[Zaleglosc, list[uslugi_zaleglosci.Nieustalone]]:
    nie_sprawdzono: list[uslugi_zaleglosci.Nieustalone] = []
    wynik = uslugi_zaleglosci._z_odsetkami(zaleglosc, dzisiaj, nie_sprawdzono)
    return wynik, nie_sprawdzono


def test_podatek_10000_zl_przez_31_dni_daje_89_zl():
    # 10 000 × 10,50 % × 31 / 365 = 89,18 zł, po zaokrągleniu 89 zł (art. 63 § 1).
    termin = date(2026, 11, 20)
    wynik, nie = _odsetki(_zaleglosc("Zaliczka PIT-36L", "10000", termin), date(2026, 12, 21))

    assert wynik.odsetki == Decimal("89")
    assert wynik.zdanie.endswith("Odsetki za zwłokę do 21.12.2026: 89,00 zł.")
    assert nie == []


def test_odsetki_ponizej_progu_trzykrotnosci_oplaty_sa_zero():
    # 1000 × 10,50 % × 7 / 365 = 2,01 zł, poniżej 3 × 2,90 = 8,70 zł (art. 54 § 1 pkt 5).
    termin = date(2026, 11, 20)
    wynik, _ = _odsetki(_zaleglosc("VAT", "1000", termin), date(2026, 11, 27))

    assert wynik.odsetki == Decimal("0")
    assert wynik.zdanie == "Zaległość."


def test_odsetki_9_zl_przekraczaja_prog_8_70_zl():
    # 3000 × 10,50 % × 10 / 365 = 8,63 zł, po zaokrągleniu 9 zł > 8,70 zł: naliczone.
    termin = date(2026, 11, 20)
    wynik, _ = _odsetki(_zaleglosc("VAT", "3000", termin), date(2026, 11, 30))

    assert wynik.odsetki == Decimal("9")


def test_brak_kwoty_nie_ma_odsetek():
    termin = date(2026, 11, 20)
    wynik, nie = _odsetki(_zaleglosc("JPK_V7M", None, termin), date(2026, 12, 20))

    assert wynik.odsetki is None
    assert nie == []


@pytest.mark.parametrize(
    ("kwota", "oczekiwane"),
    [("467", "0"), ("472", "50")],
)
def test_skladka_zus_prog_49_50_zl_w_2027(monkeypatch, kwota: str, oczekiwane: str):
    # 2027: 1% minimalnego wynagrodzenia 4950 zł to 49,50 zł. Przez 365 dni stawka
    # 10,50 % daje odsetki = kwota × 10,50 %: 467 zł → 49,035 zł → 49 zł (nie
    # przekracza progu), 472 zł → 49,56 zł → 50 zł (przekracza).
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + (ZUS_2027,))
    termin = date(2026, 12, 31)
    wynik, _ = _odsetki(
        _zaleglosc("ZUS DRA", kwota, termin), date(2027, 12, 31)
    )

    assert wynik.odsetki == Decimal(oczekiwane)


def test_skladka_1000_zl_10_dni_w_2027_bez_odsetek(monkeypatch):
    # 1000 × 10,50 % × 10 / 365 = 2,88 zł, poniżej 49,50 zł.
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + (ZUS_2027,))
    termin = date(2027, 1, 20)
    wynik, _ = _odsetki(_zaleglosc("Składka zdrowotna", "1000", termin), date(2027, 1, 30))

    assert wynik.odsetki == Decimal("0")


def test_brak_stawki_na_dzien_to_odmowa_a_nie_zero():
    # Stawka 2027 nie jest w rejestrze: odsetki nie mogą być zerem ani stawką z 2026.
    termin = date(2027, 2, 22)
    wynik, nie = _odsetki(_zaleglosc("Zaliczka PIT-36L", "1520", termin), date(2027, 3, 23))

    assert wynik.odsetki is None
    assert wynik.zdanie == "Zaległość."
    assert len(nie) == 1
    assert nie[0].obowiazek == "odsetki: Zaliczka PIT-36L"
    assert "odsetki_za_zwloke_stawka" in nie[0].powod
    assert "2027-02-23" in nie[0].powod


def test_stawka_przed_obwieszczeniem_z_2026_to_odmowa():
    # Obwieszczenie ogłoszono 10.03.2026; wcześniejszej stawki program nie zna.
    termin = date(2026, 2, 20)
    wynik, nie = _odsetki(_zaleglosc("VAT", "500", termin), date(2026, 3, 20))

    assert wynik.odsetki is None
    assert "2026-02-21" in nie[0].powod


def test_brak_oplaty_za_polecenie_to_odmowa(monkeypatch):
    bez_oplaty = tuple(
        r for r in rejestr_regul.REGULY if r.klucz != rejestr_regul.OPLATA_ZA_POLECENIE
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", bez_oplaty)
    termin = date(2026, 11, 20)
    wynik, nie = _odsetki(_zaleglosc("VAT", "10000", termin), date(2026, 12, 21))

    assert wynik.odsetki is None
    assert len(nie) == 1
    assert rejestr_regul.OPLATA_ZA_POLECENIE in nie[0].powod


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


def test_zaliczka_w_zaleglosciach_dostaje_odsetki_z_terminu_ostatniego_miesiaca(tmp_path, conn):
    # Dochód stycznia 50 000 zł: podatek 19 % = 9 500 zł. Marzec, termin 20.04.2026
    # (poniedziałek), dziś 30.04.2026: 10 dni. 9 500 × 10,50 % × 10 / 365 = 27,31 zł → 27 zł.
    _zaliczka_liniowca(conn, 2026, "50000")
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 4, 30))

    zaliczki = [p for p in wynik.pozycje if p.obowiazek.startswith("Zaliczka PIT")]
    assert [(p.okres, p.termin, p.brakuje, p.odsetki) for p in zaliczki] == [
        ("2026-03", date(2026, 4, 20), Decimal("9500"), Decimal("27"))
    ]
    assert zaliczki[0].zdanie.endswith("Odsetki za zwłokę do 30.04.2026: 27,00 zł.")


def test_zaliczka_2027_bez_stawki_jest_w_nie_sprawdzono(tmp_path, conn):
    # Luty 2027: strata, podatek narastająco 1 520 zł, termin 22.03.2027. Zaległość
    # jest, odsetek program nie liczy: stawki na 2027 nie ma w rejestrze.
    _zaliczka_liniowca(conn, 2027, "10000")
    zasiej_koszt_kpir(conn, "2027-02", 2000)
    cfg = Konfiguracja(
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

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 23))

    zaliczki = [p for p in wynik.pozycje if p.obowiazek.startswith("Zaliczka PIT")]
    assert [(p.okres, p.brakuje, p.odsetki) for p in zaliczki] == [
        ("2027-02", Decimal("1520"), None)
    ]
    assert "odsetki: Zaliczka PIT-36L" in [n.obowiazek for n in wynik.nie_sprawdzono]
