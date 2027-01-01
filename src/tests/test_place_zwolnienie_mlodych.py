"""Zwolnienie dla młodych (art. 21 ust. 1 pkt 148 ustawy o PIT) i przesunięcie kosztu
wypłaty po terminie (art. 22 ust. 6ba, art. 23 ust. 1 pkt 55) na listach płac 2027.

Rachunek ręczny, Nov 2027, pracownik z PESEL urodzonym 2005-06-15 (22 lata):
- przychody zwolnione narastają z zatwierdzonych list według roku wypłaty, limit 85 528 zł
  (art. 21 ust. 44). Dziesięć wypłat po 8000 zł daje 80 000 zł;
- listopad 2027 (wypłata 2027-12-10): zwolnione 85 528 − 80 000 = 5528 zł,
  przychód opodatkowany 8000 − 5528 = 2472 zł.

Listy za 2027 wymagają stawek FP, FS i FGŚP, których rejestr jeszcze nie ma (ustawa budżetowa
2027 nieogłoszona). Fixture `rejestr_2027` przedłuża stawki z 2026, żeby sprawdzić skutek
zwolnienia i księgowania. Oczekiwane wartości z tego testu nie zależą od stóp FP, FS i FGŚP.

Dane fikcyjne: PESEL-e z poprawną cyfrą kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.place import zasilki as place_zasilki
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy, oznacz_podmiot

PESEL_MLODY = "05261500209"  # 2005-06-15, kobieta: 22 lata w 2027 r., do 26. roku życia
PESEL_PRACOWNIK = "90010100009"  # 1990-01-01, mężczyzna: powyżej 26 lat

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
            "zus": {"platnik_pobiera_wynagrodzenie": False},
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


def _umowa(cfg, conn, *, pesel: str, ppk: str = "nie_uczestniczy") -> int:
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
        ppk=ppk,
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


def _zaplac_miesiace_2027(cfg, conn, umowa_id: int, miesiace: range, brutto: str) -> None:
    """Zatwierdzone listy za kolejne miesiące 2027: wypłata 10. dnia następnego miesiąca."""
    for miesiac in miesiace:
        lista_id = _lista(
            cfg, conn, miesiac=f"2027-{miesiac:02d}", data_wyplaty=f"2027-{miesiac + 1:02d}-10",
            numer=f"{miesiac}/2027",
        )
        _pozycja(cfg, conn, lista_id=lista_id, umowa_id=umowa_id, brutto=brutto)
        _zatwierdz(cfg, conn, lista_id, date(2027, miesiac + 1, 10))


PESEL_MLODA_MATKA = "03231500011"  # 2003-03-15: w listopadzie 2027 r. 24 lata, przed 26. rokiem życia


def _zasilek_platnika(cfg, conn, umowa_id: int, *, kod: str, monkeypatch) -> None:
    """Zasiłek w 2027-11 wypłacony przez płatnika (art. 61 ust. 1 pkt 1 ustawy zasiłkowej). Próg osób
    i podstawę wyznacza test, a nie kartoteka: liczenie każdego z nich ma własne testy."""
    monkeypatch.setattr(place_zasilki, "platnik_wyplaca_zasilki", lambda liczba, **kwargs: True)
    monkeypatch.setattr(uslugi_place, "_podstawa_zasilku", lambda *args, **kwargs: Decimal("4000.00"))
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst_testowy("zasilek"),
        umowa_id=umowa_id,
        miesiac_naleznosci="2027-11",
        kod_swiadczenia=kod,
        okres_od_tekst="2027-11-01",
        okres_do_tekst="2027-11-30",
        wariant_wniosku="standard" if kod == "311" else None,
        pobiera_wynagrodzenie=False if kod == "313" else None,
        przyczyna_100="brak" if kod == "313" else None,
    )


def _zaliczka_zasilek_zwolniony(conn, pozycja_id: int) -> tuple[Decimal, Decimal, Decimal]:
    zaliczka, zwolniony, zasilek = conn.execute(
        "SELECT zaliczka, zwolniony_art21, zasilek_platnika FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    return Decimal(zaliczka), Decimal(zwolniony), Decimal(zasilek)


def test_zasilek_macierzynski_platnika_zwolniony_dla_osoby_do_26_lat(jdg, rejestr_2027, monkeypatch):
    """Osoba 24-letnia, zasiłek macierzyński 4000 zł wypłacony przez płatnika w miesiącu bez wynagrodzenia.
    Ręcznie: 311 standard to 100% podstawy = 4000 zł. Pkt 148 lit. e: zwolniony cały zasiłek (limit 85 528 zł),
    więc przychód opodatkowany 0 i zaliczka 0 zł."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_MLODA_MATKA)
    _zasilek_platnika(cfg, conn, umowa, kod="311", monkeypatch=monkeypatch)
    lista = _lista(cfg, conn, miesiac="2027-11", data_wyplaty="2027-12-10", numer="11/2027")
    pozycja_id = _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="0")
    assert _zaliczka_zasilek_zwolniony(conn, pozycja_id) == (Decimal("0"), Decimal("4000"), Decimal("4000"))


