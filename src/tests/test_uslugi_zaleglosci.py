"""Zaległości:
`terminarz.model.wystapienia` i `uslugi.zaleglosci.zaleglosci` na bazie
tymczasowej — każdy test zapisuje wiersze i sprawdza, co z nich wychodzi."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place import lista as place_lista
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.kpir import model as kpir_model
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wplaty
from eliczydlo.podatki import zeznanie_plik
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi.okres_dzialalnosci import sprawdz_okres_nie_po_zakonczeniu
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import (
    PESEL_WLASCICIELA_TESTOWY,
    kontekst_testowy,
    oznacz_podmiot,
    oznacz_profil_vat,
    zasiej_koszt_kpir,
    zasiej_zbieg_tytulow,
    zasiej_zus_wlasciciela,
)
from tests.test_zus_kedu_platnika import _profil_liniowy, _stopa, _wlasciciel_jdg

DZIS = date(2026, 10, 27)


def _cfg(tmp_path, *, status_vat: str = "niezarejestrowany") -> Konfiguracja:
    return Konfiguracja(katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14), "status_vat": status_vat},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profile_vat_od_wrzesnia(conn: sqlite3.Connection) -> None:
    wspolne = dict(forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    podatki_profil.zapisz(conn,
        obowiazuje_od=date(2026, 7, 1),
        obowiazuje_do=date(2026, 8, 31),
        status_vat="niezarejestrowany",
        **wspolne,
    )
    podatki_profil.zapisz(conn, obowiazuje_od=date(2026, 9, 1), status_vat="czynny", **wspolne
    )


def _dra(conn: sqlite3.Connection, okres: str, status: str = "przyjete") -> None:
    zlozenia_model.zapisz(conn,
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        zlozono=f"{okres}-28 10:00",
        status=status,
        zrodlo="recznie",
        okres=okres,
    )


def _jpk_wyslany(conn: sqlite3.Connection,
    okres: str,
    status: str = "przetworzone",
    srodowisko: str = "prod",
) -> None:
    conn.execute("INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, "
        "p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
        "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'v7m.xml', '0', '0', '0', '0', '0', '0')",
        (okres,),
    )
    conn.execute("INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status) "
        "VALUES (?, 'dane_autoryzujace', ?, ?)",
        (okres, srodowisko, status),
    )
    conn.commit()


def _jpk_v7k_zlozony(conn: sqlite3.Connection, okres: str) -> None:
    zlozenia_model.zapisz(conn,
        kanal="inny",
        rodzaj="JPK_V7K",
        zlozono=f"{okres}-25 12:00",
        status="przyjete",
        zrodlo="recznie",
        okres=okres,
    )


def _oplac_wszystko(cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okresy: list[str],
    data_wplaty: date = date(2026, 10, 1),
) -> None:
    for okres in okresy:
        wynik = uslugi_podatki.dane_zaliczki(cfg, conn, okres).wynik
        for rodzaj, kwota in ((wplaty.RODZAJ_SKLADKA_ZDROWOTNA, wynik.skladka_zdrowotna),
            (wplaty.RODZAJ_ZALICZKA_PIT, wynik.zaliczka_biezaca),
        ):
            if kwota > 0:
                wplaty.zapisz(conn, rodzaj=rodzaj, data_wplaty=data_wplaty, okres=okres, kwota=kwota
                )
        if cfg.forma_prawna == "jdg":
            # Składki społeczne właściciela JDG bez osób są za każdy miesiąc (art. 6 ust. 1 pkt 5 ustawy o SUS):
            # płacimy to, co program liczy jako należne (z FP i FS), rodzajem wpłaty składek właściciela.
            naleznosc = uslugi_zus.skladki_spoleczne_jdg_do_zaplaty(cfg, conn, okres)
            if naleznosc > 0:
                wplaty.zapisz(
                    conn,
                    rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
                    data_wplaty=data_wplaty,
                    okres=okres,
                    kwota=naleznosc,
                )


def _klucze(wynik: uslugi_zaleglosci.Zaleglosci, czego_brak: str) -> list[tuple[str, str]]:
    return [(z.obowiazek, z.okres) for z in wynik.pozycje if z.czego_brak == czego_brak]


# --- 1.1 wystapienia ---------------------------------------------------------


def test_wystapienia_reguly_20_od_lipca_do_konca_pazdziernika():
    wynik = terminarz_model.wystapienia(date(2026, 7, 1), date(2026, 10, 31), terminarz_model.REGULA_DRA
    )

    assert [(okres, t.data) for okres, t in wynik] == [
        ("2026-07", date(2026, 8, 20)),
        ("2026-08", date(2026, 9, 21)),  # 20.09.2026 to niedziela
        ("2026-09", date(2026, 10, 20)),
    ]
    assert wynik[1][1].data_ustawowa == date(2026, 9, 20)


def test_wystapienia_puste_gdy_pierwszy_termin_pozniej_niz_do():
    assert terminarz_model.wystapienia(date(2026, 7, 14), date(2026, 8, 19), terminarz_model.REGULA_DRA
    ) == []


# --- 1.2 zaleglosci ----------------------------------------------------------


def test_samo_dra_08_daje_zalegle_dra_07_i_09_oraz_jpk_09(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _dra(conn, "2026-08")
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-08", "2026-09"])

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert _klucze(wynik, "złożenie") == [
        ("ZUS DRA", "2026-07"),
        ("ZUS DRA", "2026-09"),
        ("JPK_V7M", "2026-09"),
    ]
    assert _klucze(wynik, "wpłata") == []
    assert wynik.nie_sprawdzono == ()
    dra_07 = wynik.pozycje[0]
    assert dra_07.termin == date(2026, 8, 20)
    assert dra_07.dni_po_terminie == (DZIS - date(2026, 8, 20)).days
    assert "po terminie" not in dra_07.zdanie or dra_07.dni_po_terminie > 0


def test_po_dopisaniu_dra_i_jpk_lista_pusta(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    for okres in ("2026-07", "2026-08", "2026-09"):
        _dra(conn, okres)
    _jpk_wyslany(conn, "2026-09")
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-08", "2026-09"])

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert wynik.pozycje == ()
    assert wynik.nie_sprawdzono == ()


def test_odrzucone_nie_jest_zlozeniem(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    for okres in ("2026-07", "2026-08"):
        _dra(conn, okres)
    _dra(conn, "2026-09", status="odrzucone")
    _jpk_wyslany(conn, "2026-09", status="odrzucone")
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-08", "2026-09"])

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert _klucze(wynik, "złożenie") == [("ZUS DRA", "2026-09"), ("JPK_V7M", "2026-09")]


def test_brak_wplaty_skladki_zdrowotnej_jest_zaleglosc_z_kwota(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    for okres in ("2026-07", "2026-08", "2026-09"):
        _dra(conn, okres)
    _jpk_wyslany(conn, "2026-09")
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-09"])

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert _klucze(wynik, "wpłata") == [("Składka zdrowotna", "2026-08")]
    pozycja = wynik.pozycje[0]
    nalezna = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08").wynik.skladka_zdrowotna
    assert pozycja.brakuje == nalezna
    assert "wplata dodaj --rodzaj skladka_zdrowotna --okres 2026-08" in pozycja.naprawa


def test_termin_dzisiejszy_nie_jest_zalegly(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    for okres in ("2026-07", "2026-08"):
        _dra(conn, okres)
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-08", "2026-09"])

    # 20.10.2026 to wtorek — termin DRA za wrzesień jest dziś.
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 10, 20))

    assert wynik.pozycje == ()


def test_przed_wrzesniem_brak_jpk_v7m(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 9, 30))

    assert all(z.obowiazek != "JPK_V7M" for z in wynik.pozycje)
    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-08", date(2026, 7, 14)) is False
    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-09", date(2026, 7, 14)) is True


def test_brak_profilu_config_czynny_to_nie_sprawdzono(tmp_path, conn):
    """Brak profili przy configu „czynny": za dni bez profilu odpowiada
    config, więc VAT dotyczy — ale metody z profilu wybrać się nie da, więc
    okresy trafiają do `nie_sprawdzono`, nigdy cicho na tor miesięczny."""
    cfg = _cfg(tmp_path, status_vat="czynny")

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert all(z.obowiazek != "JPK_V7M" for z in wynik.pozycje)
    jpk = [n.okres for n in wynik.nie_sprawdzono if n.obowiazek == "JPK_V7M"]
    assert jpk == ["2026-07", "2026-08", "2026-09"]
    assert all(
        "JPK_V7M" in n.powod for n in wynik.nie_sprawdzono if n.obowiazek == "JPK_V7M"
    )


def test_brak_profilu_config_niezarejestrowany_to_vat_nie_dotyczy(tmp_path, conn):
    """Brak profili przy configu „niezarejestrowany" (domyślnym): config
    odpowiada za okresy sprzed pierwszego profilu, więc VAT nie dotyczy —
    ani pozycji, ani „nie sprawdzono"."""
    cfg = _cfg(tmp_path)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert all(z.obowiazek != "JPK_V7M" for z in wynik.pozycje)
    assert all(n.obowiazek != "JPK_V7M" for n in wynik.nie_sprawdzono)


def test_czysty_odczyt_nie_mutuje_bazy(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    przed = conn.total_changes

    uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert conn.total_changes == przed


def test_kwoty_brakujace_sa_decimal(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert all(isinstance(z.brakuje, Decimal) for z in wynik.pozycje if z.czego_brak == "wpłata"
    )




def _profil_vat(conn: sqlite3.Connection, *, od: date, do: date | None, status_vat: str
) -> None:
    podatki_profil.zapisz(conn,
        obowiazuje_od=od,
        obowiazuje_do=do,
        status_vat=status_vat,
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def test_wysylka_jpk_na_bramke_testowa_nie_zdejmuje_zaleglosci(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    for okres in ("2026-07", "2026-08", "2026-09"):
        _dra(conn, okres)
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-08", "2026-09"])
    _jpk_wyslany(conn, "2026-09", srodowisko="test")

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert _klucze(wynik, "złożenie") == [("JPK_V7M", "2026-09")]
    assert not zlozenia_model.czy_zlozono(conn, kanal="inny", rodzaj="JPK_V7M", okres="2026-09"
    )
    jpk_w_rejestrze = [
        p for p in zlozenia_model.zestawienie(conn, okres="2026-09") if p.kanal == "jpk_v7m"
    ]
    assert jpk_w_rejestrze == []


def test_wysylka_jpk_na_produkcje_zdejmuje_zaleglosc(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    for okres in ("2026-07", "2026-08", "2026-09"):
        _dra(conn, okres)
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-08", "2026-09"])
    _jpk_wyslany(conn, "2026-09", srodowisko="prod")

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert wynik.pozycje == ()
    kanaly = {p.kanal for p in zlozenia_model.zestawienie(conn, okres="2026-09")}
    assert "jpk_v7m" in kanaly


def test_granica_roku_okres_2026_12_ma_termin_w_styczniu_2027(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    dzis = date(2027, 1, 21)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzis)

    dra_12 = next(z for z in wynik.pozycje if (z.obowiazek, z.okres) == ("ZUS DRA", "2026-12"))
    assert dra_12.termin == date(2027, 1, 20)
    assert dra_12.dni_po_terminie == 1
    assert ("Składka zdrowotna", "2026-12") in _klucze(wynik, "wpłata")
    assert not any(z.okres == "2027-01" for z in wynik.pozycje)

    # Wpłata ZA 2026-12 zapisana w styczniu 2027 (sumy liczone po roku okresu).
    _dra(conn, "2026-12")
    _oplac_wszystko(cfg, conn, ["2026-12"], data_wplaty=date(2027, 1, 15))

    po = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzis)

    assert not any(z.okres == "2026-12" for z in po.pozycje)


def test_jpk_za_listopad_przesuniety_przez_swieto_na_28_grudnia(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)

    w_terminie = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 12, 28))
    po = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 12, 29))

    assert ("JPK_V7M", "2026-11") not in _klucze(w_terminie, "złożenie")
    jpk = next(z for z in po.pozycje if (z.obowiazek, z.okres) == ("JPK_V7M", "2026-11"))
    assert jpk.termin_ustawowy == date(2026, 12, 25)
    assert jpk.termin == date(2026, 12, 28)
    assert jpk.dni_po_terminie == 1


def test_data_rozpoczecia_w_polowie_miesiaca_jpk_dotyczy_pierwszego_okresu(tmp_path, conn):
    cfg = _cfg(tmp_path)  # działalność od 2026-07-14
    _profil_vat(conn, od=date(2026, 7, 14), do=None, status_vat="czynny")

    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-07", date(2026, 7, 14)) is True

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 8, 26))

    assert ("JPK_V7M", "2026-07") in _klucze(wynik, "złożenie")
    # Zaliczka i składka lipca liczą formę z 1.07, a profil zaczyna się 14.07, więc
    # te pozycje są „nie sprawdzono"; tu sprawdzamy tylko JPK.
    assert [n for n in wynik.nie_sprawdzono if n.obowiazek == "JPK_V7M"] == []


def test_profil_zmieniony_w_trakcie_miesiaca_liczy_sie_po_pierwszym_i_ostatnim_dniu(tmp_path, conn):
    start = date(2026, 7, 14)
    cfg = _cfg(tmp_path)
    # Rejestracja 15.09: pierwszy dzień września niezarejestrowany, ostatni czynny.
    _profil_vat(conn, od=start, do=date(2026, 9, 14), status_vat="niezarejestrowany")
    _profil_vat(conn, od=date(2026, 9, 15), do=date(2026, 10, 14), status_vat="czynny")
    # Wyrejestrowanie 15.10: pierwszy dzień października czynny, ostatni nie.
    _profil_vat(conn, od=date(2026, 10, 15), do=None, status_vat="niezarejestrowany")

    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-08", start) is False
    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-09", start) is True
    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-10", start) is True
    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-11", start) is False


def test_vat_nalezny_bez_wplaty_to_zaleglosc_z_kwota_a_wplata_ja_zdejmuje(tmp_path, conn, monkeypatch
):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    for okres in ("2026-07", "2026-08", "2026-09"):
        _dra(conn, okres)
    _jpk_wyslany(conn, "2026-09")
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-08", "2026-09"])
    monkeypatch.setattr(uslugi_zaleglosci.jpk_dane,
        "zbierz",
        lambda conn, okres, *, cfg, korekty: SimpleNamespace(p_51_do_zaplaty=Decimal("230")),
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert _klucze(wynik, "wpłata") == [("VAT", "2026-09")]
    vat = wynik.pozycje[0]
    assert vat.brakuje == Decimal("230")
    assert vat.termin == date(2026, 10, 26)
    assert "wplata dodaj --rodzaj vat --okres 2026-09" in vat.naprawa

    wplaty.zapisz(conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2026, 10, 20),
        okres="2026-09",
        kwota=Decimal("100"),
    )
    assert uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS).pozycje[0].brakuje == Decimal("130"
    )

    wplaty.zapisz(conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2026, 10, 21),
        okres="2026-09",
        kwota=Decimal("130"),
    )
    assert uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS).pozycje == ()


def test_wyjatek_z_dane_zaliczki_to_nie_sprawdzono_z_typem_wyjatku(tmp_path, conn, monkeypatch):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)

    def odmowa(cfg, conn, okres):
        raise RuntimeError(f"brak stawek dla {okres}")

    monkeypatch.setattr(uslugi_podatki, "dane_zaliczki", odmowa)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    zaliczka = [n for n in wynik.nie_sprawdzono if n.obowiazek.startswith("Zaliczka PIT")]
    assert [n.okres for n in zaliczka] == ["2026-07", "2026-08", "2026-09"]
    assert all("RuntimeError: brak stawek dla" in n.powod for n in zaliczka)
    # Składka zdrowotna nie zależy od zaliczki (art. 81 ust. 2c): za lipiec jest pozycja albo odmowa, nie cisza.
    assert any(
        z.obowiazek == uslugi_zaleglosci.OBOWIAZEK_SKLADKA_ZDROWOTNA and z.okres == "2026-07" for z in wynik.pozycje
    ) or any(
        n.obowiazek == uslugi_zaleglosci.OBOWIAZEK_SKLADKA_ZDROWOTNA and n.okres == "2026-07"
        for n in wynik.nie_sprawdzono
    )
    # Złożenia DRA i JPK są sprawdzane niezależnie od wyliczenia kwot.
    assert all(
        z.czego_brak == "złożenie"
        for z in wynik.pozycje
        if z.obowiazek != uslugi_zaleglosci.OBOWIAZEK_SKLADKA_ZDROWOTNA
    )
    assert ("ZUS DRA", "2026-07") in _klucze(wynik, "złożenie")


def test_wyjatek_z_jpk_zbierz_to_nie_sprawdzono_a_nie_zaleglosc_vat(tmp_path, conn, monkeypatch):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    for okres in ("2026-07", "2026-08", "2026-09"):
        _dra(conn, okres)
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-08", "2026-09"])

    def awaria(conn, okres, *, cfg, korekty):
        raise ValueError("rejestr VAT niespójny")

    monkeypatch.setattr(uslugi_zaleglosci.jpk_dane, "zbierz", awaria)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert wynik.nie_sprawdzono == (uslugi_zaleglosci.Nieustalone("2026-09", "wpłata VAT", "wpłata VAT: ValueError: rejestr VAT niespójny"
        ),
    )
    assert _klucze(wynik, "wpłata") == []
    assert _klucze(wynik, "złożenie") == [("JPK_V7M", "2026-09")]


def test_dra_zlozone_bez_wplat_daje_pelna_liste_na_27_10_2026(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    for okres in ("2026-07", "2026-08", "2026-09"):
        _dra(conn, okres)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert [(z.obowiazek, z.czego_brak, z.okres, z.termin) for z in wynik.pozycje] == [
        ("Składka zdrowotna", "wpłata", "2026-07", date(2026, 8, 20)),
        ("Składka zdrowotna", "wpłata", "2026-08", date(2026, 9, 21)),
        ("Składka zdrowotna", "wpłata", "2026-09", date(2026, 10, 20)),
        ("JPK_V7M", "złożenie", "2026-09", date(2026, 10, 26)),
    ]
    assert wynik.nie_sprawdzono == ()


# --- 1.3 Skrzynka, Pulpit, CLI: jedna funkcja --------------------------------


def test_skrzynka_i_pulpit_pokazuja_te_same_zaleglosci(tmp_path, conn):
    from eliczydlo.uslugi import pulpit as uslugi_pulpit
    from eliczydlo.uslugi import skrzynka as uslugi_skrzynka

    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _dra(conn, "2026-08")
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-08", "2026-09"])

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)
    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZIS)
    pulpit = uslugi_pulpit.dane_pulpitu(cfg, conn, 2026, dzisiaj=DZIS)

    zalegle = [p for p in skrzynka.pozycje if p.identyfikator.startswith("zalegle:")]
    assert [p.tytul for p in zalegle] == [
        "Po terminie: ZUS DRA za 2026-07",
        "Po terminie: ZUS DRA za 2026-09",
        "Po terminie: JPK_V7M za 2026-09",
    ]
    assert all(p.waga == "Wysoki" and p.kategoria == "Terminy" for p in zalegle)
    assert zalegle[0].termin_tekst == "Po terminie od 68 dni"
    assert pulpit.zaleglosci == wynik
    assert [p.zdanie for p in zalegle] == [z.zdanie for z in wynik.pozycje]


