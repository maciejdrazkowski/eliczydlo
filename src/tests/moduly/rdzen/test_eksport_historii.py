"""Eksport dziennika do `dziennik.jsonl`: przykład H15 z planu i przypadki z polskimi znakami, bez opisu i pustym dziennikiem."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.usluga_eksport_historii import EksportHistorii, eksport_historii
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import ZEGAR_TESTOWY, baza_testowa, kontekst_testowy

KOLUMNY_DZIENNIKA = {
    "id",
    "czas",
    "id_polecenia",
    "operacja",
    "tabela",
    "wiersz_id",
    "przed_json",
    "po_json",
    "osoba",
    "wejscie",
    "powod",
    "utworzono",
}


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    kontekst = kontekst_testowy(conn)
    yield kontekst
    conn.close()


def _wpis(k: Kontekst, operacja: str, *, przed: str | None, po: str | None, powod: str | None = None) -> None:
    """Dopisuje wpis tak, jak robi to silnik: w transakcji, z czasem w UTC i wejściem CLI."""
    czas = chwila_utc(ZEGAR_TESTOWY.teraz())
    with transakcja(k.conn):
        k.conn.execute(
            "INSERT INTO dziennik_zdarzen (czas, id_polecenia, operacja, tabela, wiersz_id, przed_json, po_json, "
            "osoba, wejscie, powod, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                czas,
                "0123456789abcdef0123456789abcdef",
                operacja,
                "faktura",
                None,
                przed,
                po,
                "Osoba testowa",
                "CLI",
                powod,
                czas,
            ),
        )


def _linie(plik_tresc: bytes) -> list[dict[str, object]]:
    return [json.loads(linia) for linia in plik_tresc.decode("utf-8").splitlines()]


def test_h15_dwa_eksporty_tego_samego_stanu_daja_te_same_bajty(k: Kontekst) -> None:
    _wpis(k, "faktura_sprzedazy.zapis", przed=None, po='{"numer":"FV/1/2027"}')
    _wpis(k, "faktura_sprzedazy.zmiana", przed='{"numer":"FV/1/2027"}', po='{"numer":"FV/2/2027"}')

    pierwszy = eksport_historii(k, EksportHistorii())
    drugi = eksport_historii(k, EksportHistorii())

    assert pierwszy.tresc == drugi.tresc
    assert pierwszy.nazwa == "dziennik.jsonl"


def test_wpis_z_polskimi_znakami_zostaje_w_pliku_bez_escapow(k: Kontekst) -> None:
    po = json.dumps({"nabywca_nazwa": "Zażółć gęślą jaźń", "numer": "FV/3/2027"}, ensure_ascii=False)
    _wpis(k, "faktura_sprzedazy.zapis", przed=None, po=po)

    plik = eksport_historii(k, EksportHistorii())

    assert "Zażółć gęślą jaźń" in plik.tresc.decode("utf-8")
    assert "\\u017c" not in plik.tresc.decode("utf-8")
    [wpis] = _linie(plik.tresc)
    assert wpis["po_json"] == {"nabywca_nazwa": "Zażółć gęślą jaźń", "numer": "FV/3/2027"}


def test_wpis_bez_opisu_eksportuje_puste_pola_i_wszystkie_kolumny(k: Kontekst) -> None:
    _wpis(k, "zamkniecie_okresu.zapis", przed=None, po=None)

    plik = eksport_historii(k, EksportHistorii())

    [wpis] = _linie(plik.tresc)
    assert set(wpis) == KOLUMNY_DZIENNIKA
    assert wpis["przed_json"] is None
    assert wpis["po_json"] is None
    assert wpis["powod"] is None


def test_pusty_dziennik_daje_pusty_plik(k: Kontekst) -> None:
    plik = eksport_historii(k, EksportHistorii())

    assert plik.tresc == b""
    assert plik.nazwa == "dziennik.jsonl"
    assert plik.typ_mime == "application/x-ndjson"


def test_wpisy_ida_rosnaco_po_id_a_klucze_sa_posortowane(k: Kontekst) -> None:
    _wpis(k, "faktura_sprzedazy.zapis", przed=None, po='{"numer":"FV/1/2027"}')
    _wpis(k, "faktura_sprzedazy.usuniecie", przed='{"numer":"FV/1/2027"}', po=None, powod="pomyłka")

    plik = eksport_historii(k, EksportHistorii())

    linie = _linie(plik.tresc)
    assert [wpis["id"] for wpis in linie] == [1, 2]
    assert plik.tresc.decode("utf-8").splitlines()[0].startswith('{"czas"')
