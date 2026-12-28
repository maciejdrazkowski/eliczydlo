"""Faktura niezaksięgowana wg toru księgowego —  

`faktury niezaksiegowane` przestaje wypisywać poprawnie
zadekretowaną fakturę spółki jako brak, a `dokoncz-ksiegowanie` przestaje
dopisywać jej wpis KPiR (którego spółka w ogóle nie ma).

Kształt v2 (jedyny wykonalny — v1 czerwieniła strażnika architektury):
odpowiednik `uslugi.faktury.niezaksiegowane`/`dokoncz_ksiegowanie` dla
toru ksiąg mieszka w `uslugi.ksiegi_dokumenty`, NIE jako druga gałąź w
`uslugi/faktury.py`."""

from __future__ import annotations

import sqlite3

import pytest

from eliczydlo.bledy import FakturyError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import kontekst_testowy
from tests.test_uslugi_ksiegi_dokumenty import (
    _TERMIN,
    _wstaw_fakture_sprzedazy,
    jdg,
    spolka,
)


def _piec_faktur_2027(conn: sqlite3.Connection) -> list[int]:
    """Pięć faktur roku 2027: zwykła bez wpisu w księgach, jej korygowana, zaliczka (ZAL), korekta FK tej pierwszej
    i kolejna zwykła. Serię i korektę ustawia test wprost, bo sprawdza odczyt po id, a nie drogę wystawienia."""
    zwykla = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/1")
    korygowana = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/2", nabywca_nip="2222222222")
    zaliczka = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/3", nabywca_nip="3333333333")
    conn.execute("UPDATE faktura_sprzedazy SET seria = 'ZAL' WHERE id = ?", (zaliczka,))
    korekta = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/4", nabywca_nip="4444444444")
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', koryguje_fakture_id = ?, typ_korekty = 1 WHERE id = ?",
        (korygowana, korekta),
    )
    ostatnia = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/5", nabywca_nip="5555555555")
    conn.commit()
    return [zwykla, korygowana, zaliczka, korekta, ostatnia]


def _licznik_wywolan(monkeypatch: pytest.MonkeyPatch, modul: object, nazwa: str, wywolania: dict[str, int], klucz: str) -> None:
    """Podmienia `modul.nazwa` na wersję, która liczy wywołania i oddaje wynik prawdziwej funkcji."""
    prawdziwa = getattr(modul, nazwa)

    def liczona(*args: object, **kwargs: object) -> object:
        wywolania[klucz] += 1
        return prawdziwa(*args, **kwargs)

    monkeypatch.setattr(modul, nazwa, liczona)


