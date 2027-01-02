"""Testy N14-1-17: pliki miesiąca z deklaracji, UPO i dokumentów, kolejność, brak powtórzeń i kontrola skrótu.

Wartości oczekiwane są przepisane z opisu. Skrót liczy `hashlib` w teście, a nie funkcja testowana. Pliki powstają
tylko w katalogu tymczasowym, a baza jest nowa i z migracjami programu.
"""

from __future__ import annotations

import dataclasses
import hashlib
import uuid
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.usluga_pliki_okresu import pliki_okresu, pliki_po_id
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

DATA = "2026-03-10T09:00:00.000Z"
OKRES = Okres(od=date(2026, 3, 1), do=date(2026, 3, 31))


def _kontekst(tmp_path: Path) -> Kontekst:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    katalog = tmp_path / "dane" / "pliki"
    katalog.mkdir(parents=True)
    return dataclasses.replace(
        kontekst_testowy(conn),
        config=tmp_path / "config.toml",
        katalog_plikow=katalog,
    )


def _wiersz_pliku(k: Kontekst, nazwa: str, sciezka: str | None, sha256: str | None) -> int:
    # Klucz ma 32 znaki szesnastkowe, a skrót musi być unikalny, bo tabela `plik` tego pilnuje.
    kursor = k.conn.execute(
        "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, sha256, rozmiar, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (uuid.uuid4().hex, nazwa, "application/pdf", sciezka, sha256, 1, DATA),
    )
    k.conn.commit()
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _plik_na_dysku(k: Kontekst, nazwa: str, tresc: bytes | None = None) -> int:
    bajty = nazwa.encode() if tresc is None else tresc
    sciezka = k.katalog_plikow / nazwa
    sciezka.write_bytes(bajty)
    return _wiersz_pliku(k, nazwa, str(sciezka), hashlib.sha256(bajty).hexdigest())


def _deklaracja(k: Kontekst, od: str, do: str, plik_id: int | None, zatwierdzono: str | None) -> int:
    kursor = k.conn.execute(
        'INSERT INTO deklaracja (rodzaj, od, "do", numer_korekty, plik_id, zatwierdzono, utworzono) '
        "VALUES (?, ?, ?, 0, ?, ?, ?)",
        ("vat", od, do, plik_id, zatwierdzono, DATA),
    )
    k.conn.commit()
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _wysylka(k: Kontekst, deklaracja_id: int, upo_plik_id: int | None, wynik: str) -> int:
    kursor = k.conn.execute(
        "INSERT INTO wysylka (id_polecenia, kanal, srodowisko, deklaracja_id, rozpoczeto, zakonczono, wynik, "
        "upo_plik_id, utworzono) VALUES (?, 'JPK', 'test', ?, ?, ?, ?, ?, ?)",
        (uuid.uuid4().hex, deklaracja_id, DATA, DATA, wynik, upo_plik_id, DATA),
    )
    k.conn.commit()
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _dokument(k: Kontekst, plik_id: int, data_dokumentu: str | None, wycofano: str | None) -> int:
    kursor = k.conn.execute(
        "INSERT INTO dokument (rodzaj, plik_id, data_dokumentu, zrodlo, wersja, wycofano, utworzono) "
        "VALUES ('faktura_sprzedazy', ?, ?, 'recznie', 1, ?, ?)",
        (plik_id, data_dokumentu, wycofano, DATA),
    )
    k.conn.commit()
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _liczniki(k: Kontekst) -> tuple[int, ...]:
    tabele = ("plik", "deklaracja", "wysylka", "dokument", "dziennik_zdarzen")
    return tuple(k.conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0] for tabela in tabele)


def _nazwy(pliki: tuple[Plik, ...]) -> tuple[str, ...]:
    return tuple(plik.nazwa for plik in pliki)


@pytest.fixture
def k(tmp_path: Path) -> Kontekst:
    return _kontekst(tmp_path)


