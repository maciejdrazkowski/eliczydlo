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
from tests.test_rejestr_vat_model import _zloz_jpk_recznie
from tests.test_uslugi_ksiegi_dokumenty import (
    _TERMIN,
    _wstaw_fakture_sprzedazy,
    spolka,
)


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


def test_dokoncz_dekretacje_po_zlozonym_jpk_mowi_o_korekcie_ewidencji(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Spółka: faktura bez wiersza rejestru VAT, JPK za jej okres złożony. Dokończenie dekretacji zasila rejestr
    (wiersz i dekret powstają jak zwykle), a wynik niesie zdanie o korekcie ewidencji. Przed poprawką wynik nie ma
    pola `korekta_jpk`, a JPK za złożony okres nie jest sprawdzany."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    conn.execute("UPDATE faktura_sprzedazy SET gtu = '', tp = 0 WHERE id = ?", (faktura_id,))
    conn.commit()
    _zloz_jpk_recznie(conn, rv_model.okres_sprzedazy(conn, faktura_id))

    wynik = ksiegi_dokumenty.dokoncz_dekretacje(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy("dokonczenie dekretacji przy złożonym JPK"),
        termin=_TERMIN,
    )

    assert wynik.rejestr_vat_id is not None
    assert wynik.korekta_jpk is not None and "korekt" in wynik.korekta_jpk
