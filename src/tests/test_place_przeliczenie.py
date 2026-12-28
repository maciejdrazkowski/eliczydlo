"""Przeliczenie roboczej listy płac: podgląd bez zapisu i jedno zatwierdzenie z kodem (`uslugi.place`, CLI).

Liczby oczekiwane policzone ręcznie w komentarzach. Dane fikcyjne: PESEL-e mają poprawną cyfrę kontrolną.
Osoba może mieć na jednej liście umowę o pracę i powołanie (jedyna dopuszczalna para nakładania), a nie
zlecenie obok etatu: `zapisz_umowe_placowa` odmawia takiej pary.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.place import zasilki as place_zasilki
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

PESEL_PRACOWNIK = "90010100009"  # 1990-01-01, mężczyzna
PESEL_ZLECENIUSZ = "85122000017"  # 1985-12-20, mężczyzna
PESEL_MLODY = "05261500209"  # 2005-06-15, kobieta: w listopadzie 2027 r. 22 lata, do 26. roku życia (pkt 148)

KOLUMNY_POZYCJI = (
    "brutto",
    "natura",
    "emerytalne_ubezpieczonego",
    "rentowe_ubezpieczonego",
    "chorobowe_ubezpieczonego",
    "zaliczka",
    "netto",
    "fp_fs",
    "fgsp",
    "koszt_pracodawcy",
    "zwolniona_fp",
)


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


_DOMYSLNE = {
    "umowa_o_prace": {"kod_tytulu": "011000", "kup": "podstawowe", "wymiar_etatu": "1/1"},
    "umowa_zlecenia": {"kod_tytulu": "041100", "kup": "procent20", "wymiar_etatu": None},
    "powolanie": {"kod_tytulu": "225000", "kup": "podstawowe", "wymiar_etatu": None},
}


def _umowa(cfg, conn, kontekst, *, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace", od="2026-01-01", kup=None,
           ppk="nie_uczestniczy", imie="Anna", nazwisko="Testowa") -> int:
    domyslne = _DOMYSLNE[rodzaj]
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie=imie,
        nazwisko=nazwisko,
        pesel=pesel,
        rodzaj=rodzaj,
        obowiazuje_od_tekst=od,
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=domyslne["kod_tytulu"],
        kup=kup or domyslne["kup"],
        zarzad_inny_platnik=False if rodzaj == "powolanie" else None,
        pit2=False,
        ppk=ppk,
        dobrowolne_chorobowe=False,
        wymiar_etatu=domyslne["wymiar_etatu"],
        dzielo_na_rzecz_pracodawcy=None,
        naleznosc_nieokreslona=rodzaj == "umowa_zlecenia",
    )


def _stopa(cfg, conn, kontekst) -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2025-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )


def _lista(cfg, conn, kontekst) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
    )


def _zwolnij_fp(cfg, conn, kontekst, umowa_id: int, *, od: str = "2026-01-01",
                zdarzenie: str = "2026-06-01") -> None:
    """Zwolnienie z FP i FGŚP od powrotu z urlopu: działa przez 36 miesięcy od pierwszego miesiąca po zdarzeniu."""
    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst=od,
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
        pit2_platnikow=1,
        wniosek_31c=False,
        zwolnienie_fp="powrot_z_urlopu",
        zwolnienie_fp_data=zdarzenie,
    )


def _liczba(conn, sql: str, *parametry) -> int:
    return conn.execute(sql, parametry).fetchone()[0]


def _wiersz(conn, pozycja_id: int) -> dict[str, str | None]:
    wiersz = conn.execute(
        f"SELECT {', '.join(KOLUMNY_POZYCJI)} FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    return {nazwa: None if wartosc is None else str(wartosc) for nazwa, wartosc in zip(KOLUMNY_POZYCJI, wiersz)}


def _skroc_umowe_o_prace(cfg, conn, kontekst, umowa_id: int, *, do: str) -> None:
    """Karta umowy o pracę z końcem `do` w trakcie miesiąca; pozostałe pola takie jak przy zapisie umowy."""
    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=do,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
        pit2_platnikow=1,
        wniosek_31c=False,
    )


def _stan_listy(conn, lista_id: int) -> list[tuple]:
    """Wszystkie pozycje listy jako krotki: do porównania przed podglądem i po nim."""
    return [
        tuple(w)
        for w in conn.execute("SELECT * FROM pozycja_listy_plac WHERE lista_plac_id = ? ORDER BY id", (lista_id,))
    ]


# Osoba A: umowa o pracę (etat 1/1), osoba B: zlecenie z KUP twórcy, osoba C: powołanie obok etatu osoby A.
# Każdy przypadek dodaje pozycje tymi samymi funkcjami co ręcznie, a potem przelicza BEZ zmiany danych.
UMOWY_PRZYPADKOW = {
    "pracownik": dict(rodzaj="umowa_o_prace"),
    "pracownik_od_16": dict(rodzaj="umowa_o_prace", od="2026-11-16"),
    "pracownik_ppk": dict(rodzaj="umowa_o_prace", ppk="uczestniczy"),
    "powolanie": dict(rodzaj="powolanie"),
    "zleceniobiorca": dict(rodzaj="umowa_zlecenia", pesel=PESEL_ZLECENIUSZ),
    "zleceniobiorca_tworca": dict(rodzaj="umowa_zlecenia", pesel=PESEL_ZLECENIUSZ, kup="tworca"),
}


@pytest.mark.parametrize(
    "pozycje",
    [
        pytest.param([("pracownik", {"brutto_tekst": "5000"})], id="gotowka"),
        # Zapisane brutto to 5300 (gotówka 5000 plus natura 300); odtworzenie nie może dodać natury drugi raz.
        pytest.param([("pracownik", {"brutto_tekst": "5000", "natura_tekst": "300"})], id="natura"),
        pytest.param(
            [("pracownik", {"brutto_tekst": "5000", "samochod": "do_60kw"})], id="samochod_bez_odplatnosci"
        ),
        pytest.param(
            [("pracownik", {"brutto_tekst": "5000", "samochod": "do_60kw", "samochod_odplatnosc_tekst": "100"})],
            id="samochod_z_odplatnoscia",
        ),
        pytest.param(
            [("zleceniobiorca_tworca", {"brutto_tekst": "500", "godziny_tekst": "10", "autorskie_tekst": "300"})],
            id="autorskie",
        ),
        pytest.param([("pracownik_ppk", {"brutto_tekst": "5000"})], id="ppk"),
        pytest.param([("zleceniobiorca", {"brutto_tekst": "500", "godziny_tekst": "10"})], id="godziny_zlecenia"),
        pytest.param(
            [("pracownik_od_16", {"brutto_tekst": "5000", "dni_przepracowane_tekst": "15"})], id="dni_przepracowane"
        ),
        pytest.param(
            [("zleceniobiorca", {"brutto_tekst": "500", "godziny_tekst": "10", "data_rachunku_tekst": "2026-11-30"})],
            id="data_rachunku",
        ),
        pytest.param(
            [
                ("pracownik", {"brutto_tekst": "5000", "natura_tekst": "300"}),
                ("powolanie", {"brutto_tekst": "1000"}),
            ],
            id="dwie_pozycje_natura_w_pierwszej",
        ),
    ],
)
def test_przeliczenie_bez_zmiany_danych_daje_pusty_plan(tmp_path, conn, kontekst, pozycje):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    umowy: dict[str, int] = {}
    ids: list[int] = []
    for klucz, wejscia in pozycje:
        if klucz not in umowy:
            umowy[klucz] = _umowa(cfg, conn, kontekst, **UMOWY_PRZYPADKOW[klucz])
        ids.append(
            uslugi_place.dodaj_pozycje_listy_plac(
                cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowy[klucz], **wejscia
            ).id
        )

    dziennik_przed = _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen")
    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    assert plan.zmiany == ()
    assert plan.nie_wchodza == ()
    assert tuple(b.pozycja_id for b in plan.bez_zmian) == tuple(ids)
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen") == dziennik_przed
    with pytest.raises(NieprawidloweDaneError, match="nie zmienia|zmian do zatwierdzenia|Nie ma czego") as blad:
        uslugi_place.zatwierdz_przeliczenie_listy_plac(cfg, conn, kontekst=kontekst, lista_id=lista, kod=plan.kod)
    assert blad.value.kod == "place.przeliczenie"


def test_zmiana_zwolnienia_przy_pozycji_z_natura_zmienia_tylko_fp_i_fgsp(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000", natura_tekst="300"
    ).id
    przed = _wiersz(conn, pozycja)
    # Przychód = gotówka 5000 + natura 300 = 5300 (zapis trzyma przychód w `brutto`).
    # Składki od przychodu: emerytalne 9,76 % × 5300 = 517,28; rentowe 1,5 % × 5300 = 79,50; chorobowe 2,45 % × 5300 = 129,85.
    # FGŚP 0,10 % × 5300 = 5,30 przed zwolnieniem, 0 po nim.
    assert Decimal(przed["brutto"]) == Decimal("5300.00")
    assert Decimal(przed["natura"]) == Decimal("300.00")
    assert Decimal(przed["emerytalne_ubezpieczonego"]) == Decimal("517.28")
    assert Decimal(przed["rentowe_ubezpieczonego"]) == Decimal("79.50")
    assert Decimal(przed["chorobowe_ubezpieczonego"]) == Decimal("129.85")
    assert Decimal(przed["fgsp"]) == Decimal("5.30")

    _zwolnij_fp(cfg, conn, kontekst, umowa)
    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.nie_wchodza == ()
    assert [z.pozycja_id for z in plan.zmiany] == [pozycja]
    zmiana = plan.zmiany[0]
    pola = {p.pole: p for p in zmiana.pola}
    assert set(pola) <= {"fgsp", "fp_fs", "koszt_pracodawcy", "zwolniona_fp"}
    assert "fgsp" in pola
    assert pola["fgsp"].przed == "5,30 zł"
    assert pola["fgsp"].po == "0,00 zł"

    wynik = uslugi_place.zatwierdz_przeliczenie_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, kod=plan.kod
    )
    po = _wiersz(conn, wynik.przeliczone[0][1])
    # Przychód, składki, zaliczka i netto zostają te same: zwolnienie zmienia tylko koszty płatnika.
    for pole in ("brutto", "natura", "emerytalne_ubezpieczonego", "rentowe_ubezpieczonego", "chorobowe_ubezpieczonego",
                 "zaliczka", "netto"):
        assert Decimal(po[pole]) == Decimal(przed[pole]), pole
    assert Decimal(po["fgsp"]) == Decimal("0")
    assert Decimal(po["fp_fs"]) == Decimal("0")
    # Koszt płatnika traci dokładnie dotychczasowe FP i FS oraz FGŚP 5,30.
    assert Decimal(po["koszt_pracodawcy"]) == (
        Decimal(przed["koszt_pracodawcy"]) - Decimal(przed["fp_fs"]) - Decimal("5.30")
    )


def test_stary_kod_po_zmianie_karty_miedzy_podgladem_a_zatwierdzeniem(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, od="2023-01-01")
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    _zwolnij_fp(cfg, conn, kontekst, umowa, od="2023-01-01", zdarzenie="2026-06-01")
    stary = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert stary.zmiany, "podgląd ma zmianę, na której sprawdzamy stary kod"

    # Drugie połączenie zmienia kartę po podglądzie: zwolnienie z października 2023 kończy się przed listopadem 2026.
    drugie = db.polacz(tmp_path / "test.db")
    try:
        _zwolnij_fp(cfg, drugie, kontekst, umowa, od="2023-01-01", zdarzenie="2023-10-01")
    finally:
        drugie.close()

    with pytest.raises(NieprawidloweDaneError, match="Stan zmienił się od podglądu") as blad:
        uslugi_place.zatwierdz_przeliczenie_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista, kod=stary.kod
        )
    assert blad.value.kod == "place.przeliczenie"
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ?", lista) == 1
    assert _wiersz(conn, pozycja)["zwolniona_fp"] == "0"

    swiezy = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert swiezy.zmiany == ()
    assert tuple(b.pozycja_id for b in swiezy.bez_zmian) == (pozycja,)
    assert swiezy.kod != stary.kod


def test_ekwiwalent_w_lancuchu_blokuje_wszystkie_pozycje_osoby(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_pracy = _umowa(cfg, conn, kontekst, od="2025-01-01")
    umowa_powolania = _umowa(cfg, conn, kontekst, rodzaj="powolanie")
    lista = _lista(cfg, conn, kontekst)
    # Ekwiwalent wchodzi przed pozycją etatu: 16 godzin (2 dni po 8) × 6000 zł / (20,92 × 8) = 573,61 zł, w brutto pozycji tej umowy.
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_pracy,
        godziny_tekst="16", podstawa_miesieczna_tekst="6000,00",
    )
    pracy = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_pracy, brutto_tekst="5000"
    ).id
    powolania = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_powolania, brutto_tekst="1000"
    ).id

    dziennik_przed = _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen")
    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.zmiany == ()
    assert [n.pozycja_id for n in plan.nie_wchodza] == [pracy, powolania]
    powody = {n.pozycja_id: n.powod for n in plan.nie_wchodza}
    assert "ekwiwalent" in powody[pracy]
    assert f"nr {pracy}" in powody[powolania]
    for nie_wchodzi in plan.nie_wchodza:
        assert "pozycja-usun" in nie_wchodzi.droga_reczna
    # Gotówka w drodze ręcznej to brutto bez ekwiwalentu: zapisane 5573,61 zł minus 573,61 zł daje 5000,00 zł.
    assert "gotówka 5000,00 zł" in plan.nie_wchodza[0].droga_reczna
    # Wpis z podstawą miesięczną zostaje na liście, więc droga mówi, że nie trzeba go wpisywać ponownie.
    assert "nie wpisuj go ponownie" in plan.nie_wchodza[0].droga_reczna
    # Droga ma gotowe polecenie dodania z kwotami zapisanymi przy pozycji (gotówka bez ekwiwalentu).
    assert f"place lista pozycja --lista {lista} --umowa {umowa_pracy} --brutto 5000,00" in plan.nie_wchodza[0].droga_reczna
    # Osoba i opis umowy niesie każda pozycja planu; opis to rodzaj i okres z kartoteki.
    assert all(n.osoba and n.umowa_opis.startswith("umowa o pracę, od 01.01.2025") for n in plan.nie_wchodza[:1])
    assert uslugi_place.ZDANIE_POZA_PLANEM in plan.tekst
    # Pozycje mają drogę ręczną z poleceniami, więc zdanie o niej stoi za zdaniem o planie.
    assert uslugi_place.ZDANIE_O_DRODZE_RECZNEJ in plan.tekst
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen") == dziennik_przed

    with pytest.raises(NieprawidloweDaneError, match="nie ma zmian do zatwierdzenia") as blad:
        uslugi_place.zatwierdz_przeliczenie_listy_plac(cfg, conn, kontekst=kontekst, lista_id=lista, kod=plan.kod)
    assert uslugi_place.ZDANIE_POZA_PLANEM in str(blad.value)
    assert uslugi_place.ZDANIE_O_DRODZE_RECZNEJ in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ?", lista) == 2


def test_zmiana_zwolnienia_fp_odmawia_podglad_pokazuje_kwoty_bez_zapisu_i_zatwierdzenie_przelicza(
    tmp_path, conn, kontekst
):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    _zwolnij_fp(cfg, conn, kontekst, umowa)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert blad.value.kod == "place.zwolnienie_fp"

    dziennik_przed = _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen")
    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen") == dziennik_przed
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ?", pozycja) == 1

    assert [z.pozycja_id for z in plan.zmiany] == [pozycja]
    zmiana = plan.zmiany[0]
    etykiety = {p.etykieta: p for p in zmiana.pola}
    # FGŚP 0,10 % z 5000 zł brutto = 5,00 zł przed zwolnieniem; po zwolnieniu 0.
    assert etykiety["FGŚP"].przed == "5,00 zł"
    assert etykiety["FGŚP"].po == "0,00 zł"
    assert etykiety["FP i FS"].przed != "0,00 zł"
    assert etykiety["FP i FS"].po == "0,00 zł"
    assert etykiety["Zwolnienie z FP i FGŚP"].przed == "nie"
    assert etykiety["Zwolnienie z FP i FGŚP"].po == "tak"
    assert all(p.etykieta != p.pole for p in zmiana.pola)
    assert "zmieniło się zwolnienie z FP i FGŚP tej umowy" in zmiana.powody
    assert plan.nie_wchodza == ()

    wynik = uslugi_place.zatwierdz_przeliczenie_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, kod=plan.kod
    )
    assert [stara for stara, _nowa in wynik.przeliczone] == [pozycja]
    nowa = wynik.przeliczone[0][1]
    assert nowa != pozycja
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ?", pozycja) == 0

    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista,)).fetchone()[0] == "zatwierdzona"


def test_stary_kod_odmawia_i_nic_nie_zmienia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    _zwolnij_fp(cfg, conn, kontekst, umowa)
    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_przeliczenie_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista, kod="000000000000"
        )
    assert blad.value.kod == "place.przeliczenie"
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ?", pozycja) == 1
    assert plan.zmiany


def test_dwie_pozycje_jednej_osoby_przeliczaja_sie_od_pierwszej(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_pracy = _umowa(cfg, conn, kontekst)
    umowa_powolania = _umowa(cfg, conn, kontekst, rodzaj="powolanie")
    lista = _lista(cfg, conn, kontekst)
    pierwsza = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_pracy, brutto_tekst="5000"
    ).id
    druga = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_powolania, brutto_tekst="1000"
    ).id
    _zwolnij_fp(cfg, conn, kontekst, umowa_pracy)

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    # Pierwsza się zmienia, a druga tej samej osoby idzie za nią: obie w planie, w kolejności zapisu.
    assert [z.pozycja_id for z in plan.zmiany] == [pierwsza, druga]

    wynik = uslugi_place.zatwierdz_przeliczenie_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, kod=plan.kod
    )
    nowe = [nowa for _stara, nowa in wynik.przeliczone]
    assert [stara for stara, _nowa in wynik.przeliczone] == [pierwsza, druga]
    assert nowe == sorted(nowe)
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)


def test_pozycja_nie_do_odtworzenia_jest_wymieniona_z_powodem_i_nietknieta(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    # Pozycja sprzed migracji 0343: rodzaju umowy nie ma w zapisie, więc przeliczenie nie wie, jaki rodzaj liczono.
    conn.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL WHERE id = ?", (pozycja,))

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.zmiany == ()
    assert [n.pozycja_id for n in plan.nie_wchodza] == [pozycja]
    assert "rodzaju umowy" in plan.nie_wchodza[0].powod
    assert "pozycja-usun" in plan.nie_wchodza[0].droga_reczna
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ? AND rodzaj_umowy IS NULL", pozycja) == 1


def test_rodzaj_zmieniony_na_karcie_przelicza_sie_z_karty(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    # Karta przeszła z umowy o pracę na powołanie po naliczeniu: pozycja nie jest zablokowana, idzie z rodzajem z karty.
    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa,
        rodzaj="powolanie",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="225000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu=None,
        pit2_platnikow=1,
        wniosek_31c=False,
        zarzad_inny_platnik=False,
    )

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.nie_wchodza == ()
    assert [z.pozycja_id for z in plan.zmiany] == [pozycja]
    pola = {p.pole: p for p in plan.zmiany[0].pola}
    assert pola["rodzaj_umowy"].przed == "umowa o pracę"
    assert pola["rodzaj_umowy"].po == "powołanie (członek zarządu)"


def test_blad_w_drugim_kroku_wycofuje_cala_zmiane(tmp_path, conn, kontekst, monkeypatch):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_pracy = _umowa(cfg, conn, kontekst)
    umowa_powolania = _umowa(cfg, conn, kontekst, rodzaj="powolanie")
    lista = _lista(cfg, conn, kontekst)
    pierwsza = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_pracy, brutto_tekst="5000"
    ).id
    druga = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_powolania, brutto_tekst="1000"
    ).id
    _zwolnij_fp(cfg, conn, kontekst, umowa_pracy)
    ids_przed = [
        w[0] for w in conn.execute("SELECT id FROM pozycja_listy_plac WHERE lista_plac_id = ? ORDER BY id", (lista,))
    ]
    dziennik_przed = _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen")
    kod = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista).kod

    # Od tej chwili liczy się tylko zatwierdzenie. Podgląd już wywołał dodawanie dwa razy (symulacja), więc
    # zatwierdzenie zaczyna od wywołań 3 i 4: czwarte to drugi krok zapisu, po którym wszystko ma się wycofać.
    oryginalne_dodanie = uslugi_place._dodaj_pozycje_bez_plikow
    wywolania = {"n": 0}

    def dodanie_z_awaria(*args, **kwargs):
        wywolania["n"] += 1
        if wywolania["n"] == 4:
            raise NieprawidloweDaneError("awaria w drugim kroku", kod="test.awaria")
        return oryginalne_dodanie(*args, **kwargs)

    monkeypatch.setattr(uslugi_place, "_dodaj_pozycje_bez_plikow", dodanie_z_awaria)
    with pytest.raises(NieprawidloweDaneError, match="awaria w drugim kroku"):
        uslugi_place.zatwierdz_przeliczenie_listy_plac(cfg, conn, kontekst=kontekst, lista_id=lista, kod=kod)
    monkeypatch.undo()

    ids_po = [
        w[0] for w in conn.execute("SELECT id FROM pozycja_listy_plac WHERE lista_plac_id = ? ORDER BY id", (lista,))
    ]
    assert ids_po == ids_przed == [pierwsza, druga]
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen") == dziennik_przed
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista,)).fetchone()[0] == "roboczy"


def test_zatwierdzona_lista_odmawia_podgladu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert blad.value.kod == "place.lista"


def test_kazde_pole_przeliczenia_ma_polska_etykiete():
    brakujace = [pole for pole in uslugi_place._POLA_PRZELICZENIA if pole not in uslugi_place.ETYKIETY_POL_POZYCJI]
    assert brakujace == []


def _srodowisko_cli(tmp_path: Path) -> tuple[Path, Konfiguracja]:
    """Plik konfiguracji z bazą w `dane/` (jak w pozostałych testach CLI) i konfiguracja wczytana z niego."""
    (tmp_path / "dane").mkdir()
    plik = tmp_path / "config.toml"
    plik.write_text(
        "[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = \"schtasks\"\n\n"
        f"[firma]\nnip = \"{NIP_TESTOWY}\"\nnazwa = \"Testowa Spółka\"\nforma_prawna = \"sp_zoo\"\n\n"
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n\n"
        "[sciezki]\nbaza_danych = \"dane/k.db\"\neksport = \"dane/eksport\"\n",
        encoding="utf-8",
    )
    return plik, core_config.wczytaj(sciezka_config=plik)


def test_cli_przeliczenie_od_podgladu_do_zatwierdzenia_z_kodem_z_wydruku(tmp_path, capsys, kontekst):
    plik, cfg = _srodowisko_cli(tmp_path)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        _stopa(cfg, conn, kontekst)
        umowa = _umowa(cfg, conn, kontekst)
        lista = _lista(cfg, conn, kontekst)
        pozycja = uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
        ).id
        _zwolnij_fp(cfg, conn, kontekst, umowa)
    finally:
        conn.close()

    assert main(["--config", str(plik), "place", "lista", "przelicz", "--lista", str(lista)]) == 0
    wydruk = capsys.readouterr().out
    assert "Nic nie zapisano" in wydruk
    assert "FGŚP: 5,00 zł → 0,00 zł" in wydruk
    assert "umowa o pracę, od 01.01.2026" in wydruk
    assert "fgsp" not in wydruk
    kod = re.search(r"--zatwierdz ([0-9a-f]{12})", wydruk)
    assert kod is not None, wydruk

    assert main(
        ["--config", str(plik), "place", "lista", "przelicz", "--lista", str(lista), "--zatwierdz", kod.group(1)]
    ) == 0
    assert "Zapisano przeliczenie" in capsys.readouterr().out

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        ids = [w[0] for w in conn.execute("SELECT id FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista,))]
        assert len(ids) == 1 and ids[0] != pozycja
        assert conn.execute("SELECT zwolniona_fp FROM pozycja_listy_plac WHERE id = ?", (ids[0],)).fetchone()[0] == 1
        assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista,)).fetchone()[0] == "roboczy"
        assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'lista_plac_przeliczona'") == 1
    finally:
        conn.close()

    # Przeliczenie nie zatwierdza listy: dopiero osobne polecenie `zatwierdz` ją zamyka.
    assert main(["--config", str(plik), "place", "lista", "zatwierdz", "--lista", str(lista)]) == 0


def test_cli_pusty_plan_nie_podaje_polecenia_zatwierdzenia(tmp_path, capsys, kontekst):
    plik, cfg = _srodowisko_cli(tmp_path)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        _stopa(cfg, conn, kontekst)
        umowa = _umowa(cfg, conn, kontekst)
        lista = _lista(cfg, conn, kontekst)
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
        )
    finally:
        conn.close()

    assert main(["--config", str(plik), "place", "lista", "przelicz", "--lista", str(lista)]) == 0
    wydruk = capsys.readouterr().out
    assert "Nie ma czego przeliczać" in wydruk
    assert "--zatwierdz" not in wydruk


def test_polecenie_dodania_niesie_flage_ppk_tylko_przy_naleznosci(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    zapisana = next(p for p in uslugi_place.pozycje_listy_plac(conn, lista) if p.id == pozycja)
    assert uslugi_place._polecenie_dodania(conn, lista, zapisana, Decimal("5000")) == (
        f"place lista pozycja --lista {lista} --umowa {umowa} --brutto 5000,00"
    )
    # Należność od uczestnika kończy polecenie flagą, bez której pozycja się nie zapisze.
    z_naleznoscia = dataclasses.replace(zapisana, naleznosc_od_uczestnika=Decimal("12.50"))
    assert uslugi_place._polecenie_dodania(conn, lista, z_naleznoscia, Decimal("5000")).endswith(
        " --potwierdz-naleznosc-ppk"
    )


def _zmien_kup(cfg, conn, kontekst, umowa_id: int, kup: str) -> None:
    """Korekta karty zlecenia tylko w KUP; pozostałe pola takie jak przy zapisie umowy."""
    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        rodzaj="umowa_zlecenia",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="041100",
        kup=kup,
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu=None,
        pit2_platnikow=1,
        wniosek_31c=False,
        naleznosc_nieokreslona=True,
    )


def test_odmowa_symulacji_nie_podaje_drogi_z_poleceniami(tmp_path, conn, kontekst):
    """Zlecenie twórcy z kwotą z praw autorskich, potem karta zmieniona na KUP 20 %: błąd w karcie. Te same wejścia
    odmówiłyby po usunięciu i dodaniu, więc wskazówka nie podaje poleceń usunięcia ani dodania i każe poprawić kartę,
    a potem przeliczyć jeszcze raz."""
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", kup="tworca")
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa,
        brutto_tekst="500", godziny_tekst="10", autorskie_tekst="300",
    ).id
    _zmien_kup(cfg, conn, kontekst, umowa, "procent20")

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    assert plan.zmiany == ()
    (nie_wchodzi,) = plan.nie_wchodza
    assert nie_wchodzi.pozycja_id == pozycja
    assert "przeliczenie odmawia" in nie_wchodzi.powod
    assert nie_wchodzi.droga_reczna.endswith(uslugi_place.DROGA_PO_ODMOWIE)
    assert "popraw go i przelicz" in nie_wchodzi.droga_reczna
    assert "pozycja-usun" not in nie_wchodzi.droga_reczna


def test_dwie_osoby_z_odmowa_z_tego_samego_powodu_maja_swoje_wskazowki(tmp_path, conn, kontekst):
    """Anna ma umowę o pracę i powołanie (jedna osoba, dwie pozycje w łańcuchu), Bogdan ma umowę o pracę. Obie umowy
    o pracę kończą się 15.11.2026 w trakcie miesiąca listy, więc odmowa idzie z tym samym powodem. Każda osoba dostaje
    wskazówkę z numerami własnych pozycji, a Anna, mimo dwóch pozycji, jedną."""
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_anny = _umowa(cfg, conn, kontekst)
    umowa_powolania = _umowa(cfg, conn, kontekst, rodzaj="powolanie")
    umowa_bogdana = _umowa(cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, imie="Bogdan", nazwisko="Drugi")
    lista = _lista(cfg, conn, kontekst)
    pozycja_anny = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_anny, brutto_tekst="5000"
    ).id
    pozycja_powolania = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_powolania, brutto_tekst="1000"
    ).id
    pozycja_bogdana = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_bogdana, brutto_tekst="5000"
    ).id
    _skroc_umowe_o_prace(cfg, conn, kontekst, umowa_anny, do="2026-11-15")
    _skroc_umowe_o_prace(cfg, conn, kontekst, umowa_bogdana, do="2026-11-15")

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    assert plan.zmiany == ()
    assert sorted(n.pozycja_id for n in plan.nie_wchodza) == sorted([pozycja_anny, pozycja_powolania, pozycja_bogdana])
    assert {n.osoba for n in plan.nie_wchodza} == {"Anna Testowa", "Bogdan Drugi"}
    # Trzy pozycje, dwie osoby: dwie wskazówki, każda przypisana do nazwanej osoby i jej numerów pozycji.
    assert plan.tekst.count("Wskazówka dla osoby ") == 2
    assert f"Wskazówka dla osoby Anna Testowa: Pozycje nr {pozycja_anny}, {pozycja_powolania}: " in plan.tekst
    assert f"Wskazówka dla osoby Bogdan Drugi: Pozycje nr {pozycja_bogdana}: " in plan.tekst
    # Anna ma dwie pozycje: usunięcie idzie od ostatniej, a powołanie bez odmowy też trzeba dodać z powrotem.
    assert "a pozostałe tak jak były" in plan.tekst


def test_umowa_zakonczona_w_trakcie_miesiaca_podaje_usuniecie_i_dodanie_bez_zmiany_bazy(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    # Umowa kończy się 15.11.2026, w trakcie miesiąca listy: pozycja za cały miesiąc już się nie zgadza.
    _skroc_umowe_o_prace(cfg, conn, kontekst, umowa, do="2026-11-15")
    stan_przed = _stan_listy(conn, lista)
    dziennik_przed = _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen")

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    assert plan.zmiany == ()
    (nie_wchodzi,) = plan.nie_wchodza
    assert nie_wchodzi.pozycja_id == pozycja
    assert "nie obejmuje całego miesiąca" in nie_wchodzi.powod
    # Dane prawdziwe: droga to usunięcie pozycji i dodanie jej z dniami i nową kwotą, bez gotowych poleceń.
    assert "usuń pozycje tej osoby od ostatniej i dodaj je w dawnej kolejności" in nie_wchodzi.droga_reczna
    assert "dni przepracowane" in nie_wchodzi.droga_reczna
    assert "pozycja-usun" not in nie_wchodzi.droga_reczna
    assert "usuń pozycje tej osoby od ostatniej i dodaj je w dawnej kolejności" in plan.tekst
    assert "Nie usuwaj" not in plan.tekst
    assert "przejdź drogę ręczną" not in plan.tekst
    assert uslugi_place.ZDANIE_O_DRODZE_RECZNEJ not in plan.tekst
    # Podgląd nic nie zapisuje: pozycje z kwotami i dziennik wracają do stanu sprzed wywołania.
    assert _stan_listy(conn, lista) == stan_przed
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen") == dziennik_przed


def test_rodzaj_wpisany_poleceniem_nie_radzi_powtarzac_polecenia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    # Pozycja bez rodzaju w zapisie, potem rodzaj wpisany poleceniem inny niż karta (umowa o pracę).
    conn.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL WHERE id = ?", (pozycja,))
    uslugi_place.ustaw_rodzaj_pozycji_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=pozycja, rodzaj="umowa_zlecenia")

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    assert plan.zmiany == ()
    (nie_wchodzi,) = plan.nie_wchodza
    assert "rodzaj umowy wpisano poleceniem" in nie_wchodzi.powod
    # Nowa pozycja bierze rodzaj z karty, a polecenie się go nie zmieni: tekst nie radzi go powtarzać.
    assert "powtórz" not in plan.tekst
    assert "nie usuwaj tej pozycji" in nie_wchodzi.powod
    # Usunięcie tej pozycji dałoby rodzaj z karty, więc droga ręczna nie podaje usunięcia ani dodania.
    assert "pozycja-usun" not in nie_wchodzi.droga_reczna
    assert "Drogi ręcznej dla tej osoby nie ma" in nie_wchodzi.droga_reczna


def test_rodzaj_inny_niz_w_karcie_nie_ma_drogi_recznej_takze_przy_ekwiwalencie(tmp_path, conn, kontekst):
    # Dwie blokady naraz: ekwiwalent zwykle ma drogę ręczną, ale przy rodzaju innym niż w karcie usunięcie pozycji
    # zmieniłoby deklarację, więc poleceń usunięcia i dodania nie ma.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, od="2025-01-01")
    lista = _lista(cfg, conn, kontekst)
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa,
        godziny_tekst="16", podstawa_miesieczna_tekst="6000,00",
    )
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    conn.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL WHERE id = ?", (pozycja,))
    uslugi_place.ustaw_rodzaj_pozycji_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=pozycja, rodzaj="umowa_zlecenia")

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    (nie_wchodzi,) = plan.nie_wchodza
    assert "nie usuwaj tej pozycji" in nie_wchodzi.powod
    assert "Drogi ręcznej dla tej osoby nie ma" in nie_wchodzi.droga_reczna
    assert "pozycja-usun" not in plan.tekst
    assert uslugi_place.ZDANIE_O_DRODZE_RECZNEJ not in plan.tekst


def test_ekwiwalent_sprzed_0267_wpisuje_sie_po_usunieciu_a_przed_dodaniem(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, od="2025-01-01")
    lista = _lista(cfg, conn, kontekst)
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa,
        godziny_tekst="16", podstawa_miesieczna_tekst="6000,00",
    )
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000"
    ).id
    # Wpis sprzed migracji 0267 nie ma podstawy miesięcznej: zerujemy ją po zapisie, jak zostawiła go migracja.
    conn.execute("UPDATE ekwiwalent_urlopu_listy SET podstawa_miesieczna = NULL WHERE lista_plac_id = ?", (lista,))

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    assert plan.zmiany == ()
    (nie_wchodzi,) = plan.nie_wchodza
    assert nie_wchodzi.pozycja_id == pozycja
    droga = nie_wchodzi.droga_reczna
    # Kolejność: usunięcie pozycji, potem ekwiwalent od nowa, dopiero potem dodanie pozycji.
    usuniecie = droga.index("place lista pozycja-usun")
    ekwiwalent = droga.index(f"place lista ekwiwalent --lista {lista} --umowa {umowa} --godziny 16 ")
    dodanie = droga.index(f"place lista pozycja --lista {lista} --umowa {umowa}")
    assert usuniecie < ekwiwalent < dodanie
    assert "Po usunięciu pozycji, a przed jej dodaniem, wpisz go od nowa" in droga
    # Wpis z podstawą zostaje na liście, a ten bez podstawy trzeba wpisać, więc zdania o zostaniu tu nie ma.
    assert "nie wpisuj go ponownie" not in droga


# --- przeliczenie bez zmiany danych przy cechach z 2027 r.: zwolnienia i zasiłek ----------------------------


@pytest.fixture
def jdg_2027(tmp_path):
    """Działalność od 2027 r. z remanentem. Listy 2027 wymagają stawek FP, FS i FGŚP z 2027 (`rejestr_stawek_2027`)."""
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa JDG", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2027, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "zus": {"platnik_pobiera_wynagrodzenie": False},
        },
    )
    polaczenie = db.polacz(tmp_path / "jdg.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    # Zapis remanentu ustawia `sqlite3.Row`; testy porównują krotki.
    polaczenie.row_factory = None
    yield cfg, polaczenie
    polaczenie.close()


@pytest.fixture
def rejestr_stawek_2027(monkeypatch):
    """Dokłada stawki FP, FS i FGŚP od 1.01.2027 (wartości z 2026, tylko na potrzeby testu)."""
    kopie = tuple(
        dataclasses.replace(regula, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=None)
        for regula in rejestr_regul.REGULY
        if regula.klucz in (rejestr_regul.FP_STAWKA, rejestr_regul.FS_STAWKA, rejestr_regul.FGSP_STAWKA)
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + kopie)


def _lista_2027(cfg, conn, kontekst, *, miesiac: str, data_wyplaty: str, numer: str) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=data_wyplaty,
        numer_tekst=numer,
    )


def _pusty_plan_bez_zmian(plan, pozycja_id: int) -> None:
    """Plan bez zmian: nic do zmiany, nic poza planem, a jedyna pozycja listy jest w `bez_zmian`."""
    assert plan.zmiany == ()
    assert plan.nie_wchodza == ()
    assert [b.pozycja_id for b in plan.bez_zmian] == [pozycja_id]


def test_przeliczenie_zwolnienia_152_154_bez_zmiany_daje_pusty_plan(jdg_2027, kontekst, rejestr_stawek_2027):
    """Powrót z zagranicy (pkt 152), rok pierwszy 2027, wypłata 9000 zł w lutowej liście (wypłata 10.03.2027).
    Ręcznie: limit łączny 85 528 zł nie jest wyczerpany, więc cała wypłata 9000 zł jest zwolniona z pkt 152–154."""
    cfg, conn = jdg_2027
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, od="2027-01-01")
    uslugi_place.ustaw_zwolnienie_art21(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa,
        rodzaj="powrot_152",
        data_tekst="2027-01-05",
        rok_od_tekst="2027",
    )
    lista = _lista_2027(cfg, conn, kontekst, miesiac="2027-02", data_wyplaty="2027-03-10", numer="2/2027")
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="9000"
    ).id

    zwolniony_152 = conn.execute(
        "SELECT zwolniony_152_154 FROM pozycja_listy_plac WHERE id = ?", (pozycja,)
    ).fetchone()[0]
    assert Decimal(zwolniony_152) == Decimal("9000")

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    _pusty_plan_bez_zmian(plan, pozycja)


def test_przeliczenie_zwolnienia_148_bez_zmiany_daje_pusty_plan(jdg_2027, kontekst, rejestr_stawek_2027):
    """Osoba z 2005 r. w listopadzie 2027 r. ma 22 lata, więc pkt 148 zwalnia wynagrodzenie bez oświadczenia.
    Wypłata 8000 zł (wypłata 10.12.2027) mieści się w limicie 85 528 zł: ręcznie zwolnione 8000 zł, opodatkowane 0 zł."""
    cfg, conn = jdg_2027
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, pesel=PESEL_MLODY, od="2027-01-01")
    lista = _lista_2027(cfg, conn, kontekst, miesiac="2027-11", data_wyplaty="2027-12-10", numer="11/2027")
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="8000"
    ).id

    zwolniony_148 = conn.execute(
        "SELECT zwolniony_art21 FROM pozycja_listy_plac WHERE id = ?", (pozycja,)
    ).fetchone()[0]
    assert Decimal(zwolniony_148) == Decimal("8000")

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    _pusty_plan_bez_zmian(plan, pozycja)


def test_przeliczenie_zasilku_chorobowego_bez_zmiany_daje_pusty_plan(
    jdg_2027, kontekst, rejestr_stawek_2027, monkeypatch
):
    """Zasiłek chorobowy (313) płatnika w listopadzie 2027 r., wypłacony przez płatnika. Ręcznie: 313 to 80 % podstawy,
    0,8 × 4000 zł = 3200 zł. Podstawę i wypłatę płatnika ustala test, tak jak w `test_place_zwolnienie_mlodych`."""
    cfg, conn = jdg_2027
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, od="2027-01-01")
    monkeypatch.setattr(place_zasilki, "platnik_wyplaca_zasilki", lambda liczba, **kwargs: True)
    monkeypatch.setattr(uslugi_place, "_podstawa_zasilku", lambda *args, **kwargs: Decimal("4000.00"))
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa,
        miesiac_naleznosci="2027-11",
        kod_swiadczenia="313",
        okres_od_tekst="2027-11-01",
        okres_do_tekst="2027-11-30",
        pobiera_wynagrodzenie=False,
        przyczyna_100="brak",
    )
    lista = _lista_2027(cfg, conn, kontekst, miesiac="2027-11", data_wyplaty="2027-12-10", numer="11/2027")
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="0"
    ).id

    zasilek = conn.execute(
        "SELECT zasilek_platnika FROM pozycja_listy_plac WHERE id = ?", (pozycja,)
    ).fetchone()[0]
    assert Decimal(zasilek) == Decimal("3200")

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    _pusty_plan_bez_zmian(plan, pozycja)