def test_l1_deklaracja_zatwierdzona_z_koncem_w_okresie_wchodzi_z_granicami(k: Kontekst) -> None:
    _deklaracja(k, "2026-01-01", "2026-03-01", _plik_na_dysku(k, "do-1-marca.pdf"), DATA)
    _deklaracja(k, "2026-01-01", "2026-03-31", _plik_na_dysku(k, "do-31-marca.pdf"), DATA)
    _deklaracja(k, "2026-01-01", "2026-04-01", _plik_na_dysku(k, "do-1-kwietnia.pdf"), DATA)
    _deklaracja(k, "2026-01-01", "2026-02-28", _plik_na_dysku(k, "do-28-lutego.pdf"), DATA)
    _deklaracja(k, "2026-01-01", "2026-03-15", _plik_na_dysku(k, "bez-zatwierdzenia.pdf"), None)

    assert _nazwy(pliki_okresu(k, OKRES)) == ("do-1-marca.pdf", "do-31-marca.pdf")


def test_l2_upo_tylko_z_przyjetej_wysylki_deklaracji_z_okresu(k: Kontekst) -> None:
    deklaracja = _deklaracja(k, "2026-01-01", "2026-03-31", _plik_na_dysku(k, "deklaracja.pdf"), DATA)
    _wysylka(k, deklaracja, _plik_na_dysku(k, "upo-przyjete.pdf"), "przyjete")
    _wysylka(k, deklaracja, _plik_na_dysku(k, "upo-odrzucone.pdf"), "odrzucone")
    _wysylka(k, deklaracja, None, "niedoszla")
    poza_okresem = _deklaracja(k, "2026-01-01", "2026-04-30", _plik_na_dysku(k, "kwiecien.pdf"), DATA)
    _wysylka(k, poza_okresem, _plik_na_dysku(k, "upo-kwiecien.pdf"), "przyjete")

    assert _nazwy(pliki_okresu(k, OKRES)) == ("deklaracja.pdf", "upo-przyjete.pdf")


def test_l3_dokument_z_data_w_okresie_bez_wycofanych(k: Kontekst) -> None:
    _dokument(k, _plik_na_dysku(k, "poczatek.pdf"), "2026-03-01", None)
    _dokument(k, _plik_na_dysku(k, "wycofany.pdf"), "2026-03-15", "2026-03-20")
    _dokument(k, _plik_na_dysku(k, "bez-daty.pdf"), None, None)
    _dokument(k, _plik_na_dysku(k, "kwiecien.pdf"), "2026-04-01", None)
    _dokument(k, _plik_na_dysku(k, "koniec.pdf"), "2026-03-31", None)

    assert _nazwy(pliki_okresu(k, OKRES)) == ("poczatek.pdf", "koniec.pdf")


def test_l4_kolejnosc_tabel_po_id_i_brak_powtorzen(k: Kontekst) -> None:
    # Plik `a.pdf` ma niższy numer niż `b.pdf`, ale deklaracja dla `b.pdf` ma niższy numer wiersza. Kolejność
    # ma iść po numerze deklaracji, nie po numerze pliku.
    plik_a = _plik_na_dysku(k, "a.pdf")
    plik_b = _plik_na_dysku(k, "b.pdf")
    plik_upo = _plik_na_dysku(k, "upo.pdf")
    plik_dokument = _plik_na_dysku(k, "dokument.pdf")
    _deklaracja(k, "2026-01-01", "2026-03-10", plik_b, DATA)
    druga = _deklaracja(k, "2026-01-01", "2026-03-20", plik_a, DATA)
    _wysylka(k, druga, plik_upo, "przyjete")
    _dokument(k, plik_a, "2026-03-05", None)
    _dokument(k, plik_upo, "2026-03-07", None)
    _dokument(k, plik_dokument, "2026-03-06", None)

    assert _nazwy(pliki_okresu(k, OKRES)) == ("b.pdf", "a.pdf", "upo.pdf", "dokument.pdf")


