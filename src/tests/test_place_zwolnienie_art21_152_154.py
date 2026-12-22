"""Zwolnienia z art. 21 ust. 1 pkt 152–154 ustawy o PIT na listach płac 2027: oświadczenie
pracownika w umowie, wspólny limit z pkt 148 (art. 21 ust. 44) i odmowy bez danych.

Rachunek ręczny, listy za luty–listopad 2027, wypłaty 10. dnia następnego miesiąca, pensja 9000 zł:
- 9 × 9000 = 81 000 zł zwolnione w wypłatach marcowych–listopadowych; dziesiąta wypłata
  (lista za listopad, wypłata 10.12.2027) zwalnia 85 528 − 81 000 = 4 528 zł, opodatkowane 4 472 zł
  (art. 21 ust. 44, limit łączny).
- pkt 148 i pkt 153 w jednym roku: 148 zwalnia wypłatę przed 26. urodzinami (9000 w lutowej liście,
  wypłata 10.03), potem 153 zwalnia 8 × 9000 = 72 000 i 4 528 zł z listopadowej listy: razem 85 528 zł.

Dane fikcyjne: PESEL-y z poprawną cyfrą kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.place import kartoteka
from eliczydlo.place import pit11 as place_pit11
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

PESEL_KOBIETA_1960 = "60030112320"  # 1960-03-01, kobieta: 67 lat w 2027 r., powyżej 60. roku życia
PESEL_MEZCZYZNA_1990 = "90010112332"  # 1990-01-01, mężczyzna: 37 lat w 2027 r.
PESEL_MLODA_2001 = "01231512333"  # 2001-03-15, mężczyzna: 25 lat do 15.03.2027, potem 26 lat
PESEL_KOBIETA_1967_10_03 = "67031000029"  # 10.03.1967, kobieta: 60 lat w dniu 10.03.2027 r.
PESEL_KOBIETA_1967_11_03 = "67031100026"  # 11.03.1967, kobieta: 59 lat w dniu 10.03.2027 r.
PESEL_MEZCZYZNA_1962_10_03 = "62031000017"  # 10.03.1962, mężczyzna: 65 lat w dniu 10.03.2027 r.
PESEL_MEZCZYZNA_1962_11_03 = "62031100014"  # 11.03.1962, mężczyzna: 64 lata w dniu 10.03.2027 r.

_START = date(2027, 1, 1)


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa JDG", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": _START},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def jdg(tmp_path: Path):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "jdg.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=_START, wartosc=Decimal("0"))
    yield cfg, conn
    conn.close()


@pytest.fixture
def rejestr_2027(monkeypatch):
    """Dokłada do rejestru stawki FP, FS i FGŚP od 1.01.2027 (wartości z 2026, tylko na potrzeby testu)."""
    kopie = tuple(
        dataclasses.replace(regula, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=None)
        for regula in rejestr_regul.REGULY
        if regula.klucz in (rejestr_regul.FP_STAWKA, rejestr_regul.FS_STAWKA, rejestr_regul.FGSP_STAWKA)
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + kopie)


def _umowa(cfg, conn, *, pesel: str) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Anna",
        nazwisko="Testowa",
        pesel=pesel,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2027-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )


def _stopa(cfg, conn) -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("stopa wypadkowa"),
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )


def _oswiadczenie(cfg, conn, umowa: int, *, rodzaj: str, data: str = "2027-01-05", **kwargs) -> None:
    uslugi_place.ustaw_zwolnienie_art21(
        cfg,
        conn,
        kontekst=kontekst_testowy("zwolnienie art. 21"),
        umowa_id=umowa,
        rodzaj=rodzaj,
        data_tekst=data,
        **kwargs,
    )


def _lista(cfg, conn, *, miesiac: str, data_wyplaty: str, numer: str) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=data_wyplaty,
        numer_tekst=numer,
    )


def _pozycja(cfg, conn, *, lista_id: int, umowa_id: int, brutto: str) -> int:
    return uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja"),
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst=brutto,
    ).id


def _zatwierdz(cfg, conn, lista_id: int, dnia: date) -> None:
    uslugi_place.zatwierdz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("zatwierdzenie"), lista_id=lista_id, dzisiaj=dnia
    )


def _zaplac_miesiace_2027(cfg, conn, umowa_id: int, miesiace: range, brutto: str) -> list[int]:
    """Zatwierdzone listy za kolejne miesiące 2027 (wypłata 10. dnia następnego miesiąca).
    Zwraca id pozycji w kolejności miesięcy."""
    pozycje: list[int] = []
    for miesiac in miesiace:
        lista_id = _lista(
            cfg,
            conn,
            miesiac=f"2027-{miesiac:02d}",
            data_wyplaty=f"2027-{miesiac + 1:02d}-10",
            numer=f"{miesiac}/2027",
        )
        pozycje.append(_pozycja(cfg, conn, lista_id=lista_id, umowa_id=umowa_id, brutto=brutto))
        _zatwierdz(cfg, conn, lista_id, date(2027, miesiac + 1, 10))
    return pozycje


def _zwolnienia(conn, pozycja_id: int) -> tuple[Decimal, Decimal]:
    """(zwolniony z pkt 148, zwolniony z pkt 152–154) pozycji."""
    zw148, zw152 = conn.execute(
        "SELECT zwolniony_art21, zwolniony_152_154 FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    return Decimal(zw148), Decimal(zw152)


def test_pkt_154_wyczerpuje_limit_w_listopadzie(jdg, rejestr_2027):
    """Kobieta z PESEL-u z 1960 r. (67 lat), oświadczenie pkt 154 od 5.01.2027. Dziewięć wypłat
    po 9000 zł (marzec–listopad) zwalnia 81 000 zł; wypłata 10.12.2027 zwalnia 85 528 − 81 000 = 4 528 zł,
    opodatkowane 9000 − 4528 = 4472 zł. Przychód z pkt 152–154 nie wchodzi do pkt 148."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_KOBIETA_1960)
    _oswiadczenie(cfg, conn, umowa, rodzaj="emeryt_154")
    pozycje = _zaplac_miesiace_2027(cfg, conn, umowa, range(2, 12), "9000")

    zwolnione = [_zwolnienia(conn, p) for p in pozycje]
    assert [zw152 for _, zw152 in zwolnione] == [Decimal("9000")] * 9 + [Decimal("4528")]
    assert all(zw148 == Decimal("0") for zw148, _ in zwolnione)
    assert sum(zw152 for _, zw152 in zwolnione) == Decimal("85528")