def test_cli_zaleglosci_wypisuje_to_samo_co_usluga(tmp_path, capsys):
    from eliczydlo.__main__ import main
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import kontekst_testowy

    plik = inicjacja.zaloz_podmiot(tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie podmiotu"),
        nip="1122003017",
        nazwa="Testowy Podmiot",
        data_rozpoczecia=date(2026, 7, 14),
        forma_prawna="jdg",
    ).plik_config

    assert main(["--config", str(plik), "rozliczenie", "zaleglosci", "--na-dzien", "2026-10-27"]) == 0
    wyjscie = capsys.readouterr().out

    assert "ZUS DRA za 2026-07: czego brakuje: złożenie, po terminie 68 dni" in wyjscie
    assert "ZUS DRA za 2026-09: czego brakuje: złożenie, po terminie 7 dni" in wyjscie

    assert main(["--config", str(plik), "rozliczenie", "skrzynka", "--na-dzien", "2026-10-27"]) == 0
    skrzynka = capsys.readouterr().out
    assert "Po terminie: ZUS DRA za 2026-07" in skrzynka


def test_cli_zaleglosci_pokazuje_odsetki_i_odmowe_odsetek(tmp_path, capsys, monkeypatch):
    # Wydruk CLI bierze zdania z `Zaleglosc.zdanie`; odsetki i odmowa są w tym zdaniu, więc
    # CLI pokazuje to samo co usługa. Zaległości podstawione, bo sama kwota zaległości
    # wymaga wpłaty ZA okres, a tu chodzi o wydruk.
    from eliczydlo.__main__ import main
    from eliczydlo.uslugi import inicjacja
    from eliczydlo.uslugi.zaleglosci import Zaleglosc, Zaleglosci
    from tests.conftest import kontekst_testowy

    plik = inicjacja.zaloz_podmiot(tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie podmiotu"),
        nip="1122003017",
        nazwa="Testowy Podmiot",
        data_rozpoczecia=date(2026, 7, 14),
        forma_prawna="jdg",
    ).plik_config

    def zaleglosc(brakuje: str, termin: date) -> Zaleglosc:
        return Zaleglosc(
            obowiazek="Zaliczka PIT-36L",
            czego_brak="wpłata",
            okres="2026-10",
            termin=termin,
            termin_ustawowy=termin,
            dni_po_terminie=0,
            brakuje=Decimal(brakuje),
            zdanie="Zaliczka PIT-36L za 2026-10: w ewidencji wpłat brakuje.",
            naprawa="",
        )

    z_odsetkami = uslugi_zaleglosci._z_odsetkami(zaleglosc("10000", date(2026, 11, 20)), date(2026, 12, 21))
    # Termin przed 8.05.2025: brak okna stawki w rejestrze, więc odsetki to odmowa.
    bez_stawki = uslugi_zaleglosci._z_odsetkami(zaleglosc("500", date(2025, 5, 6)), date(2026, 3, 20))
    wynik = Zaleglosci(na_dzien=date(2026, 12, 21), pozycje=(z_odsetkami, bez_stawki), nie_sprawdzono=())
    monkeypatch.setattr(uslugi_zaleglosci, "zaleglosci", lambda cfg, conn, *, dzisiaj=None: wynik)

    assert main(["--config", str(plik), "rozliczenie", "zaleglosci", "--na-dzien", "2026-12-21"]) == 0
    wyjscie = capsys.readouterr().out

    assert "Odsetki za zwłokę do 21.12.2026: 89,00 zł." in wyjscie
    assert "Odsetek za zwłokę program nie liczy" in wyjscie


def test_cli_zaleglosci_zla_data_to_czytelny_blad(tmp_path, capsys):
    from eliczydlo.__main__ import main
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import kontekst_testowy

    plik = inicjacja.zaloz_podmiot(tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie podmiotu"),
        nip="1122003017",
        nazwa="Testowy Podmiot",
        data_rozpoczecia=date(2026, 7, 14),
        forma_prawna="jdg",
    ).plik_config

    assert main(["--config", str(plik), "rozliczenie", "zaleglosci", "--na-dzien", "27.10.2026"]) == 1

    assert "Niepoprawna data w --na-dzien: '27.10.2026'" in capsys.readouterr().err


# --- 1.4 / 1.5 terminy roczne i status VAT -----------------------------------


def test_roczne_terminy_kpir_maja_daty_z_przepisow():
    przesuwane, nieprzesuwane = terminarz_model.roczne_kpir(
        date(2026, 10, 27), jpk_za_rok=None, forma_zeznania="liniowy"
    )

    # Wniosek RZS-R za 2026: zeznanie do 30.04.2027, miesiąc później to 30.05 (niedziela), więc 31.05.
    assert [d for d, _ in przesuwane] == [date(2027, 4, 30), date(2027, 5, 20), date(2027, 5, 31)]
    assert [d for d, _ in nieprzesuwane] == [date(2026, 12, 31), date(2027, 1, 14)]
    assert przesuwane[0][1] == "Zeznanie PIT-36L za 2026 i wpłata podatku z zeznania"
    assert "w ZUS DRA za kwiecień 2027" in przesuwane[1][1]
    assert "Wniosek o zwrot nadpłaty składki zdrowotnej za 2026" in przesuwane[2][1]


def test_roczne_terminy_po_30_kwietnia_ida_na_nastepny_rok():
    przesuwane, _ = terminarz_model.roczne_kpir(
        date(2027, 5, 1), jpk_za_rok=None, forma_zeznania="liniowy"
    )

    assert [d for d, _ in przesuwane] == [date(2028, 4, 30), date(2027, 5, 20), date(2027, 5, 31)]


def test_roczne_terminy_21_maja_wniosek_za_poprzedni_rok_nie_znika():
    # 21.05.2027: rok DRA przeskakuje na 2028, ale wniosek RZS-R za 2026 wypada 31.05.2027 i ma być na liście.
    # Ręcznie: zeznanie za 2027 30.04.2028 (nieprzesuwane w liście), DRA 20.05.2028, RZS-R za 2026: zeznanie za 2026
    # 30.04.2027 (piątek), miesiąc później 30.05.2027 (niedziela), więc 31.05.2027 (poniedziałek).
    # Stara wersja liczyła wniosek z roku DRA minus 1 i dawała 2.06.2028 zamiast 31.05.2027.
    przesuwane, _ = terminarz_model.roczne_kpir(date(2027, 5, 21), jpk_za_rok=None, forma_zeznania="liniowy")

    assert [d for d, _ in przesuwane] == [date(2028, 4, 30), date(2028, 5, 20), date(2027, 5, 31)]
    assert "za 2026" in przesuwane[2][1]


def test_pit36l_za_2027_wypada_2_05_2028():
    """30.04.2028 to niedziela, 1.05 to święto, więc zeznanie upływa 2.05.2028 (wtorek)."""
    przesuwane, _ = terminarz_model.roczne_kpir(
        date(2028, 1, 1), jpk_za_rok=None, forma_zeznania="liniowy"
    )

    assert terminarz_model.przesun_na_dzien_roboczy(przesuwane[0][0]) == date(2028, 5, 2)


def test_terminarz_jdg_ma_osobne_dra_pit_i_roczne(tmp_path, conn):
    from eliczydlo.uslugi import skrzynka as uslugi_skrzynka

    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)

    opisy = [t.opis for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, DZIS)]

    assert any(o.startswith("ZUS DRA i składka zdrowotna") for o in opisy)
    assert any(o.startswith("Zaliczka PIT-36L") for o in opisy)
    assert any(o.startswith("Zeznanie PIT-36L za 2026") for o in opisy)
    assert any(o.startswith("Roczne rozliczenie składki zdrowotnej") for o in opisy)
    assert any(o.startswith("Wniosek o zwrot nadpłaty składki zdrowotnej") for o in opisy)
    assert any(o.startswith("Spis z natury") for o in opisy)
    assert any(o.startswith("Wycena spisu z natury") for o in opisy)
    assert any(o.startswith("JPK_V7") for o in opisy)


def test_przed_wrzesniem_terminarz_nie_ma_jpk_v7m(tmp_path, conn):
    from eliczydlo.uslugi import skrzynka as uslugi_skrzynka

    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)

    # 2026-08-10: najbliższy JPK dotyczyłby okresu 2026-07 (niezarejestrowany).
    przed = [t.opis for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2026, 8, 10))]
    # 2026-09-10: najbliższy termin 25.09 dotyczy okresu 2026-08 (jeszcze nie czynny).
    sierpien = [t.opis for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2026, 9, 10))]
    # 2026-10-10: termin 26.10 (25.10 to niedziela) dotyczy okresu 2026-09 (czynny).
    po = [t.opis for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2026, 10, 10))]

    assert not any(o.startswith("JPK_V7") for o in przed)
    assert not any(o.startswith("JPK_V7") for o in sierpien)
    assert any(o.startswith("JPK_V7") for o in po)


def test_terminarz_podmiotu_ma_tpr_tylko_przy_sprzedazy_tp(tmp_path, conn, monkeypatch):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
    from eliczydlo.uslugi import tpr as uslugi_tpr

    cfg = _cfg(tmp_path)
    dzien = date(2027, 11, 1)

    bez_tp = [t.opis for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzien)]
    monkeypatch.setattr(uslugi_tpr, "lata_ze_znacznikiem_tp", lambda _conn: [2026])
    z_tp = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzien)

    assert not any(o.startswith("Informacja TPR") for o in bez_tp)
    tpr = [t for t in z_tp if t.opis.startswith("Informacja TPR za 2026")]
    assert len(tpr) == 1
    assert tpr[0].data == date(2027, 11, 30)


# --- 1.6 składka zdrowotna po terminie ---------------------------------------


def test_skladka_nieoplacona_po_terminie_ma_flage(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    po = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08", dzisiaj=date(2026, 9, 25))
    w_terminie = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08", dzisiaj=date(2026, 9, 21))
    przed = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08", dzisiaj=date(2026, 9, 1))

    assert po.status_platnosci == "Nieopłacone"
    # termin 21.09.2026 (20.09 to niedziela)
    assert po.status_z_flaga == "Nieopłacone — po terminie od 4 dni"
    assert w_terminie.status_z_flaga == "Nieopłacone"
    assert przed.status_z_flaga == "Nieopłacone"
    assert po.miesiace[0].status_z_flaga == "Nieopłacone — po terminie od 4 dni"


def test_skladka_oplacona_nie_jest_po_terminie(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    wplaty.zapisz(conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 9, 15),
        okres="2026-08",
        kwota=Decimal("432.54"),
    )

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08", dzisiaj=date(2026, 10, 27))

    assert dane.status_platnosci == "Opłacone"
    assert dane.status_z_flaga == "Opłacone"


def _profil_kwartalny(conn: sqlite3.Connection) -> None:
    podatki_profil.zapisz(conn,
        obowiazuje_od=date(2026, 7, 1),
        status_vat="czynny",
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _rejestr_z_vat_miesiecznym_i_kwartalnym(monkeypatch) -> None:
    """Miesięczny P_51 (230) i kwartalny P_51 (500) sytuują się tak, że
    liczenie VAT miesięcznie dałoby INNE pozycje niż kwartalne: wpłata
    500 za kwartał zamyka zaległość tylko przy liczeniu kwartalnym."""
    monkeypatch.setattr(
        uslugi_zaleglosci.jpk_dane,
        "zbierz",
        lambda conn, okres, *, cfg, korekty: SimpleNamespace(p_51_do_zaplaty=Decimal("230")),
    )
    monkeypatch.setattr(
        uslugi_zaleglosci.jpk_dane,
        "zbierz_kwartal",
        lambda conn, okres, *, cfg, korekty: SimpleNamespace(
            kwartal_dane=SimpleNamespace(p_51_do_zaplaty=Decimal("500"))
        ),
    )


def test_profil_kwartalny_vat_i_jpk_to_nie_sprawdzono_a_nie_zaleglosc(tmp_path, conn, monkeypatch):
    cfg = _cfg(tmp_path)
    _profil_kwartalny(conn)
    _rejestr_z_vat_miesiecznym_i_kwartalnym(monkeypatch)
    for okres in ("2026-07", "2026-08", "2026-09"):
        _dra(conn, okres)
        # Złożenie JPK_V7K miesiąc po miesiącu jest sprawdzane jako pozycja,
        # więc bez zasiania test widziałby zaległość złożenia, nie wpłatę.
        _jpk_v7k_zlozony(conn, okres)
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-08", "2026-09"])
    # Jedyna wpłata VAT za kwartał (500), do 25.10, na okres września.
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_VAT, data_wplaty=date(2026, 10, 1),
        okres="2026-09", kwota=Decimal("500"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert wynik.pozycje == ()
    # Miesiące 1 i 2 kwartału: ani pozycji, ani nie_sprawdzono — wpłata
    # w tych miesiącach NIE istnieje (art. 103 ust. 2 ustawy o VAT, jedna
    # wpłata za kwartał). Miesiąc 3: pełna kontrola kwoty z
    # `zbierz_kwartal`; rejestr kwartału pusty, więc zero należnego przy
    # zerowej wpłacie to zgodność, nie brak wiedzy.
    assert wynik.nie_sprawdzono == ()


def _zasiej_kwartal_bez_wplat(cfg: Konfiguracja, conn: sqlite3.Connection) -> None:
    _profil_kwartalny(conn)
    for okres in ("2026-07", "2026-08", "2026-09"):
        _dra(conn, okres)
        _jpk_v7k_zlozony(conn, okres)
    _oplac_wszystko(cfg, conn, ["2026-07", "2026-08", "2026-09"])


def test_kwartal_bez_wplaty_to_jedna_zaleglosc_w_miesiacu_3_z_kwota_i_terminem(
    tmp_path, conn, monkeypatch
):
    """Należne P_51 kwartału to 500 (literał, nie wynik testowanej funkcji).
    Bez wpłaty powstaje JEDNA pozycja „VAT (kwartał)” za wrzesień: kwota 500,
    termin 26.10.2026 (25.10 to niedziela, więc przesunięcie na dzień roboczy;
    art. 103 ust. 2 ustawy o VAT). Miesiące 1 i 2 nie dają pozycji VAT, mimo
    że miesięczny P_51 wynosi 230."""
    cfg = _cfg(tmp_path)
    _zasiej_kwartal_bez_wplat(cfg, conn)
    _rejestr_z_vat_miesiecznym_i_kwartalnym(monkeypatch)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    vat = [z for z in wynik.pozycje if z.obowiazek.startswith("VAT")]
    assert len(vat) == 1
    zaleglosc = vat[0]
    assert zaleglosc.obowiazek == "VAT (kwartał)"
    assert zaleglosc.okres == "2026-09"
    assert zaleglosc.termin == date(2026, 10, 26)
    assert zaleglosc.termin_ustawowy == date(2026, 10, 25)
    assert zaleglosc.dni_po_terminie == 1
    assert zaleglosc.brakuje == Decimal("500")
    assert wynik.nie_sprawdzono == ()


def test_kwartal_wyjatek_przy_liczeniu_wplaty_to_nie_sprawdzono_nie_zaleglosc(
    tmp_path, conn, monkeypatch
):
    cfg = _cfg(tmp_path)
    _zasiej_kwartal_bez_wplat(cfg, conn)

    def uszkodzony_rejestr(conn, okres, *, cfg, korekty):
        raise RuntimeError("uszkodzony rejestr")

    monkeypatch.setattr(uslugi_zaleglosci.jpk_dane, "zbierz_kwartal", uszkodzony_rejestr)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert [z for z in wynik.pozycje if z.obowiazek.startswith("VAT")] == []
    assert [(n.okres, n.obowiazek) for n in wynik.nie_sprawdzono] == [("2026-09", "wpłata VAT")]
    assert "JPK_V7K" in wynik.nie_sprawdzono[0].powod


def test_profil_kwartalny_nie_wylacza_miesiecznych_obowiazkow_kpir(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil_kwartalny(conn)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    # DRA i składka zdrowotna to cykl miesięczny niezależnie od częstotliwości JPK.
    assert ("ZUS DRA", "2026-08") in _klucze(wynik, "złożenie")
    assert ("Składka zdrowotna", "2026-08") in _klucze(wynik, "wpłata")


def _nalezne_narastajaco(monkeypatch, tabela: dict[str, str]) -> None:
    """Podstawia PODATEK NARASTAJĄCO od początku roku (`zaliczka_narastajaco`)
    z `tabela` (okres -> kwota, brak = 0), tak jak czyta go zaległość po K2.20.
    Wartości w tabeli nie maleją, więc to ten sam przypadek co wcześniejsza suma
    należnych. Wpłaty i próg liczy prawdziwa usługa na prawdziwej ewidencji."""

    def dane(cfg, conn, okres):
        return SimpleNamespace(
            wynik=SimpleNamespace(
                skladka_zdrowotna=Decimal("0"),
                zaliczka_narastajaco=Decimal(tabela.get(okres, "0")),
            )
        )

    monkeypatch.setattr(uslugi_zaleglosci.uslugi_podatki, "dane_zaliczki", dane)


def _pozycje_zaliczki(wynik: uslugi_zaleglosci.Zaleglosci) -> list[uslugi_zaleglosci.Zaleglosc]:
    return [z for z in wynik.pozycje if z.obowiazek == "Zaliczka PIT-36L"]


def _pozycje_zaliczki_wszystkie(wynik: uslugi_zaleglosci.Zaleglosci,
) -> list[uslugi_zaleglosci.Zaleglosc]:
    """Pozycje zaliczki PIT niezależnie od nazwy (bez profilu: „Zaliczka PIT”)."""
    return [z for z in wynik.pozycje if z.obowiazek.startswith("Zaliczka PIT")]


# Art. 44 ust. 15 ustawy o PIT: różnica (suma zaliczek należnych minus zaliczki
# wpłacone od początku roku) do 1000 zł włącznie nie podlega wpłacie, powyżej
# — cała różnica. Jedna pozycja na rok, bez podwójnego liczenia.
DZIS_PO_DWOCH = date(2026, 10, 1)  # po terminie tylko zaliczki za 07 i 08


def test_zaliczka_do_1000_zl_narastajaco_nie_jest_zalegla(tmp_path, conn, monkeypatch):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2026-07": "300", "2026-08": "600", "2026-09": "900"})

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert _pozycje_zaliczki(wynik) == []


def test_zaliczka_powyzej_1000_zl_narastajaco_to_cala_roznica(tmp_path, conn, monkeypatch):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    # 1000 zł w sierpniu to jeszcze brak zaległości (próg włącznie).
    _nalezne_narastajaco(monkeypatch, {"2026-07": "500", "2026-08": "1000", "2026-09": "1500"})

    pozycje = _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS))

    assert [(z.okres, z.brakuje, z.czego_brak) for z in pozycje] == [
        ("2026-09", Decimal("1500"), "wpłata")
    ]
    assert pozycje[0].termin == date(2026, 10, 20)
    assert "wplata dodaj --rodzaj zaliczka_pit --okres 2026-09" in pozycje[0].naprawa


def test_zaliczka_dwa_miesiace_po_800_to_jedna_pozycja_1600(tmp_path, conn, monkeypatch):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2026-07": "800", "2026-08": "1600"})

    pozycje = _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS_PO_DWOCH))

    assert [(z.okres, z.brakuje) for z in pozycje] == [("2026-08", Decimal("1600"))]