def test_l4_pliki_po_id_zachowuje_pierwsze_wystapienie(k: Kontekst) -> None:
    plik_x = _plik_na_dysku(k, "x.pdf")
    plik_y = _plik_na_dysku(k, "y.pdf")

    assert _nazwy(pliki_po_id(k, (plik_y, plik_x, plik_y, plik_x))) == ("y.pdf", "x.pdf")


def test_l5_zmieniony_skrot_pliku_odmawia_i_nie_zwraca_tresci(k: Kontekst) -> None:
    sciezka = k.katalog_plikow / "umowa.pdf"
    sciezka.write_bytes(b"nowa tresc")
    plik = _wiersz_pliku(k, "umowa.pdf", str(sciezka), hashlib.sha256(b"stara tresc").hexdigest())

    with pytest.raises(Odmowa) as blad:
        pliki_po_id(k, (plik,))

    assert blad.value.kod == "rdzen.plik_zmieniony"
    assert blad.value.komunikat == "Plik umowa.pdf zmienił się po zapisaniu."
    assert blad.value.co_dalej == "Przywróć go z kopii."


def test_l5_zgodny_skrot_zwraca_nazwe_typ_i_tresc_pliku(k: Kontekst) -> None:
    plik = _plik_na_dysku(k, "faktura.pdf", b"tresc")

    assert pliki_po_id(k, (plik,)) == (Plik(nazwa="faktura.pdf", typ_mime="application/pdf", tresc=b"tresc"),)


def test_l6_wiersz_bez_skrotu_przechodzi_bez_kontroli(k: Kontekst) -> None:
    sciezka = k.katalog_plikow / "stary.pdf"
    sciezka.write_bytes(b"cokolwiek")
    plik = _wiersz_pliku(k, "stary.pdf", str(sciezka), None)

    assert pliki_po_id(k, (plik,)) == (Plik(nazwa="stary.pdf", typ_mime="application/pdf", tresc=b"cokolwiek"),)


def test_l7_sciezka_null_i_brak_pliku_na_dysku_daja_brak_z_nazwa(k: Kontekst) -> None:
    bez_sciezki = _wiersz_pliku(k, "bez-sciezki.pdf", None, "a" * 64)
    zniknal = _wiersz_pliku(k, "zniknal.pdf", str(k.katalog_plikow / "zniknal.pdf"), "b" * 64)

    with pytest.raises(Odmowa) as blad:
        pliki_po_id(k, (bez_sciezki,))
    assert blad.value.kod == "rdzen.plik_brak_na_dysku"
    assert blad.value.komunikat == "Pliku bez-sciezki.pdf nie ma na dysku."

    with pytest.raises(Odmowa) as blad_brak:
        pliki_po_id(k, (zniknal,))
    assert blad_brak.value.kod == "rdzen.plik_brak_na_dysku"
    assert blad_brak.value.komunikat == "Pliku zniknal.pdf nie ma na dysku."


def test_l7_funkcje_niczego_nie_zapisuja(k: Kontekst) -> None:
    plik = _plik_na_dysku(k, "a.pdf")
    _deklaracja(k, "2026-01-01", "2026-03-31", plik, DATA)
    przed = _liczniki(k)

    pliki_okresu(k, OKRES)
    pliki_po_id(k, (plik,))

    assert _liczniki(k) == przed


def test_bajty_czytane_przez_zamiane_korzenia_z_configu(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    k.config.write_text(
        f'[[sciezki.zamiana]]\nz = "C:/Firma/20_BIEZACE"\nna = "{k.katalog_plikow}"\n',
        encoding="utf-8",
    )
    (k.katalog_plikow / "umowa.pdf").write_bytes(b"umowa")
    plik = _wiersz_pliku(k, "umowa.pdf", "C:/Firma/20_BIEZACE/umowa.pdf", hashlib.sha256(b"umowa").hexdigest())

    assert pliki_po_id(k, (plik,)) == (Plik(nazwa="umowa.pdf", typ_mime="application/pdf", tresc=b"umowa"),)
