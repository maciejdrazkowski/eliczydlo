# Zwolnienie z FP i FGŚP wpisane do umowy, za którą część miesięcy ma już złożoną DRA.
#
# Zwolnienie działa od pierwszego miesiąca bez złożonej DRA. Miesiące z DRA zostają bez zmian, a wynik je wymienia.
# Dane fikcyjne. Ręcznie: powrót z urlopu 2 czerwca 2026 daje zwolnienie od lipca 2026 przez 36 miesięcy, czyli do
# czerwca 2029 (36 miesięcy: lipiec 2026 – czerwiec 2029).

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place import kartoteka
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

PESEL_A = "90010100009"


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


def _umowa(cfg, conn) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_A,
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
    )


def _zlozenie_dra(conn, okres: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('zus_dra', 'ZUS DRA', ?, '2026-04-10T10:00:00Z', 'wyslane', 'program')",
        (okres,),
    )


def _skoryguj(cfg, conn, umowa_id: int, *, zwolnienie=("powrot_z_urlopu", "2026-06-02"), wymiar="1/1"):
    rodzaj_zwolnienia, data_zwolnienia = zwolnienie
    return uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta"),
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
        wymiar_etatu=wymiar,
        pit2_platnikow=1,
        wniosek_31c=False,
        zwolnienie_fp=rodzaj_zwolnienia,
        zwolnienie_fp_data=data_zwolnienia,
    )


def _zatwierdzona_lista(cfg, conn, umowa_id: int, *, miesiac: str, wyplata: str) -> int:
    lista = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista"),
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=wyplata,
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja"),
        lista_id=lista,
        umowa_id=umowa_id,
        brutto_tekst="5000,00",
    )
    uslugi_place.zatwierdz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("zatwierdzenie"), lista_id=lista, dzisiaj=date(2027, 1, 10)
    )
    return lista


def test_miesiace_zmiany_zwolnienia_to_36_miesiecy_od_miesiaca_po_powrocie():
    # Bez zwolnienia przed korektą: zmiana dotyczy miesięcy od lipca 2026 do czerwca 2029, czyli 36 miesięcy.
    stara = SimpleNamespace(
        obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None, zwolnienie_fp=None, zwolnienie_fp_data=None
    )
    pola = SimpleNamespace(
        od=date(2026, 1, 1),
        do=None,
        zwolnienie_fp="powrot_z_urlopu",
        zwolnienie_fp_data=date(2026, 6, 2),
    )
    miesiace = uslugi_place._miesiace_zmiany_zwolnienia_fp(PESEL_A, stara, pola)
    assert len(miesiace) == 36
    assert miesiace[0] == date(2026, 7, 1)
    assert miesiace[-1] == date(2029, 6, 1)


def test_zwolnienie_wpisane_przy_zlozonej_dra_przechodzi(conn, tmp_path):
    # DRA za lipiec–listopad 2026 złożone. Dotychczas odmowa z place.dra; teraz zwolnienie się zapisuje,
    # a miesiące z DRA zostają bez zmian. Bez zatwierdzonych list tej umowy nie ma czego wymieniać.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn)
    for okres in ("2026-07", "2026-08", "2026-09", "2026-10", "2026-11"):
        _zlozenie_dra(conn, okres)

    wynik = _skoryguj(cfg, conn, umowa_id)

    assert wynik.uwagi == ()
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    assert umowa.zwolnienie_fp == "powrot_z_urlopu"
    assert umowa.zwolnienie_fp_data == date(2026, 6, 2)


def test_wynik_wymienia_miesiac_z_zlozona_dra_i_zatwierdzona_liste_bez_dra(conn, tmp_path):
    # Lista za marzec 2026 (wypłata 5 kwietnia) ma złożoną DRA za kwiecień, więc marzec zostaje bez zmian.
    # Lista za grudzień 2026 (wypłata 5 stycznia 2027) jest zatwierdzona bez DRA: jej składki zostają, a wynik to mówi.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn)
    _zatwierdzona_lista(cfg, conn, umowa_id, miesiac="2026-03", wyplata="2026-04-05")
    _zatwierdzona_lista(cfg, conn, umowa_id, miesiac="2026-12", wyplata="2027-01-05")
    _zlozenie_dra(conn, "2026-04")

    wynik = _skoryguj(cfg, conn, umowa_id, zwolnienie=("powrot_z_urlopu", "2026-02-10"))

    assert len(wynik.uwagi) == 2
    assert "2026-03" in wynik.uwagi[0] and "DRA" in wynik.uwagi[0]
    assert "2026-12" in wynik.uwagi[1] and "zatwierdzonej listy program nie zmienia" in wynik.uwagi[1]
    assert kartoteka.pobierz_umowe(conn, umowa_id).zwolnienie_fp == "powrot_z_urlopu"


def test_zmiana_wymiaru_razem_ze_zwolnieniem_dalej_odmawia_z_okresem(conn, tmp_path):
    # Wymiar 1/2 zmienia pole w każdym miesiącu umowy, więc złożona DRA za lipiec 2026 nadal blokuje korektę.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn)
    _zlozenie_dra(conn, "2026-07")

    with pytest.raises(NieprawidloweDaneError, match="2026-07"):
        _skoryguj(cfg, conn, umowa_id, wymiar="1/2")

    assert kartoteka.pobierz_umowe(conn, umowa_id).zwolnienie_fp is None


def test_zatwierdzenie_odmawia_gdy_zwolnienie_zmienilo_sie_po_dodaniu_pozycji(conn, tmp_path):
    # Pozycja za sierpień 2026 dodana bez zwolnienia: 5000 zł, składka FP 122,50 zł. Potem zwolnienie za powrót z urlopu
    # 2 czerwca 2026 obejmuje sierpień. Zatwierdzenie nie przelicza pozycji, więc odmawia i każe ją dodać ponownie.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn)
    lista_id = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst_testowy("lista"), miesiac_tekst="2026-08", data_wyplaty_tekst="2026-09-05"
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst_testowy("pozycja"), lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="5000,00"
    )
    _skoryguj(cfg, conn, umowa_id)

    with pytest.raises(NieprawidloweDaneError, match="innym zwolnieniu") as blad:
        uslugi_place.zatwierdz_liste_plac(
            cfg, conn, kontekst=kontekst_testowy("zatwierdzenie"), lista_id=lista_id, dzisiaj=date(2026, 9, 1)
        )
    assert blad.value.kod == "place.zwolnienie_fp"
    assert uslugi_place.pozycje_listy_plac(conn, lista_id)[0].zwolniona_fp is False


def test_zmiana_rodzaju_zwolnienia_bez_nowej_daty_odmawia(conn, tmp_path):
    # Powrót z urlopu 2 czerwca 2026 zmieniony na bezrobotnego do 30 lat bez nowej daty: stara data nie przechodzi
    # na inne zdarzenie, więc umowa zostaje taka sama.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn)
    _skoryguj(cfg, conn, umowa_id)
    przed = kartoteka.pobierz_umowe(conn, umowa_id)

    with pytest.raises(NieprawidloweDaneError, match="nowej daty"):
        _skoryguj(cfg, conn, umowa_id, zwolnienie=("bezrobotny_do_30", ""))

    po = kartoteka.pobierz_umowe(conn, umowa_id)
    assert (po.zwolnienie_fp, po.zwolnienie_fp_data) == (przed.zwolnienie_fp, przed.zwolnienie_fp_data)
