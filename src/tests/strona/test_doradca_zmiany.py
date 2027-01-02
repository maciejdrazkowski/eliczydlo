"""Ekran „Zmiany w prawie” na stronie i wynik operacji dla CLI. Wartości oczekiwane są z przykładów 7.1 do 7.5.

Lista zmian jest próbna i podstawiana atrapą `wczytaj_zmiany`, bo prawdziwy `zmiany.toml` zmienia się z wydaniem.
Katalogi kart i sposobów są atrapami, bo ich testują N15-3-3 i karty. Stan prawny i zegar idą z kontekstu testowego.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.moduly.doradca import sposoby, usluga_zmiany
from eliczydlo.moduly.doradca.dane_pomysly import KartaPomyslu
from eliczydlo.moduly.doradca.dane_zmiany import PokazZmianyPrawa, ZmianaPrawa, ZmianyPrawa
from eliczydlo.moduly.doradca.operacje_zmiany import OPERACJE
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.ekrany.doradca_zmiany import EKRAN
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Rama
from tests.atrapy.kontekst import kontekst_testowy
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
ADRES = "/doradca/zmiany"
DZIEN = date(2027, 1, 2)
SPRAWDZONO_DO = date(2026, 12, 27)
PODSTAWA = Podstawa(eli="DU/2026/1541", jednostka="art. 1 pkt 1 lit. a", cytat="Próbny cytat.")
ZDANIE_SPRAWDZENIA = "Zmiany w prawie sprawdzono do 27.12.2026. Późniejszych program nie zna."
DLA_CIT = (Gdy(opodatkowanie=(Opodatkowanie.CIT,)),)


class _Przepisy:
    # Próbny zbiór: stan prawny jest na dzień sprawdzenia, a terminów ta lista nie zna
    stan_prawny = date(2026, 12, 27)

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> object:
        raise Odmowa("przepisy.brak_terminu", "Nie znamy terminu.", "Uzupełnij przepis.")


def _firma(forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie) -> Firma:
    okres = OkresCech(
        Okno(od=date(2000, 1, 1), do=date(2100, 12, 31)),
        Cechy(forma, ksiega, opodatkowanie, StatusVat.CZYNNY),
    )
    return Firma(id="F1", nazwa="Firma próbna", okresy=(okres,))


JDG_SKALA = _firma(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA)
JDG_RYCZALT = _firma(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT)
SPOLKA_CIT = _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT)


def _zmiana(
    kod: str,
    od: date,
    *,
    dotyczy: tuple[Gdy, ...] = (),
    karty: tuple[str, ...] = (),
    sposoby_kody: tuple[str, ...] = (),
) -> ZmianaPrawa:
    return ZmianaPrawa(
        kod=kod,
        od=od,
        wedlug_roku_cit=False,
        zdanie=f"Zmiana {kod} próbna.",
        dotyczy=dotyczy,
        dotyczy_opis="Firmy próbne.",
        karty=karty,
        sposoby=sposoby_kody,
        wartosci=(),
        terminy=(),
        podstawy=(PODSTAWA,),
    )


def _ustaw(monkeypatch: pytest.MonkeyPatch, *zmiany: ZmianaPrawa) -> None:
    lista = ZmianyPrawa(sprawdzono_do=SPRAWDZONO_DO, zmiany=zmiany)
    monkeypatch.setattr(usluga_zmiany, "wczytaj_zmiany", lambda: lista)


@pytest.fixture(autouse=True)
def _bez_katalogow(monkeypatch: pytest.MonkeyPatch) -> None:
    # Karty i sposoby ma test każdej sprawy osobno, więc tutaj katalogi są puste
    monkeypatch.setattr(usluga_zmiany, "karty_firmy", lambda k, kody, dzien: ())
    monkeypatch.setattr(sposoby, "katalog", lambda: ())


def _k(firma: Firma) -> Kontekst:
    return cast(Kontekst, SimpleNamespace(przepisy=_Przepisy(), firma=firma, zegar=ZEGAR))


def _baza(katalog: Path) -> sqlite3.Connection:
    sciezka = katalog / "eliczydlo.sqlite"
    conn = sqlite3.connect(sciezka)
    conn.execute("CREATE TABLE tymczasowa(x)")
    conn.execute("DROP TABLE tymczasowa")
    conn.commit()
    conn.execute("VACUUM")
    conn.commit()
    return conn


class Strona:
    def __init__(self, klient: TestClient) -> None:
        self.klient = klient


@pytest.fixture
def zbuduj(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[Tryb, Firma | None], Strona]:
    def _zbuduj(tryb: Tryb, firma: Firma | None) -> Strona:
        conn = _baza(tmp_path)
        config = tmp_path / "config.toml"
        config.write_text('[firma]\nnazwa = "Firma testowa"\n', encoding="utf-8")
        k = replace(kontekst_testowy(conn), config=config, zegar=ZEGAR)
        if firma is not None:
            k = replace(k, firma=firma)

        @contextmanager
        def sesja_falszywa(sr: object, cfg: Path, wykonawca: object, *, tylko_odczyt: bool, **_: object) -> Iterator[Kontekst]:
            yield k

        monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", firma_id="1", csrf=CSRF))
        monkeypatch.setattr(
            operacje,
            "dostep",
            lambda request: SimpleNamespace(
                config=config, baza=tmp_path / "eliczydlo.sqlite", tylko_odczyt=tryb is Tryb.KOPIA, powod=""
            ),
        )
        monkeypatch.setattr(operacje, "firmy", lambda ust: ())
        monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
        monkeypatch.setattr(operacje, "sesja", sesja_falszywa)

        sr = Srodowisko(
            rejestr=REJESTR,
            zegar=ZEGAR,
            porty=lambda cfg: atrapy_portow(),
            nowe_id=lambda: ID,
            katalog_danych=tmp_path,
            baza=baza_firmy,
        )
        ust = UstawieniaStrony(
            tryb=tryb,
            rejestr=Path("podmioty.toml"),
            config=None,
            origin="http://127.0.0.1:43127",
            stan=None,
            zegar=ZEGAR,
        )
        app = FastAPI()
        app.state.ustawienia = ust
        app.state.ekrany = (EKRAN,)
        app.state.rejestr = REJESTR
        operacje.podlacz_operacje(app, ust, sr)
        return Strona(TestClient(app))

    return _zbuduj


def test_7_1_pusty_spis_pokazuje_date_sprawdzenia_i_nie_pisze_o_braku_zmian(
    monkeypatch: pytest.MonkeyPatch, zbuduj: Callable[[Tryb, Firma | None], Strona]
) -> None:
    _ustaw(monkeypatch)
    html = zbuduj(Tryb.LOKALNY, None).klient.get(ADRES).text
    assert ZDANIE_SPRAWDZENIA in html
    assert "Wkrótce" not in html
    assert "Już obowiązuje" not in html
    assert "nie zmieniło" not in html


def test_7_2_odsylacze_do_karty_i_sposobu_na_panelu(
    monkeypatch: pytest.MonkeyPatch, zbuduj: Callable[[Tryb, Firma | None], Strona]
) -> None:
    # Z06 dla spółki CIT: karta D09 jest w katalogu, sposób G056 też, a G999 nie ma w katalogu i nie dostaje odsyłacza
    _ustaw(monkeypatch, _zmiana("Z06", date(2027, 1, 1), dotyczy=DLA_CIT, karty=("D09",), sposoby_kody=("G056", "G999")))
    monkeypatch.setattr(
        usluga_zmiany,
        "karty_firmy",
        lambda k, kody, dzien: tuple(KartaPomyslu(kod=kod, nazwa="Próbna", tytul_karty="Próbna", adres=f"/doradca/karta?kod={kod}") for kod in kody),
    )
    monkeypatch.setattr(sposoby, "katalog", lambda: (SimpleNamespace(kod="G056"),))
    html = zbuduj(Tryb.LOKALNY, SPOLKA_CIT).klient.get(f"{ADRES}?zmiana=6").text
    assert 'href="/doradca/karta?kod=D09"' in html
    assert 'href="/doradca/pomysly?kod=G056"' in html
    assert "G999" not in html
    assert "/doradca/pomysl?kod=" not in html


def test_7_3_cli_daje_liste_date_sprawdzenia_i_zastrzezenie(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw(monkeypatch, _zmiana("Z01", date(2027, 1, 1)))
    operacja = next(o for o in OPERACJE if o.klucz == "doradca.zmiany_prawa")
    wynik = operacja.wykonaj(_k(JDG_SKALA), PokazZmianyPrawa(dzien=DZIEN))
    assert [w.od for w in wynik.wiersze] == ["Od 1.01.2027"]
    assert wynik.wiersze[0].zdanie == "Zmiana Z01 próbna."
    assert wynik.uwagi[0] == ZDANIE_SPRAWDZENIA
    assert wynik.uwagi[1].startswith("To nie jest porada podatkowa, prawna ani inwestycyjna.")
    assert wynik.uwagi[1].endswith("Decyzję podejmuje użytkownik.")


def test_7_4_zmiana_przyszla_i_obowiazujaca_w_dwoch_grupach(
    monkeypatch: pytest.MonkeyPatch, zbuduj: Callable[[Tryb, Firma | None], Strona]
) -> None:
    _ustaw(monkeypatch, _zmiana("Z01", date(2027, 2, 1)), _zmiana("Z02", date(2026, 12, 1)))
    html = zbuduj(Tryb.LOKALNY, None).klient.get(ADRES).text
    assert "Wkrótce" in html
    assert "Już obowiązuje" in html
    assert html.index("Wkrótce") < html.index("Już obowiązuje")


@pytest.mark.parametrize("firma", [JDG_SKALA, JDG_RYCZALT, SPOLKA_CIT], ids=["jdg-skala", "jdg-ryczalt", "spolka-cit"])
def test_7_5_kazda_forma_w_trybie_kopii_daje_200_i_pozycje_w_dziale_doradca(
    monkeypatch: pytest.MonkeyPatch, zbuduj: Callable[[Tryb, Firma | None], Strona], firma: Firma
) -> None:
    _ustaw(monkeypatch, _zmiana("Z01", date(2027, 1, 1)))
    odpowiedz = zbuduj(Tryb.KOPIA, firma).klient.get(ADRES)
    assert odpowiedz.status_code == 200
    assert "Zmiany w prawie" in odpowiedz.text
    assert EKRAN.menu is not None
    assert EKRAN.menu.grupa == "Doradca"