def test_pkt_152_powrot_w_czterech_latach_od_roku_z_oswiadczenia(jdg, rejestr_2027):
    """Powrót z zagranicy, rok pierwszy z czterech lat: 2027 (2027–2030). Ten sam rachunek co pkt 154."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_MEZCZYZNA_1990)
    _oswiadczenie(cfg, conn, umowa, rodzaj="powrot_152", rok_od_tekst="2027")
    pozycje = _zaplac_miesiace_2027(cfg, conn, umowa, range(2, 12), "9000")

    zw152 = [_zwolnienia(conn, p)[1] for p in pozycje]
    assert zw152 == [Decimal("9000")] * 9 + [Decimal("4528")]


def test_pkt_152_poza_czterema_latami_nie_zwalnia(jdg, rejestr_2027):
    """Rok pierwszy 2023: cztery lata to 2023–2026, więc wypłaty 2027 nie mają zwolnienia."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_MEZCZYZNA_1990)
    _oswiadczenie(cfg, conn, umowa, rodzaj="powrot_152", rok_od_tekst="2023")
    pozycje = _zaplac_miesiace_2027(cfg, conn, umowa, range(2, 4), "9000")

    assert [_zwolnienia(conn, p) for p in pozycje] == [(Decimal("0"), Decimal("0"))] * 2


