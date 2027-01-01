"""Migracja 0333: kwota należności w umowie albo odpowiedź „nieokreślona”. Zapis ryczałtu 12 % na pozycji listy
wypełnia dla starych wierszy migracja 0404.

Stan sprzed obu migracji odtwarza się tak: dane zapisuje usługa na pełnym schemacie, potem znikają kolumny
tych migracji, kasują się ich wpisy w `schema_migrations` i migracje biegną jeszcze raz w kolejności numerów.
Schemat i wpisy są wtedy takie jak przed nimi, a umowy nie mają kwoty należności.

Dane fikcyjne: PESEL-e mają poprawną sumę kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import lista as lista_plac
from eliczydlo.place import pit11 as place_pit11
from eliczydlo.place import pit8ar as place_pit8ar
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

NOWA = "0333_naleznosc_umowy_ryczalt"
ZAPIS_RYCZALTU = "0404_pozycja_ryczalt_zlecenia"


def _cfg(tmp_path: Path) -> Konfiguracja:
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


def _pesel(nr: int) -> str:
    """PESEL z poprawną cyfrą kontrolną: urodzony 1985-01-01, numer seryjny `nr`."""
    cyfry = [int(c) for c in f"850101{nr:04d}"]
    wagi = [1, 3, 7, 9, 1, 3, 7, 9, 1, 3]
    kontrolna = (10 - sum(c * w for c, w in zip(cyfry, wagi)) % 10) % 10
    return "".join(map(str, cyfry)) + str(kontrolna)


def _baza(tmp_path: Path):
    conn = db.polacz(tmp_path / "baza.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    return conn


def _cofnij_0333_i_0404(conn) -> None:
    """Schemat i wpisy jak przed 0333 i 0404: kolumny tych migracji znikają, a migracje czekają na ponowne
    zastosowanie."""
    conn.execute("ALTER TABLE pozycja_listy_plac DROP COLUMN ryczalt_zlecenia")
    conn.execute("ALTER TABLE umowa_placowa DROP COLUMN naleznosc_nieokreslona")
    conn.execute("ALTER TABLE umowa_placowa DROP COLUMN naleznosc_umowy")
    conn.execute("DELETE FROM schema_migrations WHERE wersja IN (?, ?)", (NOWA, ZAPIS_RYCZALTU))
    conn.commit()


def _odpowiedzi_umow(conn) -> list[tuple]:
    return [tuple(w) for w in conn.execute(
        "SELECT naleznosc_umowy, naleznosc_nieokreslona FROM umowa_placowa ORDER BY id"
    )]


def _zapisy_ryczaltu(conn) -> list[tuple]:
    return [tuple(w) for w in conn.execute(
        "SELECT umowa_placowa_id, ryczalt_zlecenia FROM pozycja_listy_plac ORDER BY id"
    )]


def _zlecenie(
    cfg, conn, kontekst, nr: int, naleznosc: str | None, *,
    imie: str = "Anna", nazwisko: str = "Testowa",
) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg, conn, kontekst=kontekst,
        imie=imie, nazwisko=nazwisko, pesel=_pesel(nr),
        rodzaj="umowa_zlecenia", obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        wynagradzany=True, kod_tytulu="041100", kup="procent20", zarzad_inny_platnik=None,
        pit2=False, ppk="nie_uczestniczy", dobrowolne_chorobowe=False, wymiar_etatu=None,
        naleznosc_umowy_tekst=naleznosc,
    )


def _stopa(cfg, conn, kontekst) -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg, conn, kontekst=kontekst, obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        stopa_tekst="1,67", podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )


def _lista(cfg, conn, kontekst) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst,
        miesiac_tekst="2026-12", data_wyplaty_tekst="2027-01-10", numer_tekst="12/2026",
    )


def _pozycja(cfg, conn, kontekst, *, lista_id: int, umowa_id: int, brutto: str, godziny: str) -> int:
    return uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst=brutto, godziny_tekst=godziny,
    ).id


def _zlozenie_dra(conn, okres: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('zus_dra', 'ZUS DRA', ?, '2026-04-10T10:00:00Z', 'wyslane', 'program')",
        (okres,),
    )


def _zatwierdzona_lista_z_dra(cfg, conn, kontekst) -> tuple[int, int]:
    """Lista za 12.2026 z wypłatą 10.01.2027: zlecenie 150 zł (ryczałt 12 %) i zlecenie 3000 zł (skala).
    Lista zatwierdzona, za wypłatę złożona DRA. Zwraca id umowy 150 zł i umowy 3000 zł."""
    _stopa(cfg, conn, kontekst)
    umowa_150 = _zlecenie(cfg, conn, kontekst, 1, "150,00")
    umowa_3000 = _zlecenie(cfg, conn, kontekst, 2, "3000,00")
    lista = _lista(cfg, conn, kontekst)
    _pozycja(cfg, conn, kontekst, lista_id=lista, umowa_id=umowa_150, brutto="150", godziny="4")
    _pozycja(cfg, conn, kontekst, lista_id=lista, umowa_id=umowa_3000, brutto="3000", godziny="90")
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    _zlozenie_dra(conn, "2027-01")
    return umowa_150, umowa_3000


def test_migracja_0333_zestawienia_daja_kwoty_sprzed_migracji_i_odpowiedz_umowy_da_sie_dopisac(tmp_path, kontekst):
    cfg = _cfg(tmp_path)
    conn = _baza(tmp_path)
    umowa_150, umowa_3000 = _zatwierdzona_lista_z_dra(cfg, conn, kontekst)
    przed = {u: Decimal(z) for u, z in conn.execute("SELECT umowa_placowa_id, zaliczka FROM pozycja_listy_plac")}
    # Ręcznie: ryczałt 12 % z 150 zł to 18 zł.
    assert przed[umowa_150] == Decimal("18")

    _cofnij_0333_i_0404(conn)
    assert {NOWA, ZAPIS_RYCZALTU} <= set(db.migruj(conn))

    # Umowy sprzed migracji nie mają ani kwoty, ani odpowiedzi „nieokreślona”.
    assert _odpowiedzi_umow(conn) == [(None, 0), (None, 0)]
    # Zapis ryczałtu z 0404: brutto 150 zł, bez umowy o pracę, do progu 200 zł; 3000 zł idzie skalą.
    assert _zapisy_ryczaltu(conn) == [(umowa_150, 1), (umowa_3000, 0)]
    # Zestawienia czytają zapis i nie rzucają `place.naleznosc`, choć umowy nie mają kwoty.
    assert lista_plac.ryczalt_po_miesiacu_wyplaty(conn) == {"2027-01": Decimal("150")}
    assert lista_plac.podatek_ryczaltu_po_miesiacu_wyplaty(conn) == {"2027-01": Decimal("18")}
    assert lista_plac.zaliczki_pit4_po_miesiacu_wyplaty(conn) == {"2027-01": przed[umowa_3000]}
    assert [p.umowa_id for p in place_pit11.pozycje_zatwierdzone_roku(conn, 2027)] == [umowa_3000]
    assert [p.umowa_id for p in place_pit8ar.pozycje_ryczaltu_zlecen_roku(conn, 2027)] == [umowa_150]

    # Kwotę umowy da się dopisać po migracji, także przy złożonej DRA: kwota nie wchodzi do DRA.
    uslugi_place.skoryguj_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_150, rodzaj="umowa_zlecenia",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None, wynagradzany=True,
        kod_tytulu="041100", kup="procent20", pit2=False, ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False, pit2_platnikow=1, wniosek_31c=False,
        naleznosc_umowy_tekst="150,00",
    )
    assert place_kartoteka.pobierz_umowe(conn, umowa_150).naleznosc_umowy == Decimal("150")
    assert lista_plac.ryczalt_po_miesiacu_wyplaty(conn) == {"2027-01": Decimal("150")}

    # Odpowiedź „nieokreślona” zastępuje kwotę w umowie, a zapis na zatwierdzonej pozycji zostaje.
    uslugi_place.skoryguj_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_150, rodzaj="umowa_zlecenia",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None, wynagradzany=True,
        kod_tytulu="041100", kup="procent20", pit2=False, ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False, pit2_platnikow=1, wniosek_31c=False,
        naleznosc_nieokreslona=True,
    )
    assert _odpowiedzi_umow(conn) == [(None, 1), (None, 0)]
    assert _zapisy_ryczaltu(conn) == [(umowa_150, 1), (umowa_3000, 0)]
    assert lista_plac.ryczalt_po_miesiacu_wyplaty(conn) == {"2027-01": Decimal("150")}


def test_zmiana_kwoty_w_umowie_po_zatwierdzeniu_nie_przenosi_pozycji(tmp_path, kontekst):
    """Po zatwierdzeniu umowa 150 zł dostaje kwotę 600 zł: predykat by teraz dał skalę, ale zapis na pozycji
    zostaje. Pozycja nie przechodzi z PIT-8AR do PIT-4 ani odwrotnie, a DRA nie blokuje zmiany kwoty."""
    cfg = _cfg(tmp_path)
    conn = _baza(tmp_path)
    umowa_150, umowa_3000 = _zatwierdzona_lista_z_dra(cfg, conn, kontekst)
    przed_pit4 = lista_plac.zaliczki_pit4_po_miesiacu_wyplaty(conn)

    uslugi_place.skoryguj_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_150, rodzaj="umowa_zlecenia",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None, wynagradzany=True,
        kod_tytulu="041100", kup="procent20", pit2=False, ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False, pit2_platnikow=1, wniosek_31c=False,
        naleznosc_umowy_tekst="600,00",
    )

    assert [p.umowa_id for p in place_pit8ar.pozycje_ryczaltu_zlecen_roku(conn, 2027)] == [umowa_150]
    assert lista_plac.ryczalt_po_miesiacu_wyplaty(conn) == {"2027-01": Decimal("150")}
    assert lista_plac.zaliczki_pit4_po_miesiacu_wyplaty(conn) == przed_pit4
    assert [p.umowa_id for p in place_pit11.pozycje_zatwierdzone_roku(conn, 2027)] == [umowa_3000]


def test_zatwierdzenie_odmawia_gdy_zapis_ryczaltu_nie_zgadza_sie_z_kwota_umowy(tmp_path, kontekst):
    """Pozycja dodana z kwotą 150 zł idzie ryczałtem. Potem kwota w umowie wzrasta do 600 zł i predykat daje skalę:
    zatwierdzenie odmawia z nazwą pozycji i z tym, co wykonać, zamiast przenieść ją między deklaracjami."""
    cfg = _cfg(tmp_path)
    conn = _baza(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _zlecenie(cfg, conn, kontekst, 1, "150,00")
    lista = _lista(cfg, conn, kontekst)
    _pozycja(cfg, conn, kontekst, lista_id=lista, umowa_id=umowa, brutto="150", godziny="4")
    uslugi_place.skoryguj_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa, rodzaj="umowa_zlecenia",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None, wynagradzany=True,
        kod_tytulu="041100", kup="procent20", pit2=False, ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False, pit2_platnikow=1, wniosek_31c=False,
        naleznosc_umowy_tekst="600,00",
    )

    with pytest.raises(NieprawidloweDaneError, match="ma zapisane, że idzie ryczałtem 12 %") as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert blad.value.kod == "place.ryczalt"
    assert "place lista pozycja-usun" in str(blad.value)


def test_pozycja_sprzed_migracji_bez_kwoty_zatwierdza_sie_wedlug_zapisu(tmp_path, kontekst):
    """Robocza lista z zleceniem 150 zł dodanym przed 0333 i 0404, umowa bez kwoty. Migracja 0404 wypełnia zapis,
    a zatwierdzenie bez kwoty do porównania go uznaje: lista przechodzi."""
    cfg = _cfg(tmp_path)
    conn = _baza(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _zlecenie(cfg, conn, kontekst, 1, "150,00")
    lista = _lista(cfg, conn, kontekst)
    _pozycja(cfg, conn, kontekst, lista_id=lista, umowa_id=umowa, brutto="150", godziny="4")
    _cofnij_0333_i_0404(conn)
    db.migruj(conn)
    assert _odpowiedzi_umow(conn) == [(None, 0)]
    assert _zapisy_ryczaltu(conn) == [(umowa, 1)]

    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    assert [tuple(w) for w in conn.execute("SELECT status FROM lista_plac")] == [("zatwierdzona",)]
    assert lista_plac.ryczalt_po_miesiacu_wyplaty(conn) == {"2027-01": Decimal("150")}


def test_migracja_0404_uzupelnia_stare_wiersze_progiem_podstawa_i_etatem(tmp_path, kontekst):
    """Wiersze sprzed 0404 dostają flagę z tego samego warunku, którym program je czytał: zlecenie albo dzieło,
    podstawa rezydenta, brutto dodatnie i nie większe niż 200 zł, bez umowy o pracę w miesiącu należności.
    Każdy wiersz dodaje usługa, bez wstawiania wprost do bazy. Ręcznie: 200,00 nie przekracza progu, 200,01 już tak;
    dzieło 150 zł idzie ryczałtem; zlecenie nierezydenta idzie 20 %, a nie 12 %; zlecenie osoby z etatem w miesiącu
    należności idzie skalą."""
    cfg = _cfg(tmp_path)
    conn = _baza(tmp_path)
    _stopa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)

    zlecenie_200 = _zlecenie(cfg, conn, kontekst, 11, "200,00")
    zlecenie_200_01 = _zlecenie(cfg, conn, kontekst, 12, "200,01")
    dzielo_150 = uslugi_place.zapisz_umowe_placowa(
        cfg, conn, kontekst=kontekst,
        imie="Anna", nazwisko="Testowa", pesel=_pesel(13),
        rodzaj="umowa_o_dzielo", obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        wynagradzany=True, kod_tytulu=None, kup="tworca", pit2=False, ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False, wymiar_etatu=None, dzielo_na_rzecz_pracodawcy=False,
        naleznosc_umowy_tekst="150,00",
    )
    zlecenie_nierezydenta = _zlecenie(cfg, conn, kontekst, 14, "150,00", imie="Ola", nazwisko="Obca")
    osoba_nierezydenta = conn.execute(
        "SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", (zlecenie_nierezydenta,)
    ).fetchone()[0]
    uslugi_rezydencja.ustaw(
        cfg, conn, kontekst=kontekst, odbiorca="Ola Obca", osoba="fizyczna", kraj="DE",
        ubezpieczony_id=osoba_nierezydenta,
    )
    zlecenie_z_etatem = _zlecenie(cfg, conn, kontekst, 15, "150,00")

    _pozycja(cfg, conn, kontekst, lista_id=lista, umowa_id=zlecenie_200, brutto="200,00", godziny="5")
    _pozycja(cfg, conn, kontekst, lista_id=lista, umowa_id=zlecenie_200_01, brutto="200,01", godziny="5")
    _pozycja(cfg, conn, kontekst, lista_id=lista, umowa_id=dzielo_150, brutto="150,00", godziny="")
    _pozycja(cfg, conn, kontekst, lista_id=lista, umowa_id=zlecenie_nierezydenta, brutto="150,00", godziny="4")
    _pozycja(cfg, conn, kontekst, lista_id=lista, umowa_id=zlecenie_z_etatem, brutto="150,00", godziny="4")
    # Pozycja powstała, gdy zlecenie obejmowało cały grudzień. Zlecenie skrócono do 15 grudnia wprost w bazie, jak w
    # starych wierszach, a od 16 grudnia ta sama osoba ma umowę o pracę: etat jest w miesiącu należności.
    conn.execute("UPDATE umowa_placowa SET obowiazuje_do = '2026-12-15' WHERE id = ?", (zlecenie_z_etatem,))
    conn.commit()
    uslugi_place.zapisz_umowe_placowa(
        cfg, conn, kontekst=kontekst,
        imie="Anna", nazwisko="Testowa", pesel=_pesel(15),
        rodzaj="umowa_o_prace", obowiazuje_od_tekst="2026-12-16", obowiazuje_do_tekst=None,
        wynagradzany=True, kod_tytulu="011000", kup="podstawowe", pit2=True, ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False, wymiar_etatu="1/1",
    )

    _cofnij_0333_i_0404(conn)
    assert {NOWA, ZAPIS_RYCZALTU} <= set(db.migruj(conn))

    # Ręcznie: 200,00 nie przekracza 200 zł, więc 1; 200,01 przekracza, więc 0; dzieło 150 zł idzie ryczałtem, więc 1.
    # Zlecenie nierezydenta dostaje podstawę 20 %, a zlecenie osoby z etatem w miesiącu należności idzie skalą: oba 0.
    assert _zapisy_ryczaltu(conn) == [
        (zlecenie_200, 1),
        (zlecenie_200_01, 0),
        (dzielo_150, 1),
        (zlecenie_nierezydenta, 0),
        (zlecenie_z_etatem, 0),
    ]
