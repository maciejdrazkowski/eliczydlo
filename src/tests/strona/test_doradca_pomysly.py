"""Ekran „Sprawdź pomysł”: przykłady 5.1 do 5.12 z opisu N15-3-10.

Usługa `doradca.usluga_pomysly` idzie atrapą z danymi fikcyjnymi, bo ekran nic nie liczy: sprawdza się to, co
ekran składa z wyniku usługi. Kody G082, G134 i G056 są tylko kluczami w danych atrapy. Przykłady 5.11 i 5.12
idą prawdziwą drogą, z pustym katalogiem sposobów, bo katalog z danymi wchodzi w kroku N15-3-4 do N15-3-9.
"""

from __future__ import annotations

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

from eliczydlo.moduly.doradca import sposoby, usluga_pomysly
from eliczydlo.moduly.doradca.dane_pomysly import (
    CzescPomyslu,
    KartaPomyslu,
    PokazPomysl,
    PokazPomysly,
    PozycjaPomyslu,
    SzczegolyPomyslu,
    WierszPomyslu,
    WynikPomyslow,
)
from eliczydlo.moduly.doradca.dane_sposoby import Zakladka
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.dzialy import nieznane_grupy
from eliczydlo.strona.ekrany import EKRANY, StanEkranu
from eliczydlo.strona.ekrany import doradca_pomysly as ekran
from eliczydlo.strona.ekrany.doradca_pomysly import DaneEkranuPomyslow
from eliczydlo.strona.menu import sprawdz_ekrany
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import RodzajCzynnosci, Rama, Ton
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import atrapy_portow

ID = "0123456789abcdef0123456789abcdef"
CSRF = "token-testowy"
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
STAN_PRAWNY = date(2026, 12, 27)
ADRES = "/doradca/pomysly"
ZASTRZEZENIE = "Decyzję podejmuje użytkownik."
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)


def _k() -> Kontekst:
    return cast(Kontekst, SimpleNamespace(zegar=ZEGAR, przepisy=SimpleNamespace(stan_prawny=STAN_PRAWNY)))


def _stan(parametry: dict[str, str], komunikat: object = None) -> StanEkranu:
    return cast(StanEkranu, SimpleNamespace(parametry=tuple(parametry.items()), komunikat=komunikat))


def _w(
    kod: str,
    *,
    zakladka: Zakladka = Zakladka.MOZNA,
    etykieta: str = "Działa",
    komunikat: str = "",
    dotyczy: str = "",
) -> WierszPomyslu:
    return WierszPomyslu(
        id=int(kod[1:]),
        kod=kod,
        nazwa=f"Pomysł {kod}",
        etykieta=etykieta,
        zdanie="Krótko.",
        komunikat=komunikat,
        dotyczy=dotyczy,
        zakladka=zakladka,
    )


def _wynik(
    wiersze: tuple[WierszPomyslu, ...] = (),
    *,
    uwazaj: int = 0,
    sprawdzono_od: date | None = STAN_PRAWNY,
) -> WynikPomyslow:
    mozna = sum(1 for w in wiersze if w.zakladka is Zakladka.MOZNA)
    return WynikPomyslow(
        wiersze=wiersze,
        ile_mozna=mozna,
        ile_uwazaj=uwazaj,
        ile_innych=0,
        zdanie="",
        sprawdzono_od=sprawdzono_od,
        forma_nieznana=False,
        zastrzezenie=ZASTRZEZENIE,
    )


def _szczegoly(
    kod: str = "G134",
    *,
    czesci: tuple[CzescPomyslu, ...] = (),
    karty: tuple[KartaPomyslu, ...] = (),
    sprawdzono: date = STAN_PRAWNY,
) -> SzczegolyPomyslu:
    return SzczegolyPomyslu(
        id=int(kod[1:]),
        kod=kod,
        nazwa=f"Pomysł {kod}",
        etykieta="Działa",
        zdanie="Krótko.",
        komunikat="",
        dotyczy="",
        czesci=czesci,
        przepisy=(),
        karty=karty,
        sprawdzono=sprawdzono,
        zastrzezenie=ZASTRZEZENIE,
    )