def test_pkt_148_i_153_dziela_jeden_limit(jdg, rejestr_2027):
    """Osoba z 2001 r.: do 15.03.2027 ma 25 lat, więc lutowa lista (wypłata 10.03) idzie na pkt 148.
    Od kwietnia 26 lat, a oświadczenie pkt 153 (cztery dzieci) zwalnia wypłaty od 10.04.
    Limit łączny: 148 zwalnia 9000, 153 zwalnia 8 × 9000 (marzec–październik wypłaty) i 76 528 − 72 000 = 4528
    z wypłaty 10.12.2027, razem 85 528 zł."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_MLODA_2001)
    _oswiadczenie(cfg, conn, umowa, rodzaj="rodzina_153", dzieci_tekst="4")
    pozycje = _zaplac_miesiace_2027(cfg, conn, umowa, range(2, 12), "9000")

    zwolnione = [_zwolnienia(conn, p) for p in pozycje]
    assert zwolnione[0] == (Decimal("9000"), Decimal("0"))
    assert [zw152 for _, zw152 in zwolnione[1:]] == [Decimal("9000")] * 8 + [Decimal("4528")]
    razem = sum(zw148 + zw152 for zw148, zw152 in zwolnione)
    assert razem == Decimal("85528")


def test_bez_oswiadczenia_nie_ma_zwolnienia(jdg, rejestr_2027):
    """Ta sama kobieta bez oświadczenia pkt 154: program nie zgaduje, zwolnienia zero."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_KOBIETA_1960)
    pozycje = _zaplac_miesiace_2027(cfg, conn, umowa, range(2, 5), "9000")

    assert [_zwolnienia(conn, p) for p in pozycje] == [(Decimal("0"), Decimal("0"))] * 3


def test_oswiadczenie_dziala_od_swojej_daty(jdg, rejestr_2027):
    """Oświadczenie z 1.06.2027: wypłaty przed tą datą (marzec–maj) zostają bez zwolnienia, a od wypłaty
    10.06 do 10.12 siedem wypłat po 9000 zł jest zwolnionych, razem 63 000 zł (poniżej limitu)."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_KOBIETA_1960)
    _oswiadczenie(cfg, conn, umowa, rodzaj="emeryt_154", data="2027-06-01")
    pozycje = _zaplac_miesiace_2027(cfg, conn, umowa, range(2, 12), "9000")

    zw152 = [_zwolnienia(conn, p)[1] for p in pozycje]
    assert zw152[:3] == [Decimal("0")] * 3
    assert zw152[3:] == [Decimal("9000")] * 7
    assert sum(zw152) == Decimal("63000")


def test_odmowa_bez_danych_pkt_152(jdg, rejestr_2027):
    """Pkt 152 bez roku pierwszego z czterech lat: program nie zgaduje roku, odmowa."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_MEZCZYZNA_1990)
    with pytest.raises(NieprawidloweDaneError, match="cztery lata"):
        _oswiadczenie(cfg, conn, umowa, rodzaj="powrot_152")


