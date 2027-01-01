"""Tabela, zestawienie i zgody: przykłady z opisu FH-03a sprawdzone na wyrenderowanym HTML.

Nie sprawdzają się tu przykłady, które zależą od przeglądarki: liczba widocznych wierszy przy
1280 × 860, przewijanie zestawienia bez przesuwania strony, szybkie zmiany zgody i kolejność
odpowiedzi. Opisano je w raporcie.
"""

from __future__ import annotations

import re

from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Czynnosc,
    Filtr,
    Grupa,
    Komorka,
    Kolumna,
    Pusto,
    Rama,
    RodzajCzynnosci,
    RodzajKolumny,
    Szukanie,
    Tabela,
    Wiersz,
    Zestawienie,
    Zgoda,
    ZgodyTabeli,
)

KOLUMNY = (
    Kolumna(klucz="nazwa", naglowek="Nazwa"),
    Kolumna(klucz="kwota", naglowek="Kwota", rodzaj=RodzajKolumny.KWOTA),
)

ZGODY = ZgodyTabeli(
    id="zgody-1",
    przyjmij=Czynnosc(
        etykieta="Przyjmij zgody",
        adres="/zgody",
        rodzaj=RodzajCzynnosci.ZAPIS,
        id_polecenia="7",
        formularz="zgody-1",
    ),
)


def _makro(nazwa: str, argumenty: str, **kontekst: object) -> str:
    szablon = (
        '{% from "skladniki.html" import '
        + nazwa
        + " with context %}{{ "
        + nazwa
        + "("
        + argumenty
        + ") }}"
    )
    env = zbuduj_srodowisko(lambda: "token-testowy")
    return env.from_string(szablon).render(rama=Rama(), **kontekst)


def _wiersz(nr: int, grupa: str = "") -> Wiersz:
    return Wiersz(
        id=str(nr),
        adres=f"/faktura/{nr}",
        komorki=(Komorka(tekst=f"Faktura {nr}"), Komorka(tekst="1 000,00 zł")),
        grupa=grupa,
    )


def _tabela(
    *,
    wiersze: tuple[Wiersz, ...] = (_wiersz(1),),
    grupy: tuple[Grupa, ...] = (),
    filtry: tuple[Filtr, ...] = (),
    szukanie: Szukanie | None = None,
    zgody: ZgodyTabeli | None = None,
    nastepne: str = "",
) -> Tabela:
    return Tabela(
        id="faktury",
        podpis="Faktury",
        kolumny=KOLUMNY,
        wiersze=wiersze,
        pusto=Pusto(zdanie="Brak faktur w tym miesiącu."),
        grupy=grupy,
        filtry=filtry,
        szukanie=szukanie,
        zgody=zgody,
        nastepne=nastepne,
    )


def _znacznik(html: str, pattern: str) -> str:
    dopasowanie = re.search(pattern, html)
    assert dopasowanie is not None
    return dopasowanie.group(0)


def test_grupa_pokazuje_liczbe_z_widoku_a_lista_ma_sto_wierszy_i_odsylacz() -> None:
    # Widok przycina listę do stu wierszy, a liczba grupy to cały stan: 150. Makro nie liczy wierszy.
    wiersze = tuple(_wiersz(nr, "niezaplacone") for nr in range(100))
    html = _makro(
        "tabela",
        "t",
        t=_tabela(
            wiersze=wiersze,
            grupy=(Grupa(klucz="niezaplacone", nazwa="Niezapłacone", liczba=150),),
            nastepne="/faktury?strona=2",
        ),
    )
    assert html.count("<tr") == 101
    assert '<span class="liczba">150</span>' in html
    assert 'href="/faktury?strona=2"' in html


def test_filtr_i_tekst_wyszukiwania_ida_razem_w_adresie() -> None:
    # Formularz szukania jest GET i niesie filtr jako ukryte pole, a tekst jako szukaj
    html = _makro(
        "tabela",
        "t",
        t=_tabela(
            filtry=(
                Filtr(
                    etykieta="Niezapłacone",
                    liczba=3,
                    adres="/faktury?filtr=niezaplacone&szukaj=test",
                    aktywny=True,
                ),
            ),
            szukanie=Szukanie(
                adres="/faktury",
                etykieta="Co się stało?",
                wartosc="test",
                pola=(("filtr", "niezaplacone"),),
            ),
        ),
    )
    assert 'method="get"' in html
    assert '<input type="hidden" name="filtr" value="niezaplacone">' in html
    assert 'name="szukaj" value="test"' in html
    assert 'href="/faktury?filtr=niezaplacone&amp;szukaj=test"' in html