def _ustaw(
    monkeypatch: pytest.MonkeyPatch,
    wynik: WynikPomyslow,
    szczegoly: SzczegolyPomyslu | Odmowa | None = None,
) -> list[PokazPomysly]:
    # Zapisuje parametry, z którymi ekran wołał listę, żeby sprawdzić zakładkę i stronę
    wywolania: list[PokazPomysly] = []

    def lista(k: Kontekst, p: PokazPomysly) -> WynikPomyslow:
        wywolania.append(p)
        return wynik

    def pokaz(k: Kontekst, p: PokazPomysl) -> SzczegolyPomyslu:
        if isinstance(szczegoly, Odmowa):
            raise szczegoly
        assert szczegoly is not None
        return szczegoly

    monkeypatch.setattr(usluga_pomysly, "pomysly", lista)
    monkeypatch.setattr(usluga_pomysly, "pomysl", pokaz)
    return wywolania


def _dane(parametry: dict[str, str], komunikat: object = None) -> DaneEkranuPomyslow:
    return cast(DaneEkranuPomyslow, ekran.widok(_k(), _stan(parametry, komunikat)).dane)


def _html(dane: DaneEkranuPomyslow) -> str:
    return zbuduj_srodowisko(lambda: CSRF).get_template("ekrany/doradca_pomysly.html").render(rama=Rama(), e=dane)


def test_5_1_bez_parametrow_zakladka_mozna_i_obie_liczby(monkeypatch: pytest.MonkeyPatch) -> None:
    wiersze = tuple(_w(f"G{n:03d}") for n in range(1, 13))
    wywolania = _ustaw(monkeypatch, _wynik(wiersze, uwazaj=3))

    dane = _dane({})

    filtry = {f.etykieta: f for f in dane.tabela.filtry}
    assert filtry["Można"].aktywny
    assert not filtry["Uważaj"].aktywny
    assert (filtry["Można"].liczba, filtry["Uważaj"].liczba) == (12, 3)
    assert wywolania[-1].zakladka is Zakladka.MOZNA


def test_5_2_uwazaj_z_ocena_slowem_i_bez_przycisku_dzialania(monkeypatch: pytest.MonkeyPatch) -> None:
    uwaga = _w("G082", zakladka=Zakladka.UWAZAJ, etykieta="Już nie działa", komunikat="Przepis uchylony.")
    _ustaw(monkeypatch, _wynik((uwaga,), uwazaj=1), _szczegoly("G082", karty=()))

    dane = _dane({"zakladka": "uwazaj", "kod": "G082"})
    html = _html(dane)

    wiersz = dane.tabela.wiersze[0]
    assert wiersz.komorki[1].tekst == "Już nie działa"
    assert wiersz.komorki[1].ton is Ton.UWAGA
    assert "Już nie działa" in html
    assert dane.wybrany is not None
    assert all(c.rodzaj is RodzajCzynnosci.ODSYLACZ for c in dane.wybrany.karty)
    assert ZASTRZEZENIE in html


def test_5_3_otwarty_sposob_pokazuje_zrodlo_pod_teza_w_przeciw(monkeypatch: pytest.MonkeyPatch) -> None:
    przeciw = CzescPomyslu(tytul="Przeciw", pozycje=(PozycjaPomyslu(tekst="Organ uznał inaczej.", zrodlo="II FSK 1451/23"),))
    _ustaw(monkeypatch, _wynik((_w("G134"),)), _szczegoly("G134", czesci=(przeciw,)))

    dane = _dane({"kod": "G134"})
    html = _html(dane)

    assert dane.wybrany is not None
    assert dane.wybrany.czesci[0].tytul == "Przeciw"
    assert dane.wybrany.czesci[0].pozycje[0].etykieta == "Organ uznał inaczej."
    assert dane.wybrany.czesci[0].pozycje[0].wartosc == "II FSK 1451/23"
    assert html.index("<h3>Przeciw</h3>") < html.index("II FSK 1451/23")