def test_odmowa_pkt_153_mniej_niz_czworo_dzieci(jdg, rejestr_2027):
    """Pkt 153 wymaga co najmniej czworga dzieci: troje to odmowa."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_MEZCZYZNA_1990)
    with pytest.raises(NieprawidloweDaneError, match="co najmniej 4"):
        _oswiadczenie(cfg, conn, umowa, rodzaj="rodzina_153", dzieci_tekst="3")


def test_odmowa_pkt_154_z_polami_innego_zwolnienia(jdg, rejestr_2027):
    """Pkt 154 nie ma roku ani liczby dzieci: podanie roku to odmowa, a nie ciche pominięcie."""
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_KOBIETA_1960)
    with pytest.raises(NieprawidloweDaneError, match="nie ma roku"):
        _oswiadczenie(cfg, conn, umowa, rodzaj="emeryt_154", rok_od_tekst="2027")


def test_odmowa_bez_daty_oswiadczenia_i_nieznanego_rodzaju(jdg, rejestr_2027):
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_KOBIETA_1960)
    with pytest.raises(NieprawidloweDaneError, match="Podaj datę oświadczenia"):
        uslugi_place.ustaw_zwolnienie_art21(
            cfg, conn, kontekst=kontekst_testowy("zwolnienie"), umowa_id=umowa, rodzaj="emeryt_154"
        )
    with pytest.raises(NieprawidloweDaneError, match="nie jest znane"):
        _oswiadczenie(cfg, conn, umowa, rodzaj="ulga_gdzies")


def test_odmowa_kasowania_bez_flagi_skasuj_nie_rusza_zwolnienia(jdg, rejestr_2027):
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_KOBIETA_1960)
    _oswiadczenie(cfg, conn, umowa, rodzaj="emeryt_154")
    with pytest.raises(NieprawidloweDaneError, match="--skasuj"):
        uslugi_place.ustaw_zwolnienie_art21(
            cfg, conn, kontekst=kontekst_testowy("zwolnienie"), umowa_id=umowa, rodzaj=None
        )
    assert conn.execute(
        "SELECT COUNT(*) FROM umowa_zwolnienie_art21 WHERE umowa_placowa_id = ?", (umowa,)
    ).fetchone()[0] == 1


def test_kasowanie_z_danymi_odmawia(jdg, rejestr_2027):
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_KOBIETA_1960)
    _oswiadczenie(cfg, conn, umowa, rodzaj="emeryt_154")
    with pytest.raises(NieprawidloweDaneError, match="nie przyjmuje daty"):
        uslugi_place.ustaw_zwolnienie_art21(
            cfg, conn, kontekst=kontekst_testowy("zwolnienie"), umowa_id=umowa, rodzaj=None,
            data_tekst="2027-01-05", skasuj=True,
        )


def test_kasowanie_bez_zwolnienia_odmawia(jdg, rejestr_2027):
    cfg, conn = jdg
    umowa = _umowa(cfg, conn, pesel=PESEL_KOBIETA_1960)
    with pytest.raises(NieprawidloweDaneError, match="nie ma czego kasować"):
        uslugi_place.ustaw_zwolnienie_art21(
            cfg, conn, kontekst=kontekst_testowy("zwolnienie"), umowa_id=umowa, rodzaj=None, skasuj=True,
        )


def test_kasowanie_zwolnienia_przywraca_brak_zwolnienia(jdg, rejestr_2027):
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_KOBIETA_1960)
    _oswiadczenie(cfg, conn, umowa, rodzaj="emeryt_154")
    uslugi_place.ustaw_zwolnienie_art21(
        cfg, conn, kontekst=kontekst_testowy("zwolnienie"), umowa_id=umowa, rodzaj=None, skasuj=True,
    )
    pozycje = _zaplac_miesiace_2027(cfg, conn, umowa, range(2, 4), "9000")

    assert [_zwolnienia(conn, p) for p in pozycje] == [(Decimal("0"), Decimal("0"))] * 2
    assert conn.execute(
        "SELECT COUNT(*) FROM umowa_zwolnienie_art21 WHERE umowa_placowa_id = ?", (umowa,)
    ).fetchone()[0] == 0


def test_pit11_punkt_154_zostaje_z_pozycji_po_skasowaniu_zwolnienia(jdg, rejestr_2027):
    """Emeryt_154 (oświadczenie 5.01.2027), listy za luty–listopad jak w `test_pkt_154_wyczerpuje_limit_w_listopadzie`:
    9 × 9000 zł i 4528 zł. Zwolnienie skasowane po zatwierdzeniu list: punkt 154 jest już na pozycjach, więc PIT-11
    wykazuje wszystkie dziesięć pozycji z punktem `emeryt_154` (P_120), a nie brak punktu. Ręcznie: 9 × 9000 + 4528 = 85528 zł.
    Kwota z pozycji, nie z karty. Przed poprawką punkt szedł z karty i po kasowaniu był pusty."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_KOBIETA_1960)
    _oswiadczenie(cfg, conn, umowa, rodzaj="emeryt_154")
    pozycje = _zaplac_miesiace_2027(cfg, conn, umowa, range(2, 12), "9000")
    uslugi_place.ustaw_zwolnienie_art21(
        cfg, conn, kontekst=kontekst_testowy("zwolnienie"), umowa_id=umowa, rodzaj=None, skasuj=True,
    )

    zwolnione = [_zwolnienia(conn, p) for p in pozycje]
    assert [zw152 for _, zw152 in zwolnione] == [Decimal("9000")] * 9 + [Decimal("4528")]
    assert sum(zw152 for _, zw152 in zwolnione) == Decimal("85528")
    punkty = [p.rodzaj_152_154 for p in place_pit11.pozycje_zatwierdzone_roku(conn, 2027)]
    assert punkty == ["emeryt_154"] * 10