def test_zaliczka_ciag_nie_liczy_tej_samej_zlotowki_dwa_razy(tmp_path, conn, monkeypatch):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2026-07": "800", "2026-08": "1600", "2026-09": "2400"})

    pozycje = _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS))

    # Jedna pozycja: okres = początek ciągu, kwota = różnica na ostatni miesiąc.
    assert [(z.okres, z.brakuje) for z in pozycje] == [("2026-08", Decimal("2400"))]
    assert pozycje[0].termin == date(2026, 9, 21)


def _wplata_zaliczki(conn, dzien: date, okres: str, kwota: str) -> None:
    wplaty.zapisz(conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=dzien,
        okres=okres,
        kwota=Decimal(kwota),
    )


def test_zaliczka_wplata_po_terminie_zmniejsza_zaleglosc_ale_jej_nie_zdejmuje(tmp_path, conn, monkeypatch
):
    # 21.09 mija termin sierpnia: wpłacie podlegało 1600 zł. Wpłata 700 zł
    # 25.09 nie cofa obowiązku — zalega 900 zł, mimo że 900 <= 1000.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2026-07": "800", "2026-08": "1600"})
    assert _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS_PO_DWOCH))

    _wplata_zaliczki(conn, date(2026, 9, 25), "2026-08", "700")

    pozycje = _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS_PO_DWOCH))
    assert [(z.okres, z.brakuje) for z in pozycje] == [("2026-08", Decimal("900"))]

    _wplata_zaliczki(conn, date(2026, 9, 26), "2026-08", "900")
    assert _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS_PO_DWOCH)) == []


def test_zaliczka_wplata_przed_terminem_obnizajaca_do_progu_nie_daje_zaleglosci(tmp_path, conn, monkeypatch
):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2026-07": "800", "2026-08": "1600"})
    # Termin sierpnia: 21.09. Wpłata 20.09: na dzień terminu 1600 - 700 = 900.
    _wplata_zaliczki(conn, date(2026, 9, 20), "2026-08", "700")

    assert _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS_PO_DWOCH)) == []


# --- strata na prawdziwej bazie: KPiR -> silnik -> zaległość -----------------
#
# Bez stubów `dane_zaliczki`: wpisy KPiR przechodzą przez silnik miesięczny, a
# jego `zaliczki_nalezne_narastajaco` trafia do zaległości. Liniowy 19 %, bez
# składki zdrowotnej (brak wpłat, odliczenie 0). Kwoty liczone ręcznie w testach.