def test_5_4_pusta_czesc_nie_ma_naglowka(monkeypatch: pytest.MonkeyPatch) -> None:
    kroki = CzescPomyslu(tytul="Kroki", pozycje=(PozycjaPomyslu(tekst="Złóż wniosek.", zrodlo=""),))
    _ustaw(monkeypatch, _wynik((_w("G134"),)), _szczegoly("G134", czesci=(kroki,)))

    dane = _dane({"kod": "G134"})
    html = _html(dane)

    assert dane.wybrany is not None
    assert [c.tytul for c in dane.wybrany.czesci] == ["Kroki"]
    assert "<h3>Kroki</h3>" in html
    for naglowek in ("Dlaczego", "Za", "Przeciw"):
        assert f"<h3>{naglowek}</h3>" not in html


def test_5_5_sto_wierszy_bez_odsylacza_a_sto_jeden_z_odsylaczem(monkeypatch: pytest.MonkeyPatch) -> None:
    sto = tuple(_w(f"G{n:03d}") for n in range(1, 101))
    _ustaw(monkeypatch, _wynik(sto))
    assert _dane({}).tabela.nastepne == ""

    sto_jeden = sto + (_w("G101"),)
    _ustaw(monkeypatch, _wynik(sto_jeden))
    dane = _dane({})
    assert len(dane.tabela.wiersze) == 100
    assert "od=100" in dane.tabela.nastepne

    druga = _dane({"od": "100"})
    assert [w.id for w in druga.tabela.wiersze] == ["G101"]
    assert druga.tabela.nastepne == ""


def test_5_6_pokaz_wszystkie_dodaje_dotyczy_przy_wierszu(monkeypatch: pytest.MonkeyPatch) -> None:
    wiersz = _w("G134", dotyczy="spółki z o.o.")
    _ustaw(monkeypatch, _wynik((wiersz,)))

    bez = _dane({})
    assert bez.wszystkie.etykieta == "Pokaż wszystkie"
    assert "Dotyczy" not in bez.tabela.wiersze[0].komorki[0].podtekst

    z = _dane({"wszystkie": "1"})
    assert z.wszystkie.etykieta == "Pokaż tylko dla mojej firmy"
    assert z.tabela.wiersze[0].komorki[0].podtekst == "Krótko. Dotyczy: spółki z o.o."
    assert "Dotyczy: spółki z o.o." in _html(z)


def test_5_7_nieznany_kod_daje_odmowe_nad_lista(monkeypatch: pytest.MonkeyPatch) -> None:
    odmowa = Odmowa(
        "doradca.pomysl_nieznany",
        "Nie ma pomysłu o tym kodzie.",
        "Znajdź go na liście „Sprawdź pomysł”.",
        pole="kod",
    )
    _ustaw(monkeypatch, _wynik((_w("G134"),)), odmowa)

    dane = _dane({"kod": "G999"})

    assert dane.komunikat is not None
    assert dane.komunikat.ton is Ton.BLAD
    assert dane.komunikat.co_sie_stalo == "Nie ma pomysłu o tym kodzie."
    assert dane.wybrany is None
    assert [w.id for w in dane.tabela.wiersze] == ["G134"]


def test_5_8_odsylacz_do_karty_tylko_dla_karty_z_katalogu(monkeypatch: pytest.MonkeyPatch) -> None:
    karta = KartaPomyslu(kod="D09", nazwa="Karta D09", tytul_karty="Karta D09 tytuł", adres="/doradca/karta?kod=D09")
    _ustaw(monkeypatch, _wynik((_w("G056"),)), _szczegoly("G056", karty=(karta,)))

    dane = _dane({"kod": "G056"})
    assert dane.wybrany is not None
    assert [c.adres for c in dane.wybrany.karty] == ["/doradca/karta?kod=D09"]
    assert 'href="/doradca/karta?kod=D09"' in _html(dane)

    _ustaw(monkeypatch, _wynik((_w("G056"),)), _szczegoly("G056", karty=()))
    bez_karty = _dane({"kod": "G056"}).wybrany
    assert bez_karty is not None
    assert bez_karty.karty == ()