def test_wiersz_z_brakami_jdg_rowna_sie_wierszowi_z_listy_i_czyta_jeden_wiersz(
    jdg: tuple[Konfiguracja, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Odczyt po id w KPiR daje ten sam wiersz co lista roku i nie czyta całej listy. Liczba 0 dla `faktury_roku`
    to dowód, że odczyt idzie po id; bez poprawki (lista z filtrem) wyszłoby 1. Brak id daje None."""
    cfg, conn = jdg
    ids = _piec_faktur_2027(conn)
    lista = {w.id: w for w in uslugi_faktury.wiersze_roku_z_brakami(cfg, conn, 2027)}
    assert set(lista) == set(ids)

    wywolania = {"lista": 0, "po_zatwierdzeniu": 0}
    _licznik_wywolan(monkeypatch, uslugi_faktury, "faktury_roku", wywolania, "lista")
    _licznik_wywolan(monkeypatch, uslugi_faktury, "_zostalo_po_zatwierdzeniu", wywolania, "po_zatwierdzeniu")
    for faktura_id in ids:
        wywolania["lista"] = wywolania["po_zatwierdzeniu"] = 0
        assert uslugi_faktury.wiersz_z_brakami(cfg, conn, faktura_id) == lista[faktura_id]
        assert wywolania == {"lista": 0, "po_zatwierdzeniu": 1}
    assert uslugi_faktury.wiersz_z_brakami(cfg, conn, 999_999) is None


def test_wiersz_z_brakami_w_ksiegach_rowna_sie_wierszowi_z_listy_i_czyta_jeden_wiersz(
    spolka: tuple[Konfiguracja, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spółka: odczyt po id daje ten sam wiersz co lista roku (w tym braki dekretu, forma zapłaty ZAL i brak
    ponowienia dla FK) i nie czyta listy roku. Bez poprawki lista z filtrem dałaby 1 wywołanie."""
    cfg, conn = spolka
    ids = _piec_faktur_2027(conn)
    lista = {w.id: w for w in ksiegi_dokumenty.wiersze_roku_z_brakami_w_ksiegach(cfg, conn, 2027)}
    assert set(lista) == set(ids)
    assert lista[ids[2]].forma_zaplaty_wymagana is True

    wywolania = {"lista": 0, "po_zatwierdzeniu": 0}
    _licznik_wywolan(monkeypatch, ksiegi_dokumenty, "faktury_roku", wywolania, "lista")
    _licznik_wywolan(monkeypatch, uslugi_faktury, "_zostalo_po_zatwierdzeniu", wywolania, "po_zatwierdzeniu")
    for faktura_id in ids:
        wywolania["lista"] = wywolania["po_zatwierdzeniu"] = 0
        assert ksiegi_dokumenty.wiersz_z_brakami_w_ksiegach(cfg, conn, faktura_id) == lista[faktura_id]
        assert wywolania == {"lista": 0, "po_zatwierdzeniu": 1}
    assert ksiegi_dokumenty.wiersz_z_brakami_w_ksiegach(cfg, conn, 999_999) is None


def test_faktura_zadekretowana_znika_z_toru_ksiag_a_zostaje_w_torze_kpir(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Test 1 z sekcji „Testy z dowodem mutacyjnym": jedna zadekretowana
    faktura sprzedaży spółki — obie asercje w jednym teście, bo to jest
    dokładnie ta różnica."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja FV/2027/1"),
        faktura_id=faktura_id,
        termin=_TERMIN,
    )
    # „Jedna zadekretowana faktura" znaczy
    # KOMPLETNIE zaksięgowaną — dekret i rejestr VAT razem, tak jak robi
    # to `wystaw_zadekretuj_i_zasil_rejestr` przy prawdziwym wystawieniu.
    # Sam dekret bez rejestru VAT to inny, osobno mierzony brak
    # (`brak_rejestru_vat`) — patrz test 2 (`dokoncz_dekretacje`).
    rv_model.zasilanie_sprzedaz(conn, faktura_id)

    # Tor ksiąg: faktura ma aktywny dekret I rejestr VAT — nie jest już brakiem.
    assert ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) == []

    # Tor KPiR: spółka nigdy nie pisze do `kpir_wpis`, więc z PUNKTU
    # WIDZENIA TEGO ZAPYTANIA faktura nadal wygląda na niedokończoną —
    # to jest właśnie stary, błędny odczyt, teraz izolowany do
    # funkcji, której nikt już po tej poprawce dla spółki nie woła.
    braki_kpir = uslugi_faktury.niezaksiegowane(cfg, conn)
    assert len(braki_kpir) == 1
    assert braki_kpir[0].faktura_id == faktura_id


def test_dokoncz_dekretacje_tworzy_dekret_nie_wpis_kpir(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Test 2 z sekcji „Testy z dowodem mutacyjnym": `dokoncz_dekretacje`
    na spółce tworzy wiersz w `dekret` i NIE tworzy wiersza w
    `kpir_wpis`.

    Dowód mutacyjny : podmiana wywołania na
    `uslugi.faktury.dokoncz_ksiegowanie` czerwieni WYŁĄCZNIE asercję o
    `kpir_wpis` — `dekret` zostaje pusty (bo `dokoncz_ksiegowanie` nie
    wie nic o dekretach), więc ta jedna asercja jest tą, o którą tu
    chodzi."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    # Wystawienie zapisuje GTU i TP zawsze ('' i 0: nie dotyczy); helper ich nie zapisuje,
    # a dokończenie bez nich odmawia (rejestr VAT nie przyjmie faktury bez oznaczeń).
    conn.execute("UPDATE faktura_sprzedazy SET gtu = '', tp = 0 WHERE id = ?", (faktura_id,))
    conn.commit()

    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == 0

    wynik = ksiegi_dokumenty.dokoncz_dekretacje(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy("dokończenie dekretacji FV/2027/1"),
        termin=_TERMIN,
    )

    assert wynik.dekret_id is not None
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == 0

    # Po dokończeniu faktura już nie jest niedokończona w torze ksiąg.
    assert ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) == []


def test_dokoncz_dekretacje_bez_braku_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Faktura bez niedokończonej dekretacji — odmowa
    `faktury.brak_niedokonczonej_dekretacji`,
    nie ciche „nic się nie stało"."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    with pytest.raises(FakturyError) as exc:
        ksiegi_dokumenty.dokoncz_dekretacje(
            cfg,
            conn,
            faktura_id + 1,
            kontekst=kontekst_testowy(),
            termin=_TERMIN,
        )
    assert exc.value.kod == "faktury.brak_niedokonczonej_dekretacji"