def test_zasilek_macierzynski_osoby_powyzej_26_lat_nie_jest_zwolniony(jdg, rejestr_2027, monkeypatch):
    """Ta sama kwota 4000 zł u osoby z 1990 r. (powyżej 26 lat, bez pkt 152–154): nic nie jest zwolnione.
    Ręcznie: zasiłek 311 to 4000 zł, zaliczka 12% z 4000 = 480 zł."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK)
    _zasilek_platnika(cfg, conn, umowa, kod="311", monkeypatch=monkeypatch)
    lista = _lista(cfg, conn, miesiac="2027-11", data_wyplaty="2027-12-10", numer="11/2027")
    pozycja_id = _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="0")
    assert _zaliczka_zasilek_zwolniony(conn, pozycja_id) == (Decimal("480"), Decimal("0"), Decimal("4000"))


def test_zasilek_chorobowy_platnika_nie_jest_zwolniony(jdg, rejestr_2027, monkeypatch):
    """Zasiłek chorobowy (313) u osoby 24-letniej nie jest w pkt 148: zwolnienie zero, opodatkowany.
    Ręcznie: 313 to 80% podstawy = 0,8 × 4000 = 3200 zł; zaliczka 12% × 3200 = 384 zł."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_MLODA_MATKA)
    _zasilek_platnika(cfg, conn, umowa, kod="313", monkeypatch=monkeypatch)
    lista = _lista(cfg, conn, miesiac="2027-11", data_wyplaty="2027-12-10", numer="11/2027")
    pozycja_id = _pozycja(cfg, conn, lista_id=lista, umowa_id=umowa, brutto="0")
    assert _zaliczka_zasilek_zwolniony(conn, pozycja_id) == (Decimal("384"), Decimal("0"), Decimal("3200"))