def test_5_9_stopka_z_otwartego_sposobu_albo_najstarszej_widocznej(monkeypatch: pytest.MonkeyPatch) -> None:
    widoczne = (_w("G001"), _w("G002"))
    _ustaw(monkeypatch, _wynik(widoczne, sprawdzono_od=date(2026, 12, 27)))
    assert _dane({}).stopka == "Przepisy sprawdzono 27.12.2026."

    _ustaw(monkeypatch, _wynik(widoczne, sprawdzono_od=date(2026, 12, 27)), _szczegoly("G134", sprawdzono=date(2027, 1, 3)))
    dane = _dane({"kod": "G134"})
    assert dane.stopka == "Przepisy sprawdzono 3.01.2027."


def test_5_10_bez_javascriptu_w_trybie_kopii_daje_200(
    zbuduj: Callable[[Tryb, Firma], Strona], monkeypatch: pytest.MonkeyPatch
) -> None:
    odpowiedz = zbuduj(Tryb.KOPIA, _firma(JDG)).klient.get(ADRES)

    assert odpowiedz.status_code == 200
    assert "Sprawdź pomysł" in odpowiedz.text


@pytest.mark.parametrize(
    "cechy",
    [
        replace(bazowe, vat=vat)
        for bazowe in (
            JDG,
            replace(JDG, opodatkowanie=Opodatkowanie.LINIOWY),
            replace(JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT),
            replace(JDG, forma=Forma.SPOLKA_CYWILNA),
            replace(JDG, forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT),
            replace(
                JDG,
                forma=Forma.SPOLKA_ZOO,
                ksiega=Ksiega.KSIEGI_RACHUNKOWE,
                opodatkowanie=Opodatkowanie.CIT_ESTONSKI,
            ),
        )
        for vat in (StatusVat.CZYNNY, StatusVat.ZWOLNIONY)
    ],
    ids=[f"{n}" for n in range(12)],
)
def test_5_11_kazda_forma_i_status_vat_daje_200(
    zbuduj: Callable[[Tryb, Firma], Strona], monkeypatch: pytest.MonkeyPatch, cechy: Cechy
) -> None:
    odpowiedz = zbuduj(Tryb.LOKALNY, _firma(cechy)).klient.get(ADRES)

    assert odpowiedz.status_code == 200


def test_5_12_pozycja_w_dziale_doradca_bez_nieznanych_grup() -> None:
    assert ekran.EKRAN in EKRANY
    assert ekran.EKRAN.menu is not None
    assert ekran.EKRAN.menu.grupa == "Doradca"
    assert nieznane_grupy(REJESTR, EKRANY) == ()
    assert sprawdz_ekrany(REJESTR, EKRANY) == ()


def _firma(cechy: Cechy) -> Firma:
    okres = OkresCech(okno=Okno(date(2024, 1, 10), None), cechy=cechy)
    return Firma(id="F1", nazwa="Firma próbna", okresy=(okres,))


class Strona:
    def __init__(self, klient: TestClient) -> None:
        self.klient = klient


@pytest.fixture
def zbuduj(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[Tryb, Firma], Strona]:
    # Katalog sposobów jest pusty, bo dane wchodzą w N15-3-4 do N15-3-9; ekran dostaje pustą listę i działa
    monkeypatch.setattr(sposoby, "katalog", lambda: ())

    def _zbuduj(tryb: Tryb, firma: Firma) -> Strona:
        conn = baza_testowa(tmp_path / "eliczydlo.sqlite")
        config = tmp_path / "config.toml"
        config.write_text('[firma]\nnazwa = "Firma testowa"\n', encoding="utf-8")
        k = replace(kontekst_testowy(conn), config=config, zegar=ZEGAR, firma=firma)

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
        app.state.ekrany = (ekran.EKRAN,)
        app.state.rejestr = REJESTR
        operacje.podlacz_operacje(app, ust, sr)
        return Strona(TestClient(app))

    return _zbuduj