def test_nazwa_ze_znacznikiem_script_wychodzi_jako_encje() -> None:
    wiersz = Wiersz(
        id="1",
        adres="",
        komorki=(Komorka(tekst="<script>alert(1)</script>"), Komorka(tekst="0,00 zł")),
    )
    html = _makro("tabela", "t", t=_tabela(wiersze=(wiersz,)))
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>" not in html


def test_zaznaczony_wiersz_daje_zgode_id_i_kod_bez_javascriptu() -> None:
    zaznaczony = Wiersz(
        id="12",
        adres="",
        komorki=(Komorka(tekst="Papier"), Komorka(tekst="57,00 zł")),
        zgoda=Zgoda.ZAZNACZONA,
        kod="A1",
    )
    pusty = Wiersz(
        id="13",
        adres="",
        komorki=(Komorka(tekst="Toner"), Komorka(tekst="12,00 zł")),
        zgoda=Zgoda.PUSTA,
        kod="B2",
    )
    html = _makro("tabela", "t", t=_tabela(wiersze=(zaznaczony, pusty), zgody=ZGODY))
    assert 'name="zgoda" value="12:A1" form="zgody-1" checked' in html
    pole_pustego = _znacznik(html, r"<input[^>]*value=\"13:B2\"[^>]*>")
    assert 'form="zgody-1"' in pole_pustego
    assert " checked" not in pole_pustego
    assert '<form id="zgody-1" class="zgody" method="post" action="/zgody">' in html
    assert '<input type="hidden" name="id_polecenia" value="7">' in html
    assert "hx-" not in html


def test_przycisk_paska_wysyla_formularz_zgod_przez_id() -> None:
    szablon = (
        '{% from "skladniki.html" import tabela, czynnosci with context %}'
        "{{ tabela(t) }}{{ czynnosci((z.przyjmij,)) }}"
    )
    wiersz = Wiersz(
        id="12",
        adres="",
        komorki=(Komorka(tekst="Papier"), Komorka(tekst="57,00 zł")),
        zgoda=Zgoda.ZAZNACZONA,
        kod="A1",
    )
    env = zbuduj_srodowisko(lambda: "token-testowy")
    html = env.from_string(szablon).render(
        rama=Rama(), t=_tabela(wiersze=(wiersz,), zgody=ZGODY), z=ZGODY
    )
    assert 'form="zgody-1">Przyjmij zgody</button>' in html
    assert 'method="post" action="/zgody"' in html


def test_pusta_lista_daje_stan_pusty_bez_tabeli() -> None:
    html = _makro("tabela", "t", t=_tabela(wiersze=()))
    assert "Brak faktur w tym miesiącu." in html
    assert "<table" not in html


def test_zgoda_z_przelicz_ma_hx_sync_zastepujacy_oczekujace_zmiany() -> None:
    zgody = ZgodyTabeli(id="zgody-1", przyjmij=ZGODY.przyjmij, przelicz="/przelicz")
    wiersz = Wiersz(
        id="12",
        adres="",
        komorki=(Komorka(tekst="Papier"), Komorka(tekst="57,00 zł")),
        zgoda=Zgoda.PUSTA,
        kod="A1",
    )
    html = _makro("tabela", "t", t=_tabela(wiersze=(wiersz,), zgody=zgody))
    pole = _znacznik(html, r'<input[^>]*value="12:A1"[^>]*>')
    assert 'hx-post="/przelicz"' in pole
    assert 'hx-sync="#zgody-1:replace"' in pole


def test_siedemnascie_kolumn_zostaje_w_przewijanym_obszarze() -> None:
    kolumny = tuple(Kolumna(klucz=f"kol{nr}", naglowek=f"Kolumna {nr}") for nr in range(17))
    wiersz = Wiersz(
        id="1",
        adres="",
        komorki=tuple(Komorka(tekst=str(nr)) for nr in range(17)),
    )
    zestawienie = Zestawienie(
        id="zestawienie",
        podpis="Zestawienie roczne",
        kolumny=kolumny,
        wiersze=(wiersz,),
        pusto=Pusto(zdanie="Brak danych."),
    )
    html = _makro("zestawienie", "z", z=zestawienie)
    assert html.count('<th scope="col"') == 17
    assert '<div class="przewijanie"' in html