def _zwolnienie_i_brutto(conn, pozycja_id: int) -> tuple[Decimal, Decimal]:
    brutto, zwolniony = conn.execute(
        "SELECT brutto, zwolniony_art21 FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    return Decimal(brutto), Decimal(zwolniony)


def test_listopad_2027_ulga_mlodych_zwalnia_do_limitu(jdg, rejestr_2027):
    """Dziesięć wypłat po 8000 zł (Feb-Nov 2027) to 80 000 zł. Listopad 2027: zwolnione
    85 528 − 80 000 = 5528 zł, przychód opodatkowany 8000 − 5528 = 2472 zł (art. 21 ust. 44)."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_MLODY)
    _zaplac_miesiace_2027(cfg, conn, umowa, range(1, 11), "8000")

    lista_id = _lista(cfg, conn, miesiac="2027-11", data_wyplaty="2027-12-10", numer="11/2027")
    pozycja_id = _pozycja(cfg, conn, lista_id=lista_id, umowa_id=umowa, brutto="8000")

    brutto, zwolniony = _zwolnienie_i_brutto(conn, pozycja_id)
    assert zwolniony == Decimal("5528")
    assert brutto - zwolniony == Decimal("2472")
    # Zaliczka z ręcznego rachunku: składki społeczne 8000 × (9,76% + 1,5% + 2,45%) = 1096,80;
    # w części opodatkowanej 2472/8000 = 30,9% → 338,91; KUP 250 w całości (art. 22 ust. 3b);
    # podstawa PIT 2472 − 338,91 − 250 = 1883,09 → 1883 zł; zaliczka 12% × 1883 = 225,96 → 226 zł.
    podstawa_pit, zaliczka, kup = conn.execute(
        "SELECT podstawa_pit, zaliczka, kup FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    assert (Decimal(podstawa_pit), Decimal(zaliczka), Decimal(kup)) == (
        Decimal("1883"), Decimal("226"), Decimal("250"),
    )
    wydruk = uslugi_place.wydruk_listy_plac(cfg, conn, lista_id)
    assert "przychód zwolniony z art. 21 ust. 1 pkt 148 " + uslugi_place._kwota_tekst(Decimal("5528")) in wydruk
    assert uslugi_place._kwota_tekst(Decimal("2472")) in wydruk


def test_osoba_powyzej_26_lat_bez_zwolnienia(jdg, rejestr_2027):
    """Zwolnienie z art. 21 ust. 1 pkt 148 kończy się z ukończeniem 26. roku życia: osoba
    urodzona 1990-01-01 w listopadzie 2027 ma przychód cały opodatkowany."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK)
    lista_id = _lista(cfg, conn, miesiac="2027-11", data_wyplaty="2027-12-10", numer="11/2027")
    pozycja_id = _pozycja(cfg, conn, lista_id=lista_id, umowa_id=umowa, brutto="8000")

    _, zwolniony = _zwolnienie_i_brutto(conn, pozycja_id)
    assert zwolniony == Decimal("0")


def test_dwie_listy_robocze_tej_osoby_nie_zatwierdzaja_sie_obie(jdg, rejestr_2027):
    """Dwie listy listopadowe robocze tej samej osoby: każda liczyła zwolnienie i KUP bez drugiej, więc
    żadnej nie wolno zatwierdzić, dopóki druga istnieje (kod place.lista). Dawny test zatwierdzał pierwszą z nich
    i odmawiał drugiej z powodu limitu: utrwalał zatwierdzenie listy liczonej bez drugiej, więc został zmieniony."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa_1 = _umowa(cfg, conn, pesel=PESEL_MLODY)
    _zaplac_miesiace_2027(cfg, conn, umowa_1, range(1, 11), "8000")

    lista_a = _lista(cfg, conn, miesiac="2027-11", data_wyplaty="2027-12-10", numer="11a/2027")
    lista_b = _lista(cfg, conn, miesiac="2027-11", data_wyplaty="2027-12-10", numer="11b/2027")
    _pozycja(cfg, conn, lista_id=lista_a, umowa_id=umowa_1, brutto="8000")
    _pozycja(cfg, conn, lista_id=lista_b, umowa_id=umowa_1, brutto="8000")

    for lista in (lista_a, lista_b):
        with pytest.raises(NieprawidloweDaneError) as blad:
            _zatwierdz(cfg, conn, lista, date(2027, 12, 10))
        assert blad.value.kod == "place.lista"
    assert conn.execute(
        "SELECT COUNT(*) FROM lista_plac WHERE id IN (?, ?) AND status = 'roboczy'", (lista_a, lista_b)
    ).fetchone()[0] == 2


def test_zatwierdzenie_po_limicie_roku_odmawia_gdy_wyplata_w_innym_miesiacu(jdg, rejestr_2027):
    """Dziewięć zatwierdzonych wypłat po 8000 zł to 72 000 zł. Pozycja listy 11/2027 liczy narastanie z list
    zatwierdzonych na dzień dodania, czyli bez listy 10/2027. Zatwierdzenie 10/2027 zmienia ten stan, więc
    zatwierdzenie 11/2027 odmawia `place.stan_listy` (pozycję trzeba usunąć i dodać ponownie), a lista zostaje
    robocza. Ta odmowa wyprzedza kontrolę limitu z art. 21 ust. 44 ustawy o PIT (`place.zwolnienie`), więc
    limit tu nie jest mierzony."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_MLODY)
    _zaplac_miesiace_2027(cfg, conn, umowa, range(1, 10), "8000")

    lista_a = _lista(cfg, conn, miesiac="2027-10", data_wyplaty="2027-11-10", numer="10/2027")
    lista_b = _lista(cfg, conn, miesiac="2027-11", data_wyplaty="2027-12-10", numer="11/2027")
    _pozycja(cfg, conn, lista_id=lista_a, umowa_id=umowa, brutto="8000")
    _pozycja(cfg, conn, lista_id=lista_b, umowa_id=umowa, brutto="8000")

    _zatwierdz(cfg, conn, lista_a, date(2027, 11, 10))
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zatwierdz(cfg, conn, lista_b, date(2027, 12, 10))
    assert blad.value.kod == "place.stan_listy"
    assert conn.execute(
        "SELECT status FROM lista_plac WHERE id = ?", (lista_b,)
    ).fetchone()[0] == "roboczy"
    assert conn.execute(
        "SELECT status FROM lista_plac WHERE id = ?", (lista_a,)
    ).fetchone()[0] == "zatwierdzona"


def test_wyplata_stycznia_2027_po_terminie_kol14_w_lutym(jdg, rejestr_2027):
    """Wynagrodzenie za 01.2027 wypłacone 11.02.2027 (termin z KP art. 85 § 2 to 10.02):
    koszt idzie na miesiąc wypłaty, czyli kol. 14 wpisu KPiR w 2027-02 (art. 22 ust. 6ba,
    art. 23 ust. 1 pkt 55)."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_PRACOWNIK)
    lista_id = _lista(cfg, conn, miesiac="2027-01", data_wyplaty="2027-02-11", numer="1/2027")
    _pozycja(cfg, conn, lista_id=lista_id, umowa_id=umowa, brutto="6000")
    _zatwierdz(cfg, conn, lista_id, date(2027, 2, 11))

    uslugi_place.zaksieguj_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("księgowanie"), lista_id=lista_id
    )

    wpisy = conn.execute(
        "SELECT rok, miesiac, data_zdarzenia, kol14_wynagrodzenia FROM kpir_wpis "
        "WHERE zrodlo_typ = 'dowod_wewnetrzny'"
    ).fetchall()
    assert len(wpisy) == 1
    rok, miesiac, data_zdarzenia, kol14 = wpisy[0]
    assert (rok, miesiac, data_zdarzenia) == (2027, "2027-02", "2027-02-11")
    assert Decimal(kol14) == Decimal("6000")


def _umowa_dzielo(cfg, conn, *, pesel: str) -> int:
    """Umowa o dzieło bez składek: bez kodu tytułu i bez zakresu (art. 6 ust. 1 pkt 4 u.s.u.s.)."""
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Anna",
        nazwisko="Testowa",
        pesel=pesel,
        rodzaj="umowa_o_dzielo",
        obowiazuje_od_tekst="2027-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=None,
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        dzielo_na_rzecz_pracodawcy=False,
        naleznosc_umowy_tekst="5000,00",
    )


def _zaliczka(conn, pozycja_id: int) -> Decimal:
    return Decimal(
        conn.execute("SELECT zaliczka FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)).fetchone()[0]
    )


def test_dzielo_mlodego_bez_zwolnienia_z_pkt_148(jdg, rejestr_2027):
    """Umowa o dzieło 5000 zł, 22 lata: pkt 148 wymienia pracę, pracę nakładczą i zlecenie z art. 13 pkt 8,
    a nie dzieło, więc zwolnienia nie ma. Rachunek ręczny: KUP 20 % × 5000 = 1000 zł (art. 22 ust. 9 pkt 4),
    podstawa 5000 − 1000 = 4000 zł, zaliczka 12 % × 4000 = 480 zł. Ryczałt 12 % z art. 30 ust. 1 pkt 5a
    dotyczy należności do 200 zł, więc tu nie wchodzi."""
    cfg, conn = jdg
    umowa = _umowa_dzielo(cfg, conn, pesel=PESEL_MLODY)
    lista_id = _lista(cfg, conn, miesiac="2027-02", data_wyplaty="2027-03-10", numer="2/2027")
    # Pozycja dzieła liczy się przy dodaniu; zatwierdzenie listy odrzuca umowę bez kodu tytułu (brak DRA).
    pozycja = _pozycja(cfg, conn, lista_id=lista_id, umowa_id=umowa, brutto="5000")

    assert _zwolnienie_i_brutto(conn, pozycja) == (Decimal("5000"), Decimal("0"))
    assert _zaliczka(conn, pozycja) == Decimal("480")


def test_oswiadczenie_152_154_dla_dziela_odmowa(jdg, rejestr_2027):
    """Oświadczenie z pkt 152–154 przy umowie o dzieło to odmowa z cytatem; nic nie zostaje zapisane."""
    cfg, conn = jdg
    umowa = _umowa_dzielo(cfg, conn, pesel=PESEL_MLODY)
    with pytest.raises(NieprawidloweDaneError, match="Umowa o dzieło nie korzysta z art. 21 ust. 1 pkt 152–154"):
        uslugi_place.ustaw_zwolnienie_art21(
            cfg,
            conn,
            kontekst=kontekst_testowy("zwolnienie"),
            umowa_id=umowa,
            rodzaj="powrot_152",
            data_tekst="2027-01-05",
            rok_od_tekst="2027",
        )
    assert conn.execute(
        "SELECT COUNT(*) FROM umowa_zwolnienie_art21 WHERE umowa_placowa_id = ?", (umowa,)
    ).fetchone()[0] == 0


@pytest.fixture
def spolka(dwa_podmioty_jdg_i_spolka):
    """Spółka z fikstury `dwa_podmioty_jdg_i_spolka`: powołanie członka zarządu zapisze się tylko tu (w JDG odmawia usługa)."""
    wynik = dwa_podmioty_jdg_i_spolka.spolka
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    yield cfg, conn
    conn.close()


def test_powolanie_z_oswiadczeniem_152_154_odmawia_bez_wzmianki_o_dziele(spolka):
    """Oświadczenie z pkt 152–154 przy powołaniu członka zarządu to odmowa, a komunikat mówi o pracy i zleceniu.
    Przepis wymienia stosunek pracy, pracę nakładczą, zlecenie z art. 13 pkt 8, zasiłek macierzyński i pozarolniczą
    działalność, a dzieła ani powołania nie. Przed poprawką komunikat wymieniał dzieło, więc test był czerwony.
    Nic nie zostaje zapisane."""
    cfg, conn = spolka
    umowa = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa", nip=NIP_TESTOWY_SPOLKA),
        imie="Pawel",
        nazwisko="Zarzadzajacy",
        pesel=PESEL_PRACOWNIK,
        rodzaj="powolanie",
        obowiazuje_od_tekst="2027-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="225000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        zarzad_inny_platnik=False,
        wymiar_etatu=None,
    )
    with pytest.raises(NieprawidloweDaneError, match="dotyczą pracy i zlecenia") as blad:
        uslugi_place.ustaw_zwolnienie_art21(
            cfg,
            conn,
            kontekst=kontekst_testowy("zwolnienie", nip=NIP_TESTOWY_SPOLKA),
            umowa_id=umowa,
            rodzaj="powrot_152",
            data_tekst="2027-01-05",
            rok_od_tekst="2027",
        )
    assert "dzieł" not in str(blad.value)
    assert conn.execute(
        "SELECT COUNT(*) FROM umowa_zwolnienie_art21 WHERE umowa_placowa_id = ?", (umowa,)
    ).fetchone()[0] == 0


def test_przychod_ppk_pracodawcy_wchodzi_do_zwolnienia_w_miesiacu_przekazania(jdg, rejestr_2027):
    """Pracownica 22 lata, wynagrodzenie 9000 zł w lutym i w kwietniu, PPK: wpłata pracodawcy 1,5 % = 135 zł
    (art. 26 ust. 1 ustawy o PPK) z listy lutowej. Termin przekazania z ustawy o PPK to 15.04 (art. 28 ust. 4),
    więc przychód 135 zł (art. 11 ust. 1 i art. 12 ust. 1 ustawy o PIT) przypada na kwiecień i mieści się
    w limicie 85 528 zł z pkt 148 razem z wynagrodzeniem kwietnia: zwolnione 9 135 zł, zaliczka 0 zł.
    Lista lutowa nie ma przychodu PPK: zwolnione 9 000 zł, a jej wpłata 135 zł jest kosztem lutowej listy."""
    cfg, conn = jdg
    _stopa(cfg, conn)
    umowa = _umowa(cfg, conn, pesel=PESEL_MLODY, ppk="uczestniczy")
    luty = _lista(cfg, conn, miesiac="2027-02", data_wyplaty="2027-03-10", numer="2/2027")
    pozycja_lutego = _pozycja(cfg, conn, lista_id=luty, umowa_id=umowa, brutto="9000")
    _zatwierdz(cfg, conn, luty, date(2027, 3, 10))
    kwiecien = _lista(cfg, conn, miesiac="2027-04", data_wyplaty="2027-04-12", numer="4/2027")
    pozycja_kwietnia = _pozycja(cfg, conn, lista_id=kwiecien, umowa_id=umowa, brutto="9000")
    _zatwierdz(cfg, conn, kwiecien, date(2027, 4, 12))

    def wiersz(pozycja: int) -> tuple[Decimal, ...]:
        w = conn.execute(
            "SELECT ppk_pracodawcy, ppk_przychod, zwolniony_art21, zaliczka FROM pozycja_listy_plac WHERE id = ?",
            (pozycja,),
        ).fetchone()
        return tuple(Decimal(str(x)) for x in w)

    assert wiersz(pozycja_lutego) == (Decimal("135"), Decimal("0"), Decimal("9000"), Decimal("0"))
    assert wiersz(pozycja_kwietnia) == (Decimal("135"), Decimal("135"), Decimal("9135"), Decimal("0"))
