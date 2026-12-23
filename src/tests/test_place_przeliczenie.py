"""Przeliczenie roboczej listy płac: podgląd bez zapisu i jedno zatwierdzenie z kodem (`uslugi.place`, CLI).

Liczby oczekiwane policzone ręcznie w komentarzach. Dane fikcyjne: PESEL-e mają poprawną cyfrę kontrolną.
"""

from __future__ import annotations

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
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

PESEL_PRACOWNIK = "90010100009"  # 1990-01-01, mężczyzna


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


def _umowa(cfg, conn, kontekst, *, pesel=PESEL_PRACOWNIK, rodzaj="umowa_o_prace", od="2026-01-01", kup=None) -> int:
    domyslne = {
        "umowa_o_prace": {"kod_tytulu": "011000", "kup": "podstawowe", "wymiar_etatu": "1/1"},
        "umowa_zlecenia": {"kod_tytulu": "041100", "kup": "procent20", "wymiar_etatu": None},
    }[rodzaj]
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Anna",
        nazwisko="Testowa",
        pesel=pesel,
        rodzaj=rodzaj,
        obowiazuje_od_tekst=od,
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=domyslne["kod_tytulu"],
        kup=kup or domyslne["kup"],
        zarzad_inny_platnik=None,
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu=domyslne["wymiar_etatu"],
        dzielo_na_rzecz_pracodawcy=None,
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


def _zwolnij_fp_pracownika(cfg, conn, kontekst, umowa_id: int) -> None:
    """Zwolnienie z FP i FGŚP od powrotu z urlopu w czerwcu 2026: działa od lipca 2026 przez 36 miesięcy."""
    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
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
        zwolnienie_fp_data=date(2026, 6, 1),
    )


def _liczba(conn, sql: str, *parametry) -> int:
    return conn.execute(sql, parametry).fetchone()[0]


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
    _zwolnij_fp_pracownika(cfg, conn, kontekst, umowa)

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
    # FGŚP 0,10 % z 5000 zł brutto = 5,00 zł przed zwolnieniem; po zwolnieniu 0. Zwolnienie zdejmuje też FP i FS.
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
    _zwolnij_fp_pracownika(cfg, conn, kontekst, umowa)
    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_przeliczenie_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista, kod="000000000000"
        )
    assert blad.value.kod == "place.przeliczenie"
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ?", pozycja) == 1
    assert plan.zmiany


def test_bez_zmiany_danych_pozycja_z_natura_daje_pusty_plan(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst)
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="5000", natura_tekst="300"
    ).id

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.zmiany == ()
    assert plan.bez_zmian == (pozycja,)
    assert plan.nie_wchodza == ()
    with pytest.raises(NieprawidloweDaneError, match="Nie ma czego przeliczać") as blad:
        uslugi_place.zatwierdz_przeliczenie_listy_plac(cfg, conn, kontekst=kontekst, lista_id=lista, kod=plan.kod)
    assert blad.value.kod == "place.przeliczenie"


def test_pozycja_zlecenia_z_godzinami_bez_zmian_daje_pusty_plan(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, rodzaj="umowa_zlecenia")
    lista = _lista(cfg, conn, kontekst)
    # 10 godzin × 31,40 zł (minimalna stawka godzinowa 2026) = 314 zł; 500 zł to 50 zł za godzinę, odmowy nie ma.
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="500", godziny_tekst="10"
    ).id

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.zmiany == ()
    assert plan.bez_zmian == (pozycja,)
    assert plan.nie_wchodza == ()


def test_pozycja_z_dniami_przepracowanymi_bez_zmian_daje_pusty_plan(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    # Umowa obowiązuje od 16 listopada: 15 dni (16–30). Pozycja podaje 15 dni, więc przechodzi walidację dni.
    umowa = _umowa(cfg, conn, kontekst, od="2026-11-16")
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista,
        umowa_id=umowa,
        brutto_tekst="5000",
        dni_przepracowane_tekst="15",
    ).id

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.zmiany == ()
    assert plan.bez_zmian == (pozycja,)
    assert plan.nie_wchodza == ()


def test_autorskie_wpisane_przy_dodaniu_daja_pusty_plan(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, rodzaj="umowa_zlecenia", kup="tworca")
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista,
        umowa_id=umowa,
        brutto_tekst="500",
        godziny_tekst="10",
        autorskie_tekst="300",
    ).id

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.zmiany == ()
    assert plan.bez_zmian == (pozycja,)
    assert plan.nie_wchodza == ()