def _przychod(conn: sqlite3.Connection, miesiac: str, kwota: str) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=miesiac,
        data_zdarzenia=date.fromisoformat(f"{miesiac}-10"),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def _kpir_1900_i_strata(conn: sqlite3.Connection) -> None:
    """VIII dochód 10 000 (podatek 1 900 = zaliczka 1 900), IX koszt 13 000:
    dochód narastająco −3 000, podatek i zaliczka 0, a suma należnych 1 900."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _przychod(conn, "2026-08", "10000")
    zasiej_koszt_kpir(conn, "2026-09", 13000)


def _silnik_policzyl_zaliczke(wynik: uslugi_zaleglosci.Zaleglosci) -> None:
    """`zaleglosci` łapie wyjątek z silnika do `nie_sprawdzono`, więc test łańcucha
    musi wykluczyć, że zaliczka w ogóle nie została policzona."""
    assert [n for n in wynik.nie_sprawdzono if n.obowiazek.startswith("Zaliczka PIT")] == []


def test_strata_po_dochodzie_nie_zdejmuje_wymagalnej_zaliczki_sierpnia(tmp_path, conn):
    # VIII: zaliczka 1 900, termin za sierpień przesunięty na poniedziałek 21.09.
    # IX: dochód narastająco −3 000, podatek i zaliczka 0. Zaliczka za VIII minęła niezapłacona 21.09,
    # więc jest wymagalna (art. 51 § 2 OP); strata w IX jej nie cofa. Zaległość 1 900 od 21.09.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _kpir_1900_i_strata(conn)

    silnik = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-09").wynik
    assert (silnik.zaliczki_nalezne_narastajaco, silnik.zaliczka_biezaca) == (
        Decimal("1900"),
        Decimal("0"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)
    _silnik_policzyl_zaliczke(wynik)
    assert [(z.okres, z.brakuje, z.termin) for z in _pozycje_zaliczki(wynik)] == [
        ("2026-08", Decimal("1900"), date(2026, 9, 21))
    ]


def test_wplata_po_terminie_zmniejsza_zaleglosc_przed_terminem_straty(tmp_path, conn):
    # Wpłata 700 zł ZA VIII dnia 25.09 (po terminie 21.09) nie cofa obowiązku:
    # 1 900 − 700 = 1 200. Dzień 26.09, termin IX (20.10) jeszcze nie minął, więc
    # ostatnim miesiącem z minionym terminem jest VIII i to on daje kwotę. Po 20.10 kwota
    # byłaby podatkiem narastająco za IX (0), jak w teście wyżej.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _kpir_1900_i_strata(conn)
    _wplata_zaliczki(conn, date(2026, 9, 25), "2026-08", "700")

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 9, 26))
    _silnik_policzyl_zaliczke(wynik)
    assert [(z.okres, z.brakuje, z.termin) for z in _pozycje_zaliczki(wynik)] == [
        ("2026-08", Decimal("1200"), date(2026, 9, 21))
    ]


def test_strata_w_srodku_roku_pod_progiem_nie_daje_zaleglosci_a_grudzien_tak(tmp_path, conn):
    # Przykład pod progiem na bazie: VIII +5 000 (zaliczka 950), IX −8 000 (dochód −3 000,
    # zaliczka 0, suma 950), X +5 000 (dochód 2 000, podatek 380), XI +1 000
    # (dochód 3 000, podatek 570), XII +5 000 (dochód 8 000, podatek 1 520, zaliczka
    # 570, suma 1 520). Suma nie przekracza 1 000 zł do listopada, więc w październiku
    # nic nie zalega. Na termin 20.01.2027 suma 1 520 > 1 000 i nic nie wpłacono:
    # zalega cała suma, okres 2026-12.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _przychod(conn, "2026-08", "5000")
    zasiej_koszt_kpir(conn, "2026-09", 8000)
    _przychod(conn, "2026-10", "5000")
    _przychod(conn, "2026-11", "1000")
    _przychod(conn, "2026-12", "5000")

    w_pazdzierniku = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)
    _silnik_policzyl_zaliczke(w_pazdzierniku)
    assert _pozycje_zaliczki(w_pazdzierniku) == []

    po_terminie_grudnia = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 21))
    _silnik_policzyl_zaliczke(po_terminie_grudnia)
    assert [
        (z.okres, z.brakuje, z.termin) for z in _pozycje_zaliczki(po_terminie_grudnia)
    ] == [("2026-12", Decimal("1520"), date(2027, 1, 20))]


def test_zaliczka_nazwa_zalezy_od_formy_opodatkowania(tmp_path, conn, monkeypatch):
    cfg = _cfg(tmp_path)
    # Podatek narastająco na termin sierpnia (2000 zł) przekracza próg, więc tabela musi go mieć:
    # brak wpisu to 0, a wtedy nie ma czego wpłacać.
    _nalezne_narastajaco(monkeypatch, {"2026-07": "2000", "2026-08": "2000"})

    # Bez profilu program nie zgaduje formy.
    pozycje = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS_PO_DWOCH).pozycje
    assert [z.obowiazek for z in pozycje if z.okres == "2026-07" and z.brakuje == 2000] == [
        "Zaliczka PIT"
    ]

    podatki_profil.zapisz(conn,
        obowiazuje_od=date(2026, 7, 1),
        status_vat="niezarejestrowany",
        forma_opodatkowania="skala",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    pozycje = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS_PO_DWOCH).pozycje
    assert [z.obowiazek for z in pozycje if z.okres == "2026-07" and z.brakuje == 2000] == [
        "Zaliczka PIT (PIT-36)"
        ]


def test_zaliczka_za_grudzien_jest_zalegla_mimo_zlozonego_pit_36l(tmp_path, conn, monkeypatch):
    # Art. 44 ust. 6 ustawy o PIT: zaliczka za grudzień do 20 stycznia —
    # złożenie zeznania (art. 45) nie zwalnia z jej wpłaty. Próg z ust. 15
    # obowiązuje tak samo jak w innych miesiącach.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    zlozenia_model.zapisz(conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2027-01-15 10:00",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
    )
    _nalezne_narastajaco(monkeypatch, {"2026-12": "1500"})

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 21))

    pozycja = next(z for z in wynik.pozycje if (z.obowiazek, z.okres) == ("Zaliczka PIT-36L", "2026-12")
    )
    assert pozycja.termin == date(2027, 1, 20)
    assert pozycja.brakuje == Decimal("1500")

    _nalezne_narastajaco(monkeypatch, {"2026-12": "1000"})
    assert _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 21))
    ) == []


def test_wczesne_zeznanie_zostawia_kwote_zaliczki_do_15_lutego(tmp_path, conn, monkeypatch):
    # Art. 45 ust. 1 ustawy o PIT: zeznanie z 15.01.2027 uznaje się za złożone 15.02.2027. Dzień wcześniej zaliczka
    # za grudzień (1 500 zł, termin 20.01.2027) jest zaległością w pełnej kwocie. Od 15.02 zostają same odsetki do tego
    # dnia (art. 53a § 1 OP), a podatek ma termin zeznania.
    # Odsetki: 1 500 × 10,50 % × 26 dni (20.01 do 15.02) / 365 = 11,22 zł, czyli 11 zł.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    zlozenia_model.zapisz(conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2027-01-15 10:00",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
    )
    _nalezne_narastajaco(monkeypatch, {"2026-12": "1500"})

    def grudzien(dzien: date) -> list[uslugi_zaleglosci.Zaleglosc]:
        wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzien)
        return [z for z in wynik.pozycje if (z.obowiazek, z.okres) == ("Zaliczka PIT-36L", "2026-12")]

    dzien_przed = grudzien(date(2027, 2, 14))
    assert [(z.czego_brak, z.brakuje) for z in dzien_przed] == [("wpłata", Decimal("1500"))]
    assert "uznaje się za złożone 15.02.2027" in dzien_przed[0].zdanie
    assert "Bez złożonego zeznania" not in dzien_przed[0].zdanie

    w_dniu = grudzien(date(2027, 2, 15))
    assert [(z.czego_brak, z.brakuje, z.odsetki) for z in w_dniu] == [("odsetki", Decimal("0"), Decimal("11"))]


def test_zaliczka_w_roku_po_rozpoczeciu_liczy_sie_jak_w_pierwszym_roku(tmp_path, conn, monkeypatch
):
    # `dane_zaliczki` przycina start do stycznia roku okresu (art. 44 ust. 3f
    # ustawy o PIT), więc bramki roku nie ma: dla 2027 działa ten sam próg
    # z ust. 15 co dla 2026, jedna pozycja na rok (okres = pierwszy
    # niewpłacony miesiąc, kwota = największa niewpłacona).
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2027-01": "5000", "2027-02": "6000"})

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 25))

    pozycje = _pozycje_zaliczki(wynik)
    assert [(z.okres, z.brakuje) for z in pozycje] == [("2027-01", Decimal("6000"))]
    assert [n for n in wynik.nie_sprawdzono if n.obowiazek == "zaliczka PIT"] == []


def test_zaliczka_za_okres_2027_prawdziwy_silnik_liczy_od_stycznia_2027_bez_dochodu_2026(tmp_path, conn, atrapa_2027
):
    # Bez monkeypatch `dane_zaliczki`, atrapa stawek 2027 (stawka 20%,
    # składki społeczne z kartoteki: tryb zbieg — 0 zł/mies.). Przychód 10000 w
    # 2026-08 i 6000 w 2027-01, żadnych wpłat. Ręcznie:
    #   2026: dochód 10000 (składki społeczne 2026 = 0), zaliczka 1900 -> pozycja
    #     2026-08 na 1900 (kontrola, że 2026 liczy się nadal modułem 2026);
    #   2027-01: dochód od stycznia 6000 - 0 = 6000, zaliczka round(6000 * 0,20)
    #     = 1200 (bez 2026; z dochodem 2026 więcej);
    #   2027-02: dochód 6000 - 0 = 6000, zaliczka 1200 = 1200.
    # Jedna pozycja na rok: okres = pierwszy niewpłacony miesiąc, kwota =
    # największa niewpłacona, więc 2027-01 / 1200.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    for rok in (2026, 2027):
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
        )
    for miesiac, kwota in (("2026-08", "10000"), ("2027-01", "6000")):
        kpir_model.zaksieguj_przychod(conn,
            rok=int(miesiac[:4]),
            miesiac=miesiac,
            data_zdarzenia=date.fromisoformat(f"{miesiac}-10"),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Testowa",
            opis="Faktura testowa",
            kwota_netto=Decimal(kwota),
            nip_pracodawcow=[],
        )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 25))

    assert [(z.okres, z.brakuje) for z in _pozycje_zaliczki(wynik)] == [
        ("2026-08", Decimal("1900")),
        ("2027-01", Decimal("1200")),
    ]
    assert [n for n in wynik.nie_sprawdzono if n.obowiazek.endswith("zaliczka PIT")] == []


def test_rok_bez_modulu_stawek_to_jedno_nie_sprawdzono_na_rok_a_nie_na_miesiac(tmp_path, conn):
    # Bez atrapy: modułu `stawki_2028` nie ma, więc zaliczek i składek za
    # 2028-01..2028-03 nie da się policzyć. Powód jest jeden (brak stawek na
    # rok), więc jedna pozycja na rok, z pierwszym okresem roku.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2028, 4, 25))

    brak = [n for n in wynik.nie_sprawdzono if "podatki.brak_stawek_dla_roku" in n.powod]
    assert [n.okres for n in brak] == ["2028-01"]


# --- brzegi wykrywania zaległej zaliczki PIT -----------


def test_zaliczka_wplata_w_dniu_terminu_liczy_sie_w_terminie(tmp_path, conn, monkeypatch):
    # Termin sierpnia: 21.09.2026. Wpłata 700 zł DOKŁADNIE 21.09 obniża
    # kwotę na dzień terminu do 900 zł (próg włącznie), więc zaległości nie
    # ma. Przy `<` zamiast `<=` wpłata liczyłaby się jako spóźniona.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2026-07": "800", "2026-08": "1600"})
    _wplata_zaliczki(conn, date(2026, 9, 21), "2026-08", "700")

    assert _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS_PO_DWOCH)) == []


def test_zaliczka_za_grudzien_wplacona_20_stycznia_jest_w_terminie(tmp_path, conn, monkeypatch):
    # Termin zaliczki za grudzień 2026: 20.01.2027 (środa). Wpłata 700 zł
    # tego dnia obniża 1500 zł do 800 zł (próg włącznie) — bez zaległości.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2026-12": "1500"})
    _wplata_zaliczki(conn, date(2027, 1, 20), "2026-12", "700")

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 21))

    assert _pozycje_zaliczki(wynik) == []


def test_zaliczka_wplata_za_pozniejszy_okres_nie_zmniejsza_zaleglosci_za_wczesniejszy(tmp_path, conn, monkeypatch
):
    # Lipiec: 1500 zł po terminie (20.08). Podatek narastająco w sierpniu i wrześniu to
    # 3000 zł, bo dochód sierpnia dokłada 1500 zł. Wpłata 1500 zł ZA sierpień nie jest
    # wpłatą za lipiec, nawet gdy jej data jest wcześniejsza niż termin, więc lipcowe
    # 1500 zł zostaje.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2026-07": "1500", "2026-08": "3000", "2026-09": "3000"})
    _wplata_zaliczki(conn, date(2026, 8, 15), "2026-08", "1500")

    pozycje = _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS))

    assert [(z.okres, z.brakuje) for z in pozycje] == [("2026-07", Decimal("1500"))]


def test_zaliczka_czesciowa_doplata_przy_dwoch_zaleglych_miesiacach(tmp_path, conn, monkeypatch):
    # Lipiec 1500 zł, sierpień i wrzesień 3000 zł narastająco, nic nie
    # wpłacono. Dopłata 500 zł ZA lipiec zmniejsza każdy dług o 500 zł:
    # pozycja zostaje przy lipcu, a jej kwota to największy dług (2500 zł).
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2026-07": "1500", "2026-08": "3000", "2026-09": "3000"}
    )
    assert [
        (z.okres, z.brakuje)
        for z in _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS))
    ] == [("2026-07", Decimal("3000"))]

    _wplata_zaliczki(conn, date(2026, 10, 1), "2026-07", "500")

    pozycje = _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS))
    assert [(z.okres, z.brakuje, z.termin) for z in pozycje] == [
        ("2026-07", Decimal("2500"), date(2026, 8, 20))
    ]

    # Rok ma jedną pozycję przy pierwszym miesiącu z przekroczonym progiem (lipiec), a jej
    # kwota to niewpłacony podatek narastająco z ostatniego miesiąca z minionym terminem:
    # 3000 - 500 - 1000 = 1500 zł.
    _wplata_zaliczki(conn, date(2026, 10, 2), "2026-07", "1000")

    pozycje = _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS))
    assert [(z.okres, z.brakuje, z.termin) for z in pozycje] == [
        ("2026-07", Decimal("1500"), date(2026, 8, 20))
    ]


def test_zaliczka_prawdziwy_silnik_bez_wplat_jest_pozycja_a_wplaty_z_silnika_ja_zdejmuja(tmp_path, conn
):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Bez monkeypatch `dane_zaliczki`: prawdziwe dokumenty KPiR i wpłaty w
    # wysokości `zaliczka_biezaca` z silnika, miesiąc po miesiącu.
    cfg = _cfg(tmp_path)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    for miesiac, dzien in (("2026-08", date(2026, 8, 20)), ("2026-09", date(2026, 9, 15))):
        kpir_model.zaksieguj_przychod(conn,
            rok=2026,
            miesiac=miesiac,
            data_zdarzenia=dzien,
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Testowa",
            opis="Faktura testowa",
            kwota_netto=Decimal("10000.33"),
            nip_pracodawcow=[],
        )
    narastajaco_wrzesien = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-09").wynik.zaliczka_narastajaco
    assert narastajaco_wrzesien > Decimal("1000")

    przed = _pozycje_zaliczki_wszystkie(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS))

    # Sierpień: na dzień terminu (21.09) podatek narastająco > 1000 zł.
    assert [(z.okres, z.brakuje) for z in przed] == [("2026-08", narastajaco_wrzesien)]

    for okres, dzien in (("2026-07", date(2026, 8, 15)),
        ("2026-08", date(2026, 9, 15)),
        ("2026-09", date(2026, 10, 15)),
    ):
        biezaca = uslugi_podatki.dane_zaliczki(cfg, conn, okres).wynik.zaliczka_biezaca
        if biezaca > 0:
            _wplata_zaliczki(conn, dzien, okres, str(biezaca))

    po = _pozycje_zaliczki_wszystkie(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS))
    assert po == []


# --- zeznanie roczne PIT-36L ---------------------------


def _zeznania_pit36l(wynik: uslugi_zaleglosci.Zaleglosci) -> list[uslugi_zaleglosci.Zaleglosc]:
    return [z for z in wynik.pozycje if z.obowiazek == "Zeznanie PIT-36L"]


def _profil_skala_od_poczatku(conn: sqlite3.Connection) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 1),
        status_vat="niezarejestrowany",
        forma_opodatkowania="skala",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def test_zeznanie_pit36l_za_2026_po_30_kwietnia_jest_zalegle_a_zlozenie_je_zdejmuje(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)  # forma „liniowy”

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 1))

    pozycje = _zeznania_pit36l(wynik)
    assert [(z.okres, z.czego_brak, z.termin, z.brakuje) for z in pozycje] == [
        ("2026", "złożenie", date(2027, 4, 30), None)
    ]
    assert "zlozenia dodaj" in pozycje[0].naprawa and "--rodzaj PIT-36L" in pozycje[0].naprawa

    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2027-04-20 10:00",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
    )
    assert _zeznania_pit36l(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 1))) == []


def test_zeznanie_pit36l_odrzucone_nie_zdejmuje_zaleglosci(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    zlozenia_model.zapisz(
        conn,
        kanal="edeklaracje",
        rodzaj="PIT-36L",
        zlozono="2027-04-20 10:00",
        status="odrzucone",
        zrodlo="program",
        okres="2026",
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 1))

    assert [z.okres for z in _zeznania_pit36l(wynik)] == ["2026"]


def test_zeznanie_pit36l_w_dniu_terminu_nie_jest_zalegle(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 4, 30))

    assert _zeznania_pit36l(wynik) == []


def test_zeznanie_pit36l_skala_podatkowa_nie_daje_pozycji(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profil_skala_od_poczatku(conn)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 1))

    assert _zeznania_pit36l(wynik) == []
    assert [n for n in wynik.nie_sprawdzono if n.obowiazek == "zeznanie roczne"] == []


def test_zeznanie_pit36l_bez_profilu_to_nie_sprawdzono_a_nie_zaleglosc(tmp_path, conn):
    cfg = _cfg(tmp_path)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 1))

    assert _zeznania_pit36l(wynik) == []
    assert [(n.okres, n.obowiazek) for n in wynik.nie_sprawdzono if n.obowiazek == "zeznanie roczne"] == [
        ("2026", "zeznanie roczne")
    ]


def test_zeznanie_pit36l_za_2025_nie_daje_pozycji(tmp_path, conn):
    # Działalność od 2025, forma liniowa: pierwszy rok zeznania to 2026, więc
    # za 2025 (termin 30.04.2026) program niczego nie zgłasza.
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["dzialalnosc"]["data_rozpoczecia"] = date(2025, 3, 1)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 3, 1),
        status_vat="niezarejestrowany",
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 6, 1))

    assert _zeznania_pit36l(wynik) == []
    assert [n for n in wynik.nie_sprawdzono if n.obowiazek == "zeznanie roczne"] == []


def test_zeznanie_pit36l_termin_w_niedziele_przesuwa_sie_na_dzien_roboczy(tmp_path, conn):
    # 30.04.2028 to niedziela, 1.05 to święto, więc termin efektywny to wtorek
    # 02.05.2028.
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2027-04-10 10:00",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
    )

    po_dniu_ustawowym = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2028, 5, 1))
    assert _zeznania_pit36l(po_dniu_ustawowym) == []
    po_terminie = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2028, 5, 3))
    pozycje = _zeznania_pit36l(po_terminie)
    assert [(z.okres, z.termin, z.termin_ustawowy) for z in pozycje] == [
        ("2027", date(2028, 5, 2), date(2028, 4, 30))
    ]


def test_zeznanie_pit36l_status_wyslane_zdejmuje_zaleglosc(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2027-04-20 10:00",
        status="wyslane",
        zrodlo="recznie",
        okres="2026",
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 1))

    assert _zeznania_pit36l(wynik) == []


@pytest.mark.parametrize("rodzaj", ["pit-36l", "PIT 36L", " Pit36L "])
def test_zeznanie_pit36l_rodzaj_w_innej_pisowni_zdejmuje_zaleglosc(tmp_path, conn, rodzaj):
    cfg = _cfg(tmp_path)
    _profile_vat_od_wrzesnia(conn)
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj=rodzaj,
        zlozono="2027-04-20 10:00",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 1))

    assert _zeznania_pit36l(wynik) == []


def test_zeznanie_pit36l_liniowy_2026_a_skala_od_2027_daje_zaleglosc_tylko_za_2026(tmp_path, conn):
    cfg = _cfg(tmp_path)
    wspolne = dict(
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 1),
        obowiazuje_do=date(2026, 12, 31),
        forma_opodatkowania="liniowy",
        **wspolne,
    )
    podatki_profil.zapisz(
        conn, obowiazuje_od=date(2027, 1, 1), forma_opodatkowania="skala", **wspolne
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2028, 5, 15))

    assert [z.okres for z in _zeznania_pit36l(wynik)] == ["2026"]


def test_zeznanie_pit36l_start_w_trakcie_roku_podaje_date_w_nie_sprawdzono(tmp_path, conn):
    cfg = _cfg(tmp_path)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 1))

    tresc = [n.powod for n in wynik.nie_sprawdzono if n.obowiazek == "zeznanie roczne"]
    assert len(tresc) == 1 and "14.07.2026" in tresc[0]
    assert "pierwszego dnia roku albo działalności" in tresc[0]


def test_raty_zaliczki_pit_wlasciciela_nie_kryja_zaliczki_pit4():
    def pozycja(obowiazek: str) -> uslugi_zaleglosci.Zaleglosc:
        return uslugi_zaleglosci.Zaleglosc(
            obowiazek=obowiazek, czego_brak="wpłata", okres="2027-03", termin=date(2027, 4, 20),
            termin_ustawowy=date(2027, 4, 20), dni_po_terminie=1, brakuje=Decimal("100"), zdanie="", naprawa="",
        )

    assert uslugi_zaleglosci._pasuje_do_decyzji("zaliczka-pit", pozycja("Zaliczka PIT-36L"))
    assert not uslugi_zaleglosci._pasuje_do_decyzji("zaliczka-pit", pozycja("Zaliczka PIT-4"))


def _cfg_sp_cywilna(tmp_path) -> Konfiguracja:
    return Konfiguracja(katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Spółka", "nip": "1122003017", "forma_prawna": "sp_cywilna"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14), "status_vat": "niezarejestrowany"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def test_spolka_cywilna_bez_osob_nie_ma_dra_zdrowotnej_zaliczki_ani_zeznania(tmp_path, conn):
    # Spółka cywilna prowadzi KPiR, ale PIT i składkę zdrowotną płacą wspólnicy (art. 8 ust. 1 ustawy o PIT).
    # Bez osób zgłoszonych płatnik składek nie składa DRA (art. 4 pkt 2 u.s.u.s.). Tor JDG jej nie dotyczy:
    # ani DRA za każdy miesiąc, ani zdrowotnej, ani zaliczki PIT, ani zeznania PIT-36L po 30.04.2027.
    cfg = _cfg_sp_cywilna(tmp_path)
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 1))
    assert [z for z in wynik.pozycje if z.obowiazek == "ZUS DRA"] == []
    assert not any(
        z.obowiazek.startswith(("Zeznanie", "Zaliczka PIT", "Składka zdrowotna")) for z in wynik.pozycje
    )


def test_dra_wlasciciela_za_miesiace_zawieszenia_w_calosci_nie_jest_zalegla(tmp_path, conn):
    # JDG bez pracowników zawieszona od 01.01.2027 do 31.05.2027: za te pięć miesięcy DRA za siebie się
    # nie należy (art. 36a ust. 3 u.s.u.s.), więc zaległości nie pokazują złożenia. Miesiąc poza zawieszeniem
    # (2026-12, termin 20.01.2027) dalej jest zaległy.
    cfg = _cfg(tmp_path)
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2027-01-01", "2027-05-31", "wniosek testowy"),
    )
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 6, 25))
    zlozenia = {z.okres for z in wynik.pozycje if z.obowiazek == "ZUS DRA" and z.czego_brak == "złożenie"}
    assert zlozenia & {"2027-01", "2027-02", "2027-03", "2027-04", "2027-05"} == set()
    assert "2026-12" in zlozenia


def test_platnik_z_pracownica_w_zawieszeniu_zalega_dra(tmp_path, conn):
    # JDG zawieszona 1.01-31.05.2027, ale z pracownicą na tej umowie o pracę (np. urlop wychowawczy). Art. 36a ust. 3
    # u.s.u.s. zdejmuje DRA za właściciela, nie za pracownicę, więc płatnik składa DRA za te miesiące. Przed poprawką
    # zaległości pomijały cały miesiąc zawieszenia. Dzisiaj 25.06.2027: złożenie DRA za 2027-01..05 jest zaległe.
    cfg = _cfg(tmp_path)
    osoba = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Anna", nazwisko="Testowa", pesel="90010100009", rola="pracownik"
    )
    conn.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, kod_tytulu, kup, pit2, ppk) "
        "VALUES (?, 'umowa_o_prace', '2027-01-01', '2027-05-31', '011000', 'podstawowe', 0, 'nie_uczestniczy')",
        (osoba,),
    )
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2027-01-01", "2027-05-31", "wniosek testowy"),
    )
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 6, 25))
    zlozenia = {z.okres for z in wynik.pozycje if z.obowiazek == "ZUS DRA" and z.czego_brak == "złożenie"}
    assert {"2027-01", "2027-02", "2027-03", "2027-04", "2027-05"} <= zlozenia


def _wyliczenie_z_dodatnia_zdrowotna_i_zaliczka(monkeypatch) -> None:
    # Atrapa z dodatnią składką i zaliczką: bez pominięcia zawieszonego miesiąca zaległość zdrowotnej i zaliczki
    # wyszłaby w testach poniżej. Wpłat brak, więc każda kwota trafia do zaległości.
    def dane(cfg, conn, okres):
        return SimpleNamespace(
            wynik=SimpleNamespace(
                skladka_zdrowotna=Decimal("300"),
                zaliczka_narastajaco=Decimal("1000"),
            )
        )

    monkeypatch.setattr(uslugi_podatki, "dane_zaliczki", dane)


def test_zawieszony_miesiac_platnika_pokazuje_dra_bez_pit_i_zdrowotnej(tmp_path, conn, monkeypatch):
    # Art. 36a ust. 3 u.s.u.s.: w zawieszeniu w całości płatnik z osobą na urlopie składa DRA za te miesiące, ale
    # składek za siebie nie płaci. Zdrowotna i zaliczka PIT za zawieszony miesiąc nie wchodzą do zaległości.
    cfg = _cfg(tmp_path)
    osoba = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Anna", nazwisko="Testowa", pesel="90010100009", rola="pracownik"
    )
    conn.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, kod_tytulu, kup, pit2, ppk) "
        "VALUES (?, 'umowa_o_prace', '2027-01-01', '2027-05-31', '011000', 'podstawowe', 0, 'nie_uczestniczy')",
        (osoba,),
    )
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2027-01-01", "2027-05-31", "wniosek testowy"),
    )
    _wyliczenie_z_dodatnia_zdrowotna_i_zaliczka(monkeypatch)
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 6, 25))
    zawieszone = {"2027-01", "2027-02", "2027-03", "2027-04", "2027-05"}
    zlozenia = {z.okres for z in wynik.pozycje if z.obowiazek == "ZUS DRA" and z.czego_brak == "złożenie"}
    assert zawieszone <= zlozenia
    assert [
        z
        for z in wynik.pozycje
        if z.okres in zawieszone
        and (z.obowiazek == uslugi_zaleglosci.OBOWIAZEK_SKLADKA_ZDROWOTNA or z.obowiazek.startswith("Zaliczka PIT"))
    ] == []


def test_zawieszony_miesiac_bez_platnika_nie_pokazuje_zadnej_pozycji(tmp_path, conn, monkeypatch):
    # JDG bez osób w zawieszeniu w całości: za te miesiące nie ma ani DRA, ani zdrowotnej, ani zaliczki PIT.
    cfg = _cfg(tmp_path)
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2027-01-01", "2027-05-31", "wniosek testowy"),
    )
    _wyliczenie_z_dodatnia_zdrowotna_i_zaliczka(monkeypatch)
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 6, 25))
    zawieszone = {"2027-01", "2027-02", "2027-03", "2027-04", "2027-05"}
    assert [z for z in wynik.pozycje if z.okres in zawieszone] == []


def test_zawieszenie_nie_zdejmuje_dra_za_miesiac_z_okresem_wspolnika(tmp_path, conn, monkeypatch):
    # JDG zawieszona w całości w grudniu 2026, bez płatnika, ale właściciel jest wspólnikiem w tym miesiącu. Art. 36a ust. 3
    # u.s.u.s. zdejmuje DRA właściciela tylko bez tytułu wspólnika, więc złożenie DRA za 2026-12 (termin 20.01.2027, środa)
    # zostaje. Okres wspólnika i płatnik są podstawione: test sprawdza połączenie tych dwóch warunków z zawieszeniem.
    # DRA za styczeń–listopad są złożone, więc na liście może zostać tylko grudzień.
    cfg = _cfg_od_startu(tmp_path, date(2026, 1, 1))
    for miesiac in range(1, 12):
        _dra(conn, f"2026-{miesiac:02d}")
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2026-12-01", "2026-12-31", "wniosek testowy"),
    )
    monkeypatch.setattr(
        uslugi_zaleglosci.uslugi_rozliczenie, "okres_wspolnika_w_miesiacu", lambda _conn, okres: okres == "2026-12"
    )
    monkeypatch.setattr(place_kartoteka, "czy_platnik_skladek", lambda _conn, _okres, **_: False)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 25))

    assert [z.okres for z in wynik.pozycje if z.obowiazek == "ZUS DRA" and z.czego_brak == "złożenie"] == ["2026-12"]


def test_zeznanie_roczne_nie_powstaje_za_rok_po_roku_konca_dzialalnosci(tmp_path, conn):
    # Działalność od 01.01.2026 do 31.05.2026, bez profilu (brak formy, więc zeznanie nie ma wzoru). Dzisiaj 01.06.2028.
    # Zeznanie za 2026 (termin 30.04.2027) jest zaległe i zgłoszone jako `nie_sprawdzono`. Za 2027 zeznania nie ma: rok leży
    # po roku końca. Wcześniej pętla zeznania idzieła do roku dzisiejszego, więc 2027 też się pojawiał.
    cfg = _cfg_od_do(tmp_path, date(2026, 1, 1), date(2026, 5, 31))

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2028, 6, 1))

    assert [n.okres for n in wynik.nie_sprawdzono if n.obowiazek == "zeznanie roczne"] == ["2026"]


def _zaliczki_pit(wynik: uslugi_zaleglosci.Zaleglosci) -> list[uslugi_zaleglosci.Zaleglosc]:
    return [p for p in wynik.pozycje if p.obowiazek.startswith("Zaliczka PIT")]


def test_zaliczka_kwartalna_zostaje_gdy_w_kwartale_jest_miesiac_poza_zawieszeniem(tmp_path, conn, monkeypatch):
    # Kwartalny liniowiec od 14.07.2026. Zawieszenie od 01.12.2026 do 31.12.2026 obejmuje tylko grudzień, a wrzesień
    # i październik–listopad są poza nim. Zaliczka za IV kwartał (grudzień, termin 20.01.2027) zostaje.
    # Ręcznie: dochód narastająco 10 000 zł do grudnia, podatek 10 000 × 19 % = 1 900 zł, bez wpłat, do wpłaty 1 900 zł.
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        zaliczki_sposob="kwartalne",
        # Nowy przedsiębiorca w roku startu (art. 22k ust. 11): bez tej odpowiedzi bramka kwartalnych odmawia.
        wczesniejsza_dzialalnosc=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    narastajaco = {"2026-12": Decimal("1900")}
    monkeypatch.setattr(
        uslugi_podatki,
        "dane_zaliczki",
        lambda _cfg, _conn, miesiac: SimpleNamespace(
            wynik=SimpleNamespace(
                zaliczka_narastajaco=narastajaco.get(miesiac, Decimal("0")), skladka_zdrowotna=Decimal("0")
            )
        ),
    )
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2026-12-01", "2026-12-31", "wniosek testowy"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 1, 21))

    assert [(p.okres, p.termin, p.brakuje) for p in _zaliczki_pit(wynik)] == [
        ("2026-12", date(2027, 1, 20), Decimal("1900"))
    ]


def test_dra_platnika_za_miesiac_zawieszenia_w_calosci_zostaje(tmp_path, conn, monkeypatch):
    # Zawieszenie od 01.12.2026 do 31.12.2026 zwalnia płatnika za siebie (art. 36a ust. 3 u.s.u.s.), a nie
    # płatnika z osobami zgłoszonymi. Płatnik za grudzień składa DRA za te osoby, więc pozycja ZUS DRA zostaje.
    monkeypatch.setattr(place_kartoteka, "czy_platnik_skladek", lambda _conn, okres: okres == "2026-12")
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2026-12-01", "2026-12-31", "wniosek testowy"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 1, 21))

    zlozenia = {z.okres for z in wynik.pozycje if z.obowiazek == "ZUS DRA" and z.czego_brak == "złożenie"}
    assert "2026-12" in zlozenia


def test_odmowa_obnizenia_w_kwartale_idzie_do_nie_sprawdzono(tmp_path, conn, monkeypatch):
    """Odmowa `nalezny_vat_po_obnizeniu` za kwartał (obniżenie nie zgadza się z P_51) wyrzucała wyjątek poza `try`,
    więc cała lista zaległości padła. Okres ma trafić do `nie_sprawdzono` jak w gałęzi miesięcznej, a reszta listy zostaje."""
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(podatki_profil, "jpk_dotyczy_okresu_z_powodem", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(podatki_profil, "jpk_kwartalny", lambda *_a, **_k: True)
    monkeypatch.setattr(uslugi_zaleglosci.uslugi_zwolnienie_vat, "korekty_kwartalu", lambda *_a, **_k: {})
    monkeypatch.setattr(
        jpk_dane,
        "zbierz_kwartal",
        lambda *_a, **_k: SimpleNamespace(kwartal_dane=SimpleNamespace(p_51_do_zaplaty=Decimal("0"))),
    )

    def odmowa_obnizenia(*_a, **_k):
        raise NieprawidloweDaneError("obniżenie nieaktualne", kod="jpk.obnizenie_nieaktualne")

    monkeypatch.setattr(jpk_dane, "nalezny_vat_po_obnizeniu", odmowa_obnizenia)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 11, 10))

    powody = [n.powod for n in wynik.nie_sprawdzono if n.obowiazek == "wpłata VAT" and n.okres == "2026-09"]
    assert len(powody) == 1 and "obniżenie nieaktualne" in powody[0]
    assert [z for z in wynik.pozycje if z.obowiazek == "JPK_V7K" and z.okres == "2026-09"]

def _cfg_jdg_2026(tmp_path) -> Konfiguracja:
    return Konfiguracja(katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1), "status_vat": "niezarejestrowany"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def test_jdg_bez_osob_zalega_skladki_spoleczne_wlasciciela_za_miesiac_bez_wplaty(tmp_path):
    # JDG bez pracowników płaci składki społeczne za każdy miesiąc (art. 6 ust. 1 pkt 5 ustawy o SUS), także gdy
    # nie ma osób w kartotece. Za pełny miesiąc przy podstawie 5 652,00 zł to 1 788,29 zł składek społecznych
    # (SKLADKA_SPOLECZNA_MIESIECZNA w conftest.py) plus FP i FS 138,47 zł (2,45 %), razem 1 926,76 zł. Styczeń 2026
    # bez wpłaty, termin DRA 20.02.2026 (piątek). Dzisiaj 23.02.2026: pozycja 1 926,76 zł. Po wpłacie pozycji nie ma.
    # Własna baza zamiast fixture `conn`: tamta zakłada już właściciela ze zbiegiem tytułów (tylko zdrowotna) z tym
    # samym PESEL, a tu właściciel ma płacić pełne składki społeczne.
    conn = db.polacz(tmp_path / "pelny_zus.db")
    db.migruj(conn)
    zasiej_zus_wlasciciela(conn, rok=2026, pominiete_miesiace=(1,))
    cfg = _cfg_jdg_2026(tmp_path)

    def skladki(wynik):
        return [
            (z.okres, z.brakuje)
            for z in wynik.pozycje
            if z.obowiazek == "Składki społeczne właściciela" and z.czego_brak == "wpłata"
        ]

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 2, 23))
    assert skladki(wynik) == [("2026-01", Decimal("1926.76"))]

    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 2, 10),
        okres="2026-01",
        kwota=Decimal("1926.76"),
    )
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 2, 23))
    assert skladki(wynik) == []
    conn.close()


def _profil_uproszczony(conn: sqlite3.Connection) -> None:
    podatki_profil.zapisz(conn,
        obowiazuje_od=date(2026, 7, 1),
        status_vat="niezarejestrowany",
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        zaliczki_sposob="uproszczone",
    )


def test_zaliczka_uproszczona_nie_ma_progu_1000_zl(tmp_path, conn, monkeypatch):
    # Art. 44 ust. 15 ustawy o PIT: próg 1000 zł tylko dla zaliczek z ust. 3 i 3f–3h. Zaliczki
    # uproszczone (ust. 6b–6j) płaci się co miesiąc bez progu. Lipiec: 800 zł, termin 20.08.2026,
    # niewpłacone 800 zł, więc jest zaległość 800 zł.
    cfg = _cfg(tmp_path)
    _profil_uproszczony(conn)
    _nalezne_narastajaco(monkeypatch, {"2026-07": "800"})

    pozycje = _pozycje_zaliczki(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 8, 21)))

    assert [(z.okres, z.brakuje, z.termin) for z in pozycje] == [
        ("2026-07", Decimal("800"), date(2026, 8, 20))
    ]
    # Zdanie opisuje zaliczkę uproszczoną (art. 44 ust. 6b), a nie progową z ust. 15, i nie podaje progu 1 000 zł.
    assert "art. 44 ust. 6b" in pozycje[0].zdanie
    assert "1 000 zł" not in pozycje[0].zdanie
    assert "podatek należny od dochodu" not in pozycje[0].zdanie
    # Art. 44 ust. 6b: podstawa to 1/12 podatku obliczonego od dochodu z zeznania, nie 1/12 dochodu.
    assert "1/12 podatku obliczonego od dochodu z wcześniejszego zeznania" in pozycje[0].zdanie
    assert "1/12 dochodu" not in pozycje[0].zdanie


def _zeznania_pit36(wynik: uslugi_zaleglosci.Zaleglosci) -> list[uslugi_zaleglosci.Zaleglosc]:
    return [z for z in wynik.pozycje if z.obowiazek == "Zeznanie PIT-36"]


def test_zeznanie_pit36_skala_za_2026_po_30_kwietnia_jest_zalegle_a_zlozenie_je_zdejmuje(tmp_path, conn):
    # Forma skala: zeznanie za 2026 to PIT-36, termin 30.04.2027 (piątek, dzień roboczy).
    # Bez złożenia to zaległość bez kwoty. Złożenie PIT-36 za 2026 ją zdejmuje.
    cfg = _cfg(tmp_path)
    _profil_skala_od_poczatku(conn)

    pozycje = _zeznania_pit36(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 1)))

    assert [(z.okres, z.czego_brak, z.termin, z.brakuje) for z in pozycje] == [
        ("2026", "złożenie", date(2027, 4, 30), None)
    ]
    assert "--rodzaj PIT-36 " in pozycje[0].naprawa

    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36",
        zlozono="2027-04-20 10:00",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
    )
    assert _zeznania_pit36(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 1))) == []


def test_zeznanie_pit36_po_zmianie_formy_na_skale_daje_zalegle_zeznanie_za_2027(tmp_path, conn):
    # Liniowy w 2026 (PIT-36L za 2026), skala od 2027 (PIT-36 za 2027, termin 30.04.2028 to niedziela,
    # 1.05 święto, więc 02.05.2028). Dzisiaj 15.05.2028: oba zeznania po terminie, każde z własnym wzorem.
    cfg = _cfg(tmp_path)
    wspolne = dict(
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 1),
        obowiazuje_do=date(2026, 12, 31),
        forma_opodatkowania="liniowy",
        **wspolne,
    )
    podatki_profil.zapisz(
        conn, obowiazuje_od=date(2027, 1, 1), forma_opodatkowania="skala", **wspolne
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2028, 5, 15))

    assert [(z.okres, z.termin) for z in _zeznania_pit36(wynik)] == [("2027", date(2028, 5, 2))]
    assert [z.okres for z in _zeznania_pit36l(wynik)] == ["2026"]


# --- Ryczałt: zaliczka i składka zdrowotna za okres z ewidencji (art. 21 ust. 1 i 1a ustawy o ryczałcie,
# art. 81 ust. 2f ustawy o świadczeniach). Liczby policzone ręcznie: punkt 1 to 17 %, więc 1 000 zł przychodu
# to 170 zł zaliczki bez odliczenia (nic nie wpłacono z składki zdrowotnej). Składka zdrowotna 2026 r. przy
# przychodzie narastająco do 60 000 zł: 60 % × 9 228,64 zł × 9 % = 498,35 zł.

DZIS_RYCZALT = date(2027, 1, 25)
OB_ZALICZKA_RYCZALTU = terminarz_model.opis_formy("ryczalt").zaliczka
OB_SKLADKA = uslugi_zaleglosci.OBOWIAZEK_SKLADKA_ZDROWOTNA
ZALICZKA_1000 = Decimal("170")
SKLADKA_2026 = Decimal("498.35")


def _profil_ryczaltu(conn: sqlite3.Connection, wplaty_ryczaltu: str) -> None:
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        wplaty_ryczaltu=wplaty_ryczaltu,
    )


def _ewidencja(cfg: Konfiguracja, conn: sqlite3.Connection, miesiace: range) -> None:
    for m in miesiace:
        uslugi_ryczalt.dodaj_przychod(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            data_uzyskania=date(2026, m, 15),
            kwota=Decimal("1000"),
            punkt="1",
            numer_dowodu=f"FV/2026/{m:02d}",
            data_wpisu=date(2026, m, 15),
            dzisiaj=DZIS_RYCZALT,
        )


def _pary_ryczaltu(wynik: uslugi_zaleglosci.Zaleglosci, obowiazek: str) -> list[tuple[str, Decimal | None]]:
    return [(z.okres, z.brakuje) for z in wynik.pozycje if z.obowiazek == obowiazek]


def test_ryczalt_miesieczny_bez_wplat_daje_zaliczke_i_skladke_za_kazdy_miesiac(conn, tmp_path):
    # Lipiec–grudzień 2026 po 1 000 zł przychodu, nic nie wpłacone. Termin 20. dnia miesiąca następnego,
    # sprawdzany do wczoraj (24.01.2027), więc grudzień 2026 też jest zaległy.
    _profil_ryczaltu(conn, "miesieczna")
    _ewidencja(_cfg(tmp_path), conn, range(7, 13))
    okresy = [f"2026-{m:02d}" for m in range(7, 13)]
    for okres in okresy:
        _dra(conn, okres)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=DZIS_RYCZALT)

    assert _pary_ryczaltu(wynik, OB_ZALICZKA_RYCZALTU) == [(o, ZALICZKA_1000) for o in okresy]
    assert _pary_ryczaltu(wynik, OB_SKLADKA) == [(o, SKLADKA_2026) for o in okresy]
    assert [z.termin for z in wynik.pozycje if z.obowiazek == OB_ZALICZKA_RYCZALTU][0] == date(2026, 8, 20)
    assert [n for n in wynik.nie_sprawdzono if n.obowiazek in (OB_ZALICZKA_RYCZALTU, OB_SKLADKA)] == []


def test_zawieszony_miesiac_z_przychodem_ryczaltu_idzie_do_nie_sprawdzono(conn, tmp_path):
    # Art. 21 ust. 1d i 1g ustawy o ryczałcie. Lipiec–grudzień 2026 po 1 000 zł przychodu, sierpień zawieszony w całości.
    # Za sierpień zaliczki nie ma, ale przychód 1 000 zł ma wpłatę po wznowieniu. Program tej kwoty nie liczy i nie zgaduje
    # terminu wznowienia, więc zgłasza sierpień w nie_sprawdzono. Pozostałe miesiące mają zaliczkę jak zwykle.
    _profil_ryczaltu(conn, "miesieczna")
    _ewidencja(_cfg(tmp_path), conn, range(7, 13))
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2026-08-01", "2026-08-31", "wniosek testowy"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=DZIS_RYCZALT)

    assert [z.okres for z in wynik.pozycje if z.obowiazek == OB_ZALICZKA_RYCZALTU] == [
        "2026-07",
        "2026-09",
        "2026-10",
        "2026-11",
        "2026-12",
    ]
    zawieszone = [n for n in wynik.nie_sprawdzono if n.obowiazek == OB_ZALICZKA_RYCZALTU]
    assert [n.okres for n in zawieszone] == ["2026-08"]
    assert "art. 21 ust. 1g" in zawieszone[0].powod


def test_ryczalt_kwartalny_bez_wplaty_daje_jedna_zaliczke_za_kwartal(conn, tmp_path):
    # Lipiec, sierpień i wrzesień 2026 po 1 000 zł: 3 × 170 zł = 510 zł za III kwartał, jedna pozycja z terminem
    # 20.10.2026. Lipiec i sierpień nie mają pozycji zaliczki (art. 21 ust. 1a), składka zostaje miesięczna.
    _profil_ryczaltu(conn, "kwartalna")
    _ewidencja(_cfg(tmp_path), conn, range(7, 10))
    for m in range(7, 10):
        _dra(conn, f"2026-{m:02d}")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2026, 10, 21))

    assert _pary_ryczaltu(wynik, OB_ZALICZKA_RYCZALTU) == [("2026-09", Decimal("510"))]
    assert [z.termin for z in wynik.pozycje if z.obowiazek == OB_ZALICZKA_RYCZALTU] == [date(2026, 10, 20)]
    assert _pary_ryczaltu(wynik, OB_SKLADKA) == [(f"2026-{m:02d}", SKLADKA_2026) for m in (7, 8, 9)]


def test_ryczalt_kwartalny_oplacony_w_terminie_na_dowolny_miesiac_kwartalu_nie_daje_zaleglosci(conn, tmp_path):
    # Wpłata 510 zł zapisana na sierpień: wpłata kwartalna wpada na dowolny miesiąc kwartału.
    _profil_ryczaltu(conn, "kwartalna")
    _ewidencja(_cfg(tmp_path), conn, range(7, 10))
    for m in range(7, 10):
        _dra(conn, f"2026-{m:02d}")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
        data_wplaty=date(2026, 10, 19),
        okres="2026-08",
        kwota=Decimal("510"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2026, 10, 21))

    assert _pary_ryczaltu(wynik, OB_ZALICZKA_RYCZALTU) == []
    assert _pary_ryczaltu(wynik, OB_SKLADKA) == [(f"2026-{m:02d}", SKLADKA_2026) for m in (7, 8, 9)]


def test_ryczalt_zaplacona_zaliczka_a_niezaplacona_skladka_daje_tylko_skladke(conn, tmp_path):
    # Lipiec 2026: zaliczka 170 zł wpłacona w terminie, składka 498,35 zł nie. Termin obu 20.08.2026,
    # dzisiaj 21.08.2026, więc składka jest zaległa o 1 dzień.
    _profil_ryczaltu(conn, "miesieczna")
    _ewidencja(_cfg(tmp_path), conn, range(7, 8))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
        data_wplaty=date(2026, 8, 19),
        okres="2026-07",
        kwota=ZALICZKA_1000,
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2026, 8, 21))

    assert _pary_ryczaltu(wynik, OB_ZALICZKA_RYCZALTU) == []
    assert _pary_ryczaltu(wynik, OB_SKLADKA) == [("2026-07", SKLADKA_2026)]
    skladka = next(z for z in wynik.pozycje if z.obowiazek == OB_SKLADKA)
    assert skladka.termin == date(2026, 8, 20)
    assert skladka.dni_po_terminie == 1


def test_ryczalt_kwartalny_w_roku_po_starcie_bez_kursu_zostaje_nie_sprawdzono_z_powodem(conn, tmp_path):
    # Działalność od 14.07.2026: kwartał I 2027 wymaga kursu euro z października 2026 (art. 21 ust. 1b),
    # którego program nie zna. Zamiast zera zostaje odmowa, a jej powód podaje polecenie, którym kurs zapisuje się
    # na rok (`maly-podatnik kurs zapisz`), bo lista zaległości nie przyjmuje `--kurs-euro`.
    _profil_ryczaltu(conn, "kwartalna")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 4, 25))

    assert _pary_ryczaltu(wynik, OB_ZALICZKA_RYCZALTU) == []
    odmowy = [n for n in wynik.nie_sprawdzono if n.obowiazek == OB_ZALICZKA_RYCZALTU]
    assert [n.okres for n in odmowy] == ["2027-03"]
    assert "maly-podatnik kurs zapisz --rok 2027" in odmowy[0].powod
    assert "--kurs-euro" not in odmowy[0].powod


# --- uwagi W62 (recenzja A): zaleganie po zeznaniu, zawieszenie, kurs, składka przy odmowie zaliczki ---


def _cfg_od_startu(tmp_path, start: date) -> Konfiguracja:
    return Konfiguracja(katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": start, "status_vat": "niezarejestrowany"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _zeznanie_zlozone_z_podatkiem(conn: sqlite3.Connection, podatek: str, zlozono: str) -> None:
    # Plik PIT-36L zapisuje program z podatkiem należnym (migracja 0305), a złożenie niesie skrót tego pliku.
    zeznanie_plik.zapisz(
        conn, rodzaj="PIT-36L", rok=2027, cel_zlozenia=1, sha256="c" * 64, zobowiazanie=Decimal(podatek),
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
        sha256_pliku="c" * 64,
    )


def test_po_zlozeniu_zeznania_naleznosc_to_podatek_roczny_minus_wplaty(tmp_path, conn, monkeypatch):
    # Art. 53a OP. Zaliczka za styczeń 2027: podatek narastająco 1 900 zł (dochód 10 000 zł × 19 %), termin 22.02.2027.
    # Podatek roczny 950 zł z zapisanego pliku PIT-36L (bez wpłat). Zeznanie złożone 02.05.2028. Przed złożeniem zaliczka 1 900 zł.
    # Po złożeniu: odsetki od zaliczki do 02.05.2028: 1 900 × 10,50 % × 435 / 365 = 237,76 zł, czyli 238 zł (pozycja odsetek).
    # Należność: 950 zł z terminem 02.05.2028, bo 950 zł to podatek roczny minus wpłaty i dopłata. Stoi pod nazwą
    # „Dopłata z zeznania”, osobno od odsetek od zaliczki.
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2027-01": "1900"})
    cfg = _cfg(tmp_path)

    przed = _pozycje_zaliczki_wszystkie(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 8, 1)))
    assert [(z.okres, z.brakuje) for z in przed] == [("2027-01", Decimal("1900"))]

    _zeznanie_zlozone_z_podatkiem(conn, "950", "2028-05-02 10:00")
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2028, 6, 1))
    po = _pozycje_zaliczki_wszystkie(wynik) + [z for z in wynik.pozycje if z.obowiazek == "Dopłata z zeznania"]
    assert [(z.czego_brak, z.brakuje, z.termin) for z in po] == [
        ("odsetki", Decimal("0"), date(2027, 2, 22)),
        ("wpłata", Decimal("950"), date(2028, 5, 2)),
    ]
    assert po[0].odsetki == Decimal("238")
    assert po[1].transze == ((date(2028, 5, 2), Decimal("950")),)


def test_po_zlozeniu_zeznania_bez_podatku_rocznego_odsetki_od_zaliczki_zostaja(tmp_path, conn, monkeypatch):
    # Dochód 10 000 zł w styczniu 2027, zaliczka 1 900 zł niezapłacona, dalej straty: podatek roczny 0 z pliku PIT-36L
    # złożonego 02.05.2028. Należność to 0, więc pozycji do zapłaty nie ma, ale odsetki od zaliczki do dnia złożenia zostają
    # (art. 53a § 1 OP): 1 900 × 10,50 % × 435 / 365 = 237,76 zł, czyli 238 zł. Wcześniej pozycja znikała razem z odsetkami.
    _profile_vat_od_wrzesnia(conn)
    _nalezne_narastajaco(monkeypatch, {"2027-01": "1900"})
    cfg = _cfg(tmp_path)

    przed = _pozycje_zaliczki_wszystkie(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 8, 1)))
    assert [(z.okres, z.brakuje) for z in przed] == [("2027-01", Decimal("1900"))]

    _zeznanie_zlozone_z_podatkiem(conn, "0", "2028-05-02 10:00")
    po = _pozycje_zaliczki_wszystkie(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2028, 6, 1)))
    assert [(z.czego_brak, z.brakuje, z.odsetki) for z in po] == [("odsetki", Decimal("0"), Decimal("238"))]


def test_zawieszony_koniec_kwartalu_nie_zdejmuje_zaliczki_kwartalnej(tmp_path, conn):
    # Działalność od 14.07.2026, ryczałt z wpłatami kwartalnymi. Przychody 1 000 zł w lipcu i sierpniu, wrzesień zawieszony
    # w całości (art. 36a u.s.u.s.). Zaliczka III kwartału: 170 + 170 + 0 = 340 zł (17 %), termin 20.10.2026.
    # Zawieszenie zdejmuje za wrzesień DRA i składkę, nie zaliczkę kwartału (art. 21 ust. 1d zwalnia tylko za okres
    # zawieszenia).
    _profil_ryczaltu(conn, "kwartalna")
    _ewidencja(_cfg(tmp_path), conn, range(7, 9))
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2026-09-01", "2026-09-30", "wniosek testowy"),
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2026, 10, 21))

    assert _pary_ryczaltu(wynik, OB_ZALICZKA_RYCZALTU) == [("2026-09", Decimal("340"))]
    assert [z.termin for z in wynik.pozycje if z.obowiazek == OB_ZALICZKA_RYCZALTU] == [date(2026, 10, 20)]
    assert [z for z in wynik.pozycje if z.okres == "2026-09" and z.obowiazek in ("ZUS DRA", OB_SKLADKA)] == []


def test_ryczalt_kwartalny_po_starcie_liczy_sie_z_potwierdzonym_kursem(tmp_path, conn):
    # Działalność od 14.07.2026. Przychody 1 000 zł miesięcznie w 2026 i w I kwartale 2027. Kurs euro na 2027 zapisany
    # z dnia 01.10.2026 (4,3770 zł), limit 200 000 euro to 875 400 zł. Przychód 2026 (6 000 zł) mieści się w limicie.
    # Zaliczka I kwartału 2027: 3 × 170 zł = 510 zł, termin 20.04.2027. Przed poprawką zostawało „nie sprawdzono”.
    _profil_ryczaltu(conn, "kwartalna")
    _ewidencja(_cfg(tmp_path), conn, range(7, 13))
    for m in (1, 2, 3):
        uslugi_ryczalt.dodaj_przychod(
            _cfg(tmp_path),
            conn,
            kontekst=kontekst_testowy(),
            data_uzyskania=date(2027, m, 15),
            kwota=Decimal("1000"),
            punkt="1",
            numer_dowodu=f"FV/2027/{m:02d}",
            data_wpisu=date(2027, m, 15),
            dzisiaj=date(2027, 4, 25),
        )
    podatki_maly.zapisz_kurs(
        conn, rok=2027, kurs=Decimal("4.3770"), tabela="193/A/NBP/2026", data_publikacji=date(2026, 10, 1)
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 4, 25))

    assert [p for p in _pary_ryczaltu(wynik, OB_ZALICZKA_RYCZALTU) if p[0] == "2027-03"] == [
        ("2027-03", Decimal("510"))
    ]
    assert [n for n in wynik.nie_sprawdzono if n.obowiazek == OB_ZALICZKA_RYCZALTU and n.okres == "2027-03"] == []


def test_odmowa_zaliczki_kwartalnej_nie_ukrywa_zaleglej_skladki(tmp_path, conn, monkeypatch):
    # Działalność od 01.01.2027, liniowy, zaliczki kwartalne bez odpowiedzi o wcześniejszej działalności: zaliczka za
    # styczeń jest odmową w `nie_sprawdzono`, a składka zdrowotna za styczeń liczy się osobno (art. 81 ust. 2c).
    # Kwotę składki podstawiamy (300 zł): test sprawdza połączenie obu obowiązków, nie stawki. Termin DRA 22.02.2027
    # (20.02 to sobota), dzisiaj 23.02.2027, więc styczeń jest zaległy.
    cfg = _cfg_od_startu(tmp_path, date(2027, 1, 1))
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        status_vat="niezarejestrowany",
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        zaliczki_sposob="kwartalne",
    )
    monkeypatch.setattr(
        uslugi_zaleglosci.podatki_deklaracja,
        "skladka_za_miesiac_wg_profilu",
        lambda conn, miesiac, **_: SimpleNamespace(skladka=Decimal("300")),
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 2, 23))

    assert [n.okres for n in wynik.nie_sprawdzono if n.obowiazek.startswith("Zaliczka PIT")] == ["2027-01"]
    assert [(z.okres, z.brakuje) for z in wynik.pozycje if z.obowiazek == uslugi_zaleglosci.OBOWIAZEK_SKLADKA_ZDROWOTNA
            and z.okres == "2027-01"] == [("2027-01", Decimal("300"))]


def test_odmowa_zaliczki_w_miesiacu_3_po_koncu_nie_daje_skladki(tmp_path, conn, monkeypatch):
    # Działalność od 01.01.2027 do 10.02.2027, liniowy, zaliczki kwartalne bez odpowiedzi o wcześniejszej działalności:
    # każdy miesiąc 2027 jest odmową (`kwartalne_dopuszczone`). Składka zdrowotna liczy się za styczeń i luty, bo działalność
    # w nich trwa. Za marzec, miesiąc 3 kwartału po końcu, składki nie ma, choć odmowa zaliczki kwartalnej idzie do
    # `nie_sprawdzono`. Kwota składki podstawiona 300 zł za każdy miesiąc. Termin składki (DRA) za styczeń to 22.02.2027
    # (20.02 to sobota), za luty 22.03.2027 (20.03 to sobota), za marzec 20.04.2027 (wtorek). Dzisiaj 23.04.2027, więc
    # marzec byłby zaległy, gdyby jego składka została wpisana.
    cfg = _cfg_od_do(tmp_path, date(2027, 1, 1), date(2027, 2, 10))
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        status_vat="niezarejestrowany",
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        zaliczki_sposob="kwartalne",
    )
    monkeypatch.setattr(
        uslugi_zaleglosci.podatki_deklaracja,
        "skladka_za_miesiac_wg_profilu",
        lambda conn, miesiac, **_: SimpleNamespace(skladka=Decimal("300")),
    )

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 4, 23))

    skladki = [
        (z.okres, z.termin, z.brakuje)
        for z in wynik.pozycje
        if z.obowiazek == uslugi_zaleglosci.OBOWIAZEK_SKLADKA_ZDROWOTNA
    ]
    assert skladki == [
        ("2027-01", date(2027, 2, 22), Decimal("300")),
        ("2027-02", date(2027, 3, 22), Decimal("300")),
    ]


def test_rozjazd_daty_konca_nie_tnie_i_zglasza_powod(tmp_path, conn, monkeypatch):
    # Config podaje koniec 30.09.2026, a wpis przekształcenia (albo KPiR) daje inny dzień: `koniec_jdg` rzuca KpirError.
    # Wtedy nic nie jest cięte (`koniec_podmiotu` daje None), a powód trafia do `nie_sprawdzono` jako „Koniec działalności”.
    # Podmieniony jest tylko odczyt daty; wiersz przekształcenia tu nie powstaje.
    def rozjazd(_cfg, _conn):
        raise uslugi_zaleglosci.KpirError("config i wpis przekształcenia podają różne dni", kod="kpir.koniec_rozjazd")

    monkeypatch.setattr(uslugi_zaleglosci.uslugi_okres_dzialalnosci, "koniec_jdg", rozjazd)
    _profil_ryczaltu(conn, "miesieczna")
    _ewidencja(_cfg(tmp_path), conn, range(7, 10))
    cfg = _cfg_od_do(tmp_path, date(2026, 7, 14), date(2026, 9, 30))

    assert uslugi_zaleglosci.koniec_podmiotu(cfg, conn) is None
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 11, 25))
    assert [(n.okres, n.obowiazek) for n in wynik.nie_sprawdzono if n.obowiazek == "Koniec działalności"] == [
        ("2026-09", "Koniec działalności")
    ]


@pytest.mark.parametrize("sposob_wplat", ["miesieczna", "kwartalna"])
def test_rozjazd_daty_konca_nie_daje_skladki_ani_zaliczki_ryczaltu_i_powod_stoi_raz(
    tmp_path, conn, monkeypatch, sposob_wplat
):
    # Ten sam rozjazd: `koniec_jdg` rzuca KpirError. Za lipiec–wrzesień ryczałt nie ma ani składki, ani zaliczki, bo nie wiadomo,
    # którą datą końca liczyć. Powodu nie wolno powtarzać za każdy miesiąc: stoi raz jako "Koniec działalności" za 2026-09.
    # Przed poprawką miesięczny ryczałt liczył zaliczkę i składkę, a kwartalny dokładał powod zaliczki drugi raz.
    def rozjazd(_cfg, _conn):
        raise uslugi_zaleglosci.KpirError("config i wpis przekształcenia podają różne dni", kod="kpir.koniec_rozjazd")

    monkeypatch.setattr(uslugi_zaleglosci.uslugi_okres_dzialalnosci, "koniec_jdg", rozjazd)
    _profil_ryczaltu(conn, sposob_wplat)
    _ewidencja(_cfg(tmp_path), conn, range(7, 10))
    cfg = _cfg_od_do(tmp_path, date(2026, 7, 14), date(2026, 9, 30))

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 11, 25))

    assert [z for z in wynik.pozycje if z.obowiazek in (OB_ZALICZKA_RYCZALTU, OB_SKLADKA)] == []
    assert [(n.okres, n.obowiazek) for n in wynik.nie_sprawdzono if n.obowiazek == "Koniec działalności"] == [
        ("2026-09", "Koniec działalności")
    ]
    assert OB_ZALICZKA_RYCZALTU not in [n.obowiazek for n in wynik.nie_sprawdzono]


def test_zwua_wlasciciela_liczy_sie_od_konca_z_wpisu_przeksztalcenia_nie_z_configu(tmp_path, conn, monkeypatch):
    # ZK3: jeden koniec podmiotu. Config podaje koniec 30.09.2026, a koniec JDG (podmieniony odczyt, jak wpis przekształcenia)
    # to 30.06.2026. ZWUA idzie od 30.06.2026: okres pozycji to 2026-06, a termin to 7 dni od ostatniego dnia tytułu, czyli
    # 30.06 + 7 = 07.07.2026 (wtorek). Przed poprawką `_zalegle_zgloszenia_zus` czytał config i dawał 2026-09.
    monkeypatch.setattr(
        uslugi_zaleglosci.uslugi_okres_dzialalnosci, "koniec_jdg", lambda _cfg, _conn: date(2026, 6, 30)
    )
    cfg = _cfg_od_do(tmp_path, date(2026, 1, 1), date(2026, 9, 30))

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 11, 25))

    zwua = [z for z in wynik.pozycje if z.obowiazek == "ZUS ZWUA właściciela"]
    assert [(z.okres, z.termin) for z in zwua] == [("2026-06", date(2026, 7, 7))]


def test_okresy_po_zakonczeniu_nie_daja_skladki_ani_zaliczki(tmp_path, conn):
    # Działalność od 14.07.2026 do 30.09.2026 (config). Ryczałt miesięczny, przychód 1 000 zł w lipcu, sierpniu i wrześniu.
    # Dzisiaj 25.11.2026: październik i później są po zakończeniu, więc nie ma dla nich składki ani zaliczki (U4). Lipiec–wrzesień
    # zostają: zaliczka 170 zł za każdy miesiąc (art. 21 ust. 1), termin każdej po 20. dniu następnego miesiąca.
    _profil_ryczaltu(conn, "miesieczna")
    _ewidencja(_cfg(tmp_path), conn, range(7, 10))
    cfg = _cfg_od_do(tmp_path, date(2026, 7, 14), date(2026, 9, 30))

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 11, 25))

    assert [z for z in wynik.pozycje if z.okres >= "2026-10"] == []
    assert _pary_ryczaltu(wynik, OB_ZALICZKA_RYCZALTU) == [
        ("2026-07", ZALICZKA_1000),
        ("2026-08", ZALICZKA_1000),
        ("2026-09", ZALICZKA_1000),
    ]


def _cfg_od_do(tmp_path, start: date, koniec: date) -> Konfiguracja:
    return Konfiguracja(katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": start, "data_zakonczenia": koniec, "status_vat": "niezarejestrowany"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def test_pit4_po_zakonczeniu_zostaje_a_zaliczka_wlasciciela_nie(tmp_path, conn, monkeypatch):
    # Art. 38 ust. 1 i art. 42 ust. 1 ustawy o PIT: płatnik składa PIT-4 za miesiąc wypłaty, także po zakończeniu
    # działalności. Koniec 30.09.2026, wypłata wynagrodzeń 10.10.2026: zaliczka PIT-4 za październik (termin 20.11.2026, piątek)
    # zostaje na liście. Lista płac jest tu zastąpiona stubem `zaliczki_pit4_po_miesiacu_wyplaty`, bo test sprawdza regułę
    # zaległości, a nie listę. Zaliczka ryczałtu właściciela za październik nie wchodzi: działalność się skończyła.
    monkeypatch.setattr(place_lista, "zaliczki_pit4_po_miesiacu_wyplaty", lambda _conn: {"2026-10": Decimal("291")})
    _profil_ryczaltu(conn, "miesieczna")
    cfg = _cfg_od_do(tmp_path, date(2026, 7, 14), date(2026, 9, 30))

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 11, 25))

    po_koncu = [(p.obowiazek, p.okres, p.termin, p.brakuje) for p in wynik.pozycje if p.okres > "2026-09"]
    assert po_koncu == [("Zaliczka PIT-4", "2026-10", date(2026, 11, 20), Decimal("291"))]


def test_zawieszony_miesiac_ryczaltu_bez_zaliczki_miesiecznej(tmp_path, conn):
    # Art. 21 ust. 1d ustawy o ryczałcie: za miesiąc zawieszenia w całości zaliczki miesięcznej nie ma. Przychód 1 000 zł
    # w lipcu, sierpniu i wrześniu 2026, sierpień w całości zawieszony. Zaliczka 17 % = 170 zł za lipiec (termin 20.08.2026)
    # i za wrzesień (termin 20.10.2026). Za sierpień (termin 20.09.2026) zaliczki nie ma.
    _profil_ryczaltu(conn, "miesieczna")
    _ewidencja(_cfg(tmp_path), conn, range(7, 10))
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2026-08-01", "2026-08-31", "wniosek testowy"),
    )
    cfg = _cfg_od_startu(tmp_path, date(2026, 7, 14))

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 10, 21))

    zaliczka = terminarz_model.opis_formy("ryczalt").zaliczka
    assert [(p.okres, p.termin, p.brakuje) for p in wynik.pozycje if p.obowiazek == zaliczka] == [
        ("2026-07", date(2026, 8, 20), Decimal("170")),
        ("2026-09", date(2026, 10, 20), Decimal("170")),
    ]


def test_zawieszony_caly_kwartal_ryczaltu_bez_zaliczki_kwartalnej(tmp_path, conn):
    # Art. 21 ust. 1d ustawy o ryczałcie: zaliczki kwartalnej nie ma przy zawieszeniu całego kwartału. Przychód 1 000 zł
    # w lipcu, sierpniu i wrześniu 2026, cały III kwartał zawieszony. Zaliczka 3 × 170 zł = 510 zł (termin 20.10.2026)
    # nie wchodzi: `_zaleglosci_ryczaltu` pomija zaliczkę kwartalną, gdy zawieszony jest cały kwartał.
    _profil_ryczaltu(conn, "kwartalna")
    _ewidencja(_cfg(tmp_path), conn, range(7, 10))
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        ("2026-07-01", "2026-09-30", "wniosek testowy"),
    )
    cfg = _cfg_od_startu(tmp_path, date(2026, 7, 1))

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 10, 21))

    zaliczka = terminarz_model.opis_formy("ryczalt").zaliczka
    assert [p for p in wynik.pozycje if p.obowiazek == zaliczka] == []


# --- HH1: płatnik po zakończeniu działalności, miesiąc z wypłatą z zatwierdzonej listy ---

_PESEL_PRACOWNICA = "90010100009"  # 1990-01-01, jak w test_place_obowiazek.py


def _cfg_platnika(tmp_path, *, forma: str, koniec: date | None = None) -> Konfiguracja:
    dzialalnosc = {"data_rozpoczecia": date(2026, 1, 1), "status_vat": "niezarejestrowany"}
    if koniec is not None:
        dzialalnosc["data_zakonczenia"] = koniec
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa", "nip": "1122003017", "forma_prawna": forma},
        "dzialalnosc": dzialalnosc,
        "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        "zus": {"nazwa_skrocona_platnika": "PRZYKLAD SP Z O O", "platnik_pobiera_wynagrodzenie": True},
        "jpk": {},
    }
    if forma == "jdg":
        dane["podatnik"] = {"imie": "Jan", "nazwisko": "Testowy", "data_urodzenia": date(1975, 3, 15)}
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def _zatwierdzona_wrzesniowa_lista(cfg, conn, kontekst, *, umowa_do: str) -> None:
    """Umowa o pracę 6000 zł do `umowa_do` i zatwierdzona lista za wrzesień 2026. Wypłata wypada w październiku:
    termin ustawowy z `termin_wyplaty_wynagrodzenia` (10.10.2026 to sobota, więc ostatni dzień wypłaty to 9.10)."""
    umowa_id = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Anna",
        nazwisko="Testowa",
        pesel=_PESEL_PRACOWNICA,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=umowa_do,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-09",
        data_wyplaty_tekst=uslugi_place.termin_wyplaty_wynagrodzenia("2026-09").isoformat(),
        numer_tekst="09/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst="6000.00",
        godziny_tekst=None,
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def _dra_za(wynik, okres: str) -> set[str]:
    return {p.czego_brak for p in wynik.pozycje if p.obowiazek == "ZUS DRA" and p.okres == okres}


@pytest.fixture
def conn_bez_wlasciciela(tmp_path):
    """Baza bez właściciela z `zasiej_zbieg_tytulow`: scena wpisuje własnego, a przy dwóch aktywnych program nie wie,
    czyj PESEL wpisać do DRA, i nie liczy wpłaty."""
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_jdg_po_koncu_wyplata_pazdziernik_daje_dra_i_pit4_bez_skladek_wlasciciela(
    tmp_path, conn_bez_wlasciciela, kontekst
):
    conn = conn_bez_wlasciciela
    # Działalność do 30.09.2026, umowa pracownicy do 30.09.2026, lista za wrzesień zatwierdzona, wypłata w październiku.
    # Płatnik składa DRA za miesiąc wypłaty (art. 38 ust. 1 i art. 42 ust. 1 ustawy o PIT, art. 4 pkt 2 u.s.u.s.), więc
    # w zaległościach są: złożenie DRA za październik, wpłata DRA za październik i zaliczka PIT-4 z tej wypłaty.
    # Składki i zaliczka właściciela za październik nie wchodzą, bo działalność się skończyła. Za listopad nie ma DRA.
    # Zaliczka PIT-4 ręcznie: składki społeczne pracownicy 585,60 + 90,00 + 147,00 = 822,60, podstawa 6000 − 822,60 − 250
    # (KUP) = 4927,40 zł, czyli 4927 zł; 12 % = 591,24, czyli 591 zł. Bez kwoty 300 zł, bo PIT-2 nie jest złożony.
    oznacz_podmiot(conn)
    cfg = _cfg_platnika(tmp_path, forma="jdg", koniec=date(2026, 9, 30))
    _profil_liniowy(conn, od=date(2026, 1, 1))
    _wlasciciel_jdg(conn)
    _stopa(cfg, conn, kontekst)
    _zatwierdzona_wrzesniowa_lista(cfg, conn, kontekst, umowa_do="2026-09-30")

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 12, 16))

    assert _dra_za(wynik, "2026-10") == {"złożenie", "wpłata"}
    assert _dra_za(wynik, "2026-11") == set()
    wplaty_dra = [p for p in wynik.pozycje if p.obowiazek == "ZUS DRA" and p.czego_brak == "wpłata"]
    assert [p.brakuje > 0 for p in wplaty_dra if p.okres == "2026-10"] == [True]
    pit4 = [p for p in wynik.pozycje if p.obowiazek == "Zaliczka PIT-4"]
    assert [(p.okres, p.czego_brak, p.brakuje) for p in pit4] == [("2026-10", "wpłata", Decimal("591"))]
    wlasciciel = {
        uslugi_zaleglosci.OBOWIAZEK_SKLADKA_ZDROWOTNA,
        uslugi_rozliczenie.NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA,
    }
    assert [
        p.obowiazek
        for p in wynik.pozycje
        if p.okres == "2026-10"
        and (
            p.obowiazek in wlasciciel
            or (p.obowiazek.startswith("Zaliczka PIT") and p.obowiazek != "Zaliczka PIT-4")
        )
    ] == []


def test_dzialalnosc_trwa_ostatnia_umowa_do_30_09_wyplata_pazdziernik_daje_zlozenie_dra(tmp_path, conn, kontekst):
    # Działalność trwa, ostatnia umowa do 30.09.2026, lista za wrzesień wypłacona w październiku. Spółka (księgi handlowe,
    # termin 15. dnia): za październik nie ma umowy, ale zatwierdzona lista z wypłatą tworzy miesiąc płatnika, więc
    # złożenie DRA za październik jest. Termin: 15.11.2026 to niedziela, więc 16.11.2026.
    oznacz_podmiot(conn)
    cfg = _cfg_platnika(tmp_path, forma="sp_zoo")
    _stopa(cfg, conn, kontekst)
    _zatwierdzona_wrzesniowa_lista(cfg, conn, kontekst, umowa_do="2026-09-30")

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 12, 16))

    assert "złożenie" in _dra_za(wynik, "2026-10")
    assert _dra_za(wynik, "2026-11") == set()


def test_wykreslona_spolka_po_koncu_dra_tylko_za_miesiac_z_wyplata(tmp_path, conn, kontekst, monkeypatch):
    # Spółka wykreślona z KRS 30.09.2026. Umowa z kodem nachodzi na wrzesień i październik, zatwierdzona wypłata jest
    # tylko za wrzesień. Po wykreśleniu DRA za październik zostaje tylko z wypłatą, więc go nie ma; wrzesień zostaje.
    # Predykat płatnika podstawiony: test pilnuje, że po wykreśleniu idzie `tylko_wyplaty=True`; regułę listy liczy kartoteka.
    oznacz_podmiot(conn)
    cfg = _cfg_platnika(tmp_path, forma="sp_zoo", koniec=date(2026, 9, 30))
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="wykreslenie", data=date(2026, 9, 30), kontekst=kontekst)

    def platnik(_conn, okres, *, z_roboczymi=False, tylko_wyplaty=False):
        if tylko_wyplaty:
            return okres == "2026-09"
        return okres in ("2026-09", "2026-10")

    monkeypatch.setattr(place_kartoteka, "czy_platnik_skladek", platnik)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 12, 16))

    assert [okres for obowiazek, okres in _klucze(wynik, "złożenie") if obowiazek == "ZUS DRA"] == ["2026-09"]


def test_wykreslona_spolka_z_umowa_bez_konca_dra_tylko_za_miesiac_z_wyplata_na_prawdziwych_wierszach(
    tmp_path, conn, kontekst
):
    # ZK4 (ZA5): bez podmiany `czy_platnik_skladek`. Umowa o pracę bez daty końca (od 1.01.2026, do odwołania) i zatwierdzona lista
    # za wrzesień z wypłatą w październiku. Spółka wykreślona z KRS 30.09.2026. Październik ma DRA, bo wypłata z zatwierdzonej
    # listy go tworzy. Listopad ma umowę, ale bez wypłaty DRA nie ma: po wykreśleniu liczy się tylko `tylko_wyplaty`. Bez tej
    # reguły listopad dostałby złożenie, bo umowa bez końca trwa. Termin DRA za listopad (15.12) minął przed 16.12.2026.
    oznacz_podmiot(conn)
    cfg = _cfg_platnika(tmp_path, forma="sp_zoo", koniec=date(2026, 9, 30))
    _stopa(cfg, conn, kontekst)
    _zatwierdzona_wrzesniowa_lista(cfg, conn, kontekst, umowa_do=None)
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="wykreslenie", data=date(2026, 9, 30), kontekst=kontekst)

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 12, 16))

    assert "złożenie" in _dra_za(wynik, "2026-10")
    assert _dra_za(wynik, "2026-11") == set()


def test_spolka_konczy_sie_wykresleniem_z_krs_a_nie_data_zakonczenia(tmp_path, conn, kontekst):
    # Spółka VAT czynna od 1.01.2026, data zakończenia działalności 30.09.2026, dzień 16.12.2026. Do wykreślenia z KRS
    # spółka istnieje, więc JPK_V7M za październik (termin 25.11.2026) jest zaległy. Po wpisaniu wykreślenia z
    # 30.09.2026 za październik pozycji nie ma, a wrzesień (termin 26.10.2026, bo 25.10 to niedziela) zostaje.
    # Ta sama reguła (`koniec_podmiotu`) rządzi Skrzynką.
    oznacz_podmiot(conn)
    cfg = _cfg_platnika(tmp_path, forma="sp_zoo", koniec=date(2026, 9, 30))
    _profil_vat(conn, od=date(2026, 1, 1), do=None, status_vat="czynny")

    przed = _klucze(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 12, 16)), "złożenie")
    uslugi_zdarzenia.zapisz_zdarzenie(conn, rodzaj="wykreslenie", data=date(2026, 9, 30), kontekst=kontekst)
    po = _klucze(uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 12, 16)), "złożenie")

    assert ("JPK_V7M", "2026-09") in przed and ("JPK_V7M", "2026-10") in przed
    assert ("JPK_V7M", "2026-09") in po
    assert ("JPK_V7M", "2026-10") not in po


# --- HH2: zaliczki uproszczone i rok ze stratą: należność z zeznania 0, bez pozycji ---


def test_zaliczki_uproszczone_rok_ze_strata_nie_daje_naleznosci_z_zeznania(tmp_path, conn, monkeypatch):
    # Art. 44 ust. 6b ustawy o PIT (zaliczki uproszczone) i strata 2026: podatek narastająco 0, więc żadna zaliczka
    # nie przekracza zera, a zeznanie PIT-36L z podatkiem 0 daje należność 0. Bez pozycji zaliczki i bez „Dopłaty z
    # zeznania”. Podatek narastający ustawia `_nalezne_narastajaco` (jak w teście uproszczonym wyżej), a zobowiązanie
    # zeznania 0 zł idzie z pliku. Ostatnia asercja pilnuje, że wyliczenie za 2026 nie zakończyło się odmową.
    _profil_uproszczony(conn)
    _nalezne_narastajaco(monkeypatch, {})
    zeznanie_plik.zapisz(
        conn, rodzaj="PIT-36L", rok=2026, cel_zlozenia=1, sha256="c" * 64, zobowiazanie=Decimal("0"),
        zaliczki_nie_przez_podatnika=Decimal("0"),
    )
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2027-04-30 10:00",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
        sha256_pliku="c" * 64,
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 5, 4))

    assert [
        p
        for p in wynik.pozycje
        if p.obowiazek.startswith("Zaliczka PIT") or p.obowiazek == "Dopłata z zeznania"
    ] == []
    assert [n for n in wynik.nie_sprawdzono if n.okres == "2026-12"] == []


def test_polecenie_zalegle_dra_w_miesiacu_wakacji_wskazuje_droge_platnika(tmp_path, conn, monkeypatch):
    """W miesiącu wakacji składkowych zaległość DRA podaje polecenie płatnika, bo `zlozenia dodaj` (DRA
    właściciela) odmawia przy pliku płatnika. Funkcja prywatna wołana wprost: pełny `zaleglosci` liczy też zaliczki
    i składki, a to nie dotyczy tej pozycji. Bez poprawki wakacyjny miesiąc dostaje `zlozenia dodaj`."""
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(uslugi_zus, "wakacje_wlasciciela", lambda cfg_, conn_, okres: okres == "2026-09")
    polecenie = uslugi_zaleglosci._polecenie_zlozenia_dra(cfg, conn, "2026-09")
    assert "python -m eliczydlo zus dra-rca-kedu-zlozenie --okres 2026-09" in polecenie
    assert "zlozenia dodaj" not in polecenie
    assert "zlozenia dodaj" in uslugi_zaleglosci._polecenie_zlozenia_dra(cfg, conn, "2026-08")


def test_polecenie_zalegle_dra_bez_ustalonego_trybu_podaje_powod(tmp_path, conn, monkeypatch):
    """Gdy tryb składek za miesiąc nie daje się ustalić, pozycja niesie powód z wyjątku, a nie zgadniętą drogę.
    Wyjątek w pętli zaległości przerwałby cały wykaz, więc zamiast niego jest treść powodu."""
    cfg = _cfg(tmp_path)

    def _brak_trybu(cfg_, conn_, okres):
        raise PodatkiError("brak trybu składek za test", kod="podatki.test")

    monkeypatch.setattr(uslugi_zus, "wakacje_wlasciciela", _brak_trybu)
    assert "brak trybu składek za test" in uslugi_zaleglosci._polecenie_zlozenia_dra(cfg, conn, "2026-09")


# --- należności po zakończeniu działalności: koniec 28.02.2026, sprawdzenie 22.06.2026 ---

DZIS_PO_KONCU = date(2026, 6, 22)
MIESIACE_PO_KONCU = ("2026-03", "2026-04", "2026-05")


@pytest.fixture
def baza(tmp_path):
    polaczenie = db.polacz(tmp_path / "baza.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg_z_koncem(tmp_path) -> Konfiguracja:
    return Konfiguracja(katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {
                "data_rozpoczecia": date(2026, 1, 1),
                "data_zakonczenia": date(2026, 2, 28),
                "status_vat": "niezarejestrowany",
            },
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _profil_jdg(conn, *, zaliczki_sposob, status_vat="niezarejestrowany", czestotliwosc_jpk="miesieczna") -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        metoda_kasowa=False,
        zaliczki_sposob=zaliczki_sposob,
        # Kwartalne w roku startu 2026 wymagają odpowiedzi o wcześniejszej działalności (art. 22k ust. 11).
        wczesniejsza_dzialalnosc=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _zasiej_wlasciciela_do(conn, *, koniec_tytulu) -> None:
    """Właściciel JDG z pełnym ZUS (podstawa 5 652,00 zł, bez wpłat) i okresem ubezpieczenia od 1.01.2026
    do `koniec_tytulu`; `None` to okres otwarty."""
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIELA_TESTOWY, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=koniec_tytulu,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="5652.00",
    )


def _zaliczka_udawana(monkeypatch, *, narastajaco, zdrowotna=None) -> None:
    """Zastępuje wyliczenie zaliczki i składki zdrowotnej liczbami wpisanymi ręcznie w teście. Po końcu
    działalności odmawia jak silnik, tą samą `sprawdz_okres_nie_po_zakonczeniu`."""
    zdrowotna = zdrowotna or {}

    def dane_zaliczki(cfg, conn, okres):
        sprawdz_okres_nie_po_zakonczeniu(cfg, conn, okres)
        return SimpleNamespace(
            wynik=SimpleNamespace(
                zaliczka_narastajaco=narastajaco.get(okres, Decimal("0")),
                skladka_zdrowotna=zdrowotna.get(okres, Decimal("0")),
            )
        )

    monkeypatch.setattr(uslugi_podatki, "dane_zaliczki", dane_zaliczki)


def test_zaliczki_miesieczne_za_styczen_i_luty_zostaja_po_koncu_dzialalnosci(tmp_path, baza, monkeypatch):
    # Zaliczki miesięczne, bez wpłat. Podatek narastająco 1 900 zł na koniec stycznia (10 000 zł × 19 %) i 3 800 zł
    # na koniec lutego (20 000 zł × 19 %). Termin za styczeń 20.02.2026 (piątek). Pozycja jest jedna na rok: okres
    # i termin pierwszego miesiąca z progiem, kwota to niewpłacony podatek narastająco z ostatniego miesiąca (luty).
    # Miesiące po końcu nie zerują roku, więc pozycja dalej jest w zaległościach w czerwcu.
    _zaliczka_udawana(monkeypatch, narastajaco={"2026-01": Decimal("1900"), "2026-02": Decimal("3800")})
    _profil_jdg(baza, zaliczki_sposob=None)
    _zasiej_wlasciciela_do(baza, koniec_tytulu=None)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg_z_koncem(tmp_path), baza, dzisiaj=DZIS_PO_KONCU)

    zaliczki = [(z.okres, z.termin, z.brakuje) for z in wynik.pozycje if z.obowiazek.startswith("Zaliczka PIT")]
    assert zaliczki == [("2026-01", date(2026, 2, 20), Decimal("3800"))]


def test_kwartalna_zaliczka_za_marzec_jest_raz_z_terminem_20_04(tmp_path, baza, monkeypatch):
    # Zaliczka kwartalna płatna tylko za marzec, termin 20.04.2026 (poniedziałek). Podatek narastająco do lutego,
    # miesiąca zakończenia, 1 900 zł (10 000 zł × 19 %), i tyle jest za kwartał. Składka zdrowotna z wyliczenia
    # za luty (300 zł) należy się za luty, a za marzec nie.
    _zaliczka_udawana(
        monkeypatch,
        narastajaco={"2026-02": Decimal("1900")},
        zdrowotna={"2026-02": Decimal("300")},
    )
    _profil_jdg(baza, zaliczki_sposob="kwartalne")
    _zasiej_wlasciciela_do(baza, koniec_tytulu=None)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg_z_koncem(tmp_path), baza, dzisiaj=DZIS_PO_KONCU)

    zaliczki = [(z.okres, z.termin, z.brakuje) for z in wynik.pozycje if z.obowiazek.startswith("Zaliczka PIT")]
    assert zaliczki == [("2026-03", date(2026, 4, 20), Decimal("1900"))]
    zdrowotna = [z.okres for z in wynik.pozycje if z.obowiazek == uslugi_zaleglosci.OBOWIAZEK_SKLADKA_ZDROWOTNA]
    assert zdrowotna == ["2026-02"]
    assert [z.okres for z in wynik.pozycje if z.okres in ("2026-04", "2026-05")] == []
    assert [n for n in wynik.nie_sprawdzono if n.okres in MIESIACE_PO_KONCU] == []


@pytest.mark.parametrize("koniec_tytulu", [None, date(2026, 2, 28)], ids=["okres_otwarty", "okres_zamkniety"])
def test_po_zakonczeniu_nie_ma_dra_ani_skladek_za_marzec_do_maja(tmp_path, baza, monkeypatch, koniec_tytulu):
    # Za marzec, kwiecień i maj nie ma złożenia DRA, wpłaty DRA, składek społecznych właściciela, zdrowotnej ani
    # „nie sprawdzono”. Okres ubezpieczenia właściciela otwarty albo zamknięty 28.02.2026: wynik ten sam.
    _zaliczka_udawana(monkeypatch, narastajaco={"2026-01": Decimal("1900"), "2026-02": Decimal("3800")})
    _profil_jdg(baza, zaliczki_sposob=None)
    _zasiej_wlasciciela_do(baza, koniec_tytulu=koniec_tytulu)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg_z_koncem(tmp_path), baza, dzisiaj=DZIS_PO_KONCU)

    assert [(z.obowiazek, z.okres) for z in wynik.pozycje if z.okres in MIESIACE_PO_KONCU] == []
    assert [(n.obowiazek, n.okres) for n in wynik.nie_sprawdzono if n.okres in MIESIACE_PO_KONCU] == []


def test_osoba_w_kartotece_po_koncu_dzialalnosci_zostawia_zlozenie_dra(tmp_path, baza, monkeypatch):
    # Umowa osoby trwa jeszcze w marcu, po końcu działalności 28.02.2026. Płatnik składa za nią DRA za marzec,
    # a za kwiecień i maj, bez osób, już nie. Składek właściciela za marzec nie ma.
    _zaliczka_udawana(monkeypatch, narastajaco={})
    _profil_jdg(baza, zaliczki_sposob=None)
    _zasiej_wlasciciela_do(baza, koniec_tytulu=date(2026, 2, 28))
    monkeypatch.setattr(
        uslugi_zaleglosci.place_kartoteka, "czy_platnik_skladek", lambda _conn, okres: okres == "2026-03"
    )
    monkeypatch.setattr(uslugi_zus, "dra_za_okres", lambda *_a, **_k: False)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg_z_koncem(tmp_path), baza, dzisiaj=DZIS_PO_KONCU)

    po_koncu = [(z.obowiazek, z.czego_brak, z.okres) for z in wynik.pozycje if z.okres in MIESIACE_PO_KONCU]
    assert po_koncu == [("ZUS DRA", "złożenie", "2026-03")]


def _profil_do_konca(conn, *, status_vat: str, czestotliwosc_jpk: str) -> None:
    # Profil kończy się 28.02.2026, dniem zakończenia działalności (`_cfg_z_koncem`), i nie obejmuje marca.
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 2, 28),
        forma_opodatkowania="liniowy",
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        metoda_kasowa=False,
        zaliczki_sposob=None,
        wczesniejsza_dzialalnosc=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def test_vat_kwartalny_po_zamknieciu_profilu_bierze_metode_z_dnia_konca(tmp_path, baza, monkeypatch):
    # Profil kwartalny czynny do 28.02.2026. Marzec, miesiąc 3 kwartału po końcu, nie ma profilu, więc metodę bierze się
    # z dnia 28.02.2026 (kwartalna). Wpłata VAT za kwartał jest jedna: P_51 ręcznie 500 zł. Wcześniej `jpk_kwartalny` dawało
    # None i pozycja znikała po cichu.
    _zaliczka_udawana(monkeypatch, narastajaco={})
    _profil_do_konca(baza, status_vat="czynny", czestotliwosc_jpk="kwartalna")
    monkeypatch.setattr(podatki_profil, "jpk_dotyczy_okresu", lambda *_a, **_k: True)
    monkeypatch.setattr(
        jpk_dane,
        "zbierz_kwartal",
        lambda *_a, **_k: SimpleNamespace(kwartal_dane=SimpleNamespace(p_51_do_zaplaty=Decimal("500"))),
    )
    monkeypatch.setattr(jpk_dane, "nalezny_vat_po_obnizeniu", lambda *_a, **_k: Decimal("500"))

    wynik = uslugi_zaleglosci.zaleglosci(_cfg_z_koncem(tmp_path), baza, dzisiaj=DZIS_PO_KONCU)

    vat = [(z.okres, z.brakuje) for z in wynik.pozycje if z.obowiazek == "VAT (kwartał)"]
    assert vat == [("2026-03", Decimal("500"))]


def test_vat_po_zamknieciu_bez_metody_z_dnia_konca_idzie_do_nie_sprawdzono(tmp_path, baza, monkeypatch):
    # Ten sam profil, ale niezarejestrowany: dzień końca nie ma metody JPK (status nie jest czynny), więc za marzec
    # ma być pozycja w `nie_sprawdzono`, a nie cisza i nie zgadywana metoda. Wpłaty VAT za kwartał nie ma w liście.
    _zaliczka_udawana(monkeypatch, narastajaco={})
    _profil_do_konca(baza, status_vat="niezarejestrowany", czestotliwosc_jpk="kwartalna")
    monkeypatch.setattr(podatki_profil, "jpk_dotyczy_okresu", lambda *_a, **_k: True)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg_z_koncem(tmp_path), baza, dzisiaj=DZIS_PO_KONCU)

    assert [z for z in wynik.pozycje if z.obowiazek == "VAT (kwartał)"] == []
    assert [n.okres for n in wynik.nie_sprawdzono if n.obowiazek == "JPK_V7M" and n.okres == "2026-03"] == ["2026-03"]


def test_zwolniony_z_vat_koniec_w_srodku_kwartalu_bez_jpk_i_vat_za_miesiac_3(tmp_path, baza, monkeypatch):
    # Zwolniony z VAT do 28.02.2026 (koniec działalności w środku I kwartału). Marzec, miesiąc 3 kwartału po końcu, ma JPK
    # i VAT tylko wtedy, gdy podatnik składał JPK w lutym. Zwolniony nie składał, więc za marzec nie ma ani pozycji, ani wpisu
    # w `nie_sprawdzono`. Przed poprawką metodę brano z dnia końca, profil zwolniony jej nie daje, więc JPK szło do „nie sprawdzono”.
    _zaliczka_udawana(monkeypatch, narastajaco={})
    podatki_profil.zapisz(
        baza,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 2, 28),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        wylaczenia_art113=(),
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
        zaliczki_sposob=None,
        wczesniejsza_dzialalnosc=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )

    wynik = uslugi_zaleglosci.zaleglosci(_cfg_z_koncem(tmp_path), baza, dzisiaj=DZIS_PO_KONCU)

    assert [z for z in wynik.pozycje if z.okres == "2026-03" and z.obowiazek.startswith(("JPK", "VAT"))] == []
    assert [n for n in wynik.nie_sprawdzono if n.okres == "2026-03" and ("JPK" in n.obowiazek or "VAT" in n.obowiazek)] == []


def test_vat_kwartalny_za_marzec_jest_raz_po_koncu(tmp_path, baza, monkeypatch):
    # Wpłata VAT za kwartał jest jedna, za marzec. P_51 ręcznie: 500 zł. Rachunek VAT jest podmieniony, bo
    # sprzedaż nie jest przedmiotem tego testu.
    _zaliczka_udawana(monkeypatch, narastajaco={})
    _profil_jdg(baza, zaliczki_sposob=None, status_vat="czynny", czestotliwosc_jpk="kwartalna")
    _zasiej_wlasciciela_do(baza, koniec_tytulu=None)
    monkeypatch.setattr(podatki_profil, "jpk_dotyczy_okresu", lambda *_a, **_k: True)
    monkeypatch.setattr(podatki_profil, "jpk_kwartalny", lambda *_a, **_k: True)
    monkeypatch.setattr(
        jpk_dane,
        "zbierz_kwartal",
        lambda *_a, **_k: SimpleNamespace(kwartal_dane=SimpleNamespace(p_51_do_zaplaty=Decimal("500"))),
    )
    monkeypatch.setattr(jpk_dane, "nalezny_vat_po_obnizeniu", lambda *_a, **_k: Decimal("500"))

    wynik = uslugi_zaleglosci.zaleglosci(_cfg_z_koncem(tmp_path), baza, dzisiaj=DZIS_PO_KONCU)

    vat = [(z.okres, z.brakuje) for z in wynik.pozycje if z.obowiazek == "VAT (kwartał)"]
    assert vat == [("2026-03", Decimal("500"))]


def _zakup_z_vat_bez_xml(conn, sciezka: str) -> int:
    """Zakup 1000 + VAT 230 w 01.2027 z pełnym prawem do odliczenia i ścieżką XML, której plik nie istnieje.
    Taki zakup na kopii laptopa nie ma terminu, więc `korekty_vat` daje mu pozycję `brak_xml`."""
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu  # noqa: PLC0415 — ta sama fabryka co w korektach
    from eliczydlo.rejestr_vat import model as rv  # noqa: PLC0415

    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (sciezka, faktura))
    conn.commit()
    return faktura


def test_zaleglosci_z_kopii_nie_licza_wplaty_vat_gdy_brak_xml_zakupu(tmp_path, conn):
    """Na kopii laptopa (`z_kopii=True`) zakup bez XML daje zaniżony P_51: K_46 nie jest policzony. Wpłata VAT okresu
    idzie więc do `nie_sprawdzono` z powodem (obowiązek „wpłata VAT”, zdanie o K_46), a nie do kwoty do zapłaty.
    Liczby ręcznie: zakup 230 zł VAT w 01.2027 z pełnym prawem do odliczenia, XML wpisany w bazie, pliku nie ma.
    Faktura jest z 4.01.2027, więc 90 dni mija najwcześniej 4.04.2027 i K_46 może wejść dopiero do kwietnia
    (art. 89b ust. 1). Termin VAT za kwiecień to 25.05.2027."""
    cfg = _cfg(tmp_path, status_vat="czynny")
    _profil_vat(conn, od=date(2026, 7, 14), do=None, status_vat="czynny")
    _zakup_z_vat_bez_xml(conn, str(tmp_path / "brak-faktury.xml"))

    z_kopii = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 5, 26), z_kopii=True)

    wplata_vat = [n for n in z_kopii.nie_sprawdzono if n.obowiazek == "wpłata VAT" and n.okres == "2027-04"]
    assert wplata_vat, "wpłata VAT okresu z brakującym XML zakupu ma być w nie_sprawdzono"
    assert "K_46" in wplata_vat[0].powod
    assert not [p for p in z_kopii.pozycje if p.obowiazek == "VAT" and p.okres == "2027-04"]


def _pozycja_jpk(obowiazek: str, czego_brak: str, okres: str) -> uslugi_zaleglosci.Zaleglosc:
    return uslugi_zaleglosci.Zaleglosc(
        obowiazek=obowiazek,
        czego_brak=czego_brak,
        okres=okres,
        termin=date(2026, 12, 25),
        termin_ustawowy=date(2026, 12, 25),
        dni_po_terminie=0,
        brakuje=None,
        zdanie="Zaległość.",
        naprawa="",
    )


def test_kolejne_okresy_bez_jpk_liczy_nieprzerwany_ciag_z_okresem():
    pozycje = [
        _pozycja_jpk("JPK_V7M", "złożenie", "2026-11"),
        _pozycja_jpk("JPK_V7M", "złożenie", "2026-12"),
        _pozycja_jpk("JPK_V7M", "złożenie", "2027-01"),
        _pozycja_jpk("JPK_V7M", "złożenie", "2026-08"),
        # Wpłata VAT nie jest brakiem złożenia, więc nie wydłuża ciągu.
        _pozycja_jpk("VAT", "wpłata", "2026-09"),
    ]

    zal = uslugi_zaleglosci.Zaleglosci(na_dzien=date(2026, 12, 23), pozycje=tuple(pozycje), nie_sprawdzono=())

    assert uslugi_zaleglosci.kolejne_okresy_bez_jpk(zal, "JPK_V7M", "2026-12") == (3, False)
    assert uslugi_zaleglosci.kolejne_okresy_bez_jpk(zal, "JPK_V7M", "2026-08") == (1, False)
    assert uslugi_zaleglosci.kolejne_okresy_bez_jpk(zal, "JPK_V7M", "2026-09") == (0, False)


def test_kolejne_okresy_bez_jpk_v7k_liczy_tylko_deklaracje_kwartalne():
    # Ewidencja za 2026-11 bez złożenia nie tworzy okresu kwartałowego: liczy się tylko deklaracja za 2026-12 i 2026-09.
    pozycje = [
        _pozycja_jpk("JPK_V7K", "złożenie", "2026-09"),
        _pozycja_jpk("JPK_V7K", "złożenie", "2026-11"),
        _pozycja_jpk("JPK_V7K", "złożenie", "2026-12"),
    ]
    zal = uslugi_zaleglosci.Zaleglosci(na_dzien=date(2026, 12, 23), pozycje=tuple(pozycje), nie_sprawdzono=())

    assert uslugi_zaleglosci.kolejne_okresy_bez_jpk(zal, "JPK_V7K", "2026-12") == (2, False)


def test_kolejne_okresy_bez_jpk_podaje_co_najmniej_przy_nieznanym_sasiedzie():
    pozycje = [_pozycja_jpk("JPK_V7M", "złożenie", "2026-12")]
    nieznane = (uslugi_zaleglosci.Nieustalone("2026-11", "JPK_V7M", "JPK_V7M: status VAT nieustalony."),)
    zal = uslugi_zaleglosci.Zaleglosci(na_dzien=date(2026, 12, 23), pozycje=tuple(pozycje), nie_sprawdzono=nieznane)

    assert uslugi_zaleglosci.kolejne_okresy_bez_jpk(zal, "JPK_V7M", "2026-12") == (1, True)


def _umowa_zlecenia(
    conn, *, do: str, kod: str = "041100", od: str = "2026-06-01", pesel: str = "90010100009"
) -> int:
    """Umowa z tytułem `kod` do `do` (041100 to zlecenie, 011000 to umowa o pracę). Zwraca id osoby. PESEL musi mieć poprawną cyfrę kontrolną, bo zapis
    osoby ją sprawdza; osoby w jednym teście mają różne numery."""
    ubezpieczony_id = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Piotr", nazwisko="Zlecony", pesel=pesel, rola="pracownik"
    )
    # Schemat wiąże rodzaj z kodem: 011000 to umowa o pracę (grupa 01), 041100 to umowa zlecenia.
    rodzaj = "umowa_o_prace" if kod == "011000" else "umowa_zlecenia"
    conn.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, kod_tytulu, kup, pit2, ppk) "
        "VALUES (?, ?, ?, ?, ?, 'podstawowe', 0, 'nie_uczestniczy')",
        (ubezpieczony_id, rodzaj, od, do, kod),
    )
    conn.commit()
    return ubezpieczony_id


def test_zwua_umowy_zleceniobiorcy_po_terminie_jest_zaleglosc_i_znika_po_odnotowaniu(tmp_path, conn):
    # Umowa zlecenia do 01.03.2027 bez ZWUA. Ostatni dzień tytułu to 01.03.2027, więc termin ZWUA to 7 dni od następnego
    # dnia (08.03.2027, poniedziałek, po przesunięciu na dzień roboczy). Dziś 12.03.2027: pozycja „ZUS ZWUA umowy nr N”
    # z okresem 2027-03 i terminem 08.03.2027. Po odnotowaniu złożenia ZWUA pozycji nie ma. Bez poprawki ZWUA nie jest
    # znany dla umów innych niż właściciel, więc pozycji nie ma.
    cfg = _cfg(tmp_path)
    osoba = _umowa_zlecenia(conn, do="2027-03-01")
    umowa = conn.execute("SELECT id FROM umowa_placowa WHERE ubezpieczony_id = ?", (osoba,)).fetchone()[0]

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 12))
    zwua = [z for z in wynik.pozycje if z.obowiazek.startswith("ZUS ZWUA umowy nr")]
    assert [(z.okres, z.termin) for z in zwua] == [("2027-03", date(2027, 3, 8))]
    assert zwua[0].obowiazek == f"ZUS ZWUA umowy nr {umowa}"

    # Identyfikator złożenia to ten sam, który wylicza pozycja: klucz umowy, dzień po końcu tytułu i kod (`identyfikator_zgloszenia`).
    identyfikator = uslugi_zus.identyfikator_zgloszenia(
        conn, osoba_id=osoba, klucz=f"umowa-{umowa}", data=date(2027, 3, 2), kod_umowy="041100", status_na=date(2027, 3, 1),
    )
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="ZWUA", zlozono="2027-03-05", okres="2027-03", identyfikator=identyfikator
    )
    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 12))
    assert not [z for z in wynik.pozycje if z.obowiazek.startswith("ZUS ZWUA umowy nr")]


def test_zwua_nie_powstaje_gdy_ta_sama_osoba_ma_nastepna_umowe_z_tym_samym_kodem(tmp_path, conn):
    # Dwie umowy tej samej osoby z kodem 041100: pierwsza do 01.03.2027, druga od 02.03.2027 bez końca. Druga obejmuje
    # dzień po końcu pierwszej, więc ZWUA dla pierwszej nie powstaje. Bez poprawki pozycja pojawia się mimo ciągłości.
    cfg = _cfg(tmp_path)
    osoba = _umowa_zlecenia(conn, do="2027-03-01")
    conn.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, kod_tytulu, kup, pit2, ppk) "
        "VALUES (?, 'umowa_zlecenia', '2027-03-02', NULL, '041100', 'podstawowe', 0, 'nie_uczestniczy')",
        (osoba,),
    )
    conn.commit()

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 12))

    assert not [z for z in wynik.pozycje if z.obowiazek.startswith("ZUS ZWUA umowy nr")]


def test_zwua_pracownika_grupy_01_nie_podaje_pliku_z_programu(tmp_path, conn):
    # Tytuł grupy 01 to pracownik. Generator ZWUA odmawia takiego wyrejestrowania (`zus.zgloszenie_brak_bloku_v`), więc
    # naprawa nie może podawać `zus wyrejestrowanie`. Zostaje zgłoszenie poza programem i odnotowanie. Umowa do 01.03.2027,
    # dziś 12.03.2027: pozycja z terminem 08.03.2027, a jej naprawa wskazuje tylko `zlozenia dodaj`. Bez poprawki naprawa
    # podaje polecenie, które program odrzuca.
    cfg = _cfg(tmp_path)
    _umowa_zlecenia(conn, do="2027-03-01", kod="011000")

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 12))

    (zwua,) = [z for z in wynik.pozycje if z.obowiazek.startswith("ZUS ZWUA umowy nr")]
    assert zwua.termin == date(2027, 3, 8)
    assert "zus wyrejestrowanie" not in zwua.naprawa
    assert "zlozenia dodaj --kanal inny --rodzaj ZWUA" in zwua.naprawa


def test_zwua_pracownika_grupy_01_nie_podpowiada_polecenia_generatora(tmp_path, conn):
    # Pracownik (grupa 01, kod 011000) z umową do 01.03.2027, dziś 12.03.2027. Generator ZWUA odmawia dla grupy 01
    # (`kedu.buduj_wyrejestrowanie_xml`), więc naprawa to tylko zgłoszenie poza programem i odnotowanie. Polecenie
    # `zus wyrejestrowanie --umowa` nie jest podpowiadane, bo się nie uda. Zleceniobiorca (041100) dostaje je jak dotąd.
    cfg = _cfg(tmp_path)
    pracownik = _umowa_zlecenia(conn, do="2027-03-01", kod="011000")
    zleceniobiorca = _umowa_zlecenia(conn, do="2027-03-01", kod="041100", pesel="90010100115")

    wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 12))
    zwua = {z.obowiazek: z for z in wynik.pozycje if z.obowiazek.startswith("ZUS ZWUA umowy nr")}
    opis_pracownika = next(z for k, z in zwua.items() if f"nr {_id_umowy(conn, pracownik)}" in k)
    opis_zleceniobiorcy = next(z for k, z in zwua.items() if f"nr {_id_umowy(conn, zleceniobiorca)}" in k)

    assert "zus wyrejestrowanie" not in opis_pracownika.naprawa
    assert "poza programem" in opis_pracownika.naprawa
    assert "zus wyrejestrowanie" in opis_zleceniobiorcy.naprawa


def _id_umowy(conn, osoba_id: int) -> int:
    """Id ostatniej umowy osoby: w tym teście każda osoba ma jedną umowę."""
    return conn.execute("SELECT id FROM umowa_placowa WHERE ubezpieczony_id = ? ORDER BY id DESC", (osoba_id,)).fetchone()[0]
