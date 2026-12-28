"""Ekrany `skrzynka` i `historia`: widok równa się
wynikowi `polecenia.pobierz_skrzynke_pracy` / `pobierz_strone_historii`,
oba tory księgowe, odczyt nie zostawia wpisu w dzienniku.
"""

from __future__ import annotations

import ast
import re
from datetime import UTC, date, datetime

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi.historia import (
    FiltrHistorii,
    opis_danych,
    opis_encji,
    opis_operacji,
    opis_zrodla,
)
from eliczydlo.uslugi.skrzynka import KATEGORIE
from eliczydlo.web import ekrany_gui
from eliczydlo.web.trasy import skrzynka as trasa_skrzynki
from tests.conftest import kontekst_testowy
from tests.test_architektura import PACKAGE_ROOT, _parsuj
from tests.web import dane_testowe
from tests.web.narzedzia_html import tabele, tekst_widoczny

TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])

#: Dzień i chwila, na które liczy skrzynka w tym module. Przypięte, żeby wynik
#: nie zależał od dnia biegu: pozycje kalendarza publikacji zależą od daty.
_DZIS = date(2026, 12, 7)
_TERAZ = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _staly_zegar_skrzynki(monkeypatch):
    monkeypatch.setattr(uslugi_skrzynka, "_dzis", lambda: _DZIS)
    monkeypatch.setattr(uslugi_skrzynka, "_teraz", lambda: _TERAZ)


def _zwin(napis: str) -> str:
    return " ".join(napis.split())


def _liczba_wpisow(baza, sql="SELECT count(*) FROM dziennik_zdarzen") -> int:
    return int(baza.execute(sql).fetchone()[0])


# --- skrzynka -----------------------------------------------------------------


