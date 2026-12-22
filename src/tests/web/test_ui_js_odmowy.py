"""`ui.js` pokazuje odmowę serwera na każdym formularzu htmx.

htmx sam nie podmienia odpowiedzi 4xx i 5xx, więc bez tego kodu człowiek nie widzi, że operacja się nie udała.
Prawdziwy plik biegnie w Node z atrapą dokumentu; w CI Node jest w obrazie systemu.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import eliczydlo.web

_UI_JS = Path(eliczydlo.web.__file__).parent / "static" / "ui.js"
_SKRYPT = r"""
const fs=require("fs"),vm=require("vm");const zd={};
function el(){return{attrs:{},className:"",classList:{contains(c){return false},add(){},remove(){},toggle(){}},setAttribute(k,v){this.attrs[k]=v},hasAttribute(k){return k in this.attrs},replaceChildren(x){this.d=x},insertAdjacentElement(w,x){this.po=x},parentNode:{},nextElementSibling:null}}
const doc={addEventListener(n,f){(zd[n]=zd[n]||[]).push(f)},createElement:el,querySelectorAll:()=>[],querySelector:()=>null,getElementById:()=>null,documentElement:el(),body:el(),forms:[]};
const w={matchMedia:()=>({matches:true,addEventListener(){}}),addEventListener(){}};
vm.runInNewContext(fs.readFileSync(process.argv[2],"utf8"),{document:doc,window:w,location:{hash:""},history:{},setTimeout,crypto:{},navigator:{},localStorage:{getItem(){return null}},console});
function odmowa([status, typ, tresc, zywy]) {
  const cel = el(); if (zywy) cel.attrs["aria-live"] = "polite";
  const formularz = el();
  const szczegoly = {target: cel, shouldSwap: status < 400, requestConfig: {elt: formularz},
    xhr: {status, responseText: tresc, getResponseHeader: () => typ}};
  zd["htmx:beforeSwap"].forEach(f => f({detail: szczegoly}));
  return [szczegoly.shouldSwap, cel.d ? cel.d.textContent : null, formularz.po ? formularz.po.textContent : null];
}
// htmx:sendError (brak połączenia): wiersz ["brak", zywy] odpala nasłuch zdarzenia sendError z ui.js.
function brakPolaczenia(zywy) {
  const cel = el(); if (zywy) cel.attrs["aria-live"] = "polite";
  const formularz = el();
  const szczegoly = {target: cel, requestConfig: {elt: formularz}};
  zd["htmx:sendError"].forEach(f => f({detail: szczegoly}));
  return [cel.d ? cel.d.textContent : null, formularz.po ? formularz.po.textContent : null];
}
// Odmowa stoi pod formularzem, potem przychodzi sukces: poprzednia odmowa ma zniknąć z sąsiedztwa.
function odmowaPotemSukces() {
  const formularz = el(), cel = el(), stara = el();
  stara.classList = {contains(c){return c === "odmowa-serwera"}, add(){}, remove(){}, toggle(){}};
  stara.remove = function () { this.usunieta = true; };
  formularz.nextElementSibling = stara;
  const szczegoly = {target: cel, shouldSwap: true, requestConfig: {elt: formularz},
    xhr: {status: 200, responseText: "<p>Zapisano</p>", getResponseHeader: () => "text/html; charset=utf-8"}};
  zd["htmx:beforeSwap"].forEach(f => f({detail: szczegoly}));
  return stara.usunieta === true;
}
console.log(JSON.stringify(JSON.parse(process.argv[3]).map(w => w[0] === "brak" ? brakPolaczenia(w[1]) : w[0] === "sukces" ? odmowaPotemSukces() : odmowa(w))));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="test wymaga Node.js")
def test_odmowa_serwera_zawsze_zostawia_slad_na_stronie(tmp_path: Path):
    skrypt = tmp_path / "ui_test.js"
    skrypt.write_text(_SKRYPT, encoding="utf-8")
    json_typ, html_typ = "application/json", "text/html; charset=utf-8"
    odpowiedzi = [
        (200, html_typ, "<p>Zapisano</p>", True),
        (400, json_typ, '{"detail": "Zły token"}', True),
        (400, json_typ, '{"detail": "Zły token"}', False),
        (409, html_typ, "<p>W toku</p>", True),
        (403, html_typ, "<!doctype html><html><body></body></html>", True),
        (500, "text/plain", "Internal Server Error", True),
        # Odmowa operacji z formularza (400 z fragmentem HTML) do celu bez aria-live też wchodzi do celu.
        (400, html_typ, "<p>Brak daty w raporcie</p>", False),
        ["brak", True],
        ["brak", False],
        # Udana odpowiedź po odmowie zdejmuje odmowę spod formularza; bez tego stary komunikat wisi obok wyniku.
        ["sukces"],
    ]
    bieg = subprocess.run(
        ["node", str(skrypt), str(_UI_JS), json.dumps(odpowiedzi)],
        capture_output=True, text=True, encoding="utf-8", check=True, timeout=60,
    )
    wyniki = json.loads(bieg.stdout)
    assert wyniki[0] == [True, None, None]
    assert wyniki[1] == [False, "Zły token", None]
    # Cel, który nie jest miejscem na wynik, zostaje bez zmian, a powód staje pod formularzem.
    assert wyniki[2] == [False, None, "Zły token"]
    # Fragment z powodem wchodzi do celu jak zwykły wynik, cała strona błędu nie.
    assert wyniki[3] == [True, None, None]
    assert wyniki[4][0] is False and "403" in wyniki[4][1]
    assert wyniki[5][0] is False and "sprawdź, czy operacja została zapisana" in wyniki[5][1]
    assert wyniki[6] == [True, None, None]
    # Brak połączenia z serwerem (htmx:sendError) zostawia ślad tak samo jak odmowa: w celu z aria-live albo pod
    # formularzem. Bez nasłuchu sendError w ui.js atrapa rzuca wyjątek, więc test jest wtedy czerwony.
    brak = "Brak połączenia z serwerem. Odśwież stronę i sprawdź, czy operacja została zapisana, zanim ją powtórzysz."
    assert wyniki[7] == [brak, None]
    assert wyniki[8] == [None, brak]
    assert wyniki[9] is True