def test_pkt_154_mezczyzna_37_lat_nie_dostaje_zwolnienia(jdg, rejestr_2027):
    """Mężczyzna z PESEL 1990 (37 lat) z oświadczeniem pkt 154 od 5.01.2027. Granica dla mężczyzny to 65 lat
    (rejestr), więc żadna wypłata 2027 r. nie wchodzi w zwolnienie: dziesięć list po 9000 zł daje zero. Bez sprawdzenia
    wieku w `_zwolnienie_152_154` te same listy zwalniałyby 9 × 9000 + 4528 = 85 528 zł, jak u kobiety 67 lat."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_MEZCZYZNA_1990)
    _oswiadczenie(cfg, conn, umowa, rodzaj="emeryt_154")
    pozycje = _zaplac_miesiace_2027(cfg, conn, umowa, range(2, 12), "9000")

    assert [_zwolnienia(conn, p) for p in pozycje] == [(Decimal("0"), Decimal("0"))] * 10


def test_pkt_154_granica_wieku_liczona_na_dzien_wyplaty(jdg, rejestr_2027):
    """Granica z rejestru: kobieta 60 lat, mężczyzna 65 lat (art. 21 ust. 1 pkt 154). Lista za luty 2027 r. ma wypłatę
    10.03.2027 r. Kobieta urodzona 10.03.1967 r. kończy 60 lat tego dnia: zwolnione 9000 zł. Urodzona dzień później ma 59 lat:
    0 zł. Mężczyzna urodzony 10.03.1962 r. kończy 65 lat: 9000 zł; urodzony dzień później ma 64 lata: 0 zł."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowy = {}
    for nazwa, pesel in (
        ("k60", PESEL_KOBIETA_1967_10_03),
        ("k59", PESEL_KOBIETA_1967_11_03),
        ("m65", PESEL_MEZCZYZNA_1962_10_03),
        ("m64", PESEL_MEZCZYZNA_1962_11_03),
    ):
        umowa = _umowa(cfg, conn, pesel=pesel)
        _oswiadczenie(cfg, conn, umowa, rodzaj="emeryt_154")
        umowy[nazwa] = umowa
    lista_id = _lista(cfg, conn, miesiac="2027-02", data_wyplaty="2027-03-10", numer="2/2027")
    pozycje = {
        nazwa: _pozycja(cfg, conn, lista_id=lista_id, umowa_id=umowa, brutto="9000")
        for nazwa, umowa in umowy.items()
    }
    _zatwierdz(cfg, conn, lista_id, date(2027, 3, 10))

    assert {nazwa: _zwolnienia(conn, p)[1] for nazwa, p in pozycje.items()} == {
        "k60": Decimal("9000"),
        "k59": Decimal("0"),
        "m65": Decimal("9000"),
        "m64": Decimal("0"),
    }


def test_pkt_154_odmawia_przy_umowie_bez_skladki_emerytalnej(jdg, rejestr_2027):
    """Zlecenie ze zbiegiem z etatem ma w zakresie tylko zdrowotne (`zakres_skladek_dla`), więc pkt 154 wymaga
    podlegania emerytalnemu: oświadczenie jest odmowane i nie zostaje zapisane w umowie."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_MEZCZYZNA_1990,
        rodzaj="umowa_zlecenia",
        obowiazuje_od_tekst="2027-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="041100",
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu=None,
        oswiadczenie="zbieg_z_etatem",
        oswiadczenie_data_tekst="2027-01-01",
    )
    with pytest.raises(NieprawidloweDaneError, match="emerytalnemu") as blad:
        _oswiadczenie(cfg, conn, umowa, rodzaj="emeryt_154")
    assert blad.value.kod == "place.zwolnienie"
    assert kartoteka.pobierz_umowe(conn, umowa).zwolnienie_art21 is None