@TORY
def test_skrzynka_rowna_sie_adapterowi(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    if forma_prawna == "jdg":
        dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    dane = polecenia.pobierz_skrzynke_pracy(ustawienia.cfg, baza_ksiegowa, "", kontekst=kontekst_testowy())
    assert dane.pozycje, "piaskownica ma mieć co pokazać"

    odp = klient.get(f"/skrzynka?okres={dane.okres}")

    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert f"Skrzynka pracy — {dane.okres}" in tekst
    for nazwa, ile in dane.liczniki:
        assert f"{nazwa} ({ile})" in tekst
    for p in dane.pozycje:
        assert _zwin(p.tytul) in tekst
        assert _zwin(p.zdanie) in tekst
        assert (p.termin_tekst or "—") in tekst
        if p.naprawa:
            assert _zwin(p.naprawa) in tekst
    assert f"{uslugi_skrzynka.liczba_pozycji_czeka(len(dane.pozycje))} na decyzję." in tekst


@TORY
def test_skrzynka_filtr_kategorii_i_okresu(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    dane = polecenia.pobierz_skrzynke_pracy(ustawienia.cfg, baza_ksiegowa, "2026-09", kontekst=kontekst_testowy())
    odp = klient.get("/skrzynka?okres=2026-09")
    assert f"Skrzynka pracy — {dane.okres}" in tekst_widoczny(odp.text)
    for kategoria in KATEGORIE:
        oczekiwane = [p for p in dane.pozycje if p.kategoria == kategoria]
        tekst = tekst_widoczny(klient.get(f"/skrzynka?okres=2026-09&kategoria={kategoria}").text)
        for p in dane.pozycje:
            assert (_zwin(p.tytul) in tekst) is (p in oczekiwane), (kategoria, p.tytul)


def test_skrzynka_zle_parametry_to_400(klient, csrf_sesji):
    assert klient.get("/skrzynka?okres=wrzesien").status_code == 400
    assert klient.get("/skrzynka?okres=2026-13").status_code == 400
    assert klient.get("/skrzynka?kategoria=Wymyslona").status_code == 400


@TORY
def test_skrzynka_wybor_miesiaca_to_zakladki_bez_pola_i_przycisku_pokaz(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    odp = klient.get("/skrzynka?okres=2026-09&kategoria=Wszystkie")
    assert odp.status_code == 200
    html = odp.text
    # Pole `okres_vat` w formularzu zapłaty z rachunku VAT to okres deklaracji, a nie wybór miesiąca Skrzynki.
    assert "Pokaż" not in html and 'name="okres"' not in html
    # Zakładki to zwykłe odsyłacze (działają bez JS), zaznaczony jest wrzesień, a kategoria zostaje w zapytaniu.
    assert 'title="wrzesień 2026" aria-label="wrzesień 2026" aria-current="page"' in html
    assert 'href="/skrzynka?okres=2026-03&amp;kategoria=Wszystkie"' in html
    assert 'href="/skrzynka?okres=2027-09&amp;kategoria=Wszystkie"' in html
    odp = klient.get("/skrzynka?okres=2026-03&kategoria=Wszystkie")
    assert 'title="marzec 2026" aria-label="marzec 2026" aria-current="page"' in odp.text
    # Wybrana kategoria jest niesiona przez odsyłacze miesięcy.
    kategoria = KATEGORIE[0]
    html = klient.get(f"/skrzynka?okres=2026-09&kategoria={kategoria}").text
    assert f'href="/skrzynka?okres=2026-03&amp;kategoria={kategoria}"' in html


def test_skrzynka_bez_okresu_pokazuje_zakladki_okresu_domyslnego(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    dane = polecenia.pobierz_skrzynke_pracy(ustawienia.cfg, baza_ksiegowa, "", kontekst=kontekst_testowy())
    html = klient.get("/skrzynka").text
    assert f'<strong>{dane.okres[:4]}</strong>' in html
    assert f'href="/skrzynka?okres={dane.okres}&amp;kategoria=Wszystkie"' in html


def test_skrzynka_link_do_ekranu_tylko_gdy_ekran_jest_na_stronie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Pozycje z celem „Faktury …”/„Historia” dostają link, a cel, którego
    ekran jeszcze nie istnieje, zostaje bez
    przycisku — z poleceniem „czym to zdjąć”."""
    dane = polecenia.pobierz_skrzynke_pracy(ustawienia.cfg, baza_ksiegowa, "", kontekst=kontekst_testowy())
    html = klient.get("/skrzynka").text
    cele = {p.cel_nawigacji for p in dane.pozycje if p.cel_nawigacji}
    if "Centrum systemu" in cele:
        assert re.search(r'href="/centrum/diagnostyka\?[^"]*okres=[0-9]{4}-[0-9]{2}"', html)
    if "Zamknięcia" in cele:
        assert "Przejdź do ekranu: Zamknięcia" not in html


def test_cele_skrzynki_zgadzaja_sie_z_oknem():
    """Słownik celów strony jest lustrem `okno_glowne._CELE_SKRZYNKI` i
    jego nadpisania dla ksiąg handlowych."""
    drzewo = _parsuj(PACKAGE_ROOT / "gui" / "okno_glowne.py")
    slowniki: dict[str, dict[str, str | None]] = {}
    for wezel in drzewo.body:
        if isinstance(wezel, ast.AnnAssign) and isinstance(wezel.target, ast.Name):
            if wezel.target.id in {"_CELE_SKRZYNKI", "_CELE_SKRZYNKI_KSIEGI_HANDLOWE", "_CELE_SKRZYNKI_SPOLKA_CYWILNA"}:
                slowniki[wezel.target.id] = ast.literal_eval(wezel.value)  # type: ignore[arg-type]
    nawigacja_na_klucz = {e.klucz_nawigacji: e.klucz for e in ekrany_gui.EKRANY}

    def przetlumacz(slownik: dict[str, str | None]) -> dict[str, str | None]:
        return {k: (None if v is None else nawigacja_na_klucz[v]) for k, v in slownik.items()}

    assert przetlumacz(slowniki["_CELE_SKRZYNKI"]) == trasa_skrzynki.CELE_SKRZYNKI
    assert przetlumacz(slowniki["_CELE_SKRZYNKI_KSIEGI_HANDLOWE"]) == trasa_skrzynki.CELE_SKRZYNKI_KSIEGI_HANDLOWE
    assert przetlumacz(slowniki["_CELE_SKRZYNKI_SPOLKA_CYWILNA"]) == trasa_skrzynki.CELE_SKRZYNKI_SPOLKA_CYWILNA


def test_odczyt_skrzynki_i_historii_nie_zostawia_wpisu_w_dzienniku(klient, csrf_sesji, baza_ksiegowa):
    przed = _liczba_wpisow(baza_ksiegowa)
    for adres in ("/skrzynka", "/historia", "/", "/faktury-sprzedaz", "/faktury-zakup", "/centrum/diagnostyka?uruchom=1"):
        assert klient.get(adres).status_code == 200, adres
    assert _liczba_wpisow(baza_ksiegowa) == przed


# --- historia -----------------------------------------------------------------


def _wstaw_nieudana(baza, command_id: str | None = None) -> None:
    baza.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja, encja_id, dane_przed, dane_po, source, reason, command_id) "
        "VALUES ('kpir.zaksieguj.nieudana', 'kpir_wpis', NULL, '{\"a\": 1}', '{\"blad\": \"zly NIP\"}', 'web', 'test nieudanej', ?)",
        (command_id,),
    )
    baza.commit()


@TORY
def test_historia_rowna_sie_adapterowi(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    dane_testowe.zasiej_faktury_zakupu(baza_ksiegowa)
    if forma_prawna == "jdg":
        dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    _wstaw_nieudana(baza_ksiegowa)
    strona = polecenia.pobierz_strone_historii(
        ustawienia.cfg, baza_ksiegowa, FiltrHistorii(), 1, kontekst=kontekst_testowy()
    )
    assert strona.wpisy and any(not w.udana for w in strona.wpisy)

    odp = klient.get("/historia")

    assert odp.status_code == 200
    (tabela,) = tabele(odp.text)
    oczekiwane = [
        [
            w.data_tekst or w.ts,
            opis_operacji(w.operacja),
            opis_encji(w.encja),
            "Udana" if w.udana else "NIEUDANA",
            opis_zrodla(w.zrodlo) if w.zrodlo else "—",
        ]
        for w in strona.wpisy
    ]
    assert tabela[0] == ["Data", "Operacja", "Encja", "Status", "Źródło"]
    assert tabela[1:] == oczekiwane
    assert f"{strona.zakres_tekst} zdarzeń." in tekst_widoczny(odp.text)


def test_historia_filtry_rownaja_sie_adapterowi(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wstaw_nieudana(baza_ksiegowa)
    k = kontekst_testowy()
    for adres, filtr in (
        ("/historia?status=nieudane", FiltrHistorii(status="nieudane")),
        ("/historia?status=udane", FiltrHistorii(status="udane")),
        ("/historia?operacja=kpir.zaksieguj.nieudana", FiltrHistorii(operacja="kpir.zaksieguj.nieudana")),
        ("/historia?zrodlo=web", FiltrHistorii(zrodlo="web")),
    ):
        strona = polecenia.pobierz_strone_historii(ustawienia.cfg, baza_ksiegowa, filtr, 1, kontekst=k)
        odp = klient.get(adres)
        assert odp.status_code == 200, adres
        tabela = tabele(odp.text)
        wiersze = tabela[0][1:] if tabela else []
        assert [w[1] for w in wiersze] == [opis_operacji(w.operacja) for w in strona.wpisy], adres


def test_historia_filtr_bez_wynikow_mowi_ze_dziennik_nie_jest_pusty(klient, csrf_sesji, baza_ksiegowa):
    _wstaw_nieudana(baza_ksiegowa)
    odp = klient.get("/historia?operacja=nie.ma.takiej")
    assert "Dziennik NIE jest pusty" in tekst_widoczny(odp.text)
    assert not tabele(odp.text)


def test_historia_stronicowanie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    for i in range(60):
        baza_ksiegowa.execute(
            "INSERT INTO dziennik_zdarzen (operacja, encja, source) VALUES (?, 'test', 'web')", (f"test.operacja.{i:02d}",)
        )
    baza_ksiegowa.commit()
    k = kontekst_testowy()
    pierwsza = polecenia.pobierz_strone_historii(ustawienia.cfg, baza_ksiegowa, FiltrHistorii(), 1, kontekst=k)
    druga = polecenia.pobierz_strone_historii(ustawienia.cfg, baza_ksiegowa, FiltrHistorii(), 2, kontekst=k)
    assert pierwsza.liczba_stron >= 3
    html1 = klient.get("/historia").text
    html2 = klient.get("/historia?strona=2").text
    assert "Następna" in html1 and "Poprzednia" not in html1
    assert "Poprzednia" in html2 and "Następna" in html2
    assert [w[1] for w in tabele(html1)[0][1:]] == [opis_operacji(w.operacja) for w in pierwsza.wpisy]
    assert [w[1] for w in tabele(html2)[0][1:]] == [opis_operacji(w.operacja) for w in druga.wpisy]
    assert klient.get("/historia?strona=0").status_code == 400
    assert klient.get("/historia?strona=x").status_code == 400
    assert klient.get("/historia?status=wszystko").status_code == 400


def test_historia_szczegoly_wpisu_rownaja_sie_adapterowi(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _wstaw_nieudana(baza_ksiegowa, command_id="cmd-test-nieudanej")
    k = kontekst_testowy()
    strona = polecenia.pobierz_strone_historii(
        ustawienia.cfg, baza_ksiegowa, FiltrHistorii(operacja="kpir.zaksieguj.nieudana"), 1, kontekst=k
    )
    (wpis,) = strona.wpisy
    sam = polecenia.pobierz_wpis_historii(ustawienia.cfg, baza_ksiegowa, wpis.id, kontekst=k)
    assert sam is not None

    odp = klient.get(f"/historia/{wpis.id}")

    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert f"{opis_operacji(sam.operacja)} — {opis_encji(sam.encja)}" in tekst and "NIEUDANA" in tekst
    assert sam.powod == "test nieudanej"
    assert sam.command_id == "cmd-test-nieudanej"
    assert sam.powod in tekst
    assert sam.command_id in tekst
    assert _zwin(opis_danych(sam.dane_przed)) in _zwin(tekst)
    assert _zwin(opis_danych(sam.dane_po)) in _zwin(tekst)
    assert klient.get("/historia/999999").status_code == 404
    assert klient.get("/historia/abc").status_code == 422


def test_historia_nazwy_polskie_filtr_na_surowej_wartosci_i_nieznana_zostaje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Strona pokazuje te same napisy co okno: znana operacja i encja po polsku, nieznana surowa, i nie znika.
    Filtr niesie surową wartość z adresu, a pozycje listy są posortowane po napisie z „Wszystkie” na początku."""
    baza_ksiegowa.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja, source) VALUES ('zamkniecie_miesiaca', 'zamkniecie_miesiaca', 'web')"
    )
    baza_ksiegowa.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja, source) VALUES ('nieznana.operacja.xyz', 'nieznana_encja', 'web')"
    )
    baza_ksiegowa.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja, source) VALUES ('generacja_jpk_v7m', 'jpk_v7m', 'web')"
    )
    baza_ksiegowa.commit()

    (tabela,) = tabele(klient.get("/historia").text)
    wiersze = tabela[1:]
    assert ["Zamknięto miesiąc", "Zamknięcie miesiąca"] in [[w[1], w[2]] for w in wiersze]
    assert ["nieznana.operacja.xyz", "nieznana_encja"] in [[w[1], w[2]] for w in wiersze]
    # Źródło „web” ma napis „strona”, dosłownie, nie tylko przez funkcję opisu.
    assert [w[4] for w in wiersze if w[1] == "Zamknięto miesiąc"] == ["strona"]

    odp = klient.get("/historia?operacja=zamkniecie_miesiaca")
    assert odp.status_code == 200
    (tabela_filtrowana,) = tabele(odp.text)
    assert {w[1] for w in tabela_filtrowana[1:]} == {"Zamknięto miesiąc"}
    assert 'value="zamkniecie_miesiaca" checked' in odp.text
    assert "<span>Wszystkie</span>" in odp.text
    # Lista jest po napisie: „Wygenerowano…” (generacja) idzie po „nieznana.…”, choć surowo „generacja_…” jest pierwsza.
    # Wartość `nieznana.operacja.xyz` pojawia się tylko w filtrze operacji, więc indeks jest jednoznaczny.
    assert odp.text.index('value="nieznana.operacja.xyz"') < odp.text.index('value="generacja_jpk_v7m"')
