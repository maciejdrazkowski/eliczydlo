"""Klawiatura listy i pola „Co się stało?”: to, co da się sprawdzić w HTML i w treści klawisze.js.

Zachowań w przeglądarce (fokus, przewijanie, panel po strzałkach) ten test nie sprawdza.
"""

from __future__ import annotations

import re
from pathlib import Path

import eliczydlo.strona as strona
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import Rama

KLAWISZE = Path(strona.__file__).parent / "statyczne" / "klawisze.js"
OKNA = Path(strona.__file__).parent / "statyczne" / "okna.js"


def _baza(rama: Rama) -> str:
    return zbuduj_srodowisko(lambda: "token-testowy").get_template("baza.html").render(rama=rama)


def _klawisze() -> str:
    return KLAWISZE.read_text(encoding="utf-8")


def _okna() -> str:
    return OKNA.read_text(encoding="utf-8")


def test_baza_laduje_klawisze_przez_script_defer_z_adresem() -> None:
    html = _baza(Rama())
    assert '<script src="/statyczne/klawisze.js" defer></script>' in html


def test_klawisze_nie_maja_skryptu_wpisanego_w_html() -> None:
    html = _baza(Rama(znajdz="/znajdz"))
    assert re.search(r"<script(?![^>]*\ssrc=)", html) is None


def test_skroty_jednoznakowe_sa_wlaczone_domyslnie() -> None:
    assert "<body data-skroty>" in _baza(Rama())


def test_skroty_wylaczone_w_ustawieniach_nie_maja_atrybutu_na_body() -> None:
    html = _baza(Rama(skroty=False))
    assert "<body>" in html
    assert "data-skroty" not in html


def test_pole_znajdz_ma_id_z_ktorego_korzysta_skrypt() -> None:
    html = _baza(Rama(znajdz="/znajdz"))
    assert 'id="rama-szukaj"' in html
    assert 'POLE_ZNAJDZ = "rama-szukaj"' in _klawisze()


def test_ctrl_k_ma_fokus_i_preventdefault() -> None:
    js = _klawisze()
    assert "e.ctrlKey" in js
    assert 'e.key.toLowerCase() === "k"' in js
    assert "e.preventDefault();" in js
    assert "znajdz.focus()" in js


def test_ctrl_enter_nie_wysyla_przez_pole_a_notatka_wysyla_swoj_formularz() -> None:
    js = _klawisze()
    assert 'e.ctrlKey && !e.altKey && !e.metaKey && e.key === "Enter"' in js
    assert 'cel.matches("#panel textarea")' in js
    assert "cel.form.requestSubmit()" in js


def test_slash_sprawdza_skroty_i_pole_tekstowe() -> None:
    js = _klawisze()
    assert 'e.key === "/"' in js
    assert 'skrotyWlaczone() && !wTekscie(cel)' in js
    assert 'data-skroty' in js


def test_esc_w_polu_czysci_wartosc() -> None:
    js = _klawisze()
    assert 'e.key === "Escape"' in js
    assert 'e.target.value = ""' in js


def test_strzalki_w_wynikach_wybieraja_odsylacz_data_wynik() -> None:
    js = _klawisze()
    assert 'WYNIK = "#tresc a[data-wynik]"' in js
    assert 'e.key === "ArrowDown"' in js
    assert 'e.key === "ArrowUp"' in js
    assert "wyniki[i + 1].focus()" in js


def test_enter_na_wyniku_zostaje_natywnym_odsylaczem() -> None:
    # Enter nie jest przechwytywany, więc przeglądarka otwiera wybrany odsyłacz, a bez wyboru wysyła formularz
    js = _klawisze()
    assert '"Enter"' in js
    assert "wyniki" in js
    assert "e.key === \"Enter\"" in js
    assert "fokusDoPanelu = e.key === \"Enter\"" in js


def test_strzalki_w_wierszu_listy_klikaja_odsylacz_wiersza() -> None:
    js = _klawisze()
    assert 'WIERSZ = "#tresc tbody tr"' in js
    assert "nowy.click()" in js
    assert "wierszeTabeli(wiersz)" in js


def test_spacja_zmienia_zgode_wiersza_raz_i_wysyla_change() -> None:
    js = _klawisze()
    assert 'e.key === " "' in js
    assert "input[type='checkbox']" in js
    assert 'new Event("change", { bubbles: true })' in js
    assert "zgoda.checked = !zgoda.checked" in js


def test_fokus_na_panelu_po_enter_czeka_na_podmiane_panelu() -> None:
    js = _klawisze()
    assert 'e.detail.target.id !== "panel"' in js
    assert '"#panel h2"' in js


def test_skrypt_nie_zostawia_znacznikow_do_zrobienia() -> None:
    js = _klawisze()
    assert "TODO" not in js
    assert "FIXME" not in js
    assert "innerHTML" not in js


def test_skróty_nie_działają_pod_otwartym_oknem() -> None:
    # Okno firm i Więcej przejmuje klawisze, więc Ctrl+K i / nie zaglądają w listę pod spodem
    js = _klawisze()
    assert 'document.getElementById("okno")' in js
    assert "okno.open" in js
    assert js.index("okno.open") < js.index('e.key.toLowerCase() === "k"')


def test_okna_laduje_sie_przez_script_defer_z_adresem() -> None:
    html = _baza(Rama())
    assert '<script src="/statyczne/okna.js" defer></script>' in html


def test_okno_jest_jedno_i_nie_powtarza_id_tresc() -> None:
    html = _baza(Rama())
    assert html.count('<dialog id="okno"') == 1
    okno = html[html.index('<dialog id="okno"') : html.index("</dialog>")]
    assert 'id="okno-tresc"' in okno
    assert 'id="tresc"' not in okno
    assert html.count('id="tresc"') == 1


def test_okna_biorą_tresc_strony_i_zwykle_odsylacze() -> None:
    js = _okna()
    assert "a[data-okno]" in js
    assert 'strona.getElementById("tresc")' in js
    assert "tresc.children" in js
    assert 'fetch(adres, { credentials: "same-origin" })' in js
    assert 'document.getElementById(TRESC)' in js


def test_okno_ma_pulapke_tab_i_shift_tab() -> None:
    js = _okna()
    assert 'e.key === "Tab"' in js
    assert "e.shiftKey" in js
    assert "pierwszy.focus()" in js
    assert "ostatni.focus()" in js


def test_okno_esc_zamyka_i_oddaje_fokus_odsylaczowi() -> None:
    js = _okna()
    assert 'e.key === "Escape"' in js
    assert 'd.addEventListener("cancel"' in js
    assert 'd.addEventListener("close"' in js
    assert "wracam.focus()" in js
    assert "wracam.isConnected" in js


def test_okno_bez_zadnego_znacznika_do_zrobienia_i_bez_innerhtml() -> None:
    js = _okna()
    assert "TODO" not in js
    assert "FIXME" not in js
    assert "innerHTML" not in js