def test_brutto_z_praw_autorskich_wpisane_po_naliczeniu_nie_wchodzi_do_planu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa = _umowa(cfg, conn, kontekst, rodzaj="umowa_zlecenia", kup="tworca")
    lista = _lista(cfg, conn, kontekst)
    pozycja = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa, brutto_tekst="500", godziny_tekst="10"
    ).id
    # Pozycja sprzed migracji 0343: KUP 50 % z praw autorskich jest zapisany, a kwoty brutto z tych praw nie ma.
    conn.execute("UPDATE pozycja_listy_plac SET kup_autorski = '150.00' WHERE id = ?", (pozycja,))

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.zmiany == ()
    assert [n.pozycja_id for n in plan.nie_wchodza] == [pozycja]
    assert "pozycja-autorskie" in plan.nie_wchodza[0].powod

    # Kwota 300 zł z 500 zł brutto: KUP 150 zł to 50 % z 300 zł, czyli zgodnie z zapisem.
    uslugi_place.ustaw_autorskie_pozycji_listy_plac(
        cfg, conn, kontekst=kontekst, pozycja_id=pozycja, kwota_tekst="300"
    )
    autorskie = conn.execute("SELECT autorskie FROM pozycja_listy_plac WHERE id = ?", (pozycja,)).fetchone()[0]
    assert Decimal(str(autorskie)) == Decimal("300")

    # Kwota wpisana poleceniem nie jest w kwotach zapisanych przy naliczeniu: odtworzenie policzyłoby je inaczej,
    # więc pozycja zostaje poza planem z powodem, a nie w zmianach.
    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.zmiany == ()
    assert [n.pozycja_id for n in plan.nie_wchodza] == [pozycja]
    assert "pozycja-autorskie" in plan.nie_wchodza[0].powod


def test_dwie_pozycje_jednej_osoby_przeliczaja_sie_od_pierwszej(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_pracy = _umowa(cfg, conn, kontekst)
    umowa_zlecenia = _umowa(cfg, conn, kontekst, pesel=PESEL_PRACOWNIK, rodzaj="umowa_zlecenia")
    lista = _lista(cfg, conn, kontekst)
    pierwsza = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_pracy, brutto_tekst="5000"
    ).id
    druga = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_zlecenia, brutto_tekst="500", godziny_tekst="10"
    ).id
    _zwolnij_fp_pracownika(cfg, conn, kontekst, umowa_pracy)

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
    # Pozycja sprzed migracji 0343: rodzaju umowy nie ma w zapisie, więc przeliczenie go nie odtworzy.
    conn.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL WHERE id = ?", (pozycja,))

    plan = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    assert plan.zmiany == ()
    assert [n.pozycja_id for n in plan.nie_wchodza] == [pozycja]
    assert "rodzaj umowy" in plan.nie_wchodza[0].powod
    assert "pozycja-usun" in plan.nie_wchodza[0].powod
    assert _liczba(conn, "SELECT COUNT(*) FROM pozycja_listy_plac WHERE id = ? AND rodzaj_umowy IS NULL", pozycja) == 1


def test_blad_w_drugim_kroku_wycofuje_cala_zmiane(tmp_path, conn, kontekst, monkeypatch):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_pracy = _umowa(cfg, conn, kontekst)
    umowa_zlecenia = _umowa(cfg, conn, kontekst, pesel=PESEL_PRACOWNIK, rodzaj="umowa_zlecenia")
    lista = _lista(cfg, conn, kontekst)
    pierwsza = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_pracy, brutto_tekst="5000"
    ).id
    druga = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_zlecenia, brutto_tekst="500", godziny_tekst="10"
    ).id
    _zwolnij_fp_pracownika(cfg, conn, kontekst, umowa_pracy)
    ids_przed = [
        w[0] for w in conn.execute("SELECT id FROM pozycja_listy_plac WHERE lista_plac_id = ? ORDER BY id", (lista,))
    ]
    dziennik_przed = _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen")
    kod = uslugi_place.przelicz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista).kod

    # Od tej chwili liczy się tylko zatwierdzenie: plan dodaje każdą pozycję raz (2 wywołania), a zapis dodaje je
    # ponownie (kolejne 2). Czwarte wywołanie to drugi krok zapisu: wtedy wszystko ma się wycofać, także pierwsze
    # usunięcie i dodanie.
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
        _zwolnij_fp_pracownika(cfg, conn, kontekst, umowa)
    finally:
        conn.close()

    assert main(["--config", str(plik), "place", "lista", "przelicz", "--lista", str(lista)]) == 0
    wydruk = capsys.readouterr().out
    assert "Nic nie zapisano" in wydruk
    assert "FGŚP: 5,00 zł → 0,00 zł" in wydruk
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
